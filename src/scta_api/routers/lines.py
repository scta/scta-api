"""The SCTA lines API, v1: the codices' material hierarchy (codex -> surface -> line), from the line index.

Design and decisions: docs/lines-redesign.md (D5: a separate API; "Step 3: the lines API"). JSON only, except
`/lines/.../image`, which redirects to the IIIF Image API. Boxes are `[x, y, w, h]` in canvas coordinates.
"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from .. import lines, search
from ..web import origin

PREFIX = "/api/lines/v1"
router = APIRouter(prefix=PREFIX, tags=["lines"])

PAD = Query(lines.DEFAULT_PAD, ge=0, le=1000, description="Padding around image crops, in image pixels.")


def _run(fn, *args, **kw):
    try:
        with lines.connect() as db:
            return fn(db, *args, **kw)
    except lines.Unavailable as e:
        raise HTTPException(503, str(e), headers={"Retry-After": "600"}) from None
    except lines.NotFound as e:
        raise HTTPException(404, str(e)) from None
    except (ValueError, search.QueryError) as e:
        raise HTTPException(400, str(e)) from None


@router.get("/")
def index(request: Request):
    b = origin(request) + PREFIX
    return {
        "service": "SCTA lines API",
        "version": "v1",
        "description": "The SCTA's codices by page and line: where each line is on the page image (boxes in canvas "
                       "coordinates, IIIF), what it says (from the witness's TEI transcription), which words of which "
                       "paragraph are on it, and where a paragraph or a range of its words is on the pages. A line is "
                       "<codex>/<page>/<n>, n being the TEI's lb n. Built nightly from scta-coordinates and scta-texts.",
        "docs": f"{b}/docs",
        "codices": f"{b}/codices",
        "codex": f"{b}/codices/{{codex}}",
        "report": f"{b}/codices/{{codex}}/report{{?kind}}",
        "surface": f"{b}/surfaces/{{codex}}/{{page}}{{?pad}}",
        "line": f"{b}/lines/{{codex}}/{{page}}/{{n}}{{?pad}}",
        "line image": f"{b}/lines/{{codex}}/{{page}}/{{n}}/image{{?through,pad,width}}",
        "zones": f"{b}/zones/{{paragraph}}/{{witness}}{{@first-last}}{{?pad}}",
        "search": f"{b}/search{{?q,codex,codexType,region,dateFrom,dateTo,facets,facetLimit,limit,offset,pad}}",
        "examples": [f"{b}/codices/cod-d04s02", f"{b}/surfaces/cod-d04s02/2r", f"{b}/lines/cod-d04s02/2r/1",
                     f"{b}/lines/cod-d04s02/2r/1/image?through=3", f"{b}/zones/ddsliv-b1omap-d1e560/cod-d04s02",
                     f"{b}/zones/ddsliv-b1omap-d1e560/cod-d04s02@10-20", f"{b}/search?q=sacramentum&codex=cod-d04s02",
                     f"{b}/search?q=quod&codexType=manuscript&facets=codex,region,century&limit=0"],
    }


@router.get("/codices")
def codices():
    """Every codex in the line index, with its pages, lines, lines with text (matched), witnesses and problems."""
    return {"codices": _run(lines.codices)}


@router.get("/codices/{codex}")
def codex(codex: str):
    """A codex's surfaces in order (lines, lines with text, problems), its items and its problem counts by kind."""
    return _run(lines.codex, codex)


@router.get("/codices/{codex}/report")
def report(codex: str, kind: str | None = None):
    """Where the TEI and the page geometry disagree: the to-do list of data to fix, by kind."""
    return _run(lines.report, codex, kind)


@router.get("/surfaces/{codex}/{page}")
def surface(codex: str, page: str, pad: int = PAD):
    """A page: its canvas and image, and every line (box, text, image crop), by line number."""
    return _run(lines.surface, codex, page, pad=pad)


@router.get("/lines/{codex}/{page}/{n}")
def line(codex: str, page: str, n: int, pad: int = PAD):
    """One line: its box, text, image crop, the words of each paragraph on it (as segment ids), and the lines
    before and after it."""
    return _run(lines.line, codex, page, n, pad=pad)


@router.get("/lines/{codex}/{page}/{n}/image")
def line_image(codex: str, page: str, n: int, pad: int = PAD,
               through: int | None = Query(None, ge=1, description="Last line of a range on the same page."),
               width: int | None = Query(None, ge=1, le=5000, description="Width of the image, in pixels.")):
    """A redirect (302) to the IIIF image of the line (or lines n..through)."""
    return RedirectResponse(_run(lines.line_image, codex, page, n, through, pad=pad, width=width), status_code=302)


@router.get("/zones/{the_id:path}")
def zones(request: Request, the_id: str, pad: int = PAD):
    """Where a paragraph, or a range of its words, is on the pages of a witness: its zones, each a run of lines on
    one surface and column, with their union box and image. `<paragraph>/<witness>@<first>-<last>` counts words as
    `/api/corpus/v1/texts/<paragraph>/<witness>` does. With a paragraph id alone, the witnesses that have lines, each with its codex's title."""
    the_id = the_id.strip("/")
    if "/" not in the_id:
        ws = _run(lines.witnesses, the_id)
        if not ws:
            raise HTTPException(404, f"no lines for paragraph {the_id} in any witness")
        b = origin(request) + PREFIX
        return {"paragraph": the_id,
                "witnesses": [{"witness": w["witness"], "title": w["title"], "zones": f"{b}/zones/{the_id}/{w['witness']}"}
                              for w in ws]}
    try:
        pid, witness, start, end = lines.parse_zone_id(the_id)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return _run(lines.zones, pid, witness, start, end, pad=pad)


@router.get("/search")
def search_lines(q: str = Query(..., description='Words to find in a line. "a phrase", prefix*, OR, NOT, as in '
                                                 "the corpus search; spelling normalized (v = u, j = i, ae = e)."),
                 codex: str | None = Query(None, description="Only in this codex."),
                 codexType: Literal["manuscript", "book"] | None = Query(None, description="Only in manuscripts, or "
                                                                                           "only in printed books."),
                 region: list[str] = Query([], description="Only in codices from this region (repeatable): a region "
                                                           "of the cdf-schema list, e.g. France, or unplaced."),
                 dateFrom: int | None = Query(None, description="Only in codices whose date range reaches this year "
                                                                "or later (undated codices are left out)."),
                 dateTo: int | None = Query(None, description="Only in codices whose date range starts in this year "
                                                              "or earlier (undated codices are left out)."),
                 facets: str = Query("", description="Comma-separated: codex, codexType, region, century. Each: the "
                                                     "number of distinct values and the values by count of lines, as "
                                                     "in the corpus search; codex is cut to facetLimit."),
                 facetLimit: int = Query(50, ge=0, description="Values sent for the codex facet (0: all)."),
                 limit: int = Query(20, ge=0, le=200, description="Lines returned; 0 for the total and facets only."),
                 offset: int = Query(0, ge=0), pad: int = PAD):
    """Lines whose text matches, in codex and page order, each with its box and image. A word broken across two
    lines is found on neither (the line text is as the page has it). A codex's type, date and place come from its
    CDF (see /codices); the date and place filters use the years and region parsed from them."""
    return _run(lines.search_lines, q, codex, limit=limit, offset=offset, pad=pad, codex_type=codexType,
                regions=region, date_from=dateFrom, date_to=dateTo,
                facets=tuple(f.strip() for f in facets.split(",") if f.strip()), facet_limit=facetLimit)
