"""The old eXist text routes at their old paths, for a Traefik rule on exist.scta.info."""

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse, Response

from .. import legacy
from ..web import require_texts

EXIST = "/exist/apps/scta-app"
router = APIRouter(prefix=EXIST, tags=["legacy"])


@router.get("/csv/{transcription_id:path}", response_class=PlainTextResponse)
def legacy_csv(transcription_id: str, quote: str = "true", pct: str = "false", format: str = "json"):
    require_texts()
    return legacy.csv(transcription_id, quote, pct, format)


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
    return Response(legacy.tei_to_json(transcriptionid), media_type="application/json;charset=utf-8")
