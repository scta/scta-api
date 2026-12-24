"""Helpers shared by the routers."""

from collections.abc import Iterator
from itertools import chain, islice

from fastapi import HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from . import config, texts_sync


def require_texts():
    """503 while the texts are still being downloaded (SCTA_TEXTS_SYNC=github, first sync not finished)."""
    if not texts_sync.ready():
        raise HTTPException(503, "the texts are still loading (this instance just started); try again in a few minutes",
                            headers={"Retry-After": "120"})


def in_pieces(pieces: Iterator[str | bytes], media_type: str) -> Response:
    """A response from a generator that converts one document at a time. A short one (an item, a division, a paragraph:
    up to three pieces) is sent whole, with its Content-Length; a longer one (a whole work) as it is made, so that it is
    never all in memory. The first pieces are made here, so an error in them is still an ordinary error response; one
    later on cuts the connection, which a client sees as a failed request, not as a complete answer."""
    head = list(islice(pieces, 4))
    if len(head) < 4:
        return Response((b"" if head and isinstance(head[0], bytes) else "").join(head), media_type=media_type)
    return StreamingResponse(chain(head, pieces), media_type=media_type)


def origin(request: Request) -> str:
    """'https://scta.info' when deployed, 'http://localhost:8010' locally.

    SCTA_PUBLIC_ORIGIN wins if set; otherwise it comes from the request, honoring the
    X-Forwarded-Proto/Host headers Traefik sends."""
    if config.PUBLIC_ORIGIN:
        return config.PUBLIC_ORIGIN.rstrip("/")
    h = request.headers
    scheme = h.get("x-forwarded-proto", request.url.scheme)
    host = h.get("x-forwarded-host", h.get("host", request.url.netloc))
    return f"{scheme}://{host}"


SCTA_RESOURCE = ("http://scta.info/resource/", "https://scta.info/resource/")


class OtherIRI(Exception):
    """`?resource=` named an IRI outside http://scta.info/resource/ (not served yet: 404)."""


def resource_id(path_id: str, resource: str | None) -> tuple[str, bool]:
    """The SCTA id a request names, and whether it came from `?resource=` (the alternative to the path).

    `resource` is an SCTA id or a full IRI (http or https://scta.info/resource/...). Both forms at once, or
    neither, is a 400 (raised by the caller as ValueError's message)."""
    path_id = path_id.strip("/")
    if resource is None:
        if not path_id:
            raise ValueError("name a resource: in the path, or as ?resource=<id or IRI>")
        return path_id, False
    if path_id:
        raise ValueError("name the resource once: in the path or as ?resource=, not both")
    value = resource.strip()
    for prefix in SCTA_RESOURCE:
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    else:
        if value.startswith(("http://", "https://")):
            raise OtherIRI(value)
    value = value.strip("/")
    if not value:
        raise ValueError("?resource= is empty")
    return value, True


def canonical(response, url: str):
    """Mark a `?resource=` answer with its canonical (path-form) URL."""
    link = response.headers.get("Link")
    response.headers["Link"] = f'<{url}>; rel="canonical"' + (f", {link}" if link else "")
    response.headers["Content-Location"] = url
    return response
