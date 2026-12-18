"""scta-api: several SCTA APIs in one app, each a router over the shared core.

The app serves its full public paths (`/api/corpus/v1/...`, the legacy `/exist/apps/scta-app/...`, and
later `/api/resource/v1/...`, `/oai`, DTS). Traefik routes those prefixes here and strips nothing.

`SCTA_APIS` chooses which routers a deployment turns on (default: all). One Nomad job can serve
everything; if one API needs its own scaling or isolation, a second job runs the same image with a
different SCTA_APIS and gets its own Traefik rules.
"""

import logging
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from . import apidocs, citations_build, config, interpretation_build, lines_build, mcp, search_build, sparql, texts_sync
from .routers import citations, corpus, iiif, interpretation, legacy, lines, oai, resource
from .web import origin

ROUTERS = {
    "corpus": corpus.router,  # /api/corpus/v1: /texts, /nav (later /search)
    "legacy": legacy.router,  # /exist/apps/scta-app: the old eXist CSV routes
    "oai": oai.router,        # /oai: OAI-PMH (Dublin Core records of the scta work group's expressions)
    "resource": (resource.api, resource.deref),  # /api/resource/v1, and the SCTA URIs /resource/{id}
    "iiif": (iiif.router, iiif.legacy),  # /api/iiif/v2: IIIF Presentation 2; /iiif: the same, scta-site's paths
    "lines": lines.router,    # /api/lines/v1: codices by page and line, from the line index (docs/lines-redesign.md)
    "interpretation": interpretation.router,  # /api/interpretation/v1: generated summaries, from interpretation.json
    "citations": citations.router,  # /api/citations/v1: quotations and references by word range, from the graph
}

# The app's own log lines (the texts sync's progress) next to uvicorn's, in the container log. uvicorn sets up
# only its own loggers, so without this only warnings would show.
_log = logging.getLogger("scta_api")
if not _log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
    _log.addHandler(_handler)
    _log.setLevel(logging.INFO)
    _log.propagate = False

# Not a router: the MCP server (mcp.py), its own ASGI app, whose one route (/mcp) is added to this app's.
OTHER_APIS = {"mcp": mcp.routes}

unknown = set(config.APIS) - ROUTERS.keys() - OTHER_APIS.keys()
if unknown:
    raise RuntimeError(f"SCTA_APIS names unknown APIs: {', '.join(sorted(unknown))}; "
                       f"known: {', '.join([*ROUTERS, *OTHER_APIS])}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Only these read the texts (the lines API through its index, built from them); a deployment without them never
    # downloads them.
    if {"corpus", "legacy", "lines", "interpretation", "mcp"} & set(config.APIS):
        texts_sync.start()
    if "corpus" in config.APIS:
        search_build.start()  # each instance builds its own search index (deployment only)
    if {"interpretation", "mcp"} & set(config.APIS):
        interpretation_build.start()  # the interpretation index, from the interpretation.json files in the texts
    if {"citations", "mcp"} & set(config.APIS):
        citations_build.start()  # the citations index, copied from the triplestore (needs no texts)
    if {"lines", "mcp"} & set(config.APIS):
        lines_build.start()   # and its own line index (docs/lines-redesign.md), for the lines API and get_line_image
    async with AsyncExitStack() as stack:
        if "mcp" in config.APIS:  # the MCP transport's task group, which handles each request
            await stack.enter_async_context(mcp.running())
        yield


# No app-wide docs: each API has its own at /api/<name>/<version>/docs, and /api/docs lists them (apidocs.py).
# (FastAPI's default /docs would also clash with scta-docs on scta.info.)
app = FastAPI(title="scta-api", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# GET and POST: POST for the interpretation API's batch route and browser-based MCP clients. Everything is public
# and read-only.
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"],
                   expose_headers=["Link", "Content-Location"])
# gzip for clients that accept it (responses over 1 KB). The JSON views and whole-work texts shrink ~7-10x;
# measured 2026-11-28, uncompressed responses made the tree view finish later than eXist despite starting sooner.
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.exception_handler(sparql.Unavailable)
def sparql_unavailable(request: Request, exc: sparql.Unavailable):
    # Mostly the minutes after the nightly scta-rdf build while Fuseki's dataset is swapped (it answers 404).
    _log.warning("SPARQL unavailable: %s (%s)", exc, request.url.path)
    return JSONResponse({"detail": "the SCTA triplestore is unavailable for a moment (e.g. while the nightly "
                                   "build is loaded); try again in a few minutes"},
                        status_code=503, headers={"Retry-After": "120"})


apidocs.install(app, config.APIS)  # before the routers, so no router path can shadow a docs path
for name in config.APIS:
    if name in OTHER_APIS:
        app.router.routes.extend(OTHER_APIS[name])
        continue
    routers = ROUTERS[name]
    for r in routers if isinstance(routers, tuple) else (routers,):
        app.include_router(r)


# /health and /ready are `async` so that they run on the event loop: plain functions wait for one of the thread pool's 40
# threads, and when slow requests hold them all, Nomad's check times out and restarts an instance that is only busy
# (scta.info's outage of 2026-12-18). They must therefore never block: in-memory state only. For the same reason an
# `async` route must hand its SPARQL or other blocking work to the pool (run_in_threadpool), or it freezes the app.
@app.get("/health")
async def health():
    return {"ok": True, "apis": config.APIS, "cache": sparql.CACHE.state(),
            "texts": {"source": "github" if texts_sync.enabled() else f"local ({config.TEXTS_DIR})",
                      **texts_sync.STATUS.as_dict()},
            "search": {"index": config.SEARCH_INDEX, **search_build.STATUS.as_dict()},
            "lines": {"index": config.LINES_INDEX, **lines_build.STATUS.as_dict()},
            "interpretation": {"index": config.INTERPRETATION_INDEX, **interpretation_build.STATUS.as_dict()},
            "citations": {"index": config.CITATIONS_INDEX, **citations_build.STATUS.as_dict()}}


@app.get("/ready")
async def ready():
    """200 once this instance can answer every route it serves; 503 (with what is missing) before that.

    /health stays 200 while the app is up (Nomad restarts the task if it isn't); /ready is the second check, which
    keeps Traefik from routing here and holds a rolling deploy until it passes. Only a start without data is ever
    not ready: the daily syncs and rebuilds keep serving the old texts and indexes until the new ones swap in."""
    missing = []
    if texts_sync.STATUS.state not in ("disabled", "ready"):
        missing.append("texts")
    for name, status in (("search", search_build.STATUS), ("lines", lines_build.STATUS),
                         ("interpretation", interpretation_build.STATUS), ("citations", citations_build.STATUS)):
        if status.state not in ("off", "ready"):
            missing.append(name)
    body = {"ready": not missing, **({"waiting for": missing} if missing else {})}
    return JSONResponse(body, status_code=503 if missing else 200)


@app.get("/")
def root(request: Request):
    o = origin(request)
    apis = {}
    if "corpus" in config.APIS:
        apis["corpus"] = f"{o}{corpus.PREFIX}/"
    if "legacy" in config.APIS:
        apis["legacy"] = f"{o}{legacy.EXIST}/ (old eXist CSV routes)"
    if "resource" in config.APIS:
        apis["resource"] = f"{o}{resource.PREFIX}/"
    if "lines" in config.APIS:
        apis["lines"] = f"{o}{lines.PREFIX}/"
    if "iiif" in config.APIS:
        apis["iiif"] = f"{o}{iiif.PREFIX}/scta/collection"
    if "oai" in config.APIS:
        apis["oai"] = f"{o}{oai.PATH}?verb=Identify"
    if "interpretation" in config.APIS:
        apis["interpretation"] = f"{o}{interpretation.PREFIX}/"
    if "citations" in config.APIS:
        apis["citations"] = f"{o}{citations.PREFIX}/"
    if "mcp" in config.APIS:
        apis["mcp"] = f"{o}{mcp.PATH} (MCP server for language models: add it as a connector)"
    return {"service": "scta-api", "apis": apis, "docs": f"{o}/api/docs"}
