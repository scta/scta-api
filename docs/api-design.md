# API design (draft, 2026-11-27)

The service has one core and two public APIs on top of it, plus compatibility aliases:

```
                ┌─ SCTA text API   (SCTA's own model; this document)
 core ──────────┼─ DTS 1.0         (the community standard; see the DTS section below)
 resolve + read └─ legacy aliases  (the old eXist/scta.info CSV URLs; see legacy-routes.md)
```

- **Core:** given an SCTA id, find the TEI file(s) and element(s) that hold its text (SPARQL + the
  local scta-texts clones), and turn TEI into text units (`extract.py`).
- **"CSV" is a format, not an API.** The old routes are called "csv", but what they actually do is deliver
  text. Here CSV is one serialization among several.

## The SCTA text API: philosophy (proposal, to discuss)

DTS is generic: a client that knows nothing about the SCTA walks collections and citation trees. The
SCTA text API is the opposite: **it assumes the SCTA model and makes the common SCTA requests one call.**

1. **Address by SCTA id, at any level.** A work, book, question/item, paragraph, or a specific
   manifestation/transcription. The client never needs to know file names or folder layout.
2. **Canonical by default.** An expression id means its canonical manifestation → canonical
   transcription (what scta-scikit wants). Ask for a manifestation or transcription id to get a specific one.
3. **The unit is the paragraph, with its SCTA id.** Every format serializes the same list of
   (paragraph id, text, + context such as item and top-level), so changing the format never changes the content.
4. **Formats:** `txt`, `csv` (real RFC 4180, with a header row), `json`, and `xml` (the TEI of the
   requested element itself). Chosen by `?format=` or the `Accept` header.
5. **What counts as "the text" is a named, documented profile**, not a pile of flags. For example, `plain`
   (today's rules: drop apparatus readings, notes, bibl, orig, heads; keep lemma corrections) with
   explicit options such as `quotes=include|exclude` and `punctuation=keep|strip`. The old behavior is
   one profile among others, so it never needs special-casing.
6. **Bulk is allowed.** A whole work in one request (DTS has no batch requests), and probably
   precomputed per-work downloads so that scta-scikit's corpus build is a file download.
7. **Browsing the hierarchy is DTS's job**, not this API's. This API answers "give me the text of X".

Sketch:

```
GET /text/{id}?format=csv&profile=plain&quotes=exclude&punctuation=strip
GET /text/{id}?format=json            → [{ "id": "l1-cpspfs", "item": "lectio1", "toplevel": "plaoulcommentary", "text": "..." }, ...]
GET /text/{id}?format=xml             → the TEI element
```

Open questions:
- [ ] Base path. `scta.info/text/...` collides with the `http://scta.info/text/` URI namespace that
      scta-site uses. Options: `scta.info/api/text/...` + `scta.info/api/dts/...`, or `api.scta.info`.
- [ ] Which profiles do we need besides `plain`? (e.g. one that keeps notes, or one with expanded
      abbreviations/normalized orthography for NLP.)
- [ ] Paragraphs without an `xml:id` (eXist invented unstable `tmp:` ids): give them stable ids
      (`<parent-id>:p<n>`?), or treat them as data errors to fix in scta-texts?
- [ ] Nested `<p>` (e.g. a `<p>` inside a `<note>`) currently becomes its own row, even though notes are
      dropped. Keep that, or fix it in the new profile?
- [ ] Should the top-level listing that scta-scikit reads from `scta.info/csv/scta` move here or to DTS's
      Collection endpoint?

## DTS 1.0 (published 2026-02-13; https://dtsapi.org/specifications/versions/v1.0/)

All four endpoints are required: Entry (the root; it gives the URI templates of the others), Collection,
Navigation, and Document. A possible mapping onto the SCTA:

| DTS | SCTA |
| --- | --- |
| Collection tree | `scta` → work groups → top-level expressions |
| Resource | a top-level expression (its canonical transcription), or one item. To decide. |
| Citation tree (`citeStructure`) | the expression's structure from the EDF, e.g. book → distinction → question (item) → paragraph |
| `ref` / CitableUnit `identifier` | SCTA short ids (items and paragraphs already have them) |
| Document `mediaType` | `application/tei+xml` (default, wrapped in `<dts:wrapper>` for partial requests), plus `text/plain` etc. from the same core, declared in the Resource's `mediaTypes` |

Notes: rebuild from the spec, not from scta-site's old experiment. DTS has no batch requests, which is
one more reason the SCTA text API exists.
