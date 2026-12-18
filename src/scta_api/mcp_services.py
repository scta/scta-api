"""MCP tools over similarity (scta-vector-service), interpretations (this app's interpretation index) and citations
(the citations index).

The rest of the MCP server calls this app's core in process. The similarity tools can't: that service keeps its
own data (3.5 GB of vectors) and is deployed on its own, so they call its public REST API over HTTP
(config.SIMILARITY_URL), the way compare_witnesses calls CollateX, and say so plainly when it doesn't answer. The
interpretation tools read interpretation_index in process (until 2026-12-07 a separate service, called over HTTP).
What they add is the MCP part: readable text with SCTA ids, so a model can go on with get_text, get_metadata
or locate_segment.

Registered on mcp.server when mcp.py imports this module.
"""

from itertools import chain, zip_longest
from typing import Annotated, Literal

import httpx
from mcp.types import ToolAnnotations
from pydantic import Field

from . import citations_index as cites
from . import config
from . import interpretation_index as interp
from .mcp import _short, server, spread
from .text import SegmentError, parse_segment

# read-only, and the answer comes from another service
REMOTE = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=True)
TIMEOUT = 30
HEADERS = {"User-Agent": "scta-api", "Accept": "application/json"}


class ServiceError(Exception):
    """A message for the model: the service didn't give an answer."""


def _call(name: str, method: str, url: str, **kwargs):
    """JSON from a service; None for a 404 (the caller words it); ServiceError otherwise."""
    try:
        r = httpx.request(method, url, timeout=TIMEOUT, headers=HEADERS, **kwargs)
    except httpx.HTTPError as e:
        raise ServiceError(f"The {name} service didn't answer ({type(e).__name__}). Try again in a few minutes.")
    if r.status_code == 404:
        return None
    if r.status_code == 503:
        raise ServiceError(f"The {name} service is starting (loading its data). Try again in a few minutes.")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = None
        raise ServiceError(f"The {name} service answered {r.status_code}" + (f": {detail}" if detail else "") + ".")
    return r.json()


def _who(r: dict) -> str:
    """'Thomas Aquinas, Summa theologiae, Pars 1, Quaestio 8' (author, title), from a similarity summary."""
    author = (r.get("author") or {}).get("name")
    title = (r.get("title") or r["id"]).lstrip(", ")
    return f"{author}, {title}" if author else title


# --- similarity ---------------------------------------------------------------------------------------------

MEASURES = {"text": "what they say, in any words", "citations": "the authorities they cite",
            "titles": "the words of their question titles"}
SIMILAR_MAX = 100


@server.tool(annotations=REMOTE, structured_output=False)
def find_similar(
    id: Annotated[str, Field(description="An SCTA id (or its URI) of a work, question, article or other part of a "
                                         "work, e.g. 'ta-l1d37q2'.")],
    by: Annotated[Literal["text", "citations", "titles"],
                  Field(description="What to compare: 'text' (what they say, in any words), 'citations' (the "
                                    "authorities they cite), 'titles' (their question titles).")] = "text",
    exclude_own_parts: Annotated[bool, Field(description="Leave out the resource's own parts and the parts that "
                                                         "contain it (otherwise they are usually the closest).")] = True,
    exclude_work: Annotated[bool, Field(description="Leave out everything in the resource's own work: only other "
                                                    "works.")] = False,
    include_paragraphs: Annotated[bool, Field(description="Also return single paragraphs (by default only works, "
                                                          "questions, articles and other divisions).")] = False,
    offset: Annotated[int, Field(ge=0, le=400, description="Results to skip, for the next page.")] = 0,
    limit: Annotated[int, Field(ge=1, le=SIMILAR_MAX, description="How many results.")] = 20,
) -> str:
    """The SCTA resources most like a given one (other commentaries' treatments of the same question, related
    articles in other works), ranked by one measure: their text, the authorities they cite, or their question
    titles. Each result has its SCTA id, author, title, question title, its score by every measure that covers it
    (cosine similarities, 1 = identical), and the part of a work it belongs to. For passages that share actual
    wording (quotations, borrowings), use find_text_reuse instead.
    """
    rid = _short(id)
    params = {"by": by, "limit": offset + limit}
    exclude = [k for k, on in (("family", exclude_own_parts), ("work", exclude_work)) if on]
    if exclude:
        params["exclude"] = ",".join(exclude)
    if include_paragraphs:
        params["structure_type"] = "structureCollection,structureItem,structureDivision,structureBlock"
    try:
        d = _call("similarity", "GET", f"{config.SIMILARITY_URL}/resources/{rid}/similar", params=params)
    except ServiceError as e:
        return str(e)
    if d is None:
        return f"No resource {rid!r} in the similarity data. Check the id (get_metadata)."
    seed = d["resource"]
    head = f"{rid} ({_who(seed)})"
    if not d["covered"]:
        reason = (d.get("reason") or "this measure does not cover it").removeprefix(f"{by}: ")
        return f"{head}: no results by {by}: {reason}."
    results = d["results"][offset:offset + limit]
    left_out = {"family": "its own parts", "work": "its own work"}
    lines = [f"Most like {head} by {by} ({MEASURES[by]})"
             + (f", leaving out {' and '.join(left_out[k] for k in exclude)}" if exclude else "")
             + f": results {offset + 1}–{offset + len(results)}." if results else
             f"No more results for {head} by {by} after {offset}.", ""]
    for n, r in enumerate(results, offset + 1):
        scores = ", ".join(f"{m} {v:.2f}" for m, v in r["scores"].items() if v is not None)
        qt = f' — "{r["question_title"]}"' if r.get("question_title") else ""
        lines.append(f"{n}. [{r['id']}] {_who(r)}{qt}")
        lines.append(f"   {scores}; part of {r.get('parent') or '—'} (work {r.get('work') or '—'})")
    if len(d["results"]) == offset + limit and offset + limit < 500:
        lines += ["", f"(More: call find_similar again with offset={offset + limit}.)"]
    return "\n".join(lines)


@server.tool(annotations=REMOTE, structured_output=False)
def find_text_reuse(
    id: Annotated[str | None, Field(description="A paragraph id (or its URI), e.g. 'aconf-l11-d1e302': the "
                                                "paragraphs that share its wording. Give id or text.")] = None,
    text: Annotated[str | None, Field(description="A Latin passage (a sentence or more): the paragraphs that share "
                                                  "its wording, e.g. to find where a quotation comes from or who "
                                                  "repeats it. Give id or text.")] = None,
    limit: Annotated[int, Field(ge=1, le=50, description="How many paragraphs.")] = 15,
) -> str:
    """Paragraphs anywhere in the SCTA that share wording with a paragraph or a passage: quotations, borrowed
    passages, parallel formulations. Compares phrases (word pairs and triples, allowing one word changed, added
    or left out; spelling normalized), not meaning; find_similar compares meaning. Each result is a paragraph id
    with its author, title and score (cosine of the phrase vectors, 1 = the same wording). To see the shared
    words, read both with get_text, or find a phrase's segment with locate_segment.
    """
    if bool(id) == bool(text):
        return "Give either id (a paragraph) or text (a passage), not both and not neither."
    try:
        if id:
            pid = _short(id)
            d = _call("similarity", "GET", f"{config.SIMILARITY_URL}/blocks/{pid}/text-reuse", params={"limit": limit})
            if d is None:
                return f"No resource {pid!r} in the similarity data. Check the id (get_metadata)."
            if d.get("covered") is False:
                return f"{pid}: {d.get('reason') or 'not a paragraph of the text-reuse model'}. Give a paragraph id."
            head = f"Paragraphs sharing wording with {pid} ({_who(d['resource'])})"
        else:
            d = _call("similarity", "POST", f"{config.SIMILARITY_URL}/text-reuse", json={"text": text, "limit": limit})
            head = "Paragraphs sharing wording with the passage"
    except ServiceError as e:
        return str(e)
    if not d["results"]:
        return f"{head}: none found."
    lines = [f"{head}: {len(d['results'])}, best first.", ""]
    for n, r in enumerate(d["results"], 1):
        lines.append(f"{n}. [{r['id']}] {_who(r)} — {r['score']:.2f}")
    if len(d["results"]) == limit and limit < 50:
        lines += ["", f"(Only the best {limit}: there may be more with a higher limit, up to 50.)"]
    marked = f"find_citations with id={pid!r} gives" if id else "find_citations gives"
    lines += ["", f"(A low score may be only a common formula: check with get_text. {marked} the quotations editors "
                  f"have marked; search_texts with a distinctive phrase in double quotes finds short ones.)"]
    return "\n".join(lines)


# --- interpretations ----------------------------------------------------------------------------------------

LOCAL = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
NOT_READY = "The interpretation index is still being built (the service just started). Try again in a minute."

SUMMARY_SHOWN = 300
CAVEAT = ("Machine-generated reading of the text (not the text itself): check it against get_text, and cite the "
          "paragraphs, not the summary.")


@server.tool(annotations=LOCAL, structured_output=False)
def get_interpretation(
    id: Annotated[str, Field(description="An SCTA id (or its URI): a paragraph, or a question, article or other "
                                         "part of a work, e.g. 'ta-l1d37q2-d1e97'.")],
) -> str:
    """A summary of what a paragraph or part of a work says: its summary, its main claims and the concepts it
    treats, from the SCTA's interpretations (generated by a language model from the Latin text, and recorded with
    the model and the text's version). Not every resource has one yet. Useful to decide what to read; the text
    itself (get_text) is what to quote.
    """
    rid = _short(id)
    try:
        d = interp.get(rid)
    except interp.Unavailable:
        return NOT_READY
    if d is None:
        return (f"No interpretation of {rid!r} yet (only some texts have them). Read it with get_text, or try its "
                f"paragraphs or the part containing it.")
    lines = [f"{rid} ({d.get('level') or 'resource'}, in work {d.get('work_id')}, section {d.get('section_id')})", ""]
    if d.get("summary"):
        lines += ["Summary: " + d["summary"], ""]
    if d.get("claims"):
        lines += ["Claims:", *[f"- {c}" for c in d["claims"]], ""]
    if d.get("concepts"):
        lines += ["Concepts: " + "; ".join(d["concepts"]), ""]
    made = ", ".join(x for x in (d.get("model"), d.get("prompt_version"), (d.get("generated_at") or "")[:10]) if x)
    lines.append(f"{CAVEAT} Generated: {made or 'unknown'}"
                 + (f", from text version {d['source_commit'][:7]}." if d.get("source_commit") else "."))
    return "\n".join(lines)


@server.tool(annotations=LOCAL, structured_output=False)
def search_interpretations(
    concept: Annotated[str | None, Field(description="A concept tag, matched exactly but ignoring case, e.g. "
                                                     "'divine ubiquity' (get_interpretation shows the tags). Give "
                                                     "concept or text.")] = None,
    text: Annotated[str | None, Field(description="Words in the English summaries or claims, matched as a "
                                                  "substring, e.g. 'everywhere'. Give concept or text.")] = None,
    offset: Annotated[int, Field(ge=0, description="Results to skip, for the next page.")] = 0,
    limit: Annotated[int, Field(ge=1, le=50, description="How many results.")] = 20,
) -> str:
    """Find paragraphs and parts of works by what their interpretations say: by a concept tag, or by words in the
    English summaries and claims. A way into the Latin texts by topic, in English. Each result is an SCTA id with
    the start of its summary; get_interpretation gives the whole of it and get_text the text. The works that match
    take turns in the list, larger parts before paragraphs, so the first page is a sample of all of them. Only texts
    that have interpretations are covered.
    """
    if bool(concept) == bool(text):
        return "Give either concept or text, not both and not neither."
    try:
        if concept:
            ids, what = interp.by_concept(concept), f"concept {concept!r}"
        else:
            ids, what = interp.by_text(text), f"{text!r} in summaries or claims"
        works = interp.by_work(ids)
        # one from each work in turn: in the index's order the first page would be all from one or two works
        ids = [i for i in chain.from_iterable(zip_longest(*works.values())) if i is not None]
        covered = (f"Only {interp.works_covered()} works have interpretations, many of them only in part: for the "
                   f"others, search the Latin with search_texts (search_in='question_titles' for a topic).")
        page = ids[offset:offset + limit]
        found = {i["id"]: i for i in interp.get_many(page)[0]}
    except interp.Unavailable:
        return NOT_READY
    if not ids:
        return f"No interpretation matches {what}. {covered}"
    if not page:
        return f"Offset {offset} is past the end: {len(ids)} interpretations match {what}."
    lines = [f"{len(ids)} interpretations match {what}; results {offset + 1}–{offset + len(page)}.",
             "In " + spread([(w, len(x)) for w, x in works.items()]) + ".", ""]
    for n, i in enumerate(page, offset + 1):
        it = found.get(i, {})
        summary = it.get("summary") or ""
        if len(summary) > SUMMARY_SHOWN:
            summary = summary[:SUMMARY_SHOWN].rsplit(" ", 1)[0] + " …"
        lines.append(f"{n}. [{i}] ({it.get('level') or '?'}, work {it.get('work_id') or '?'}) {summary}")
    if offset + len(page) < len(ids):
        lines += ["", f"(More: call search_interpretations again with offset={offset + len(page)}.)"]
    if offset == 0:
        lines += ["", f"({covered})"]
    lines += ["", CAVEAT]
    return "\n".join(lines)


# --- citations ----------------------------------------------------------------------------------------------

CITES_NOT_READY = "The citations index is still being built (the service just started). Try again in a few minutes."
TEXT_SHOWN = 120


def _clip(s: str | None, n: int = TEXT_SHOWN) -> str:
    s = s or ""
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + " …"


def _end(d: dict) -> str:
    """'Peter Lombard, Sententiae, Liber 1, ... [pll1d1c1-vanspv@1-4]' for one end of a citation."""
    who = d.get("author_title")
    title = d.get("title") or ""
    ref = d.get("segment") or d.get("id") or d.get("paragraph")
    return ", ".join(x for x in (who, title) if x) + f" [{ref}]"


def _beyond_marked(q: cites.Query, rid: str, direction: str) -> str:
    """What these citations leave out, and the call that finds it."""
    end, by, verb = ("cited", "work", "citing") if direction == "to" else ("citing", "source_work", "cited")
    works = q.groups(by, 1, 0)[1]
    first = q.page(1, 0)[0][0]
    said = f"Only citations editors have marked, {verb} works: {works}. For unmarked ones: "
    if "@" in rid:
        return said + "find_text_reuse with these words as text, or search_texts with them in double quotes."
    if rid == (first["cited"]["id"] if end == "cited" else first["citing"]["paragraph"]):
        return said + (f"find_text_reuse with id={rid!r}, or search_texts with a distinctive phrase of it in double "
                       f"quotes.")
    return said + "find_text_reuse, one paragraph at a time."


@server.tool(annotations=LOCAL, structured_output=False)
def find_citations(
    id: Annotated[str, Field(description="An SCTA id (or its URI). direction='to': a paragraph or verse, a word "
                                         "range of a paragraph ('pll1d1c1-vanspv@1-20'), or anything larger "
                                         "(a question, a book, a work, 'bible'). direction='from': a paragraph "
                                         "or anything larger.")],
    direction: Annotated[Literal["to", "from"], Field(description="'to': who quotes or refers to this. 'from': "
                                                                  "what this quotes or refers to.")] = "to",
    kind: Annotated[Literal["quote", "ref"] | None, Field(description="Only quotations or only references.")] = None,
    within: Annotated[str | None, Field(description="Only citations whose other end is within this SCTA id "
                                                    "(e.g. direction='from', within='bible': only its Bible "
                                                    "quotations; direction='to', within a work: only that "
                                                    "work's citations).")] = None,
    group: Annotated[Literal["paragraph", "work"] | None, Field(description="Count by the other end instead of "
                                                                            "listing: by paragraph or by work, "
                                                                            "most first.")] = None,
    offset: Annotated[int, Field(ge=0, description="Results to skip, for the next page.")] = 0,
    limit: Annotated[int, Field(ge=1, le=100, description="How many results.")] = 25,
) -> str:
    """The quotations and references that editors have marked in the SCTA texts, with what each cites down to the
    word range: who quotes a passage (direction='to'), or what a passage, question or work quotes
    (direction='from'). Each result names the citing paragraph and the cited passage by SCTA id
    ('<paragraph>@<first>-<last>' when the cited words are known), so get_text can read either. Only marked
    citations are covered; for unmarked shared wording use find_text_reuse.
    """
    rid = _short(id)
    try:
        if direction == "from":
            if "@" in rid:
                return "direction='from' takes a paragraph or larger, not a word range: give the paragraph id."
            q = cites.Query(from_id=rid, kind=kind, source_within=within)
            by = {"paragraph": "source", "work": "source_work"}.get(group or "")
        else:
            seg = None
            if "@" in rid:
                try:
                    seg = parse_segment(rid)
                except SegmentError as e:
                    return str(e)
            if seg:
                q = cites.Query(to_id=seg.paragraph, start=seg.start, end=seg.end, kind=kind, citing_within=within)
            else:
                q = cites.Query(to_id=rid, kind=kind, citing_within=within)
            by = {"paragraph": "paragraph", "work": "work"}.get(group or "")
        what = "citations " + ("made in" if direction == "from" else "of") + f" {rid}"
        if within:
            what += f" ({'citing' if direction == 'to' else 'cited'} side within {within})"
        if group:
            items, total = q.groups(by, limit, offset)
        else:
            items, total = q.page(limit, offset)
        beyond = _beyond_marked(q, rid, direction) if offset == 0 and total else ""
    except cites.Unavailable:
        return CITES_NOT_READY
    if not total:
        return (f"No {what} in the graph. Only citations an editor marked with a source are recorded; try a "
                f"larger part, the other direction, or find_text_reuse.")
    if not items:
        return f"Offset {offset} is past the end: {total} results."
    if group:
        side = "cited" if direction == "from" else "citing"
        lines = [f"{what}, counted by {side} {group}: {total} groups; {offset + 1}–{offset + len(items)}.", ""]
        lines += [f"{n}. [{g['id']}] {g['title'] or ''} — {g['count']}" for n, g in enumerate(items, offset + 1)]
    else:
        lines = [f"{total} {what}; {offset + 1}–{offset + len(items)}.", ""]
        for n, c in enumerate(items, offset + 1):
            src, by_ = c["cited"], c["citing"]
            head = f"{n}. {c['kind']} [{c['element']}]"
            if direction == "from":
                lines.append(f"{head} in [{by_['paragraph']}] → {_end(src)}")
            else:
                lines.append(f"{head} by {_end(by_)} → [{src['segment'] or src['id']}]")
            detail = "; ".join(x for x in (f"“{_clip(c['text'])}”" if c["text"] else "", c["citation"] or "") if x)
            if detail:
                lines.append(f"   {detail}")
    if offset + len(items) < total:
        lines += ["", f"(More: call find_citations again with offset={offset + len(items)}.)"]
    if beyond:
        lines += ["", f"({beyond})"]
    return "\n".join(lines)
