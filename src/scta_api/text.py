"""The corpus API's text core: a Resolution -> a list of text units (paragraphs), under a named profile.

Separate from `extract.py`'s legacy behavior on purpose. Today the `plain` profile uses the same
element rules as the old eXist routes (which TEI elements count as text), but it differs in the clean-up:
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
- a <p> with no xml:id gets a temporary id, `tmp:<item>:<n>` (n = its position in the document's
  units). Stable as long as the file doesn't change; the data isn't fixed here.
"""

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import regex
from lxml import etree

from .extract import DROP, NS, TEI, XML_ID, Options, _local, parse, render
from .resolve import Resolution

PROFILES = {"plain": "Text of the edition: apparatus readings (rdg), notes, bibl, orig, headings and line "
                     "breaks left out; corrections kept only inside a lemma."}

_PUNCT_SPACE = regex.compile(r"\s+([,.;:?!)\]])")
_NON_WORD = regex.compile(r"[^\p{L}\p{N}§]+")
_WS = regex.compile(r"\s+")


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
        if name == "p" or name in DROP:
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
    legacy_opts = Options(quotes=opts.quotes, punctuation=opts.punctuation, trim_quotes=True)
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
