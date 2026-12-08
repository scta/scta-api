"""The interactive docs: one OpenAPI schema and Swagger page per API, beside the API itself.

    /api/corpus/v1/docs     /api/corpus/v1/openapi.json
    /api/resource/v1/docs   /api/resource/v1/openapi.json   (also documents /resource/{id})
    /api/iiif/v2/docs       /api/iiif/v2/openapi.json

The docs carry the API's version, because they describe that version's contract (Presentation 3 would get
/api/iiif/v3/docs). They sit under the API's own prefix, so they move with it if an API is split into its own
Nomad job (SCTA_APIS), and Traefik needs no extra rule for them. The separate service scta-vector-service does
the same at /api/similarity/v1/docs.

/api/docs is an index of all of them, the separate service included, plus the routes that have prose docs
instead of an OpenAPI page (OAI-PMH, the legacy eXist and /iiif paths).
"""

from html import escape

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse

from .routers import citations, corpus, iiif, interpretation, lines, resource

# name in SCTA_APIS -> what its docs page shows
APIS = {
    "corpus": {
        "prefix": corpus.PREFIX, "version": "v1", "title": "SCTA corpus API",
        "routers": (corpus.router,),
        "summary": "The texts: any SCTA resource's text as paragraphs (JSON, CSV, plain text, TEI), the structure "
                   "of works, full-text search of the whole corpus, and prepared conversions of the TEI.",
        "prose": "/docs/corpus-api/",
    },
    "resource": {
        "prefix": resource.PREFIX, "version": "v1", "title": "SCTA resource API",
        "routers": (resource.api, resource.deref),
        "summary": "What the SCTA graph says about a resource, as JSON-LD, Turtle, RDF/XML or N-Triples; also the "
                   "SCTA URIs themselves (scta.info/resource/{id}), with content negotiation.",
        "prose": "/docs/resource-api/",
    },
    "lines": {
        "prefix": lines.PREFIX, "version": "v1", "title": "SCTA lines API",
        "routers": (lines.router,),
        "summary": "The codices by page and line: each line's box on the page image, its text, the words on it, "
                   "where a paragraph or a range of its words is on the pages, and line search.",
        "prose": "/docs/lines-api/",
    },
    "iiif": {
        "prefix": iiif.PREFIX, "version": "v2", "title": "SCTA IIIF Presentation 2",
        "routers": (iiif.router,),
        "summary": "IIIF Presentation 2 collections, manifests and ranges, with annotation lists of every line and "
                   "IIIF search within a codex. The same routes at /iiif/... are kept for the URLs scta-site served.",
        "prose": "/docs/iiif/",
    },
    "interpretation": {
        "prefix": interpretation.PREFIX, "version": "v1", "title": "SCTA interpretation API",
        "routers": (interpretation.router,),
        "summary": "Generated summaries, claims and concepts of SCTA texts, from a paragraph up to a whole work, "
                   "compiled daily from the interpretation.json files in the scta-texts repos.",
        "prose": "/docs/interpretation-api/",
    },
    "citations": {
        "prefix": citations.PREFIX, "version": "v1", "title": "SCTA citations API",
        "routers": (citations.router,),
        "summary": "The quotations and references in the SCTA texts and what each cites, down to the word range: "
                   "the citations made within any resource, or of any resource or passage, listed or counted.",
        "prose": "/docs/citations-api/",
    },
}

# Served elsewhere on scta.info, or documented in prose rather than OpenAPI.
OTHERS = [
    ("SCTA similarity API", "/api/similarity/v1/docs",
     "The resources most like a given one, by text, citations or question titles, and the paragraphs that share "
     "wording with a paragraph or passage (a separate service, scta-vector-service)."),
    ("OAI-PMH", "/docs/oai/", "The SCTA's records for library aggregators such as WorldCat, at /oai."),
    ("MCP server", "/docs/mcp/", "Tools for AI assistants (Claude and others) to read, search and cite the texts, at /mcp."),
]


def install(app: FastAPI, enabled: list[str]) -> None:
    """Add the docs routes for the enabled APIs, and /api/docs. Call before including the routers."""
    for name in enabled:
        if name in APIS:
            _install_one(app, APIS[name])

    @app.get("/api/docs", include_in_schema=False)
    def index():
        items = []
        for name, a in APIS.items():
            if name in enabled:
                extra = f' · <a href="{a["prose"]}">guide</a>' if "prose" in a else ""
                items.append(f'<li><a href="{a["prefix"]}/docs">{escape(a["title"])}</a> '
                             f'<code>{a["prefix"]}</code>{extra}<br>{escape(a["summary"])}</li>')
        others = "".join(f'<li><a href="{href}">{escape(title)}</a><br>{escape(text)}</li>'
                         for title, href, text in OTHERS)
        return HTMLResponse(PAGE.format(apis="".join(items), others=others))


def _install_one(app: FastAPI, a: dict) -> None:
    prefix, schema = a["prefix"], {}

    @app.get(f"{prefix}/openapi.json", include_in_schema=False)
    def openapi():
        if not schema:  # built once, on first request (the routes don't change while the app runs)
            routes = [r for router in a["routers"] for r in router.routes]
            schema.update(get_openapi(title=a["title"], version=a["version"], description=a["summary"]
                                      + "\n\nAll SCTA APIs: [/api/docs](/api/docs)", routes=routes))
        return JSONResponse(schema)

    @app.get(f"{prefix}/docs", include_in_schema=False)
    def docs():
        return get_swagger_ui_html(openapi_url=f"{prefix}/openapi.json", title=f"{a['title']} {a['version']}")


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>SCTA APIs</title>
<style>
body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 46rem; margin: 2rem auto; padding: 0 1rem; color: #222; }}
li {{ margin-bottom: 1rem; }} code {{ font-size: .9em; color: #555; }} a {{ color: #1a5fb4; }}
</style></head><body>
<h1>SCTA APIs</h1>
<p>Each API has its own interactive docs, at <code>/api/&lt;name&gt;/&lt;version&gt;/docs</code>.</p>
<ul>{apis}</ul>
<h2>Also on scta.info</h2>
<ul>{others}</ul>
<p>Guides and background: <a href="/docs/">scta.info/docs</a>.</p>
</body></html>
"""
