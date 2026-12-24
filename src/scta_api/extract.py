"""TEI -> plain text.

The rules are a port of `render`/`recurse` in scta-app's doc/csv.xq and doc/csv-canonical.xq,
so the output can be checked against exist.scta.info. They are the *legacy* rules; the corpus API
may grow other profiles (see docs/api-design.md).
"""

import threading
from dataclasses import dataclass
from pathlib import Path

import regex
from lxml import etree

TEI = "http://www.tei-c.org/ns/1.0"
NS = {"tei": TEI}
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"

# TEI elements whose content is left out of the text.
DROP = frozenset({"rdg", "bibl", "note", "orig", "lb", "head"})
# The corpus API's `plain` profile also leaves out deletions: a <del> (struck out, expunctuated) is not the text,
# and an <add> (also the one in <subst><add/><del/></subst>) is. The legacy routes keep <del>, as eXist did.
PLAIN_DROP = DROP | {"del"}

# XPath's \s is only these four characters (Python's would also match NBSP etc.).
_WS = r"[ \t\n\r]"
_NOT_LETTER_OR_DIGIT = regex.compile(r"[^\p{L}|\p{N}]+")  # the '|' is literal, as in the XQuery
_SPACE_BEFORE_SYMBOL = regex.compile(_WS + r"+([^\p{L}|\p{N}|\p{P}]+)")
_SPACES = regex.compile(_WS + "+")


@dataclass(frozen=True)
class Options:
    quotes: bool = True        # keep the text of <quote>
    punctuation: bool = False  # keep punctuation (and wrap quotes in "...")
    amp_to_et: bool = False    # '&' -> 'et' (csv-canonical.xq does this; csv.xq doesn't)
    trim_quotes: bool = False  # "text" instead of " text " (the new API; the legacy routes keep the spaces)
    drop: frozenset = DROP     # elements left out (PLAIN_DROP for the corpus API)


def _local(el) -> str | None:
    tag = el.tag
    if not isinstance(tag, str) or not tag.startswith("{" + TEI + "}"):
        return None
    return tag[len(TEI) + 2:]


def render(el, opts: Options) -> str:
    """The text an element contributes (its tail is handled by the caller)."""
    if not isinstance(el.tag, str):  # comment or processing instruction
        return ""
    name = _local(el)
    if name in opts.drop:
        return ""
    if name == "corr":
        parent = el.getparent()
        if parent is None or _local(parent) != "lem":
            return ""
    if name == "quote":
        if not opts.quotes:
            return ""
        inner = _recurse(el, opts)
        if not opts.punctuation:
            return inner
        return f'"{inner.strip(" \t\n\r")}"' if opts.trim_quotes else f'"{inner}"'
    return _recurse(el, opts)


def _recurse(el, opts: Options) -> str:
    parts = [el.text or ""]
    for child in el:
        parts.append(render(child, opts))
        parts.append(child.tail or "")
    return "".join(parts)


def clean(text: str, opts: Options) -> str:
    if opts.amp_to_et:
        text = text.replace("&", "et")
    if opts.punctuation:
        text = _SPACE_BEFORE_SYMBOL.sub(r"\1", text)
    else:
        text = _NOT_LETTER_OR_DIGIT.sub(" ", text)
    return _SPACES.sub(" ", text)


@dataclass(frozen=True)
class Paragraph:
    id: str | None  # xml:id, or None when the <p> has none
    text: str


# At most this many documents are parsed and converted at once, over all requests. A parsed document and its converted
# form take many times the file's size, and the thread pool would otherwise allow 40 at a time. Held for one document
# only, never while a client reads. The conversions are Python, one at a time in any case, so this costs no speed.
CONVERTING = threading.BoundedSemaphore(4)


def parse(path: Path):
    return etree.parse(str(path), etree.XMLParser(remove_blank_text=False, resolve_entities=False, collect_ids=False, huge_tree=True))


def paragraphs(path: Path, opts: Options, element_id: str | None = None) -> list[Paragraph]:
    """Every <p> below the body's top-level divs, or below the element with xml:id=element_id.

    Like the XQuery, this takes all descendant <p>s (nested ones too), and never the element itself.
    """
    doc = parse(path)
    if element_id is None:
        roots = doc.xpath("/tei:TEI/tei:text/tei:body/tei:div", namespaces=NS)
    else:
        roots = doc.xpath("/tei:TEI/tei:text/tei:body//*[@xml:id=$id]", namespaces=NS, id=element_id)
    seen, out = set(), []
    for root in roots:
        for p in root.iterdescendants(f"{{{TEI}}}p"):
            if p in seen:
                continue
            seen.add(p)
            out.append(Paragraph(p.get(XML_ID), clean(render(p, opts), opts)))
    return out
