# scta-text-service

Delivers SCTA text without eXist. It replaces the text routes of scta-app (exist.scta.info). See
`../REDESIGN.md` for why, and `../CLAUDE.md` for where this fits in the ecosystem.

One core, two public APIs, plus compatibility aliases:

- **core**: `sparql.py` (SPARQL client), `extract.py` (TEI → paragraphs of text).
- **SCTA text API**: SCTA-native: any SCTA id → its text, with format (txt/csv/json/xml) as an option.
  Not built yet; the design is in `docs/api-design.md` and still being discussed.
- **DTS 1.0**: the standard API. Not built yet; the mapping is in `docs/api-design.md`.
- **legacy** (`legacy.py`): the old eXist CSV routes at their old paths, reproduced byte for byte
  (`docs/legacy-routes.md`). Keep them working, but **don't let their design shape the new API**.
  "CSV" is an output format, not the name of an API.

## Data

- Texts: local clones of the scta-texts repos, `$SCTA_TEXTS_DIR` (default `~/Projects/scta/scta-texts`),
  laid out `<toplevel>/<item>/<file>.xml`, the same layout eXist uses under `/db/apps/scta-data/`.
- Metadata (which file holds a resource's text): SPARQL at `$SCTA_SPARQL_URL` (default
  `https://sparql.scta.info/ds/query`).

## Running

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q
.venv/bin/uvicorn scta_text_service.app:app --reload --port 8010
```

## Checking against eXist (the oracle)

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
