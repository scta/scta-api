"""Searching the index built by search_index.py: FTS5 finds the paragraphs, Python finds the words.

PROTOTYPE (branch `search`): design in docs/search.md.

- The query is FTS5 syntax: words (all must occur), "phrases", prefix* and "phrase prefix"*, OR, NOT, NEAR(a b, 5), parentheses, and
  ^ before a word or "phrase" for one that must come first (in a paragraph, a title, an incipit).
  Its words are normalized like the index (`search_index.normalize`); operators are left alone.
- target: paragraphs (the text), questions (question titles), incipits (each result a division with an incipit, e.g.
  a law; `title` takes words that must occur in the question titles above it, e.g. "de pactis").
- Filters: "the paragraph is a member of X". `within` (a work, any structure in one, or a paragraph), `workGroup`, `author`,
  `expressionType`. Several values of one filter: any of them; different filters: all of them.
- Each result is one paragraph with its hits: word ranges (`<pid>@<start>-<end>`, 1-based, both ends
  included, counted by the word rule) and a snippet of `context` words on each side.
"""

import re
import sqlite3
from dataclasses import dataclass, field

from .search_index import normalize

FILTERS = {"within": ("work", "structure"), "workGroup": ("workGroup",), "author": ("author",),
           "expressionType": ("expressionType",)}
FACETS = ("author", "work", "workGroup", "question", "expressionType", "within")
MAX_HITS = 20  # hits listed per paragraph (the count is always complete)


class QueryError(ValueError):
    """The query or a parameter can't be used (answered with 400)."""


# --- the query ------------------------------------------------------------------------------------------

_TOKEN = re.compile(r'\^|"[^"]*"\*?|\(|\)|,|\bNEAR\b|\bAND\b|\bOR\b|\bNOT\b|[^\s"(),^]+')
_OPERATORS = {"AND", "OR", "NOT", "NEAR", "(", ")", ","}
_WORDS = re.compile(r"[\w§]+")


@dataclass
class Query:
    fts: str                                        # what goes to FTS5
    terms: list[tuple[list[str], bool]] = field(default_factory=list)  # (normalized words, prefix) to find
    first: set[int] = field(default_factory=set)    # the terms (by index) that must come first (^)


def parse(q: str) -> Query:
    """Normalize the words of an FTS5 query and list the terms (words, phrases, prefixes) to highlight.
    Terms after NOT aren't highlighted."""
    out, terms, first, negate, anchor = [], [], set(), False, False
    for tok in _TOKEN.findall(q):
        if tok == "^":
            anchor = True
            continue
        if tok in _OPERATORS:
            out.append(tok)
            negate = tok == "NOT" or (negate and tok in ("(",))
            continue
        if tok.isdigit() and out and out[-1] == ",":  # the distance in NEAR(a b, 5)
            out.append(tok)
            continue
        quoted = tok.startswith('"')
        prefix = tok.endswith("*")  # on a "phrase"*, its last word is a prefix
        words = [normalize(w) for w in _WORDS.findall(tok)]
        if not words:
            continue
        out.append(("^ " if anchor else "") + (('"' + " ".join(words) + '"') if quoted or len(words) > 1
                                               else words[0]) + ("*" if prefix else ""))
        if not negate:
            if anchor:
                first.add(len(terms))
            terms.append((words, prefix))
        anchor = False
        if tok != "(":
            negate = False
    if not terms:
        raise QueryError("q has no words to search for")
    return Query(" ".join(out), terms, first)


def ranges(words: list[str], terms: list[tuple[list[str], bool]], first: set[int] = frozenset()) -> list[tuple[int, int]]:
    """Where the terms occur in a paragraph's words: [(start, end)], 1-based, both ends included, in order.
    The terms numbered in `first` count only at the start."""
    norm = [normalize(w) for w in words]
    found = set()
    for n_term, (tw, prefix) in enumerate(terms):
        n = len(tw)
        for i in range(1 if n_term in first else len(norm) - n + 1):
            if all(norm[i + j] == tw[j] for j in range(n - 1)) and \
                    (norm[i + n - 1].startswith(tw[-1]) if prefix else norm[i + n - 1] == tw[-1]):
                found.add((i + 1, i + n))
    return sorted(found)


# --- searching ----------------------------------------------------------------------------------------


def _keys(db, name: str, values: list[str]) -> tuple[list[int], list[int]]:
    """The term keys a filter's values name, and (for `within` only) the paragraphs it names directly:
    `within` takes any structure or work, and also a paragraph (search inside the focused paragraph)."""
    kinds = FILTERS[name]
    marks = ",".join("?" * len(kinds))
    keys, paras = [], []
    for v in values:
        row = db.execute(f"SELECT key FROM term WHERE id = ? AND kind IN ({marks})", (v, *kinds)).fetchone()
        if row is not None:
            keys.append(row[0])
            continue
        para = db.execute("SELECT rowid FROM para WHERE id = ?", (v,)).fetchone() if name == "within" else None
        if para is None:
            raise QueryError(f"{name}={v}: not in the search index")
        paras.append(para[0])
    return keys, paras


def search(db: sqlite3.Connection, q: str, filters: dict[str, list[str]] | None = None, sort: str = "relevance",
           limit: int = 20, offset: int = 0, context: int = 10, facets: tuple[str, ...] = (),
           facet_limit: int = 50, question_filter: str = "", target: str = "paragraphs", title: str = "") -> dict:
    """target="paragraphs" (the text), "questions" (the question titles: each result a question or article) or
    "incipits" (each result a division with an incipit; q searches the incipits, `title` the question titles above
    them, and either may be empty)."""
    if target not in ("paragraphs", "questions", "incipits"):
        raise QueryError("target: paragraphs, questions or incipits")
    if title.strip() and target != "incipits":
        raise QueryError("title: only with target=incipits")
    query = parse(q) if target != "incipits" else None
    filters = {k: v for k, v in (filters or {}).items() if v}
    # FTS5 first (materialized), then each filter as an EXISTS on member (para, key): a filter inside the FTS
    # query (rowid IN (...)) made SQLite pick a slow plan (4 s for potent* by one author; 2026-11-29).
    conds, fargs = [], []
    within_keys = []
    for name, values in filters.items():
        if name not in FILTERS:
            raise QueryError(f"unknown filter {name}")
        keys, paras = _keys(db, name, values)
        if name == "within":
            within_keys = keys if not paras else []
        alts = []
        if keys:
            alts.append(f"EXISTS (SELECT 1 FROM member WHERE para = f.rowid AND key IN ({','.join('?' * len(keys))}))")
        if paras:
            alts.append(f"f.rowid IN ({','.join('?' * len(paras))})")
        conds.append("(" + " OR ".join(alts) + ")")
        fargs += keys + paras
    if target == "incipits":
        return _search_incipits(db, q, title, filters, conds, fargs, within_keys, sort, limit, offset, facets,
                                facet_limit, question_filter)
    if target == "questions":
        return _search_questions(db, q, query, filters, conds, fargs, within_keys, sort, limit, offset, facets,
                                 facet_limit, question_filter)
    matches = ("SELECT f.rowid AS rowid, f.rank AS rank FROM "
               "(SELECT rowid, rank FROM fts WHERE fts MATCH ?) f" + (" WHERE " + " AND ".join(conds) if conds else ""))
    args = [query.fts] + fargs

    if sort == "relevance":
        order = "m.rank"
    elif sort == "text":
        works = db.execute(f"SELECT count(DISTINCT p.work) FROM ({matches}) m JOIN para p ON p.rowid = m.rowid",
                           args).fetchone()[0]
        if works > 1:
            raise QueryError("sort=text needs a search within one work (within=<a work or a part of one>)")
        order = "p.ord, p.rowid"
    elif sort == "alphabetical":
        raise QueryError("sort=alphabetical: only with target=questions or target=incipits")
    else:
        raise QueryError("sort: relevance or text")

    try:
        total = db.execute(f"SELECT count(*) FROM ({matches})", args).fetchone()[0]
        page = db.execute(f"""SELECT p.id, p.words, p.stable, w.id, w.title, i.id, i.title, p.work
            FROM ({matches}) m JOIN para p ON p.rowid = m.rowid
            JOIN term w ON w.key = p.work LEFT JOIN term i ON i.key = p.item
            ORDER BY {order} LIMIT ? OFFSET ?""", args + [limit, offset]).fetchall()
    except sqlite3.OperationalError as e:
        raise QueryError(f"q: {e}") from None

    authors = {}
    results = []
    for pid, words, stable, wid, wtitle, iid, ititle, wkey in page:
        if wkey not in authors:
            authors[wkey] = [{"id": a, "title": t} for a, t in db.execute(
                "SELECT t.id, t.title FROM work_author wa JOIN term t ON t.key = wa.author WHERE wa.work = ?",
                (wkey,))]
        ws = words.split()
        found = ranges(ws, query.terms)
        hits = [{"id": f"{pid}@{s}-{e}", "range": f"{s}-{e}",
                 "before": " ".join(ws[max(0, s - 1 - context):s - 1]),
                 "hit": " ".join(ws[s - 1:e]),
                 "after": " ".join(ws[e:e + context])} for s, e in found[:MAX_HITS]]
        r = {"id": pid, "work": {"id": wid, "title": wtitle}, "author": authors[wkey],
             "item": {"id": iid, "title": ititle}, "hitCount": len(found), "hits": hits}
        if not stable:
            r["stable"] = False  # a tmp: id: its word ranges aren't stable ids
        results.append(r)

    out = {"query": {"q": q, "target": "paragraphs", "filters": filters, "titles": _titles(db, filters), "sort": sort, "limit": limit, "offset": offset},
           "total": total, "results": results}
    if facets:
        out["facets"] = _facets(db, matches, args, facets, within_keys, facet_limit, question_filter)
    return out


def _titles(db, filters: dict) -> dict:
    titles = {}  # the filter values' titles, so a client can show "Difficultates circa fidem", not l1-Dd1e339
    for values in filters.values():
        for v in values:
            row = db.execute("SELECT title FROM term WHERE id = ? AND title IS NOT NULL AND title != '' "
                             "AND kind NOT IN ('question', 'incipit') ORDER BY key", (v,)).fetchone()
            if row:
                titles[v] = row[0]
    return titles


def _search_questions(db, q, query, filters, conds, fargs, within_keys, sort, limit, offset, facets, facet_limit,
                      question_filter) -> dict:
    """The questions and articles whose title matches q (qfts), kept if one of their paragraphs passes the filters.
    Each result: the question, its work and author, how many paragraphs it holds, where q occurs in its title."""
    pconds = [c.replace("f.rowid", "mb.para") for c in conds]
    keep = (f"AND EXISTS (SELECT 1 FROM member mb WHERE mb.key = t.key AND {' AND '.join(pconds)})" if pconds else "")
    found = (f"SELECT t.key AS key, q.rank AS rank FROM (SELECT rowid, rank FROM qfts WHERE qfts MATCH ?) q "
             f"JOIN term t ON t.key = q.rowid WHERE t.kind = 'question' {keep}")
    args = [query.fts] + fargs
    if sort == "relevance":
        order = "f.rank"
    elif sort == "text":
        order = "w.title, t.key"  # by work, then in the order the build met them (text order within a work)
    elif sort == "alphabetical":
        order = "t.title COLLATE NOCASE, t.key"  # by the title (or incipit) itself, e.g. to browse by letter
    else:
        raise QueryError("sort: relevance, text or alphabetical")
    try:
        total = db.execute(f"SELECT count(*) FROM ({found})", args).fetchone()[0]
        page = db.execute(f"""SELECT t.id, t.title, t.work, w.id, w.title,
              (SELECT count(*) FROM member m WHERE m.key = t.key)
            FROM ({found}) f JOIN term t ON t.key = f.key LEFT JOIN term w ON w.key = t.work
            ORDER BY {order} LIMIT ? OFFSET ?""", args + [limit, offset]).fetchall()
    except sqlite3.OperationalError as e:
        raise QueryError(f"q: {e}") from None
    authors, results = {}, []
    for qid, title, wkey, wid, wtitle, n in page:
        if wkey not in authors:
            authors[wkey] = [{"id": a, "title": t} for a, t in db.execute(
                "SELECT t.id, t.title FROM work_author wa JOIN term t ON t.key = wa.author WHERE wa.work = ?",
                (wkey,))]
        results.append({"id": qid, "title": title, "work": {"id": wid, "title": wtitle}, "author": authors[wkey],
                        "paragraphs": n,
                        "titleHits": [f"{a}-{b}" for a, b in ranges((title or "").split(), query.terms)]})
    out = {"query": {"q": q, "target": "questions", "filters": filters, "titles": _titles(db, filters), "sort": sort,
                     "limit": limit, "offset": offset}, "total": total, "results": results}
    if facets:  # counted over the paragraphs of the matching questions (that pass the filters)
        paras = (f"SELECT DISTINCT mb.para AS rowid FROM ({found}) f JOIN member mb ON mb.key = f.key"
                 + (f" WHERE {' AND '.join(pconds)}" if pconds else ""))
        out["facets"] = _facets(db, paras, args + fargs, tuple(f for f in facets if f != "question"), within_keys,
                                facet_limit, question_filter)
    return out


def _search_incipits(db, q, title, filters, conds, fargs, within_keys, sort, limit, offset, facets, facet_limit,
                     question_filter) -> dict:
    """The divisions whose incipit matches q and the question titles above which match `title` (ifts), kept if one
    of their paragraphs passes the filters. Each result: the division, its incipit, its longTitle (the citation),
    the question titles above it (outermost first), its work and author, its paragraph count, and where q and
    `title` occur."""
    iq = parse(q) if q.strip() else None
    tq = parse(title) if title.strip() else None
    if not iq and not tq:
        raise QueryError("q or title: give words to find in the incipits or in the titles above them")
    match = " AND ".join(f"{col} : ({x.fts})" for col, x in (("incipit", iq), ("title", tq)) if x)
    pconds = [c.replace("f.rowid", "mb.para") for c in conds]
    keep = (f"AND EXISTS (SELECT 1 FROM member mb WHERE mb.key = t.key AND {' AND '.join(pconds)})" if pconds else "")
    found = (f"SELECT t.key AS key, i.rank AS rank FROM (SELECT rowid, rank FROM ifts WHERE ifts MATCH ?) i "
             f"JOIN term t ON t.key = i.rowid WHERE t.kind = 'incipit' {keep}")
    args = [match] + fargs
    if sort == "relevance":
        order = "f.rank, t.key"
    elif sort == "text":
        order = "w.title, t.key"  # by work, then in the order the build met them (text order within a work)
    elif sort == "alphabetical":
        order = "t.title COLLATE NOCASE, t.key"  # by the title (or incipit) itself, e.g. to browse by letter
    else:
        raise QueryError("sort: relevance, text or alphabetical")
    try:
        total = db.execute(f"SELECT count(*) FROM ({found})", args).fetchone()[0]
        page = db.execute(f"""SELECT t.id, t.title, t.work, w.id, w.title, inc.long_title, inc.titles,
              (SELECT count(*) FROM member m WHERE m.key = t.key)
            FROM ({found}) f JOIN term t ON t.key = f.key LEFT JOIN term w ON w.key = t.work
            LEFT JOIN incipit inc ON inc.key = t.key
            ORDER BY {order} LIMIT ? OFFSET ?""", args + [limit, offset]).fetchall()
    except sqlite3.OperationalError as e:
        raise QueryError(f"q or title: {e}") from None

    def hits(text, query):
        return [f"{a}-{b}" for a, b in ranges(_WORDS.findall(text or ""), query.terms, query.first)] if query else []

    authors, results = {}, []
    for iid, incipit, wkey, wid, wtitle, long_title, titles, n in page:
        if wkey not in authors:
            authors[wkey] = [{"id": a, "title": t} for a, t in db.execute(
                "SELECT t.id, t.title FROM work_author wa JOIN term t ON t.key = wa.author WHERE wa.work = ?",
                (wkey,))]
        results.append({"id": iid, "incipit": incipit, "longTitle": long_title or "",
                        "titles": [{"title": t, "hits": hits(t, tq)} for t in (titles or "").split("\n") if t],
                        "work": {"id": wid, "title": wtitle}, "author": authors[wkey], "paragraphs": n,
                        "incipitHits": hits(incipit, iq)})
    out = {"query": {"q": q, "title": title, "target": "incipits", "filters": filters,
                     "titles": _titles(db, filters), "sort": sort, "limit": limit, "offset": offset},
           "total": total, "results": results}
    if facets:  # counted over the paragraphs of the matching divisions (that pass the filters)
        paras = (f"SELECT DISTINCT mb.para AS rowid FROM ({found}) f JOIN member mb ON mb.key = f.key"
                 + (f" WHERE {' AND '.join(pconds)}" if pconds else ""))
        out["facets"] = _facets(db, paras, args + fargs, facets, within_keys, facet_limit, question_filter)
    return out


# Facets with a bounded number of values (about 400 works, fewer authors, 16 work groups, 511 sections) come in full,
# so a client can filter and sort the whole list; the parts of a work (thousands of items in the largest) are cut to
# `facet_limit` (0: all).
FULL_FACETS = {"author", "work", "workGroup", "expressionType"}


def _facets(db, matches: str, args: list, names: tuple[str, ...], within_keys: list[int],
            facet_limit: int = 50, question_filter: str = "") -> dict:
    """{facet: {"count": distinct values, "values": [{id, title, count}] by count}}. Counting every group costs the
    same as counting the top ones (SQLite groups them all either way), so the cut is only in what is sent."""
    out = {}
    for name in names:
        if name not in FACETS:
            raise QueryError(f"unknown facet {name}; use {', '.join(FACETS)}")
        if name == "within":
            if len(within_keys) != 1:
                continue  # the parts one level down make sense only below one chosen work or structure
            level = db.execute("SELECT level FROM term WHERE key = ?", within_keys).fetchone()[0] or 0
            cond, cargs = "t.kind = 'structure' AND t.level = ?", [level + 1]
        else:
            cond, cargs = "t.kind = ?", [name]
        rows = db.execute(f"""SELECT t.id, t.title, count(*) c, w.title FROM ({matches}) m
            JOIN member mb ON mb.para = m.rowid JOIN term t ON t.key = mb.key LEFT JOIN term w ON w.key = t.work
            WHERE {cond} GROUP BY t.key ORDER BY c DESC, t.title""", args + cargs).fetchall()
        count = len(rows)
        if name == "question" and question_filter.strip():
            # the question titles that contain these words (any order, letters normalized like the index)
            words = [normalize(w) for w in question_filter.split()]
            rows = [r for r in rows if all(w in " ".join(normalize(x) for x in (r[1] or "").split()) for w in words)]
        shown = rows if name in FULL_FACETS or facet_limit <= 0 else rows[:facet_limit]
        values = []
        for i, t, c, wt in shown:
            v = {"id": i, "title": t, "count": c}
            if wt:
                v["work"] = wt  # questions: which work they are in
            values.append(v)
        out[name] = {"count": count, "values": values}
        if name == "question" and question_filter.strip():
            out[name]["matching"] = len(rows)
    return out
