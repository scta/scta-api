"""HTTP layer. For now: the legacy eXist routes (at their old paths, so a Traefik rule on
exist.scta.info can point at this app) and a health check. The new SCTA text API and DTS come next
(docs/api-design.md)."""

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from . import legacy

app = FastAPI(title="SCTA text service")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"])

EXIST = "/exist/apps/scta-app"


@app.get("/health")
def health():
    return {"ok": True}


@app.get(EXIST + "/csv/{transcription_id:path}", response_class=PlainTextResponse)
def legacy_csv(transcription_id: str, quote: str = "true", pct: str = "false", format: str = "json"):
    return legacy.csv(transcription_id, quote, pct, format)


@app.get(EXIST + "/doc/csv-canonical.xq", response_class=PlainTextResponse)
def legacy_csv_canonical(eid: str = Query("plaoulreportatio"), quote: str = "true", pct: str = "false",
                         format: str = "json"):
    return legacy.csv_canonical(eid, quote, pct, format)
