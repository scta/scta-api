"""/nav response shape and links, with the graph lookups replaced by fixed data."""

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module
from scta_api.routers import corpus as corpus_router
from scta_api import nav
from scta_api.resolve import NotFound

WORK = nav.Node("work1", "A Commentary", "expression", "structureCollection", 1)
GROUP = nav.Node("sententiae", "Sentences Commentaries", "workGroup", None, None)
BOOK = nav.Node("book1", "Book 1", "expression", "structureCollection", 2)
DANGLING = nav.Node("ghost", None, "resource", None, None)
CRIT = nav.Node("work1/critical", "A Commentary [Critical]", "manifestation", "structureCollection", 1, canonical=True)


@pytest.fixture
def client(monkeypatch):
    def node(the_id):
        if the_id != "work1":
            raise NotFound(the_id)
        return WORK
    monkeypatch.setattr(nav, "node", node)
    monkeypatch.setattr(nav, "parent", lambda the_id: GROUP)
    monkeypatch.setattr(nav, "children", lambda the_id, kind="parts": [BOOK, DANGLING])
    monkeypatch.setattr(nav, "versions", lambda the_id, kind: [CRIT])
    return TestClient(app_module.app)


def test_nav_shape(client):
    j = client.get("/api/corpus/v1/nav/work1").json()
    assert j["text"] == "http://testserver/api/corpus/v1/texts/work1"
    assert j["parent"] == {"id": "sententiae", "title": "Sentences Commentaries", "type": "workGroup",
                           "nav": "http://testserver/api/corpus/v1/nav/sententiae"}  # a work group has no text link
    assert j["children"][0]["nav"] == "http://testserver/api/corpus/v1/nav/book1"
    assert "text" not in j["children"][1]  # dangling child: no text link
    assert j["manifestations"][0]["canonical"] is True
    assert j["childrenType"] == "parts"


def test_links_behind_the_traefik_prefix(client):
    j = client.get("/api/corpus/v1/nav/work1", headers={"x-forwarded-proto": "https", "x-forwarded-host": "scta.info"}).json()
    assert j["nav"] == "https://scta.info/api/corpus/v1/nav/work1"
    assert j["text"] == "https://scta.info/api/corpus/v1/texts/work1"


def test_nav_errors(client):
    assert client.get("/api/corpus/v1/nav/missing").status_code == 404
    assert client.get("/api/corpus/v1/nav/work1?children=bogus").status_code == 422


def test_root_and_health(client):
    assert client.get("/health").json()["apis"] == ["corpus", "legacy", "oai", "resource", "iiif", "lines", "interpretation", "citations", "mcp"]
    assert client.get("/").json()["apis"]["corpus"] == "http://testserver/api/corpus/v1/"


def test_nav_query_form(client):
    j = client.get("/api/corpus/v1/nav?resource=http://scta.info/resource/work1&children=items")
    assert j.status_code == 200 and j.json()["id"] == "work1"
    assert j.headers["content-location"] == "http://testserver/api/corpus/v1/nav/work1?children=items"
    assert j.json()["nav"] == "http://testserver/api/corpus/v1/nav/work1"  # links use the path form
