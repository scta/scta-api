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
    monkeypatch.setattr(nav, "ancestors", lambda the_id: [GROUP])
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


def test_nav_ancestors_authors_and_question_titles(client, monkeypatch):
    item = nav.Node("q1", "Quaestio 1", "expression", "structureItem", 3,
                    authors=(("per-a", "Petrus"), ("per-b", None)), question_title="Utrum deus sit")
    monkeypatch.setattr(nav, "children", lambda the_id, kind="parts": [item])
    j = client.get("/api/corpus/v1/nav/work1").json()
    assert j["ancestors"] == [j["parent"]]
    child = j["children"][0]
    assert child["authors"] == [{"id": "per-a", "title": "Petrus"}, {"id": "per-b", "title": None}]
    assert child["questionTitle"] == "Utrum deus sit"
    assert "authors" not in j["parent"] and "questionTitle" not in j["parent"]  # only when the graph has them


# --- the graph lookups themselves, with sparql.select replaced by fixed rows ---------------------------------

R = "http://scta.info/resource/"


def test_children_merge_repeated_rows_and_keep_every_author(monkeypatch):
    rows = [
        {"x": R + "w1", "title": "Commentarius", "type": R + "expression", "author": R + "per-a", "authorTitle": "A"},
        {"x": R + "w1", "title": "Commentarius", "type": R + "expression", "author": R + "per-b", "authorTitle": "B"},
        {"x": R + "w1", "title": "Commentarius", "type": R + "expression", "author": R + "per-a", "authorTitle": "A"},
        {"x": R + "w2", "title": "Lectura", "type": R + "expression", "qt": "  Utrum\n  deus sit "},
        {"x": R + "w3", "title": "Quaestio", "type": R + "expression", "qt": " "},
    ]
    monkeypatch.setattr(nav.sparql, "select", lambda q: rows)
    w1, w2, w3 = nav.children("sententiae")
    assert w1.authors == (("per-a", "A"), ("per-b", "B"))
    assert w2.question_title == "Utrum deus sit" and w2.authors == ()
    assert w3.question_title is None  # a blank questionTitle is no question title


def test_ancestors_follow_the_parent_chain_top_down(monkeypatch):
    rows = [
        {"x": R + "p1", "title": "Paragraph", "up": R + "d1"},
        {"x": R + "d1", "title": "Quaestio", "up": R + "i1"},
        {"x": R + "i1", "title": "Lectio 1", "up": R + "w1"},
        {"x": R + "w1", "title": "Work", "up": R + "g1"},
        {"x": R + "w1", "title": "Work", "up": R + "g2"},  # in two work groups: the first by id
        {"x": R + "g1", "title": "Group 1"},
        {"x": R + "g2", "title": "Group 2"},
    ]
    monkeypatch.setattr(nav.sparql, "select", lambda q: rows)
    assert [a.id for a in nav.ancestors("p1")] == ["g1", "w1", "i1", "d1"]
    assert nav.ancestors("g1") == []


def test_ancestors_stop_at_a_cycle(monkeypatch):
    rows = [{"x": R + "a", "up": R + "b", "title": "A"}, {"x": R + "b", "up": R + "a", "title": "B"}]
    monkeypatch.setattr(nav.sparql, "select", lambda q: rows)
    assert [a.id for a in nav.ancestors("a")] == ["b"]
