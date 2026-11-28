"""Resource descriptions: what the graph says about one SCTA resource, as JSON-LD or other RDF syntaxes.

A description is
- every triple whose subject is the resource, and
- the dc:title of every resource it links to (so a client can show a link without another request).

Incoming links (triples whose *object* is the resource) are listed separately, a page at a time,
because some resources have very many (`incoming()`).

The JSON-LD shape is fixed by `docs/resource-api.md`: compact IRIs (`dc:title`, `sctap:level`) as keys,
every property's value an array, literals as strings, linked resources as `{"@id", "dc:title"}`.
"""

from dataclasses import dataclass

from rdflib import BNode, Graph, Literal, URIRef
from rdflib.namespace import XSD

from .sparql import NotFound, iri, select

RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
DC_TITLE = "http://purl.org/dc/elements/1.1/title"

PREFIXES = {
    "sctar": "http://scta.info/resource/",
    "sctap": "http://scta.info/property/",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "owl": "http://www.w3.org/2002/07/owl#",
    "ldp": "http://www.w3.org/ns/ldp#",
    "role": "http://www.loc.gov/loc.terms/relators/",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
}


@dataclass(frozen=True)
class Value:
    value: str
    iri: bool
    lang: str | None = None
    datatype: str | None = None


def curie(iri: str) -> str:
    """'http://purl.org/dc/elements/1.1/title' -> 'dc:title'; an IRI with no known prefix stays whole."""
    for prefix, ns in PREFIXES.items():
        if iri.startswith(ns) and "/" not in iri[len(ns):] and "#" not in iri[len(ns):] and iri != ns:
            return f"{prefix}:{iri[len(ns):]}"
    return iri


def uri(the_id: str) -> str:
    """The resource's IRI. An id that can't be an IRI (and could break a SPARQL query) is NotFound."""
    return iri(the_id)[1:-1]


def triples(the_id: str) -> tuple[dict[str, list[Value]], dict[str, list[str]]]:
    """({predicate: [values]}, {linked resource: [titles]}) for one resource. NotFound if it has no triples."""
    s = uri(the_id)
    rows = select(f"SELECT ?p ?o (isIRI(?o) AS ?iri) (isBlank(?o) AS ?blank) (LANG(?o) AS ?lang) (DATATYPE(?o) AS ?dt) {{ <{s}> ?p ?o }}")
    if not rows:
        raise NotFound(the_id)
    props: dict[str, list[Value]] = {}
    for r in rows:
        # a blank node ("_:b0", see sparql.py) is a node, not a literal: kept as {"@id": "_:b0"}
        iri = r["iri"] == "true" or r.get("blank") == "true"
        dt = r.get("dt")
        props.setdefault(r["p"], []).append(Value(
            r["o"], iri, r.get("lang") or None,
            None if iri or not dt or dt == str(XSD.string) or r.get("lang") else dt))
    for vs in props.values():
        vs.sort(key=lambda v: (not v.iri, v.value))
    titles: dict[str, list[str]] = {}
    for r in select(f"SELECT DISTINCT ?o ?t {{ <{s}> ?p ?o . FILTER(isIRI(?o)) ?o <{DC_TITLE}> ?t }}"):
        titles.setdefault(r["o"], []).append(" ".join(r["t"].split()))
    return props, titles


def _literal(v: Value):
    if v.lang:
        return {"@value": v.value, "@language": v.lang}
    if v.datatype:
        return {"@value": v.value, "@type": curie(v.datatype)}
    return v.value


def jsonld(the_id: str) -> dict:
    props, titles = triples(the_id)
    doc: dict = {"@id": uri(the_id)}
    if RDF_TYPE in props:
        doc["@type"] = [curie(v.value) for v in props[RDF_TYPE]]
    terms = []
    for p in sorted(props, key=curie):
        if p == RDF_TYPE:
            continue
        key = curie(p)
        terms.append(key)
        doc[key] = [({"@id": v.value, **({"dc:title": titles[v.value]} if v.value in titles else {})}
                     if v.iri else _literal(v)) for v in props[p]]
    if titles and "dc:title" not in terms:
        terms.append("dc:title")
    return {"@context": context(terms), **doc}


def context(terms: list[str]) -> dict:
    """Prefixes, plus `@container: @set` for every property used, so every value is an array."""
    return {**PREFIXES, **{t: {"@container": "@set"} for t in sorted(terms)}}


def graph(the_id: str) -> Graph:
    props, titles = triples(the_id)
    g = Graph()
    for prefix, ns in PREFIXES.items():
        g.bind(prefix, ns, override=True)
    s = URIRef(uri(the_id))
    for p, vs in props.items():
        for v in vs:
            o = (BNode(v.value[2:]) if v.value.startswith("_:") else URIRef(v.value)) if v.iri else Literal(v.value, lang=v.lang,
                                                      datatype=URIRef(v.datatype) if v.datatype else None)
            g.add((s, URIRef(p), o))
    for o, ts in titles.items():
        for t in ts:
            g.add((URIRef(o), URIRef(DC_TITLE), Literal(t)))
    return g


def incoming(the_id: str, prop: str | None = None, typ: str | None = None, limit: int = 100,
             offset: int = 0) -> tuple[list[dict], bool]:
    """Resources that link to this one: ([{"@id", "property", "dc:title"?}], more pages?).

    `prop` keeps only links through one property, `typ` only linking resources of one rdf:type
    (compact or full IRIs: `role:AUT`, `sctar:expression`)."""
    o = uri(the_id)
    if prop:
        pattern = f"?s <{_expand(prop)}> <{o}> . BIND(<{_expand(prop)}> AS ?p)"
    else:
        pattern = f"?s ?p <{o}> ."
    if typ:
        pattern += f" ?s <{RDF_TYPE}> <{_expand(typ)}> ."
    rows = select(f"""SELECT ?s ?p ?t {{ {pattern} OPTIONAL {{ ?s <{DC_TITLE}> ?t }} }}
                      ORDER BY ?p ?s LIMIT {limit + 1} OFFSET {offset}""")
    out, seen = [], set()
    for r in rows:
        k = (r["s"], r["p"])
        if k in seen:  # a second title
            continue
        seen.add(k)
        e = {"@id": r["s"], "property": curie(r["p"])}
        if "t" in r:
            e["dc:title"] = [" ".join(r["t"].split())]
        out.append(e)
    return out[:limit], len(out) > limit


def _expand(name: str) -> str:
    """'sctap:hasPart' -> its full IRI; a full IRI passes through. Refuses anything that could break the query."""
    prefix, _, local = name.partition(":")
    full = PREFIXES[prefix] + local if prefix in PREFIXES and not local.startswith("//") else name
    if not full.startswith(("http://", "https://")) or any(c in full for c in '<>"{}|^`\\ '):
        raise ValueError(f"not a property or type IRI: {name!r}")
    return full
