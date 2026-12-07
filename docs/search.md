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
- **Later, not now:** figure search, concepts from the interpretation API. (Question titles and incipits:
  below. Page/line search: the lines API.)

## Word definition (decided 2026-11-29; written up in `api-design.md`, "The word rule")

Word ranges must mean the same in every system: this search, `/texts`, the reader (`textReduce` in
lbp-components), citation tools (`sandbox/mpcRefAgent/tools/textRangeIdentify.js`), and the planned
`word-lines` view.

1. **Which text:** the corpus API's `plain` profile (`text.py`, the same as `/texts?format=txt`): `rdg`,
   deletions (`del`), notes, `bibl`, `orig`, headings and line breaks left out; additions (`add`) kept; a word broken across a line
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

## Index design (draft 2026-11-29)

### Where the metadata is in the graph (checked 2026-11-29)

- **Ancestors:** each paragraph's `scta:isMemberOf` lists every structure above it, the work included
  (`l1-cpspfs` → `l1-Dd1e126`, `lectio1`, `pp-deFide`, `plaoulcommentary`). Use it rather than walking
  `dct:isPartOf`: it is faster, and more complete (in plaoulcommentary 182 paragraphs have a broken
  `isPartOf` chain but a complete `isMemberOf`; bible: no difference).
- **Text order:** `scta:totalOrderNumber` on each paragraph (within its work).
- **Work groups:** flat (no group inside another); `?group scta:hasExpression ?work`. A work is in several
  (`scta` holds all 400; plaoulcommentary is also in `sententiae`).
- **Author:** `loc:relators/AUT` on the work (possibly more than one).
- **Expression types** are on structures, not on works or paragraphs (except the generic `paragraph`).
  Two kinds: generic (`quaestio` 4,454 items, `capitulum`, `lectio`, `distinctio`, `division` 2,601
  collections, ...) and specific, e.g. `liber1-distinctio17` on the part of a Sentences commentary that
  covers that distinction: the useful cross-work filter ("Book 1, Distinction 17 in every commentary").
  The types form a hierarchy: `liber1-distinctio17` `dct:isPartOf` `liber1` (511 types in all).
  A paragraph's types: those on its ancestors, each with the types above it, so `expressionType=liber1`
  also finds paragraphs under `liber1-distinctio17`.

### Build: queries and timings

One set of queries per work (about 236 with text), plus two global ones:

| Query | Rows (plaoulcommentary / bible) | Time |
| --- | --- | --- |
| paragraphs × `isMemberOf` | 21,419 / 105,813 | 2.9 s / 17.8 s |
| paragraphs' `totalOrderNumber` | 4,531 / 35,271 | 0.6 s / 2.1 s |
| structures in the work: title, structure type, level, expression types | 2,299 / 1,386 | 10.4 s / 2.7 s |
| (global) works: title, author, author name, work groups | | |
| (global) expression types and their `isPartOf` | 511 | 3.8 s |

(Walking `dct:isPartOf` instead took 24 s / 152 s: much slower.) The text comes from the same code as
`/texts`: resolve each work, extract with `punctuation=strip`. plaoulcommentary: 4,532 paragraphs,
309,000 words in 1.2 s (plus 3 s to resolve). Estimate for everything: SPARQL roughly 10–15 minutes,
extraction 5–15 minutes on the cluster (the task's CPU share is small). Measure on the cluster.

Paragraphs are matched to the graph by `xml:id`. A paragraph in the TEI but not in the graph (or with a
`tmp:` id) is indexed with its item's ancestors (the item is known from the resolution), and marked.

### Tables

Ids are stored once, in `term`, and referred to by integer, so the large tables stay small.

```sql
-- every id the index refers to: works, structures, work groups, authors, expression types
CREATE TABLE term (key INTEGER PRIMARY KEY, kind TEXT, id TEXT, title TEXT, level INTEGER,
                   UNIQUE (kind, id));
-- one row per paragraph: the words (punctuation=strip) and what a result shows
CREATE TABLE para (rowid INTEGER PRIMARY KEY, id TEXT UNIQUE, work INTEGER, item INTEGER,
                   ord INTEGER, words TEXT, stable INTEGER);   -- stable = 0 for tmp: ids
-- everything a paragraph can be filtered or counted by: each ancestor (kind 'structure', the work
-- included), work groups, authors, expression types. One table for all of them, so a new facet
-- (e.g. interpretation-API concepts) is new rows, not a new column.
CREATE TABLE member (key INTEGER, para INTEGER, PRIMARY KEY (key, para)) WITHOUT ROWID;
CREATE INDEX member_para ON member (para, key);
-- the full-text index over the normalized words (contentless: only the index is stored)
CREATE VIRTUAL TABLE fts USING fts5 (norm, content='', tokenize='unicode61 remove_diacritics 2');
```

- **Normalization:** `norm` is the paragraph's words, each normalized (lower case; u/v → u, j → i,
  ae/æ/œ/ę → e; diacritics removed by the tokenizer), so `uel` finds `vel` and `celum` finds `caelum`.
  The query's words are normalized the same way before they go to FTS5 (operators untouched).
  Because FTS5 is contentless, the normalized text isn't stored; `para.words` is what is shown.
- **Word ranges:** for each paragraph on the result page, Python splits `words` (the word rule makes
  that exactly the list of words), normalizes each, and finds the query's words, phrases, prefixes and
  `NEAR` groups in it: `start-end`, 1-based. FTS5's own positions aren't used.
- **Filters:** each filter is "the paragraph is a member of X": `within` (any structure, the work
  included), `workGroup`, `author`, `expressionType`. Several values of one filter: any of them;
  different filters: all of them.
- **Facets:** a count over `member` for the matching paragraphs, grouped by key, for the kinds
  asked for. Subdivisions: once one structure is chosen (`within`), the counts of the structures one
  `level` below it.
- **Sort:** `relevance` (FTS5's `rank`, bm25) or `text` (work, then `ord`).
- **Size:** about 770,000 paragraphs; text 418 MB; FTS index about 300 MB; `member` roughly 10–15 rows
  per paragraph (8–12 million) and its two indexes perhaps 200–300 MB. About 1–1.2 GB in all: measure.

### Building and serving

- Built by each instance, in a background thread like the texts sync, into the allocation folder
  (`$SCTA_TEXTS_DIR/../search.sqlite`): written to a new file and renamed into place only when complete,
  so a failed build (e.g. Fuseki down during the nightly swap) leaves yesterday's index serving.
- When: after the 05:00 graph reset (the texts sync runs at 04:00); and at startup if there is no index.
  The file survives a task restart, like the texts.
- Until the first index exists, `/search` answers 503 with `Retry-After`, like `/texts` while the texts load.
- State in `/health` (`search`: state, built at, paragraphs, build seconds, last error) and checked by
  `scta-nomad/scripts/api-health.sh` (index more than 26 hours old = a problem).

### API (draft)

```
GET /api/corpus/v1/search?q=potentia absoluta&author=peter-plaoul&within=pp-deFide
    &expressionType=liber1-distinctio17&workGroup=sententiae
    &sort=relevance&limit=20&offset=0&context=10&facets=author,work,workGroup,expressionType,within
```

```json
{
  "query": {"q": "...", "filters": {...}, "sort": "relevance", "limit": 20, "offset": 0},
  "total": 803,
  "results": [
    {"id": "l1-cpspfs", "work": {"id": "plaoulcommentary", "title": "Sentences Commentary"},
     "author": {"id": "peter-plaoul", "title": "Peter Plaoul"},
     "item": {"id": "lectio1", "title": "Lectio 1"},
     "hits": [{"id": "l1-cpspfs@12-13", "range": "12-13",
               "before": "ten words", "hit": "potentia absoluta", "after": "ten words"}]}
  ],
  "facets": {"author": [{"id": "peter-plaoul", "title": "Peter Plaoul", "count": 212}], "...": []}
}
```

### Settled in this design (2026-11-29)

- **Only specific expression types** are indexed: a type the graph declares (`a scta:expressionType`)
  that no other type uses as its category. That leaves out the categories (`distinctio`, `liber`,
  `prologus`) and the generic types on structures (`quaestio`, `lectio`, `division`, `paragraph`: not
  declared). Generic types aren't well used.
- **`sort=text` only within one work**; otherwise 400.
- **The broken `isPartOf` chains** come from `<div>`s without an `xml:id` (early texts): the parent is
  written as the empty id `http://scta.info/resource/` (graciliscommentary 992 resources,
  dinkelsbuhllectura 869, olivicommentary 767, plaoulreportatio 670, plaoulcommentary 235, ...).
  `isMemberOf` is complete, and the index uses only that.

## Deployed (2026-11-29)

Image `067e05a`, live 22:24. Both instances built their first index at once, right after the texts download:
**about 8.5 minutes each** (502 s and 520 s; the Mac took 45 minutes, mostly waiting on the public SPARQL
endpoint), 794,287 paragraphs, 399 works (`capreolusdefensiones` fails, as locally). Memory about 0.45 GB per
instance during the build. Checked live: `"potentia absoluta"` 922 paragraphs (46 authors, 543 questions in the
facets); question titles "utrum deus possit" 142.

## Question titles (2026-11-29)

The graph's `questionTitle` (64,248 values) is on questions (items: "De spe secundum quod est virtus") and articles
(divisions: "Utrum spes sit virtus theologica"). The build reads it with each work's structures and stores it twice:

- **as a facet** (`question`): the questions and articles the matching paragraphs are in, with counts and their
  work. Choosing one is the `within` filter (same id). The list can run to thousands, so it is cut to `facetLimit`;
  `questionFilter=<words>` keeps the values whose title has those words (Search4's filter box for this facet).
- **as a search target** (`target=questions`): `q` searches the titles (a second FTS5 table, `qfts`); each result is
  a question or article with its work, author, paragraph count and the word ranges of `q` in its title. The filters
  apply through the question's paragraphs. This replaces Search3's "question titles" search (a SPARQL regex).

## Incipits (2026-12-06)

The graph's `incipit` is on divisions, so far the laws of the law collections (Liber Extra, Decretum, Digest,
Codex; about 20,000; the Sext and Clementines still to be extracted). It is metadata of a division, like a
question title, and is searched the same way:

- **`target=incipits`**: `q` searches the incipits, and **`title`** the question titles of the divisions above each
  one (the title a citation names: "ff. de pactis, l. huius edicti" is `q=^"huius edicti"`, `title=de pactis`,
  `within=bgy6gt`). Either may be empty. One FTS5 table, `ifts`, with two columns (`incipit`, `title`); the
  incipit's `longTitle` (the citation, e.g. "Digest, Liber 2, 14, 1") is stored for display only. The filters apply
  through the division's paragraphs. Each result: the division, its incipit, longTitle, the question titles above
  it (outermost first), work, author, paragraph count, and the word ranges of `q` and `title`.
- **Not the longTitle for the title filter**: in the Digest and Codex it holds only numbers, and the Liber Extra's
  copy of the question title in it is an error to be removed.
- **Matching anywhere by default.** A word may be anywhere in the incipit; `^` before a word or `"phrase"` anchors it
  at the start (FTS5's initial-token query), and `"phrase"*` makes the phrase's last word a prefix. So `^"cum ade"*`
  is the old SPARQL `REGEX(?incipit, "^cum ade")`, with spelling normalized. `^` and `"phrase"*` work in every target.
- **Checked** against `scta-cite-candidates`' `law_gold.tsv` (2026-12-06; `detect_law.py --evaluate --resolve`, its
  lookup swapped for `^"<incipit>"*` over a six-work index, the rest unchanged): exact ids 1,083 (sandbox
  `identifyReference`: 912), no hit 72 (122), several candidates 295 (447), wrong 20 (18).
- Replaces the sandbox `identifyReference` tool and the SPARQL in lbp-components' `Incipits` (its `parentFilter` is
  `title`; its `titleFilter` on longTitle is `within`).

## Prototype (2026-11-29)

`src/scta_api/search_index.py` (build), `src/scta_api/search.py` (search), `tests/test_search.py`.
Not wired to a route yet. Built on three works (local clones, live SPARQL):

| Work | Paragraphs | Not in the graph | `member` rows | SPARQL | Extraction |
| --- | --- | --- | --- | --- | --- |
| plaoulcommentary | 4,531 | 1 | 39,277 | 9.1 s | 2.3 s |
| aquinasscriptum | 22,284 | 0 | 233,813 | 18.5 s | 5.5 s |
| bible | 35,271 | 0 | 211,626 | 8.9 s | 3.3 s |

- 62,086 paragraphs, 2.4 million words, 7.8 `member` rows per paragraph; 190 expression types,
  7,832 structures. Built in 56 s (SPARQL 36 s, extraction 11 s, inserts and indexes 3 s).
- **File 40 MB:** text 19.4 MB, FTS index 7.2 MB, `member` and its index 9.8 MB, the rest 3 MB. Scaled to the
  corpus (63.8 million words, 770,000 paragraphs): about 0.85–1 GB.
- **Searches:** a word, a phrase, `NEAR`, with filters and five facets: 2–27 ms. `potent*` by one author:
  4 ms (it was 4 s with the filter inside the FTS query; now FTS5 runs first and each filter is an
  `EXISTS` on `member`). `sort=text` within a work: 6 ms. Worst case seen: `e*` (58,371 paragraphs) with four
  facets, 324 ms; on the whole corpus a very broad search with facets could take seconds. Watch it; if
  needed, skip facets above a number of matches, or cache them.
- **Word ranges checked:** for `"potentia absoluta"` every hit's range picks exactly those two words out of
  the paragraph's words. `uel` finds `vel`; `liber1-distinctio17` finds Aquinas's and Plaoul's
  distinction 17 (201 paragraphs for `caritas`); the subdivision facet under `aquinasscriptum` gives its four
  books.

Data problems seen (the graph, not the index):

- bible's author (`loc:relators/AUT`) is `http://localhost:3030/ds/data?graph=...bible.rdf`, a broken
  IRI; it shows up as an author facet.
- Author ids are irregular (`Aquinas`, `peter-plaoul`): fine for filtering, but clients need the list
  from the facets (or `/nav`), not guesses.

## Full corpus build (2026-11-29)

Built locally from the scta-texts clones and live SPARQL (`scripts/build_search_index.py`), every work in a work
group, one at a time:

- **399 works: 236 with text, 163 without** (no canonical text in the clones), **1 failed**:
  `capreolusdefensiones` (NotFound when resolving it).
- **789,785 paragraphs, 66.3 million words**; 3,031 paragraphs not in the graph (indexed with their item's
  ancestors; most in olivicommentary 880, dinkelsbuhllectura 481, paqqap 289, aw98wa 210, turrettinusinstitutio 202).
  6.6 million `member` rows (8.3 per paragraph); 231 authors, 399 works, 16 work groups, 475 sections (specific
  expression types), 117,953 structures.
- **Time: about 45 minutes** on a Mac: SPARQL 27 min (slowest: glossaordinariamarginalia 25 s, aquinasscriptum
  17.5 s, alalal 16.4 s), extraction 18 min. Indexes, optimize and vacuum: 11 s. (Run with the earlier code; its
  last step failed on the duplicate ids below and was finished by hand, with the same result as the code now.)
- **File 933 MB:** text 542 MB, FTS index 190 MB, `member` and its index 148 MB, paragraph-id and order indexes
  35 MB, the rest 14 MB.
- **Data problems found:**
  - Paragraph ids that occur twice: `timf-grat-d1e126` and `timf-grat-d1e133` (twice each in manipulusflorum),
    `prIsdmaee` (in plaoulcommentary and in plaoulreportatio). The paragraph-id index is not UNIQUE because of
    them; their word-range ids are ambiguous.
  - `capreolusdefensiones` doesn't resolve.

Searches on the full index (local server, second run, all four facets unless noted):

| Search | Paragraphs | Facet sizes (groups / authors / works / sections) | Time |
| --- | --- | --- | --- |
| `fides`, no facets | 12,873 | | 0.02 s |
| `fides` | 12,873 | 15 / 114 / 165 / 307 | 0.10 s |
| `"potentia absoluta"` | 921 | 6 / 45 / 62 / 93 | 0.02 s |
| `caritas`, section `liber1-distinctio17` | 817 | 2 / 13 / 15 / 2 | 0.02 s |
| `caritas`, work group `sententiae` | 2,878 | 2 / 29 / 35 / 130 | 0.03 s |
| `fides` within plaoulcommentary, parts facet | 184 | | 0.03 s |
| `gratia` within aquinasscriptum, text order | 890 | | 0.05 s |
| `deus` | 90,371 | 16 / 127 / 201 / 304 | 0.59 s (results only 0.11 s) |
| `est` | 503,678 | 16 / 141 / 228 / 470 | 3.19 s (results only 0.61 s) |
| `e*` | 730,288 | 16 / 143 / 235 / 475 | 7.38 s (results only 2.28 s) |

So: ordinary searches are fast with every facet, even across all texts. Only searches that match a large part of
the corpus (a very common word, a one-letter prefix) take seconds, mostly in counting facets. Options, if those
matter: skip facets above a number of matches (say 150,000) with a note to narrow the search; ask for facets in a
second request after the results; cache facet answers. **Decided 2026-11-29: leave them as they are** (rare,
and not useful searches). A long facet list is a few hundred values at most (475
sections, 235 works), which the facet UI (top 8, Show all with a filter box) handles.

## To do

- [x] Write the word rule and implement it in scta-api's text extraction (`text.py`, `punctuation=strip`;
      `api-design.md`), shared by search, `/texts` and `word-lines` (4ac7922 on main).
- [ ] Check `textReduce`, `textRangeIdentify.js` and the tree view against it; list the differences here.
- [x] Count paragraphs in the canonical transcriptions; estimate the index size and build time (below).
- [x] Design the index tables (paragraphs, ancestors, FTS5) and the metadata queries for the build (draft above).
- [x] Prototype the build on two or three works; measure the `member` size and facet cost (above).
- [x] Build the whole corpus locally: real size, build time, the slowest searches with facets (above).
- [x] Build `/api/corpus/v1/search`; tests; add to the corpus docs.
- [x] Deploy together with the search (2026-11-29 22:24, image `067e05a`, with the word rule in `/texts`);
      `ephemeral_disk` 5000 MB, `memory_max` 2048 MB (scta-nomad `jobs/scta-api.nomad`). Each instance builds its own
      index (`search_build.py`); `scripts/api-health.sh` checks it.
- [x] Search4 in lbp-components (branch `search4`): uses the API on scta.info; in the Window in place of Search3
      (commented out).
