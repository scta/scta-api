"""The corpus API's text core: a Resolution -> a list of text units (paragraphs), under a named profile.

Separate from `extract.py`'s legacy behavior on purpose. The `plain` profile uses the element rules of the old
eXist routes (which TEI elements count as text), except that it also leaves out <del> (`extract.PLAIN_DROP`):
a deleted word isn't the text, an added one is (`<subst><add>hanc</add><del>aut</del></subst>` -> `hanc`).
It also differs in the clean-up:
- whitespace is trimmed and collapsed, no stray leading/trailing spaces;
- `&` becomes `et` (an abbreviation of a word: one word either way). `/` is kept: in this data it
  stands between words (`attritione/attractionem`), so removing it would glue them together;
- punctuation=keep: all of the text's own punctuation, `¶` included (until 2026-11-29 `¶` was removed
  in both modes), without spaces before , . ; : ? ! ) ]; quotations are marked with "...";
- punctuation=strip: only words remain. A word is an unbroken run of letters and digits, or `§` (an
  abbreviation of "section", so a word of its own even when written against a number: `§3` -> `§ 3`);
  everything else becomes a space. This is the SCTA word rule that word ranges (`<pid>@<start>-<end>`)
  count by; the same rule gives the same count on the punctuated text (docs/api-design.md);
- only *outermost* <p>s are units: a <p> inside another <p> or inside an element the profile drops
  (e.g. a note) isn't a separate unit. (A nested <p> isn't valid in the LombardPress schema anyway.)
- a segment id `<paragraph id>@<start>-<end>` (or `@<n>`, one word) names words of one paragraph, counted by the
  word rule: `parse_segment` reads it, `cut` gives those words (with their punctuation, or stripped). A range
  that starts inside the paragraph but ends past it is shortened to the last word, and says so; one that
  starts past the end is an error.
- a <p> with no xml:id gets a temporary id, `tmp:<item>:<n>` (n = its position in the document's
  units). Stable as long as the file doesn't change; the data isn't fixed here.
"""

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import regex
from lxml import etree

from .extract import NS, PLAIN_DROP, TEI, XML_ID, Options, _local, parse, render
from .resolve import Resolution

PROFILES = {"plain": "Text of the edition: apparatus readings (rdg), deletions (del), notes, bibl, orig, headings "
                     "and line breaks left out; additions (add) kept; corrections kept only inside a lemma."}

_PUNCT_SPACE = regex.compile(r"\s+([,.;:?!)\]])")
_NON_WORD = regex.compile(r"[^\p{L}\p{N}§]+")
_WS = regex.compile(r"\s+")
_WORD = regex.compile(r"[\p{L}\p{N}]+|§")  # the word rule, as clean() applies it with punctuation=False
_SEGMENT = regex.compile(r"^(?P<pid>[^@]+)@(?P<start>\d+)(?:-(?P<end>\d+))?$")


@dataclass(frozen=True)
class TextOptions:
    profile: str = "plain"
    quotes: bool = True
    punctuation: bool = True  # keep


@dataclass(frozen=True)
class TextUnit:
    id: str
    item: str
    transcription: str
    text: str
    tmp_id: bool = False


@dataclass
class Result:
    resolution: Resolution
    units: list[TextUnit]
    missing: list[str]  # documents that should exist but aren't in the local clones


def clean(text: str, opts: TextOptions) -> str:
    text = text.replace("&", "et")
    if opts.punctuation:
        text = _PUNCT_SPACE.sub(r"\1", _WS.sub(" ", text))
    else:  # the word rule: runs of letters and digits, and § as a word of its own
        text = _NON_WORD.sub(" ", text.replace("§", " § "))
    return _WS.sub(" ", text).strip()


@lru_cache(maxsize=512)
def _parsed(path: str, mtime: float):
    return parse(Path(path))


def _doc(path: Path):
    return _parsed(str(path), os.path.getmtime(path))


def _is_unit_p(p) -> bool:
    for anc in p.iterancestors():
        name = _local(anc)
        if name == "p" or name in PLAIN_DROP:
            return False
    return True


def _elements(doc, fragment: str | None) -> list:
    """The elements that become units."""
    if fragment is None:
        roots = doc.xpath("/tei:TEI/tei:text/tei:body/tei:div", namespaces=NS)
    else:
        roots = doc.xpath("//*[@xml:id=$id]", namespaces=NS, id=fragment)[:1]
        if roots and _local(roots[0]) == "p":
            return roots
    out = []
    for root in roots:
        ps = [p for p in root.iterdescendants(f"{{{TEI}}}p") if _is_unit_p(p)]
        out.extend(ps if ps or fragment is None else [root])  # an element without <p>s is its own unit
    return out


def units(res: Resolution, opts: TextOptions) -> Result:
    if opts.profile not in PROFILES:
        raise ValueError(f"unknown profile {opts.profile!r}; known: {', '.join(PROFILES)}")
    legacy_opts = Options(quotes=opts.quotes, punctuation=opts.punctuation, trim_quotes=True, drop=PLAIN_DROP)
    out, missing = [], []
    for u in res.units:
        if u.path is None or not u.path.is_file():
            missing.append(u.document)
            continue
        doc = _doc(u.path)
        # the transcription the units are read from: the item's (lectio1/critical/transcription),
        # also when a division or paragraph was requested
        item_transcription = "/".join([u.item, *u.transcription.split("/")[1:]])
        for n, el in enumerate(_elements(doc, u.fragment)):
            el_id = el.get(XML_ID)
            text = clean(render(el, legacy_opts), opts)
            out.append(TextUnit(el_id or f"tmp:{u.item}:{n}", u.item, item_transcription, text, el_id is None))
    return Result(res, out, missing)


def xml(res: Resolution) -> bytes:
    """The TEI itself: the requested element, the whole document for an item, or a <teiCorpus> of the
    items' documents for a collection."""
    if len(res.units) == 1 and res.structure_type != "structureCollection":
        u = res.units[0]
        doc = _doc(u.path)
        if u.fragment:
            el = doc.xpath("//*[@xml:id=$id]", namespaces=NS, id=u.fragment)
            if not el:
                raise FileNotFoundError(u.document)
            return etree.tostring(el[0], encoding="utf-8", xml_declaration=True)
        return etree.tostring(doc, encoding="utf-8", xml_declaration=True)
    corpus = etree.Element(f"{{{TEI}}}teiCorpus", nsmap={None: TEI})
    for u in res.units:
        if u.path is not None and u.path.is_file():
            corpus.append(_doc(u.path).getroot().__copy__())
    return etree.tostring(corpus, encoding="utf-8", xml_declaration=True)


# --- segments: words of one paragraph ----------------------------------------------------------------------

class SegmentError(ValueError):
    pass


@dataclass(frozen=True)
class Segment:
    paragraph: str
    start: int
    end: int

    @property
    def id(self) -> str:
        return f"{self.paragraph}@{self.start}-{self.end}"


def parse_segment(the_id: str) -> Segment | None:
    """`l1-eipdlt@20-25` (or `l1-eipdlt@20`) -> Segment; None for an id with no word range."""
    m = _SEGMENT.match(the_id.strip("/"))
    if not m:
        return None
    start = int(m["start"])
    end = int(m["end"]) if m["end"] else start
    if start < 1 or end < start:
        raise SegmentError(f"bad word range in {the_id!r}: words are counted from 1, and the range is <first>-<last>")
    return Segment(m["pid"].strip("/"), start, end)


@dataclass(frozen=True)
class Cut:
    segment: Segment     # the range actually returned (shortened if the request ran past the end)
    requested: Segment
    words: int           # words in the paragraph
    text: str
    before: str = ""     # up to `context` words on either side
    after: str = ""

    @property
    def shortened(self) -> bool:
        return self.segment != self.requested


def cut(paragraph_text: str, seg: Segment, punctuation: bool = True, context: int = 0) -> Cut:
    """The words `seg` names in a paragraph's text, given *with* punctuation (TextOptions(punctuation=True)):
    the word rule counts the same there as on the stripped text. With punctuation, the slice from the first
    word to the last, so punctuation between them stays (and quotation marks may be unbalanced)."""
    words = list(_WORD.finditer(paragraph_text))
    if seg.start > len(words):
        raise SegmentError(f"{seg.id}: the paragraph has only {len(words)} words")
    end = min(seg.end, len(words))
    got = Segment(seg.paragraph, seg.start, end)
    first, last = words[seg.start - 1], words[end - 1]

    def span(ws):
        if not ws:
            return ""
        return paragraph_text[ws[0].start():ws[-1].end()] if punctuation else " ".join(w[0] for w in ws)

    return Cut(got, seg, len(words), span(words[seg.start - 1:end]),
               span(words[max(0, seg.start - 1 - context):seg.start - 1]) if context else "",
               span(words[end:end + context]) if context else "")
