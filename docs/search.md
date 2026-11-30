# Search API: decisions, open questions, to do

Working notes for the corpus search (`/api/corpus/v1/search`), which replaces eXist's
`jsonsearch/json-search-text.xq`. Branch `search`. Started 2026-11-29. Move settled items into
`api-design.md` once the search is built; keep this file for what is still open and to do.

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

## Word definition (decided 2026-11-29; written up in `api-design.md`, "The word rule")

Word ranges must mean the same in every system: this search, `/texts`, the reader (`textReduce` in
lbp-components), citation tools (`sandbox/mpcRefAgent/tools/textRangeIdentify.js`), and the planned
`word-lines` view.

1. **Which text:** the corpus API's `plain` profile (`text.py`, the same as `/texts?format=txt`): `rdg`,
   notes, `bibl`, `orig`, headings and line breaks left out; a word broken across a line
   (`lb break="no"`) stays one word; corrections kept only inside a lemma; outermost `<p>`s only;
   `&` written `et`.
2. **What a word is:** **an unbroken run of letters and digits, or `&` or `§`.** Everything else
   separates words: `¶`, `.`, quotation marks count as nothing; `dixit,` is one word;
   `attritione/attractionem` is two; `§3` is two (`§`, `3`). Counting starts at 1; `start-end` includes
   both ends.

The rule gives the same count on the punctuated text (`punctuation=keep`) as on the stripped one
(`punctuation=strip`), so a client can find a word range in either. Implemented on `main` in 4ac7922:
`punctuation=strip` is exactly the list of words; `punctuation=keep` keeps all punctuation, `¶` included.

**The index stores `punctuation=strip`**: one string of words per paragraph, so matching is simple and a
word range is a position in `text.split()`. Results show plain strings; Search4 can show the punctuated
version (from `/texts`) when a result is opened, and could highlight the hit there by word range.

Paragraphs with no `xml:id` get a temporary id (`tmp:<item>:<n>`) that changes when the file changes: index
them so their text is found, but mark them; a word range on them is not a stable id.

Inconsistencies found so far (2026-11-29):

- `textRangeIdentify.js` strips every character except `[A-Za-z0-9_]` from each token (JavaScript's `\w`
  is ASCII only). So `&` and `§` vanish, and letters such as `æ`, `ę` or accented ones are stripped from
  inside words; a word made only of them would vanish too and shift every count after it.
- `textReduce` splits on single spaces and removes nothing, so a standalone `¶` counts as a word there
  but not in `textRangeIdentify.js`.
- eXist's `getTokenPosition` (json-search-utils.xq) computes positions its own way (rendering, removing
  punctuation, adjusting for `lb break="no"`).
- Not yet checked: whether the tree view's word order matches.

## Settled 2026-11-29 (were open questions)

- **No compatibility with `json-search-text.xq`.** The API is designed from the ground up; no legacy alias.
  The web component is redesigned afterwards as **Search4** (lbp-components), on this API only.
- **Word ranges: best effort** with the rule above. Implementations in the wild already disagree
  (see the list above); they get cleaned up later, against the written standard.
- **Facets** (the filter sidebar): each response returns counts for the matching paragraphs by author,
  work, work group and expression type; by subdivision once one work is chosen (the next level down).
  Clicking one adds that filter to the query. Facets are a general list, so new ones (for example
  interpretation-API concepts, copied in at build time) don't change the response format. Measure the
  cost on the real index.
- **Index updates:** one rebuild after the 05:00 graph reset (the texts sync runs at 04:00), so text changes
  are searchable at most an hour later. Measure the full build time.
- **Response shape:** per paragraph: id, title, author, work, and its hits (word range, `pid@start-end`,
  snippet); totals and facets at the top. JSON only.
- **`q` is required.** No browsing by filters alone for now.
- **Query syntax:** FTS5's (words, `"phrases"`, `prefix*`, OR, NOT, `NEAR(a b, 5)`); bad syntax is a 400
  with a clear message.
- **Latin normalization:** each word gets a normalized form used for searching (u/v, i/j, ae/æ/ę → e,
  case), while the original word is shown. One normalized form per word, so counts can't drift.
- **Sorting:** `relevance` (default) or `text` order (useful once a search is limited to one work).

## Measurements (2026-11-29)

From scta-scikit's corpus (`scta-scikit/data/texts/*.csv`: the canonical paragraphs per work, fetched from
eXist in October-November 2026), with a trial FTS5 index on a Mac (SQLite 3.54, `unicode61
remove_diacritics 2`, text stored in a plain table, FTS5 as an external-content index over it):

- **770,801 paragraphs**, 63.8 million words, 418 MB of text; 397 works, 161 of them without text.
  Words per paragraph: median 47, mean 83, max 10,033. Largest works: bible 35,271 paragraphs,
  alalal 34,760, summahalensis 28,893.
- **Index file 736 MB** (text + FTS index; no metadata yet). Built in 13 s from the CSVs. The real
  build parses the TEI (about 1.3 GB, 23,000 files) and adds metadata, so expect minutes, not seconds.
- **Queries** (count of all matches + first page of 20 by relevance): `potentia` 30,134 paragraphs in
  58 ms; `deus` 87,962 in 155 ms; `potent*` 48,652 in 109 ms; `"potentia absoluta"` 803 in 3 ms;
  `NEAR(potentia absoluta, 5)` 1,520 in 4 ms. A facet (count by work over all matches): 31–59 ms.
  Fast enough without a search engine.
- **Disk:** the instance's allocation folder is 2,500 MB with 1.3 GB of texts; the index adds about
  0.8–1 GB with metadata. Raise `ephemeral_disk` in `scta-nomad/jobs/scta-api.nomad` (e.g. to 4,000 MB)
  when the search is deployed.

## To do

- [x] Write the word rule and implement it in scta-api's text extraction (`text.py`, `punctuation=strip`;
      `api-design.md`), shared by search, `/texts` and `word-lines` (4ac7922 on main).
- [ ] Check `textReduce`, `textRangeIdentify.js` and the tree view against it; list the differences here.
- [x] Count paragraphs in the canonical transcriptions; estimate the index size and build time (below).
- [ ] Design the index tables (paragraphs, ancestors, FTS5) and the metadata queries for the build.
- [ ] Build `/api/corpus/v1/search`; tests; add to the corpus docs.
- [ ] Deploy together with the search: main's 4ac7922 (the word rule in `/texts`) isn't live yet (held
      back 2026-11-29 to go out with the search), and `ephemeral_disk` needs raising (see Measurements).
- [ ] Search4 in lbp-components: a new web component on this API (after the API is done).
