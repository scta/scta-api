"""Settings, read from the environment."""

import os
from pathlib import Path

# Local clones of the scta-texts repos: <TEXTS_DIR>/<toplevel>/<item>/<file>.xml
TEXTS_DIR = Path(os.environ.get("SCTA_TEXTS_DIR", Path.home() / "Projects/scta/scta-texts"))

SPARQL_URL = os.environ.get("SCTA_SPARQL_URL", "https://sparql.scta.info/ds/query")

# The deployed eXist app, used only by the parity checks.
EXIST_BASE = os.environ.get("SCTA_EXIST_BASE", "https://exist.scta.info/exist/apps/scta-app")

# Origin for links in responses ("https://scta.info"). Unset: taken from the request and the
# X-Forwarded-Proto/Host headers Traefik sends.
PUBLIC_ORIGIN = os.environ.get("SCTA_PUBLIC_ORIGIN")

# Which APIs (routers) this deployment serves, comma-separated. Default: all.
APIS = [a.strip() for a in os.environ.get("SCTA_APIS", "corpus,legacy,oai,resource,iiif,lines,interpretation,citations,mcp").split(",") if a.strip()]

# Where the texts come from. Unset (local development): the clones already in TEXTS_DIR, never touched.
# "github" (deployment): TEXTS_DIR is filled from the scta-texts org on GitHub at startup and updated daily at
# TEXTS_SYNC_AT (HH:MM in CACHE_TZ) with the repos pushed since (texts_sync.py). GITHUB_TOKEN is optional.
TEXTS_SYNC = os.environ.get("SCTA_TEXTS_SYNC", "").strip().lower()
TEXTS_SYNC_AT = os.environ.get("SCTA_TEXTS_SYNC_AT", "04:00")
TEXTS_SYNC_WORKERS = int(os.environ.get("SCTA_TEXTS_SYNC_WORKERS", "8"))
GITHUB_TOKEN = os.environ.get("SCTA_GITHUB_TOKEN")

# The SPARQL result cache (cache.py): emptied once a day at CACHE_RESET (HH:MM) in CACHE_TZ, after the nightly
# scta-rdf build (starts 02:30 America/New_York), and refilled by requests. At most CACHE_SIZE queries.
CACHE_RESET = os.environ.get("SCTA_CACHE_RESET", "05:00")
CACHE_TZ = os.environ.get("SCTA_CACHE_TZ", "America/New_York")
CACHE_SIZE = int(os.environ.get("SCTA_CACHE_SIZE", "4096"))

# The HTML client (scta-catalogue) that renders catalogue pages for /resource/{id} when a browser asks for
# text/html. Unset: a minimal built-in page.
HTML_ORIGIN = os.environ.get("SCTA_HTML_ORIGIN")

# The search index (search_index.py), a SQLite file. With the texts sync on (deployment) each instance builds it
# itself (search_build.py), by default next to the texts folder; locally, build one with
# scripts/build_search_index.py and set SCTA_SEARCH_INDEX. Unset and not built: /api/corpus/v1/search answers 503.
SEARCH_INDEX = os.environ.get("SCTA_SEARCH_INDEX") or (str(TEXTS_DIR.parent / "search.sqlite") if TEXTS_SYNC == "github"
                                                        else None)
SEARCH_BUILD_AT = os.environ.get("SCTA_SEARCH_BUILD_AT", "05:15")  # daily, in CACHE_TZ, plus 0-29 min per instance

# The CollateX server MCP compare_witnesses sends a paragraph's witnesses to (POST, JSON in and out; collate.py).
# The public demo by default; a CollateX of our own would go here.
COLLATEX_URL = os.environ.get("SCTA_COLLATEX_URL", "https://collatex.net/demo/collate")

# The similarity API (scta-vector-service), which the MCP tools in mcp_services.py call over HTTP. Locally, e.g.
# http://localhost:8040/api/similarity/v1.
SIMILARITY_URL = os.environ.get("SCTA_SIMILARITY_URL", "https://scta.info/api/similarity/v1").rstrip("/")

# The line coordinates (docs/lines-redesign.md): the cleaned PAGE XML repos, "org/repo", comma-separated (a later
# split into a few repos is a configuration change). Each is read from COORDINATES_DIR/<repo>: locally the clone
# next to the others (~/Projects/scta/scta-coordinates); with the texts sync on (deployment) downloaded from GitHub
# into a folder next to the texts, before each line index build (lines_build.py).
COORDINATES_REPOS = [r.strip() for r in os.environ.get("SCTA_COORDINATES_REPOS", "scta/scta-coordinates").split(",")
                     if r.strip()]
COORDINATES_DIR = Path(os.environ.get("SCTA_COORDINATES_DIR") or (TEXTS_DIR.parent / "coordinates" if TEXTS_SYNC == "github"
                                                                  else Path.home() / "Projects/scta"))

# The line index (lines_index.py), a SQLite file, built like the search index: by each instance when the texts sync
# is on, daily at LINES_BUILD_AT (plus 0-29 min per instance). Locally: build one with
# `python -m scta_api.lines_index .scratch/lines.sqlite`, which is used when SCTA_LINES_INDEX is unset (.scratch/ is
# gitignored); otherwise the lines API answers 503.
_LOCAL_LINES = Path(__file__).resolve().parents[2] / ".scratch" / "lines.sqlite"
LINES_INDEX = os.environ.get("SCTA_LINES_INDEX") or (str(TEXTS_DIR.parent / "lines.sqlite") if TEXTS_SYNC == "github"
                                                      else str(_LOCAL_LINES) if _LOCAL_LINES.is_file() else None)
LINES_BUILD_AT = os.environ.get("SCTA_LINES_BUILD_AT", "05:45")

# The interpretation index (interpretation_index.py, interpretation_build.py), a SQLite file built from the
# interpretation.json files in TEXTS_DIR: at startup, and with the texts sync on, daily at INTERPRETATION_BUILD_AT
# (after the 04:00 sync). Seconds. Deployed: next to the texts; locally: .scratch/interpretations.sqlite, built from
# the clones at startup (rebuild while the app runs: `python -m scta_api.interpretation_index <that path>`).
INTERPRETATION_INDEX = os.environ.get("SCTA_INTERPRETATION_INDEX") or str(
    TEXTS_DIR.parent / "interpretations.sqlite" if TEXTS_SYNC == "github"
    else Path(__file__).resolve().parents[2] / ".scratch" / "interpretations.sqlite")
INTERPRETATION_BUILD_AT = os.environ.get("SCTA_INTERPRETATION_BUILD_AT", "04:45")

# The citations index (citations_index.py, citations_build.py), a SQLite file copied from the triplestore (every
# <quote>/<ref> with a source, and its word range): at startup if there is none, and daily at CITATIONS_BUILD_AT
# (after the nightly build is loaded). About seven minutes of SPARQL. Deployed: next to the texts; locally:
# .scratch/citations.sqlite (build by hand: `python -m scta_api.citations_index .scratch/citations.sqlite`).
CITATIONS_INDEX = os.environ.get("SCTA_CITATIONS_INDEX") or str(
    TEXTS_DIR.parent / "citations.sqlite" if TEXTS_SYNC == "github"
    else Path(__file__).resolve().parents[2] / ".scratch" / "citations.sqlite")
CITATIONS_BUILD_AT = os.environ.get("SCTA_CITATIONS_BUILD_AT", "05:30")
