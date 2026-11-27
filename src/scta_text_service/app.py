"""HTTP layer.

- The SCTA text API, at `/` and `/texts/{id}`. Deployed behind `https://scta.info/api/text/v1`, with
  Traefik stripping that prefix (the same pattern as scta-interpretation at /api/interpretation/v1).
- The legacy eXist routes at their old paths (`/exist/apps/scta-app/...`), for a Traefik rule on
  exist.scta.info.
- DTS: later.
"""

import csv
import io
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from . import config, legacy, nav, text
from .resolve import NotFound, resolve

app = FastAPI(title="SCTA text service")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"])

FORMATS = {"json": "application/json", "csv": "text/csv", "txt": "text/plain", "xml": "application/tei+xml"}


@app.get("/health")
def health():
    return {"ok": True}


def base_url(request: Request) -> str:
    if config.PUBLIC_BASE:
        return config.PUBLIC_BASE.rstrip("/")
    h = request.headers
    scheme = h.get("x-forwarded-proto", request.url.scheme)
    host = h.get("x-forwarded-host", h.get("host", request.url.netloc))
    return f"{scheme}://{host}{h.get('x-forwarded-prefix', '').rstrip('/')}"


@app.get("/")
def index(request: Request):
    base = base_url(request)
    return {
        "service": "SCTA text API",
        "version": "v1",
        "description": "The text of any SCTA resource (work, collection, item, division, paragraph; expression, "
                       "manifestation or transcription), by its SCTA id. An expression means its canonical "
                       "transcription. The text is returned as a list of units (paragraphs), each with its SCTA id.",
        "texts": f"{base}/texts/{{id}}{{?format,profile,quotes,punctuation}}",
        "nav": f"{base}/nav/{{id}}{{?children}}",
        "examples": [f"{base}/nav/scta",
                     f"{base}/nav/plaoulcommentary",
                     f"{base}/nav/plaoulcommentary?children=items",
                     f"{base}/texts/plaoulcommentary?format=csv",
                     f"{base}/texts/lectio1/reims/transcription",
                     f"{base}/texts/l1-cpspfs?format=txt&punctuation=strip"],
        "parameters": {
            "format": {"values": list(FORMATS), "default": "json (or from the Accept header)"},
            "profile": {"values": text.PROFILES, "default": "plain"},
            "quotes": {"values": ["include", "exclude"], "default": "include"},
            "punctuation": {"values": ["keep", "strip"], "default": "keep"},
            "children (nav)": {"values": {"parts": "the direct parts, in order",
                                          "items": "every structure item of a work or collection",
                                          "expressions": "every work (expression) of a work group, e.g. /nav/scta"},
                               "default": "parts"},
        },
    }


def _format(fmt: str | None, accept: str) -> str:
    if fmt:
        if fmt not in FORMATS:
            raise HTTPException(400, f"unknown format {fmt!r}; use one of {', '.join(FORMATS)}")
        return fmt
    for name, media in FORMATS.items():
        if media in accept or (name == "xml" and "application/xml" in accept):
            return name
    return "json"


@app.get("/texts/{the_id:path}")
def texts(
    the_id: str,
    request: Request,
    format: str | None = None,
    profile: str = "plain",
    quotes: Literal["include", "exclude"] = "include",
    punctuation: Literal["keep", "strip"] = "keep",
):
    fmt = _format(format, request.headers.get("accept", ""))
    try:
        res = resolve(the_id)
    except NotFound as e:
        raise HTTPException(404, f"no SCTA expression, manifestation or transcription {e}") from None
    if not res.units:
        raise HTTPException(404, f"{the_id} resolves to no documents (transcription: {res.transcription or 'none'})")

    if fmt == "xml":
        try:
            return Response(text.xml(res), media_type=FORMATS["xml"])
        except FileNotFoundError as e:
            raise HTTPException(404, f"element not found in {e}") from None

    try:
        result = text.units(res, text.TextOptions(profile, quotes == "include", punctuation == "keep"))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None

    if fmt == "txt":
        return PlainTextResponse("".join(u.text + "\n" for u in result.units))
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["id", "toplevel", "item", "transcription", "text"])
        for u in result.units:
            w.writerow([u.id, res.toplevel, u.item, u.transcription, u.text])
        return Response(buf.getvalue(), media_type="text/csv; charset=utf-8")
    return JSONResponse({
        "id": res.id,
        "type": res.kind,
        "structureType": res.structure_type,
        "toplevel": res.toplevel,
        "transcription": res.transcription,
        "profile": profile,
        "options": {"quotes": quotes, "punctuation": punctuation},
        "units": [{"id": u.id, "item": u.item, "transcription": u.transcription, "text": u.text,
                   **({"temporaryId": True} if u.tmp_id else {})} for u in result.units],
        **({"missing": result.missing} if result.missing else {}),
    })


def _entry(n: nav.Node, base: str) -> dict:
    e = {"id": n.id, "title": n.title, "type": n.type}
    if n.structure_type:
        e["structureType"] = n.structure_type
    if n.level is not None:
        e["level"] = n.level
    if n.canonical:
        e["canonical"] = True
    e["nav"] = f"{base}/nav/{n.id}"
    if n.type in nav.TEXT_TYPES:
        e["text"] = f"{base}/texts/{n.id}"
    return e


@app.get("/nav/{the_id:path}")
def navigation(the_id: str, request: Request,
               children: Literal["parts", "items", "expressions"] = "parts"):
    the_id = the_id.strip("/")
    base = base_url(request)
    try:
        node = nav.node(the_id)
    except NotFound:
        raise HTTPException(404, f"no SCTA resource {the_id}") from None
    out = _entry(node, base)
    p = nav.parent(the_id)
    out["parent"] = _entry(p, base) if p else None
    out["childrenType"] = children
    out["children"] = [_entry(c, base) for c in nav.children(the_id, children)]
    vs = nav.versions(the_id, node.type)
    if vs:
        out["manifestations" if node.type == "expression" else "transcriptions"] = [_entry(v, base) for v in vs]
    return out


# --- legacy eXist routes ---------------------------------------------------------------------

EXIST = "/exist/apps/scta-app"


@app.get(EXIST + "/csv/{transcription_id:path}", response_class=PlainTextResponse)
def legacy_csv(transcription_id: str, quote: str = "true", pct: str = "false", format: str = "json"):
    return legacy.csv(transcription_id, quote, pct, format)


@app.get(EXIST + "/doc/csv-canonical.xq", response_class=PlainTextResponse)
def legacy_csv_canonical(eid: str = Query("plaoulreportatio"), quote: str = "true", pct: str = "false",
                         format: str = "json"):
    return legacy.csv_canonical(eid, quote, pct, format)
