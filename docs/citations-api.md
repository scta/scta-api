# Citations API

The quotations and references in the SCTA texts and what each one cites, down to the cited words, at
`https://scta.info/api/citations/v1`. Ask what a paragraph, question or whole work quotes, or who quotes a
paragraph, a Bible verse, a range of words, or anything in a work. List the citations, or count them by
paragraph or by work.

## Where they come from

Editors mark quotations (`<quote>`) and references (`<ref>`) in the TEI and give each one a source: the
paragraph it cites, and often the cited words as a range (`@source="http://scta.info/resource/pll1d1c1-vanspv@1-4"`).
The nightly build puts these into the SCTA graph, and the API copies them from there into an index every
morning. So this is the same data that [SPARQL](https://sparql.scta.info) gives, in a form that is easier to ask:

- a cited range is two numbers, so "who quotes words 20–40 of this paragraph" is one parameter;
- every resource knows all of its parts, so `/to/bible` or `/from/pg-book1` gathers the citations of every
  paragraph inside it;
- each citation comes with the titles and authors of both ends.

Only citations an editor marked with a source are here. For wording that two texts share without anyone having
marked it, use the [similarity API](https://scta.info/api/similarity/v1/docs)'s text reuse.

Word ranges count words by the corpus API's word rule, so `GET /api/corpus/v1/texts/pll1d1c1-vanspv@1-4`
reads the cited words back.

## Routes

| Route | What it gives |
| --- | --- |
| `GET /from/{id}` | The citations made within a resource (a paragraph, a question, a book, a whole work), in the order of its text, each with what it cites. |
| `GET /to/{id}` | The citations of a resource: a paragraph or verse, or anything larger (a question, a book, a work, `bible`), which gathers the citations of all of its parts. |
| `GET /to/{pid}@{start}-{end}` | The citations of a range of words in one paragraph. Only citations that give a range are matched; those citing the whole paragraph are left out. |

Parameters:

| Parameter | Routes | Values |
| --- | --- | --- |
| `kind` | both | `quote` or `ref`; default both |
| `cited_within` | `/from` | only citations of resources within this id (e.g. `bible`: only Bible quotations) |
| `citing_within` | `/to` | only citations made within this id (e.g. one work, one book) |
| `match` | `/to` with a range | `overlap` (default): the cited range shares at least one word with yours; `within`: it lies inside yours |
| `group` | both | `paragraph` or `work`: count by the other end (what is cited for `/from`, who cites for `/to`), most first |
| `limit`, `offset` | both | pages; `limit` up to 5000, default 100 |
| `format` | both | `json` (default) or `csv` |
| `resource` | both | an SCTA id or full IRI, instead of the id in the path |

The JSON answer has `total`, and `next` (the URL of the next page) while there are more; CSV answers give the
total in the `X-Total-Count` header. An id the index doesn't know gives an empty list, not a 404.

## A citation

```json
{
  "element": "pg-b1q2-Qd1e3742",
  "kind": "quote",
  "text": "Veteris ac novae legis",
  "citation": "Lombardus, Sent. I, d. 1, c. 1 (I, 55, ll. 5).",
  "citing": {
    "paragraph": "pgb1q2-d1e3417",
    "title": "Commentarius in libros Sententiarum, Liber 1, Distinctio 1, Lectio 2, Circa textum, pgb1q2-d1e3417",
    "work": "graciliscommentary", "work_title": "...", "author": "...", "author_title": "..."
  },
  "cited": {
    "id": "pll1d1c1-vanspv", "start": 1, "end": 4, "segment": "pll1d1c1-vanspv@1-4",
    "title": "...", "work": "...", "work_title": "...", "author": "...", "author_title": "..."
  }
}
```

`element` is the quotation or reference itself (it has its own SCTA id), `text` its words, `citation` the
editor's reference as printed. `cited.start`, `cited.end` and `cited.segment` are `null` when the citation
names the whole source. One element that cites two sources is two citations. The graph doesn't record where a
quotation sits within its own paragraph, so `/from` takes a resource, not a range.

A grouped answer (`group=work`) lists `{"id", "title", "count"}`.

## Examples

```
GET /api/citations/v1/from/pg-b1q2                         what this question quotes and refers to
GET /api/citations/v1/from/graciliscommentary?group=work   which works a commentary cites, most first
GET /api/citations/v1/from/graciliscommentary?cited_within=bible&format=csv
GET /api/citations/v1/to/pll1d1c1-vanspv                   who cites this paragraph of Lombard
GET /api/citations/v1/to/pll1d1c1-vanspv@1-20              ... these words of it
GET /api/citations/v1/to/bible-Icor13?group=work           who quotes 1 Corinthians 13, by work
```

The same questions are an MCP tool, `find_citations`, at [scta.info/mcp](../mcp/).
