"""The lines API's core: queries over the line index (lines_index.py), the material hierarchy of the SCTA's codices.

Design: docs/lines-redesign.md (D5, D6, and "Step 3: the lines API"). Answers are plain dicts for the router and the
MCP tools. What is computed here, not in clients:
- **boxes in canvas coordinates** `[x, y, w, h]` (IIIF), scaled from the PAGE image size the index stores;
- **image crops** as IIIF Image API URLs on the surface's image service, in that image's pixels, with padding as a
  parameter (clamped to the image);
- **zones**: a paragraph's (or a word range's) lines grouped by surface and column, each with the union of its
  lines' boxes; a paragraph crossing a column or a page is just more than one zone (D6).
A line is identified by `<codex>/<page>/<n>` (n: the TEI's `lb n`), never by its position in a list.
"""

import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import codex_meta, config, search
from .lines_index import KINDS, LINE_ROW

DEFAULT_PAD = 20


class Unavailable(Exception):
    """No line index on this server (yet)."""


class NotFound(LookupError):
    pass


@contextmanager
def connect():
    path = config.LINES_INDEX
    if not path or not Path(path).is_file():
        raise Unavailable("the line index isn't built on this server yet")
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        yield db
    finally:
        db.close()


# --- geometry --------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Surface:
    key: int
    id: str
    codex: str
    page: str
    ord: int | None
    width: int | None
    height: int | None
    lines: int
    canvas: str | None
    canvas_w: int | None
    canvas_h: int | None
    image: str | None
    image_w: int | None
    image_h: int | None

    def _scale(self, box, w, h):
        if box is None or box[0] is None:
            return None
        sx = (w / self.width) if w and self.width else 1.0
        sy = (h / self.height) if h and self.height else 1.0
        x, y, bw, bh = box
        return [round(x * sx), round(y * sy), round(bw * sx), round(bh * sy)]

    def canvas_box(self, box):
        """A box in the PAGE file's pixels -> canvas coordinates."""
        return self._scale(box, self.canvas_w, self.canvas_h)

    def image_url(self, box, pad: int = DEFAULT_PAD, width: int | None = None) -> str | None:
        """The IIIF Image API URL of a box (PAGE pixels), padded by `pad` image pixels, clamped to the image."""
        scaled = self._scale(box, self.image_w, self.image_h) if self.image else None
        if scaled is None:  # no image service, or a line with no outline
            return None
        x, y, w, h = scaled
        maxw, maxh = self.image_w or self.width or 10**9, self.image_h or self.height or 10**9
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(maxw, x + w + pad), min(maxh, y + h + pad)
        size = f"{width}," if width else "full"
        return f"{self.image.rstrip('/')}/{x0},{y0},{x1 - x0},{y1 - y0}/{size}/0/default.jpg"


def union(boxes):
    boxes = [b for b in boxes if b is not None and b[0] is not None]
    if not boxes:
        return None
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    return (x0, y0, x1 - x0, y1 - y0)


def _surface(db, codex: str, page: str) -> Surface:
    row = db.execute("SELECT * FROM surface WHERE id = ?", (f"{codex}/{page}",)).fetchone()
    if row is None:
        raise NotFound(f"no surface {codex}/{page} in the line index")
    return Surface(**dict(row))


def _surface_by_key(db, key: int) -> Surface:
    return Surface(**dict(db.execute("SELECT * FROM surface WHERE key = ?", (key,)).fetchone()))


def _image(s: Surface) -> dict | None:
    if not s.image:
        return None
    return {"service": s.image, "width": s.image_w, "height": s.image_h}


# --- codices ---------------------------------------------------------------------------------------------

ABOUT = ("type", "date", "not_before", "not_after", "place", "region")


def _about(r) -> dict:
    """A codex row's type, date and place, as served: the strings as written in the CDF, and what they parse to
    (codex_meta; null years or region when absent or not following the cdf-schema convention)."""
    keys = r.keys()
    if "type" not in keys:  # an index built before format 3
        return {"type": None, "date": None, "place": None}
    return {"type": r["type"],
            "date": {"label": r["date"], "notBefore": r["not_before"], "notAfter": r["not_after"]} if r["date"] else None,
            "place": {"label": r["place"], "region": r["region"]} if r["place"] else None}


def codices(db) -> list[dict]:
    """Each codex with its title, type, date and place, and the build's counts: pages and lines with geometry,
    lines in the TEI, lines with both (matched), witness items, words and words placed on a line, problems; and
    whether it has coordinates (without, the index has only its pages: their images, no lines)."""
    return [{"codex": r["id"], **{k: r[k] for k in r.keys() if k not in ("id", *ABOUT)}, **_about(r),
             "coordinates": bool(r["coordinates"]) if "coordinates" in r.keys() else True}
            for r in db.execute("SELECT * FROM codex ORDER BY id")]


def codex(db, codex_id: str) -> dict:
    surfaces = db.execute("""
SELECT s.page, s.ord AS "order", s.lines,
       (SELECT count(DISTINCT t.n) FROM line_text t WHERE t.surface = s.key) AS with_text,
       (SELECT count(*) FROM problem p WHERE p.surface = s.id) AS problems
FROM surface s WHERE s.codex = ? ORDER BY s.key""", (codex_id,)).fetchall()
    if not surfaces:
        raise NotFound(f"no codex {codex_id} in the line index")
    kinds = dict(db.execute("SELECT kind, count(*) FROM problem WHERE codex = ? GROUP BY kind", (codex_id,)).fetchall())
    witnesses = db.execute("SELECT witness, item, transcription FROM witness WHERE codex = ? ORDER BY key",
                           (codex_id,)).fetchall()
    row = db.execute("SELECT * FROM codex WHERE id = ?", (codex_id,)).fetchone()
    about = {"title": row["title"], **_about(row)} if row else {}
    return {"codex": codex_id, **about, "surfaces": [dict(r) | {"id": f"{codex_id}/{r['page']}"} for r in surfaces],
            "problems": kinds, "items": [dict(w) for w in witnesses]}


def report(db, codex_id: str, kind: str | None = None) -> dict:
    if not db.execute("SELECT 1 FROM surface WHERE codex = ? LIMIT 1", (codex_id,)).fetchone():
        raise NotFound(f"no codex {codex_id} in the line index")
    q, args = "SELECT p.kind, p.surface, p.detail, p.source FROM problem p LEFT JOIN surface s ON s.id = p.surface " \
              "WHERE p.codex = ?", [codex_id]
    if kind:
        q += " AND p.kind = ?"
        args.append(kind)
    rows = db.execute(q + " ORDER BY p.kind, s.key", args).fetchall()
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["kind"], []).append({"surface": r["surface"], "detail": r["detail"], "source": r["source"]})
    return {"codex": codex_id, "total": len(rows),
            "kinds": {k: {"meaning": KINDS.get(k, ""), "count": len(v), "problems": v} for k, v in groups.items()}}


# --- surfaces and lines ------------------------------------------------------------------------------------

def _texts(db, key: int, n: int | None = None) -> dict[int, list]:
    q = ("SELECT t.n, t.text, t.col, w.transcription FROM line_text t JOIN witness w ON w.key = t.witness "
         "WHERE t.surface = ?")
    args = [key]
    if n is not None:
        q += " AND t.n = ?"
        args.append(n)
    out: dict[int, list] = {}
    for r in db.execute(q + " ORDER BY t.n, t.witness", args):
        out.setdefault(r["n"], []).append(r)
    return out


def _line_dict(s: Surface, row, texts: list | None, pad: int) -> dict:
    box = (row["x"], row["y"], row["w"], row["h"]) if row is not None else None
    rbox = (row["rx"], row["ry"], row["rw"], row["rh"]) if row is not None else None
    n = row["n"] if row is not None else texts[0]["n"]
    return {
        "id": f"{s.id}/{n}",
        "n": n,
        "column": next((t["col"] for t in texts or [] if t["col"]), None),
        "region": row["region"] if row is not None else None,
        "box": s.canvas_box(box),
        "regionBox": s.canvas_box(rbox),
        "text": " ".join(t["text"] for t in texts) if texts else None,
        "transcriptions": [t["transcription"] for t in texts or []],
        "image": s.image_url(box, pad),
    }


def _neighbour_surface(db, s: Surface, step: int) -> str | None:
    op, order = (">", "ASC") if step > 0 else ("<", "DESC")
    # the next page with lines or an image: every surface of the graph has its canvas and image; a page known only
    # from a pb or a page file the graph lacks may have neither
    row = db.execute(f"SELECT id FROM surface WHERE codex = ? AND key {op} ? AND (lines > 0 OR image IS NOT NULL) "
                     f"ORDER BY key {order} LIMIT 1",
                     (s.codex, s.key)).fetchone()
    return row["id"] if row else None


def surface(db, codex_id: str, page: str, pad: int = DEFAULT_PAD) -> dict:
    s = _surface(db, codex_id, page)
    texts = _texts(db, s.key)
    rows = {r["n"]: r for r in db.execute("SELECT * FROM line WHERE surface = ? ORDER BY n", (s.key,))}
    lines = [_line_dict(s, rows.get(n), texts.get(n), pad) for n in sorted(set(rows) | set(texts))]
    problems = [dict(r) for r in db.execute("SELECT kind, detail, source FROM problem WHERE surface = ?", (s.id,))]
    return {"id": s.id, "codex": s.codex, "page": s.page, "order": s.ord, "canvas": s.canvas,
            "canvasSize": [s.canvas_w, s.canvas_h] if s.canvas_w else None, "image": _image(s),
            "previous": _neighbour_surface(db, s, -1), "next": _neighbour_surface(db, s, 1),
            "lines": lines, "problems": problems}


def line(db, codex_id: str, page: str, n: int, pad: int = DEFAULT_PAD) -> dict:
    s = _surface(db, codex_id, page)
    row = db.execute("SELECT * FROM line WHERE surface = ? AND n = ?", (s.key, n)).fetchone()
    texts = _texts(db, s.key, n).get(n)
    if row is None and not texts:
        raise NotFound(f"no line {s.id}/{n} in the line index")
    out = _line_dict(s, row, texts, pad)
    out["surface"] = s.id
    out["canvas"] = s.canvas
    words = db.execute("SELECT g.pid, w.witness, g.first, g.last FROM segment g JOIN witness w ON w.key = g.witness "
                       "WHERE g.surface = ? AND g.n = ? ORDER BY g.witness, g.first", (s.key, n)).fetchall()
    out["words"] = [{"paragraph": r["pid"], "witness": r["witness"], "first": r["first"], "last": r["last"],
                     "segment": f"{r['pid']}/{r['witness']}@{r['first']}-{r['last']}"} for r in words]
    last = db.execute("SELECT max(n) FROM line WHERE surface = ?", (s.key,)).fetchone()[0] or 0
    out["previous"] = f"{s.id}/{n - 1}" if n > 1 else _last_line(db, _neighbour_surface(db, s, -1))
    out["next"] = f"{s.id}/{n + 1}" if n < last else (f"{nxt}/1" if (nxt := _neighbour_surface(db, s, 1)) else None)
    return out


def _last_line(db, surface_id: str | None) -> str | None:
    if not surface_id:
        return None
    row = db.execute("SELECT lines FROM surface WHERE id = ?", (surface_id,)).fetchone()
    return f"{surface_id}/{row['lines']}" if row and row["lines"] else None


def line_image(db, codex_id: str, page: str, n: int, through: int | None = None, pad: int = DEFAULT_PAD,
               width: int | None = None) -> str:
    """The IIIF URL of lines n..through of a page (one image)."""
    s = _surface(db, codex_id, page)
    last = through if through is not None else n
    if last < n:
        raise ValueError("through must be at least n")
    rows = db.execute("SELECT x, y, w, h FROM line WHERE surface = ? AND n BETWEEN ? AND ?", (s.key, n, last)).fetchall()
    box = union([tuple(r) for r in rows])
    if box is None:  # no such lines, or only lines with no outline
        raise NotFound(f"no box for {s.id}/{n}" + (f"-{last}" if last != n else ""))
    url = s.image_url(box, pad, width)
    if not url:
        raise NotFound(f"{s.id} has no image service in the graph")
    return url


# --- zones: a paragraph's (or a word range's) lines, by surface and column ---------------------------------------

_ZONE_ID = re.compile(r"^(?P<pid>[^@]+)/(?P<witness>[^/@]+)(?:@(?P<start>\d+)(?:-(?P<end>\d+))?)?$")


def parse_zone_id(the_id: str) -> tuple[str, str, int | None, int | None]:
    """`<pid>/<witness>` or `<pid>/<witness>@<first>-<last>` (or `@<n>`) -> (pid, witness, first, last)."""
    m = _ZONE_ID.match(the_id.strip("/"))
    if not m:
        raise ValueError(f"{the_id!r}: expected <paragraph id>/<witness>, optionally @<first>-<last>")
    start = int(m["start"]) if m["start"] else None
    end = int(m["end"]) if m["end"] else start
    if start is not None and (start < 1 or end < start):
        raise ValueError(f"bad word range in {the_id!r}: words are counted from 1, and the range is <first>-<last>")
    return m["pid"], m["witness"], start, end


def witnesses(db, pid: str) -> list[dict]:
    """The witnesses of a paragraph that have lines, each with its codex's title (a label for people) when the
    graph has one: [{"witness": "maz", "title": "Paris, Bibl. Mazarine, ms. 915"}, ...]."""
    return [{"witness": r[0], "title": r[1]} for r in db.execute(
        "SELECT DISTINCT w.witness, c.title FROM segment g JOIN witness w ON w.key = g.witness "
        "LEFT JOIN codex c ON c.id = w.codex WHERE g.pid = ? ORDER BY w.witness", (pid,))]


def zones(db, pid: str, witness: str, start: int | None = None, end: int | None = None,
          pad: int = DEFAULT_PAD) -> dict:
    q = ("SELECT g.first, g.last, g.surface, g.n, g.col, g.witness FROM segment g JOIN witness w ON w.key = g.witness "
         "WHERE g.pid = ? AND w.witness = ?")
    args: list = [pid, witness]
    total = db.execute("SELECT max(g.last) FROM segment g JOIN witness w ON w.key = g.witness "
                       "WHERE g.pid = ? AND w.witness = ?", args).fetchone()[0]
    if total is None:
        others = witnesses(db, pid)
        raise NotFound(f"no lines for paragraph {pid} in witness {witness}"
                       + (f"; witnesses with lines: {', '.join(w['witness'] for w in others)}" if others else ""))
    if start is not None:
        if start > total:
            raise NotFound(f"{pid}/{witness} has {total} words")
        q += " AND g.last >= ? AND g.first <= ?"
        args += [start, end]
    rows = db.execute(q + " ORDER BY g.first, g.surface, g.n", args).fetchall()
    surfaces: dict[int, Surface] = {}
    out_zones: list[dict] = []
    cur = None
    for r in rows:
        key = (r["surface"], r["col"])
        if cur is None or cur["_key"] != key or r["n"] < cur["_lines"][-1]:
            cur = {"_key": key, "_lines": [], "_first": r["first"], "_last": r["last"]}
            out_zones.append(cur)
        if r["n"] not in cur["_lines"]:
            cur["_lines"].append(r["n"])
        cur["_first"], cur["_last"] = min(cur["_first"], r["first"]), max(cur["_last"], r["last"])
    result = []
    for z in out_zones:
        skey, col = z["_key"]
        s = surfaces.get(skey) or surfaces.setdefault(skey, _surface_by_key(db, skey))
        ns = z["_lines"]
        boxes = {r["n"]: (r["x"], r["y"], r["w"], r["h"]) for r in db.execute(
            f"SELECT n, x, y, w, h FROM line WHERE surface = ? AND x IS NOT NULL AND n IN ({','.join('?' * len(ns))})",
            (skey, *ns))}
        shared = {r[0] for r in db.execute(
            f"SELECT DISTINCT n FROM segment WHERE surface = ? AND n IN (?, ?) AND pid != ?",
            (skey, ns[0], ns[-1], pid))}
        box = union(boxes.values())
        first, last = z["_first"], z["_last"]
        if start is not None:
            first, last = max(first, start), min(last, end)
        result.append({
            "surface": s.id, "canvas": s.canvas, "column": col,
            "lines": [f"{s.id}/{n}" for n in ns],
            "words": f"{first}-{last}",
            "box": s.canvas_box(box),
            "image": s.image_url(box, pad),
            "sharedFirstLine": ns[0] in shared,   # the first line also holds the end of the paragraph before
            "sharedLastLine": ns[-1] in shared,   # the last line also holds the start of the next one
            "linesWithoutBox": [f"{s.id}/{n}" for n in ns if n not in boxes],
        })
    rng = f"@{start}-{end}" if start is not None else ""
    return {"id": f"{pid}/{witness}{rng}", "paragraph": pid, "witness": witness, "words": total,
            "range": [start, min(end, total)] if start is not None else [1, total], "zones": result}


# --- search -----------------------------------------------------------------------------------------------------

def shortid_split(mid: str) -> tuple[str, str, str]:
    """'<expression>/<witness>' -> (expression, '/', witness)."""
    if mid.count("/") != 1:
        raise ValueError(f"not a manifestation id (<expression>/<witness>): {mid}")
    return mid.partition("/")


LINE_FACETS = ("codex", "codexType", "region", "century")
TYPE_TITLES = {"manuscript": "Manuscripts", "book": "Printed books"}


def _codices_by_filters(db, codex_type: str | None, regions: list[str], date_from: int | None,
                        date_to: int | None) -> list[str] | None:
    """The codices that pass the filters on the codex (None: no such filter). A date filter keeps the codices whose
    years overlap it; an unknown end counts as open (0779/ overlaps any range ending after 779), and undated codices
    are left out."""
    conds, args = [], []
    if codex_type:
        if codex_type not in TYPE_TITLES:
            raise search.QueryError("codexType: manuscript or book")
        conds.append("type = ?")
        args.append(codex_type)
    if regions:
        bad = [r for r in regions if r not in codex_meta.REGIONS and r != "unplaced"]
        if bad:
            raise search.QueryError(f"region {bad[0]!r}: one of {', '.join(codex_meta.REGIONS)}, or unplaced")
        named = [r for r in regions if r != "unplaced"]
        alts = [f"region IN ({','.join('?' * len(named))})"] if named else []
        if "unplaced" in regions:
            alts.append("region IS NULL")
        conds.append("(" + " OR ".join(alts) + ")")
        args += named
    if date_from is not None and date_to is not None and date_from > date_to:
        raise search.QueryError("dateFrom is after dateTo")
    if date_from is not None:
        conds.append("(not_after >= ? OR (not_after IS NULL AND not_before IS NOT NULL))")
        args.append(date_from)
    if date_to is not None:
        conds.append("(not_before <= ? OR (not_before IS NULL AND not_after IS NOT NULL))")
        args.append(date_to)
    if not conds:
        return None
    return [r[0] for r in db.execute(f"SELECT id FROM codex WHERE {' AND '.join(conds)} ORDER BY id", args)]


def _line_facets(db, where: str, args: list, names: tuple[str, ...], facet_limit: int) -> dict:
    """The corpus search's facet shape, {name: {count, values: [{id, title, count}]}} by count, over the matching
    lines. One grouped count by codex (the line's rowid holds its page); the other facets add up its rows."""
    for name in names:
        if name not in LINE_FACETS:
            raise search.QueryError(f"unknown facet {name}; use {', '.join(LINE_FACETS)}")
    per_codex = db.execute(f"SELECT s.codex, count(*) FROM line_fts JOIN surface s ON s.key = line_fts.rowid / "
                           f"{LINE_ROW} WHERE {where} GROUP BY s.codex", args).fetchall()
    about = {r["id"]: r for r in db.execute("SELECT * FROM codex")}
    out = {}
    for name in names:
        groups: dict[str, list] = {}  # id -> [title, count]
        for codex, n in per_codex:
            r = about.get(codex)
            if name == "codex":
                key, title = codex, (r["title"] if r else None) or codex
            elif name == "codexType":
                key = (r["type"] if r and "type" in r.keys() else None) or "unknown"
                title = TYPE_TITLES.get(key, "Unknown")
            elif name == "region":
                key = (r["region"] if r and "region" in r.keys() else None) or "unplaced"
                title = "Unplaced" if key == "unplaced" else key
            else:  # century
                date = None
                if r and "not_before" in r.keys() and (r["not_before"] is not None or r["not_after"] is not None):
                    date = codex_meta.Date(r["not_before"], r["not_after"])
                c = codex_meta.century(date)
                key, title = ("undated", "Undated") if c is None else (str(c), codex_meta.century_title(c))
            g = groups.setdefault(key, [title, 0])
            g[1] += n
        values = [{"id": k, "title": t, "count": c} for k, (t, c) in sorted(groups.items(), key=lambda kv: (-kv[1][1], kv[0]))]
        if name == "codex" and facet_limit > 0:
            values = values[:facet_limit]
        out[name] = {"count": len(groups), "values": values}
    return out


def search_lines(db, q: str, codex_id: str | None = None, limit: int = 20, offset: int = 0,
                 pad: int = DEFAULT_PAD, manifestation: str | None = None, boxed: bool = False,
                 codex_type: str | None = None, regions: list[str] | tuple = (), date_from: int | None = None,
                 date_to: int | None = None, facets: tuple[str, ...] = (), facet_limit: int = 50) -> dict:
    """Lines whose text matches q (the corpus search's syntax). codex_id: within one codex. manifestation:
    <expression>/<witness>, within one work in one witness (a IIIF manifest's lines). boxed: only lines with a box.
    codex_type, regions, date_from, date_to: only in the codices that pass (_codices_by_filters). facets: counts of
    the matching lines by codex, codexType, region, century (_line_facets). limit 0: the total and facets only."""
    query = search.parse(q)  # the corpus search's syntax and normalization; raises search.QueryError
    where, args = "line_fts MATCH ?", [query.fts]
    keys = []
    if manifestation:
        expression, _, witness = shortid_split(manifestation)
        found = db.execute("SELECT key, codex FROM witness WHERE expression = ? AND witness = ?",
                           (expression, witness)).fetchall()
        if not found:
            raise NotFound(f"no manifestation {manifestation} in the line index")
        keys = [r["key"] for r in found]
        codex_id = codex_id or found[0]["codex"]
    if codex_id:
        lo, hi = db.execute("SELECT min(key), max(key) FROM surface WHERE codex = ?", (codex_id,)).fetchone()
        if lo is None:
            raise NotFound(f"no codex {codex_id} in the line index")
        where += " AND line_fts.rowid BETWEEN ? AND ?"
        args += [lo * LINE_ROW, (hi + 1) * LINE_ROW - 1]
    regions = list(regions or ())
    chosen = _codices_by_filters(db, codex_type, regions, date_from, date_to)
    if chosen is not None:  # a codex's surfaces have consecutive keys (built one codex at a time)
        spans = db.execute(f"SELECT min(key), max(key) FROM surface WHERE codex IN ({','.join('?' * len(chosen))}) "
                           "GROUP BY codex", chosen).fetchall() if chosen else []
        if spans:
            where += " AND (" + " OR ".join("line_fts.rowid BETWEEN ? AND ?" for _ in spans) + ")"
            for lo, hi in spans:
                args += [lo * LINE_ROW, (hi + 1) * LINE_ROW - 1]
        else:
            where += " AND 0"
    if keys:  # a line of one of the manifestation's items (primary-key lookups, no scan)
        where += (f" AND EXISTS (SELECT 1 FROM line_text t WHERE t.surface = line_fts.rowid / {LINE_ROW}"
                  f" AND t.n = line_fts.rowid % {LINE_ROW} AND t.witness IN ({','.join('?' * len(keys))}))")
        args += keys
    if boxed:
        where += (f" AND EXISTS (SELECT 1 FROM line l WHERE l.surface = line_fts.rowid / {LINE_ROW}"
                  f" AND l.n = line_fts.rowid % {LINE_ROW} AND l.x IS NOT NULL)")
    try:
        total = db.execute(f"SELECT count(*) FROM line_fts WHERE {where}", args).fetchone()[0]
        rowids = [r[0] for r in db.execute(f"SELECT rowid FROM line_fts WHERE {where} ORDER BY rowid LIMIT ? OFFSET ?",
                                           (*args, limit, offset))] if limit else []
        facet_counts = _line_facets(db, where, args, facets, facet_limit) if facets else None
    except sqlite3.OperationalError as e:
        raise search.QueryError(f"can't search for {q!r}: {e}") from None
    results, surfaces = [], {}
    for rowid in rowids:
        key, n = divmod(rowid, LINE_ROW)
        s = surfaces.get(key) or surfaces.setdefault(key, _surface_by_key(db, key))
        row = db.execute("SELECT * FROM line WHERE surface = ? AND n = ?", (key, n)).fetchone()
        d = _line_dict(s, row, _texts(db, key, n).get(n), pad)
        d["surface"], d["canvas"] = s.id, s.canvas
        results.append(d)
    out = {"q": q, "codex": codex_id, "manifestation": manifestation}
    filters = {k: v for k, v in (("codexType", codex_type), ("region", regions), ("dateFrom", date_from),
                                 ("dateTo", date_to)) if v not in (None, [])}
    if filters:
        out["filters"] = filters
    out |= {"total": total, "limit": limit, "offset": offset, "results": results}
    if facet_counts is not None:
        out["facets"] = facet_counts
    return out
