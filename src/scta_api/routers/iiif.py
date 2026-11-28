"""IIIF Presentation 2 at /api/iiif/v2/..., and the same routes at /iiif/... (the paths scta-site served),
kept as a legacy alias. The building is in `scta_api.iiif`.

The version in the path is the IIIF Presentation API's version: Presentation 3 can be added later at
/api/iiif/v3 beside this one. The alias builds its URLs (`@id`s) under /iiif, so what it serves is what
scta-site served: existing manifest and canvas references, Mirador configurations and aggregators keep working.

Not ported (they stay on scta-site until retired; see docs/iiif.md): the 70 static 2016 manifests at
/iiif/{msname}/manifest, the hard-coded test files at /iiif/{slug}/list/{translation,comments}/{folio},
/iiif/{id}/collection_old, /iiif/testrange/..., and the supplement layer/translation and layer/comments
routes (scta-site answered those with `null`).
"""

from importlib.resources import files

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .. import iiif
from ..web import origin

PREFIX = "/api/iiif/v2"
LEGACY_PREFIX = "/iiif"
STATIC = files("scta_api") / "static"


def _json(fn, *args):
    try:
        out = fn(*args)
    except iiif.NotFound as e:
        raise HTTPException(404, f"no IIIF resource for {e}") from None
    if isinstance(out, str):  # an official manifest fetched from elsewhere, passed through as is
        return Response(out, media_type="application/json")
    return JSONResponse(out)


def make_router(prefix: str, legacy: bool = False) -> APIRouter:
    router = APIRouter(prefix=prefix, tags=["iiif (legacy paths)" if legacy else "iiif"],
                       include_in_schema=not legacy)

    def base(request: Request) -> iiif.Base:
        return iiif.Base(origin(request), prefix)

    @router.get("/iiif-presentation-context.jsonld")
    def presentation_context():
        return Response((STATIC / "iiif-presentation-context.jsonld").read_bytes(), media_type="application/ld+json")

    @router.get("/iiif-image-context.jsonld")
    def image_context():
        return Response((STATIC / "iiif-image-context.jsonld").read_bytes(), media_type="application/ld+json")

    @router.get("/collection/scta")
    def collection_scta(request: Request):
        return RedirectResponse(f"{base(request).iiif}/scta/collection", status_code=302)

    @router.get("/codex/{codex}/manifest")
    def codex_manifest(codex: str, request: Request):
        return _json(iiif.codex_manifest, codex, base(request))

    @router.get("/custom/{shortid}/manifest")
    def custom_manifest(shortid: str, request: Request):
        return _json(iiif.custom_manifest, shortid, base(request))

    @router.get("/{the_id}/collection")
    def collection(the_id: str, request: Request):
        return _json(iiif.collection, the_id, base(request))

    @router.get("/{e}/{m}/manifest")
    def manifest(e: str, m: str, request: Request):
        return _json(iiif.expression_manifest, f"{e}/{m}", base(request))

    @router.get("/{e}/{m}/ranges/toc/wrapper")
    def toc_wrapper(e: str, m: str, request: Request):
        return _json(iiif.toc_wrapper, f"{e}/{m}", base(request))

    @router.get("/{e}/{m}/supplement/{kind:path}")
    def supplement(e: str, m: str, kind: str, request: Request):
        if kind not in iiif.SUPPLEMENT_TYPES:
            raise HTTPException(404, f"no supplement {kind}")
        return _json(iiif.supplement, f"{e}/{m}", iiif.SUPPLEMENT_TYPES[kind], base(request))

    @router.get("/{e}/{m}/notification/{kind:path}")
    def notification(e: str, m: str, kind: str, request: Request):
        if kind not in iiif.SUPPLEMENT_TYPES:
            raise HTTPException(404, f"no notification {kind}")
        return _json(iiif.notification, f"{e}/{m}", iiif.SUPPLEMENT_TYPES[kind], base(request))

    @router.get("/{e}/{m}/service/searchwithin")
    def searchwithin(e: str, m: str):
        return _json(iiif.searchwithin, f"{e}/{m}")

    @router.get("/{e}/{m}/layer/transcription")
    def layer(e: str, m: str, request: Request):
        return _json(iiif.transcription_layer, f"{e}/{m}", base(request))

    @router.get("/{e}/{m}/list/transcription/{folio}")
    def transcription_list(e: str, m: str, folio: str, request: Request):
        return _json(iiif.transcription_list, e, m, folio, base(request))

    return router


router = make_router(PREFIX)
legacy = make_router(LEGACY_PREFIX, legacy=True)
