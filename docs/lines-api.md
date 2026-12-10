---
title: "Lines API: the manuscripts line by line"
description: "Where each line of a manuscript is on its page image, what it says, and where a paragraph or a few of its words are on the pages."
---
The lines API connects the texts to the pages that carry them. For the manuscripts and printed editions whose
line positions the SCTA has, it gives each line's box on the page image (IIIF), its transcribed text, and which
words of which paragraph are on it; and the other way round, where a paragraph, or a range of its words, is on the
pages of a witness.

Base URL: `https://scta.info/api/lines/v1`. No account or key. Every route is in the interactive reference at
[scta.info/api/lines/v1/docs](https://scta.info/api/lines/v1/docs). Answers are JSON; boxes are `[x, y, w, h]` in the
coordinates of the IIIF canvas, and every line comes with a link to its cropped image.

## Ids

- A **codex** by its SCTA id: `cod-d04s02`, `reims`.
- A **page** (surface) as `<codex>/<page>`: `cod-d04s02/2r`.
- A **line** as `<codex>/<page>/<n>`: `cod-d04s02/2r/1`, where `n` is the line's number in the transcription.
- A paragraph **in one witness** as `<paragraph>/<witness>`, and some of its words as
  `<paragraph>/<witness>@<first>-<last>`, counting words as the [corpus API](../corpus-api/) does.

## Routes

| Route | What |
| --- | --- |
| `/codices` | Every codex, with its type (manuscript or book), date and place, its pages and lines, and how many lines are matched to a transcription. |
| `/codices/{codex}` | A codex's title, type, date and place, its pages in order with their line counts, and the items it carries. |
| `/surfaces/{codex}/{page}` | A page: its canvas and image, and every line (box, text, image). |
| `/lines/{codex}/{page}/{n}` | One line: box, text, image, the words of each paragraph on it, the lines before and after. |
| `/lines/{codex}/{page}/{n}/image` | A redirect to the IIIF image of the line; `through=` for several lines, `width=` to scale. |
| `/zones/{paragraph}/{witness}` | Where a paragraph is on the pages of a witness: runs of lines, each with its box and image. With `@first-last`, only those words. With the paragraph id alone, the witnesses that have lines. |
| `/search?q=` | Lines whose text matches, in codex and page order, each with its box and image. Filters and facets: see [Searching across codices](#searching-across-codices). |
| `/codices/{codex}/report` | Where the transcription and the page geometry disagree: a to-do list for editors. |

```bash
curl 'https://scta.info/api/lines/v1/lines/cod-d04s02/2r/1'
```

```json
{"id": "cod-d04s02/2r/1", "n": 1, "column": "a", "box": [227, 131, 617, 52],
 "text": "ri non nisi sept uaginta duorum discipu",
 "image": "https://loris2.scta.info/cod-d04s02/2r.jpg/207,111,657,92/full/0/default.jpg",
 "canvas": "https://scta.info/iiif/cod-d04s02/canvas/2r",
 "words": [{"paragraph": "ddsliv-b1omap-d1e483", "witness": "cod-d04s02", "first": 143, "last": 149,
            "segment": "ddsliv-b1omap-d1e483/cod-d04s02@143-149"}],
 "previous": "cod-d04s02/1v/104", "next": "cod-d04s02/2r/2"}
```

`pad=` (image pixels) widens every crop.

## Searching across codices

`/search` takes the corpus search's syntax (words, `"a phrase"`, `prefix*`, `OR`, `NOT`; `v` = `u`, `j` = `i`,
`ae` = `e`) and these filters:

| Parameter | Keeps the lines in |
| --- | --- |
| `codex=` | one codex |
| `codexType=manuscript` or `book` | manuscripts, or printed books |
| `region=` (repeatable) | codices from that region, e.g. `France`, or `unplaced` |
| `dateFrom=`, `dateTo=` | codices whose dates overlap those years; undated codices are left out |

`facets=codex,codexType,region,century` counts the matching lines by each, in the corpus search's shape: for each
facet, the number of distinct values and the values by count. `century` counts a codex in the century of the middle
of its date range. `facetLimit=` cuts the codex facet (default 50, `0` for all). With `limit=0` the answer has the
total and the facets and no lines.

```bash
curl 'https://scta.info/api/lines/v1/search?q=quod&codexType=manuscript&facets=codex,century&facetLimit=0&limit=0'
```

```json
{"q": "quod", "codex": null, "manifestation": null, "filters": {"codexType": "manuscript"},
 "total": 0, "limit": 0, "offset": 0, "results": [],
 "facets": {"codex": {"count": 0, "values": [{"id": "<codex>", "title": "<its title>", "count": 0}]},
            "century": {"count": 0, "values": [{"id": "1300", "title": "14th century", "count": 0}]}}}
```

(The counts here are placeholders.) A viewer that shows a few lines per codex asks for the facets first, then each
codex's lines with `codex=<id>&limit=5`, and `offset=5` for the next five.

A codex's date and place come from its Codex Description File, written as the
[cdf-schema convention](https://github.com/scta/cdf-schema#date-and-place) asks: dates in EDTF (`1552`, `1275/1300`,
`12XX`, `0779/`) and places as `City, Region`. `/codices` gives both the string and what it parses to
(`"date": {"label": "1275/1300", "notBefore": 1275, "notAfter": 1300}`, `"place": {"label": "Paris, France",
"region": "France"}`). A string that doesn't follow the convention keeps its label, gets no years or region, and is
listed in the codex's report (`date-not-parsed`, `place-not-parsed`).

## Coverage

Every codex in the SCTA is listed, but lines exist only for those whose line positions have been recorded
(`/codices` marks them `coordinates: true`); the others have their pages and images only. The coordinates are published, without text, in [scta/scta-coordinates](https://github.com/scta/scta-coordinates); the
text of each line comes from the witness's transcription in [scta-texts](https://github.com/scta-texts). Both are
read again every night.

## In IIIF viewers

The same line data feeds the IIIF manifests under `https://scta.info/api/iiif/v2/`: their annotation lists
mark every line on the page with its text, and each manifest has a IIIF search service. In Mirador, for example,
`https://scta.info/api/iiif/v2/ddsliv/cod-d04s02/manifest` shows the lines and finds words on the pages.

For a language model, the [MCP server](../mcp/)'s `get_line_image` gives the same: the image of a line, a few lines,
or a paragraph in a witness, with the text of each line.
