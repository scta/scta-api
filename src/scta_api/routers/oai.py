"""OAI-PMH at /oai (GET and POST, as the protocol requires). The protocol itself is in `scta_api.oai`."""

from fastapi import APIRouter, Request
from fastapi.responses import Response

from .. import oai
from ..web import origin

PATH = "/oai"
router = APIRouter(tags=["oai"])


async def _respond(request: Request) -> Response:
    params = list(request.query_params.multi_items())
    if request.method == "POST":
        params += [(k, v) for k, v in (await request.form()).multi_items() if isinstance(v, str)]
    body = oai.respond(params, origin(request) + PATH)
    return Response(body, media_type="text/xml; charset=utf-8", headers={"Access-Control-Allow-Origin": "*"})


router.add_api_route(PATH, _respond, methods=["GET", "POST"], include_in_schema=True)
