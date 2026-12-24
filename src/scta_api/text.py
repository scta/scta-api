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
import threading
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import regex
from lxml import etree

from .extract import CONVERTING, NS, PLAIN_DROP, TEI, XML_ID, Options, _local, parse, render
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


class ParsedCache:
    """Recently parsed documents, for requests that come back to the same item (/locate, a page of paragraphs). Limited
    by the size of the files, since a parsed document takes about ten times its file: a limit on their number (512, until
    2026-12-24) kept hundreds of MB."""

    def __init__(self, max_bytes: int):
        self.max_bytes = max_bytes
        self.size = 0
        self._docs: OrderedDict[str, tuple] = OrderedDict()  # path -> (mtime, file size, document)
        self._lock = threading.Lock()

    def get(self, path: Path):
        key, st = str(path), os.stat(path)
        with self._lock:
            hit = self._docs.get(key)
            if hit and hit[:2] == (st.st_mtime, st.st_size):
                self._docs.move_to_end(key)
                return hit[2]
        doc = parse(path)
        with self._lock:
            self._drop(key)
            self._docs[key] = (st.st_mtime, st.st_size, doc)
            self.size += st.st_size
            while self.size > self.max_bytes:  # a file over the limit isn't kept at all
                self._drop(next(iter(self._docs)))
        return doc

    def _drop(self, key: str):
        if old := self._docs.pop(key, None):
            self.size -= old[1]

    def clear(self):
        with self._lock:
            self._docs.clear()
            self.size = 0


PARSED = ParsedCache(max_bytes=8_000_000)


def _doc(path: Path, res: Resolution):
    """The parsed document. A collection's are not kept: each is read once, and there can be thousands."""
    return parse(path) if res.structure_type == "structureCollection" else PARSED.get(path)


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


def iter_units(res: Resolution, opts: TextOptions, missing: list[str]) -> Iterator[list[TextUnit]]:
    """The units, one document's at a time (only that document is in memory); documents with no file are added to
    `missing`. An unknown profile raises at once, not at the first document."""
    if opts.profile not in PROFILES:
        raise ValueError(f"unknown profile {opts.profile!r}; known: {', '.join(PROFILES)}")
    legacy_opts = Options(quotes=opts.quotes, punctuation=opts.punctuation, trim_quotes=True, drop=PLAIN_DROP)

    def read(u) -> list[TextUnit]:
        # the transcription the units are read from: the item's (lectio1/critical/transcription),
        # also when a division or paragraph was requested
        item_transcription = "/".join([u.item, *u.transcription.split("/")[1:]])
        out = []
        for n, el in enumerate(_elements(_doc(u.path, res), u.fragment)):
            el_id = el.get(XML_ID)
            text = clean(render(el, legacy_opts), opts)
            out.append(TextUnit(el_id or f"tmp:{u.item}:{n}", u.item, item_transcription, text, el_id is None))
        return out

    def documents():
        for u in res.units:
            if u.path is None or not u.path.is_file():
                missing.append(u.document)
                continue
            with CONVERTING:
                found = read(u)
            yield found

    return documents()


def units(res: Resolution, opts: TextOptions) -> Result:
    missing: list[str] = []
    return Result(res, [u for found in iter_units(res, opts, missing) for u in found], missing)


def xml(res: Resolution) -> Iterator[bytes]:
    """The TEI itself, in pieces: the requested element, the whole document for an item, or a <teiCorpus> of the
    items' documents for a collection."""
    if len(res.units) == 1 and res.structure_type != "structureCollection":
        u = res.units[0]
        with CONVERTING:
            doc = _doc(u.path, res)
            if u.fragment:
                el = doc.xpath("//*[@xml:id=$id]", namespaces=NS, id=u.fragment)
                if not el:
                    raise FileNotFoundError(u.document)
                doc = el[0]
            out = etree.tostring(doc, encoding="utf-8", xml_declaration=True)
        yield out
        return

    def corpus(root=None) -> bytes:
        el = etree.Element(f"{{{TEI}}}teiCorpus", nsmap={None: TEI})
        if root is None:
            el.text = ""  # written as <teiCorpus ...></teiCorpus>
        else:
            el.append(root)
        return etree.tostring(el, encoding="utf-8")

    # Each document is written inside a <teiCorpus> of its own, then cut out of it: the same bytes as one big tree
    # (the namespace isn't declared again on each <TEI>), with one document in memory.
    end = b"</teiCorpus>"
    start = corpus().removesuffix(end)
    empty = True
    for u in res.units:
        if u.path is not None and u.path.is_file():
            with CONVERTING:
                piece = corpus(_doc(u.path, res).getroot().__copy__()).removeprefix(start).removesuffix(end)
            yield (b"<?xml version='1.0' encoding='utf-8'?>\n" + start if empty else b"") + piece
            empty = False
    if empty:
        yield b"<?xml version='1.0' encoding='utf-8'?>\n" + start.removesuffix(b">") + b"/>"
    else:
        yield end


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
