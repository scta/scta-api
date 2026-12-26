# Legacy text routes (eXist + scta.info)

What exists today, who uses it, and its status here. The goal is that these keep working (as aliases)
while the new API is designed freely; they are not the model for it.

| Old URL | Implemented in | Used by | Here |
| --- | --- | --- | --- |
| `scta.info/csv/<workgroup-or-expression>` | scta-site `lib/csv.rb` | scta-scikit (`scta.info/csv/scta` lists the top-levels) | not yet. JSON *listing*: a work group gives `[{collection, url}]`; an expression gives `[{item, url}]`, each url pointing to the eXist route below |
| `exist…/scta-app/csv/<transcriptionid>` `?quote=&pct=&format=` | `doc/csv.xq` | the URLs in the listing above | **ported** (`legacy.csv`); byte-identical on 30/30 random items |
| `exist…/scta-app/csv/<id>?format=json` | `doc/csv-json.xq` | ? | not yet (JSON output, ordered by totalOrderNumber) |
| `exist…/scta-app/doc/csv-canonical.xq?eid=<toplevel>` | `doc/csv-canonical.xq` | **scta-scikit** `fetch_texts` | **ported** (`legacy.csv_canonical`); only works for top-level ids (the XQuery's path logic breaks below that) |
| `exist…/scta-app/csv-pct.xq`, `csv-pct-noquote.xq`, `csv-pct-canonical.xq` | top-level `.xq` files | ? | not yet. Punctuation-keeping variants; also strip `¶` and `/`; noquote drops `<del>` |
| `exist…/scta-app/tei-to-json.xq?transcriptionid=<id>` | `tei-to-json.xq` | **LombardPress Reader, lbp-components** (`NodeContext`) | **ported** (`legacy.tei_to_json`, 2026-11-28); byte-identical on 48/49 sampled items incl. a 16 MB whole work. Not reproduced: eXist writing some text nodes as `unknown` in a few documents (rule not derivable from the TEI). New clients: the `tree` view, `/api/corpus/v1/views/tree/{id}` |
| `exist…/scta-app/document/<transcriptionid>` | `doc/constructor.xq` | every transcription's `hasXML` (1.4 million links, followed by crawlers), **lbp-print-api, lbp-to-typst** | **ported** (`legacy.document`, 2026-12-26); the same XML up to white space on 34/34 ids. A fragment comes inside a TEI `<body>`, which the print stylesheets read; `/api/corpus/v1/texts/{id}?format=xml` gives a bare `<p>` |
| `exist…/scta-app/word-line-lookup.xq?tid=<transcription IRI>` | `word-line-lookup.xq` | LombardPress (word ↔ line positions) | not ported; replaced by the lines API, `/api/lines/v1` (`docs/lines-redesign.md`) |
| `exist…/scta-app/folio-lines-xml.xq?surface_id=<surface IRI>` | `folio-lines-xml.xq` | LombardPress (a page's text line by line) | not ported; replaced by the lines API, `/api/lines/v1` |

`exist…` = `https://exist.scta.info/exist/apps/scta-app`.

Output of the two CSV routes: one line per `<p>`: `<p xml:id>,<text>, <toplevel>\n`. It isn't
real CSV (no quoting; it works only because punctuation is stripped by default). A `<p>` with no
`xml:id` gets `tmp:<toplevel>:<generated id>`; eXist's generated ids can't be reproduced, so here they are
`tmp:<toplevel>:<n>`.

Before any Traefik switch, check the access logs for which of these are actually called.

## Found while porting

- `csv-canonical.xq?eid=wodehamordinatio` and `?eid=romet` return **nothing** on exist.scta.info
  (and here, since this is a faithful port). If scta-scikit's corpus build depends on that route, those
  works are missing from its corpus. Find out why (most likely the SPARQL `level`/`title` pattern or the
  path guessing) and handle it properly in the new API.
