"""Settings, read from the environment."""

import os
from pathlib import Path

# Local clones of the scta-texts repos: <TEXTS_DIR>/<toplevel>/<item>/<file>.xml
TEXTS_DIR = Path(os.environ.get("SCTA_TEXTS_DIR", Path.home() / "Projects/scta/scta-texts"))

SPARQL_URL = os.environ.get("SCTA_SPARQL_URL", "https://sparql.scta.info/ds/query")

# The deployed eXist app, used only by the parity checks.
EXIST_BASE = os.environ.get("SCTA_EXIST_BASE", "https://exist.scta.info/exist/apps/scta-app")

# Base URL for links in responses. Unset: built from the request, honoring the X-Forwarded-Proto/Host/
# Prefix headers that Traefik sets (its stripprefix middleware sends the stripped /api/text/v1 as
# X-Forwarded-Prefix).
PUBLIC_BASE = os.environ.get("SCTA_PUBLIC_BASE")
