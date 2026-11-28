"""A minimal SPARQL client for the SCTA triplestore."""

from functools import lru_cache

import httpx

from . import config

SCTA = "http://scta.info/resource/"
SCTAP = "http://scta.info/property/"


class NotFound(Exception):
    """No such SCTA resource (or an id that can't be one)."""


BAD_ID_CHARS = frozenset("'" + '<>"{}|^`\\ \t\n\r')  # ' too: some queries quote an id as a literal


def iri(the_id: str) -> str:
    """`<http://scta.info/resource/{id}>` for a SPARQL query. Raises NotFound for an id that isn't a valid IRI
    path, so a request can't change the query."""
    the_id = the_id.strip("/")
    if not the_id or BAD_ID_CHARS & set(the_id):
        raise NotFound(the_id)
    return f"<{SCTA}{the_id}>"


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
    # blank nodes as "_:b0" (the N-Triples form, and what scta-site's Ruby RDF library wrote), not bare "b0"
    return tuple({k: ("_:" + v["value"] if v["type"] == "bnode" else v["value"]) for k, v in row.items()}
                 for row in rows)


def short_id(uri: str) -> str:
    """'http://scta.info/resource/lectio1/critical/transcription' -> 'lectio1/critical/transcription'."""
    return uri.split("/resource/", 1)[1] if "/resource/" in uri else uri
