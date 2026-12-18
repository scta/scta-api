"""The SCTA MCP server: tools for language models, served at /mcp (Streamable HTTP, JSON-RPC 2.0).

One more face over the shared core, like the routers: each tool calls the core (`resolve`, `text`, ...) in
process, never this app's own HTTP API. What differs from the REST routes is the reader: a model with a limited
context, which knows only a tool's name, description and parameters. So tools return readable text in pages, say
how to get more, and keep SCTA ids on everything so the model can pass them to the next tool.
Design and the candidate tools: docs/mcp-sketch.md.

Stateless and JSON responses (no SSE): any instance can answer any request, and nothing is streamed.
Public and unauthenticated; `host="0.0.0.0"` turns off the SDK's DNS-rebinding check, which otherwise accepts
only localhost Host headers (it protects local servers holding a user's data; this one serves scta.info).
"""

import re
import sqlite3
from difflib import SequenceMatcher
from pathlib import Path
from typing import Annotated, Literal

import httpx
from mcp.server.mcpserver import Image, MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.routing import Route

from . import collate, config, interpretation_index, lines, nav, resource, search, sparql, text, texts_sync
from .resolve import NotFound, resolve
from .search_index import normalize

PATH = "/mcp"
MAX_PARAGRAPHS = 50
STRIP = text.TextOptions(punctuation=False)  # the word rule: what word ranges count
LOADING = "The SCTA texts are still loading on this server (it just started). Try again in a few minutes."
UNAVAILABLE = "The SCTA triplestore is unavailable for a moment (e.g. during the nightly build). Try again in a few minutes."

server = MCPServer(
    "scta",
    title="Scholastic Commentaries and Texts Archive",
    instructions=(
        "The SCTA (https://scta.info) holds medieval Latin texts, mostly commentaries on Peter Lombard's "
        "Sentences, transcribed in TEI. Every work, part of a work (book, question, article) and paragraph has "
        "an SCTA id, e.g. 'plaoulcommentary' (a work), 'lectio1' (a part of it), 'l1-cpspfs' (a paragraph). "
        "Cite passages by their paragraph ids.\n\n"
        "No one tool sees everything, so don't answer from the first page of one. Who quotes or uses a passage: "
        "find_citations has only the quotations editors have marked; find_text_reuse, and search_texts with a "
        "distinctive phrase, find unmarked ones too. Who treats a topic: search_interpretations and "
        "get_interpretation give an overview in English at little cost, but only some texts have them; search_texts "
        "with search_in='question_titles', and find_similar, reach the others. Start with a short overview from the "
        "first page of each source that fits the question, say which you checked and what they leave out, and offer "
        "to go deeper; don't page through everything unless asked."),
    website_url="https://scta.info",
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
SCTA_RESOURCE = ("http://scta.info/resource/", "https://scta.info/resource/")


def _short(the_id: str | None) -> str | None:
    """An SCTA id from an id or a full URI (http://scta.info/resource/lectio1 -> lectio1)."""
    if the_id is None:
        return None
    the_id = the_id.strip()
    for prefix in SCTA_RESOURCE:
        if the_id.startswith(prefix):
            return the_id[len(prefix):].strip("/")
    return the_id.strip("/")


def _has_interpretation(the_id: str) -> bool:
    try:
        return interpretation_index.get(the_id) is not None
    except interpretation_index.Unavailable:
        return False


@server.tool(annotations=READ_ONLY, structured_output=False)  # text only: no JSON copy of it
def get_text(
    id: Annotated[str, Field(description="An SCTA id (or its URI, http://scta.info/resource/<id>): a work, a part "
                                         "of one (book, question, article), or a paragraph, e.g. 'lectio1' or "
                                         "'l1-cpspfs'. A manifestation or transcription id (e.g. 'lectio1/reims') "
                                         "gives that witness's text. A segment id '<paragraph id>@<first>-<last>' "
                                         "(e.g. 'l1-eipdlt@20-25', as search_texts and locate_segment give them) gives "
                                         "just those words, with a few words around them.")],
    offset: Annotated[int, Field(ge=0, description="Paragraphs to skip, for the next page.")] = 0,
    limit: Annotated[int, Field(ge=1, le=MAX_PARAGRAPHS, description="How many paragraphs to return. No "
                                                                     "effect when the id is a single paragraph or a "
                                                                     "word range.")] = 20,
) -> str:
    """The Latin text of an SCTA resource, paragraph by paragraph, each paragraph with its SCTA id in brackets.

    For a work or a part of one, the text of its canonical (default) edition. Long texts come in pages: the
    answer ends by saying how many paragraphs there are and the offset for the next page. Quotations are
    marked with "...".
    """
    id = _short(id)
    if not texts_sync.ready():
        return LOADING
    try:
        seg = text.parse_segment(id)
    except text.SegmentError as e:
        return f"{e}."
    if seg:
        return _segment_text(seg)
    try:
        res = resolve(id)
        result = text.units(res, text.TextOptions())
    except NotFound as e:
        return f"No text for {id!r}: {e}. Check the id; it should be an SCTA id like 'lectio1'."
    except sparql.Unavailable:
        return UNAVAILABLE

    units = result.units
    if not units:
        return f"{id} has no transcribed text in the SCTA (transcription: {res.transcription or 'none'})."

    page = units[offset:offset + limit]
    head = f"{res.id} ({res.kind}), text of transcription {res.transcription}"
    if not page:
        return f"{head}: offset {offset} is past the end; there are {len(units)} paragraphs."
    end = offset + len(page)
    lines = [f"{head}: paragraphs {offset + 1}–{end} of {len(units)}.", ""]
    lines += [f"[{u.id}] {u.text}" for u in page]
    if end < len(units):
        lines += ["", f"(More: call get_text with id={res.id!r} and offset={end}.)"]
        if offset == 0 and _has_interpretation(id):
            lines.append(f"(An English summary of the whole: get_interpretation with id={id!r}.)")
    if result.missing:
        lines += ["", f"(Note: {len(result.missing)} document(s) of this text are missing on this server.)"]
    return "\n".join(lines)


SEGMENT_CONTEXT = 8


def _segment_text(seg: "text.Segment") -> str:
    try:
        res = resolve(seg.paragraph)
        if res.structure_type != "structureBlock":
            return (f"{seg.paragraph} is not a paragraph ({res.structure_type.removeprefix('structure').lower() or res.kind}). "
                    "A segment id names words of one paragraph: <paragraph id>@<first>-<last>.")
        units = text.units(res, text.TextOptions()).units
    except NotFound as e:
        return f"No text for {seg.paragraph!r}: {e}. Check the paragraph id."
    except sparql.Unavailable:
        return UNAVAILABLE
    if not units:
        return f"{seg.paragraph} has no transcribed text in the SCTA (transcription: {res.transcription or 'none'})."
    try:
        c = text.cut(units[0].text, seg, context=SEGMENT_CONTEXT)
    except text.SegmentError as e:
        return f"{e}."
    lines = [f"{c.segment.id}: words {c.segment.start}–{c.segment.end} of {c.words} in paragraph {seg.paragraph} "
             f"(transcription {res.transcription}).",
             f"  {'…' + c.before + ' ' if c.before else ''}»{c.text}«{' ' + c.after + '…' if c.after else ''}"]
    if c.shortened:
        lines.append(f"(The requested range {seg.start}-{seg.end} runs past the end of the paragraph, which has "
                     f"{c.words} words: shortened to {c.segment.id}.)")
    return "\n".join(lines)


# --- get_structure ----------------------------------------------------------------------------------------

MAX_CHILDREN = 200


def _label(n: nav.Node) -> str:
    return f"{n.id} — {n.title}" if n.title else n.id


@server.tool(annotations=READ_ONLY, structured_output=False)
def get_structure(
    id: Annotated[str, Field(description="An SCTA id: the whole archive ('scta'), a work group (e.g. "
                                         "'sententiae'), a work, or any part of one.")],
    children: Annotated[Literal["parts", "items"], Field(
        description="'parts': the direct parts, one level down (default). 'items': every question-level unit "
                    "(item) below it, at any depth: a work's full table of contents in one list.")] = "parts",
    offset: Annotated[int, Field(ge=0, description="Children to skip, for the next page.")] = 0,
    limit: Annotated[int, Field(ge=1, le=MAX_CHILDREN, description="Children to list.")] = 100,
) -> str:
    """Where an SCTA resource sits and what it contains: its title, what it is part of, its parts in order (each
    with its id and title), and, for a text, its manifestations (the witnesses: manuscripts, printed editions,
    the critical edition), the default one marked.

    Use it to find your way down: from a work to its books, questions and articles, then read one with get_text.
    """
    id = _short(id)
    try:
        node = nav.node(id)
        parent = nav.parent(id)
        kids = nav.children(id, children)
        versions = nav.versions(id, node.type)
    except NotFound:
        return f"No SCTA resource with id {id!r}."
    except sparql.Unavailable:
        return UNAVAILABLE

    kind = ", ".join(x for x in (node.type, node.structure_type) if x)
    lines = [f"{_label(node)} ({kind}{f', level {node.level}' if node.level else ''})"]
    lines.append(f"Part of: {_label(parent)}" if parent else "Part of: nothing (top of the tree)")
    page = kids[offset:offset + limit]
    name = "Parts" if children == "parts" else "Items"
    if kids:
        lines += ["", f"{name} ({offset + 1}–{offset + len(page)} of {len(kids)}):" if page
                  else f"{name}: offset {offset} is past the end; there are {len(kids)}."]
        lines += [f"  {offset + i}. {_label(c)}" for i, c in enumerate(page, 1)]
        if offset + len(page) < len(kids):
            lines.append(f"  (More: call get_structure with id={id!r}, children={children!r}, "
                         f"offset={offset + len(page)}.)")
    else:
        lines += ["", f"{name}: none." + (" Read its text with get_text." if node.type in nav.TEXT_TYPES else "")]
    if versions:
        what = "Manifestations (witnesses)" if node.type == "expression" else "Transcriptions"
        lines += ["", f"{what}:"] + [f"  {_label(v)}{' [default]' if v.canonical else ''}" for v in versions]
    return "\n".join(lines)


# --- search_texts -----------------------------------------------------------------------------------------

HITS_SHOWN = 3


def _merged(hits: list[dict]) -> list[dict]:
    """Hits on neighbouring words as one hit: `caritas augeri` @6-7, not `caritas` @6 and `augeri` @7.
    Search lists a hit per query term; a reader wants the passage. (Only the first search.MAX_HITS are listed.)"""
    out: list[dict] = []
    for h in hits:
        s, e = map(int, h["range"].split("-"))
        if out and s <= out[-1]["end"] + 1:
            prev = out[-1]
            extra = e - prev["end"]  # words this hit adds past the previous one
            if extra > 0:
                prev["hit"] += " " + " ".join(h["hit"].split()[-extra:])
                prev["after"] = h["after"]
                prev["end"] = e
            prev["range"] = f"{prev['start']}-{prev['end']}"
            continue
        out.append({**h, "start": s, "end": e})
    return out


REWORDED = "A phrase matches only these exact words; find_text_reuse with the passage as text also finds it reworded."
WORKS_SHOWN = 6


def spread(works: list[tuple[str, int]]) -> str:
    """How results spread over works, most first: '12 works: w1 (30), w2 (9), … and 4 more'."""
    shown = ", ".join(f"{w} ({n})" for w, n in works[:WORKS_SHOWN])
    more = len(works) - WORKS_SHOWN
    return f"{len(works)} work{'s' if len(works) != 1 else ''}: {shown}" + (f" and {more} more" if more > 0 else "")


@server.tool(annotations=READ_ONLY, structured_output=False)
def search_texts(
    query: Annotated[str, Field(description=(
        'Latin words to find. All words must occur in the paragraph; "a phrase" in double quotes; prefix* for '
        "word beginnings; OR and NOT; NEAR(a b, 5) for words within 5 of each other; ^ before a word or "
        '"phrase" that must come first (e.g. ^"omnis anima" for an incipit). Spelling is normalized '
        "(v = u, j = i, ae = e, diacritics ignored), so classical or medieval spelling both work. May be empty "
        "with search_in='incipits' and a title."))] = "",
    author: Annotated[str | None, Field(description="Only texts by this author, by SCTA id (e.g. 'peter-plaoul').")] = None,
    within: Annotated[str | None, Field(description="Only inside this work or part of a work, by SCTA id "
                                                    "(e.g. 'plaoulcommentary' or 'lectio1').")] = None,
    search_in: Annotated[Literal["paragraphs", "question_titles", "incipits"], Field(
        description="'paragraphs': the texts themselves (default). 'question_titles': the titles of questions "
                    "and articles, to find where a topic is treated. 'incipits': the opening words of divisions "
                    "that have one (so far the laws of the Liber Extra, Decretum, Digest and Codex), to identify "
                    "a cited law, e.g. query '^\"huius edicti\"', title 'de pactis', within 'bgy6gt'.")] = "paragraphs",
    title: Annotated[str | None, Field(description="With search_in='incipits' only: words that must occur in a "
                                                   "title above the incipit (e.g. the cited title 'de pactis'), "
                                                   "same syntax as query.")] = None,
    offset: Annotated[int, Field(ge=0, description="Results to skip, for the next page.")] = 0,
    limit: Annotated[int, Field(ge=1, le=50, description="Results to return.")] = 10,
) -> str:
    """Full-text search of the SCTA's Latin texts (the default edition of each). Each result is a paragraph with
    its id, work, author and question, and the matching words in context, each match as a word range
    `<paragraph id>@<first word>-<last word>` (words counted from 1, punctuation ignored). Read a whole
    paragraph with get_text.
    """
    if not config.SEARCH_INDEX or not Path(config.SEARCH_INDEX).is_file():
        return "Search isn't available on this server yet (the search index is still being built). Try again later."
    author, within = _short(author), _short(within)
    filters = {"author": [author] if author else [], "within": [within] if within else []}
    db = sqlite3.connect(f"file:{config.SEARCH_INDEX}?mode=ro", uri=True)
    target = {"question_titles": "questions"}.get(search_in, search_in)
    facets = ("work",) if offset == 0 and search_in == "paragraphs" else ()  # the first page says how matches spread
    try:
        found = search.search(db, query, filters, limit=limit, offset=offset, context=8, target=target,
                              title=title or "", facets=facets)
    except search.QueryError as e:
        return f"Search failed: {e}."
    finally:
        db.close()

    total, results = found["total"], found["results"]
    asked = repr(query) + (f" with title {title!r}" if title else "")
    if not results:
        return (f"No {search_in.replace('_', ' ')} match {asked}" + (f" (offset {offset} is past the end)" if total else "")
                + ". Try fewer words, a prefix*, or OR."
                + (f" {REWORDED}" if '"' in query and search_in == "paragraphs" else ""))
    lines = [f"{total} {search_in.replace('_', ' ')} match {asked}; results {offset + 1}–{offset + len(results)}.", ""]
    for n, r in enumerate(results, offset + 1):
        by = ", ".join(a["title"] for a in r["author"]) or "anonymous"
        if search_in == "incipits":
            under = r["titles"][-1]["title"] if r["titles"] else ""
            lines.append(f"{n}. {r['id']} — {r['incipit']}  ({r['longTitle'] or r['work']['title']}"
                         + (f"; under: {under}" if under else "")
                         + f"; {r['work']['title']} [{r['work']['id']}]; {r['paragraphs']} paragraphs)")
            continue
        if search_in == "question_titles":
            lines.append(f"{n}. {r['id']} — {r['title']}  ({by}, {r['work']['title']} [{r['work']['id']}]; "
                         f"{r['paragraphs']} paragraphs)")
            continue
        where = f"{by}, {r['work']['title']} [{r['work']['id']}]"
        if r["item"]["id"]:
            where += f", {r['item']['title']} [{r['item']['id']}]"
        lines.append(f"{n}. [{r['id']}] {where}")
        hits = _merged(r["hits"])
        for h in hits[:HITS_SHOWN]:
            lines.append(f"   {r['id']}@{h['range']}: …{h['before']} »{h['hit']}« {h['after']}…")
        if len(hits) > HITS_SHOWN:
            lines.append(f"   (+{len(hits) - HITS_SHOWN} more in this paragraph)")
    if offset + len(results) < total:
        lines += ["", f"(More: call search_texts again with offset={offset + len(results)}.)"]
        works = (found.get("facets") or {}).get("work")
        if works:
            lines.append(f"(All {total} are in " + spread([(w["id"], w["count"]) for w in works["values"]]) + ".)")
    if offset == 0 and '"' in query and search_in == "paragraphs":
        lines += ["", f"({REWORDED})"]
    return "\n".join(lines)


# --- get_metadata ------------------------------------------------------------------------------------

SKIP = {"ldp:inbox", "sctap:dtsurn", "sctap:rcsid", "sctap:slug", "sctap:shortId", "rdf:type"}
FIRST = ["dc:title", "sctap:longTitle", "role:AUT", "dc:description", "sctap:dateOfBirth", "sctap:dateOfDeath",
         "sctap:publicationDate", "sctap:structureType", "sctap:expressionType", "dcterms:isPartOf",
         "sctap:isPartOfTopLevelExpression"]
VALUES_SHOWN = 8
ORDER = "http://scta.info/property/totalOrderNumber"
SURFACE_ORDER = "http://scta.info/property/order"


@server.tool(annotations=READ_ONLY, structured_output=False)
def get_metadata(
    id: Annotated[str, Field(description="An SCTA id of anything: a work, part, paragraph, person (e.g. "
                                         "'peter-plaoul'), codex (e.g. 'reims'), manifestation, or surface.")],
) -> str:
    """What the SCTA knows about a resource: its type, title, author, dates, description, what it is part of,
    and its other relations (manifestations, quotations, mentions, next and previous, ...), each linked resource
    with its id and title. Long lists are cut short, with their full count.
    """
    id = _short(id)
    try:
        props, linked, authors = resource.triples(id)
    except NotFound:
        return f"No SCTA resource with id {id!r}."
    except sparql.Unavailable:
        return UNAVAILABLE

    def value(v: resource.Value) -> str:
        if not v.iri:
            return v.value
        sid = sparql.short_id(v.value) if v.value.startswith(resource.PREFIXES["sctar"]) else v.value
        titles = linked.get(v.value, {}).get(resource.DC_TITLE) or authors.get(v.value)
        title = next((t for t in titles or [] if t), None)
        return f"{sid} — {title}" if title else sid

    byname = {resource.curie(p): vs for p, vs in props.items()}
    types = [resource.curie(v.value).removeprefix("sctar:") for v in byname.get("rdf:type", [])]
    lines = [f"{id} ({', '.join(types) or 'resource'})"]
    keys = [k for k in FIRST if k in byname] + sorted(k for k in byname if k not in FIRST and k not in SKIP)
    def order(v: resource.Value):  # linked resources in their order (surfaces, parts), when they have one
        facts = linked.get(v.value, {})
        o = facts.get(ORDER) or facts.get(SURFACE_ORDER) or [""]
        return (o[0], v.value)

    for k in keys:
        # a link to the bare namespace (a data error: "sctar:") names nothing; leave it out
        vs = [value(v) for v in sorted(byname[k], key=order) if not (v.iri and v.value == resource.PREFIXES["sctar"])]
        vs = [v for v in vs if v.strip()]
        if not vs:
            continue
        label = k.split(":", 1)[1] if ":" in k else k
        label = "author" if k == "role:AUT" else label
        if len(vs) == 1:
            lines.append(f"{label}: {vs[0]}")
        else:
            lines.append(f"{label} ({len(vs)}):")
            lines += [f"  {v}" for v in vs[:VALUES_SHOWN]]
            if len(vs) > VALUES_SHOWN:
                lines.append(f"  (+{len(vs) - VALUES_SHOWN} more" + ("; get_structure lists them in order)"
                             if k in ("dcterms:hasPart", "sctap:hasStructureItem", "sctap:hasStructureBlock") else ")"))
    return "\n".join(lines)


# --- locate_segment -------------------------------------------------------------------------------------------

MIN_SIMILARITY = 0.8


@server.tool(annotations=READ_ONLY, structured_output=False)
def locate_segment(
    id: Annotated[str, Field(description="The SCTA id of a paragraph (as get_text and search_texts show them, "
                                         "e.g. 'l1-cpspfs').")],
    substring: Annotated[str, Field(description="Any run of words from that paragraph, as they appear there "
                                                "(punctuation, case and spelling variants like v/u are ignored).")],
) -> str:
    """The segment id of a substring of a paragraph: `<paragraph id>@<first>-<last>`, its word range
    (words counted from 1, punctuation ignored: the same counting search_texts uses), with the words around it.
    Use it to cite or mark exactly part of a paragraph (a quotation, a term, a sentence).
    If the exact words aren't there, gives the closest passage and how similar it is.
    """
    id = _short(id)
    want = [normalize(w) for w in text.clean(substring, STRIP).split()]
    if not want:
        return "The substring has no words to look for."
    if not texts_sync.ready():
        return LOADING
    try:
        res = resolve(id)
        if res.structure_type != "structureBlock":
            return (f"{id} is not a paragraph ({res.structure_type.removeprefix('structure').lower()}). "
                    "Segments are word ranges within one paragraph: use get_text or search_texts to find the "
                    "paragraph's id, then call locate_segment with it.")
        units = text.units(res, STRIP).units
    except NotFound as e:
        return f"No text for {id!r}: {e}."
    except sparql.Unavailable:
        return UNAVAILABLE

    words = " ".join(u.text for u in units).split()  # a paragraph is one unit
    norm = [normalize(w) for w in words]
    n = len(want)
    exact = [i for i in range(len(norm) - n + 1) if norm[i:i + n] == want]

    def show(i):
        return (f"{id}@{i + 1}-{i + n}: …{' '.join(words[max(0, i - 8):i])} »{' '.join(words[i:i + n])}« "
                f"{' '.join(words[i + n:i + n + 8])}…")

    if exact:
        return "\n".join([f"Found {len(exact)} time{'s' if len(exact) > 1 else ''} in {id}:"]
                         + [f"  {show(i)}" for i in exact])
    # No exact match: the closest window of the same number of words, compared by characters, so a word spelled
    # differently (apparencium/apparentium) still counts for most of a match.
    best, at = 0.0, None
    matcher = SequenceMatcher(None, autojunk=False)
    matcher.set_seq2(" ".join(want))  # set once: SequenceMatcher caches what it learns about the second sequence
    for i in range(max(1, len(norm) - n + 1)):
        matcher.set_seq1(" ".join(norm[i:i + n]))
        if matcher.real_quick_ratio() <= best or matcher.quick_ratio() <= best:
            continue  # upper bounds: this window can't beat the best so far
        if (r := matcher.ratio()) > best:
            best, at = r, i
    if at is not None and best >= MIN_SIMILARITY:
        return (f"Not found exactly in {id}. Closest passage ({best:.0%} similar, same number of words):\n"
                f"  {show(at)}")
    return f"Not found in {id} (nothing at least {MIN_SIMILARITY:.0%} similar). Check the paragraph id."


# --- compare_witnesses ------------------------------------------------------------------------------------

PLACES_SHOWN = 60


@server.tool(annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True),
             structured_output=False)
def compare_witnesses(
    id: Annotated[str, Field(description="A paragraph id (or its URI), e.g. 'l1-cpspfs'. One paragraph at a time.")],
    witnesses: Annotated[list[str] | None, Field(description="Only these witnesses, by siglum (the last part of a "
                                                           "manifestation id: 'reims' for l1-cpspfs/reims). The "
                                                           "canonical witness is always included. Default: all.")] = None,
    ignore_spelling: Annotated[bool, Field(description="Also ignore spelling differences the search normalizes "
                                                       "(v/u, j/i, ae/e, diacritics). Case is always ignored.")] = False,
    offset: Annotated[int, Field(ge=0, description="Variant places to skip, for the next page.")] = 0,
) -> str:
    """Collate the witnesses of one paragraph: every manuscript or edition of it in the SCTA (not translations),
    word by word, with CollateX. Lists the places where the readings differ, each located in the canonical text
    as a segment id `<paragraph id>@<first>-<last>` (or, for words the canonical text lacks, the word they follow),
    with each witness's reading ('—' where a witness omits it) and where it is in that witness's own words
    ('reims 4-5', or 'reims after 3' for an omission; get_text or get_line_image with '<paragraph id>/<witness>@4-5'
    show it). Words are counted from 1 and punctuation is left out.
    """
    pid = _short(id)
    if not texts_sync.ready():
        return LOADING
    try:
        ws, found, rows = collate.collate(pid, witnesses, ignore_spelling)
    except collate.CollationError as e:
        return f"Can't collate: {e}."
    except NotFound as e:
        return f"No text for {pid!r}: {e}. Check the paragraph id."
    except sparql.Unavailable:
        return UNAVAILABLE
    base = ws[0]
    lines = [f"{pid}: {len(ws)} witnesses, {len(found)} places where they differ (of {rows} aligned places"
             + ("; spelling ignored" if ignore_spelling else "") + ").",
             "Witnesses: " + "; ".join(f"{w.siglum} = {w.id} ({w.title}{', canonical' if w.canonical else ''}, "
                                       f"{len(w.words)} words)" for w in ws), ""]
    page = found[offset:offset + PLACES_SHOWN]
    if not page and found:
        return f"{pid}: offset {offset} is past the end; there are {len(found)} places."
    for n, pl in enumerate(page, offset + 1):
        if pl.addition:
            where = f"after {pid}@{pl.start}-{pl.start} »{base.words[pl.start - 1]}«" if pl.start else f"before {pid}@1-1"
        else:
            where = f"{pid}@{pl.start}-{pl.end}"
        before = " ".join(base.words[max(0, (pl.start if pl.addition else pl.start - 1) - 4):
                                     pl.start if pl.addition else pl.start - 1])
        lines.append(f"{n}. {where}  (…{before})" if before else f"{n}. {where}")
        groups: dict[str, list[str]] = {}
        for siglum, reading in pl.readings.items():
            a, b = pl.spans[siglum]
            groups.setdefault(reading, []).append(f"{siglum} {a}-{b}" if b >= a else f"{siglum} after {a}")
        for reading, sigla in groups.items():
            lines.append(f"   {', '.join(sigla)}: {reading or '—'}")
    if offset + len(page) < len(found):
        lines += ["", f"(More: call compare_witnesses again with offset={offset + len(page)}.)"]
    return "\n".join(lines)


# --- get_line_image ---------------------------------------------------------------------------------------

MAX_IMAGES = 4
IMAGE_WIDTH = 1200
_LINE_ID = re.compile(r"^(?P<codex>[^/@]+)/(?P<page>[^/@]+)/(?P<n>\d+)(?:-(?P<through>\d+))?$")


def _fetch(url: str) -> bytes:
    r = httpx.get(url, timeout=60, follow_redirects=True, headers={"User-Agent": "scta-api"})
    r.raise_for_status()
    return r.content


@server.tool(annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True),
             structured_output=False)
def get_line_image(
    id: Annotated[str, Field(description=(
        "What to show. A line of a codex page: '<codex>/<page>/<n>' (e.g. 'cod-d04s02/2r/7'; n is the line number), "
        "or lines n to m of one page: 'cod-d04s02/2r/7-9'. Or a paragraph in one witness: '<paragraph id>/<witness>' "
        "(e.g. 'ddsliv-b1omap-d1e560/cod-d04s02'), or some of its words: '<paragraph id>/<witness>@<first>-<last>', "
        "words counted as get_text counts them for '<paragraph id>/<witness>'. A paragraph id alone lists the "
        "witnesses that have page images."))],
    padding: Annotated[int, Field(ge=0, le=200, description="Pixels of margin around the lines.")] = lines.DEFAULT_PAD,
) -> list:
    """The manuscript or printed page image of a line, a few lines, a paragraph or a range of its words, cropped
    from the codex's IIIF image, with the transcribed text of each line and its id. Use it to check a
    transcription against the source, or to see a passage on the page. A paragraph that runs over a column or
    page break comes as several images (at most four)."""
    the_id = _short(id)
    try:
        with lines.connect() as db:
            m = _LINE_ID.match(the_id)
            if m:
                codex, page, n = m["codex"], m["page"], int(m["n"])
                last = int(m["through"]) if m["through"] else n
                if last < n or last - n > 30:
                    return ["A line range is n-m with m >= n, at most 30 lines."]
                surface = lines.surface(db, codex, page, pad=padding)
                chosen = [l for l in surface["lines"] if n <= l["n"] <= last]
                if not chosen:
                    return [f"No line {the_id}: {codex}/{page} has lines 1-{len(surface['lines'])}."]
                url = lines.line_image(db, codex, page, n, last, pad=padding, width=IMAGE_WIDTH)
                text_lines = [f"{l['id']}: {l['text'] or '(no transcribed text)'}" for l in chosen]
                return ["\n".join([f"{codex}/{page}, line{'s' if last > n else ''} {n}{f'-{last}' if last > n else ''}:"]
                                   + text_lines), Image(data=_fetch(url), format="jpeg")]
            if "/" not in the_id:
                ws = lines.witnesses(db, the_id)
                if not ws:
                    return [f"No page images for paragraph {the_id!r} in any witness (only codices whose line "
                            "coordinates are in the SCTA have them)."]
                return [f"Paragraph {the_id} has page images in: "
                        + ", ".join(w["witness"] + (f" ({w['title']})" if w["title"] else "") for w in ws)
                        + f". Call get_line_image with id='{the_id}/<witness>'."]
            pid, witness, start, end = lines.parse_zone_id(the_id)
            z = lines.zones(db, pid, witness, start, end, pad=padding)
            out, images = [], []
            for zone in z["zones"][:MAX_IMAGES]:
                ns = [int(l.rsplit("/", 1)[1]) for l in zone["lines"]]
                codex, page = zone["surface"].split("/", 1)
                texts = {l["n"]: l["text"] for l in lines.surface(db, codex, page)["lines"] if l["n"] in ns}
                out.append(f"{zone['surface']}, column {zone['column'] or '?'}, words {zone['words']}:")
                out += [f"  {zone['surface']}/{n}: {texts.get(n) or '(no transcribed text)'}" for n in ns]
                if zone["box"]:
                    images.append(Image(data=_fetch(lines.line_image(db, codex, page, ns[0], ns[-1], pad=padding,
                                                                      width=IMAGE_WIDTH)), format="jpeg"))
            head = f"{z['id']}: words {z['range'][0]}-{z['range'][1]} of {z['words']}, on {len(z['zones'])} " \
                   f"zone{'s' if len(z['zones']) != 1 else ''} (a zone: lines on one page and column)."
            if len(z["zones"]) > MAX_IMAGES:
                head += f" Showing the first {MAX_IMAGES}; ask for a word range to see the rest."
            return ["\n".join([head, *out]), *images]
    except lines.Unavailable:
        return ["Page images aren't available on this server yet (the line index is still being built)."]
    except lines.NotFound as e:
        return [f"{e}."]
    except ValueError as e:
        return [f"{e}."]
    except httpx.HTTPError as e:
        return [f"The image server didn't answer ({e}); the lines are {the_id}. Try again later."]


# Wiring into the FastAPI app (app.py): `routes` are added to its routes, and `running()` is entered in its
# lifespan. The SDK's session manager (which handles each request) can run only once, so each lifespan builds a
# new one; the route always hands requests to the current one (tests start the app more than once).

def running():
    server.streamable_http_app(streamable_http_path=PATH, stateless_http=True, json_response=True, host="0.0.0.0")
    return server.session_manager.run()


async def _endpoint(scope, receive, send):
    await server.session_manager.asgi_app(scope, receive, send)


class _ASGI:  # a class instance, so Starlette's Route passes the raw ASGI call through (not a request handler)
    __call__ = staticmethod(_endpoint)


routes = [Route(PATH, endpoint=_ASGI())]


# The tools over other SCTA services (similarity, interpretations) register themselves on `server`.
from . import mcp_services  # noqa: E402,F401
