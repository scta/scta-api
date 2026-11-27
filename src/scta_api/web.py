"""Helpers shared by the routers."""

from fastapi import Request

from . import config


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
