"""A minimal SPARQL client for the SCTA triplestore."""

from functools import lru_cache

import httpx

from . import config

SCTA = "http://scta.info/resource/"
SCTAP = "http://scta.info/property/"


def select(query: str) -> list[dict[str, str]]:
    """Run a SELECT query; return one dict per row, {variable: value} (unbound variables left out)."""
    return list(_select(query))


@lru_cache(maxsize=4096)
def _select(query: str) -> tuple[dict[str, str], ...]:
    r = httpx.get(
        config.SPARQL_URL,
        params={"query": query},
        headers={"Accept": "application/sparql-results+json"},
        timeout=60,
    )
    r.raise_for_status()
    rows = r.json()["results"]["bindings"]
    return tuple({k: v["value"] for k, v in row.items()} for row in rows)


def short_id(uri: str) -> str:
    """'http://scta.info/resource/lectio1/critical/transcription' -> 'lectio1/critical/transcription'."""
    return uri.split("/resource/", 1)[1] if "/resource/" in uri else uri
