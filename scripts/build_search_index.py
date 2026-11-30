"""Build the search index (search_index.py) into a file, for trying it out locally.

    .venv/bin/python scripts/build_search_index.py OUT.sqlite              # every work in a work group
    .venv/bin/python scripts/build_search_index.py OUT.sqlite plaoulcommentary bible

Texts from $SCTA_TEXTS_DIR (default: the local scta-texts clones, read only), metadata from SPARQL.
One JSON line per work on stdout, the totals at the end.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from scta_api import search_index  # noqa: E402

if __name__ == "__main__":
    out, works = Path(sys.argv[1]), sys.argv[2:] or None
    summary = search_index.build(out, works, log=lambda r: print(json.dumps(r), flush=True))
    print(json.dumps({"summary": summary}), flush=True)
