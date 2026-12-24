---
title: "Corpus API: texts, structure and search"
description: "The Latin text of any SCTA resource, paragraph by paragraph; the structure of works; full-text search of the whole corpus."
---
The corpus API serves the texts themselves. Give it any SCTA id (a work, a book, a question, a paragraph, or
one witness of any of them) and it returns the text, paragraph by paragraph, each paragraph with its own id. It
also gives the structure of a work and searches the whole corpus.

Base URL: `https://scta.info/api/corpus/v1`. No account or key. Every route is listed, with its parameters and a
"Try it out" button, in the interactive reference at
[scta.info/api/corpus/v1/docs](https://scta.info/api/corpus/v1/docs).

## Texts: `/texts/{id}`

```bash
curl 'https://scta.info/api/corpus/v1/texts/l1-cpspfs?format=txt'
```

`{id}` can be:

- **an expression** (a work or any part of it, down to a paragraph: `plaoulcommentary`, `lectio1`,
  `l1-cpspfs`): its default text, from the edition the SCTA marks as canonical;
- **a manifestation** (`lectio1/reims`) or **a transcription** (`lectio1/reims/transcription`): the text of
  that witness;
- **a segment** (`l1-cpspfs@1-8`): a run of words within a paragraph, counted from 1, both ends included. Search
  results and the [MCP server](../mcp/) give their hits as segments, so a citation can point to the exact words.

| Parameter | Values | Default |
| --- | --- | --- |
| `format` | `json`, `csv`, `txt`, `xml` (the TEI itself) | `json`, or what the `Accept` header asks for |
| `quotes` | `include`, `exclude` (leave out the words of quotations) | `include` |
| `punctuation` | `keep`, `strip` | `keep` |

The text is the reading text of the edition: apparatus readings, notes, bibliographic references and line breaks
are left out. JSON gives the units in reading order:

```json
{"id": "lectio1", "type": "expression", "toplevel": "plaoulcommentary",
 "transcription": "lectio1/critical/transcription",
 "units": [{"id": "l1-cpspfs", "item": "lectio1", "transcription": "...", "text": "Circa prologum Sententiarum ..."}]}
```

A whole work comes back in one answer (`/texts/plaoulcommentary?format=csv`). For many works at once, the
[corpus on Hugging Face](../scta-scikit/) is faster.

## Structure: `/nav/{id}`

Where a resource sits and what it contains: its title, what it is part of, its parts in order, and links to their
texts.

```bash
curl 'https://scta.info/api/corpus/v1/nav/plaoulcommentary'
```

`children=parts` (the default) gives the direct parts; `children=items` every question or lecture of a work at
once; `children=expressions` every work of a work group (`/nav/scta` lists them all).

## Search: `/search`

Full-text search of the canonical text of every paragraph in the archive.

```bash
curl 'https://scta.info/api/corpus/v1/search?q="potentia absoluta"&author=peter-plaoul&facets=work'
```

- **`q`**: words (all must occur), `"a phrase"`, `prefix*`, `"a phrase prefix"*`, `OR`, `NOT`, `NEAR(a b, 5)`,
  and `^` before a word or phrase that must come first. Spelling is normalized, so `vel` finds `uel` and `caelum`
  finds `celum`.
- **Filters** (each repeatable): `author` (`peter-plaoul`), `workGroup` (`sententiae`), `within` (a work, any part
  of one, or a paragraph), `expressionType` (`liber1-distinctio17`).
- **`target=questions`** searches the titles of questions and articles instead of the text, to find where a
  topic is treated.
- **`target=incipits`** searches the incipits (the opening words of a division, so far the laws of the law
  collections), to identify a cited law. **`title`** takes words that must occur in a question title above the
  incipit, the title the citation names: `q=^"huius edicti"&title=de pactis&within=bgy6gt`. Either may be empty.
  Each result is the division, with its incipit, its `longTitle` (the citation) and the titles above it.
- **`facets`**: counts by `author`, `work`, `workGroup`, `question`, `expressionType`, or `within` (the parts one
  level below a single `within`).
- `sort` (`relevance`, `text`, the order of the texts, or `alphabetical`, for question titles and incipits), `limit`, `offset`, `context` (words shown around each hit).

Each result is a paragraph, with its work, author and question, and each hit as a segment id that `/texts` reads
back:

```json
{"id": "ppr-l123-cqsinn", "work": {"id": "plaoulreportatio", "title": "Reportatio Sentences Commentary"},
 "item": {"id": "ppr-lectio123", "title": "Lectio 123, de Libertate"},
 "hits": [{"id": "ppr-l123-cqsinn@13-14", "before": "aliter redemisse genus humanum de",
           "hit": "potentia absoluta", "after": "nisi per mortem patet quia"}]}
```

The index is rebuilt every morning from the texts on GitHub.

## Finding a recorded passage again: `/locate`

A segment such as `l1-eipdlt/reims/transcription@72` names words by their position in one transcription. That
position stops being right when the text is corrected, and it was never right for another witness. `/locate` answers
both cases: given passages recorded earlier, it says where each one is in the text you are showing now.

```bash
curl -X POST https://scta.info/api/corpus/v1/locate -H 'Content-Type: application/json' -d '{
  "in": "l1-eipdlt/critical/transcription",
  "passages": [{"source": "l1-eipdlt/reims/transcription", "start": 72, "end": 72, "exact": "primae"}]}'
```

```json
{"in": "l1-eipdlt/critical/transcription", "transcription": "l1-eipdlt/critical/transcription",
 "passages": [{"status": "different", "paragraph": "l1-eipdlt", "start": 73, "end": 73, "text": "secundae"}]}
```

`in` is a paragraph, a division or a whole question, in any witness (an expression means its canonical text), so one
request can place every passage on a page, up to 200. Each passage has:

- **`source`**: the paragraph it was recorded in (a transcription, manifestation or expression);
- **`start`**, **`end`**: the word range there;
- **`exact`**: the words themselves;
- **`prefix`**, **`suffix`**: a few words before and after (five are used). An empty string means the paragraph
  begins or ends there.

A range or the words are enough, but record all of them if you can: without its neighbours, a common word can't be told
from the others like it.

| `status` | Meaning |
| --- | --- |
| `same` | The same words. In the transcription they were recorded in, at the same range too. |
| `moved` | The same words, in the same transcription, now at another range (or in another paragraph, after a split). |
| `different` | The same place, but it reads otherwise: `text` says how. |
| `omitted` | Nothing is there: the passage would stand after word `after`. |
| `lost` | Not found, with a `reason`. |

Case, punctuation, spelling variants (v/u, j/i, ae/e) and words split or joined since don't count as differences.

## Views: `/views/{name}/{id}`

A view is a prepared conversion of the TEI into a shape an application can use directly. `/views` lists them.
The first is **`tree`**, the TEI as a JSON tree of elements and text, which the LombardPress Reader and
LombardPress Components use to display a text with its markup.

A whole work can be tens of megabytes. It is sent as it is made, without a `Content-Length`; if the connection is cut
before the end, the answer is incomplete: ask again, or ask for the work's items one at a time
(`/nav/{id}?children=items` lists them).

## Also

- **`?resource=`**: every route also takes the resource as a parameter, as an id or a full IRI
  (`/texts?resource=http://scta.info/resource/lectio1`), for clients that hold IRIs.
- **Where the text is on the page**: the [lines API](../lines-api/) gives, for a paragraph or a segment in one
  witness, the lines of the manuscript that carry it.
- **Older URLs**: the text routes of exist.scta.info (`.../scta-app/csv/{id}`, `csv-canonical.xq`,
  `tei-to-json.xq`) still answer, unchanged, for the clients that use them. New clients should use this API.
