"""The old eXist text routes at their old paths, for a Traefik rule on exist.scta.info."""

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse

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
