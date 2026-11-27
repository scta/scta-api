"""SCTA id -> the TEI documents (and elements) that hold its text.

Uses the graph instead of guessing paths: every item-, division-, block- and element-level
transcription has `hasDocument`, e.g.
`https://github.com/scta-texts/plaoulcommentary/raw/master/lectio1/lectio1.xml#l1-cpspfs`,
which maps onto the local clones as `<TEXTS_DIR>/plaoulcommentary/lectio1/lectio1.xml`, element `l1-cpspfs`.

- expression    -> its canonical manifestation -> that manifestation's canonical transcription
- manifestation -> its canonical transcription
- transcription -> itself
- a collection (work, book, ...) -> its items in order. For an expression, each item's *own*
  canonical transcription (items can differ); for a manifestation/transcription, the items of that transcription.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import config, sparql
from .sparql import NotFound  # noqa: F401  (re-exported)

R = "http://scta.info/resource/"
P = "http://scta.info/property/"
_DOC = re.compile(r"^https?://github\.com/scta-texts/([^/]+)/raw/[^/]+/([^#]+)(?:#(.+))?$")




@dataclass(frozen=True)
class Unit:
    """One document (or one element of it) to read."""
    document: str           # the hasDocument URL
    path: Path | None       # local file, None if the URL isn't a scta-texts GitHub URL
    fragment: str | None    # element xml:id, None = the whole body
    item: str               # item expression short id
    transcription: str      # transcription short id


@dataclass
class Resolution:
    id: str
    kind: str               # expression | manifestation | transcription
    structure_type: str     # structureCollection | structureItem | structureDivision | structureBlock | structureElement
    transcription: str      # the transcription used (for a collection: the collection-level one, if any)
    toplevel: str
    units: list[Unit] = field(default_factory=list)


def _sid(uri: str) -> str:
    return sparql.short_id(uri)


def _last(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def local_path(document: str) -> tuple[Path | None, str | None]:
    m = _DOC.match(document)
    if not m:
        return None, None
    repo, rel, frag = m.groups()
    return config.TEXTS_DIR / repo / rel, frag


def _info(the_id: str) -> dict:
    s = sparql.iri(the_id)
    rows = sparql.select(f"""
SELECT ?type ?st ?level ?toplevel ?ctrans ?mctrans ?item ?doc ?expr ?exprTop WHERE {{
  {s} a ?type ; <{P}structureType> ?st .
  OPTIONAL {{ {s} <{P}level> ?level }}
  OPTIONAL {{ {s} <{P}isPartOfTopLevelExpression> ?toplevel }}
  OPTIONAL {{ {s} <{P}hasCanonicalManifestation>/<{P}hasCanonicalTranscription> ?ctrans }}
  OPTIONAL {{ {s} <{P}hasCanonicalTranscription> ?mctrans }}
  OPTIONAL {{ {s} <{P}isPartOfStructureItem> ?item }}
  OPTIONAL {{ {s} <{P}hasDocument> ?doc }}
  OPTIONAL {{ {s} (<{P}isTranscriptionOf>|<{P}isManifestationOf>)+ ?expr . ?expr a <{R}expression> .
             OPTIONAL {{ ?expr <{P}isPartOfTopLevelExpression> ?exprTop }} }}
}} LIMIT 1""")
    if not rows:
        raise NotFound(the_id)
    return rows[0]


def _doc_of(transcription_id: str) -> dict:
    s = sparql.iri(transcription_id)
    rows = sparql.select(f"""
SELECT ?doc ?item WHERE {{
  {s} <{P}hasDocument> ?doc .
  OPTIONAL {{ {s} <{P}isPartOfStructureItem> ?item }}
}} LIMIT 1""")
    return rows[0] if rows else {}


def _unit(document: str, item: str, transcription: str) -> Unit:
    path, frag = local_path(document)
    return Unit(document, path, frag, item, transcription)


def _item_expression_id(transcription_id: str) -> str:
    return transcription_id.split("/")[0]


def resolve(the_id: str) -> Resolution:
    the_id = the_id.strip("/")
    info = _info(the_id)
    kind = _last(info["type"])
    st = _last(info["st"])
    if kind not in ("expression", "manifestation", "transcription"):
        raise NotFound(f"{the_id} is a {kind}, not an expression, manifestation or transcription")

    if kind == "expression":
        transcription = _sid(info.get("ctrans", ""))
        toplevel = _sid(info.get("toplevel", "")) or the_id
    elif kind == "manifestation":
        transcription = _sid(info.get("mctrans", ""))
        toplevel = _sid(info.get("exprTop", "")) or _sid(info.get("expr", ""))
    else:
        transcription = the_id
        toplevel = _sid(info.get("exprTop", "")) or _sid(info.get("expr", ""))

    res = Resolution(the_id, kind, st, transcription, toplevel)

    if st != "structureCollection":
        if not transcription:
            return res
        d = info if kind == "transcription" else _doc_of(transcription)
        if "doc" in d:
            item = _item_expression_id(_sid(d["item"])) if d.get("item") else _item_expression_id(transcription)
            res.units.append(_unit(d["doc"], item, transcription))
        return res

    # A collection: its items, in order.
    if kind == "expression":
        rows = sparql.select(f"""
SELECT ?i ?t ?doc ?o WHERE {{
  {sparql.iri(the_id)} <{P}hasStructureItem> ?i .
  ?i <{P}hasCanonicalManifestation>/<{P}hasCanonicalTranscription> ?t .
  OPTIONAL {{ ?t <{P}hasDocument> ?doc }}
  OPTIONAL {{ ?i <{P}totalOrderNumber> ?o }}
}} ORDER BY ?o""")
    else:
        if not transcription:
            return res
        rows = sparql.select(f"""
SELECT ?i ?t ?doc ?o WHERE {{
  <{R}{transcription}> <{P}hasStructureItem> ?t .
  OPTIONAL {{ ?t <{P}hasDocument> ?doc }}
  OPTIONAL {{ ?t <{P}isTranscriptionOf>/<{P}isManifestationOf> ?i . ?i <{P}totalOrderNumber> ?o }}
}} ORDER BY ?o""")
    for row in rows:
        if "doc" not in row:
            continue
        t = _sid(row["t"])
        item = _sid(row["i"]) if row.get("i") else _item_expression_id(t)
        res.units.append(_unit(row["doc"], item, t))
    return res
