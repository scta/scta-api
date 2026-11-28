"""Resource descriptions and content negotiation, with SPARQL replaced by fixed rows."""

import pytest
import rdflib
from fastapi.testclient import TestClient
from rdflib.compare import isomorphic

from scta_api import app as app_module
from scta_api import resource
from scta_api.routers.resource import negotiate

S = "http://scta.info/resource/"
TRIPLES = [
    {"p": resource.RDF_TYPE, "o": S + "expression", "iri": "true"},
    {"p": resource.DC_TITLE, "o": "Lectio 1", "iri": "false", "dt": "http://www.w3.org/2001/XMLSchema#string"},
    {"p": "http://purl.org/dc/terms/isPartOf", "o": S + "book1", "iri": "true"},
    {"p": "http://www.loc.gov/loc.terms/relators/AUT", "o": S + "plaoul", "iri": "true"},
    {"p": "http://www.w3.org/2002/07/owl#sameAs", "o": "http://www.wikidata.org/entity/Q1", "iri": "true"},
    {"p": "http://scta.info/property/note", "o": "Latina", "iri": "false", "lang": "la"},
]
TON = "http://scta.info/property/totalOrderNumber"
LINKED = [  # facts about linked resources: titles, an order number, an author with the author's title
    {"o": S + "book1", "q": resource.DC_TITLE, "v": "Book  1\n"},
    {"o": S + "book1", "q": TON, "v": "0002"},
    {"o": S + "book1", "q": resource.AUT, "v": S + "plaoul", "vt": "Peter Plaoul"},
    {"o": S + "plaoul", "q": resource.DC_TITLE, "v": "Peter Plaoul"},
]


@pytest.fixture
def client(monkeypatch):
    def select(q):
        if "<http://scta.info/resource/lectio1> ?p ?o }" in q:
            return TRIPLES
        if "FILTER(isIRI(?o))" in q and "lectio1" in q:
            return LINKED
        if "?s <http://www.loc.gov/loc.terms/relators/AUT> <http://scta.info/resource/plaoul>" in q:
            return [{"s": S + f"w{i}", "p": "http://www.loc.gov/loc.terms/relators/AUT", "t": f"W{i}"} for i in range(3)]
        return []
    monkeypatch.setattr(resource, "select", select)
    return TestClient(app_module.app)


def test_jsonld_shape(client):
    j = client.get("/api/resource/v1/resources/lectio1").json()
    assert j["@id"] == S + "lectio1" and j["@type"] == ["sctar:expression"]
    assert j["dc:title"] == ["Lectio 1"]
    assert j["dcterms:isPartOf"] == [{"@id": S + "book1", "dc:title": ["Book 1"], "sctap:totalOrderNumber": ["0002"],
                                      "role:AUT": [{"@id": S + "plaoul", "dc:title": ["Peter Plaoul"]}]}]
    assert j["role:AUT"] == [{"@id": S + "plaoul", "dc:title": ["Peter Plaoul"]}]
    assert j["owl:sameAs"] == [{"@id": "http://www.wikidata.org/entity/Q1"}]
    assert j["sctap:note"] == [{"@value": "Latina", "@language": "la"}]
    assert all(j["@context"][k] == {"@container": "@set"} for k in j if not k.startswith("@"))
    assert j["@context"]["sctap:totalOrderNumber"] == {"@container": "@set"}


def test_concise_view(client):
    j = client.get("/api/resource/v1/resources/lectio1?view=concise").json()
    assert j["dcterms:isPartOf"] == [{"@id": S + "book1"}] and j["role:AUT"] == [{"@id": S + "plaoul"}]
    g = rdflib.Graph().parse(data=client.get("/api/resource/v1/resources/lectio1?view=concise&format=ttl").text,
                             format="turtle")
    assert len(g) == len(TRIPLES) and all(s == rdflib.URIRef(S + "lectio1") for s, _, _ in g)
    r = client.get("/resource/lectio1?view=concise", headers={"Accept": "text/turtle"})
    assert r.headers["content-location"].endswith("/resources/lectio1?format=ttl&view=concise")
    assert client.get("/api/resource/v1/resources/lectio1?view=bare").status_code == 400


def test_formats_are_one_graph(client):
    graphs = []
    for f, parser in [("jsonld", "json-ld"), ("ttl", "turtle"), ("rdf", "xml"), ("nt", "nt")]:
        g = rdflib.Graph()
        g.parse(data=client.get(f"/api/resource/v1/resources/lectio1?format={f}").text, format=parser)
        graphs.append(g)
    # own triples + book1's title, order, author + plaoul's title (stated once though it comes twice)
    assert len(graphs[0]) == len(TRIPLES) + 4
    assert all(isomorphic(graphs[0], g) for g in graphs)


@pytest.mark.parametrize("accept,media", [
    (None, "application/ld+json"),
    ("*/*", "application/ld+json"),
    ("text/turtle", "text/turtle"),
    ("application/json", "application/json"),
    ("text/turtle;q=0.5, application/rdf+xml", "application/rdf+xml"),
    ("text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "text/html"),
])
def test_dereference(client, accept, media):
    r = client.get("/resource/lectio1", headers={"Accept": accept} if accept else {})
    assert r.status_code == 200 and r.headers["content-type"].startswith(media)
    assert "Accept" in r.headers["vary"] and 'rel="alternate"' in r.headers["link"]
    if media != "text/html":
        assert r.headers["content-location"].startswith("http://testserver/api/resource/v1/resources/lectio1?format=")


def test_dereference_errors(client):
    assert client.get("/resource/lectio1", headers={"Accept": "image/png"}).status_code == 406
    assert client.get("/resource/nothing", headers={"Accept": "text/turtle"}).status_code == 404
    assert client.get("/resource/a%3E%20%3Fp", headers={"Accept": "text/turtle"}).status_code == 404


def test_incoming_paging(client):
    j = client.get("/api/resource/v1/incoming/plaoul?property=role:AUT&limit=2").json()
    assert [i["@id"] for i in j["items"]] == [S + "w0", S + "w1"]
    assert j["next"].endswith("?limit=2&offset=2&property=role:AUT")
    assert client.get("/api/resource/v1/incoming/plaoul?property=not%20an%20iri").status_code == 400


def test_negotiate_without_html():
    assert negotiate("text/html", html=False) is None
    assert negotiate("text/html, */*;q=0.1", html=False) == "jsonld"


def test_query_form(client):
    path = client.get("/api/resource/v1/resources/lectio1?format=ttl")
    for value in ("lectio1", "http://scta.info/resource/lectio1"):
        r = client.get("/api/resource/v1/resources", params={"resource": value, "format": "ttl"})
        assert r.status_code == 200 and r.text == path.text
        assert r.headers["content-location"] == "http://testserver/api/resource/v1/resources/lectio1?format=ttl"
        assert r.headers["link"].startswith('<http://testserver/api/resource/v1/resources/lectio1?format=ttl>; rel="canonical", ')
    j = client.get("/api/resource/v1/incoming?resource=http://scta.info/resource/plaoul&property=role:AUT&limit=2")
    assert j.json()["next"].startswith("http://testserver/api/resource/v1/incoming/plaoul?")
    assert j.headers["content-location"].startswith("http://testserver/api/resource/v1/incoming/plaoul?limit=2")
    assert client.get("/api/resource/v1/resources/lectio1?resource=lectio1").status_code == 400
    assert client.get("/api/resource/v1/resources").status_code == 422  # missing required ?resource=
    assert client.get("/api/resource/v1/resources?resource=http://scta.info/property/level").status_code == 404
