"""Build the search index (search_index.py) into a file, for trying it out locally.

    .venv/bin/python scripts/build_search_index.py OUT.sqlite              # every work in a work group
    .venv/bin/python scripts/build_search_index.py OUT.sqlite plaoulcommentary bible

Texts from $SCTA_TEXTS_DIR (default: the local scta-texts clones, read only), metadata from SPARQL.
One JSON line per work on stdout, the totals at the end. (Deployed, each instance builds its own: search_build.py.)
"""

import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
runpy.run_module("scta_api.search_index", run_name="__main__")
