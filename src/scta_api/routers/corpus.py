"""The SCTA corpus API, v1: the texts as a body of texts.

/api/corpus/v1/texts/{id} (the text), /api/corpus/v1/nav/{id} (the structure) and /api/corpus/v1/views/{view}/{id}
(prepared conversions, e.g. `tree`); /search; /locate (where a recorded passage is in a text, `locate.py`).
`?resource=<id or IRI>` is an alternative to the id in the path (docs/api-design.md, rule 8).
(Was the "text API" at /api/text/v1 until 2026-11-27; renamed before anything depended on it.)
"""

import csv
import io
import json
from itertools import chain
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field, model_validator

import sqlite3
from pathlib import Path

from .. import config, locate, nav, search, text, tree
from ..resolve import NotFound, resolve
from ..web import OtherIRI, canonical, in_pieces, origin, require_texts, resource_id

PREFIX = "/api/corpus/v1"
router = APIRouter(prefix=PREFIX, tags=["corpus"])

FORMATS = {"json": "application/json", "csv": "text/csv", "txt": "text/plain", "xml": "application/tei+xml"}


def base(request: Request) -> str:
    return origin(request) + PREFIX


@router.get("/")
def index(request: Request):
    b = base(request)
    return {
        "service": "SCTA corpus API",
        "version": "v1",
        "description": "The text of any SCTA resource (work, collection, item, division, paragraph; expression, "
                       "manifestation or transcription), by its SCTA id. An expression means its canonical "
                       "transcription. The text is returned as a list of units (paragraphs), each with its SCTA id.",
        "docs": f"{b}/docs",
        "texts": f"{b}/texts/{{id}}{{?format,profile,quotes,punctuation}}",
        "search": f"{b}/search{{?q,target,title,within,workGroup,author,expressionType,sort,limit,offset,context,facets,facetLimit,questionFilter}}",
        "nav": f"{b}/nav/{{id}}{{?children}}",
        "locate": f"{b}/locate (POST: where recorded passages are in a text, after corrections or in another witness)",
        "views": f"{b}/views (prepared conversions of the TEI, e.g. {b}/views/tree/{{id}})",
        "query form": f"{b}/texts{{?resource,...}} and {b}/nav{{?resource,children}}: resource is an SCTA id or "
                      "a full IRI (http://scta.info/resource/...); the answer names the path form as canonical",
        "examples": [f"{b}/nav/scta",
                     f"{b}/nav/plaoulcommentary",
                     f"{b}/nav/plaoulcommentary?children=items",
                     f"{b}/texts/plaoulcommentary?format=csv",
                     f"{b}/texts/lectio1/reims/transcription",
                     f"{b}/texts/l1-cpspfs?format=txt&punctuation=strip"],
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


def _named(the_id: str, named: str | None) -> tuple[str, bool]:
    try:
        return resource_id(the_id, named)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except OtherIRI as e:
        raise HTTPException(404, f"not an SCTA resource IRI (http://scta.info/resource/...): {e}") from None


def _canonical_url(request: Request, route: str, the_id: str) -> str:
    """The path form of a ?resource= request, with its other query parameters."""
    params = urlencode([(k, v) for k, v in request.query_params.multi_items() if k != "resource"])
    return f"{base(request)}/{route}/{the_id}" + (f"?{params}" if params else "")


def _format(fmt: str | None, accept: str) -> str:
    if fmt:
        if fmt not in FORMATS:
            raise HTTPException(400, f"unknown format {fmt!r}; use one of {', '.join(FORMATS)}")
        return fmt
    for name, media in FORMATS.items():
        if media in accept or (name == "xml" and "application/xml" in accept):
            return name
    return "json"


# Each route has two operations: the id in the path (canonical), and ?resource= (an alternative), as separate
# functions so the OpenAPI docs show each form with its own required parameter.

@router.get("/texts/{the_id:path}")
def texts(
    the_id: str,
    request: Request,
    format: str | None = None,
    profile: str = "plain",
    quotes: Literal["include", "exclude"] = "include",
    punctuation: Literal["keep", "strip"] = "keep",
):
    """The text of the resource named by the id in the path (the canonical form)."""
    the_id, _ = _named(the_id, request.query_params.get("resource"))
    return _texts(the_id, request, format, profile, quotes, punctuation)


@router.get("/texts")
def texts_by_query(
    request: Request,
    named: str = Query(..., alias="resource", description="An SCTA id (lectio1) or a full IRI (http://scta.info/resource/lectio1). The answer names the path form as canonical."),
    format: str | None = None,
    profile: str = "plain",
    quotes: Literal["include", "exclude"] = "include",
    punctuation: Literal["keep", "strip"] = "keep",
):
    """The same, with the resource named in ?resource=."""
    the_id, _ = _named("", named)
    return canonical(_texts(the_id, request, format, profile, quotes, punctuation),
                     _canonical_url(request, "texts", the_id))


def _texts(the_id: str, request: Request, format: str | None, profile: str, quotes: str, punctuation: str):
    require_texts()
    fmt = _format(format, request.headers.get("accept", ""))
    try:
        seg = text.parse_segment(the_id)
    except text.SegmentError as e:
        raise HTTPException(400, str(e)) from None
    if seg:
        return _segment(seg, the_id, fmt, profile, quotes, punctuation)
    try:
        res = resolve(the_id)
    except NotFound as e:
        raise HTTPException(404, f"no SCTA expression, manifestation or transcription {e}") from None
    if not res.units:
        raise HTTPException(404, f"{the_id} resolves to no documents (transcription: {res.transcription or 'none'})")

    if fmt == "xml":
        try:
            return in_pieces(text.xml(res), FORMATS["xml"])
        except FileNotFoundError as e:
            raise HTTPException(404, f"element not found in {e}") from None

    missing: list[str] = []
    try:
        documents = text.iter_units(res, text.TextOptions(profile, quotes == "include", punctuation == "keep"), missing)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None

    if fmt == "txt":
        return in_pieces(("".join(u.text + "\n" for u in units) for units in documents), "text/plain; charset=utf-8")
    if fmt == "csv":
        return in_pieces(_csv_pieces(res, documents), "text/csv; charset=utf-8")
    return in_pieces(_json_pieces({
        "id": res.id,
        "type": res.kind,
        "structureType": res.structure_type,
        "toplevel": res.toplevel,
        "transcription": res.transcription,
        "profile": profile,
        "options": {"quotes": quotes, "punctuation": punctuation},
    }, documents, missing), FORMATS["json"])


def _csv_pieces(res, documents):
    def rows(values) -> str:
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows(values)
        return buf.getvalue()

    yield rows([["id", "toplevel", "item", "transcription", "text"]])
    for units in documents:
        yield rows([u.id, res.toplevel, u.item, u.transcription, u.text] for u in units)


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))  # as JSONResponse writes it


def _json_pieces(head: dict, documents, missing: list[str]):
    """`head` with "units" (a document's at a time) and, once all are read, "missing"."""
    yield _json(head)[:-1] + ',"units":['
    first = True
    for units in documents:
        if units:
            yield ("" if first else ",") + _json([
                {"id": u.id, "item": u.item, "transcription": u.transcription, "text": u.text,
                 **({"temporaryId": True} if u.tmp_id else {})} for u in units])[1:-1]
            first = False
    yield "]" + (f',"missing":{_json(missing)}' if missing else "") + "}"


def _segment(seg: "text.Segment", the_id: str, fmt: str, profile: str, quotes: str, punctuation: str):
    """A segment id `<paragraph id>@<start>-<end>`: those words of the paragraph, by the word rule. A range that
    runs past the paragraph's end is shortened to its last word: JSON says so, and every format has the range
    actually returned in the `SCTA-Segment` header."""
    try:
        res = resolve(seg.paragraph)
    except NotFound as e:
        raise HTTPException(404, f"no SCTA expression, manifestation or transcription {e}") from None
    if res.structure_type != "structureBlock":
        raise HTTPException(400, f"{seg.paragraph} is a {res.structure_type or res.kind}, not a paragraph: word ranges "
                                 "(<paragraph id>@<start>-<end>) name words of one paragraph")
    if fmt == "xml":
        raise HTTPException(400, "a segment has no XML of its own: ask for the paragraph's XML, or format=json/txt/csv")
    try:
        result = text.units(res, text.TextOptions(profile, quotes == "include", True))
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    if not result.units:
        raise HTTPException(404, f"{seg.paragraph} resolves to no documents (transcription: {res.transcription or 'none'})")
    unit = result.units[0]
    try:
        c = text.cut(unit.text, seg, punctuation == "keep")
    except text.SegmentError as e:
        raise HTTPException(404, str(e)) from None
    headers = {"SCTA-Segment": c.segment.id}
    if fmt == "txt":
        return PlainTextResponse(c.text + "\n", headers=headers)
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["id", "toplevel", "item", "transcription", "text"])
        w.writerow([c.segment.id, res.toplevel, unit.item, unit.transcription, c.text])
        return Response(buf.getvalue(), media_type="text/csv; charset=utf-8", headers=headers)
    return JSONResponse({
        "id": seg.id,
        "type": "segment",
        "paragraph": res.id,
        "toplevel": res.toplevel,
        "transcription": res.transcription,
        "profile": profile,
        "options": {"quotes": quotes, "punctuation": punctuation},
        "segment": {"requested": f"{seg.start}-{seg.end}", "range": f"{c.segment.start}-{c.segment.end}",
                    "words": c.words, **({"shortened": True} if c.shortened else {})},
        "units": [{"id": c.segment.id, "item": unit.item, "transcription": unit.transcription, "text": c.text}],
    }, headers=headers)


class RecordedPassage(BaseModel):
    """Words of one paragraph, as they were recorded: a range, the words themselves, or (best) both, with the words
    around them."""
    source: str = Field(description="The paragraph they were counted in: a transcription "
                                    "(l1-eipdlt/reims/transcription), manifestation or expression; an id or IRI.")
    start: int | None = Field(None, ge=1, description="First word, counted from 1.")
    end: int | None = Field(None, ge=1, description="Last word (included); by default the same as start.")
    exact: str | None = Field(None, max_length=20_000, description="The words.")
    prefix: str | None = Field(None, max_length=1000, description="The words before them (five are used). Empty: "
                                                                  "nothing comes before.")
    suffix: str | None = Field(None, max_length=1000, description="The words after them.")

    @model_validator(mode="after")
    def _enough(self):
        if self.start is None and not (self.exact or "").strip():
            raise ValueError("give start (and end), or exact, or both")
        if self.end is None:
            self.end = self.start
        elif self.start is None or self.end < self.start:
            raise ValueError("the range is start to end, words counted from 1")
        return self


class LocateRequest(BaseModel):
    in_: str = Field(alias="in", description="The text being shown: a paragraph, division or item (a question, a "
                                             "lecture), in one witness or, for an expression, its canonical text.")
    passages: list[RecordedPassage] = Field(max_length=200)


@router.post("/locate")
def locate_passages(body: LocateRequest):
    """Where recorded passages are in the text being shown: after the text was corrected, or in another witness of it.
    One answer per passage, in order, with a `status`: `same`, `moved` (the same words at another range), `different`
    (the same place reads otherwise), `omitted` (nothing is there; `after` is the word it would follow) or `lost`."""
    require_texts()
    the_id, _ = _named("", body.in_)
    try:
        shown = locate.Shown(the_id)
    except NotFound as e:
        raise HTTPException(404, f"no SCTA expression, manifestation or transcription {e}") from None
    res = shown.resolution
    if res.structure_type == "structureCollection":
        raise HTTPException(400, f"{the_id} is a collection: ask for an item, division or paragraph of it")
    if not shown.paragraphs:
        raise HTTPException(404, f"{the_id} resolves to no text (transcription: {res.transcription or 'none'})")
    out = []
    for p in body.passages:
        source, _ = _named("", p.source)
        place = shown.locate(locate.Passage(source, p.start, p.end, p.exact, p.prefix, p.suffix))
        out.append({k: v for k, v in vars(place).items() if v is not None})
    return {"in": the_id, "transcription": res.transcription, "passages": out}


VIEWS = {
    "tree": {"version": tree.VERSION,
             "description": "The TEI as a JSON tree of elements and text, without lb/cb/pb (text around a break "
                            "joined): an array of top nodes, one per document part in reading order. The shape of "
                            "eXist's tei-to-json.xq, with its bugs fixed (docs/api-design.md)."},
}


@router.get("/views")
def views(request: Request):
    """The prepared conversions (views) of the TEI this API offers."""
    b = base(request)
    return {"views": [{"name": k, **v, "url": f"{b}/views/{k}/{{id}}", "example": f"{b}/views/{k}/lectio1"}
                      for k, v in VIEWS.items()],
            "see also": f"{origin(request)}/api/lines/v1 (the texts line by line on the page images)"}


@router.get("/views/tree/{the_id:path}")
def view_tree(the_id: str, request: Request):
    """The `tree` view of the resource named by the id in the path (the canonical form)."""
    the_id, _ = _named(the_id, request.query_params.get("resource"))
    return _view_tree(the_id)


@router.get("/views/tree")
def view_tree_by_query(request: Request, named: str = Query(..., alias="resource", description="An SCTA id (lectio1) or a full IRI (http://scta.info/resource/lectio1). The answer names the path form as canonical.")):
    """The same, with the resource named in ?resource=."""
    the_id, _ = _named("", named)
    return canonical(_view_tree(the_id), _canonical_url(request, "views/tree", the_id))


def _view_tree(the_id: str) -> Response:
    require_texts()
    try:
        res = resolve(the_id)
    except NotFound as e:
        raise HTTPException(404, f"no SCTA expression, manifestation or transcription {e}") from None
    pieces = tree.view(res)
    first = next(pieces, None)
    if first is None:
        raise HTTPException(404, f"{the_id} resolves to no TEI (transcription: {res.transcription or 'none'})")
    return in_pieces(chain([first], pieces), "application/json")


def _entry(n: nav.Node, b: str) -> dict:
    e = {"id": n.id, "title": n.title, "type": n.type}
    if n.structure_type:
        e["structureType"] = n.structure_type
    if n.level is not None:
        e["level"] = n.level
    if n.canonical:
        e["canonical"] = True
    if n.authors:
        e["authors"] = [{"id": a, "title": t} for a, t in n.authors]
    if n.question_title:
        e["questionTitle"] = n.question_title
    e["nav"] = f"{b}/nav/{n.id}"
    if n.type in nav.TEXT_TYPES:
        e["text"] = f"{b}/texts/{n.id}"
    return e


@router.get("/nav/{the_id:path}")
def navigation(the_id: str, request: Request, children: Literal["parts", "items", "expressions"] = "parts"):
    """The structure around the resource named by the id in the path (the canonical form)."""
    the_id, _ = _named(the_id, request.query_params.get("resource"))
    return _navigation(the_id, request, children)


@router.get("/nav")
def navigation_by_query(request: Request, named: str = Query(..., alias="resource", description="An SCTA id (lectio1) or a full IRI (http://scta.info/resource/lectio1). The answer names the path form as canonical."),
                        children: Literal["parts", "items", "expressions"] = "parts"):
    """The same, with the resource named in ?resource=."""
    the_id, _ = _named("", named)
    return canonical(JSONResponse(_navigation(the_id, request, children)), _canonical_url(request, "nav", the_id))


def _navigation(the_id: str, request: Request, children: str) -> dict:
    b = base(request)
    try:
        node = nav.node(the_id)
    except NotFound:
        raise HTTPException(404, f"no SCTA resource {the_id}") from None
    out = _entry(node, b)
    p = nav.parent(the_id)
    out["parent"] = _entry(p, b) if p else None
    out["ancestors"] = [_entry(a, b) for a in nav.ancestors(the_id)]
    out["childrenType"] = children
    out["children"] = [_entry(c, b) for c in nav.children(the_id, children)]
    vs = nav.versions(the_id, node.type)
    if vs:
        out["manifestations" if node.type == "expression" else "transcriptions"] = [_entry(v, b) for v in vs]
    return out


# --- search (PROTOTYPE, branch search; design: docs/search.md) ---------------------------------------------


@router.get("/search")
def search_texts(
    q: str = Query("", description='FTS5 syntax: words (all must occur), "phrases", prefix*, OR, NOT, '
                                   'NEAR(a b, 5), ^ before a word or "phrase" that must come first. Words are '
                                   'matched normalized (vel = uel, caelum = celum). Required except with '
                                   'target=incipits and a title.'),
    within: list[str] = Query([], description="A work, any part of one, or a paragraph (repeatable: any of them)."),
    workGroup: list[str] = Query([], description="A work group, e.g. sententiae (repeatable)."),
    author: list[str] = Query([], description="An author id, e.g. peter-plaoul (repeatable)."),
    expressionType: list[str] = Query([], description="A specific expression type, e.g. liber1-distinctio17 "
                                                       "(repeatable)."),
    target: Literal["paragraphs", "questions", "incipits"] = Query(
        "paragraphs", description="What q searches: the text (paragraphs), the question titles (each result a "
                                  "question or article, with its paragraph count and where q is in its title), or "
                                  "the incipits (each result a division with an incipit, e.g. a law: its incipit, "
                                  "citation (longTitle) and the question titles above it)."),
    title: str = Query("", description="target=incipits only: words that must occur in a question title above "
                                       "the incipit (e.g. de pactis), same syntax as q."),
    sort: Literal["relevance", "text", "alphabetical"] = Query(
        "relevance", description="relevance; text (the order of the texts, within one work for paragraphs); "
                                 "alphabetical (by the title or incipit; target=questions or incipits only)."),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    context: int = Query(10, ge=0, le=50, description="Words shown before and after each hit."),
    facets: str = Query("", description="Comma-separated: author, work, workGroup, question, expressionType, within "
                                        "(the parts one level below a single `within`). Each facet: the number of "
                                        "distinct values and the values by count; all but within and question "
                                        "in full, those two cut to facetLimit."),
    facetLimit: int = Query(50, ge=0, description="Values sent for within and question (0: all)."),
    questionFilter: str = Query("", description="Only the question facet's values whose title contains these "
                                                "words (e.g. utrum deus possit)."),
):
    """Full-text search of the canonical paragraphs. Each result is a paragraph with its hits; each hit has a
    word range, `<pid>@<start>-<end>`, counted by the word rule (1-based, both ends included)."""
    if not config.SEARCH_INDEX or not Path(config.SEARCH_INDEX).is_file():
        raise HTTPException(503, "the search index isn't built yet; try again later", headers={"Retry-After": "600"})
    db = sqlite3.connect(f"file:{config.SEARCH_INDEX}?mode=ro", uri=True)
    try:
        return search.search(db, q, {"within": within, "workGroup": workGroup, "author": author,
                                     "expressionType": expressionType},
                             sort=sort, limit=limit, offset=offset, context=context,
                             facets=tuple(f.strip() for f in facets.split(",") if f.strip()), facet_limit=facetLimit,
                             question_filter=questionFilter, target=target, title=title)
    except search.QueryError as e:
        raise HTTPException(400, str(e)) from None
    finally:
        db.close()
