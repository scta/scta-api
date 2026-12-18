"""The resource API (/api/resource/v1) and the dereferenceable SCTA URIs (/resource/{id}).

`/resource/{id}` answers at the URI itself, with no redirect: RDF syntaxes are chosen by the Accept header
(200, `Vary: Accept`, `Content-Location` naming the format-specific URL, `Link: rel=alternate` for the others).
A browser (text/html) gets the catalogue page, rendered by the HTML client at SCTA_HTML_ORIGIN (scta-catalogue);
this app only proxies it. The API URLs give the same descriptions with the format in the URL, for clients
that can't set headers.
"""

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, Response

from .. import config, resource
from ..resolve import NotFound
from ..web import OtherIRI, canonical, origin, resource_id

PREFIX = "/api/resource/v1"
api = APIRouter(prefix=PREFIX, tags=["resource"])
deref = APIRouter(tags=["resource"])

# format name -> media type; the order is the server's preference when the client accepts several
FORMATS = {
    "jsonld": "application/ld+json",
    "ttl": "text/turtle",
    "rdf": "application/rdf+xml",
    "nt": "application/n-triples",
}
RDFLIB = {"ttl": "turtle", "rdf": "xml", "nt": "nt"}
MEDIA = {**{m: f for f, m in FORMATS.items()}, "application/json": "jsonld", "application/xml": "rdf",
         "text/plain": "nt"}


def negotiate(accept: str | None, html: bool) -> str | None:
    """The format for an Accept header ('html', a FORMATS key), or None if nothing acceptable.

    Highest q wins; at equal q, the more specific range, then the server's order (RDF before HTML for */*,
    so a client that sends no Accept, or */*, gets JSON-LD). Browsers name text/html explicitly, so they get HTML."""
    offers = [(m, f) for f, m in FORMATS.items()] + [(m, f) for m, f in MEDIA.items() if m not in FORMATS.values()]
    if html:
        offers.append(("text/html", "html"))
        offers.append(("application/xhtml+xml", "html"))
    best, best_key = None, None
    for i, (media, fmt) in enumerate(offers):
        q, spec = _quality(accept or "*/*", media)
        if q <= 0:
            continue
        key = (q, spec, -i)
        if best_key is None or key > best_key:
            best, best_key = fmt, key
    return best


def _quality(accept: str, media: str) -> tuple[float, int]:
    """(q, specificity) of the Accept range that best matches one media type."""
    typ, sub = media.split("/")
    found = (0.0, -1)
    for part in accept.split(","):
        bits = [b.strip() for b in part.split(";")]
        rng = bits[0].lower()
        if not rng:
            continue
        q = 1.0
        for b in bits[1:]:
            if b.startswith("q="):
                try:
                    q = float(b[2:])
                except ValueError:
                    q = 0.0
        if rng == media:
            spec = 2
        elif rng == f"{typ}/*":
            spec = 1
        elif rng == "*/*":
            spec = 0
        else:
            continue
        if spec > found[1]:
            found = (q, spec)
    return found if found[1] >= 0 else (0.0, -1)


VIEWS = ("annotated", "concise")  # annotated (default): with facts about linked resources; concise: own triples only


def _api_url(request: Request, the_id: str, fmt: str | None = None, concise: bool = False) -> str:
    params = "&".join(p for p in (f"format={fmt}" if fmt else "", "view=concise" if concise else "") if p)
    return f"{origin(request)}{PREFIX}/resources/{the_id}" + (f"?{params}" if params else "")


def _alternates(request: Request, the_id: str, concise: bool = False) -> str:
    links = [f'<{_api_url(request, the_id, f, concise)}>; rel="alternate"; type="{m}"' for f, m in FORMATS.items()]
    links.append(f'<{origin(request)}/resource/{the_id}{"?view=concise" if concise else ""}>; rel="alternate"; type="text/html"')
    return ", ".join(links)


def _concise(view: str | None) -> bool:
    if view not in (None, *VIEWS):
        raise HTTPException(400, f"unknown view {view!r}; use one of {', '.join(VIEWS)}")
    return view == "concise"


def _describe(request: Request, the_id: str, fmt: str, media: str | None = None, concise: bool = False) -> Response:
    try:
        if fmt == "jsonld":
            body = JSONResponse(resource.jsonld(the_id, concise)).body
        else:
            body = resource.graph(the_id, concise).serialize(format=RDFLIB[fmt]).encode()
    except NotFound:
        raise HTTPException(404, f"no SCTA resource {the_id}") from None
    return Response(body, media_type=(media or FORMATS[fmt]) + "; charset=utf-8",
                    headers={"Link": _alternates(request, the_id, concise)})


@api.get("/")
def index(request: Request):
    b = origin(request) + PREFIX
    return {
        "service": "SCTA resource API",
        "version": "v1",
        "description": "What the SCTA graph says about one resource: every triple with the resource as subject, "
                       "plus the title, order numbers and author of each resource it links to (view=concise: "
                       "the resource's own triples only). Incoming links are listed separately.",
        "docs": f"{b}/docs",
        "resources": f"{b}/resources/{{id}}{{?format,view}}",
        "resources (query form)": f"{b}/resources{{?resource,format,view}} (resource: an SCTA id or full IRI)",
        "views": list(VIEWS),
        "incoming": f"{b}/incoming/{{id}}{{?property,type,limit,offset}}",
        "incoming (query form)": f"{b}/incoming{{?resource,property,type,limit,offset}}",
        "dereference": f"{origin(request)}/resource/{{id}} (content negotiation; the same descriptions)",
        "formats": FORMATS,
        "examples": [f"{b}/resources/plaoulcommentary", f"{b}/resources/lectio1?format=ttl",
                     f"{b}/incoming/peter-plaoul?property=role:AUT&type=sctar:expression"],
        "documentation": "docs/resource-api.md in the scta-api repository",
    }


def _named(the_id: str, resource_param: str | None) -> tuple[str, bool]:
    """The id from the path, or from ?resource= (an id or a full IRI; see docs/resource-api.md)."""
    try:
        return resource_id(the_id, resource_param)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except OtherIRI as e:
        raise HTTPException(404, f"not an SCTA resource IRI (http://scta.info/resource/...): {e}") from None


# Each route has two operations: the id in the path (canonical), and ?resource= (an alternative). They are
# separate functions so the OpenAPI docs show each form with its own required parameter. A path request that
# also sends ?resource= is a 400 (resource_id refuses both).

@api.get("/resources/{the_id:path}")
def resources(the_id: str, request: Request, format: str | None = None, view: str | None = None):
    """The description of the resource named by the id in the path (the canonical form)."""
    return _resources(request, *_named(the_id, request.query_params.get("resource")), format, view)


@api.get("/resources")
def resources_by_query(request: Request, named: str = Query(..., alias="resource", description="An SCTA id (lectio1) or a full IRI (http://scta.info/resource/lectio1). The answer names the path form as canonical."),
                       format: str | None = None, view: str | None = None):
    """The same, with the resource named in ?resource=."""
    return _resources(request, *_named("", named), format, view)


def _resources(request: Request, the_id: str, by_query: bool, format: str | None, view: str | None):
    concise = _concise(view)
    if format is None:
        format = negotiate(request.headers.get("accept"), html=False) or "jsonld"
    if format not in FORMATS:
        raise HTTPException(400, f"unknown format {format!r}; use one of {', '.join(FORMATS)}")
    r = _describe(request, the_id, format, concise=concise)
    if by_query:
        params = "&".join(f"{k}={v}" for k, v in (("format", request.query_params.get("format")),
                                                  ("view", view)) if v)
        canonical(r, f"{origin(request)}{PREFIX}/resources/{the_id}" + (f"?{params}" if params else ""))
    return r


@api.get("/incoming/{the_id:path}")
def incoming(the_id: str, request: Request, property: str | None = None, type: str | None = None,
             limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
    """Resources that link to the one named in the path, a page at a time."""
    return _incoming(request, *_named(the_id, request.query_params.get("resource")), property, type, limit, offset)


@api.get("/incoming")
def incoming_by_query(request: Request, named: str = Query(..., alias="resource", description="An SCTA id (lectio1) or a full IRI (http://scta.info/resource/lectio1). The answer names the path form as canonical."),
                      property: str | None = None, type: str | None = None,
                      limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
    """The same, with the resource named in ?resource=."""
    return _incoming(request, *_named("", named), property, type, limit, offset)


def _incoming(request: Request, the_id: str, by_query: bool, property: str | None, type: str | None,
              limit: int, offset: int):
    try:
        items, more = resource.incoming(the_id, property, type, limit, offset)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except NotFound:
        raise HTTPException(404, f"no SCTA resource {the_id}") from None
    b = f"{origin(request)}{PREFIX}/incoming/{the_id}"
    params = "".join(f"&{k}={v}" for k, v in (("property", property), ("type", type)) if v)
    out = {"@context": resource.context(["dc:title"]), "@id": resource.uri(the_id),
           "property": property, "type": type, "limit": limit, "offset": offset, "items": items}
    if more:
        out["next"] = f"{b}?limit={limit}&offset={offset + limit}{params}"
    if offset:
        out["prev"] = f"{b}?limit={limit}&offset={max(0, offset - limit)}{params}"
    if by_query:
        return canonical(JSONResponse(out), f"{b}?limit={limit}&offset={offset}{params}")
    return out


@deref.get("/resource/{the_id:path}")
async def dereference(the_id: str, request: Request, view: str | None = None):
    """The SCTA URI itself. 200 with the negotiated representation; no redirect. `view` is also forwarded
    to the HTML client (with the other query parameters), where `concise` asks for its data view."""
    the_id = the_id.strip("/")
    concise = _concise(view)
    accept = request.headers.get("accept")
    fmt = negotiate(accept, html=True)
    if fmt is None:
        raise HTTPException(406, "acceptable: text/html, " + ", ".join(FORMATS.values()) + ", application/json")
    if fmt == "html":
        r = await _html(request, the_id, concise)
    else:
        media = next((m for m, f in MEDIA.items() if f == fmt and m in (accept or "")), None)
        r = await run_in_threadpool(_describe, request, the_id, fmt, media, concise)  # SPARQL: not on the event loop
        r.headers["Content-Location"] = _api_url(request, the_id, fmt, concise)
    r.headers["Vary"] = "Accept"
    return r


async def _html(request: Request, the_id: str, concise: bool = False) -> Response:
    if not config.HTML_ORIGIN:
        try:
            title = ((await run_in_threadpool(resource.jsonld, the_id)).get("dc:title") or [the_id])[0]
        except NotFound:
            raise HTTPException(404, f"no SCTA resource {the_id}") from None
        links = "".join(f'<li><a href="{_api_url(request, the_id, f)}">{m}</a></li>' for f, m in FORMATS.items())
        return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>{_esc(title)}</title>"
                            f"<h1>{_esc(title)}</h1><p>No HTML client is configured (SCTA_HTML_ORIGIN). "
                            f"The description:</p><ul>{links}</ul>",
                            headers={"Link": _alternates(request, the_id, concise)})
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.get(f"{config.HTML_ORIGIN.rstrip('/')}/resource/{the_id}",
                                 params=dict(request.query_params),
                                 headers={"X-Forwarded-Host": request.headers.get("x-forwarded-host", request.url.netloc),
                                          "X-Forwarded-Proto": request.headers.get("x-forwarded-proto", request.url.scheme),
                                          "Accept": "text/html"})
    except httpx.HTTPError:
        raise HTTPException(502, "the HTML catalogue (SCTA_HTML_ORIGIN) is unreachable; the data is at "
                                 + _api_url(request, the_id)) from None
    return Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "text/html"),
                    headers={"Link": _alternates(request, the_id, concise)})


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
