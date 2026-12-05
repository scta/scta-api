# scta-api

The public APIs of the [Scholastic Commentaries and Texts Archive](https://scta.info) (SCTA), served at
`https://scta.info`. One FastAPI app; each API is its own router.

| API | Path | Guide |
| --- | --- | --- |
| Corpus: texts, structure, search | `/api/corpus/v1` | [docs/corpus-api.md](docs/corpus-api.md) |
| Resource descriptions, and the SCTA URIs themselves | `/api/resource/v1`, `/resource/{id}` | [docs/resource-api.md](docs/resource-api.md) |
| Lines: the manuscripts line by line | `/api/lines/v1` | [docs/lines-api.md](docs/lines-api.md) |
| IIIF Presentation 2 | `/api/iiif/v2` (and the older `/iiif`) | [docs/iiif.md](docs/iiif.md) |
| OAI-PMH, for library aggregators | `/oai` | [docs/oai.md](docs/oai.md) |
| MCP server, for language models | `/mcp` | [docs/mcp.md](docs/mcp.md) |
| The old eXist text routes, unchanged | `/exist/apps/scta-app/...` | [docs/legacy-routes.md](docs/legacy-routes.md) |

The guides are published at [scta.info/docs](https://scta.info/docs/); each API's interactive reference is linked
from [scta.info/api/docs](https://scta.info/api/docs).

The data comes from the SCTA's SPARQL endpoint ([sparql.scta.info](https://sparql.scta.info)), the TEI texts in
[scta-texts](https://github.com/scta-texts), and the line coordinates in
[scta-coordinates](https://github.com/scta/scta-coordinates). The other files in `docs/` are design notes.

## Running it

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q
.venv/bin/uvicorn scta_api.app:app --reload --port 8010    # then http://localhost:8010/api/docs
```

Locally the texts are read from clones of the scta-texts repositories (`SCTA_TEXTS_DIR`); a deployed container
downloads them from GitHub at startup instead (`SCTA_TEXTS_SYNC=github`). More in [CLAUDE.md](CLAUDE.md).
