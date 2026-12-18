"""The interpretation index: every interpretation.json in the scta-texts repos, compiled into one SQLite file.

Interpretations are generated summaries, claims and concepts of SCTA texts (the create-interpretation skills write
them beside the TEI). Each text repo may hold one `interpretation.json` per item (`<repo>/<item>/`, one entry per
paragraph and per part of the item) and one at its root (`<repo>/`, the parts above the item, up to the whole
work). This module builds the index from the texts folder (config.TEXTS_DIR: deployed, the repos the texts sync
downloads; locally, the clones, pushed or not) and answers the interpretation API's and MCP's queries from it.
Formerly the separate scta-interpretation service (its build.py and queries.py), folded in here 2026-12-07.

- **Build:** seconds (about 1,700 files). A new file is written next to the old one and renamed over it, so
  requests always read a whole index, and a build that fails leaves the old one serving. When: interpretation_build.py.
- A file that doesn't parse is skipped and reported (meta `skipped`), not fatal; so is an id already loaded from
  another file (the first wins).
- `FORMAT`: raise it when a change makes an existing index wrong for this code (an inherited one is then rebuilt).

Build one by hand: `python -m scta_api.interpretation_index OUT.sqlite [--texts-dir DIR]`.
"""

import argparse
import json
import logging
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import config

log = logging.getLogger("scta_api.interpretation_index")

FORMAT = 1

SCHEMA = """
CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT);
CREATE TABLE interpretations (
    id TEXT PRIMARY KEY,
    work_id TEXT NOT NULL,
    section_id TEXT NOT NULL,
    summary TEXT,
    claims TEXT,
    concepts TEXT,
    level TEXT,
    generation_method TEXT,
    context_ids TEXT,
    input_ids TEXT,
    model TEXT,
    prompt_version TEXT,
    generated_at TEXT,
    source_commit TEXT,
    schema_version TEXT,
    source_path TEXT
);
CREATE INDEX idx_interp_work ON interpretations(work_id);
CREATE INDEX idx_interp_section ON interpretations(section_id);
CREATE TABLE concepts (
    interpretation_id TEXT NOT NULL,
    concept TEXT NOT NULL,
    concept_normalized TEXT NOT NULL,
    PRIMARY KEY (interpretation_id, concept)
);
CREATE INDEX idx_concepts_normalized ON concepts(concept_normalized);
"""

# what the API returns of a row, in order (the record shape of the old service: docs/interpretation-api.md)
FIELDS = ["id", "work_id", "section_id", "summary", "claims", "concepts", "level", "generation_method",
          "context_ids", "input_ids", "model", "prompt_version", "generated_at", "source_commit"]
_JSON = {"claims", "concepts", "context_ids", "input_ids"}


# --- build ----------------------------------------------------------------------------------------------------

def _files(texts_dir: Path) -> list[Path]:
    # root files (<repo>/interpretation.json) and item files (<repo>/<item>/interpretation.json). Dot folders are
    # skipped (pathlib's glob doesn't): the texts sync's .store/ holds the repos its symlinks point to, which would
    # otherwise be read twice. Sorted as strings, as the old service did: the order decides which file wins a
    # duplicate id.
    found = [*texts_dir.glob("*/interpretation.json"), *texts_dir.glob("*/*/interpretation.json")]
    return sorted((p for p in found if not any(x.startswith(".") for x in p.relative_to(texts_dir).parts)), key=str)


def _rows(path: Path, data: dict, texts_dir: Path):
    work_level = path.parent.parent == texts_dir
    work_id = path.parent.name if work_level else path.parents[1].name
    section_id = work_id if work_level else path.parent.name
    file_meta = data.get("_metadata") or {}
    rows, concepts = [], []
    for key, node in data.items():
        if key == "_metadata":
            continue
        if not isinstance(node, dict):
            log.warning("skipping non-object entry %s in %s", key, path)
            continue
        # ancestor ids in root files need not share the folder's name (lombardsententia/ holds pl-liber1)
        if not work_level and key != section_id and not key.startswith(section_id + "-"):
            log.warning("id %s in %s does not start with %s-", key, path, section_id)
        meta = {**file_meta, **(node.get("_metadata") or {})}
        cs = node.get("concepts") or []
        rows.append({
            "id": key, "work_id": work_id, "section_id": section_id, "summary": node.get("summary"),
            "claims": json.dumps(node.get("claims") or []), "concepts": json.dumps(cs),
            "level": meta.get("level"), "generation_method": meta.get("generation_method"),
            "context_ids": json.dumps(meta["context_ids"]) if "context_ids" in meta else None,
            "input_ids": json.dumps(meta["input_ids"]) if "input_ids" in meta else None,
            "model": meta.get("model"), "prompt_version": meta.get("prompt_version"),
            "generated_at": meta.get("generated_at"), "source_commit": meta.get("source_commit"),
            "schema_version": file_meta.get("schema_version"), "source_path": str(path.relative_to(texts_dir)),
        })
        concepts += [(key, c, c.strip().lower()) for c in cs]
    return rows, concepts


def build(texts_dir: Path, out: Path) -> dict:
    """Write the index for texts_dir to out (via out.building, renamed at the end). Returns a summary."""
    if not texts_dir.is_dir():
        raise FileNotFoundError(f"no texts folder {texts_dir}")
    files = _files(texts_dir)
    rows, concepts, seen, skipped, duplicates = [], [], {}, [], []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            skipped.append(f"{path.relative_to(texts_dir)}: {e}")
            continue
        if not isinstance(data, dict):
            skipped.append(f"{path.relative_to(texts_dir)}: not a JSON object")
            continue
        r, c = _rows(path, data, texts_dir)
        dup = {x["id"] for x in r if x["id"] in seen}
        for x in r:
            if x["id"] in dup:
                duplicates.append(f"{x['id']} in {x['source_path']} (kept {seen[x['id']]})")
            else:
                seen[x["id"]] = x["source_path"]
        rows += [x for x in r if x["id"] not in dup]
        concepts += [x for x in c if x[0] not in dup]
    tmp = out.with_name(out.name + ".building")
    tmp.unlink(missing_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    built = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db = sqlite3.connect(tmp)
    try:
        db.executescript(SCHEMA)
        cols = [*FIELDS, "schema_version", "source_path"]
        db.executemany(f"INSERT INTO interpretations ({','.join(cols)}) VALUES ({','.join(':' + c for c in cols)})", rows)
        db.executemany("INSERT OR IGNORE INTO concepts VALUES (?, ?, ?)", concepts)
        summary = {"files": len(files), "interpretations": len(rows), "skipped": skipped, "duplicates": duplicates}
        db.executemany("INSERT INTO meta VALUES (?, ?)", [
            ("format", str(FORMAT)), ("built", built), ("summary", json.dumps(summary))])
        db.commit()
    finally:
        db.close()
    os.replace(tmp, out)
    for s in skipped:
        log.warning("skipped %s", s)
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
    path = config.INTERPRETATION_INDEX
    if not path or not Path(path).is_file():
        raise Unavailable("the interpretation index isn't built yet")
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)  # per call: a rebuilt index is used at once
    db.row_factory = sqlite3.Row
    return db


def _record(row: sqlite3.Row) -> dict:
    d = {f: row[f] for f in FIELDS}
    for f in _JSON:
        d[f] = json.loads(d[f]) if d[f] is not None else ([] if f in ("claims", "concepts") else None)
    return d


def get(the_id: str) -> dict | None:
    db = _connect()
    try:
        row = db.execute("SELECT * FROM interpretations WHERE id = ?", (the_id,)).fetchone()
    finally:
        db.close()
    return _record(row) if row else None


def get_many(ids: list[str]) -> tuple[list[dict], list[str]]:
    """(records found, in the order asked; ids not found)."""
    found = {}
    db = _connect()
    try:
        for n in range(0, len(ids), 900):
            chunk = ids[n:n + 900]
            q = f"SELECT * FROM interpretations WHERE id IN ({','.join('?' * len(chunk))})"
            found.update({r["id"]: _record(r) for r in db.execute(q, chunk)})
    finally:
        db.close()
    return [found[i] for i in ids if i in found], [i for i in ids if i not in found]


def by_concept(concept: str) -> list[str]:
    """Ids tagged with a concept (exact, case and surrounding space ignored)."""
    db = _connect()
    try:
        rows = db.execute("SELECT DISTINCT interpretation_id FROM concepts WHERE concept_normalized = ? "
                          "ORDER BY rowid", (concept.strip().lower(),)).fetchall()
    finally:
        db.close()
    return [r[0] for r in rows]


def by_text(q: str) -> list[str]:
    """Ids whose summary or claims contain q (a substring, ASCII case ignored)."""
    db = _connect()
    try:
        like = f"%{q}%"
        rows = db.execute("SELECT id FROM interpretations WHERE summary LIKE ? OR claims LIKE ? ORDER BY rowid",
                          (like, like)).fetchall()
    finally:
        db.close()
    return [r[0] for r in rows]


def by_work(ids: list[str]) -> dict[str, list[str]]:
    """The ids grouped by work, the work with most first; in each, the larger parts before the paragraphs, otherwise
    in the order given."""
    found = {}
    db = _connect()
    try:
        for n in range(0, len(ids), 900):
            chunk = ids[n:n + 900]
            q = f"SELECT id, work_id, level FROM interpretations WHERE id IN ({','.join('?' * len(chunk))})"
            found.update({r["id"]: (r["work_id"], r["level"] == "paragraph") for r in db.execute(q, chunk)})
    finally:
        db.close()
    works: dict[str, list[str]] = {}
    for i in sorted((i for i in ids if i in found), key=lambda i: found[i][1]):
        works.setdefault(found[i][0], []).append(i)
    return dict(sorted(works.items(), key=lambda kv: (-len(kv[1]), kv[0])))


def works_covered() -> int:
    """How many works have any interpretation."""
    db = _connect()
    try:
        return db.execute("SELECT count(DISTINCT work_id) FROM interpretations").fetchone()[0]
    finally:
        db.close()


def count() -> int:
    db = _connect()
    try:
        return db.execute("SELECT count(*) FROM interpretations").fetchone()[0]
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser(description="Build the interpretation index.")
    ap.add_argument("out", type=Path)
    ap.add_argument("--texts-dir", type=Path, default=config.TEXTS_DIR)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    s = build(args.texts_dir, args.out)
    print(json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in s.items()}))


if __name__ == "__main__":
    sys.exit(main())
