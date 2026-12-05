# Deploying scta-api: checklist

What remains before (and after) scta-api goes live. Written 2026-11-28; tick items as they are done.
The catalogue's own steps are in `../scta-catalogue/DEPLOYMENT.md`; the two meet at `/resource/{id}`, which
scta-api answers and, for browsers, proxies to the catalogue. Decisions and reasons: `../REDESIGN.md`.

## Where things stand (2026-12-05)

Local git, no remote; 170 tests pass; live on scta.info at the new `/api/*` paths since 2026-11-28 (Nomad `scta-api`,
image `1da969c` since 2026-12-05 08:46, job version 11: the line index has every codex of the graph, pages without
line coordinates as images alone; image `0f69dee` from 2026-12-04 13:12, job version 9: the lines API `/api/lines/v1`, the IIIF annotation lists and
Search 1.0 from the line index, MCP `get_line_image`; `/mcp` since 2026-12-03; image `067e05a` from 2026-11-29 22:24: the corpus search `/api/corpus/v1/search`, each instance building its own
index, and the word rule in `/texts`; per-API docs and 503 when the triplestore is unavailable since `16ced9c`;
texts kept across restarts since `df55d95`; gzip since `d0f0220`).

| API | Path | Status |
| --- | --- | --- |
| Corpus | `/api/corpus/v1/texts`, `/nav` | Works for any SCTA id; text equals the legacy output unit for unit; `?resource=` alternative |
| Legacy CSV | `/exist/apps/scta-app/...` | Byte-identical to eXist (30/30 items, 7/7 whole works) |
| OAI-PMH | `/oai` | 384/384 records identical to scta.info; protocol bugs fixed; datestamps fixed at 2001-12-14 |
| Resource | `/api/resource/v1/resources`, `/incoming`; `/resource/{id}` | Four RDF formats; linked resources carry title, order, author; `?view=concise`; content negotiation, no redirect; HTML proxied to the catalogue. Contract: `docs/resource-api.md` |
| Corpus search | `/api/corpus/v1/search` | Canonical paragraphs (794,287 on 2026-11-29) or question titles (`target=questions`); filters, facets, word ranges. Each instance builds its own index (~1 GB, about 9 minutes) at startup and daily after 05:15. Design: `docs/search.md` |
| IIIF Presentation 2 | `/api/iiif/v2/...`, `/iiif/...` alias | Identical to scta.info on 18 sample and 47 random routes, three bugs fixed |
| Lines | `/api/lines/v1` | Codices by page and line from the line index (all 198 codices of the graph on 2026-12-05, 143 with line coordinates; the others' pages as images only): surfaces, lines, line images, zones of a paragraph or word range, line search, the mismatch report. Each instance builds its own index nightly. Design: `docs/lines-redesign.md` |
| IIIF lists and search | `/api/iiif/v2/codex/{codex}/list/{lines,page}/{page}`, `.../search` | From the line index; Search API 1.0. Only under `/api/iiif/v2` (`docs/iiif.md`) |

## 1. Before going live

- [ ] **Remote.** A GitHub repo (`../ISSUES.md` #1). scta-docs imports this repo's docs once it has one.
- [ ] **Container image** (`Dockerfile`, 2026-11-28). The app only: no texts or data baked in, so a new image is
  needed only for a code change. Python 3.13 slim, runs as an ordinary user (uid 1000), one uvicorn worker on port
  8000, `--proxy-headers`, no `--root-path` (Traefik strips nothing). The image sets `SCTA_TEXTS_SYNC=github` and
  `SCTA_TEXTS_DIR=/data/texts`; the Nomad job moves the texts to the allocation folder
  (`SCTA_TEXTS_DIR=${NOMAD_ALLOC_DIR}/data/texts`, `ephemeral_disk` 2500 MB, about 1.3 GB used), so they are
  downloaded in full only when an instance is first placed. A task restart keeps them: the restarted task serves
  them at once and its startup sync updates only what changed (checked 2026-11-29: ready at once, sync 4 s).
  - [x] Built for linux/amd64 and run locally (2026-11-28, under emulation on a Mac): first sync in 34–48 s;
    `/texts` answers 503 until then, the resource API 200 at once; `/texts` for `lectio1`, `plaoulcommentary` and a
    `Gi9qrR` item (lower-cased in the graph), the legacy CSV and the IIIF collection identical to a local server;
    links follow `X-Forwarded-Proto/Host`; the sync's start and result are in the container log.
  - [x] Pushed 2026-11-28: `docker.io/jeffreycwitt/scta-api:16ced9c` and `:latest` (linux/amd64; docs per API at
    `/api/<name>/<version>/docs` with `/api/docs` an index, 503 + Retry-After when the triplestore is unavailable.
    Earlier `df55d95`: texts from an earlier run served at once. `d0f0220`: gzip responses.
    Tree view vs eXist's tei-to-json.xq after it: lectio1 0.20 s vs 0.28 s, plaoulcommentary 1.1-1.4 s vs 3.1-3.8 s;
    earlier `54d1a31` the `tree` view and legacy `tei-to-json.xq`, `d666d66` docs at `/api/docs`, `3caf0d1` first push). Push again after
    code changes. Push to Docker Hub, like scta-interpretation (`docker.io/jeffreycwitt/scta-api`), tagged with the commit and
    `latest`; the Nomad job deploys a tag:
    ```bash
    TAG=$(git rev-parse --short HEAD)
    docker buildx build --platform linux/amd64 -t docker.io/jeffreycwitt/scta-api:$TAG -t docker.io/jeffreycwitt/scta-api:latest --push .
    ```
- [x] **Texts for the container** (2026-11-28; `src/scta_api/texts_sync.py`). With `SCTA_TEXTS_SYNC=github` the
  container downloads every scta-texts repo from GitHub at startup (archive downloads, no git, no token, no host
  volume), then daily at 04:00 New York time only the repos pushed since. Text routes answer 503 until the first
  sync finishes; the SPARQL routes work at once. State: `/health` → `texts`. Full first sync timed (below). Where the texts live and the
  one-worker rule: see the container image item.
  - [x] Time a full first sync (2026-11-28, from a home connection): 288 repos, 287 downloaded in 42 s, 1.1 GB on
    disk (211,000 XML files), 200 MB peak memory; a night with nothing changed: 0.2 s. One repo, `boninimetaph`,
    has no commits and is noted as empty. 40 random repos compared with the local clones: identical apart from
    `.DS_Store`, empty folders git doesn't track, and uncommitted local edits. The cluster's connection may be
    slower; even ten times slower is a few minutes.
  - [x] Repo names in any case (2026-11-28): the graph's `hasDocument` lower-cases them (`gi9qrr` for `Gi9qrR`,
    57 repos; scta/scta-rdf#52), which works on macOS but not on Linux. `resolve.repo_dir` matches folders
    without regard to case. Stale repos with no EDF: scta-texts/.github#20 (housekeeping, not blocking).
- [x] **Stale data after the nightly build** (2026-11-28). The SPARQL cache (`src/scta_api/cache.py`) is keyed by a
  build label and starts over empty when it changes; it refills from requests. The label is the clock for now:
  daily at 05:00 America/New_York (`SCTA_CACHE_RESET`, `SCTA_CACHE_TZ`), after the 02:30 build. All instances
  read the same clock, so they switch together. A build rerun during the day shows at the next 05:00 (or
  restart the job). State: `/health` → `cache`.
- [ ] **Build marker** (later, a scta-rdf change): the build writes a "build completed" triple as its last step;
  `cache.build_label()` reads it instead of the clock, so the cache starts over exactly when a build finishes.
  Also the basis for ETags. Full fix for mixed data *during* a build: scta-rdf builds into a fresh TDB and
  switches Fuseki to it in one step.
- [x] **Nomad job** `../scta-nomad/jobs/scta-api.nomad` (written and deployed 2026-11-28; symlinked here as `scta-api.nomad`,
  gitignored). Two instances spread over the nodes, podman, image `jeffreycwitt/scta-api:${image_tag}`, no volumes.
  Memory 512 MB reserved, 1 GB hard cap (measured: ~500 MB after a whole-work text, 555 MB peak with three at
  once). Health check on `/health`, which answers while the texts load. SPARQL goes to the public endpoint (no
  internal Fuseki address used); `SCTA_HTML_ORIGIN` comes with the `/resource/{id}` switch. `nomad job validate`
  passes and `nomad job plan` places both instances.
  - [x] Deployed 2026-11-28 13:53 (job version 0, image `d666d66`): one instance on facresearch09, one on 08
    (08 had ~800 MB unreserved; now ~285 MB). Texts downloaded in 67 s and 76 s, 287 repos, none failed.
    Redeploy: `cd ../scta-nomad && scripts/deploy.sh scta-api -var image_tag=<tag>`; stop: `nomad job stop scta-api`
    (the three paths then fall back to sctasite, which answers any unknown path with an empty 200).
    Logs: `nomad alloc logs -task server <alloc>` (podman sends everything to stdout; stderr lines are marked
    `stderr F`, so `-stderr` shows nothing).
  - [x] Checked 2026-11-28 on scta.info: resource API (path and `?resource=`), `/texts` and `/nav` for `lectio1`, a
    `Gi9qrR` item (lower-cased in the graph: the case fix works on Linux), the IIIF collection (links
    `https://scta.info/api/iiif/v2/...`), `/api/docs`, `/api/openapi.json`; `/resource/{id}` still sctasite. Was: `https://scta.info/api/resource/v1/resources/lectio1`, `/api/corpus/v1/texts/lectio1` (503 for about
    a minute after a start, then 200), `/api/iiif/v2/scta/collection`; `nomad alloc logs` shows `texts sync: done`.
- [x] **Traefik rules** (in the job, 2026-11-28): one router for `/api/corpus/v1`, `/api/resource/v1`,
  `/api/iiif/v2` (each API's docs under its own prefix, `<prefix>/docs`, since 2026-11-29) and `/api/docs` (the index
  of the docs; FastAPI's default `/docs` belongs to scta-docs on scta.info; `/api/openapi.json` dropped 2026-11-29) on `scta.info`, priority 100 over `sctasite`, nothing stripped. Each
  later switch adds its path to the rule.

## 2. Switch over, lowest risk first

Each existing route is switched only after its checks. Before each switch, rerun the parity scripts against
production (`scripts/parity.py`, `scripts/oai_parity.py`, `scripts/iiif_parity.py`).

- [x] **New paths** (nothing existing changes): `/api/resource/v1`, `/api/corpus/v1`, `/api/iiif/v2`, `/api/docs`
  (live 2026-11-28).
- [x] **`/mcp`**, the MCP server. **Live since 2026-12-03** (image `c1bfe06`, job version 7; `8bf9be1` the same evening: segment ids
  `<pid>@<start>-<end>` in `/texts` and `get_text`, full SCTA URIs in every tool) (`src/scta_api/mcp.py`, `docs/mcp.md`, `docs/mcp-sketch.md`; a new path, nothing existing
  changes). The path is `/mcp`, unversioned (decided 2026-12-03): `/api` stays for the REST APIs, and MCP
  negotiates its protocol version in `initialize`, so the URL carries none.
  - [x] Merge the `mcp` branch (`c1bfe06`); build and push a new image (the `mcp` package comes from `pyproject.toml`).
  - [x] Job: add `mcp` to `SCTA_APIS` (the job sets the list explicitly, so the app's new default doesn't apply).
  - [x] Job: add `` || Path(`/mcp`) `` to the `scta-api-https` Traefik rule (otherwise `/mcp` goes to sctasite).
  - [x] Check on scta.info: `tools/list` and a `tools/call` of `get_text` for `lectio1`
    (`curl -s https://scta.info/mcp -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream'
    -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_text","arguments":{"id":"lectio1"}}}'`), then add `https://scta.info/mcp` as a connector in Claude and ask it to read a text.
    No host setting to change: the SDK's DNS-rebinding check is off (`host="0.0.0.0"`), so `Host: scta.info` passes.
    Checked 2026-12-03 with curl: every tool on both instances, question-title search included (its first run on
    real data). Right after a deploy the tools say the texts are loading (about a minute) and search is unavailable
    until the index is built (about 10 minutes). Added as a Claude connector the same day: search (question titles), get_text,
    locate_seg and get_structure called by the model and answered correctly.
  - [ ] Optional: allow `POST` in CORS (`app.py`; now GET only), for browser-based MCP clients. Server-side hosts
    (Claude, IDEs) don't need it.
  - [x] User docs: `docs/mcp.md`, imported by scta-docs as `scta.info/docs/mcp/` (2026-12-03). Not in `/api/docs`,
    which lists only Swagger pages. A test fails if a tool is missing from its table.
  - [x] Once live: drop the "Status: built, not yet public" line from `docs/mcp.md`, then release scta-docs
    (`scripts/release.sh`) so the page goes out.
- [ ] **`/resource/{id}`** (together with the catalogue: its checklist's section 2 comes first). **Trial since
  2026-11-28**: routed to scta-api by the scta-catalogue job; scta-api proxies HTML to the catalogue at
  `SCTA_HTML_ORIGIN=https://scta.info/_catalogue` (the catalogue job's `cat-internal` route, cluster addresses
  only, balanced over the healthy instances; until 2026-11-29 a Consul template, which restarted scta-api
  whenever the catalogue moved) (see
  `../scta-catalogue/DEPLOYMENT.md`); `nomad job stop scta-catalogue` ends it.
  - [ ] Access logs: any use of RDF/JSON (`application/json` on `/resource/` got the Talis format)?
- [ ] **`/oai`**
  - [ ] Run an OAI-PMH validator.
- [ ] **`/iiif/...` alias**: pattern rules, not the whole prefix (the 70 static 2016 manifests stay on scta-site;
  `docs/iiif.md`).
  - [ ] Access logs: which `/iiif/` paths are really hit.
  - [ ] Caching or rate limits first: manifests are up to ~650 KB from several SPARQL queries, and scrapers hit them.
- [ ] **Legacy CSV on `exist.scta.info`**
  - [ ] Access logs: which variants (`csv`, `csv-pct*`, `csv-canonical`, `format=json`) are used.

## 3. After launch (not blocking)

- [ ] Consider keeping scta-api off facresearch08 (nearly fully reserved; one instance landed there):
  `../scta-nomad/ISSUES.md` #12 has the constraint line.

- [ ] What the catalogue asks of the API (`../scta-catalogue/NOTES-for-scta-api.md`): an author's top-level
  works, property labels, a route for the catalogue's assets through the proxy.
- [ ] Data fixes in the graph (scta-rdf build, not this app):
  - [ ] Describe vocabulary terms (`sctar:expression`, `structureItem`, `codexTypeManuscript`, …) with a `dc:title`.
  - [ ] `l1-cpspfs`: `sctap:previous` is the bare namespace.
  - [ ] `reims/1r/item1`: empty `dc:title`.
  - [ ] Manifest URLs pointing to `localhost:3030`.
  - [ ] eXist returns nothing for `wodehamordinatio` and `romet`.
- [ ] DTS at `/api/dts/v1`; `/search` in the corpus API.
- [x] Replace eXist's IIIF annotation lists and search-within (2026-12-04, from the line index; in scta-api's
  manifests; scta-site's follow when the `/iiif` alias is switched).
- [x] `tree` view (`/api/corpus/v1/views/tree/{id}`) and the legacy `tei-to-json.xq` (2026-11-28; contract in
  `docs/api-design.md`, "/views"). Then move the Reader and lbp-components to the view.
- [ ] `word-lines` and `lines` views (replacing `word-line-lookup.xq` and `folio-lines-xml.xq`): now the lines API,
  `/api/lines/v1` (`docs/lines-redesign.md`, migration steps 2-5). eXist can't be retired before it.
  - [x] Step 2, the line index (`lines_index.py`, `lines_build.py`; 2026-12-04). Built by each instance with the
    texts sync on. **Deployed 2026-12-04** (image `0f69dee`, job version 9): 142 codices from scta/scta-coordinates.
  - [x] Before deploying it: raise the job's `ephemeral_disk` (was 5000 MB; now 20000 in `scta-api.nomad`, sized for
    every codex). The coordinates (`SCTA_COORDINATES_DIR`, ~2.5 GB with 142 codices, twice while a new copy is
    swapped in, plus the archive) and the line index (1.1 GB, twice during a build) come on top of the texts
    (1.3 GB) and the search index (1 GB, twice during a build): about 11 GB at the peak, 13-15 GB once the remaining
    codices are exported.
  - [x] Step 3, `/api/lines/v1` and MCP `get_line_image` (2026-12-04). **Deployed 2026-12-04** (image `0f69dee`).
  - [x] Before deploying it: `PathPrefix(`/api/lines/v1`)` in the Traefik rule and `lines` in the job's `SCTA_APIS`
    (2026-12-04). The routes answer 503 until the instance's first line index is built (after the texts and the
    coordinates are downloaded).
  - [x] Step 4, the IIIF annotation lists (by line, by page) and Search 1.0 from the line index, under
    `/api/iiif/v2`; the manifests there point to them, not to eXist (`docs/iiif.md`). **Deployed 2026-12-04**
    (image `0f69dee`). scta-site's manifests still point to eXist until the `/iiif` alias is switched.
  - [x] Checked 2026-12-04 on scta.info, both instances: the coordinates downloaded in ~2 min, the index built in
    589 s and 614 s (142 codices, 5,343,679 lines, 4,586,994 matched, the same as a local build); every lines route,
    the IIIF line and page lists and both searches 200 in under 0.16 s; `get_line_image` through `/mcp` returns the
    line's text and image. In Mirador 3 (projectmirador.org/embed) the manifest
    `https://scta.info/api/iiif/v2/ddsliv/cod-d04s02/manifest` shows the line annotations, and its Search panel
    finds `matrimonium` and highlights the hit on the page.
  - [x] Every codex of the graph in the line index (image `1da969c`, job version 11, **deployed 2026-12-05**): the 55
    codices without coordinates get their pages (canvas, image, no lines), and codices with coordinates the pages
    their page files don't cover. Checked on scta.info: both instances served the new index 16 minutes after the
    deploy (texts, coordinates and the build); `/codices` lists 198 (143 with `coordinates: true`);
    `/surfaces/Badius1518/f0` gives its image and `next`; `sorb/2r` still has its 86 lines. lbp-components'
    Codex shows those pages with ImageSurface (Surface2, eXist and SPARQL, deleted).
  - [ ] After deploying: the skills (inspect-transcription-line, flag-transcription-errors, normalize-edition) and
    scta-transcription-review move from the sandbox's `getSurfaceLineUrl` (eXist) to `/api/lines/v1` or `get_line_image`.
  - [ ] The line URIs `scta.info/resource/<codex>/<page>/<n>` dereferenceable (needs a small design first).
- [ ] IIIF Presentation 3 at `/api/iiif/v3`, if viewers need it.

## 4. Retiring scta-site, route by route

Decision (`../REDESIGN.md`, 2026-11-28): old URLs keep working while clients move to the new APIs one at a time;
a route is removed only when the access logs show no real traffic left; scta-site goes with its last route.
For each route: find its callers (`../scta-nomad/scripts/traefik-logs.sh analyze`, own clients first:
LombardPress viewers, scta-scikit, scripts), move them, add deprecation headers (`Deprecation`,
`Link: rel="successor-version"`), check the logs again, then remove.

Inventory (scta-site `app.rb`, 2026-11-28). "Clients" to be filled in from the logs.

| scta-site route | What it is | Replacement | Clients |
| --- | --- | --- | --- |
| `/resource/{id}` and other paths caught by the final catch-all | resource pages and RDF; unknown paths get an empty 200 | scta-api `/resource/{id}` + scta-catalogue (**trial live**); kept for good (identifiers) | |
| `/iiif/...` collections, manifests, ranges, layers | IIIF Presentation 2 | `/api/iiif/v2`; the `/iiif` alias in scta-api is kept for good (pattern rules; the 70 static 2016 manifests stay) | |
| `/iiif/.../list/...`, `.../service/searchwithin` | annotation lists, search within (point to eXist) | open: needs a line index (section 3) | |
| `/iiif/*-context.jsonld` | JSON-LD contexts | served by scta-api | |
| `/oai` (GET, POST) | OAI-PMH | scta-api `/oai` (ready, switch in section 2); kept for good (WorldCat) | |
| `/csv/:id` | JSON listing from `lib/csv.rb`: a work group's collections or an expression's items, with eXist CSV URLs (`docs/legacy-routes.md`) | `/api/corpus/v1/nav` (`?children=items` / `expressions`) | **scta-scikit** (`/csv/scta`) |
| `/api/presentation/1.0/:id` | IIIF Presentation 1 | `/api/iiif/v2`, or drop | |
| `/api/timeline/1.0/:type` | timeline data | none yet; drop unless the logs say otherwise | |
| `/dts/apidoc`, `/dts/collections` | old DTS draft | DTS at `/api/dts/v1` (planned, rebuilt to the current spec) | |
| `/list/:type` | lists of resources by type | resource API / catalogue; check | |
| `/search`, `/searchresults` | text search pages (eXist) | corpus `/search` (planned) | |
| `/sparqlquery` (POST) | SPARQL passthrough | `sparql.scta.info` directly | |
| `/`, `/about`, `/donate`, `/technical-details`, `/stats` | site pages | catalogue landing page (**trial live**), scta-docs | |
| `/community` | community page | scta-docs (`scta.info/community`, already routed there) | |
| `/images/:filename`, `/logo.png` | static images | catalogue `/assets/`, scta-theme | |
| `/old/...` | old resource paths | drop after the logs | |

## Order (both apps)

1. Remotes, images, texts copy, stale-cache fix, Nomad jobs (this app and the catalogue).
2. Live on the new `/api/*` paths only.
3. Switch `/resource/{id}` (scta-api + catalogue).
4. Switch `/oai`, the `/iiif/` alias, the legacy CSV routes, each after its checks.
5. Retire the eXist routes (waits on search and annotation lists).
6. Retire scta-site route by route as clients move (section 4); it goes with its last route.
