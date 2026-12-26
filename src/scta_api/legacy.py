"""The old eXist CSV routes, reproduced so existing clients keep working.

Ports of scta-app's doc/csv.xq (`/csv/<transcriptionid>`), doc/csv-canonical.xq
(`/doc/csv-canonical.xq?eid=`) and tei-to-json.xq (`/tei-to-json.xq?transcriptionid=`), quirks included: the same SPARQL, the same file-path guessing,
the same output bytes; and of doc/constructor.xq (`/document/<transcriptionid>`), the same XML up to white space. Their design is not a model for the new API (docs/api-design.md);
this module exists for compatibility and as a test oracle.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from lxml import etree

from . import config, sparql
from . import tree
from .extract import CONVERTING, NS, Options, paragraphs, parse
from .resolve import repo_dir

R = "http://scta.info/resource/"
P = "http://scta.info/property/"


@dataclass(frozen=True)
class Target:
    path: Path
    element_id: str | None  # None = the body's top-level divs
    cid: str                # top-level id written in the third column


def _csv_query(tid: str) -> str:
    s = sparql.iri(tid)
    return f"""
  SELECT ?type ?item ?topLevelTranscription ?level
  WHERE {{
    {s} <{P}structureType> ?type .
    OPTIONAL {{ {s} <{P}level> ?level . {s} <{P}hasStructureItem> ?item . }}
    OPTIONAL {{ {s} <{P}hasStructureItem> ?item . {s} <{P}isPartOfTopLevelTranscription> ?topLevelTranscription . }}
    OPTIONAL {{ {s} <{P}isPartOfStructureItem> ?item . {s} <{P}isPartOfTopLevelTranscription> ?topLevelTranscription . }}
    OPTIONAL {{ {s} <{P}isPartOfTopLevelTranscription> ?topLevelTranscription . }}
  }}"""


def _tree_query(tid: str) -> str:
    """tei-to-json.xq's query: csv.xq's, plus each item's totalOrderNumber (inside the OPTIONALs) and ORDER BY."""
    s = sparql.iri(tid)
    order = f"?item <{P}isTranscriptionOf> ?m . ?m <{P}isManifestationOf> ?e . ?e <{P}totalOrderNumber> ?order ."
    return f"""
  SELECT ?type ?item ?topLevelTranscription ?level ?order
  WHERE {{
    {s} <{P}structureType> ?type .
    OPTIONAL {{ {s} <{P}level> ?level . {s} <{P}hasStructureItem> ?item . {order} }}
    OPTIONAL {{ {s} <{P}hasStructureItem> ?item . {s} <{P}isPartOfTopLevelTranscription> ?topLevelTranscription . {order} }}
    OPTIONAL {{ {s} <{P}isPartOfStructureItem> ?item . {s} <{P}isPartOfTopLevelTranscription> ?topLevelTranscription . {order} }}
    OPTIONAL {{ {s} <{P}isPartOfTopLevelTranscription> ?topLevelTranscription . {s} <{P}isTranscriptionOf> ?m .
               ?m <{P}isManifestationOf> ?e . ?e <{P}totalOrderNumber> ?order . }}
  }}
  ORDER BY ?order"""


def _document_query(tid: str) -> str:
    """constructor.xq's query: tei-to-json.xq's, plus the elements inside a block (a quotation, a name)."""
    s = sparql.iri(tid)
    order = f"?item <{P}isTranscriptionOf> ?m . ?m <{P}isManifestationOf> ?e . ?e <{P}totalOrderNumber> ?order ."
    element = (f"OPTIONAL {{ {s} <{P}isPartOfStructureBlock> ?block . ?block <{P}isPartOfStructureItem> ?item . "
               f"{s} <{P}isPartOfTopLevelTranscription> ?topLevelTranscription . {order} }}")
    head, tail = _tree_query(tid).rsplit("OPTIONAL", 1)
    return f"{head}{element}\n    OPTIONAL{tail}"


def _canonical_query(eid: str) -> str:
    s = sparql.iri(eid)
    item = (f"?eitem <{P}longTitle> ?itemTitle . ?eitem <{P}hasCanonicalManifestation> ?mitem . "
            f"?mitem <{P}hasCanonicalTranscription> ?item . ?eitem <{P}totalOrderNumber> ?totalOrder .")
    return f"""
  SELECT ?type ?item ?topLevelTranscription ?level ?title ?wikiDataId ?itemTitle
  WHERE {{
    {s} <{P}structureType> ?type .
    {s} <http://purl.org/dc/elements/1.1/title> ?title .
    OPTIONAL {{ {s} <{P}level> ?level . {s} <{P}hasStructureItem> ?eitem . {item} }}
    OPTIONAL {{ {s} <{P}isPartOfTopLevelExpression> ?topLevel . {s} <{P}hasStructureItem> ?eitem . {item} }}
    OPTIONAL {{ {s} <{P}isPartOfStructureItem> ?eitem . {item} {s} <{P}isPartOfTopLevelExpression> ?topLevel . }}
    OPTIONAL {{ {s} <{P}isPartOfStructureBlock> ?block . ?block <{P}isPartOfStructureItem> ?eitem . {item}
               {s} <{P}isPartOfTopLevelExpression> ?topLevel . }}
    OPTIONAL {{ {s} <{P}isPartOfTopLevelExpression> ?topLevel . {s} <{P}longTitle> ?itemTitle .
               {s} <{P}hasCanonicalManifestation> ?mitem . ?mitem <{P}hasCanonicalTranscription> ?item .
               {s} <{P}totalOrderNumber> ?totalOrder . }}
  }}
  ORDER BY ?totalOrder"""


def _targets(the_id: str, rows: list[dict]) -> list[Target]:
    """The XQuery's path logic, applied to each SPARQL row."""
    first = the_id.split("/")[0]
    out = []
    for row in rows:
        level = row.get("level")
        typ = row["type"].rsplit("/", 1)[-1]
        if typ != "structureItem":
            if "item" not in row:
                continue
            parts = sparql.short_id(row["item"]).split("/")
        else:
            parts = the_id.split("/")
        itemid = parts[0]
        if "critical" in parts:
            fileid = parts[0]
        else:
            # concat($a[2], "_", $a[1]): a missing part is an empty string, giving a path that doesn't exist
            fileid = f"{parts[1] if len(parts) > 1 else ''}_{parts[0]}"
        cid = sparql.short_id(row.get("topLevelTranscription", "")).split("/")[0] if row.get("topLevelTranscription") else ""
        folder = first if level == "1" else cid
        path = repo_dir(folder) / itemid / f"{fileid}.xml"
        element_id = None if typ in ("structureCollection", "structureItem") else first
        out.append(Target(path, element_id, first if level == "1" else cid))
    return out


def _render(targets: list[Target], opts: Options, fmt: str) -> str:
    out = []
    for t in targets:
        if not t.path.is_file():
            continue  # eXist's doc() of a missing file is empty: no rows
        with CONVERTING:
            ps = paragraphs(t.path, opts, t.element_id)
        for n, p in enumerate(ps):
            pid = p.id if p.id is not None else f"tmp:{t.cid}:{n}"  # eXist's generate-id can't be reproduced
            out.append(p.text if fmt == "text" else f"{pid},{p.text}, {t.cid}\n")
    return "".join(out)


def csv(transcription_id: str, quote: str = "true", pct: str = "false", fmt: str = "json") -> str:
    """GET /csv/<transcriptionid> (csv.xq). `fmt` is the XQuery's `format`: only 'text' changes anything."""
    opts = Options(quotes=quote == "true", punctuation=pct == "true")
    try:
        rows = sparql.select(_csv_query(transcription_id))
    except sparql.NotFound:  # an id that can't be an IRI: no rows, as for any unknown id
        rows = []
    return _render(_targets(transcription_id, rows), opts, fmt)


def csv_canonical(eid: str, quote: str = "true", pct: str = "false", fmt: str = "json") -> str:
    """GET /doc/csv-canonical.xq?eid= (csv-canonical.xq). In practice it only works for top-level expressions."""
    opts = Options(quotes=quote == "true", punctuation=pct == "true", amp_to_et=True)
    try:
        rows = sparql.select(_canonical_query(eid))
    except sparql.NotFound:  # an id that can't be an IRI: no rows, as for any unknown id
        rows = []
    return _render(_targets(eid, rows), opts, fmt)


def tree_nodes(targets: list[Target], exist_quirks: bool = False) -> Iterator[str]:
    """tei-to-json.xq's loop: per SPARQL row, the item's body div (or the element with the id) as a tree, already
    written as eXist's JSON. A missing file or element gives nothing for that row. One document in memory at a time."""
    for t in targets:
        with CONVERTING:
            el = tree.top_element(t.path, t.element_id)
            if el is None:
                continue
            node = tree.dumps([tree.element(el, exist_quirks)])
            del el  # it keeps its whole document
        yield node


def tei_to_json(transcription_id: str) -> Iterator[str]:
    """GET /tei-to-json.xq?transcriptionid= , in pieces. eXist writes a single result as itself, several as an array."""
    try:
        rows = sparql.select(_tree_query(transcription_id))
    except sparql.NotFound:
        rows = []
    results = tree_nodes(_targets(transcription_id, rows), exist_quirks=True)
    first, second = next(results, None), next(results, None)
    if first is None:
        yield "[ ]"
    elif second is None:
        yield first
    else:
        yield "[ " + first
        yield ", " + second
        first = second = None
        for node in results:
            yield ", " + node
        yield " ]"


def document(transcription_id: str) -> Iterator[bytes]:
    """GET /document/<transcriptionid> (constructor.xq), in pieces: always a TEI document with an empty header, whose
    body holds the item's divs (each item's, for a collection), or the division, paragraph or element with the id.
    Clients rely on that <body> (lbp-print-api, lbp-to-typst); /api/corpus/v1/texts/{id}?format=xml gives a bare <p>
    for a paragraph. An id with no text (a wrong one, or an expression's) gives an empty body, as in eXist."""
    try:
        rows = sparql.select(_document_query(transcription_id))
    except sparql.NotFound:
        rows = []
    title = escape(f"http://scta.info/resoure/{transcription_id}")  # "resoure": eXist's spelling
    yield (f'<TEI xmlns="{NS["tei"]}"><teiHeader><fileDesc><titleStmt><title>{title}</title></titleStmt>'
           "<publicationStmt><p/></publicationStmt><sourceDesc><p/></sourceDesc></fileDesc></teiHeader>"
           "<text><body>").encode()
    for t in _targets(transcription_id, rows):
        if not t.path.is_file():
            continue
        with CONVERTING:
            doc = parse(t.path)
            if t.element_id is None:
                els = doc.xpath("/tei:TEI/tei:text/tei:body/tei:div", namespaces=NS)
            else:
                els = doc.xpath("/tei:TEI/tei:text/tei:body//*[@xml:id=$id]", namespaces=NS, id=t.element_id)
            piece = b"".join(etree.tostring(el, encoding="utf-8", with_tail=False) for el in els)
            del doc, els  # one document in memory at a time
        yield piece
    yield b"</body></text></TEI>"
