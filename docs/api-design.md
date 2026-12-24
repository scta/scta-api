# API design

The text side of scta-api: one core and two public APIs on top of it, plus compatibility aliases.
(The corpus API was called the "text API", at `/api/text/v1`, until 2026-11-27. It was renamed when `/nav`
was added and `/search` was planned: it serves the texts as a body of texts, not only text.)

```
                ┌─ SCTA corpus API (SCTA's own model; implemented, v1: /texts, /nav; later /search)
 core ──────────┼─ DTS 1.0         (the community standard, at its own path /api/dts/v1; next)
 resolve + read └─ legacy aliases  (the old eXist CSV URLs; see legacy-routes.md)
```

- **Core:** `resolve.py` maps an SCTA id to the TEI documents (and elements) that hold its text, using
  the graph's `hasDocument` URLs. `extract.py` holds the TEI → text rules.
- **"CSV" is a format, not an API.** The old routes are called "csv", but what they actually do is deliver
  text. Here CSV is one serialization among several.

## Where it lives

`https://scta.info/api/corpus/v1/...`, following the `/api/<service>/v1` convention started by
scta-interpretation. Unlike scta-interpretation, scta-api serves its full paths itself (several APIs share
the app, so stripping each prefix would make their roots collide): a Traefik `PathPrefix(`/api/corpus/v1`)`
rule on scta.info, with a higher priority than sctasite's catch-all and no `stripprefix`. A `v2` can run
next to `v1` later. The legacy routes need separate rules on `exist.scta.info` (and later `scta.info/csv`).

## The SCTA corpus API (v1)

DTS is generic: a client that knows nothing about the SCTA walks collections and citation trees. The
SCTA corpus API is the opposite: **it assumes the SCTA model and makes the common SCTA requests one call.**

1. **Address by SCTA id, at any level:** a work, collection, item, division, or paragraph (block); an
   expression, manifestation, or transcription. The client never needs to know file names or folders.
2. **Canonical by default.** An expression id means its canonical manifestation → canonical
   transcription. For a collection, each item's *own* canonical transcription (items can differ).
   Ask for a manifestation or transcription id to get that one.
3. **The unit is the paragraph, with its SCTA id.** Every format serializes the same list of units
   (id, item, transcription, text), so changing the format never changes the content.
4. **Formats:** `json` (default), `csv` (RFC 4180 with a header), `txt` (one unit per line), and `xml`
   (the TEI itself: the requested element, the item's whole document, or a `<teiCorpus>` for a
   collection). Chosen by `?format=` or the `Accept` header.
5. **What counts as "the text" is a named profile.** Only `plain` exists so far. Options:
   `quotes=include|exclude`, `punctuation=keep|strip`.
6. **Bulk is allowed:** a whole work in one request (all of Plaoul, 4,532 paragraphs, takes about 1.5 s).
7. **`/texts` always returns text and `/nav` always returns structure** (decided 2026-11-27). This revises an
   earlier idea that browsing belonged only to DTS. `/nav` is the SCTA-shaped way to walk the archive and find
   the ids to ask `/texts` for. It replaces what the old `scta.info/csv/<id>` JSON listings did under a
   misleading name. DTS's Navigation can later be built on the same code.

8. **The id goes in the path; `?resource=` is an alternative** (decided 2026-11-28). `/texts?resource=…` and
   `/nav?resource=…` take an SCTA id or a full IRI (`http://scta.info/resource/lectio1`) and give the same
   answer with 200, plus `Link: rel="canonical"` and `Content-Location` naming the path form. Both an id in
   the path and `resource` is a 400; `/texts` or `/nav` without either is a 422 (a missing required
   parameter). The same rules as the resource API (`docs/resource-api.md`);
   links in `/nav` answers use the path form.

9. **A segment id names words of a paragraph** (decided 2026-12-03). `/texts/l1-eipdlt@20-25` (or `@20`, one
   word; also as `?resource=http://scta.info/resource/l1-eipdlt@20-25`) gives words 20–25 of paragraph
   `l1-eipdlt`, counted by the word rule (below): the same ranges search hits and the MCP server's `locate_segment`
   give. A segment isn't a resource in the graph; the API resolves the paragraph and cuts its words.
   - **Paragraphs only** (structureBlock, of any manifestation or transcription: the range counts that
     witness's words). Any other id with a range is a 400.
   - **Punctuation:** `keep` (default) gives the slice of the punctuated text from the first word to the last,
     so punctuation between them stays (quotation marks may be left unbalanced); `strip` gives the words. The
     word rule counts the same on both.
   - **A range past the end:** one that starts inside the paragraph is **shortened** to its last word, and
     the answer says so (`"segment": {"requested": "20-200", "range": "20-81", "words": 81, "shortened": true}`
     in JSON; the range returned is in the `SCTA-Segment` header in every format). It usually means the range
     was counted on another text (an earlier transcription, a witness) or mistyped, so it isn't silent. One
     that starts past the end is a 404. `format=xml` is a 400: a segment has no element of its own.

```
GET /                       → description of the API (parameters, examples)
GET /nav/{id}               → the resource, its parent, its children, its manifestations/transcriptions
GET /nav/{id}?children=items        → every structure item of a work (the old scta.info/csv/<work> listing)
GET /nav/scta?children=expressions  → every work in the archive (the old scta.info/csv/scta listing)
GET /texts/{id}             → json
GET /texts/{id}?format=csv&punctuation=strip&quotes=exclude
GET /texts/l1-cpspfs/reims/transcription?format=xml
GET /texts?resource=http://scta.info/resource/l1-cpspfs&format=txt   → the same as /texts/l1-cpspfs?format=txt
GET /texts/l1-eipdlt@20-25   → words 20-25 of paragraph l1-eipdlt: "Dei supernaturale et est de illis"
```

JSON:

```json
{ "id": "l1-Dd1e126", "type": "expression", "structureType": "structureDivision",
  "toplevel": "plaoulcommentary", "transcription": "l1-Dd1e126/critical/transcription",
  "profile": "plain", "options": {"quotes": "include", "punctuation": "keep"},
  "units": [{"id": "l1-cpspfs", "item": "lectio1", "transcription": "lectio1/critical/transcription",
             "text": "Circa prologum Sententiarum ..."}],
  "missing": ["<documents the graph lists but the local clones don't have>"] }
```

### `/nav`

The graph's `dcterms:hasPart`/`isPartOf` form one tree at every level: `scta` → work groups → works →
parts (books, …) → items → divisions → paragraphs. Manifestations and transcriptions have parallel trees.

```json
{ "id": "plaoulcommentary", "title": "Sentences Commentary", "type": "expression",
  "structureType": "structureCollection", "level": 1,
  "nav": ".../nav/plaoulcommentary", "text": ".../texts/plaoulcommentary",
  "parent": {"id": "sententiae", "title": "Sentences Commentaries", "type": "workGroup", "nav": ".../nav/sententiae"},
  "ancestors": [{"id": "sententiae", "title": "Sentences Commentaries", "type": "workGroup", "nav": ".../nav/sententiae"}],
  "childrenType": "parts",
  "children": [{"id": "pp-principia", "title": "Principia", "type": "expression", "structureType": "structureCollection",
                "level": 2, "authors": [{"id": "peter-plaoul", "title": "Peter Plaoul"}], "nav": "...", "text": "..."}, ...],
  "manifestations": [{"id": "plaoulcommentary/critical", "canonical": true, "nav": "...", "text": "..."}, ...] }
```

- `children=parts` (default): the direct parts. `items`: every structure item of a work or collection.
  `expressions`: every work of a work group.
- Children are in `totalOrderNumber` order; transcriptions and manifestations use their expression's.
- Every entry links to `/nav`, and to `/texts` when it has text (work groups don't).
- Every entry has `authors` (`[{id, title}]`) and `questionTitle` when the graph has them (added 2026-12-11): a work
  group's works are told apart by author, an item by its question ("Utrum …"). A blank `questionTitle` in the graph
  (many are `" "`) is left out.
- `ancestors` is the path from the top of the tree down to the parent (a paragraph's: work group, work, book, item,
  division; added 2026-12-11), so a client can show where a resource sits, or open an outline to it, without walking
  `parent` one request at a time. Where a resource is part of several (a work in two work groups), the path follows
  the first by id; so does `parent`.
- An expression lists its manifestations, and a manifestation its transcriptions, with the canonical one marked.
- Links use `SCTA_PUBLIC_ORIGIN` if set; otherwise they're built from the request and the
  `X-Forwarded-Proto/Host` headers Traefik sends, so they come out as `https://scta.info/api/corpus/v1/...`
  when deployed and `http://localhost:8010/api/corpus/v1/...` locally.
- The graph sometimes names a child it knows nothing else about (e.g. `lectio56` in
  `plaoulcommentary?children=items`: no type, no title, no text). Such children are listed last, as type
  `resource`, without a text link.

A unit's `transcription` is the item-level transcription it was read from, even when a division or
paragraph was requested.

### `/views`: prepared conversions (added 2026-11-28)

`/texts` delivers the content (units, or the TEI itself) and nothing more. A **view** is different: a named,
documented conversion of the TEI into a shape a client can use directly, so clients don't each write and
maintain the conversion. Views replace the eXist XQueries that did this work.

- `GET /views` lists the views, each with a description, a version and its URL template.
- `GET /views/{view}/{id}` (or `/views/{view}?resource=`): the view of any SCTA id, resolved as for `/texts`
  (an expression means its canonical transcription; an item, a division or a paragraph, or a whole work).
- Each view's rules are written down here and versioned: a change that alters the output for the same TEI is
  a new version, announced in `/views`.
- JSON, compact (no indentation).

**Whole works** (`/texts`, `/views/tree`, the legacy `tei-to-json.xq`; since 2026-12-24): a work can be thousands of
documents, so the answer is written one document at a time (`web.in_pieces`), each document released before the next is
read. The bytes are the same as before; the response has no `Content-Length`, and if something fails part-way the
connection is cut, so a client sees a failed request, never a short answer that looks complete. Items, divisions and
paragraphs are sent whole, as before. At most four documents are converted at once over all requests
(`extract.CONVERTING`). Parsed documents of single items are kept for reuse up to 8 MB of files (`text.PARSED`), those of
a work not at all. Measured in a container: the trees of `alalal`, `summahalensis` and `bonaventurecommentary` in a row,
peak 753 MB before, 120 MB after (112 MB is the app itself); twenty whole works at once, killed at 2 GB before, 194 MB
after; the 512 largest items one after the other, 1.9 GB before, 150 MB after. New code that reads a whole work must do
the same: don't collect its documents, or its whole answer.

**`tree` (v1)**: the TEI as a JSON tree of its elements and text, with line, column and page breaks removed.
The shape of eXist's `tei-to-json.xq`, which the LombardPress Reader and lbp-components read:

- The answer is an **array of top nodes**, one per document part, in reading order: for an item, its body
  `<div>`; for a division, block or paragraph, that element; for a work, one body `<div>` per item.
- An element: `{"node-type": "element", "node-name", "attributes": [{"name", "value"}], "child-nodes": [...]}`.
  Names as written in the TEI (`xml:id`); attributes in document order.
- A text node: `{"node-type": "text", "value"}`. Whitespace-only text is kept, so the tree can be laid
  out as the TEI is.
- `<lb>`, `<cb>`, `<pb>` are removed at any depth, and the text on both sides becomes one text node (a word
  broken across a line is one string). Line and page positions are another view's job (below).
- Comments and processing instructions: `{"type": "unknown", "node": "<!--...-->"}`, as eXist gives them.
- **Differences from `tei-to-json.xq`**, both eXist bugs: text values are the text (`&`, not `&amp;`); and
  every text node is a text node (eXist writes some, in a few documents, as `unknown`, and clients skip them,
  losing words). For a whole work eXist returns an array of arrays (one per item); the view returns one flat
  array, so `data[0]` is the first item's `<div>` either way, and for an item exactly what eXist gives.
- The old URL, `/exist/apps/scta-app/tei-to-json.xq?transcriptionid=`, is kept by the legacy router,
  byte-identical to eXist (bugs included, except the `unknown` text nodes, whose rule can't be derived from
  the TEI).

**Planned views** (needed before eXist can be retired):

- `word-lines`: for a transcription, where each word of a paragraph sits in the lines of the page (replaces
  `word-line-lookup.xq?tid=`). Needs the line coordinates derived from scta-coordinates
  (`output/simpleXmlCoordinates`).
- `lines`: the text of one page (surface), line by line (replaces `folio-lines-xml.xq?surface_id=`). Needs
  the same line data, keyed by surface.

Both need scta-coordinates' derived data in the container, as the texts are; how is being designed in
`lines-redesign.md` (with the IIIF line annotation lists, line-level search and MCP `get_line_image`).

### The `plain` profile

- **Left out:** `rdg`, `note`, `bibl`, `orig`, `head`, `lb`; `corr` unless inside a `<lem>` (the eXist rules);
  and `del` (since 2026-12-06): a deleted word isn't the text, an added one is, so
  `<subst><add>hanc</add><del>aut</del></subst>` gives `hanc`. The legacy CSV routes keep `del`, as eXist did.
- **Clean-up** (different from eXist): whitespace trimmed and collapsed; `&` → `et`; `/` kept
  (in this data it sits between words); with punctuation kept, all punctuation stays (`¶` too, since
  2026-11-29), no space before `, . ; : ? ! ) ]`, and quotations marked `"..."`; with punctuation stripped,
  only words remain (the word rule below).
- **The word rule** (decided 2026-11-29; word ranges `<pid>@<start>-<end>` count by it, 1-based, both ends
  included): **a word is an unbroken run of letters and digits, or `&` or `§`** (abbreviations of "et" and
  "section"). Everything else separates words: `¶`, `.`, quotation marks count as nothing; `dixit,` is one
  word; `attritione/attractionem` is two. The rule gives the same count on the punctuated text as on
  `punctuation=strip`, so a client can find a word range in either. Implementations elsewhere still differ
  (lbp-components `textReduce` splits on spaces only; see `docs/search.md`).
- **Units:** the outermost `<p>`s only. A `<p>` inside another `<p>` or inside a dropped element (a
  note) isn't its own unit. (These shouldn't validate against the LombardPress schema and are probably old data.
  A scan of all local texts on 2026-11-27 found 2 nested `<p>`s among 1,019,650 paragraphs in 35,412 files,
  both inside another `<p>`: `bHY6yh/bHY6yh-d81323/cod-pol7d7_bHY6yh-d81323.xml` and
  `bonaventurecommentary/bb-l1d19p2a1q2/bb-l1d19p2a1q2.xml`.)
  An element with no `<p>`s (e.g. a structureElement) is itself the unit.
- **A `<p>` with no `xml:id`** gets a temporary id `tmp:<item>:<n>` (n = position in that document's units),
  marked `"temporaryId": true` in JSON. The data isn't fixed here.

**Checked (2026-11-27):** with `punctuation=strip`, the text of every unit equals the old eXist output
(itself verified byte for byte against exist.scta.info) on 30 random items from 30 texts and 5 whole
works, about 6,000 paragraphs (`scripts/check_api.py`).

### Open questions

- [x] `<choice>` readings (decided 2026-11-27): for now `plain` shows `<sic>` (corr outside a `<lem>` is
      dropped) and `<reg>` (orig is dropped). Later: options to prefer `corr` or `sic`, and `orig` or `reg`.
      In a sample of 2,000 files, `orig`/`reg` appeared 1,371 times and `sic`/`corr` 17 times.
- [ ] More profiles? e.g. one that keeps notes, or a normalized one for NLP.
- [x] How the deployed service gets the TEI files: its own copy kept in sync by a GitHub webhook (decided
      2026-11-27; see "Deployment: access to the texts" below).
- [ ] Precompute per-work outputs nightly (fast bulk downloads for scta-scikit), or rely on caching?
- [ ] Should the top-level listing that scta-scikit reads from `scta.info/csv/scta` move here or to DTS's
      Collection endpoint?

## Deployment: access to the texts

The app reads files from `$SCTA_TEXTS_DIR` (about 290 repos, 3.3 GB as git clones). Options:

1. **Its own read-only copy on a host volume, refreshed nightly** (`git pull` of each repo, or the
   GitHub tarballs that scta-rdf downloads) or by a GitHub webhook, which is what eXist does today.
   Simple and fast. The job is pinned to the node(s) that have the volume.
2. **Share scta-rdf's copy.** The nightly build already downloads every text repo, but into
   `/home/scta-rdf/data/scta-texts` *inside* the scta-rdf container, not onto a host volume. It would have
   to become a host volume first, and the text service would then depend on scta-rdf's schedule and node
   (08, which is nearly full).
3. **Bake the texts into the image** (scta-interpretation's pattern). Without `.git` it's smaller, but still
   gigabytes, rebuilt and pulled on every text change. Probably too heavy.
4. **Fetch from GitHub on demand** (the `hasDocument` URLs are GitHub raw URLs), with a disk cache.
   No volume and runs on any node, but a cold whole-work request makes about 140 fetches, freshness
   depends on cache expiry, and GitHub becomes a runtime dependency.

**Decided (2026-11-27): option 1, kept in sync by a GitHub webhook, which mirrors how eXist does it today.**
A push to a scta-texts repo triggers a refresh of that repo's copy. A periodic full refresh can catch
missed webhooks. Because the copy is only derived data (GitHub is the source), it doesn't strictly
need a host-mounted volume: the container can download all the text files from GitHub when it starts
and keep them in its own storage. A host volume is fine too (it saves the download on restarts).
Either way, the service treats the folder as read-only data it can always rebuild. **Not built yet.**

## DTS 1.0 (next; published 2026-02-13, https://dtsapi.org/specifications/versions/v1.0/)

All four endpoints are required: Entry (the root; it gives the URI templates of the others), Collection,
Navigation, and Document. A first sketch of how it maps onto the SCTA, to discuss once the corpus API is settled. DTS keeps its own path
(`/api/dts/v1`) rather than going under corpus: it is an external standard with its own shape, so the
corpus API stays free to follow the SCTA model. Both share the core:

| DTS | SCTA |
| --- | --- |
| Collection tree | `scta` → work groups → top-level expressions |
| Resource | a top-level expression (its canonical transcription), or one item. To decide. |
| Citation tree (`citeStructure`) | the expression's structure from the EDF, e.g. book → distinction → question (item) → paragraph |
| `ref` / CitableUnit `identifier` | SCTA short ids (items and paragraphs already have them) |
| Document `mediaType` | `application/tei+xml` (default, wrapped in `<dts:wrapper>` for partial requests), plus `text/plain` etc. from the same core, declared in the Resource's `mediaTypes` |
