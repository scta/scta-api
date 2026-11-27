# The SCTA resource API, v1: contract

What the SCTA graph says about one resource, for linked-data clients and for the HTML catalogue client
(scta-catalogue). This file is the contract between them: change it before changing either side.
Example responses (real data, 2026-11-27) are in `docs/examples/resource/`.

## URLs

| URL | What |
| --- | --- |
| `https://scta.info/resource/{id}` | **The SCTA URI itself.** Dereferences with content negotiation (below). |
| `https://scta.info/api/resource/v1/resources/{id}?format=jsonld\|ttl\|rdf\|nt` | The same description, the format chosen in the URL (or by Accept if `format` is absent). |
| `https://scta.info/api/resource/v1/incoming/{id}?property=&type=&limit=&offset=` | Resources that link *to* `{id}`, a page at a time. |
| `https://scta.info/api/resource/v1/` | Describes the API. |

`{id}` is the part after `http://scta.info/resource/`, slashes included: `lectio1`, `lectio1/critical/transcription`, `reims/1r`.

## Dereferencing `scta.info/resource/{id}`

The URI answers **at itself, with 200, no redirect**, in the representation the `Accept` header asks for:

| Accept | Gets |
| --- | --- |
| `text/html` (browsers name it explicitly) | the catalogue page, rendered by scta-catalogue (this app proxies it) |
| `application/ld+json`, `application/json` | JSON-LD (below) |
| `text/turtle` | Turtle |
| `application/rdf+xml` (or `application/xml`) | RDF/XML |
| `application/n-triples` (or `text/plain`) | N-Triples |
| none, or `*/*` | JSON-LD |
| anything else only | 406 |

q-values are honoured (`text/turtle;q=0.5, application/rdf+xml` → RDF/XML). Every response carries
`Vary: Accept`, and `Link: <…>; rel="alternate"; type="…"` for each other representation. RDF responses add
`Content-Location` with the format-specific API URL, so the representation also has a URL of its own.

**Is this good linked-data practice?** Yes. The two recognized patterns for a URI that names a thing (a work,
a person) rather than a web page are (a) a `303 See Other` to a document that describes it (DBpedia,
Wikidata) and (b) answering the URI directly with `200` and content negotiation. The W3C TAG accepted (b) when
it revisited httpRange-14 (2012); what matters is that the URI dereferences, that `Vary: Accept` is set so
caches keep the representations apart, and that each representation is also reachable on its own
(`Content-Location`, `Link`). scta.info already answers with 200, so (b) also changes nothing for existing
clients. The API URLs are an addition for clients that can't set headers, not the place the URI sends you.

**Changes from scta-site:** it served the same expanded JSON-LD for every RDF type, labelled `text/plain`
(N-Triples for no Accept), and the obsolete RDF/JSON (Talis) format for `application/json`. Now each syntax is
real and correctly labelled, and `application/json` gets the JSON-LD below. (No client of the RDF/JSON format
was found in LombardPress or the scta repos; worth a look in the access logs before switching.)

## What a description contains

1. **Every triple whose subject is the resource.** Nothing is filtered or renamed.
2. **The `dc:title` of every resource it links to**, so a client can label a link without another request.
   These are extra triples about the linked resources, present in every syntax.

Not included: triples about the resource from elsewhere (incoming links; see `/incoming`), and order.
RDF values are unordered: `dcterms:hasPart` lists parts sorted by IRI, not in reading order. For the
ordered structure use `sctap:totalOrderNumber`/`sctap:sectionOrderNumber` on the parts, or the corpus API's
`/api/corpus/v1/nav/{id}`. There is no paging: the biggest descriptions seen (a codex's surfaces, a work
group's expressions) are a few hundred values.

## The JSON-LD shape (what scta-catalogue relies on)

```json
{
  "@context": { "sctar": "http://scta.info/resource/", "sctap": "http://scta.info/property/", "dc": "…",
                "dcterms": "…", "rdf": "…", "rdfs": "…", "owl": "…", "ldp": "…", "role": "…", "xsd": "…",
                "dc:title": {"@container": "@set"}, "…every property used": {"@container": "@set"} },
  "@id": "http://scta.info/resource/lectio1",
  "@type": ["sctar:expression"],
  "dc:title": ["Lectio 1, De fide"],
  "sctap:level": ["3"],
  "dcterms:isPartOf": [{"@id": "http://scta.info/resource/pp-deFide", "dc:title": ["de Fide"]}],
  "role:AUT": [{"@id": "http://scta.info/resource/peter-plaoul", "dc:title": ["Peter Plaoul"]}],
  "owl:sameAs": [{"@id": "http://www.wikidata.org/entity/Q7176408"}]
}
```

Rules (stable within v1):

- **Keys** are compact IRIs with the prefixes in the context: `dc:title`, `sctap:hasManifestation`,
  `role:AUT` (LoC relators: AUT author, EDT editor). A predicate with no known prefix appears as its full IRI.
- **`@id`** is always the full IRI (`http://scta.info/resource/…`, `http://`, as in the graph). A client turns
  an SCTA IRI into its own link by taking the part after `/resource/`.
- **`@type`** is an array of compact IRIs: `sctar:expression`, `sctar:manifestation`, `sctar:transcription`,
  `sctar:person`, `sctar:workGroup`, `sctar:codex`, `sctar:surface`, ….
- **Every property's value is an array**, even when there is one value (`@container: @set`). No
  single-value special case to handle.
- **Literals** are plain strings. (Everything in the graph is an `xsd:string` today: numbers such as
  `sctap:level` "3" or `sctap:totalOrderNumber` "0005" are strings.) A literal with a language would be
  `{"@value", "@language"}`; with another datatype, `{"@value", "@type"}`.
- **Linked resources** are objects `{"@id": …}`, with `"dc:title": [...]` when the linked resource has a
  title in the graph. External IRIs (Wikidata, DBpedia, GitHub, the ldp inbox) have no title.
- Keys are in alphabetical order; values: linked resources first, sorted by IRI, then literals.

It is valid JSON-LD: an RDF tool can parse it (it produces the same graph as the Turtle; checked with rdflib),
and a plain-JSON client can read it with the rules above and ignore `@context`.

## `/incoming/{id}`

Resources that link to `{id}`, sorted by property then IRI, a page at a time:

```
GET /api/resource/v1/incoming/peter-plaoul?property=role:AUT&type=sctar:expression&limit=5
```

```json
{
  "@context": {"…prefixes": "…", "dc:title": {"@container": "@set"}},
  "@id": "http://scta.info/resource/peter-plaoul",
  "property": "role:AUT", "type": "sctar:expression", "limit": 5, "offset": 0,
  "items": [{"@id": "http://scta.info/resource/deIncarnatione", "property": "role:AUT", "dc:title": ["de Incarnatione"]}],
  "next": "https://scta.info/api/resource/v1/incoming/peter-plaoul?limit=5&offset=5&property=role:AUT&type=sctar:expression"
}
```

- `property`: only links through this predicate (compact or full IRI). `type`: only linking resources of this
  rdf:type. `limit` 1–1000 (default 100), `offset`.
- `next` / `prev` appear when there is another page. There is no total count (counting can be slow on
  80 million triples).
- Some resources have very many incoming links (a person is the `role:AUT` of every part of every work), so
  a catalogue page should always filter by `property` and usually by `type`.

## Errors

- 404: no triple has the resource as subject (or the id can't be an IRI).
- 400: unknown `format`; a `property`/`type` that isn't an IRI.
- 406: `/resource/{id}` with an Accept that allows none of the representations.

## Open

- Catalogue views that need more than one hop (an author's top-level works, not every part) may want
  dedicated endpoints once scta-catalogue shows what it needs.
- Caching: descriptions change only with the nightly build; an ETag/cache keyed on the build is planned
  (REDESIGN.md, Idea 2).
- Other URI spaces under `http://scta.info/` (e.g. `/property/…`) are not served yet.
