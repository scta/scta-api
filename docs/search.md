# Search API: decisions, open questions, to do

Working notes for the corpus search (`/api/corpus/v1/search`), which replaces eXist's
`jsonsearch/json-search-text.xq`. Branch `search`. Started 2026-11-29. Move settled items into
`api-design.md` once the search is built; keep this file for what is still open.

## Decided

- **Engine: SQLite FTS5 inside the scta-api container.** No other service or image. Fuzzy matching later,
  if ever. A working search with good filtering on the corpus metadata comes first.
- **One row per paragraph**, holding the paragraph's plain text plus the metadata it can be filtered by,
  copied from the graph when the index is built (no SPARQL when someone searches):
  work group, author, expression type, top-level work, every structure above the paragraph
  (item, question, distinction, book), manifestation.
- **Find the paragraph, then the words.** FTS5 finds the paragraphs; Python splits each paragraph on
  the result page into words and matches the query against them to get the word range.
- **Canonical manifestation only** for the first version. Other manifestations later; their hit id
  will be `<pid>/<manifestation>@start-end`, e.g. `<pid>/reims@12-14`.
- **Hits are identified by word range:** `<pid>@<start>-<end>` (see "Word definition").
- **Results show a snippet**, not the whole paragraph: a few words around the hit (before, hit, after).
- **Filters** (see Search3 in lbp-components, the closest earlier attempt):
  - `workGroup`, `author`, `expressionType`;
  - then a top-level work;
  - then any subdivision of it;
  - later the manifestation (canonical by default).
- **Later, not now:** question-title and incipit search, figure search, page/line search (a separate
  service for IIIF search-within and the paleographinator), concepts from the interpretation API.

## Word definition (needs a written standard)

Word ranges must mean the same in every system: this search, `/texts`, the reader (`textReduce` in
lbp-components), citation tools (`sandbox/mpcRefAgent/tools/textRangeIdentify.js`), and the planned
`word-lines` view. The rule:

- **Count words, not punctuation.**
- `¶` is punctuation (not counted).
- `§` is a word (an abbreviation of "section"); `&` is a word (an abbreviation of "et").
- Counting starts at 1; `start-end` includes both ends.

The standard needs two parts:

1. **Which text:** which TEI elements are dropped (eXist drops `rdg`, `bibl`, `note`), how a word broken
   across a line (`lb break="no"`) is joined, how spaces are normalized.
2. **What a word is:** split on spaces; a token counts if it holds a letter or a digit, or is `&` or `§`;
   punctuation attached to a word stays attached and doesn't change the count.

Inconsistencies found so far (2026-11-29):

- `textRangeIdentify.js` strips every character except `[A-Za-z0-9_]` from each token (JavaScript's `\w`
  is ASCII only). So `&` and `§` vanish, and letters such as `æ`, `ę` or accented ones are stripped from
  inside words; a word made only of them would vanish too and shift every count after it.
- `textReduce` splits on single spaces and removes nothing, so a standalone `¶` counts as a word there
  but not in `textRangeIdentify.js`.
- eXist's `getTokenPosition` (json-search-utils.xq) computes positions its own way (rendering, removing
  punctuation, adjusting for `lb break="no"`).
- Not yet checked: whether the tree view's word order matches.

## Open questions

- **Facets** (the filter sidebar): each response returns counts for the matching paragraphs by author,
  work, work group and expression type; by subdivision once one work is chosen (the next level down).
  Clicking one adds that filter to the query. Keep facets a general list, so new ones (for example
  interpretation-API concepts, copied in at build time) don't change the response format. Measure the
  cost on the real index.
- **Index updates:** the texts change at 04:00 (sync), the metadata at 05:00 (graph build). Proposal:
  one rebuild after 05:00 (text changes searchable at most an hour later). Measure the full build time.
- **Response shape:** per paragraph: id, title, author, work, hits (word range, `pid@start-end`,
  snippet); totals and facets at the top. JSON only.
- **Filters without `q`** (browse a subdivision in text order)? Proposal: no, `q` is required for now.
- **Old clients:** a legacy alias for `json-search-text.xq`, or move Search3 to the new API directly?
  Proposal: move Search3, no alias.
- **Query syntax:** FTS5 as is (words, `"phrases"`, `prefix*`, OR, NOT, `NEAR(a b, 5)`), with a clear 400
  for bad syntax?
- **Latin normalization:** each word gets a normalized form used for searching (u/v, i/j, ae/æ/ę → e,
  case), while the original word is shown. One normalized form per word, so counts can't drift.
- **Sorting:** relevance or text order (useful once a search is limited to one work).

## To do

- [ ] Write the word standard (both parts) as a doc with test cases from real paragraphs; implement it
      once in scta-api's text extraction, shared by search, `/texts` and `word-lines`.
- [ ] Check `textReduce`, `textRangeIdentify.js` and the tree view against it; list the differences here.
- [ ] Count paragraphs in the canonical transcriptions; estimate the index size and build time.
- [ ] Design the index tables (paragraphs, ancestors, FTS5) and the metadata queries for the build.
- [ ] Settle the open questions above.
- [ ] Build `/api/corpus/v1/search`; tests; add to the corpus docs.
- [ ] Move Search3 (lbp-components) to the new API.
