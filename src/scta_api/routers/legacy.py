"""The old eXist text routes at their old paths, for a Traefik rule on exist.scta.info."""

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse

from .. import legacy
from ..web import in_pieces, require_texts

EXIST = "/exist/apps/scta-app"
router = APIRouter(prefix=EXIST, tags=["legacy"])


@router.get("/csv/{transcription_id:path}", response_class=PlainTextResponse)
def legacy_csv(transcription_id: str, quote: str = "true", pct: str = "false", format: str = "json"):
    require_texts()
    return legacy.csv(transcription_id, quote, pct, format)


@router.get("/document/{transcription_id:path}")
def legacy_document(transcription_id: str):
    """The address in every transcription's `hasXML`. New clients: /api/corpus/v1/texts/{id}?format=xml."""
    require_texts()
    r = in_pieces(legacy.document(transcription_id), "application/xml")
    r.headers["Access-Control-Allow-Origin"] = "*"  # as eXist
    return r


@router.get("/doc/csv-canonical.xq", response_class=PlainTextResponse)
def legacy_csv_canonical(eid: str = Query("plaoulreportatio"), quote: str = "true", pct: str = "false",
                         format: str = "json"):
    require_texts()
    return legacy.csv_canonical(eid, quote, pct, format)


@router.get("/tei-to-json.xq")
def legacy_tei_to_json(transcriptionid: str = Query("lectio1/critical/transcription"), quote: str = "true",
                       pct: str = "false", format: str = "json"):
    """tei-to-json.xq, byte-identical to eXist (quote, pct and format are accepted and ignored, as there).
    New clients: /api/corpus/v1/views/tree/{id}."""
    require_texts()
    return in_pieces(legacy.tei_to_json(transcriptionid), "application/json;charset=utf-8")
