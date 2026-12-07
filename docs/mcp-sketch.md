# Sketch: a public MCP service in scta-api

Status: **sketch for discussion.** (2026-12-03) Built (`src/scta_api/mcp.py`, tests in `tests/test_mcp.py`): `get_text`,
`get_structure`, `search_texts`, `describe_resource`, `locate_seg`. User docs: `docs/mcp.md`. Not yet routed by Traefik, so not public.

`find_resource` is **on hold** (2026-12-03). The sandbox tool it came from searched canon and civil law canons by
incipit, so the name doesn't fit, and the need may be better met as a mode of `search_texts` than as its own tool.
To be rethought later; the mentions of it below are from the first sketch.

## The idea in one picture

```
 Claude / ChatGPT / Cursor (the "host")
        │  the model emits: call search_texts {query: "..."}
        ▼
 POST https://scta.info/mcp        JSON-RPC 2.0: {"method":"tools/call", ...}
        │
        ▼
 scta-api (same process, same image, same Nomad job)
   routers/corpus.py ──┐
   routers/resource.py ├──▶ search.py, text.py, nav.py, resource.py, resolve.py   (the shared core)
   mcp.py  ────────────┘
```

`mcp.py` is one more face over the core, like each router. It does **not** call `/api/corpus/v1/...`
over HTTP: it calls `search.search(...)`, `text.units(...)` and the rest directly, the way
the interpretation router and its MCP tools both call `interpretation_index.py`.

## Candidate tools

A small, curated set (5–6). Each answers a question a researcher would ask, not one tool per route.
The left column is what the model sees; the right is what the function does inside.

| Tool (what the model sees) | Inside | Related sandbox experiment |
| --- | --- | --- |
| `find_resource(reference)`: "Find SCTA ids for a human reference like 'Aquinas, Sentences I d.17 q.1' or 'Plaoul on the Sentences, book 1'." | Question-title search (`search.search(..., target="questions")`), plus author/work matching. Returns a short ranked list: id, title, author, type. | `identifyReference.js`, the `scta-id-lookup` skill |
| `search_texts(query, author?, work?, within?, limit=10)`: "Full-text search of the Latin texts. Words are normalized (v=u, ae=e)." | `search.search(db, q, filters, limit=..., context=10)`. Returns hits as `pid@start-end`, title, author, and a snippet, **not** the facets and full paragraphs. | `findTextCandidates.js` (n-gram version) |
| `get_text(id, offset=0, max_paragraphs=20)`: "The Latin text of any SCTA resource, paragraph by paragraph, each with its id." | `resolve(id)` → `text.units(res, opts)`. Paginates: "paragraphs 1–20 of 143; call again with offset=20". | `textLookup.js` |
| `get_structure(id)`: "Where a resource sits: its parent, its parts (with titles), its manifestations." | `nav.node`, `nav.parent`, `nav.children`, `nav.versions`. Returns an indented outline as text, not JSON. | — |
| `describe_resource(id)`: "Basic facts: title, type, author, date, what it is part of, links." | `resource.jsonld(id, concise=True)`, flattened to the dozen most useful fields. | — |
| `locate_seg(id, substring)`: "The segment id of any substring of a paragraph (a quotation, a term, a sentence)." Paragraph ids only: a segment is a paragraph id + `@` + a word range, a concept the SCTA has only at the paragraph level, so other ids are refused. | `text.units` + the word rule. Returns `pid@start-end` and the surrounding words; if the words aren't there exactly, the closest passage (at least 80% similar). | `textRangeIdentify.js` |

Later candidates, once the core supports them:

- `compare_witnesses(id)`: the same paragraph in every manifestation (`collateText.js`). Decided so far:
  - **Punctuation is always stripped, inside the tool; it is not a parameter.** The witnesses' punctuation is
    mostly modern (transcribers', editors') and differs between them, so comparing it reports differences
    that aren't variants. The tool calls `text.units(res, TextOptions(punctuation=False))` for each witness,
    the core option the REST API exposes as `punctuation=strip` (`collateText.js` did the same with `textClean()`).
  - **Positions by the word rule.** The stripped text is counted by the SCTA word rule, like search hits and
    `locate_seg`, so a variant at `l1-eipdlt@12-14` names the same words in every tool's output.
  - **It returns the collation, not the texts.** The tool compares; the model gets only the places where the
    witnesses differ, each with its word range, not every witness's full text to compare itself:
    ```
    [l1-eipdlt] base: critical (canonical). 3 witnesses compared.
      @12-14  critical: "humano iudicio"   reims: "iudicio humano"   vat: "humano iudicio"
      @31     critical: "supernaturale"    reims: "naturale"
    ```
  - Open: how to collate (word-level diff against the canonical text as base, as `collateText.js` did with
    ngram-diff, or a proper multi-witness alignment), and whether it takes a paragraph only or also a
    larger unit (paged, like `get_text`).
- `get_line_image(surface, line)`: a IIIF crop of one manuscript line (`getSurfaceLineUrl.js`). MCP can return
  an image as content, so the model would actually *see* the line.
- `get_interpretation(id)`: built (`mcp_services.py`), with `search_interpretations` and the similarity tools
  `find_similar` and `find_text_reuse`: one connector for every SCTA service. The interpretation index is in this
  app (`interpretation_index.py`, folded in from scta-interpretation 2026-12-07), so those two call it in process;
  scta-vector-service keeps its own data and deployment, so the similarity tools call its REST API.

### Why these and not the REST shapes

- **Output for a reader with a small budget.** `/texts/plaoulcommentary` is the whole work. A tool that returns
  it fills the model's context and fails. Every tool paginates or trims, and says how to get more.
- **Text over JSON-LD.** Models read `Plaoul, Sentences I, d.17 q.1 (pp-l1q17), part of plaoulcommentary`
  better than a JSON-LD graph. JSON goes in `structuredContent` (below) for clients that want it.
- **Ids are the thread.** Every result carries SCTA ids, so the model can chain:
  `find_resource` → `get_structure` → `get_text` → `locate_seg`.
- **The description is the interface.** The docstring is all the model knows about when to use a tool.
  Write it like help text for a smart reader who has never heard of the SCTA.

## What the code would look like (roughly)

Using the same SDK as scta-interpretation (`mcp>=2`). Names are illustrative; check the SDK's docs for the
exact mounting calls.

```python
# src/scta_api/mcp.py
from mcp.server.mcpserver import MCPServer
from . import nav, search, text
from .resolve import NotFound, resolve

mcp = MCPServer("scta", instructions=(
    "The Scholastic Commentaries and Texts Archive: medieval Latin texts, mostly commentaries on "
    "Peter Lombard's Sentences. Every resource has an SCTA id; find one with find_resource, then "
    "read with get_text or get_structure."))


@mcp.tool()
def get_text(id: str, offset: int = 0, max_paragraphs: int = 20) -> str:
    """The Latin text of an SCTA resource (a work, question, or paragraph), paragraph by paragraph.

    id: an SCTA id, e.g. "pp-l1q17" or "plaoulcommentary".
    Long texts come in pages; the answer says how to ask for the next one.
    """
    try:
        units = text.units(resolve(id), text.TextOptions()).units
    except NotFound:
        return f"No SCTA resource with id {id}. Try find_resource."
    page = units[offset:offset + max_paragraphs]
    out = [f"[{u.id}] {u.text}" for u in page]
    if offset + max_paragraphs < len(units):
        out.append(f"(paragraphs {offset+1}–{offset+len(page)} of {len(units)}; "
                   f"call get_text with offset={offset+max_paragraphs} for more)")
    return "\n\n".join(out)

# ... search_texts, get_structure, describe_resource, find_resource, locate_seg ...
```

```python
# src/scta_api/app.py: mount it like a router (stateless, so any instance can answer any request)
app.mount("/mcp", mcp.streamable_http_app(stateless=True))
```

From the signature and docstring, the SDK generates what `tools/list` sends to the client:

```json
{"name": "get_text",
 "description": "The Latin text of an SCTA resource (a work, question, or paragraph), ...",
 "inputSchema": {"type": "object",
                 "properties": {"id": {"type": "string"},
                                "offset": {"type": "integer", "default": 0},
                                "max_paragraphs": {"type": "integer", "default": 20}},
                 "required": ["id"]}}
```

## One conversation, traced over the wire

A user has added `https://scta.info/mcp` as a connector and asks:
*"What does Plaoul say about whether charity can increase?"*

1. **Connect** (once, when the conversation starts). The host POSTs `initialize`, then `tools/list`, and gives
   the model the six tool descriptions.
2. **The model calls a tool.** It outputs a tool call; the host turns it into:
   ```
   POST /mcp
   {"jsonrpc":"2.0","id":3,"method":"tools/call",
    "params":{"name":"find_resource","arguments":{"reference":"Plaoul, Sentences I, charity increase"}}}
   ```
3. **scta-api answers** (a plain JSON body; no streaming needed):
   ```json
   {"jsonrpc":"2.0","id":3,"result":{
     "content":[{"type":"text","text":"1. pp-l1q17 — Plaoul, Sentences I, q.17: Utrum caritas possit augeri ..."}],
     "structuredContent":{"results":[{"id":"pp-l1q17","title":"...","author":"peter-plaoul"}]}}}
   ```
4. **The host puts the `text` into the model's context.** The model reads it and calls `get_text {id: "pp-l1q17"}`,
   maybe `locate_seg` for a passage it wants to cite, then answers the user with ids and quotes.

Every step is a POST to the same `/mcp` URL; the method name is in the body. That's what "not RESTful" means.

## Decisions to make before building

- **Tool list.** Which of the six, and the exact descriptions. This is the real design work.
- **Limits.** Rate limiting per client IP at Traefik; a cap on characters per tool result.
- **`SCTA_APIS`.** Add `mcp` as a name, so it can be turned off or split into its own job like the other APIs.
- **Docs.** A page in `/api/docs` with the connector URL and the tool list.
