# Lines: the material hierarchy without eXist (redesign)

Status: **design decided (D1–D7, 2026-12-04); step 1 done (`scta/scta-coordinates` pushed 2026-12-04); steps 2 and 3
built, not deployed (`lines_index.py`, `lines_build.py`; `/api/lines/v1`, MCP `get_line_image`)** (see Migration). Decisions are
recorded at the end, with the reasons, as they are made.

## Why

Some views and uses need the text organized by the **material hierarchy** (codex → surface/page → column →
line) rather than the **content hierarchy** (work → book → question → paragraph): the image of one line, a
paragraph's outline on a page, search hits drawn on the page, "which line is this word on". The content
hierarchy is the source of truth: the TEI in `scta-texts`. The material view is derived from two sources:

- **geometry**: where each line sits on the image. Source: the PAGE XML in `scta-coordinates/<codex>/page/`
  (from kraken/Transkribus).
- **text**: what each line says. Source: the TEI, split at its `<pb>`/`<cb>`/`<lb>` milestones.

So the material view is a **join** of the two. Today that join is computed by hand, stored as files and
loaded into eXist when someone remembers to. The goal is to compute it automatically (nightly, like the search
index) and serve it from scta-api, so eXist can be retired.

## How it works today (surveyed 2026-12-04, from the code)

```
kraken/Transkribus ──exportPages.py──▶ scta-coordinates/<codex>/page/*.xml   (geometry; 13 GB, not in git)
                                                │
scta-texts TEI ──▶ eXist folio-lines-xml.xq ──▶ <codex>/lineText/*.xml        (text by line, fetched over HTTP)
                                                │      getTextLinesCodex.sh
SPARQL (CDF) ──getCanvasImageMap──▶ <codex>/imageCanvasMap.xml                (canvas, image, size)
                                                │
                       convert.py (was convert.rb + coordinate-converter-simpleXML.xsl)
                                                ▼
                 scta-coordinates/output/simpleXmlCoordinates/<codex>/<page>.xml   (4.9 GB, 162 codices)
                                                │  copyToLocalExist.sh / .xar, by hand, rarely
                                                ▼
                         eXist /db/apps/simpleXmlCoordinates ──▶ the XQueries below
```

**The derived file** (`simpleXmlCoordinates`, namespace `http://new`): one file per page, one `<line>` per
TextLine. Each line holds `lineNumber`, `column` (a/b/…, by text region order; image regions as
`imageregions` at the end), `surfaceId`, `canvasId`, `imageUrl`, four corners, `width`, `height`, `iiif`
(x,y,w,h) and `iiifAdjusted` (x−35, y−20, w+65, h+40), plus `text`. Most fields repeat the same
surface-level value on every line. About 64,900 pages and **3.4 million lines**.

**The join rule.** Line *n* of a page is:
- the *n*-th TextLine of the PAGE file, in region order, image regions excluded;
- the `<lb n="n">` after that page's `<pb>` in the TEI (newer texts number lines through all columns of the
  page; lbp-diplomatic-0.0.0 texts locate pages by `<cb>`);
- item *n − 1* of the annotation list (clients index `resources[n-1]`).

Everything downstream depends on these three numberings agreeing. Nothing links them explicitly: no `@facs`
on `<lb>`, and no line ids in the PAGE file that the TEI refers to. convert.py matches by `lb n` when the
lineText carries distinct numbers, and otherwise by position. It reports line-count mismatches. eXist and the
clients only ever match by position.

**Where the text comes from.** `folio-lines-xml.xq` asks SPARQL which items are on the surface, cuts each
item's TEI between this page's `<pb>` and the next one (`util:get-fragment-between`), and splits on `<lb>`.
It leaves out `reg`, `note`, `head`, `pb` and `cb`. So the derivation of text from the TEI happens in eXist,
over HTTP, at build time. Known failure: a part that starts mid-page with a `fixed` lb, or a `pb` not in the
TEI's folio form, returns a whole item. `text-segmentation/scripts/u78x/lineTextFromTei.py` already does the
same derivation locally from the TEI files, as a workaround.

### The XQueries that serve it, and who calls them

| eXist XQuery | Output | Called by |
| --- | --- | --- |
| `folio-annotaiton-list-from-simpleXmlCoordinates.xq?surfaceid=<codex/page>&coords=tight\|loose` | IIIF P2 annotation list for one page, one annotation per line (`on` = canvas#xywh, `resource.chars` = line text, plus a non-standard `imageUrl`) | IIIF manifests' "by line" `otherContent` (scta-site `manifests.rb`, scta-api `iiif.py`); lbp-components **Surface2** and **Surface3**; scta-mirador3 `paragraphs.js`; paleographinator; collation-vizualizer; lombardpress-webjs; sandbox `getSurfaceLineUrl` |
| `iiifsearch-with-paging-line-level-from-simpleXmlCoordinates2.xq` (via `/iiif2/{codex}/search`) | IIIF Search 0/1 at line level: full-text over `new:text`, hits as line boxes, paged | the manifests' search `service` (scta-site, scta-api `iiif.py`); paleographinator |
| `word-line-lookup.xq?tid=<paragraph transcription>` | for every word of a paragraph: `line` (lb n), `precedingpb`, `word`, `wordLinePosition`, `wordLineTotal` | lbp-components **Surface3** (startWord/endWord → first and last line); collation-vizualizer (click a word in a witness, show its line) |
| `folio-lines-xml.xq?surface_id=` | a page's text, line by line (`<line n fs><word n>`) | **only the build itself** (getTextLinesCodex.sh); no live client found |
| `folio-annotation-list.xq?surface_id=` | page-level annotation list: the whole page's text as one annotation, from the TEI, no coordinates | every canvas's `otherContent` in scta-site and scta-api manifests. Doesn't need coordinates, but it is still eXist |
| `lineCount.xql` | count of lines | admin |

`word-line-lookup.xq` doesn't read the coordinates at all: it works only from the TEI's `lb`/`pb`. It
tokenizes on whitespace after removing punctuation, which is **not** scta-api's word rule (runs of
letters/digits, or `§`). So its word numbers can disagree with segment ids (`<pid>@<start>-<end>`).

### What the graph already holds

`scta-rdf` (`manifestation_zones.xsl`, `manifestation_zone_properties.xsl`) derives **zones** from the TEI's
`lb`s, for every non-critical paragraph manifestation with line breaks. Each zone is the part of the
paragraph on one surface: `sctap:isOnZone` → zone (`isOnZoneOrder`) → `isPartOfSurface`, `firstLine`,
`lastLine`, `hasZone <surface>/<n>`. So line URIs of the form `http://scta.info/resource/<codex>/<page>/<n>`
already exist in the graph. Surface3 and mirador3 `paragraphs.js` read them: SPARQL gives first and last
line per surface, and the annotation list gives those lines' boxes. The union box is the paragraph's region.

### The use cases

| # | Use case | Needs | Today |
| --- | --- | --- | --- |
| U1 | Show a page with its lines (text beside image, line focus, previous/next line) | geometry + text by surface | Surface2 (also in the VS Code extension's panel, the `show-line` skill), paleographinator |
| U2 | Show a paragraph's region on its page(s) | paragraph → surfaces + first/last line; geometry | Surface3, mirador3 `paragraphs.js` (graph zones + annotation list) |
| U3 | Word → line: highlight a word or range in any witness and show the image of just those lines | paragraph word index → (surface, line); geometry | Surface3 startWord/endWord, collation-vizualizer (`word-line-lookup.xq` + annotation list) |
| U4 | One line's image for a tool: crop + text, by surface + line | geometry + text | sandbox `getSurfaceLineUrl` → skills inspect-transcription-line, flag-transcription-errors, normalize-edition; scta-transcription-review `resolve.py`, `batch_tools.py` |
| U5 | IIIF annotation lists in manifests (Mirador etc.) | geometry + text by surface | scta-site and scta-api manifests, line level and page level |
| U6 | Search within a codex, hits drawn on the page | text by line, full-text, geometry | IIIF search service in manifests |
| U7 | QA when a codex is produced: do PAGE line counts match the TEI's `lb`s? | both, per page | convert.py reports, `coord-line-count-check.xsl` |

## Problems with the current implementation

1. **Stale.** The joined files are a snapshot. A TEI correction never reaches the line text until someone
   reruns getTextLinesCodex + convert and re-uploads to eXist by hand.
2. **The join is stored, so it's duplicated.** The text is copied into 4.9 GB of files, and every
   surface-level field is repeated on every line.
3. **The text derivation lives in eXist** and depends on SPARQL and on eXist's fragment extraction, which
   fails on mid-page starts and odd `pb` forms. The build calls a server to compute its own input.
4. **Positional matching everywhere downstream.** Clients do `resources[n-1]`. A missing or extra TextLine
   shifts every later line on the page, silently.
5. **Three derivations of "which lines a paragraph covers"** that don't share code: graph zones (XSLT),
   word-line-lookup (XQuery) and folio-lines (XQuery). They also use two word rules.
6. **The geometry is not published.** 39 GB on one machine (`ISSUES.md` #2), plus eXist's derived copy.
7. **Client-side geometry work.** Every client recomputes paragraph boxes and padding (`y-40`, `+10`,
   `iiifAdjusted`) in its own way.

## Target design: a sketch, with the open questions

This is the shape I'd propose. The questions marked **D1…** are the real choices; each lists the options and
trade-offs, for discussion before anything is built.

```
PAGE XML (originals) ──extract──▶ geometry dataset (small, in git) ─┐
                                                                    ├──▶ scta-api nightly build ──▶ lines.sqlite
scta-texts TEI (already synced by scta-api) ──lines from lb/pb ─────┘          │
                                                                               ▼
              /api/lines/v1/…, IIIF annotation lists + search (/api/iiif/v2), views word-lines/lines, MCP get_line_image
```

- **Geometry and text stay apart until query time** (or index time). Geometry changes rarely and comes from
  PAGE. Text changes often and comes from the TEI. Only the join is derived, and it is rebuilt nightly, never
  edited.
- The TEI → lines derivation moves into scta-api, in Python, next to the word rule and segment ids that
  already live in `text.py`. One implementation then serves U1–U7, and the graph zones could later be
  computed from it too.

### D1. What is the published derivative of the geometry? (and do we need derived page files at all?)

The server can't read 13 GB of PAGE XML that isn't in git. Something smaller has to be published.

- **(a) Keep simpleXmlCoordinates** (custom format, text included). Nothing new for clients to learn, but it
  keeps every problem above: stale text, 4.9 GB, repeated fields.
- **(b) PAGE XML with the TEI text substituted** (your suggestion). A standard format that tools like
  Transkribus and eScriptorium read, and it keeps polygons and baselines. But it is still about 13 GB of
  files, and it still stores the join, so it goes stale like (a). It is a good *export* format (generated on
  request), less good as the stored artifact.
- **(c) No derived files: index straight from PAGE into SQLite.** Simplest pipeline. But the indexer would
  need the PAGE originals, so the server would need the 13 GB (or a sync of them). The originals aren't in
  git, and the reproducibility problem stays.
- **(d) A geometry-only extract in git, joined with the TEI at index time** (my recommendation). Per codex,
  one small file: per page its image and size, per line `n`, column/region, the bounding box, and probably
  the baseline and polygon, compactly. No text. Rough size: about 3.4 M lines × 30–60 bytes = 100–200 MB
  uncompressed for everything, a few tens of MB compressed. That fits in an ordinary git repo. scta-api's
  nightly build reads it like the texts and builds the SQLite tables. This answers "do we need the derived
  page files": **no stored join, only stored geometry.**

Measured 2026-12-04 (a sample of 2,241 pages across all 160 codices with `page/`): PAGE files average 178 KB.
With `<TextEquiv>` and `<Word>` removed (regions, lines, baselines and polygons only) they average 48 KB:
about 3.2 GB for all 64,700 pages, about 0.9 GB compressed, and at most about 80 MB per codex (cod-Nuf2f2,
cod-in4can). 24 of the 160 codices have `<Word>` elements (older Transkribus exports, with word polygons).

Sub-questions if (d): one file per codex or per page; CSV/TSV vs JSON; bounding boxes only, or polygons and
baselines too (needed for tight crops of skewed lines, and for PAGE export later).

### D2. Where does the geometry dataset live?

- a **new repo** (e.g. `scta-lines` / `scta-line-coordinates`, org `scta`), written by an export script from
  `scta-coordinates`;
- **inside scta-coordinates**, once that is put in git with the big originals left out (`.gitignore`
  `page/`, `alto/`, … or LFS);
- **object storage** (a release artifact or a bucket), fetched by the build.

The answer depends on what happens to scta-coordinates itself (D7).

### D3. How are lines identified, and what is the join key?

- **(a) `lb n` per page** (today's convention, made explicit). Line id `<codex>/<page>/<n>`, the same as
  the graph's existing zone line URIs. The join is checked, not assumed: the nightly build reports pages
  where the PAGE line count and the TEI's `lb`s disagree, and serves the geometry anyway, flagged.
- **(b) Explicit links**: `@facs` on each `<lb>`, pointing to the PAGE TextLine id. Robust, but it means
  rewriting 23k TEI files, and the text-segmentation CLAUDE.md decided against `facs` ("made another way").
- I'd take (a) with strict reporting, and keep the TextLine id in the geometry file so (b) stays possible.

### D4. The word rule for word → line (U3)

`word-line-lookup` counts whitespace tokens. scta-api counts runs of letters/digits (or `§`). For segment
ids to resolve to lines, the new view should use scta-api's rule. That changes word numbers for clients that
send positions computed the old way (Surface3's startWord/endWord, collation-vizualizer). Options: switch
the clients, or keep the legacy URL on the old rule for as long as the old clients exist.

### D5. What the API serves (sketch, to be refined)

- `GET /api/lines/v1/surfaces/{codex}/{page}`: the page's lines (n, column, box, text, words with their
  segment positions).
- `GET /api/lines/v1/lines/{codex}/{page}/{n}`: one line. `…/image` redirects to (or proxies) the IIIF crop,
  with padding as a parameter, not client arithmetic.
- `GET /api/lines/v1/paragraphs/{paragraph manifestation}` (or `/regions/…`): the zones (surface, first/last
  line, box), replacing the graph-zone + annotation-list union in Surface3 and `paragraphs.js`.
- `GET …/segments/{pid}@{start}-{end}?witness=`: the lines (and boxes) of a word range (U3), the
  `word-lines` view.
- IIIF: line-level annotation lists and the search service under `/api/iiif/v2`; manifests point there.
- Legacy: the eXist URLs, ported in the legacy router where clients still use them (byte-identical where
  feasible).
- MCP: `get_line_image(surface, line)` or `get_line_image(id=<paragraph>@<word>, witness)` → the cropped
  image as MCP image content, plus the line text and its id.

Whether this is a separate `lines` API or part of `corpus` (views) and `iiif` is itself a choice.

### D6. The graph zones

Keep building them in scta-rdf (two derivations), or have scta-api compute them and eventually drop them
from the graph. The second gives one implementation. But the graph's line URIs are identifiers others may
have stored, so they must stay dereferenceable either way.

### D7. scta-coordinates and the 39 GB

Contents today: `page/` 13 GB, `alto/` 7.9 GB, `lineText/` 1.9 GB (derived, can be thrown away),
`output/` 4.9 GB (derived), plus bundles, METS, a few images, and many test or duplicate folders (`*-new`,
`*_old`, `*toBeDeleted`, page-range copies). Questions:
- What is the archival master: the PAGE files only, or ALTO too? (ALTO looks like an older Transkribus
  export.)
- Backup: git with LFS, a GitHub release per codex, Zenodo deposits (citable, versioned), or university
  storage. This is `ISSUES.md` #2, P1, independent of the API work, and urgent.
- After the geometry extract exists, `lineText/` and `output/simpleXmlCoordinates` become disposable.

### Migration (the plan after the decisions below)

1. **The clean coordinate repo.** Rename today's folder to `scta-coordinates-raw` (fix the paths in
   text-extraction and the symlinks; nothing else reads it). Create the new `scta-coordinates` repo (GitHub,
   org `scta`; README: what it holds, that page order and canvases come from the CDF, how to fix a coordinate by
   PR). An export script writes a codex's cleaned pages from raw, records what it wrote, and refuses to
   overwrite a file changed in the clean repo since. CI on every PR: PAGE schema, file names are surfaces of
   the CDF. First batch: the 23 codices of November 2026. The export becomes a step of the text-extraction
   workflow, at the handoff (after `splitItems.py`).
   *Progress, 2026-12-04:* the raw folder renamed `scta-coordinates-raw` (the 41 symlinks in kraken's
   `output_ocr` and text-segmentation's `input`, and the paths in kraken's `exportPages.py`,
   `expandPrintOcr.py`, `fixItalicAe.py`, text-segmentation's `convert.py`, the raw folder's own scripts and the
   Oxygen projects, all moved to it). The new `scta-coordinates`, local git, first commit: `scripts/export.py` (with the overwrite guard,
   `export.json` per codex), `scripts/check.py`, the CI workflow, the README. The 23 codices exported:
   12,610 pages, 1,253,304 lines, 519 MB on disk, 253 MB as git stores it. Every element and attribute outside
   `<TextEquiv>`/`<Word>`/`<TranskribusMetadata>` is identical to the raw files, line counts equal the raw
   files', and `check.py` finds no problem (the PAGE schema step runs only in CI). cod-h15h59's raw `export.yaml`
   says 30,877 lines, its page files 30,876 (a line merged after kraken's export): the clean copy follows
   the page files. Pushed to GitHub as `scta/scta-coordinates` on 2026-12-04.
2. **scta-api builds the line index**, nightly, like search: sync the clean repo (incrementally); walk each
   witness's diplomatic files (D3 details) tagging words with surface, column and line (D4); join with the
   geometry by (surface, `lb n`); zones (D6); `lines.sqlite`; the mismatch report (U7), the to-do list of data
   to fix. Checked against eXist's `folio-lines-xml` output and the existing simpleXmlCoordinates for the first
   batch.
   *Progress, 2026-12-04:* built, tested, not deployed. `src/scta_api/lines_index.py` builds `lines.sqlite`
   (tables `surface`, `line` (boxes), `line_text`, `segment` (word runs per line), `witness`, `problem`);
   `src/scta_api/lines_build.py` syncs the coordinate repos (the texts sync's code: downloaded again only when
   pushed, about 35 s for today's repo) and rebuilds nightly at 05:45 in a child process, swapping the file in when
   complete; state in `/health` (`lines`). The witnesses come from the graph: the item manifestations
   `isOnSurface` a surface of the codex, and their canonical transcriptions' `hasDocument`.
   Results for the 23 codices (`scripts/check_lines.py` against simpleXmlCoordinates): 1,253,304 page lines, of
   which 1,234,001 have TEI text, all matched by number; 8,737,482 words, all but 12 placed on their lines (the 12:
   the passages before any `lb` below); the same box
   as the old files on every line but one (cod-br28vs/55, the coordinate set to 0 in step 1), the same text on
   every line but 5 of cod-Nuf2f2's 97,770 (where the TEI now reads differently, `spirums` → `spiritum sanctum`: presumably corrected since the old files were made). 249 MB; 1-2
   minutes; 136 MB of memory at the peak. The lines without text are pages not transcribed (front matter in
   cod-br28vs and cod-d49dng) and Lombard's text in cod-u78x (in no TEI). The report, 290 rows: 224 pages without
   text, 61 pages with some lines no `lb` names (cod-u78x, Lombard again), 3 passages before any `lb` (two
   headings in cod-B876a2, one in cod-Nuf2f2), 2 `pb`s that are no surface of the CDF (cod-j88c01 525, 526).
3. **`/api/lines/v1`** (D5): surfaces, lines, line images, paragraph zones, word ranges, line search; the line
   URIs `<codex>/<page>/<n>` dereferenceable. MCP `get_line_image`. The skills and scta-transcription-review move
   off the sandbox's `getSurfaceLineUrl`.
   *Progress, 2026-12-04:* built and tested, not deployed: `src/scta_api/lines.py` (core), `routers/lines.py`,
   MCP `get_line_image`; the routes and choices are in "Step 3: the lines API" below. Not done yet: the line URIs
   dereferenceable (they need a small design of their own: what RDF a line has, through the resource API's content
   negotiation); moving the skills and scta-transcription-review to the new API (after deployment).
4. **IIIF**: line and page annotation lists and the search service in `/api/iiif/v2`, built on the line index;
   scta-api's manifests point there. Decided 2026-12-04:
   - *No fallback to eXist* for codices not yet in the line index: a manifest points to the new services only.
     A codex missing from the index is data to finish or fix and export, not something to work around in code.
   - *IIIF Search API 1.0* (eXist served 0.9). eXist's search also returned no hits for the newer codices
     (e.g. cod-d04s02, `q=matrimonium`), so this is a fix as well as a port.
   - *No legacy aliases* for the eXist line URLs (`folio-annotaiton-list-from-simpleXmlCoordinates.xq`,
     `iiif2/{codex}/search`, `word-line-lookup.xq`): eXist keeps running for the apps and components that call
     them, which move to the lines API in step 5. So the new lists need not keep eXist's positional quirk
     (`resources[n-1]`): a line with no box is left out, and each annotation's id carries its line number.
   *Progress, 2026-12-04:* built and tested, not deployed: `/codex/{codex}/list/lines/{page}`,
   `/codex/{codex}/list/page/{page}`, `/codex/{codex}/search`, `/{e}/{m}/search` (`iiif.py`, "annotation lists and
   search from the line index"; routes in `docs/iiif.md`). The index's witness table gained `expression` (the
   item's top-level expression), so a search can keep to one manifestation's lines. scta-site's manifests still
   point to eXist until scta.info's `/iiif` routes are moved to scta-api.
5. **Clients**: first **Surface2Alt and Surface3Alt**, new components in lbp-components written against the lines
   API, as its test clients; then the real Surface2/Surface3 (or replaced by the Alt ones), mirador3 `paragraphs.js`,
   collation-vizualizer, paleographinator, then the VS Code extension through Surface2/3. The old components show
   the outcomes wanted (a page with its lines, a paragraph's region, a word range's lines), not the requests or
   logic to copy: the API is designed from the use cases, not around their code.
6. **The rest of the codices** exported to the clean repo, a batch at a time (choosing among the duplicate
   folders for each). Then the raw folder can go.
7. **Retire**: eXist's `simpleXmlCoordinates` when the access logs show no traffic; scta-rdf's zones when no
   client reads them.

## Step 3: the lines API (2026-12-04)

Designed from the use cases (U1-U7), not from the current clients' code: Surface2 and Surface3 show the outcomes
wanted, and new test clients (Surface2Alt, Surface3Alt) will be written against this API.

- **Resources of the material hierarchy**, each its own route, combined by the client as it needs: codex,
  surface, line, zone, plus search. JSON; only `/lines/.../image` redirects (to the IIIF image).
- **A line is `<codex>/<page>/<n>`** (n = the TEI's `lb n`), the graph's line URIs: every line in an answer carries
  its id; nothing is found by its position in a list.
- **The server does the geometry.** Boxes are `[x, y, w, h]` in **canvas coordinates** (IIIF), scaled from the PAGE
  image size; `regionBox` is the line's text region (the column). Crops are **IIIF Image API URLs** in the served
  image's pixels, padded by `pad` (default 20) and clamped to the image; `width` scales them. Paragraph and word-range
  regions come as **zones** with their union box and crop already computed, not as lines for the client to join.
- **No SPARQL per request:** the canvas, its size, and the image service and size are read from the graph at build
  time (all 12,610 pages of the 23 codices have them, and their sizes equal the PAGE files').

| Route (`/api/lines/v1/...`) | Gives | Use case |
| --- | --- | --- |
| `codices` | each codex: pages, lines, lines in the TEI, matched, witnesses, words placed, problems | |
| `codices/{codex}` | its surfaces in order (lines, lines with text, problems), its items, problem counts | |
| `codices/{codex}/report?kind=` | the mismatch report by kind, each kind explained | U7 |
| `surfaces/{codex}/{page}` | canvas, image, previous/next page, every line: box, region box, column, text, transcriptions, crop | U1, U5 |
| `lines/{codex}/{page}/{n}` | one line, the words of each paragraph on it (as segment ids `<pid>/<witness>@a-b`), previous/next line (across pages) | U1, U4 |
| `lines/{codex}/{page}/{n}/image?through=&pad=&width=` | 302 to the IIIF crop of the line or lines n..through | U4 |
| `zones/<pid>` | the witnesses that have lines for the paragraph, each with its codex's title (`dc:title`, a label for people) | |
| `zones/<pid>/<witness>[@a-b]` | the paragraph's (or those words') zones: surface, column, lines, words, box, crop, whether the first/last line is shared with the neighbouring paragraph, lines without a box | U2, U3 |
| `search?q=&codex=` | lines matching (the corpus search's syntax and normalization), in page order, with box and crop | U6 |

MCP **`get_line_image(id, padding)`**: a line, lines n-m of a page, or a paragraph or word range in one witness →
the line texts and the cropped image(s) (at most four zones, 1,200 px wide), fetched from the IIIF server. For the
skills that use `getSurfaceLineUrl` today (inspect-transcription-line and others).

Known limits: a word broken across two lines is found by line search on neither (the line text is as the page has
it); the line URIs are not yet dereferenceable through `/resource/{id}`.

## Decisions

- **2026-12-04, D1: no published rectangle TSV.** The source of truth for coordinates is the cleaned PAGE
  XML: regions, lines, baselines and polygons, without `<TextEquiv>` or `<Word>`. scta-api syncs it like the
  texts and computes line rectangles (the line's own box and its region's) in its nightly build, joined with
  the line text from the TEI. Derived data (the rectangles with TEI text, PAGE files with the TEI text
  substituted) is published as products (Hugging Face), never as an input that scta-api depends on.
  Why: one artifact fewer, nothing that can fall behind the source, and nothing derived on GitHub to be
  taken for the source of truth.
- **2026-12-04, D2: one GitHub repo for the cleaned PAGE files** (one folder per codex), coordinate fixes by
  PR, checked by CI (PAGE schema; line counts against `pages.csv` and the TEI's `lb`s). Why: the same
  workflow and tooling as the other SCTA sources, real PR review, and no hundreds of repos to manage
  (Hugging Face has PRs too, but weaker review and no CI). Measured on 20 random codices (7,807 pages):
  git stores the cleaned files at about 24 KB a page (they compress poorly; the coordinates are numbers), so
  about 1.5 GB for today's 64,700 pages. Codices added per year, by file date: 5,000–13,000 pages (13,000 in
  2026, with the kraken pipeline), i.e. about 0.15–0.3 GB a year. GitHub's "strongly recommended" ceiling
  of 5 GB is then roughly 10 years away at today's pace, about 5 years at 30,000 pages a year. What to do
  as it grows, none of it needed now: contributors clone sparsely (`git clone --filter=blob:none --sparse`,
  then `git sparse-checkout set <codex>`); scta-api fetches incrementally, not the whole tarball every
  night; and its sync reads a *list* of coordinate repos, so splitting later into a few repos (by collection,
  not one per codex) is a configuration change, not a redesign.

- **2026-12-05, every codex in the graph is in the line index.** The 55 codices of the graph with no folder in
  the coordinate repos (printed editions among them) get their pages from the graph: canvas and image, no lines,
  their witnesses not walked (`codex.coordinates` = 0, `coordinates: false` in `/codices`). A codex with
  coordinates also gets the surfaces its page files don't cover (covers, flyleaves). `previous`/`next` of a surface
  step through every page with lines or an image. Why: a viewer (lbp-components' ImageSurface) can then show any
  page of any codex from this one API, so the old eXist/SPARQL page viewer (Surface2) can go. Cost: one SPARQL
  query per extra codex, about 2 s each.

- **2026-12-04, the handoff and the clean format** (migration step 1).
  - *When:* a codex's cleaned pages are exported to the clean repo when its text goes into scta-texts
    (text-segmentation's `splitItems.py`). From then on the TEI is the source of truth for the text and the
    clean repo for the coordinates; the raw page files are a frozen working copy.
  - *Symlinks stay on the raw folder* (`kraken/output_ocr/<codex>_vN_final/page`, `text-segmentation/input/<codex>`):
    the production scripts and Transkribus need the OCR text, which the clean files don't have. A coordinate
    fix made after the handoff, in Transkribus or by hand, reaches the clean repo only by exporting again,
    which shows up as a diff and goes in by PR. The export must not silently overwrite fixes made directly in
    the clean repo: it records what it last exported and refuses to replace a file changed since (unless forced).
  - *First batch:* the 23 codices exported from kraken in November 2026 (cod-fe72pr, cod-j88c01-04, cod-br28vs,
    cod-Nuf2f2, cod-B876a1-4, cod-bdp87s, cod-h15h59, cod-u78x15-21, cod-d49dng, cod-d04s01-02), not all 160 at once.
    All their page files are surfaces of their CDFs (checked 2026-12-04).
  - *Contents:* PAGE XML with `<TextEquiv>` and `<Word>` (and anything below them) removed. Kept: text regions and
    their ids, image-region markers (`custom`), text lines and their ids, `Coords`, `Baseline`, the `<Page>`
    element's `imageFilename`, `imageWidth`, `imageHeight` (the size the coordinates are measured in), and
    `<Metadata>`'s `Creator`, `Created`, `LastChange` (the PAGE schema requires them). Dropped:
    `<TranskribusMetadata>` (Transkribus user and document ids, and file links). No `@facs` in the TEI.
    Normalized so every file is valid against the PAGE schema (2026-12-04, after the first CI run found
    3,245 errors in 7 codices): ids that aren't valid XML ids (UUIDs starting with a digit) get the prefix
    `id-`, `regionRef`s with them, and negative coordinates (one, in cod-br28vs/55) become 0. Ids are not
    part of the join, so changing their form is harmless.
  - *Names:* `<codex>/<page id>.xml`, the page id exactly as now: the surface id in the CDF and the TEI's `pb n`
    (folios as `6r` here, `6-r` in the TEI). CI checks that every file is a surface of its CDF.
  - *No `pages.csv`:* page order, canvases and images come from the CDF (`scta-codices`), the single source for
    them; the repo's README says so. A page without a file has no coordinates yet (e.g. a blank page).
- **2026-12-04, D3: the join key.** A line is (surface, n): the surface id is the codex plus the TEI's `pb n`
  (dash removed), and n is the TEI's `lb n` (counted through all columns of the page), matched to the n-th
  TextLine of the page in region order, image regions left out. No explicit links; the nightly build reports
  every page whose PAGE line count and TEI `lb`s disagree.
- **2026-12-04, D7: the raw folder** stays as it is, renamed `scta-coordinates-raw` (done 2026-12-04, updating the
  text-extraction paths and the symlinks to the new name). It is not published. Its text is raw OCR,
  superseded by the TEI, and it may be deleted once every codex has been moved to the clean repo. Until a codex is
  exported, though, the raw folder is the only copy of its geometry, including hand corrections made in
  Transkribus (lines merged, split or redrawn), which re-running the OCR would not reproduce: a copy on an
  external drive is cheap insurance until then.
- **2026-12-04, D5: a separate API, `/api/lines/v1`**, not views of the corpus API. Why: it is organized by
  the material hierarchy (codex, surface, line) and needs its own search (lines, hits as boxes on the page),
  which would compete with the corpus API's paragraph search. The corpus views `word-lines` and `lines`
  planned in `api-design.md` move here; the IIIF annotation lists and search service in `/api/iiif/v2`
  are built on it.
- **2026-12-04, D3 details: which TEI, what text, bad data.**
  - *Source file:* a codex's `pb`/`cb`/`lb` and its line text come only from that witness's diplomatic
    transcription of each item (the manifestation for that codex), never from the critical file, whose
    `pb`/`cb` for many witnesses are not relied on.
  - *Text shown on a line:* the diplomatic rule of thumb, preserve the orthography but expand abbreviations:
    `orig` over `reg`, `sic` over `corr`, `expan` over `abbr`; `note` left out.
  - *Page of the first lines:* only `pb`s in `<body>` are page breaks. The `pb` (and `cb`) in
    `<front><div xml:id="starts-on">` gives the surface (and column) of the lines before the item's first
    `<body>` `pb`, when the page began in an earlier file.
  - *Matching by number, never by position.* The explicit `lb n` exists for this. Where data and geometry
    disagree (an extra or missing `lb`, an extra or missing TextLine, a duplicate or non-numeric `n`, the old
    `n="12ra"` forms, a `pb n` that is no surface of the CDF), the build does not try to repair it in code:
    it serves what matches, leaves out what can't be placed, and **reports** every case. The report is the to-do
    list of data to fix, in the TEI or in the clean coordinate repo. Why: these are data errors, and code
    that guesses around them hides them and grows complex.
  - *A TextLine with no outline* (`<Coords points=""/>`, about 45 in 9 codices) **counts** in the numbering,
    with no box (decided 2026-12-04). It is a stray line from segmentation, and the TEI generated from the page
    file has an `lb` for it too (the editor marks it `<!-- line coord error -->` but keeps the `lb`, so the two
    files stay in step, and removes it from both at once later). Skipping it shifted every later line of the
    page: counting it removed 15 of the 21 "lb-without-geometry" problems in those codices. Reported as
    `line-without-outline`; where the same page also has `line-without-lb`, the `lb` was probably removed
    in the TEI only. scta-coordinates' `check.py` reports it as a warning.
- **2026-12-04, D4: word → line.**
  - *Word rule:* scta-api's (runs of letters and digits, or `&`, `§`), the rule of search and segment ids.
  - *Positions per witness, on the plain text:* a witness's word range is a segment id on its manifestation,
    `<pid>/<witness>@<start>-<end>`, counted on that witness's text exactly as `/api/corpus/v1/texts/<pid>/<witness>`
    returns it (profile `plain`: `reg` kept, `orig` dropped). So a segment id means the same everywhere (search,
    `locate_segment`, `get_text`, the lines API). Why not count on the diplomatic text: the same id form would then
    count two ways (witness files have many `orig`/`reg` pairs: 28,829 in Plaoul's witnesses, 1,249 in Gracilis's,
    and the two forms can differ in word count, `inquantum` / `in quantum`).
    These pairs are older practice and increasingly rare: a diplomatic transcription is now taken to *be* the
    `orig`, and regularization belongs to the critical text, computable by collation. So the difference
    between the plain and diplomatic counts will mostly vanish.
  - *Finding the line:* each word is tagged with the `pb`/`cb`/`lb` it falls under during that same walk through
    the TEI. A `reg` word sits where its `orig` does, so it gets the right line whichever form is counted. The
    line text returned follows the diplomatic rule (D3 details). Highlighting a word *inside* the diplomatic
    line text (character offsets) is not covered; a `diplomatic` profile in `/texts` could add it later.
  - *A word broken across lines* (`lb break="no"`, also across a page) belongs to both lines: a word range
    answers with a list of (surface, line) and their boxes.
  - *Critical text → witness* ("this word of the edition, in Reims") is an alignment, not counting: it belongs
    to collation (`compare_witnesses`), not here.
  - *Legacy:* `word-line-lookup.xq?tid=` stays in the legacy router on its old counting rule while Surface3 and
    collation-vizualizer move to the lines API.
- **2026-12-04, D6: paragraph zones come from the lines API** (option b). The same walk through a witness
  file that tags each word with its (surface, column, line) for D4 gives the zones: a zone is a run of a
  paragraph's words on one surface and column, and its box is the union of its lines' boxes. A paragraph
  crossing a column, a page or both is the same case, with no special branches. A line shared with the
  neighbouring paragraph (start or end mid-line) is included and marked; a line without a box leaves a flagged
  gap. The line URIs `<codex>/<page>/<n>` become resources served by the lines API. Meanwhile the graph is
  unchanged: scta-rdf keeps building its zones (2.17 million `isOnZone` on 2026-12-04), and Surface3,
  mirador3 `paragraphs.js` and `iiif.py` keep reading them. Once they have moved to the lines API, scta-rdf can
  stop building zones (`manifestation_zones.xsl`, `manifestation_zone_properties.xsl`): they are in the graph
  almost only for this. Still to look into: `iiif.py`'s `transcription_list` reads older zones with pixel boxes
  (`ulx`, `uly`, `width`, `height`), whose origin is unknown.
- **2026-12-04, step 2: two data conventions the walk follows, found while building.**
  - *`<lb type="fixed=<page>">`* (cod-u78x, also cod-gh333a): a part moved into another text is cut off from the
    `pb` before it, so its first `lb` records its page (`text-segmentation/docs/cod-u78x.md`). The walk takes it as
    a page break to that page, like the `starts-on` `pb`. Without it, cod-u78x gave 15,000 duplicate lines.
  - *Headings are not line text.* In witness files `<head>` is editorial (`Articulus 1`, `Quaestio 2`, inserted at
    the structure's start): none of the 5,130 in the 23 codices holds an `lb`. So `head` joins `note` among what
    the line text leaves out (the old line text did the same), and text in a heading before the first `lb` is not
    reported as unplaced.
  - Word positions count exactly as `/texts/<pid>/<witness>` does, quotation marks included (`te"In` is two
    words); the build checks every paragraph's count against the corpus API's and reports any difference
    (`word-count`: none).
