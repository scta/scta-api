"""The interactive docs: one page per API under its own prefix, and an index at /api/docs (apidocs.py).
Nothing at FastAPI's default /docs: on scta.info that belongs to scta-docs."""

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module


@pytest.fixture(scope="module")
def c():
    return TestClient(app_module.app)


@pytest.mark.parametrize("prefix, title, own, other", [
    ("/api/corpus/v1", "SCTA corpus API", "/api/corpus/v1/texts/{the_id}", "/api/resource/v1/resources/{the_id}"),
    ("/api/resource/v1", "SCTA resource API", "/resource/{the_id}", "/api/corpus/v1/texts/{the_id}"),
    ("/api/iiif/v2", "SCTA IIIF Presentation 2", "/api/iiif/v2/collection/scta", "/oai"),
    ("/api/interpretation/v1", "SCTA interpretation API", "/api/interpretation/v1/interpretations/{interp_id}",
     "/api/lines/v1/"),
])
def test_each_api_has_its_own_docs(c, prefix, title, own, other):
    schema = c.get(f"{prefix}/openapi.json").json()
    assert schema["info"]["title"] == title
    assert own in schema["paths"] and other not in schema["paths"]
    assert not any(p.startswith(("/iiif/", "/exist/")) for p in schema["paths"])  # legacy aliases: prose only
    page = c.get(f"{prefix}/docs")
    assert page.status_code == 200 and f"{prefix}/openapi.json" in page.text


def test_index_lists_every_api(c):
    page = c.get("/api/docs").text
    for href in ("/api/corpus/v1/docs", "/api/resource/v1/docs", "/api/iiif/v2/docs",
                 "/api/interpretation/v1/docs", "/api/similarity/v1/docs", "/docs/oai/"):
        assert f'href="{href}"' in page


def test_no_app_wide_docs(c):
    for path in ("/docs", "/openapi.json", "/api/openapi.json", "/redoc"):
        assert c.get(path).status_code == 404


def test_gzip_when_accepted(c):
    r = c.get("/api/corpus/v1/openapi.json", headers={"Accept-Encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and "Accept-Encoding" in r.headers["vary"]
    assert "content-encoding" not in c.get("/api/corpus/v1/openapi.json",
                                           headers={"Accept-Encoding": "identity"}).headers
