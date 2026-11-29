"""scta-api: several SCTA APIs in one app, each a router over the shared core.

The app serves its full public paths (`/api/corpus/v1/...`, the legacy `/exist/apps/scta-app/...`, and
later `/api/resource/v1/...`, `/oai`, DTS). Traefik routes those prefixes here and strips nothing.

`SCTA_APIS` chooses which routers a deployment turns on (default: all). One Nomad job can serve
everything; if one API needs its own scaling or isolation, a second job runs the same image with a
different SCTA_APIS and gets its own Traefik rules.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from . import config, sparql, texts_sync
from .routers import corpus, iiif, legacy, oai, resource
from .web import origin

ROUTERS = {
    "corpus": corpus.router,  # /api/corpus/v1: /texts, /nav (later /search)
    "legacy": legacy.router,  # /exist/apps/scta-app: the old eXist CSV routes
    "oai": oai.router,        # /oai: OAI-PMH (Dublin Core records of the scta work group's expressions)
    "resource": (resource.api, resource.deref),  # /api/resource/v1, and the SCTA URIs /resource/{id}
    "iiif": (iiif.router, iiif.legacy),  # /api/iiif/v2: IIIF Presentation 2; /iiif: the same, scta-site's paths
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

unknown = set(config.APIS) - ROUTERS.keys()
if unknown:
    raise RuntimeError(f"SCTA_APIS names unknown APIs: {', '.join(sorted(unknown))}; known: {', '.join(ROUTERS)}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Only the corpus and legacy routes read the texts; a deployment without them never downloads them.
    if {"corpus", "legacy"} & set(config.APIS):
        texts_sync.start()
    yield


# The interactive docs live under /api/, not at FastAPI's default /docs: on scta.info, /docs belongs to scta-docs.
app = FastAPI(title="scta-api", lifespan=lifespan,
              docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"],
                   expose_headers=["Link", "Content-Location"])
# gzip for clients that accept it (responses over 1 KB). The JSON views and whole-work texts shrink ~7-10x;
# measured 2026-11-28, uncompressed responses made the tree view finish later than eXist despite starting sooner.
app.add_middleware(GZipMiddleware, minimum_size=1000)
for name in config.APIS:
    routers = ROUTERS[name]
    for r in routers if isinstance(routers, tuple) else (routers,):
        app.include_router(r)


@app.get("/health")
def health():
    return {"ok": True, "apis": config.APIS, "cache": sparql.CACHE.state(),
            "texts": {"source": "github" if texts_sync.enabled() else f"local ({config.TEXTS_DIR})",
                      **texts_sync.STATUS.as_dict()}}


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
    if "iiif" in config.APIS:
        apis["iiif"] = f"{o}{iiif.PREFIX}/scta/collection"
    if "oai" in config.APIS:
        apis["oai"] = f"{o}{oai.PATH}?verb=Identify"
    return {"service": "scta-api", "apis": apis, "docs": f"{o}/api/docs"}
