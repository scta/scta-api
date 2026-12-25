"""Building the search index: one SQLite file with the canonical paragraphs, their metadata and an FTS5 index.

PROTOTYPE (branch `search`): design in docs/search.md, "Index design".

- Text: the corpus API's `plain` profile with punctuation stripped (`text.units`, the same code as `/texts`),
  so a paragraph's `words` is exactly its list of words under the word rule (docs/api-design.md).
- Metadata from the graph, per work, at build time: each paragraph's `isMemberOf` (every structure above it,
  the work included), the structures' titles and levels and their *specific*
  expression types (see `specific_types`), question titles and incipits (with the question titles above each
  incipit), and, globally, the works' titles, authors and work groups.
- Tables: `term` (every id, once), `para` (one row per paragraph), `member` (what each paragraph can be
  filtered and counted by), `fts` (contentless FTS5 over the normalized words).
"""

import re
import sqlite3
import time
import unicodedata
from collections import defaultdict
from pathlib import Path

import httpx

from . import config, sparql, text
from .resolve import resolve

P = "http://scta.info/property/"
R = sparql.SCTA
DC = "http://purl.org/dc/elements/1.1/"
DCT = "http://purl.org/dc/terms/"
AUT = "http://www.loc.gov/loc.terms/relators/AUT"

# The index's format. Raise it whenever a change to the schema or to what is stored would make an index built by
# older code wrong for this code: an instance that inherits an index of another format (deployments carry the
# allocation's data over, see scta-nomad/jobs/scta-api.nomad) rebuilds it instead of serving it. Indexes written
# before formats were recorded count as 1.
FORMAT = 3  # 2: incipits (term kind 'incipit', table incipit, ifts); 3: the plain text leaves out <del>

SCHEMA = """
CREATE TABLE term (key INTEGER PRIMARY KEY, kind TEXT NOT NULL, id TEXT NOT NULL, title TEXT, level INTEGER,
                   work INTEGER, UNIQUE (kind, id));  -- work: the work a question is in (for display)
CREATE TABLE para (rowid INTEGER PRIMARY KEY, id TEXT NOT NULL, work INTEGER NOT NULL, item INTEGER,
                   ord INTEGER, words TEXT NOT NULL, stable INTEGER NOT NULL);
CREATE TABLE work_author (work INTEGER, author INTEGER, PRIMARY KEY (work, author)) WITHOUT ROWID;
CREATE TABLE member (key INTEGER NOT NULL, para INTEGER NOT NULL, PRIMARY KEY (key, para)) WITHOUT ROWID;
CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT);
CREATE VIRTUAL TABLE fts USING fts5 (norm, content='', tokenize='unicode61 remove_diacritics 2');
-- the question titles (term kind 'question'), normalized like the paragraphs; rowid = term.key (target=questions)
CREATE VIRTUAL TABLE qfts USING fts5 (norm, content='', tokenize='unicode61 remove_diacritics 2');
-- the incipits (term kind 'incipit': a division's sctap:incipit, e.g. a law's opening words), with the question
-- titles of the divisions above it (outermost first, one per line) and its longTitle (the citation, for display)
CREATE TABLE incipit (key INTEGER PRIMARY KEY, long_title TEXT, titles TEXT);
-- incipit and titles normalized like the paragraphs; rowid = term.key (target=incipits)
CREATE VIRTUAL TABLE ifts USING fts5 (incipit, title, content='', tokenize='unicode61 remove_diacritics 2');
"""
INDEXES = """
CREATE INDEX para_id ON para (id);  -- not UNIQUE: 3 ids occur twice in the data (2026-11-29; docs/search.md)
CREATE INDEX para_order ON para (work, ord);
CREATE INDEX member_para ON member (para, key);
"""


# --- normalization (shared with search.py) ------------------------------------------------------------

_LIGATURES = str.maketrans({"æ": "e", "œ": "e", "j": "i", "v": "u"})


def normalize(word: str) -> str:
    """The form a word is searched by: lower case, no diacritics (ę -> e), æ/ae/œ -> e, j -> i, v -> u.
    One word in, one word out, so normalizing never changes the word count."""
    w = unicodedata.normalize("NFKD", word.lower())
    w = "".join(c for c in w if not unicodedata.combining(c))
    return w.replace("ae", "e").translate(_LIGATURES)


# --- graph queries ------------------------------------------------------------------------------------


def _sid(uri: str) -> str:
    return sparql.short_id(uri)


_TSV_ESCAPES = {"t": "\t", "n": "\n", "r": "\r", '"': '"', "\\": "\\", "'": "'"}


def _tsv_value(term: str) -> str:
    """A SPARQL TSV term as a plain value: <iri> -> iri, "text"@la or "3"^^<...> -> text, 3 -> 3."""
    if term.startswith("<") and term.endswith(">"):
        return term[1:-1]
    if term.startswith('"'):
        end = term.rfind('"')
        body = term[1:end]
        return re.sub(r"\\(.)", lambda m: _TSV_ESCAPES.get(m.group(1), m.group(1)), body)
    return term


def rows(query: str):
    """Stream a SELECT query's rows as dicts (unbound variables left out), uncached and without holding the
    whole answer: the large per-work queries return 100,000+ rows, and parsed as JSON they took ~0.5 GB."""
    try:
        with httpx.stream("GET", config.SPARQL_URL, params={"query": query},
                          headers={"Accept": "text/tab-separated-values"}, timeout=300) as r:
            if r.status_code == 404 or r.status_code >= 500:
                raise sparql.Unavailable(f"the SPARQL endpoint answered {r.status_code}")
            r.raise_for_status()
            lines = r.iter_lines()
            names = [v.lstrip("?") for v in next(lines).split("\t")]
            for line in lines:
                if not line:
                    continue
                yield {n: _tsv_value(v) for n, v in zip(names, line.split("\t")) if v}
    except httpx.TransportError as e:
        raise sparql.Unavailable(f"{type(e).__name__}: {e}") from None


Q_TYPES = f"""SELECT ?t ?title ?parent ?cat WHERE {{ ?t a <{R}expressionType> .
      OPTIONAL {{ ?t <{DC}title> ?title }} OPTIONAL {{ ?t <{DCT}isPartOf> ?parent }}
      OPTIONAL {{ ?t <{P}expressionType> ?cat }} }}"""


def specific_types(found: list[dict] | None = None) -> dict[str, dict]:
    """Expression types worth filtering by: {id: {"title", "parents"}}. A type counts if the graph declares it
    (`a scta:expressionType`) and no other type uses it as its own type: that leaves out the categories
    (distinctio, liber, prologus); the generic types on structures (quaestio, lectio, division, paragraph)
    aren't declared at all. `parents`: the types above it (`dct:isPartOf`), e.g. liber1-distinctio17 -> liber1.
    `found`: the answer to Q_TYPES, if the caller has it."""
    if found is None:
        found = sparql.select(Q_TYPES)
    categories = {_sid(r["cat"]) for r in found if "cat" in r}
    types: dict[str, dict] = {}
    for r in found:
        t = _sid(r["t"])
        if t in categories:
            continue
        e = types.setdefault(t, {"title": r.get("title", t), "parents": set()})
        if "parent" in r:
            e["parents"].add(_sid(r["parent"]))
    return types


def works() -> dict[str, dict]:
    """{work id: {"title", "authors": {id: name}, "groups": {id: title}}} for every work in a work group."""
    out: dict[str, dict] = {}
    for r in sparql.select(f"""SELECT ?w ?wt ?g ?gt WHERE {{ ?g a <{R}workGroup> ; <{P}hasExpression> ?w .
          OPTIONAL {{ ?w <{DC}title> ?wt }} OPTIONAL {{ ?g <{DC}title> ?gt }} }}"""):
        w = out.setdefault(_sid(r["w"]), {"title": r.get("wt", ""), "authors": {}, "groups": {}})
        w["groups"][_sid(r["g"])] = r.get("gt", "")
    for r in sparql.select(f"""SELECT ?w ?a ?at WHERE {{ ?g a <{R}workGroup> ; <{P}hasExpression> ?w .
          ?w <{AUT}> ?a . OPTIONAL {{ ?a <{DC}title> ?at }} }}"""):
        out[_sid(r["w"])]["authors"][_sid(r["a"])] = r.get("at", _sid(r["a"]))
    return out


def work_graph(work: str) -> tuple[dict, dict]:
    """For one work: paragraph -> its ancestors (isMemberOf), structure -> {"title", "level", "types", "question",
    "incipit", "longTitle"}.
    `question`: the structure's `questionTitle` (on questions and articles, e.g. "Utrum spes sit virtus theologica").
    `incipit`: its `incipit` (so far on the laws of the law collections, e.g. "Omnis anima sublimioribus"), and then
    its `longTitle` too (the citation, e.g. "Digest, Liber 2, 14, 1").
    (Not `totalOrderNumber`: it restarts at 1 in every item. Text order is the order of extraction.)"""
    w = sparql.iri(work)
    members: dict[str, set] = defaultdict(set)
    for r in rows(f"""SELECT ?p ?a WHERE {{ ?p <{P}isPartOfTopLevelExpression> {w} ;
          <{P}structureType> <{R}structureBlock> ; <{P}isMemberOf> ?a }}"""):
        members[_sid(r["p"])].add(_sid(r["a"]))
    structures: dict[str, dict] = {}
    for r in rows(f"""SELECT ?x ?title ?level ?t ?q ?inc ?lt WHERE {{ ?x <{P}isPartOfTopLevelExpression> {w} ;
          <{P}structureType> ?st FILTER (?st != <{R}structureBlock> && ?st != <{R}structureElement>)
          OPTIONAL {{ ?x <{DC}title> ?title }} OPTIONAL {{ ?x <{P}level> ?level }}
          OPTIONAL {{ ?x <{P}expressionType> ?t }} OPTIONAL {{ ?x <{P}questionTitle> ?q }}
          OPTIONAL {{ ?x <{P}incipit> ?inc OPTIONAL {{ ?x <{P}longTitle> ?lt }} }} }}"""):
        s = structures.setdefault(_sid(r["x"]), {"title": r.get("title", ""), "level": None, "types": set(),
                                                 "question": "", "incipit": "", "longTitle": ""})
        if r.get("q", "").strip():
            s["question"] = " ".join(r["q"].split())
        if r.get("inc", "").strip():
            s["incipit"] = " ".join(r["inc"].split())
            s["longTitle"] = " ".join(r.get("lt", "").split())
        if r.get("level", "").isdigit():
            s["level"] = int(r["level"])
        if "t" in r:
            s["types"].add(_sid(r["t"]))
    return members, structures


# --- building -------------------------------------------------------------------------------------------


class Builder:
    def __init__(self, path: Path):
        self.path = path
        if path.exists():
            path.unlink()
        self.db = sqlite3.connect(path)
        self.db.executescript("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF;" + SCHEMA)
        self.keys: dict[tuple[str, str], int] = {}
        self.incipits: dict[int, tuple[str, list[str]]] = {}  # incipit key -> (longTitle, question titles above it)
        self.stats = defaultdict(float)

    def key(self, kind: str, the_id: str, title: str | None = None, level: int | None = None,
            work: int | None = None) -> int:
        k = self.keys.get((kind, the_id))
        if k is None:
            title = " ".join(title.split()) if title else title  # graph titles can hold the TEI's newlines and indents
            k = self.db.execute("INSERT INTO term (kind, id, title, level, work) VALUES (?, ?, ?, ?, ?)",
                                (kind, the_id, title, level, work)).lastrowid
            self.keys[(kind, the_id)] = k
        return k

    def add_work(self, work: str, info: dict, types: dict[str, dict]) -> dict:
        t0 = time.time()
        members, structures = work_graph(work)
        t1 = time.time()
        res = resolve(work)
        units = text.units(res, text.TextOptions(punctuation=False)).units
        t2 = time.time()

        wkey = self.key("work", work, info.get("title"), 1)
        for a, name in info.get("authors", {}).items():
            self.db.execute("INSERT OR IGNORE INTO work_author VALUES (?, ?)", (wkey, self.key("author", a, name)))
        fixed = [wkey] + [self.key("workGroup", g, t) for g, t in info.get("groups", {}).items()] \
                       + [self.key("author", a, n) for a, n in info.get("authors", {}).items()]

        def type_keys(type_ids: set[str]) -> set[int]:
            out, todo = set(), [t for t in type_ids if t in types]
            while todo:  # each specific type with the types above it
                t = todo.pop()
                k = self.key("expressionType", t, types[t]["title"])
                if k not in out:
                    out.add(k)
                    todo.extend(p for p in types[t]["parents"] if p in types)
            return out

        # ancestors of an item, for paragraphs the graph doesn't know (taken from a known paragraph of the item)
        item_ancestors: dict[str, set] = {}
        for u in units:
            if u.id in members:
                item_ancestors.setdefault(u.item, {a for a in members[u.id]
                                                   if (structures.get(a, {}).get("level") or 99)
                                                   <= (structures.get(u.item, {}).get("level") or 0)})
        known = unknown = 0
        seen_incipits: dict[str, int] = {}
        rows, fts, member = [], [], []
        for position, u in enumerate(units):  # units come in text order: items in order, paragraphs in the file's
            if not u.text:
                continue
            ancestors = members.get(u.id)
            if ancestors:
                known += 1
            else:
                unknown += 1
                ancestors = item_ancestors.get(u.item, set()) | {u.item, work}
            keys = set(fixed)
            for a in ancestors:
                if a == work:
                    continue
                s = structures.get(a, {})
                keys.add(self.key("structure", a, s.get("title"), s.get("level")))
                keys |= type_keys(s.get("types", set()))
                if s.get("question"):  # the question or article it is in, as its own facet (same id as the structure)
                    keys.add(self.key("question", a, s["question"], s.get("level"), wkey))
                if s.get("incipit") and a not in seen_incipits:
                    seen_incipits[a] = self.key("incipit", a, s["incipit"], s.get("level"), wkey)
                    level = s.get("level") or 99
                    above = sorted((structures[b].get("level") or 0, structures[b]["question"]) for b in ancestors
                                   if b != a and structures.get(b, {}).get("question")
                                   and (structures[b].get("level") or 0) < level)
                    self.incipits[seen_incipits[a]] = (s.get("longTitle", ""), [t for _, t in above])
                if s.get("incipit"):
                    keys.add(seen_incipits[a])
            ikey = self.key("structure", u.item, structures.get(u.item, {}).get("title"),
                            structures.get(u.item, {}).get("level"))
            words = u.text
            rowid = self.db.execute(
                "INSERT INTO para (id, work, item, ord, words, stable) VALUES (?, ?, ?, ?, ?, ?)",
                (u.id, wkey, ikey, position, words, 0 if u.tmp_id else 1)).lastrowid
            fts.append((rowid, " ".join(normalize(w) for w in words.split())))
            member.extend((k, rowid) for k in keys)
        self.db.executemany("INSERT INTO fts (rowid, norm) VALUES (?, ?)", fts)
        self.db.executemany("INSERT OR IGNORE INTO member VALUES (?, ?)", member)
        t3 = time.time()
        self.stats["sparql"] += t1 - t0
        self.stats["extract"] += t2 - t1
        self.stats["insert"] += t3 - t2
        return {"work": work, "paragraphs": known + unknown, "not_in_graph": unknown,
                "member_rows": len(member), "sparql_s": round(t1 - t0, 1), "extract_s": round(t2 - t1, 1)}

    def finish(self) -> None:
        t = time.time()
        self.db.executemany("INSERT INTO qfts (rowid, norm) VALUES (?, ?)",
                            [(k, " ".join(normalize(w) for w in title.split())) for k, title in
                             self.db.execute("SELECT key, title FROM term WHERE kind = 'question'")])
        incipits = dict(self.db.execute("SELECT key, title FROM term WHERE kind = 'incipit'"))
        self.db.executemany("INSERT INTO incipit VALUES (?, ?, ?)",
                            [(k, lt, "\n".join(ts)) for k, (lt, ts) in self.incipits.items()])
        self.db.executemany("INSERT INTO ifts (rowid, incipit, title) VALUES (?, ?, ?)",
                            [(k, " ".join(normalize(w) for w in incipits[k].split()),
                              " ".join(normalize(w) for t in ts for w in t.split()))
                             for k, (_, ts) in self.incipits.items()])
        self.db.executescript(INDEXES)
        self.db.execute("INSERT INTO fts (fts) VALUES ('optimize')")
        self.db.execute("INSERT INTO qfts (qfts) VALUES ('optimize')")
        self.db.execute("INSERT INTO ifts (ifts) VALUES ('optimize')")
        self.db.execute("INSERT INTO meta VALUES ('built', datetime('now'))")
        self.db.execute("INSERT INTO meta VALUES ('format', ?)", (str(FORMAT),))
        self.db.commit()
        self.db.execute("VACUUM")
        self.db.close()
        self.stats["finish"] += time.time() - t


def build(path: Path, work_ids: list[str] | None = None, log=print) -> dict:
    t = time.time()
    # The build's queries are each run once: keep the SPARQL cache small, so it doesn't hold every result.
    sparql.CACHE.size = min(sparql.CACHE.size, 256)
    all_works = works()
    types = specific_types()
    b = Builder(path)
    failed, empty = {}, []
    for w in work_ids or sorted(all_works):
        # A work's queries and extraction all run before anything is written, so a failure leaves no rows.
        try:
            r = b.add_work(w, all_works.get(w, {"title": w}), types)
        except Exception as e:  # noqa: BLE001: one work's failure must not stop the others
            failed[w] = f"{type(e).__name__}: {e}"
            log({"work": w, "error": failed[w]})
            continue
        if r["paragraphs"] == 0:
            empty.append(w)
        log(r)
    b.finish()
    return {"seconds": round(time.time() - t, 1), **{k: round(v, 1) for k, v in b.stats.items()},
            "bytes": path.stat().st_size, "failed": failed, "empty": empty}



if __name__ == "__main__":
    # python -m scta_api.search_index OUT.sqlite [work ...]: what search_build.py runs (one JSON line per work on
    # stdout, the totals last); also scripts/build_search_index.py.
    import json
    import sys

    _out, _works = Path(sys.argv[1]), sys.argv[2:] or None
    _summary = build(_out, _works, log=lambda r: print(json.dumps(r), flush=True))
    print(json.dumps({"summary": _summary}), flush=True)
