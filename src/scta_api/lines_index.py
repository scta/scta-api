"""Building the line index: the material hierarchy (codex -> surface -> line) as one SQLite file.

Design and decisions: docs/lines-redesign.md (D1-D7). In short, a line is (surface, n):

- **geometry** from the cleaned PAGE XML in the coordinate repos (`scta/scta-coordinates`, one folder per codex,
  one file per page, the file name = the page id = the surface id in the CDF): line n of a page is its n-th
  `<TextLine>` in document order of the text regions, regions marked image (`custom` containing "image") left out
  (as convert.py did). Stored per line: its bounding box and its text region's, in the PAGE file's pixels, with the
  PAGE image size, so they can be scaled to a canvas later.
- **text** from each witness's diplomatic transcription of each item (the item manifestation on that codex's
  surfaces, found in the graph through `isOnSurface`; its canonical transcription's `hasDocument`), never the
  critical file. One walk through the file, in document order, tracks the surface (`pb n`, dash removed: `6-r` ->
  `6r`; the `pb` in `<front><div xml:id="starts-on">` gives the surface before the body's first `pb`, and an
  `<lb type="fixed=<page>">` the surface of a part cut off from its `pb`, as in cod-u78x), the column
  (`cb n`) and the line (`lb n`), and gives:
  - the line text, by the diplomatic rule (preserve the orthography, expand abbreviations): `orig` over `reg`,
    `sic` over `corr`, `expan` over `abbr`; `note`, `rdg` and `head` left out (headings in witness files are
    editorial, not on the page). Milestones count only where
    their text does (an `lb` inside a `reg` or a `note` is not a line of the page);
  - for each paragraph, its words by the word rule, counted on the corpus API's `plain` text (as `/texts` returns
    it, so `<pid>/<witness>@<start>-<end>` means the same everywhere), each tagged with the line(s) it is on. A
    word broken across lines (`lb break="no"`) is on both. Stored as segments: runs of words on one line.
- **every codex in the graph**: a codex with no folder in the coordinate repos gets its pages all the same (canvas and
  image, no lines; its witnesses are not walked), and a codex with one gets every surface the graph knows, not only
  those with a page file, so a viewer can show any page's image and step through all of them.
- **matching by number, never by position**, and bad data is reported, not repaired (table `problem`): the report is
  the to-do list of data to fix, in the TEI or in the coordinate repo.

Run: `python -m scta_api.lines_index OUT.sqlite [--codex cod-x ...]` (local clones and coordinate repo from the
config). Prints one JSON line per codex, then `{"summary": ...}`.
"""

import json
import re
import sqlite3
import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from . import codex_meta, config, sparql
from .extract import NS, PLAIN_DROP, TEI, XML_ID, _local, parse
from .resolve import local_path
from .search_index import normalize
from .text import _WORD, _elements

P = "http://scta.info/property/"
R = sparql.SCTA
EXIF = "http://www.w3.org/2003/12/exif/ns#"
PAGE_NS = re.compile(r"^\{http://schema\.primaresearch\.org/PAGE/gts/pagecontent/[0-9-]+\}")

# Left out of the line text (the diplomatic rule; headings in witness files are editorial: none of the 5,130 in the
# first 23 codices holds an lb); their milestones don't count either.
DIPL_DROP = {"note", "reg", "corr", "abbr", "rdg", "head"}

# The index's format. Raise it whenever a change to the schema or to what is stored would make an index built by
# older code wrong for this code: an instance that inherits an index of another format (deployments carry the
# allocation's data over, see scta-nomad/jobs/scta-api.nomad) rebuilds it instead of serving it. Indexes written
# before formats were recorded count as 1.
FORMAT = 3  # 2: the plain words leave out <del>; 3: the codex's type, date and place

SCHEMA = """
-- width/height: the PAGE image size, which the line boxes are measured in. The canvas (its size, for boxes in
-- canvas coordinates) and the image (its IIIF Image service and size, for crops) are the graph's, at build time.
CREATE TABLE surface (key INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, codex TEXT NOT NULL, page TEXT NOT NULL,
                      ord INTEGER, width INTEGER, height INTEGER, lines INTEGER,
                      canvas TEXT, canvas_w INTEGER, canvas_h INTEGER, image TEXT, image_w INTEGER, image_h INTEGER);
CREATE TABLE line (surface INTEGER NOT NULL, n INTEGER NOT NULL, region INTEGER NOT NULL, line_id TEXT,
                   x INTEGER, y INTEGER, w INTEGER, h INTEGER,          -- the line's bounding box
                   rx INTEGER, ry INTEGER, rw INTEGER, rh INTEGER,      -- its text region's
                   PRIMARY KEY (surface, n)) WITHOUT ROWID;
-- one item's transcription in one codex (key: its order among the codex's items, across codices unique)
-- expression: the item's top-level expression (the work), so <expression>/<witness> is the IIIF manifest it is in
CREATE TABLE witness (key INTEGER PRIMARY KEY, transcription TEXT NOT NULL UNIQUE, manifestation TEXT, witness TEXT,
                      codex TEXT, item TEXT, ord INTEGER, document TEXT, words INTEGER, placed INTEGER,
                      expression TEXT);
-- the text of a line from one transcription; a line shared by two items has two rows (in the items' order)
CREATE TABLE line_text (surface INTEGER NOT NULL, n INTEGER NOT NULL, witness INTEGER NOT NULL, col TEXT,
                        text TEXT NOT NULL, PRIMARY KEY (surface, n, witness)) WITHOUT ROWID;
-- words first..last of paragraph pid in a witness are on line (surface, n). The witness's name, as in
-- <pid>/<witness>@<first>-<last>, is witness.witness (the manifestation slug).
CREATE TABLE segment (pid TEXT NOT NULL, witness INTEGER NOT NULL, first INTEGER NOT NULL, last INTEGER NOT NULL,
                      surface INTEGER NOT NULL, n INTEGER NOT NULL, col TEXT,
                      PRIMARY KEY (pid, witness, first, surface, n)) WITHOUT ROWID;
CREATE TABLE problem (codex TEXT NOT NULL, surface TEXT, kind TEXT NOT NULL, detail TEXT, source TEXT);
-- line search: each line's words normalized as the search index does; rowid = surface * 4096 + n
CREATE VIRTUAL TABLE line_fts USING fts5 (norm, content='', tokenize='unicode61 remove_diacritics 2');
CREATE TABLE codex (id TEXT PRIMARY KEY, pages INTEGER, lines INTEGER, tei_lines INTEGER, matched INTEGER,
                    witnesses INTEGER, words INTEGER, placed INTEGER, problems INTEGER,  -- the build's counts
                    title TEXT,                                                        -- its dc:title in the graph
                    coordinates INTEGER,  -- 1: from a coordinate repo; 0: the graph's pages only, no lines yet
                    -- from the graph (the CDF): manuscript or book; the date and place strings as written, and
                    -- what codex_meta parses from them (years, region; null when absent or not parsed)
                    type TEXT, date TEXT, not_before INTEGER, not_after INTEGER, place TEXT, region TEXT);
CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT);
"""
INDEXES = """
CREATE INDEX segment_line ON segment (surface, n);
CREATE INDEX problem_codex ON problem (codex, kind);
"""

LINE_ROW = 4096  # line_fts rowid = surface key * LINE_ROW + n

# What each problem kind means (also served with the report).
KINDS = {
    "codex-not-in-graph": "the codex has page files but the graph knows no surfaces for it (not built yet?)",
    "page-not-a-surface": "a page file whose name is not a surface of the codex in the graph (CDF)",
    "no-document": "a witness transcription whose TEI file is not in the texts",
    "pb-not-a-surface": "a pb n that is not a surface of the codex (after removing the dash)",
    "pb-without-n": "a pb with no n",
    "lb-bad-n": "an lb whose n is missing or not a number (e.g. the old 12ra forms)",
    "lb-duplicate": "the same line (surface, lb n) twice in one file",
    "lb-in-two-items": "the same line (surface, lb n) in two items' files (an item starting mid-line?)",
    "text-without-line": "text before any lb that can't be placed: at the start with no starts-on, or with a pb or "
                         "cb before the lb, or before an lb n=\"1\" (text right before an item's first lb, on the "
                         "same surface and column, ends the line before it: an item starting mid-line)",
    "no-page-file": "the TEI has lines on a surface that has no page file (no coordinates yet)",
    "lb-without-geometry": "lb n greater than the page's number of lines: no box for these lines",
    "line-without-lb": "lines of the page that no lb in the TEI names",
    "line-without-outline": "a TextLine with an empty outline (a stray line?): it counts, but has no box",
    "page-without-text": "a page with lines but no text in any transcription (not transcribed, or front matter?)",
    "date-not-parsed": "the codex's date (CDF <date>) doesn't follow the cdf-schema convention (EDTF: 1552, "
                       "1275/1300, 12XX, 0779/ ...), so it has no years to sort or filter by",
    "place-not-parsed": "the codex's place (CDF <place>) doesn't end in a region from the cdf-schema list "
                        "(e.g. Paris, France), so it has no region to filter by",
    "word-count": "the walk counted a paragraph's words differently from the plain text (a bug here, please report)",
}


# --- geometry ----------------------------------------------------------------------------------------------

@dataclass
class PageLine:
    n: int
    region: int
    line_id: str | None
    box: tuple[int, int, int, int] | None   # x, y, w, h; None: a TextLine with no outline (it still counts)
    region_box: tuple[int, int, int, int] | None


def _plocal(el) -> str | None:
    return PAGE_NS.sub("", el.tag) if isinstance(el.tag, str) else None


def _box(points: str | None) -> tuple[int, int, int, int] | None:
    if not points:
        return None
    xs, ys = [], []
    for pair in points.split():
        x, _, y = pair.partition(",")
        xs.append(int(float(x)))
        ys.append(int(float(y)))
    if not xs:
        return None
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _coords(el):
    for c in el:
        if _plocal(c) == "Coords":
            return c.get("points")
    return None


def read_page(path: Path) -> tuple[int | None, int | None, list[PageLine]]:
    """(image width, image height, lines) of one PAGE file."""
    root = etree.parse(str(path)).getroot()
    page = next((e for e in root.iter() if _plocal(e) == "Page"), None)
    width = int(page.get("imageWidth")) if page is not None and page.get("imageWidth") else None
    height = int(page.get("imageHeight")) if page is not None and page.get("imageHeight") else None
    lines, region_n = [], 0
    for region in (e for e in root.iter() if _plocal(e) == "TextRegion"):
        if "image" in (region.get("custom") or ""):
            continue
        rbox = _box(_coords(region))
        for tl in region:
            if _plocal(tl) != "TextLine":
                continue
            # A TextLine with an empty outline still counts: it is usually a stray line that the TEI, generated
            # from these files, also has an lb for (marked <!-- line coord error -->), and the two are fixed
            # together. Skipping it would shift every later line of the page.
            box = _box(_coords(tl))
            lines.append(PageLine(len(lines) + 1, region_n, tl.get("id"), box, rbox))
        region_n += 1
    return width, height, lines


# --- the graph -------------------------------------------------------------------------------------------

@dataclass
class Witness:
    manifestation: str      # ddsliv-b1omap/cod-d04s02
    transcription: str      # ddsliv-b1omap/cod-d04s02/transcription
    document: str           # the hasDocument URL
    item: str
    ord: int | None
    expression: str | None = None  # the item's top-level expression


@dataclass
class Canvas:
    canvas: str | None = None
    canvas_w: int | None = None
    canvas_h: int | None = None
    image: str | None = None      # the IIIF Image service
    image_w: int | None = None
    image_h: int | None = None


@dataclass
class CodexInfo:
    surfaces: dict[str, int | None] = field(default_factory=dict)   # page id -> order
    canvases: dict[str, Canvas] = field(default_factory=dict)
    witnesses: list[Witness] = field(default_factory=list)
    title: str | None = None   # the codex's dc:title, e.g. "Paris, Bibl. Mazarine, ms. 915": a label for people
    type: str | None = None    # manuscript or book (sctap:codexType)
    date: str | None = None    # sctap:publicationDate, as written in the CDF (cdf-schema: EDTF)
    place: str | None = None   # sctap:publicationPlace, as written ("City, Region")


def graph_codices() -> list[str]:
    """Every codex in the graph (everything with a surface), as short ids."""
    return sorted(sparql.short_id(r["c"]) for r in sparql.select(f"SELECT DISTINCT ?c WHERE {{ ?c <{P}hasSurface> ?s }}"))


def codex_surfaces(codex: str) -> CodexInfo:
    """The codex's title, surfaces (with their order) and canvases, from the graph; no witnesses."""
    c = sparql.iri(codex)
    info = CodexInfo()
    about = sparql.select(f"""
SELECT ?title ?type ?date ?place WHERE {{
  OPTIONAL {{ {c} <http://purl.org/dc/elements/1.1/title> ?title }}
  OPTIONAL {{ {c} <{P}codexType> ?type }}
  OPTIONAL {{ {c} <{P}publicationDate> ?date }}
  OPTIONAL {{ {c} <{P}publicationPlace> ?place }}
}} LIMIT 1""")
    row = about[0] if about else {}
    text = lambda k: (row.get(k) or "").strip() or None  # noqa: E731
    info.title, info.date, info.place = text("title"), text("date"), text("place")
    kind = text("type")  # http://scta.info/resource/codexTypeManuscript -> manuscript
    info.type = kind.rsplit("codexType", 1)[-1].lower() if kind and "codexType" in kind else None
    for row in sparql.select(f"""
SELECT ?s ?o ?canvas ?cw ?ch ?svc ?iw ?ih WHERE {{
  {c} <{P}hasSurface> ?s .
  OPTIONAL {{ ?s <{P}order> ?o }}
  OPTIONAL {{
    ?s <{P}hasCanonicalISurface>/<{P}hasCanvas> ?canvas .
    OPTIONAL {{ ?canvas <{EXIF}width> ?cw ; <{EXIF}height> ?ch }}
    OPTIONAL {{
      ?canvas (<http://iiif.io/api/presentation/2#hasImageAnnotations>|<http://www.shared-canvas.org/ns/hasImageAnnotations>)
              /<http://www.w3.org/1999/02/22-rdf-syntax-ns#first>/<http://www.w3.org/ns/oa#hasBody> ?res .
      OPTIONAL {{ ?res <{EXIF}width> ?iw ; <{EXIF}height> ?ih }}
      OPTIONAL {{ ?res (<http://rdfs.org/sioc/services#has_service>|<http://www.shared-canvas.org/ns/hasRelatedService>) ?svc }}
    }}
  }}
}}"""):
        page = sparql.short_id(row["s"]).split("/", 1)[-1]
        if page in info.surfaces:  # more than one row for a surface (two images, two services): the first
            continue
        info.surfaces[page] = int(row["o"]) if row.get("o", "").isdigit() else None
        num = lambda k: int(float(row[k])) if row.get(k) else None  # noqa: E731
        info.canvases[page] = Canvas(row.get("canvas"), num("cw"), num("ch"), row.get("svc"), num("iw"), num("ih"))
    return info


def codex_info(codex: str) -> CodexInfo:
    """The codex's surfaces and the item manifestations on them, from the graph."""
    c = sparql.iri(codex)
    info = codex_surfaces(codex)
    if not info.surfaces:
        return info
    for row in sparql.select(f"""
SELECT DISTINCT ?m ?t ?doc ?i ?o ?top WHERE {{
  {c} <{P}hasSurface> ?s .
  ?m <{P}isOnSurface> ?s ; <{P}structureType> <{R}structureItem> ;
     <{P}hasCanonicalTranscription> ?t ; <{P}isManifestationOf> ?i .
  ?t <{P}hasDocument> ?doc .
  OPTIONAL {{ ?i <{P}totalOrderNumber> ?o }}
  OPTIONAL {{ ?i <{P}isPartOfTopLevelExpression> ?top }}
}}"""):
        o = row.get("o", "")
        info.witnesses.append(Witness(sparql.short_id(row["m"]), sparql.short_id(row["t"]), row["doc"],
                                      sparql.short_id(row["i"]), int(o) if o.isdigit() else None,
                                      sparql.short_id(row["top"]) if row.get("top") else None))
    info.witnesses.sort(key=lambda w: (w.ord is None, w.ord or 0, w.item))
    return info


# --- the walk through a witness file -------------------------------------------------------------------------

Line = tuple[str, int]  # (page id, lb n)


@dataclass
class Paragraph:
    id: str
    chunks: list = field(default_factory=list)  # (plain text, Line or None)


@dataclass
class Walked:
    lines: dict = field(default_factory=dict)        # Line -> [column, [text parts]]
    paragraphs: list = field(default_factory=list)
    problems: list = field(default_factory=list)     # (surface or None, kind, detail)
    continued: set = field(default_factory=set)      # lines deduced from the next lb (an item starting mid-line)


def walk(doc, item: str, surfaces: set[str]) -> Walked:
    """One pass through a witness file: line texts (diplomatic) and paragraphs' plain text tagged with lines."""
    out = Walked()
    units = {el: (el.get(XML_ID) or f"tmp:{item}:{n}") for n, el in enumerate(_elements(doc, None))}
    state = {"surface": None, "col": None, "line": None, "fresh": True}  # fresh: no lb since the start or the pb
    unplaced = {"chars": 0, "first": None}
    # Text before the first lb after the start (or a pb): held, not yet unplaced. An item that starts mid-line has
    # its first words before its first lb (`Iuxta <lb n="79"/>`): they end line n - 1, the line the previous item
    # ends on. Placed there when that lb comes on the same surface and column with nothing between; a pb or cb
    # between, an lb n="1", or a line this file already has, and they stay unplaced (text-without-line).
    pending = {"parts": [], "chunks": [], "where": None}

    def flush_pending():
        for text in pending["parts"]:
            if text.strip():
                unplaced["chars"] += len(text.strip())
                unplaced["first"] = unplaced["first"] or (pending["where"][0], " ".join(text.split())[:60])
        pending["parts"], pending["chunks"], pending["where"] = [], [], None

    def set_surface(n: str | None):
        if not n:
            out.problems.append((None, "pb-without-n", ""))
            state["surface"] = None
        else:
            page = n.replace("-", "")
            if page not in surfaces:
                out.problems.append((page, "pb-not-a-surface", f'pb n="{n}"'))
            state["surface"] = page
        state["col"], state["line"], state["fresh"] = None, None, True

    starts = doc.xpath("/tei:TEI/tei:text/tei:front/tei:div[@xml:id='starts-on']", namespaces=NS)
    if starts:
        for m in starts[0].iter(f"{{{TEI}}}pb", f"{{{TEI}}}cb"):
            if _local(m) == "pb":
                set_surface(m.get("n"))
            else:
                state["col"] = m.get("n")

    def emit(text: str | None, dipl: bool, plain: bool, para: Paragraph | None):
        if not text:
            return
        line = state["line"]
        if line is None and (dipl or (plain and para is not None)):
            pending["where"] = pending["where"] or (state["surface"], state["col"], state["fresh"])
        if dipl:
            if line is None:
                pending["parts"].append(text)
            else:
                out.lines[line][1].append(text)
        if plain and para is not None:
            if line is None:
                pending["chunks"].append((para, len(para.chunks)))
            para.chunks.append((text, line))

    def place_pending(line: Line | None):
        """The held text ends `line` (the line before the first lb), or is unplaced (None)."""
        if line is None or not any(t.strip() for t in pending["parts"]):
            return flush_pending()
        out.lines[line] = [state["col"], pending["parts"]]
        out.continued.add(line)
        for para, i in pending["chunks"]:
            para.chunks[i] = (para.chunks[i][0], line)
        pending["parts"], pending["chunks"], pending["where"] = [], [], None

    def milestone(el, name):
        if name == "pb":
            flush_pending()
            set_surface(el.get("n"))
        elif name == "cb":
            flush_pending()
            state["col"] = el.get("n")
        elif name == "lb":
            fixed = el.get("type") or ""
            if fixed.startswith("fixed="):  # a part cut off from its pb records its page on its first lb
                page = fixed[len("fixed="):].replace("-", "")
                if page != state["surface"]:
                    set_surface(page)
            n = el.get("n") or ""
            if not n.isdigit():
                flush_pending()
            if state["surface"] is None or not n.isdigit():
                state["fresh"] = False
                if not n.isdigit():
                    out.problems.append((state["surface"], "lb-bad-n", f'lb n="{n}"'))
                state["line"] = None
                return
            line = (state["surface"], int(n))
            if pending["where"] is not None:
                before = (state["surface"], int(n) - 1)
                ok = (pending["where"] == (state["surface"], state["col"], True) and int(n) > 1
                      and before not in out.lines)
                place_pending(before if ok else None)
            if line in out.lines:
                out.problems.append((line[0], "lb-duplicate", f"line {n}"))
                out.lines[line][1].append(" ")
            else:
                out.lines[line] = [state["col"], []]
            state["line"], state["fresh"] = line, False

    def visit(el, dipl: bool, plain: bool, para: Paragraph | None, parent_name: str | None):
        if not isinstance(el.tag, str):
            return
        name = _local(el)
        if name in DIPL_DROP:
            dipl = False
        # the plain profile's rules (extract.render): PLAIN_DROP, and corr only inside a lemma
        if name in PLAIN_DROP or (name == "corr" and parent_name != "lem"):
            plain = False
        if el in units:
            para = Paragraph(units[el])
            out.paragraphs.append(para)
        if dipl and name in ("pb", "cb", "lb"):
            milestone(el, name)
        quote = name == "quote" and plain and para is not None  # the plain text marks quotations with "..."
        if quote:                                                # (which can separate words: te"In)
            para.chunks.append(('"', None))
        emit(el.text, dipl, plain, para)
        for child in el:
            visit(child, dipl, plain, para, name)
            emit(child.tail, dipl, plain, para)
        if quote:
            para.chunks.append(('"', None))

    for body in doc.xpath("/tei:TEI/tei:text/tei:body", namespaces=NS):
        visit(body, True, True, None, None)
    flush_pending()
    if unplaced["chars"]:
        surface, sample = unplaced["first"]
        out.problems.append((surface, "text-without-line", f"{unplaced['chars']} characters, first: {sample!r}"))
    return out


def segments(para: Paragraph) -> tuple[int, list[tuple[int, int, Line]]]:
    """(number of words, [(first, last, line)]): runs of the paragraph's words on each line, by the word rule
    on the plain text (`&` counts as `et`, as text.clean does)."""
    text_parts, owners = [], []
    for text, line in para.chunks:
        text = text.replace("&", "et")
        text_parts.append(text)
        owners.append((len(text), line))
    full = "".join(text_parts)
    char_line = []
    for length, line in owners:
        char_line.extend([line] * length)
    runs, open_runs = [], {}
    count = 0
    for i, m in enumerate(_WORD.finditer(full), start=1):
        count = i
        seen = []
        for line in char_line[m.start():m.end()]:
            if line is not None and line not in seen:
                seen.append(line)
        for line in seen:
            run = open_runs.get(line)
            if run is not None and run[1] == i - 1:
                run[1] = i
            else:
                run = [i, i, line]
                open_runs[line] = run
                runs.append(run)
    return count, [tuple(r) for r in runs]


def plain_word_count(el) -> int:
    """The paragraph's word count as the corpus API counts it (the check on segments())."""
    from .extract import Options, render
    opts = Options(quotes=True, punctuation=True, trim_quotes=True, drop=PLAIN_DROP)
    return len(_WORD.findall(render(el, opts).replace("&", "et")))


# --- the build -----------------------------------------------------------------------------------------------

def codex_dirs() -> dict[str, Path]:
    """{codex: folder} over the coordinate repos (the first repo that has a codex wins)."""
    out = {}
    for repo in config.COORDINATES_REPOS:
        root = config.COORDINATES_DIR / repo.split("/")[-1]
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir()):
            # every folder with page files is a codex: older codex ids don't start with "cod-" (maz, reims, penn...)
            if d.is_dir() and not d.name.startswith(".") and d.name not in out and any(d.glob("*.xml")):
                out[d.name] = d
    return out


def _ranges(ns) -> str:
    ns = sorted(ns)
    out, start, prev = [], None, None
    for n in ns:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(f"{start}-{prev}" if start != prev else str(start))
            start = prev = n
    if start is not None:
        out.append(f"{start}-{prev}" if start != prev else str(start))
    return ",".join(out)


def build_codex(db: sqlite3.Connection, codex: str, folder: Path | None, info: CodexInfo | None = None) -> dict:
    """One codex. Without a folder (no coordinates yet), only its pages from the graph: no lines, no witnesses."""
    if info is None:
        info = codex_info(codex) if folder is not None else codex_surfaces(codex)
    problems = []

    def problem(surface, kind, detail="", source=None):
        problems.append((codex, f"{codex}/{surface}" if surface else None, kind, detail, source))

    date = codex_meta.parse_date(info.date)
    region = codex_meta.parse_place(info.place)
    if info.date and date is None:
        problem(None, "date-not-parsed", info.date)
    if info.place and region is None:
        problem(None, "place-not-parsed", info.place)

    # geometry: every surface of the graph and every page file, in the codex's order (so surface keys follow it);
    # a surface with no page file has no lines (no coordinates yet), but its canvas and image all the same
    pages = {}
    files = {f.stem: f for f in folder.glob("*.xml")} if folder is not None else {}
    order = lambda p: (info.surfaces.get(p) is None, info.surfaces.get(p) or 0, p)  # noqa: E731
    for page in sorted(set(info.surfaces) | set(files), key=order):
        width, height, lines = read_page(files[page]) if page in files else (None, None, [])
        cv = info.canvases.get(page) or Canvas()
        cur = db.execute("INSERT INTO surface (id, codex, page, ord, width, height, lines, canvas, canvas_w, canvas_h, "
                         "image, image_w, image_h) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (f"{codex}/{page}", codex, page, info.surfaces.get(page), width, height, len(lines),
                          cv.canvas, cv.canvas_w, cv.canvas_h, cv.image, cv.image_w, cv.image_h))
        key = cur.lastrowid
        pages[page] = (key, len(lines))
        db.executemany("INSERT INTO line VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       [(key, l.n, l.region, l.line_id, *(l.box or (None,) * 4), *(l.region_box or (None,) * 4)) for l in lines])
        if no_box := [l.n for l in lines if l.box is None]:
            problem(page, "line-without-outline", f"lines {_ranges(set(no_box))}")
        if info.surfaces and page not in info.surfaces:
            problem(page, "page-not-a-surface")
    if not info.surfaces and folder is not None:
        problem(None, "codex-not-in-graph")

    def surface_key(page):
        if page not in pages:  # a page with text but no page file (no coordinates yet): its canvas all the same
            cv = info.canvases.get(page) or Canvas()
            cur = db.execute("INSERT INTO surface (id, codex, page, ord, lines, canvas, canvas_w, canvas_h, image, "
                             "image_w, image_h) VALUES (?,?,?,?,0,?,?,?,?,?,?)",
                             (f"{codex}/{page}", codex, page, info.surfaces.get(page), cv.canvas, cv.canvas_w,
                              cv.canvas_h, cv.image, cv.image_w, cv.image_h))
            pages[page] = (cur.lastrowid, 0)
        return pages[page][0]

    # text
    surfaces = set(info.surfaces)
    tei_lines = defaultdict(set)      # page -> {n}
    line_owner = {}                   # Line -> transcription that had it first
    words_total = placed_total = 0
    for w in info.witnesses:
        witness = w.manifestation.split("/", 1)[-1]
        wkey = db.execute("INSERT INTO witness (transcription, manifestation, witness, codex, item, ord, document, "
                          "expression) VALUES (?,?,?,?,?,?,?,?)",
                          (w.transcription, w.manifestation, witness, codex, w.item, w.ord, w.document,
                           w.expression)).lastrowid
        path, _ = local_path(w.document)
        if path is None or not path.is_file():
            problem(None, "no-document", w.document, w.transcription)
            continue
        doc = parse(path)
        walked = walk(doc, w.item, surfaces)
        for surface, kind, detail in walked.problems:
            problem(surface, kind, detail, w.transcription)
        rows = []
        for line, (col, parts) in walked.lines.items():
            page, n = line
            tei_lines[page].add(n)
            if line in walked.continued:
                pass  # the end of a line another item's lb names: shared on purpose, not a problem
            elif line in line_owner:
                problem(page, "lb-in-two-items", f"line {n}: also in {line_owner[line]}", w.transcription)
            else:
                line_owner[line] = w.transcription
            text = " ".join("".join(parts).split())
            rows.append((surface_key(page), n, wkey, col, text))
        db.executemany("INSERT INTO line_text VALUES (?,?,?,?,?)", rows)

        by_id = {el.get(XML_ID): el for el in _elements(doc, None) if el.get(XML_ID)}
        seg_rows, words, placed = [], 0, 0
        for para in walked.paragraphs:
            count, runs = segments(para)
            words += count
            placed += len({i for first, last, _ in runs for i in range(first, last + 1)})
            el = by_id.get(para.id)
            if el is not None and plain_word_count(el) != count:
                problem(None, "word-count", f"{para.id}: walk {count}, plain {plain_word_count(el)}", w.transcription)
            for first, last, (page, n) in runs:
                seg_rows.append((para.id, wkey, first, last, surface_key(page), n,
                                 walked.lines.get((page, n), [None])[0]))
        db.executemany("INSERT OR IGNORE INTO segment VALUES (?,?,?,?,?,?,?)", seg_rows)
        db.execute("UPDATE witness SET words = ?, placed = ? WHERE key = ?", (words, placed, wkey))
        words_total += words
        placed_total += placed

    # the join report
    matched = 0
    for page in sorted(set(tei_lines) | set(pages)):
        ns = tei_lines.get(page, set())
        count = pages.get(page, (None, 0))[1]
        if ns and count == 0:
            if page in surfaces:  # (a pb that is no surface is reported already)
                problem(page, "no-page-file", f"{len(ns)} lines in the TEI")
            continue
        over = {n for n in ns if n > count}
        missing = set(range(1, count + 1)) - ns
        matched += len(ns) - len(over)
        if over:
            problem(page, "lb-without-geometry", f"lb {_ranges(over)}; the page has {count} lines")
        if missing and ns:
            problem(page, "line-without-lb", f"lines {_ranges(missing)} of {count}")
        elif count and not ns:
            problem(page, "page-without-text", f"{count} lines")
    db.executemany("INSERT INTO problem VALUES (?,?,?,?,?)", problems)

    # line search: a line's text from all its transcriptions, normalized
    text_of = defaultdict(list)
    for key, n, text in db.execute("SELECT t.surface, t.n, t.text FROM line_text t JOIN surface s ON s.key = t.surface "
                                   "WHERE s.codex = ? ORDER BY t.surface, t.n, t.witness", (codex,)):
        text_of[(key, n)].append(text)
    db.executemany("INSERT INTO line_fts (rowid, norm) VALUES (?, ?)",
                   [(key * LINE_ROW + n, " ".join(normalize(w) for w in _WORD.findall(" ".join(t).replace("&", "et"))))
                    for (key, n), t in text_of.items() if n < LINE_ROW])
    kinds = defaultdict(int)
    for p in problems:
        kinds[p[2]] += 1
    result = {"codex": codex, "pages": sum(1 for k, c in pages.values() if c), "lines": sum(c for _, c in pages.values()),
              "tei_lines": sum(len(v) for v in tei_lines.values()), "matched": matched,
              "witnesses": len(info.witnesses), "words": words_total, "placed": placed_total, "problems": dict(kinds)}
    db.execute("INSERT INTO codex (id, pages, lines, tei_lines, matched, witnesses, words, placed, problems, title, "
               "coordinates, type, date, not_before, not_after, place, region) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (codex, result["pages"], result["lines"], result["tei_lines"], matched, len(info.witnesses),
                words_total, placed_total, len(problems), info.title, int(folder is not None), info.type, info.date,
                date.not_before if date else None, date.not_after if date else None, info.place, region))
    return result


def build(out: Path, only: list[str] | None = None) -> dict:
    started = time.time()
    out.unlink(missing_ok=True)
    db = sqlite3.connect(out)
    db.executescript(SCHEMA)
    summary = {"codices": 0, "without_coordinates": 0, "lines": 0, "matched": 0, "failed": {}}
    try:
        dirs = codex_dirs()
        # the codices with coordinates, then the graph's others (pages only)
        todo = list(dirs.items()) + [(c, None) for c in graph_codices() if c not in dirs]
        for codex, folder in todo:
            if only and codex not in only:
                continue
            try:
                result = build_codex(db, codex, folder)
            except sparql.Unavailable:
                raise  # the whole build is retried later; a half index is worse than yesterday's
            except Exception as e:  # noqa: BLE001: one codex's failure must not stop the others
                db.rollback()
                summary["failed"][codex] = f"{type(e).__name__}: {e}"
                continue
            db.commit()
            print(json.dumps(result, ensure_ascii=False), flush=True)
            summary["codices"] += 1
            summary["without_coordinates"] += folder is None
            summary["lines"] += result["lines"]
            summary["matched"] += result["matched"]
        db.executescript(INDEXES)
        built = time.strftime("%Y-%m-%d %H:%M:%S")
        db.executemany("INSERT INTO meta VALUES (?, ?)", [("built", built), ("kinds", json.dumps(KINDS)), ("format", str(FORMAT))])
        db.commit()
    finally:
        db.close()
    summary["seconds"] = round(time.time() - started)
    return summary


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Build the line index (docs/lines-redesign.md).")
    ap.add_argument("out", type=Path)
    ap.add_argument("--codex", nargs="*", help="only these codices")
    a = ap.parse_args()
    s = build(a.out, a.codex)
    print(json.dumps({"summary": s}, ensure_ascii=False))
    sys.exit(0)
