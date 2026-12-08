"""The citations index: every quotation and reference in the SCTA graph, with what it cites, in one SQLite file.

The triplestore is the source: scta-rdf has already harvested the `<quote>` and `<ref>` elements of the TEI (their
`@source`) into the graph, and this module only copies that into a form that is quick to query: the word range as
two integers (so "citations into words 40-80" is one comparison), and every ancestor of both ends in a table (so
"everything Book II cites" or "who cites anything in this work" is one join). Nothing here reads the TEI, so there
is one harvesting logic, scta-rdf's; the index changes when the graph does (nightly).

**The graph's shape** (what the queries below read). A quotation or reference is an expression-level structure
element (`sctap:structureElementType` sctar:structureElementQuote or sctar:structureElementRef) with
`sctap:source`, in one of two forms:

    ?e sctap:source <paragraph-or-verse> .                                  # the whole resource, no range
    ?e sctap:source [ sctap:source <paragraph> ;                           # a word range of it, by the word rule
                      sctap:canonicalRangeStart 1 ; sctap:canonicalRangeEnd 4 ] .

An element may have several sources (each is a row here). Its text is `sctap:structureElementText`, the editor's
reference `sctap:citation`, its paragraph `sctap:isPartOfStructureBlock`, its ancestors `sctap:isMemberOf`.

- **Build:** about four minutes of SPARQL (five streamed queries), seconds of SQLite. A new file is written next to
  the old one and renamed over it, so requests always read a whole index. When: citations_build.py.
- `FORMAT`: raise it when a change makes an existing index wrong for this code (an inherited one is then rebuilt).

Build one by hand: `python -m scta_api.citations_index OUT.sqlite`.
"""

import argparse
import json
import logging
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .search_index import rows
from .sparql import SCTA, SCTAP, short_id

log = logging.getLogger("scta_api.citations_index")

FORMAT = 1

DC_TITLE = "http://purl.org/dc/elements/1.1/title"
AUT = "http://www.loc.gov/loc.terms/relators/AUT"
KINDS = {f"{SCTA}structureElementQuote": "quote", f"{SCTA}structureElementRef": "ref"}

SCHEMA = """
CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE citation (
    element TEXT NOT NULL,     -- the <quote> or <ref> (its SCTA id)
    kind TEXT NOT NULL,        -- quote | ref
    paragraph TEXT,            -- the paragraph it is in
    work TEXT,                 -- the top-level expression it is in
    text TEXT,                 -- its words, whitespace collapsed
    note TEXT,                 -- the editor's reference (sctap:citation), whitespace collapsed
    source TEXT NOT NULL,      -- what it cites (a paragraph, a verse, rarely a larger part)
    start INTEGER,             -- the cited word range, by the word rule; NULL: the whole source
    "end" INTEGER,
    source_work TEXT,          -- the top-level expression of the source
    UNIQUE (element, source, start, "end")
);
CREATE INDEX idx_citation_element ON citation(element);
CREATE INDEX idx_citation_source ON citation(source);
-- every ancestor of a citing element, and the element itself and its paragraph
CREATE TABLE element_member (element TEXT NOT NULL, ancestor TEXT NOT NULL, PRIMARY KEY (ancestor, element))
    WITHOUT ROWID;
-- every ancestor of a source, and the source itself
CREATE TABLE source_member (source TEXT NOT NULL, ancestor TEXT NOT NULL, PRIMARY KEY (ancestor, source))
    WITHOUT ROWID;
-- titles and order of the paragraphs and sources
CREATE TABLE resource (id TEXT PRIMARY KEY, title TEXT, work TEXT, ord INTEGER);
CREATE TABLE work (id TEXT PRIMARY KEY, title TEXT, author TEXT, author_title TEXT);
"""

# The elements that cite, and what they cite (with the range, if any): one row per (element, source).
_SOURCE = (f"?e <{SCTAP}source> ?s ; a <{SCTA}expression> . "
           f"OPTIONAL {{ ?s <{SCTAP}source> ?s2 }} BIND(COALESCE(?s2, ?s) AS ?src) FILTER(isIRI(?src))")
Q_CITATIONS = f"""SELECT ?e ?type ?para ?work ?text ?note ?src ?start ?end WHERE {{
  ?e <{SCTAP}source> ?s ; a <{SCTA}expression> ; <{SCTAP}structureElementType> ?type .
  OPTIONAL {{ ?e <{SCTAP}isPartOfStructureBlock> ?para }}
  OPTIONAL {{ ?e <{SCTAP}isPartOfTopLevelExpression> ?work }}
  OPTIONAL {{ ?e <{SCTAP}structureElementText> ?text }}
  OPTIONAL {{ ?e <{SCTAP}citation> ?note }}
  OPTIONAL {{ ?s <{SCTAP}source> ?s2 .
             OPTIONAL {{ ?s <{SCTAP}canonicalRangeStart> ?start }} OPTIONAL {{ ?s <{SCTAP}canonicalRangeEnd> ?end }} }}
  BIND(COALESCE(?s2, ?s) AS ?src) FILTER(isIRI(?src)) }}"""
Q_ELEMENT_MEMBERS = f"SELECT DISTINCT ?e ?a WHERE {{ ?e <{SCTAP}source> ?s ; a <{SCTA}expression> ; <{SCTAP}isMemberOf> ?a }}"
Q_SOURCE_MEMBERS = f"SELECT DISTINCT ?src ?a WHERE {{ {_SOURCE} ?src <{SCTAP}isMemberOf> ?a }}"
Q_RESOURCES = f"""SELECT DISTINCT ?r ?lt ?t ?work ?ord WHERE {{
  {{ {_SOURCE} BIND(?src AS ?r) }} UNION {{ ?e <{SCTAP}source> ?s ; a <{SCTA}expression> ; <{SCTAP}isPartOfStructureBlock> ?r }}
  OPTIONAL {{ ?r <{SCTAP}longTitle> ?lt }} OPTIONAL {{ ?r <{DC_TITLE}> ?t }}
  OPTIONAL {{ ?r <{SCTAP}isPartOfTopLevelExpression> ?work }} OPTIONAL {{ ?r <{SCTAP}totalOrderNumber> ?ord }} }}"""
Q_WORKS = f"""SELECT ?w ?t ?au ?aut WHERE {{ ?w <{SCTAP}level> "1" ; a <{SCTA}expression> .
  OPTIONAL {{ ?w <{DC_TITLE}> ?t }} OPTIONAL {{ ?w <{AUT}> ?au . OPTIONAL {{ ?au <{DC_TITLE}> ?aut }} }} }}"""


def _squash(s: str | None) -> str | None:
    return re.sub(r"\s+", " ", s).strip() or None if s else None


def _int(s: str | None) -> int | None:
    try:
        return int(s) if s else None
    except ValueError:
        return None


def _sid(uri: str | None) -> str | None:
    return short_id(uri) if uri else None


# --- build ----------------------------------------------------------------------------------------------------

def build(out: Path) -> dict:
    """Write the index to out (via out.building, renamed at the end). Returns a summary."""
    tmp = out.with_name(out.name + ".building")
    tmp.unlink(missing_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(tmp)
    try:
        db.executescript(SCHEMA)
        log.info("citations: the citing elements and their sources")
        cit = []
        for r in rows(Q_CITATIONS):
            kind = KINDS.get(r.get("type", ""))
            if not kind:
                continue
            start, end = _int(r.get("start")), _int(r.get("end"))
            if (start is None) != (end is None):  # half a range is no range
                start = end = None
            cit.append((_sid(r["e"]), kind, _sid(r.get("para")), _sid(r.get("work")), _squash(r.get("text")),
                        _squash(r.get("note")), _sid(r["src"]), start, end))
        # an element with two texts or notes in the graph comes back twice: the first row wins
        db.executemany('INSERT OR IGNORE INTO citation (element, kind, paragraph, work, text, note, source, start, '
                       '"end") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', cit)

        log.info("citations: the ancestors of the citing elements")
        db.executemany("INSERT OR IGNORE INTO element_member VALUES (?, ?)",
                       ((_sid(r["e"]), _sid(r["a"])) for r in rows(Q_ELEMENT_MEMBERS)))
        db.execute("INSERT OR IGNORE INTO element_member SELECT DISTINCT element, element FROM citation")
        db.execute("INSERT OR IGNORE INTO element_member SELECT DISTINCT element, paragraph FROM citation "
                   "WHERE paragraph IS NOT NULL")

        log.info("citations: the ancestors of the sources")
        db.executemany("INSERT OR IGNORE INTO source_member VALUES (?, ?)",
                       ((_sid(r["src"]), _sid(r["a"])) for r in rows(Q_SOURCE_MEMBERS)))
        db.execute("INSERT OR IGNORE INTO source_member SELECT DISTINCT source, source FROM citation")

        log.info("citations: titles of the paragraphs and sources")
        db.executemany("INSERT OR IGNORE INTO resource VALUES (?, ?, ?, ?)",
                       ((_sid(r["r"]), _squash(r.get("lt") or r.get("t")), _sid(r.get("work")), _int(r.get("ord")))
                        for r in rows(Q_RESOURCES)))
        db.executemany("INSERT OR IGNORE INTO work VALUES (?, ?, ?, ?)",
                       ((_sid(r["w"]), _squash(r.get("t")), _sid(r.get("au")), _squash(r.get("aut")))
                        for r in rows(Q_WORKS)))
        db.execute("UPDATE citation SET source_work = (SELECT work FROM resource WHERE id = citation.source)")

        n = db.execute("SELECT count(*), count(start), count(DISTINCT element), count(DISTINCT source) "
                       "FROM citation").fetchone()
        built = datetime.now(timezone.utc).isoformat(timespec="seconds")
        summary = {"citations": n[0], "with_range": n[1], "elements": n[2], "sources": n[3]}
        db.executemany("INSERT INTO meta VALUES (?, ?)", [
            ("format", str(FORMAT)), ("built", built), ("summary", json.dumps(summary))])
        db.commit()
    finally:
        db.close()
    os.replace(tmp, out)
    return {"built": built, **summary}


def info(path: Path) -> dict | None:
    """What an index file says about itself, or None if there is none (or it has another format)."""
    if not path.is_file():
        return None
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            meta = dict(db.execute("SELECT name, value FROM meta").fetchall())
        finally:
            db.close()
    except sqlite3.Error:
        return None
    if meta.get("format") != str(FORMAT):
        return None
    return {"built": meta.get("built"), **json.loads(meta.get("summary") or "{}")}


# --- queries --------------------------------------------------------------------------------------------------

class Unavailable(Exception):
    """No index yet (the first build hasn't finished)."""


def _connect() -> sqlite3.Connection:
    path = config.CITATIONS_INDEX
    if not path or not Path(path).is_file():
        raise Unavailable("the citations index isn't built yet")
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)  # per call: a rebuilt index is used at once
    db.row_factory = sqlite3.Row
    return db


# A citation as the API gives it: the citing element and its paragraph, and the cited source with its range.
_SELECT = """SELECT c.element, c.kind, c.text, c.note, c.paragraph, c.work, c.source, c.start, c."end",
  c.source_work, rp.title AS paragraph_title, rs.title AS source_title,
  w.title AS work_title, w.author AS author, w.author_title AS author_title,
  sw.title AS source_work_title, sw.author AS source_author, sw.author_title AS source_author_title
FROM citation c
LEFT JOIN resource rp ON rp.id = c.paragraph LEFT JOIN resource rs ON rs.id = c.source
LEFT JOIN work w ON w.id = c.work LEFT JOIN work sw ON sw.id = c.source_work"""


def _record(r: sqlite3.Row) -> dict:
    ranged = r["start"] is not None
    return {
        "element": r["element"], "kind": r["kind"], "text": r["text"], "citation": r["note"],
        "citing": {"paragraph": r["paragraph"], "title": r["paragraph_title"], "work": r["work"],
                   "work_title": r["work_title"], "author": r["author"], "author_title": r["author_title"]},
        "cited": {"id": r["source"], "start": r["start"], "end": r["end"],
                  "segment": f"{r['source']}@{r['start']}-{r['end']}" if ranged else None,
                  "title": r["source_title"], "work": r["source_work"], "work_title": r["source_work_title"],
                  "author": r["source_author"], "author_title": r["source_author_title"]},
    }


class Query:
    """One question to the index: the citations made within `from_id`, or made of `to_id` (optionally a word range
    of it), narrowed by kind and by where the other end is."""

    def __init__(self, *, from_id: str | None = None, to_id: str | None = None, start: int | None = None,
                 end: int | None = None, within: bool = False, kind: str | None = None,
                 source_within: str | None = None, citing_within: str | None = None):
        where, args = [], []
        if from_id is not None:
            where.append("c.element IN (SELECT element FROM element_member WHERE ancestor = ?)")
            args.append(from_id)
        if to_id is not None:
            if start is not None:  # a word range of one paragraph: citations with a range that falls in it
                where.append("c.source = ? AND c.start IS NOT NULL")
                args.append(to_id)
                if within:
                    where.append('c.start >= ? AND c."end" <= ?')
                else:
                    where.append('c.start <= ? AND c."end" >= ?')
                    start, end = end, start
                args += [start, end]
            else:
                where.append("c.source IN (SELECT source FROM source_member WHERE ancestor = ?)")
                args.append(to_id)
        if kind:
            where.append("c.kind = ?")
            args.append(kind)
        if source_within:
            where.append("c.source IN (SELECT source FROM source_member WHERE ancestor = ?)")
            args.append(source_within)
        if citing_within:
            where.append("c.element IN (SELECT element FROM element_member WHERE ancestor = ?)")
            args.append(citing_within)
        self.where = " AND ".join(where) or "1"
        self.args = args
        # /from reads in the order of the citing text; /to groups the citers by work, then by their order
        self.order = ("rp.ord, c.paragraph, c.element, rs.ord, c.source, c.start" if from_id is not None
                      else "w.title, c.work, rp.ord, c.paragraph, c.element")

    def page(self, limit: int, offset: int) -> tuple[list[dict], int]:
        """(citations, total)."""
        db = _connect()
        try:
            total = db.execute(f"SELECT count(*) FROM citation c WHERE {self.where}", self.args).fetchone()[0]
            found = db.execute(f"{_SELECT} WHERE {self.where} ORDER BY {self.order} LIMIT ? OFFSET ?",
                               [*self.args, limit, offset]).fetchall()
        finally:
            db.close()
        return [_record(r) for r in found], total

    def groups(self, by: str, limit: int, offset: int) -> tuple[list[dict], int]:
        """The citations counted by one end: by="source" or "source_work" (what is cited), "paragraph" or "work"
        (who cites). ([{"id", "title", "count"}] most first, number of groups)."""
        col, join, title = {
            "source": ("c.source", "LEFT JOIN resource g ON g.id = c.source", "g.title"),
            "source_work": ("c.source_work", "LEFT JOIN work g ON g.id = c.source_work", "g.title"),
            "paragraph": ("c.paragraph", "LEFT JOIN resource g ON g.id = c.paragraph", "g.title"),
            "work": ("c.work", "LEFT JOIN work g ON g.id = c.work", "g.title"),
        }[by]
        sub = f"SELECT {col} AS id, {title} AS title, count(*) AS n FROM citation c {join} " \
              f"WHERE {self.where} AND {col} IS NOT NULL GROUP BY {col}"
        db = _connect()
        try:
            total = db.execute(f"SELECT count(*) FROM ({sub})", self.args).fetchone()[0]
            found = db.execute(f"{sub} ORDER BY n DESC, id LIMIT ? OFFSET ?", [*self.args, limit, offset]).fetchall()
        finally:
            db.close()
        return [{"id": r["id"], "title": r["title"], "count": r["n"]} for r in found], total


def count() -> int:
    db = _connect()
    try:
        return db.execute("SELECT count(*) FROM citation").fetchone()[0]
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser(description="Build the citations index from the SCTA triplestore.")
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    print(json.dumps(build(args.out)))


if __name__ == "__main__":
    sys.exit(main())
