"""The SCTA interpretation API, v1: generated summaries, claims and concepts of SCTA texts, from the interpretation
index (interpretation_index.py, built from the interpretation.json files in scta-texts).

The routes and record shape are those of the former scta-interpretation service, at the same public paths, so its
clients (scta-wiki's tools, the docs' examples) work unchanged. User docs: docs/interpretation-api.md.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from .. import interpretation_index as idx
from ..web import origin

PREFIX = "/api/interpretation/v1"
router = APIRouter(prefix=PREFIX, tags=["interpretation"])


class Interpretation(BaseModel):
    id: str
    work_id: str
    section_id: str
    summary: str | None = None
    claims: list[str] = []
    concepts: list[str] = []
    level: str | None = None
    generation_method: str | None = None
    context_ids: list[str] | None = None
    input_ids: list[str] | None = None
    model: str | None = None
    prompt_version: str | None = None
    generated_at: str | None = None
    source_commit: str | None = None


class BatchRequest(BaseModel):
    ids: list[str]


class BatchResponse(BaseModel):
    data: list[Interpretation]
    missing: list[str]


class FieldResponse(BaseModel):
    id: str
    field: str
    value: Any


class SearchResponse(BaseModel):
    data: list[str] | list[Interpretation]


def _run(fn, *args):
    try:
        return fn(*args)
    except idx.Unavailable as e:
        raise HTTPException(503, str(e), headers={"Retry-After": "60"}) from None


@router.get("/")
def index(request: Request):
    b = origin(request) + PREFIX
    return {
        "service": "SCTA interpretation API",
        "version": "v1",
        "description": "Generated summaries, claims and concepts of SCTA texts, from a paragraph up to a whole work: "
                       "made by a language model from the Latin text, recorded with the model and the text's "
                       "version. Compiled from the interpretation.json files in the scta-texts repos, daily.",
        "routes": {"one": f"{b}/interpretations/{{id}}", "field": f"{b}/interpretations/{{id}}?field=summary",
                   "batch": f"{b}/interpretations/batch?ids=a,b (or POST {{\"ids\": [...]}})",
                   "by concept": f"{b}/search/concept?concept=divine%20ubiquity",
                   "by text": f"{b}/search/text?q=everywhere"},
        "docs": f"{b}/docs",
    }


@router.get("/health")
def health():
    """The number of interpretations served (503 before the first index is built). Kept from the former service."""
    return {"status": "ok", "interpretations": _run(idx.count)}


@router.post("/interpretations/batch", response_model=BatchResponse)
def batch_post(body: BatchRequest):
    """Interpretations of several ids, in the order asked; `missing` lists the ids that have none."""
    data, missing = _run(idx.get_many, body.ids)
    return {"data": data, "missing": missing}


@router.get("/interpretations/batch", response_model=BatchResponse)
def batch_get(ids: list[str] = Query(default=[], description="Ids, repeated (?ids=a&ids=b) or comma-separated.")):
    """The same as the POST, for a few ids."""
    data, missing = _run(idx.get_many, [i for raw in ids for i in raw.split(",") if i])
    return {"data": data, "missing": missing}


@router.get("/interpretations/{interp_id}", response_model=Interpretation | FieldResponse)
def get_interpretation(interp_id: str, field: str | None = Query(default=None, description="Only this field.")):
    """The interpretation of one SCTA id (a paragraph, or a part of a work up to the whole work), or one field of it."""
    if field is not None and field not in idx.FIELDS:
        raise HTTPException(400, f"invalid field: {field}")
    record = _run(idx.get, interp_id)
    if record is None:
        raise HTTPException(404, "id not found")
    return record if field is None else {"id": interp_id, "field": field, "value": record[field]}


@router.get("/search/concept", response_model=SearchResponse)
def search_concept(concept: str, full: bool = False):
    """Ids tagged with a concept (matched exactly, case ignored); `full=true` gives the records."""
    ids = _run(idx.by_concept, concept)
    return {"data": _run(idx.get_many, ids)[0] if full else ids}


@router.get("/search/text", response_model=SearchResponse)
def search_text(q: str, full: bool = False):
    """Ids whose summary or claims contain `q` (a substring); `full=true` gives the records."""
    ids = _run(idx.by_text, q)
    return {"data": _run(idx.get_many, ids)[0] if full else ids}
