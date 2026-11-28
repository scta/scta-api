"""The old eXist CSV routes, reproduced so existing clients keep working.

Ports of scta-app's doc/csv.xq (`/csv/<transcriptionid>`) and doc/csv-canonical.xq
(`/doc/csv-canonical.xq?eid=`), quirks included: the same SPARQL, the same file-path guessing,
the same output bytes. Their design is not a model for the new API (docs/api-design.md);
this module exists for compatibility and as a test oracle.
"""

from dataclasses import dataclass
from pathlib import Path

from . import config, sparql
from .extract import Options, paragraphs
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
        for n, p in enumerate(paragraphs(t.path, opts, t.element_id)):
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
