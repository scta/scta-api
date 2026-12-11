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

Every entry carries its authors and its question title when the graph has them (a work group's works are told apart
by author; an item by its question), and `ancestors` gives the path from the top of the tree down to the parent.
"""

from dataclasses import dataclass

from . import sparql
from .resolve import NotFound

R = "http://scta.info/resource/"
P = "http://scta.info/property/"
DC_TITLE = "http://purl.org/dc/elements/1.1/title"
AUT = "http://www.loc.gov/loc.terms/relators/AUT"
IS_PART_OF = "<http://purl.org/dc/terms/isPartOf>"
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
    authors: tuple[tuple[str, str | None], ...] = ()  # (id, title)
    question_title: str | None = None


def _last(uri: str | None) -> str | None:
    return uri.rsplit("/", 1)[-1] if uri else None


def _clean(text: str | None) -> str | None:
    """Whitespace collapsed; None for a missing or blank value (many questionTitles are " ")."""
    text = " ".join(text.split()) if text else ""
    return text or None


def _node(row: dict, var: str = "x", authors: tuple = ()) -> Node:
    level = row.get("level")
    return Node(sparql.short_id(row[var]), _clean(row.get("title")), _last(row.get("type")) or "resource",
                _last(row.get("st")), int(level) if level and level.isdigit() else None,
                row.get("canonical") == "true", authors, _clean(row.get("qt")))


def _collect(rows: list[dict]) -> list[Node]:
    """One node per resource, in the rows' order. Several rdf:types or titles repeat a resource's row; several
    authors do too, and are all kept."""
    first: dict[str, dict] = {}
    authors: dict[str, list[tuple[str, str | None]]] = {}
    for row in rows:
        x = row["x"]
        first.setdefault(x, row)
        a = authors.setdefault(x, [])
        if row.get("author"):
            entry = (sparql.short_id(row["author"]), _clean(row.get("authorTitle")))
            if entry not in a:
                a.append(entry)
    return [_node(row, authors=tuple(authors[x])) for x, row in first.items()]


_FIELDS = f"""
  OPTIONAL {{ ?x <{DC_TITLE}> ?title }}
  OPTIONAL {{ ?x a ?type . FILTER(STRSTARTS(STR(?type), "{R}")) }}
  OPTIONAL {{ ?x <{P}structureType> ?st }}
  OPTIONAL {{ ?x <{P}level> ?level }}
  OPTIONAL {{ ?x <{P}totalOrderNumber> ?o1 }}
  OPTIONAL {{ ?x <{P}isManifestationOf>/<{P}totalOrderNumber> ?o2 }}
  OPTIONAL {{ ?x <{P}isTranscriptionOf>/<{P}isManifestationOf>/<{P}totalOrderNumber> ?o3 }}
  BIND(COALESCE(?o1, ?o2, ?o3) AS ?order)
  OPTIONAL {{ ?x <{AUT}> ?author . OPTIONAL {{ ?author <{DC_TITLE}> ?authorTitle }} }}
  OPTIONAL {{ ?x <{P}questionTitle> ?qt }}"""
_VARS = "?x ?title ?type ?st ?level ?author ?authorTitle ?qt"


def node(the_id: str) -> Node:
    rows = sparql.select(f"SELECT {_VARS} WHERE {{ BIND({sparql.iri(the_id)} AS ?x) {_FIELDS} }}")
    if not rows or ("type" not in rows[0] and "title" not in rows[0]):
        raise NotFound(the_id)
    return _collect(rows)[0]


def parent(the_id: str) -> Node | None:
    rows = sparql.select(f"""SELECT {_VARS} WHERE {{
  {sparql.iri(the_id)} {IS_PART_OF} ?x . {_FIELDS} }} ORDER BY ?x""")
    return _collect(rows)[0] if rows else None


def ancestors(the_id: str) -> list[Node]:
    """The resources the given one is part of, from the top of the tree down to its parent (e.g. a paragraph's:
    work group, work, book, item, division). Where a resource is part of several (a work in two work groups),
    the path follows the first by id."""
    me = sparql.iri(the_id)
    rows = sparql.select(f"""SELECT {_VARS} ?up WHERE {{
  {{ BIND({me} AS ?x) }} UNION {{ {me} {IS_PART_OF}+ ?x }}
  OPTIONAL {{ ?x {IS_PART_OF} ?up }} {_FIELDS} }} ORDER BY ?x ?up""")
    up: dict[str, str] = {}  # short id -> its first parent's short id
    for row in rows:
        if row.get("up"):
            up.setdefault(sparql.short_id(row["x"]), sparql.short_id(row["up"]))
    nodes = {n.id: n for n in _collect(rows)}
    me_id = the_id.strip("/")
    path, cur = [], up.get(me_id)
    while cur and cur != me_id and cur in nodes and nodes[cur] not in path:  # stop at a cycle in the data
        path.append(nodes[cur])
        cur = up.get(cur)
    return list(reversed(path))


def children(the_id: str, kind: str = "parts") -> list[Node]:
    if kind not in CHILDREN:
        raise ValueError(f"unknown children={kind!r}; use one of {', '.join(CHILDREN)}")
    rows = sparql.select(f"""SELECT {_VARS} ?order WHERE {{
  {sparql.iri(the_id)} {CHILDREN[kind]} ?x . {_FIELDS} }} ORDER BY (!BOUND(?order)) ?order ?x""")
    return _collect(rows)


def versions(the_id: str, kind: str) -> list[Node]:
    """An expression's manifestations, or a manifestation's transcriptions, the canonical one marked."""
    if kind == "expression":
        has, canon = f"<{P}hasManifestation>", f"<{P}hasCanonicalManifestation>"
    elif kind == "manifestation":
        has, canon = f"<{P}hasTranscription>", f"<{P}hasCanonicalTranscription>"
    else:
        return []
    rows = sparql.select(f"""SELECT {_VARS} ?canonical WHERE {{
  {sparql.iri(the_id)} {has} ?x . {_FIELDS}
  BIND(EXISTS {{ {sparql.iri(the_id)} {canon} ?x }} AS ?canonical) }} ORDER BY ?x""")
    return _collect(rows)
