"""The SCTA citations API, v1: the quotations and references in the SCTA texts and what they cite, by word range.

/from/{id}: the citations made within a resource (a paragraph up to a whole work), each with the source it cites.
/to/{id}: the citations of a resource, or of a word range of a paragraph (`<pid>@<start>-<end>`), each with the
passage that makes it. Both can be counted by the other end (`group=`).
/export: all of them at once, with the divisions above each paragraph, for clients that build something from the whole.
From the citations index
(citations_index.py), a copy of what the graph says, rebuilt after each nightly build: SPARQL gives the same data.
User docs: docs/citations-api.md.
"""

import csv
import io
import json
from itertools import batched
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .. import citations_index as idx
from ..text import SegmentError, parse_segment
from ..web import OtherIRI, canonical, origin, resource_id

PREFIX = "/api/citations/v1"
router = APIRouter(prefix=PREFIX, tags=["citations"])

MAX_LIMIT = 5000
Kind = Literal["quote", "ref"]
Group = Literal["paragraph", "work"]
Format = Literal["json", "csv"]

CSV_COLUMNS = ["element", "kind", "text", "citation", "citing_paragraph", "citing_title", "citing_work",
               "citing_author", "cited_id", "cited_start", "cited_end", "cited_title", "cited_work", "cited_author"]


@router.get("/")
def index(request: Request):
    b = origin(request) + PREFIX
    return {
        "service": "SCTA citations API",
        "version": "v1",
        "description": "The quotations and references in the SCTA texts (their <quote> and <ref> elements with a "
                       "source) and what each cites, down to the word range of the cited paragraph. A copy of what "
                       "the SCTA graph says (the same data is in SPARQL), rebuilt after each nightly build.",
        "docs": f"{b}/docs",
        "from": f"{b}/from/{{id}}{{?kind,cited_within,group,limit,offset,format}}",
        "to": f"{b}/to/{{id or pid@start-end}}{{?kind,citing_within,match,group,limit,offset,format}}",
        "export": f"{b}/export",
        "examples": [f"{b}/from/pg-b1q2",
                     f"{b}/from/pg-b1q2?group=work",
                     f"{b}/to/pll1d1c1-vanspv",
                     f"{b}/to/pll1d1c1-vanspv@1-20?match=overlap",
                     f"{b}/to/bible-Icor13?group=work",
                     f"{b}/from/graciliscommentary?cited_within=bible&format=csv"],
    }


@router.get("/health")
def health():
    """The number of citations served (503 before the first index is built)."""
    return {"status": "ok", "citations": _run(idx.count)}


def _run(fn, *args):
    try:
        return fn(*args)
    except idx.Unavailable as e:
        raise HTTPException(503, str(e), headers={"Retry-After": "120"}) from None


def _named(the_id: str, named: str | None) -> tuple[str, bool]:
    try:
        return resource_id(the_id, named)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except OtherIRI as e:
        raise HTTPException(404, f"not an SCTA resource IRI (http://scta.info/resource/...): {e}") from None


def _flat(c: dict) -> list:
    g, d = c["citing"], c["cited"]
    return [c["element"], c["kind"], c["text"], c["citation"], g["paragraph"], g["title"], g["work"],
            g["author_title"], d["id"], d["start"], d["end"], d["title"], d["work"], d["author_title"]]


def _answer(request: Request, query: idx.Query, about: dict, group: str | None, by: str | None, limit: int,
            offset: int, fmt: str, the_id: str, route: str, named: bool):
    if group:
        items, total = _run(query.groups, by, limit, offset)
    else:
        items, total = _run(query.page, limit, offset)
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        if group:
            w.writerow(["id", "title", "count"])
            w.writerows([i["id"], i["title"], i["count"]] for i in items)
        else:
            w.writerow(CSV_COLUMNS)
            w.writerows(_flat(c) for c in items)
        resp = Response(buf.getvalue(), media_type="text/csv; charset=utf-8")
    else:
        body = {**about, "total": total, "offset": offset, "limit": limit}
        if offset + len(items) < total:
            params = {k: v for k, v in request.query_params.items() if k != "resource"}
            params["offset"] = str(offset + limit)
            body["next"] = f"{origin(request)}{PREFIX}/{route}/{the_id}?{urlencode(params)}"
        body["groups" if group else "citations"] = items
        resp = JSONResponse(body)
    resp.headers["X-Total-Count"] = str(total)
    if named:
        params = {k: v for k, v in request.query_params.items() if k != "resource"}
        url = f"{origin(request)}{PREFIX}/{route}/{the_id}" + (f"?{urlencode(params)}" if params else "")
        canonical(resp, url)
    return resp


@router.get("/from", include_in_schema=False)
@router.get("/from/{the_id:path}")
def citations_from(
    request: Request,
    the_id: str = "",
    resource: str | None = Query(None, description="An SCTA id or full IRI, instead of the id in the path."),
    kind: Kind | None = Query(None, description="Only quotations (`quote`) or only references (`ref`)."),
    cited_within: str | None = Query(None, description="Only citations of resources within this one (an SCTA "
                                                       "id: a work such as `bible`, a book, a question...)."),
    group: Group | None = Query(None, description="Count the citations by what they cite: by cited `paragraph` "
                                                  "or by cited `work`, most cited first."),
    limit: int = Query(100, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    format: Format = "json",
):
    """The quotations and references made within a resource (a paragraph, a question, a book, a whole work), in
    the order of its text, each with the source it cites and the cited word range when the text gives one."""
    the_id, named = _named(the_id, resource)
    if "@" in the_id:
        raise HTTPException(400, "/from takes a resource, not a word range (the graph doesn't record where a "
                                 "quotation sits in its own paragraph); use the paragraph id")
    q = idx.Query(from_id=the_id, kind=kind, source_within=cited_within)
    by = {"paragraph": "source", "work": "source_work"}.get(group or "")
    return _answer(request, q, {"from": the_id}, group, by, limit, offset, format, the_id, "from", named)


@router.get("/to", include_in_schema=False)
@router.get("/to/{the_id:path}")
def citations_to(
    request: Request,
    the_id: str = "",
    resource: str | None = Query(None, description="An SCTA id or full IRI, instead of the id in the path."),
    kind: Kind | None = Query(None, description="Only quotations (`quote`) or only references (`ref`)."),
    citing_within: str | None = Query(None, description="Only citations made within this resource (an SCTA id: "
                                                        "a work, a book, a question...)."),
    match: Literal["overlap", "within"] = Query("overlap", description="For a word range: `overlap` (default) "
                                                "gives citations whose range shares a word with it, `within` "
                                                "only those whose range lies inside it."),
    group: Group | None = Query(None, description="Count the citations by who makes them: by citing "
                                                  "`paragraph` or by citing `work`, most first."),
    limit: int = Query(100, ge=1, le=MAX_LIMIT),
    offset: int = Query(0, ge=0),
    format: Format = "json",
):
    """The quotations and references of a resource: a paragraph or Bible verse, a word range of a paragraph
    (`<pid>@<start>-<end>`, by the word rule), or anything larger (a question, a book, a work, `bible`), which
    gathers the citations of every part of it. A word range finds only citations that give a range: those that
    cite the whole paragraph are left out."""
    the_id, named = _named(the_id, resource)
    try:
        seg = parse_segment(the_id)
    except SegmentError as e:
        raise HTTPException(400, str(e)) from None
    if seg:
        start, end = seg.start, seg.end
        q = idx.Query(to_id=seg.paragraph, start=start, end=end, within=match == "within", kind=kind,
                      citing_within=citing_within)
        about = {"to": seg.paragraph, "start": start, "end": end, "match": match}
    else:
        q = idx.Query(to_id=the_id, kind=kind, citing_within=citing_within)
        about = {"to": the_id}
    by = {"paragraph": "paragraph", "work": "work"}.get(group or "")
    return _answer(request, q, about, group, by, limit, offset, format, the_id, "to", named)


@router.get("/export", response_class=StreamingResponse,
            responses={200: {"content": {"application/x-ndjson": {}}, "description": "One JSON record per line."}})
def export():
    """Every citation at once, with the works, divisions and paragraphs at both ends, as JSON Lines: one record per
    line, its kind in `record`. The first line is the header (`index`): when the index was built, and how many `group`,
    `expression_type`, `work`, `resource` and `citation` records follow, to check that the download is complete. A resource's `parent` leads to
    the divisions above it."""
    records = _run(idx.export)
    lines = (json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in records)
    return StreamingResponse(("".join(part) for part in batched(lines, 1000)), media_type="application/x-ndjson",
                             headers={"Content-Disposition": 'inline; filename="scta-citations.jsonl"'})
