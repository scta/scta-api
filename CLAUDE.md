# scta-api

Several SCTA APIs in one app, each a router over a shared core. It replaces scta-app (eXist) and
parts of scta-site. See `../archived/REDESIGN-2026-11.md` for why, and `../CLAUDE.md` for where this fits in the ecosystem.
(Started as scta-text-service; renamed 2026-11-27 when OAI-PMH and the resource API were added to its scope.)

- **core**: `sparql.py` (SPARQL client; `sparql.iri(id)` is the only way an id goes into a query), `texts_sync.py` (deployment only, `SCTA_TEXTS_SYNC=github`: downloads the scta-texts repos from
  GitHub at startup and daily at 04:00; never touches local clones), `cache.py` (the SPARQL
  result cache: emptied daily at 05:00 New York time, after the nightly build, and refilled by requests; state in `/health`), `resolve.py` (SCTA id → TEI documents/elements, through the
  graph's `hasDocument`), `extract.py` (the TEI → text element rules), `nav.py` (the hasPart tree),
  `text.py` (text units under a profile), `oai.py` (OAI-PMH), `resource.py` (resource descriptions), `iiif.py` (IIIF Presentation 2),
  `web.py` (link origin), `search_index.py` (builds the search index: SQLite, FTS5 over the canonical paragraphs'
  words, their metadata from the graph, question titles, incipits), `search_build.py` (each deployed instance builds its own
  index, in a child process, at startup if there is none and daily after 05:15; state in `/health`), `search.py`
  (queries the index: filters, facets, word ranges). Design, decisions and measurements: `docs/search.md`.
  `lines_index.py` (builds the line index: PAGE geometry from the coordinate repos joined with each witness's TEI by
  (surface, `lb n`), word runs per line, the mismatch report), `lines_build.py` (syncs the coordinate repos and
  rebuilds it nightly, like search; state in `/health`), `lines.py` (queries over it for the lines API and
  `get_line_image`: boxes in canvas coordinates, IIIF crops, zones). `interpretation_index.py` (builds the
  interpretation index, every `interpretation.json` in the texts compiled into SQLite in seconds, and answers its
  queries), `interpretation_build.py` (builds it at startup and daily at 04:45, after the texts sync; state in
  `/health`). Formerly the separate scta-interpretation service, folded in 2026-12-07.
  `citations_index.py` (builds the citations index: every `<quote>`/`<ref>` with a source, copied **from the
  triplestore**, not the TEI, so scta-rdf stays the one harvester; ranges as integers, ancestors of both ends in
  tables; answers its queries), `citations_build.py` (at startup if there is none, daily at 05:30 after the nightly
  build; needs no texts; state in `/health`).
- **routers** (`routers/`), each serving its full public path:
  - `corpus.py` at `/api/corpus/v1` (was the "text API" at `/api/text/v1` until 2026-11-27): `/texts/{id}` gives any SCTA id's text as units (paragraphs) in
    json/csv/txt/xml; `/nav/{id}` gives structure: parent, children, manifestations, each linking to `/nav`
    and `/texts`; `/views/{view}/{id}` gives prepared conversions of the TEI (`tree`, in `tree.py`: eXist's
    tei-to-json shape; the planned `word-lines` and `lines` go to a separate `/api/lines/v1` instead: `docs/lines-redesign.md`); `/search` searches the canonical paragraphs (or, with
    `target=questions`, the question titles; with `target=incipits`, the incipits and the titles above them) with filters (within, workGroup, author, expressionType) and facets;
    each hit is a word range `<pid>@<start>-<end>` by the word rule. `/texts/<pid>@<start>-<end>` reads a word range back
    (a segment id: paragraphs only; a range past the end is shortened and says so). `POST /locate` (`locate.py`) says where
    recorded passages are in the text being shown, after corrections or in another witness; it never gives a guess as a
    find. Made for the planned annotation service (`../scta-annotations`), usable for citations and search hits.
    Design and decisions: `docs/api-design.md`, `docs/search.md`.
  - `legacy.py` at `/exist/apps/scta-app`: the old eXist CSV routes and `tei-to-json.xq`, reproduced byte for byte,
    and `/document/{id}`, the address in `hasXML` (`docs/legacy-routes.md`). Keep them working, but **don't let their design shape the new APIs**.
    "CSV" is an output format, not the name of an API.
  - `oai.py` at `/oai`: OAI-PMH 2.0 (Dublin Core records of the `scta` work group's expressions). Identifiers,
    setSpec, format and datestamps are kept exactly as scta-site served them, for WorldCat; the protocol bugs
    are fixed (`docs/oai.md`). Check against the live service: `scripts/oai_parity.py`.
  - `resource.py` at `/api/resource/v1` (`/resources/{id}` in JSON-LD/Turtle/RDF-XML/N-Triples, with titles, order
    numbers and authors of linked resources, or `?view=concise` for the resource's own triples only; `/incoming/{id}`)
    **and the SCTA URIs themselves**, `/resource/{id}`: 200 with content negotiation, no redirect; text/html is
    proxied to the HTML client at `SCTA_HTML_ORIGIN` (scta-catalogue). The JSON-LD shape is a contract with
    scta-catalogue: `docs/resource-api.md`, examples in `docs/examples/resource/`. Change the doc first.
  - `iiif.py` at `/api/iiif/v2` (v2 = IIIF Presentation 2; Presentation 3 would go at `/api/iiif/v3`):
    collections, manifests with ranges, layers, annotation lists, the same JSON as scta-site with three bugs
    fixed (`docs/iiif.md`). The same routes at `/iiif` are a legacy alias with scta-site's URLs: its `@id`s
    stay under `/iiif`, so existing references don't change. Check against the live service:
    `scripts/iiif_parity.py` (`SCTA_NEW_PREFIX=/api/iiif/v2` for the new paths). Annotation lists (by line, by
    page) and IIIF Search 1.0 within a codex or manifestation come from the line index, only under `/api/iiif/v2`
    (no legacy URLs; the manifests the alias serves point there too); `docs/iiif.md`, "From the line index".
  - `lines.py` at `/api/lines/v1`: the codices by page and line, from the line index (codices, surfaces, lines and
    their images, zones of a paragraph or word range, line search, the mismatch report). Design: `docs/lines-redesign.md`
    ("Step 3"); designed from the use cases, not around Surface2/Surface3's code.
  - `interpretation.py` at `/api/interpretation/v1`: generated summaries, claims and concepts of SCTA texts, from the
    interpretation index. Routes and record shape are kept exactly as the former scta-interpretation service had
    them (its clients: scta-wiki's tools, the docs). User docs: `docs/interpretation-api.md` (published by
    scta-docs at `scta.info/docs/interpretation-api/`).
  - `citations.py` at `/api/citations/v1`: `/from/{id}` (what a resource quotes and refers to) and `/to/{id}` (who
    cites a resource, anything in it, or a word range `<pid>@a-b`, `match=overlap|within`), listed or counted
    (`group=paragraph|work`), json/csv; `/export`, the whole index with the divisions above both ends, streamed as JSON
    Lines (made for index-scholasticus's build). The same data stays in SPARQL; this is the easier interface to it. User docs:
    `docs/citations-api.md`.
  - Planned: DTS.
- **MCP** (`mcp.py`, not a router): an MCP server for language models at `/mcp` (Streamable HTTP, JSON-RPC 2.0;
  stateless, JSON responses, public). Its route is added to the app and its session manager runs in the app's
  lifespan; `SCTA_APIS` name `mcp`. Tools call the core in process, never this app's HTTP API, and return
  readable text in pages with SCTA ids. Tools: `get_text`, `get_structure`, `search_texts`, `get_metadata`, `locate_segment`, `get_line_image`
  (the page image of a line, lines, or a paragraph or word range in a witness, from the line index), `compare_witnesses`
  (one paragraph's witnesses collated by CollateX, `collate.py`, `SCTA_COLLATEX_URL`, by default the public demo)
  (paragraphs only: a segment id is `<paragraph id>@<first>-<last>`, by the word rule, like search).
  `mcp_services.py` adds `find_similar`, `find_text_reuse` (scta-vector-service, which keeps its own data and
  deployment: by HTTP to its public REST API, `SCTA_SIMILARITY_URL`; if it is down only those two say so) and
  `get_interpretation`, `search_interpretations` (the interpretation index, in process) and `find_citations` (the
  citations index, in process). Answers end, on the first page only, with what they leave out and the tool that finds it
  (specific, with the id filled in; the general approach is in the server's `instructions`). User docs:
  `docs/mcp.md` (published by scta-docs at `scta.info/docs/mcp/`; `test_user_docs_list_every_tool` keeps its tool table
  in step with the code: a new or changed tool updates it). Design: `docs/mcp-sketch.md`.
- **Ids go in the path** (canonical); `?resource=<id or full IRI>` is an alternative on `/resources`,
  `/incoming`, `/texts` and `/nav`, answering the same with a canonical link to the path form
  (`web.resource_id`, `web.canonical`).
- **`SCTA_APIS`** (comma-separated, default all) chooses which routers a deployment serves, so an API can
  later run as its own Nomad job from the same image. `app.py` refuses unknown names.
- **Docs** (`apidocs.py`): each API has its own OpenAPI schema and Swagger page under its prefix,
  `/api/<name>/<version>/docs` and `/openapi.json` (the version is in the path because the docs describe that
  version; under the prefix, they move with the API if it's split into its own job). `/api/docs` is an HTML index
  of all of them, scta-vector-service's `/api/similarity/v1/docs` included. No app-wide schema. A new API
  gets an entry in `apidocs.APIS`.
- **Whole works are answered one document at a time** (`web.in_pieces`; `tree.view`, `text.iter_units`, `text.xml` and
  `legacy.tree_nodes` are generators): never collect a work's parsed documents or its whole answer, which can kill the
  instance. Measurements: `docs/api-design.md`, "Whole works".
- **Triplestore down → 503** (`sparql.Unavailable`, handled in `app.py`): unreachable, timed out, 5xx, or 404
  (what Fuseki answers while the nightly build swaps its dataset). 503 with `Retry-After: 120`; never cached.
  A 400 (malformed query) is a bug here and stays a 500.
- **`/health` and `/ready`**: `/health` is liveness (200 while the process is up; Nomad restarts the task if it
  fails). `/ready` is 503 until the texts and the indexes are there; Nomad routes and rolls deploys on it, and a
  deploy's new allocation inherits the old one's data, so it is ready at once (`../scta-nomad/jobs/scta-api.nomad`).
  **When a change makes an existing search, line, interpretation or citations index wrong for the new code, raise `FORMAT`** in
  `search_index.py` / `lines_index.py` / `interpretation_index.py` / `citations_index.py`: an inherited index of another format is then rebuilt, not served.
- Traefik routes the public prefixes to this app and **strips nothing**. Links are built from the request's
  origin (`X-Forwarded-Proto/Host`, or `SCTA_PUBLIC_ORIGIN`).

Going live: `../scta-nomad/deploy/scta-api.md` (checklist; the overall order for scta-api and scta-catalogue; kept out of this public repo).

## Data

- Texts: local clones of the scta-texts repos, `$SCTA_TEXTS_DIR` (default `~/Projects/scta/scta-texts`),
  laid out `<toplevel>/<item>/<file>.xml`, the same layout eXist uses under `/db/apps/scta-data/`. Deployed,
  `SCTA_TEXTS_SYNC=github` fills that folder from GitHub instead (each repo a symlink into `.store/`, swapped in
  one step on update). Repo folders are matched without regard to case (`resolve.repo_dir`): the graph's
  `hasDocument` lower-cases repo names (scta/scta-rdf#52) and Linux file systems don't ignore case.
- Metadata (which file holds a resource's text): SPARQL at `$SCTA_SPARQL_URL` (default
  `https://sparql.scta.info/ds/query`).

Local search: build an index from the local clones (about 45 minutes for everything; give work ids for a few) and
point the app at it: `.venv/bin/python scripts/build_search_index.py /tmp/search.sqlite plaoulcommentary`, then
`SCTA_SEARCH_INDEX=/tmp/search.sqlite`.

Local line index (reads `~/Projects/scta/scta-coordinates`, about 10 minutes for the 143 codices with coordinates,
plus the graph's other codices, pages only, about 2 minutes; `--codex` for a few): `.venv/bin/python -m scta_api.lines_index .scratch/lines.sqlite`, which the app then uses by default (no
`SCTA_LINES_INDEX` needed); compare with eXist's old line data: `.venv/bin/python scripts/check_lines.py .scratch/lines.sqlite`. The mismatch report is the `problem` table
(`sqlite3 .scratch/lines.sqlite "select * from problem"`; the kinds explained in `lines_index.KINDS`).

## Running

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q
.venv/bin/uvicorn scta_api.app:app --reload --port 8010    # then http://localhost:8010/api/docs (index of the APIs' docs)
```

## Container

`Dockerfile`: the app only; the texts are downloaded from GitHub when the container starts (the image sets
`SCTA_TEXTS_SYNC=github`, `SCTA_TEXTS_DIR=/data/texts`; the Nomad job puts the texts in the allocation folder
instead, so a task restart keeps them, and the app serves an existing `.sync.json` folder at once). Build for the cluster (x86_64) and try it locally:

```bash
docker buildx build --platform linux/amd64 --load -t scta-api:dev .
docker run --rm -p 8011:8000 scta-api:dev        # /health shows the texts loading, then ready (~1 min)
```

Pushing: `../scta-nomad/deploy/scta-api.md`.

## Checking the corpus API's /texts

```bash
.venv/bin/python scripts/check_api.py canonical plaoulcommentary            # vs the legacy whole-work output
.venv/bin/python scripts/check_api.py csv lectio1/critical/transcription     # vs the legacy item output
```

With `punctuation=strip`, the new API's text must equal the legacy text unit for unit. That comparison
covers the extraction; the profile's clean-up differences (`&` → `et`, trimming) are normalized.

## Checking the legacy routes against eXist (the oracle)

`scripts/parity.py` fetches the same route from exist.scta.info and compares byte for byte:

```bash
.venv/bin/python scripts/parity.py csv lectio1/critical/transcription      # /csv/<transcriptionid>
.venv/bin/python scripts/parity.py canonical plaoulcommentary              # csv-canonical.xq?eid=
```

`IDENTICAL*` means the only difference is the `tmp:` ids eXist generates for `<p>`s with no `xml:id`
(these can't be reproduced). A real difference can come from the code **or** from the data: the local
clones may not match eXist's copy.

Results on 2026-11-27: 30/30 random items (30 different texts) and 7/7 whole works matched.

## Rules for the legacy port

- Reproduce the XQuery's quirks on purpose (the literal `|` in the character class, XPath's ASCII-only
  `\s`, all descendant `<p>`s including nested ones, empty output when a path guess fails). Each one is
  commented where it happens. Fix them in the new API's profiles, not here.
- lxml is created with `collect_ids=False`, because some texts have duplicate `xml:id`s that eXist tolerates.
