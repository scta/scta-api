"""Collating the witnesses of one paragraph (MCP compare_witnesses).

Each manifestation of the paragraph (not translations) is read as plain words by the word rule (`text.units`, no
punctuation), the same text get_text and segment ids use, and sent to a CollateX server (`config.COLLATEX_URL`,
by default the public demo at collatex.net). Its alignment table is turned into the places where the witnesses
differ, each located in the canonical witness's words, so a place can be named by a segment id
(`<pid>@<start>-<end>`), or, where the canonical witness has nothing, by the word it follows.
"""

from dataclasses import dataclass, field

import httpx

from . import config, nav, sparql, text
from .resolve import resolve
from .search_index import normalize

P = "http://scta.info/property/"
STRIP = text.TextOptions(punctuation=False)


class CollationError(Exception):
    """Something the caller should be told in words (no witnesses, the CollateX server failing, ...)."""


@dataclass
class Witness:
    siglum: str        # the manifestation's last id part: 'reims' in l1-cpspfs/reims
    id: str            # the manifestation id
    title: str
    canonical: bool
    words: list[str]


@dataclass
class Place:
    start: int         # in the canonical witness's words, 1-based; for an addition, the word it follows (0: before all)
    end: int           # start - 1 ... for an addition (no canonical words)
    readings: dict[str, str] = field(default_factory=dict)   # siglum -> reading ('' = omitted)
    # siglum -> (start, end) of the reading in that witness's own words, the same way: (n, n - 1) where it has
    # none, n being the word it follows
    spans: dict[str, tuple[int, int]] = field(default_factory=dict)

    @property
    def addition(self) -> bool:
        return self.end < self.start


def witnesses(pid: str) -> list[Witness]:
    """The paragraph's manifestations with text (translations left out), canonical first."""
    mans = nav.versions(pid, "expression")
    translations = {r["m"].rsplit("/resource/", 1)[-1] for r in sparql.select(f"""SELECT ?m WHERE {{
      {sparql.iri(pid)} <{P}hasManifestation> ?m . ?m <{P}hasCanonicalTranscription> ?t .
      ?t <{P}transcriptionType> ?type FILTER (STR(?type) = "translation") }}""")}
    out = []
    for m in mans:
        if m.id in translations:
            continue
        units = text.units(resolve(m.id), STRIP).units
        words = " ".join(u.text for u in units).split()
        if words:
            out.append(Witness(m.id.rsplit("/", 1)[-1], m.id, m.title or m.id, m.canonical, words))
    out.sort(key=lambda w: not w.canonical)
    return out


def collatex(ws: list[Witness]) -> list[list[list[str]]]:
    """The alignment table: one row per aligned place, one cell (a list of tokens) per witness, in `ws` order."""
    body = {"algorithm": "dekker", "joined": True, "tokenComparator": {"type": "equality"}, "transpositions": True,
            "witnesses": [{"id": w.siglum, "content": " ".join(w.words)} for w in ws]}
    try:
        r = httpx.post(config.COLLATEX_URL, json=body, headers={"Accept": "application/json"}, timeout=90)
        r.raise_for_status()
        answer = r.json()
        table, order = answer["table"], answer["witnesses"]
        column = [order.index(w.siglum) for w in ws]  # CollateX orders the witnesses its own way (by siglum)
    except (httpx.HTTPError, ValueError, KeyError) as e:
        raise CollationError(f"the CollateX server ({config.COLLATEX_URL}) failed: {type(e).__name__}: {e}") from None
    return [[[t if isinstance(t, str) else t.get("t", "") for t in row[c]] for c in column] for row in table]


def places(ws: list[Witness], table: list[list[list[str]]], ignore_spelling: bool = False) -> list[Place]:
    """The places where the readings differ. Case never counts; with ignore_spelling, neither does spelling as the
    search index normalizes it (v = u, j = i, ae = e, diacritics). Neighbouring places are not merged: each is one
    row of the CollateX table."""
    def key(reading: str) -> str:
        words = reading.split()
        return " ".join(normalize(w) if ignore_spelling else w.lower() for w in words)

    out = []
    pos = {w.siglum: 0 for w in ws}  # each witness's words so far (ws[0] is the canonical witness, or the first one)
    for row in table:
        readings = {w.siglum: " ".join("".join(cell).split()) for w, cell in zip(ws, row)}
        counts = {s: len(r.split()) for s, r in readings.items()}
        if len({key(r) for r in readings.values()}) > 1:
            spans = {s: (pos[s] + 1, pos[s] + n) if n else (pos[s], pos[s] - 1) for s, n in counts.items()}
            base = spans[ws[0].siglum]
            out.append(Place(base[0], base[1], readings, spans))
        for s, n in counts.items():
            pos[s] += n
    return out


def collate(pid: str, only: list[str] | None = None, ignore_spelling: bool = False) -> tuple[list[Witness], list[Place], int]:
    """(witnesses, variant places, rows in the table) for one paragraph; `only`: the sigla to keep (the canonical
    witness is always kept, as the base the places are counted in)."""
    res = resolve(pid)
    if res.structure_type != "structureBlock":
        raise CollationError(f"{pid} is not a paragraph: compare_witnesses collates one paragraph at a time")
    ws = witnesses(pid)
    if only:
        unknown = set(only) - {w.siglum for w in ws}
        if unknown:
            raise CollationError(f"{pid} has no witness {', '.join(sorted(unknown))}; it has "
                                 f"{', '.join(w.siglum for w in ws)}")
        ws = [w for w in ws if w.canonical or w.siglum in only]
    if len(ws) < 2:
        raise CollationError(f"{pid} has {len(ws)} witness with text; collating needs two")
    table = collatex(ws)
    return ws, places(ws, table, ignore_spelling), len(table)
