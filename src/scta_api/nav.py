"""Navigation: an SCTA resource, its parent, and its children, each with links to /nav and /texts.

The graph's hasPart/isPartOf form one tree at every level:
scta → work groups → works (top-level expressions) → parts (books, ...) → items → divisions → paragraphs.
Manifestations and transcriptions have parallel trees (ordered by their expression's totalOrderNumber).
A child the graph names but knows nothing else about (no type, no title) is listed last, as type
"resource", without a text link.

`children` options:
- parts (default): the direct parts, in order
- items: every structure item below a collection (what the old scta.info/csv/<expression> listed)
- expressions: every expression of a work group (what scta.info/csv/scta listed for the whole archive)
"""

from dataclasses import dataclass

from . import sparql
from .resolve import NotFound

R = "http://scta.info/resource/"
P = "http://scta.info/property/"
DC_TITLE = "http://purl.org/dc/elements/1.1/title"
TEXT_TYPES = {"expression", "manifestation", "transcription"}

CHILDREN = {
    "parts": "<http://purl.org/dc/terms/hasPart>",
    "items": f"<{P}hasStructureItem>",
    "expressions": f"<{P}hasExpression>",
}


@dataclass(frozen=True)
class Node:
    id: str
    title: str | None
    type: str
    structure_type: str | None
    level: int | None
    canonical: bool = False


def _last(uri: str | None) -> str | None:
    return uri.rsplit("/", 1)[-1] if uri else None


def _node(row: dict, var: str = "x") -> Node:
    level = row.get("level")
    title = " ".join(row["title"].split()) if row.get("title") else None
    return Node(sparql.short_id(row[var]), title, _last(row.get("type")) or "resource",
                _last(row.get("st")), int(level) if level and level.isdigit() else None,
                row.get("canonical") == "true")


_FIELDS = f"""
  OPTIONAL {{ ?x <{DC_TITLE}> ?title }}
  OPTIONAL {{ ?x a ?type . FILTER(STRSTARTS(STR(?type), "{R}")) }}
  OPTIONAL {{ ?x <{P}structureType> ?st }}
  OPTIONAL {{ ?x <{P}level> ?level }}
  OPTIONAL {{ ?x <{P}totalOrderNumber> ?o1 }}
  OPTIONAL {{ ?x <{P}isManifestationOf>/<{P}totalOrderNumber> ?o2 }}
  OPTIONAL {{ ?x <{P}isTranscriptionOf>/<{P}isManifestationOf>/<{P}totalOrderNumber> ?o3 }}
  BIND(COALESCE(?o1, ?o2, ?o3) AS ?order)"""


def node(the_id: str) -> Node:
    rows = sparql.select(f"SELECT ?x ?title ?type ?st ?level WHERE {{ BIND({sparql.iri(the_id)} AS ?x) {_FIELDS} }} LIMIT 1")
    if not rows or ("type" not in rows[0] and "title" not in rows[0]):
        raise NotFound(the_id)
    return _node(rows[0])


def parent(the_id: str) -> Node | None:
    rows = sparql.select(f"""SELECT ?x ?title ?type ?st ?level WHERE {{
  {sparql.iri(the_id)} <http://purl.org/dc/terms/isPartOf> ?x . {_FIELDS} }} LIMIT 1""")
    return _node(rows[0]) if rows else None


def children(the_id: str, kind: str = "parts") -> list[Node]:
    if kind not in CHILDREN:
        raise ValueError(f"unknown children={kind!r}; use one of {', '.join(CHILDREN)}")
    rows = sparql.select(f"""SELECT ?x ?title ?type ?st ?level ?order WHERE {{
  {sparql.iri(the_id)} {CHILDREN[kind]} ?x . {_FIELDS} }} ORDER BY (!BOUND(?order)) ?order ?x""")
    seen, out = set(), []
    for row in rows:  # several rdf:types or titles can repeat a row
        if row["x"] not in seen:
            seen.add(row["x"])
            out.append(_node(row))
    return out


def versions(the_id: str, kind: str) -> list[Node]:
    """An expression's manifestations, or a manifestation's transcriptions, the canonical one marked."""
    if kind == "expression":
        has, canon = f"<{P}hasManifestation>", f"<{P}hasCanonicalManifestation>"
    elif kind == "manifestation":
        has, canon = f"<{P}hasTranscription>", f"<{P}hasCanonicalTranscription>"
    else:
        return []
    rows = sparql.select(f"""SELECT ?x ?title ?type ?st ?level ?canonical WHERE {{
  {sparql.iri(the_id)} {has} ?x . {_FIELDS}
  BIND(EXISTS {{ {sparql.iri(the_id)} {canon} ?x }} AS ?canonical) }} ORDER BY ?x""")
    seen, out = set(), []
    for row in rows:
        if row["x"] not in seen:
            seen.add(row["x"])
            out.append(_node(row))
    return out
