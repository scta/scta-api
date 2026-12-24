"""The `tree` view: a TEI element as a JSON tree of its elements and text, with line, column and page breaks
removed. The same shape as scta-app's tei-to-json.xq, which the LombardPress Reader and lbp-components read.

Rules (tei-to-json.xq's `local:remove-lb` and `local:jsonify`):
- `<lb>`, `<cb>` and `<pb>` are dropped, at any depth. The text around a dropped break becomes one text node
  (an XQuery element constructor merges adjacent text), so a word broken across a line stays one string.
- An element becomes {"node-type": "element", "node-name", "attributes": [{"name", "value"}], "child-nodes"};
  names as XQuery's name() gives them (`xml:id`); attributes in document order.
- A text node becomes {"node-type": "text", "value"}; whitespace-only text is kept.
- Anything else (comments, processing instructions) becomes {"type": "unknown", "node": "<!--...-->"}.

Two eXist bugs, reproduced only by the legacy route (`exist_quirks=True`), not by the view:
- text values are XML-escaped inside the JSON (`&` is written `&amp;`; lbp-components undoes it in XWords);
- in a few documents some text nodes come out as {"type": "unknown", "node": "..."} (an artifact of how eXist
  stores them; seen in 1 of 45 sampled items, e.g. l1-eipdlt/cod-mmppdi). Clients skip those, losing words.
  This one isn't reproduced at all: its rule can't be derived from the TEI.

`dumps` writes JSON exactly as eXist does (Jackson's pretty printer), so the legacy route is byte-identical.
"""

import json
from collections.abc import Iterator

from lxml import etree

from .extract import CONVERTING, NS, parse

BREAKS = {"lb", "cb", "pb"}
XML_NS = "http://www.w3.org/XML/1998/namespace"


def _qname(tag: str, nsmap: dict) -> str:
    """XQuery's name(): prefix:local when the name has a prefix, else local."""
    if not tag.startswith("{"):
        return tag
    ns, local = tag[1:].split("}", 1)
    if ns == XML_NS:
        return f"xml:{local}"
    for prefix, uri in nsmap.items():
        if uri == ns and prefix:
            return f"{prefix}:{local}"
    return local


def _unknown(node) -> dict:
    if isinstance(node, etree._Comment):
        return {"type": "unknown", "node": f"<!--{node.text or ''}-->"}
    if isinstance(node, etree._ProcessingInstruction):
        return {"type": "unknown", "node": f"<?{node.target} {node.text or ''}?>".replace(" ?>", "?>")}
    return {"type": "unknown", "node": str(node)}


def _xml_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def element(el, exist_quirks: bool = False) -> dict:
    """One element as a tree node, breaks removed. exist_quirks: text XML-escaped, as eXist writes it."""
    attributes = [{"name": _qname(k, el.nsmap), "value": v} for k, v in el.attrib.items()]
    children: list[dict] = []
    text: list[str] = []

    def flush():
        if text:
            value = "".join(text)
            children.append({"node-type": "text", "value": _xml_escape(value) if exist_quirks else value})
            text.clear()

    if el.text:
        text.append(el.text)
    for child in el:
        if isinstance(child.tag, str):
            if _qname(child.tag, child.nsmap) in BREAKS:
                pass  # dropped; the text on both sides joins
            else:
                flush()
                children.append(element(child, exist_quirks))
        else:
            flush()
            children.append(_unknown(child))
        if child.tail:
            text.append(child.tail)
    flush()
    return {"node-type": "element", "node-name": _qname(el.tag, el.nsmap), "attributes": attributes,
            "child-nodes": children}


VERSION = "1"


def top_element(path, element_id: str | None):
    """The element a tree starts from: a document's (first) body <div>, or the element with the id. None if there is
    no such file or element."""
    if path is None or not path.is_file():
        return None
    doc = parse(path)
    if element_id is None:
        found = doc.xpath("/tei:TEI/tei:text/tei:body/tei:div", namespaces=NS)
    else:
        found = doc.xpath("/tei:TEI/tei:text/tei:body//*[@xml:id=$id]", namespaces=NS, id=element_id)
    return found[0] if found else None


def view(res) -> Iterator[str]:
    """The `tree` view of a resolved resource (resolve.resolve) as pieces of one JSON array: a top node per document
    part, in reading order: an item's body <div>, or the division/paragraph element. Parts whose file or element is
    missing are skipped; nothing at all is yielded if every part is.

    One document is in memory at a time: a whole work is thousands of them (docs/api-design.md, "Whole works")."""
    first = True
    for u in res.units:
        with CONVERTING:
            el = top_element(u.path, u.fragment)
            if el is None:
                continue
            node = json.dumps(element(el), ensure_ascii=False, separators=(",", ":"))
            del el  # it keeps its whole document
        yield ("[" if first else ",") + node
        first = False
    if not first:
        yield "]"


# --- JSON as eXist writes it (Jackson's DefaultPrettyPrinter) ----------------------------------------------

_ESC = {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f"}


def _str(s: str) -> str:
    out = []
    for ch in s:
        if ch in _ESC:
            out.append(_ESC[ch])
        elif ord(ch) < 0x20:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def dumps(value, level: int = 0) -> str:
    """Arrays inline ("[ a, b ]"), objects one key per line, two spaces per object level."""
    if isinstance(value, list):
        return "[ ]" if not value else "[ " + ", ".join(dumps(v, level) for v in value) + " ]"
    if isinstance(value, dict):
        if not value:
            return "{ }"
        pad = "  " * (level + 1)
        body = ",\n".join(f"{pad}{_str(k)} : {dumps(v, level + 1)}" for k, v in value.items())
        return "{\n" + body + "\n" + "  " * level + "}"
    if isinstance(value, str):
        return _str(value)
    raise TypeError(type(value))
