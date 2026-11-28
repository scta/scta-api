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
APIS = [a.strip() for a in os.environ.get("SCTA_APIS", "corpus,legacy,oai,resource,iiif").split(",") if a.strip()]

# The HTML client (scta-catalogue) that renders catalogue pages for /resource/{id} when a browser asks for
# text/html. Unset: a minimal built-in page.
HTML_ORIGIN = os.environ.get("SCTA_HTML_ORIGIN")
