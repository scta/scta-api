"""IIIF building and routing, with SPARQL replaced by fixed rows. Parity with scta.info: scripts/iiif_parity.py."""

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module
from scta_api import iiif

R = "http://scta.info/resource/"
CANVAS = {"surface": R + "cod/1r", "surface_title": "1r", "canvas": "http://x/canvas/1r", "canvas_width": "100",
          "canvas_height": "200", "anno": "http://x/anno", "resource": "http://x/img.jpg", "image_format": "image/jpeg",
          "image_height": "2000", "image_width": "1000", "image_service": "https://img/1r"}


def test_ruby_helpers():
    assert iiif.to_i("12px") == 12 and iiif.to_i(None) == 0 and iiif.to_i("x") == 0
    assert iiif.rsplit_last("Liber 1, Quaestio 2", "Liber 1, ") == "Quaestio 2"
    assert iiif.rsplit_last("Quaestio 2", "Liber 1, ") == "Quaestio 2"
    assert iiif.rsplit_last("", "x") is None
    assert iiif.rsplit_last("Liber 1, ", "Liber 1, ") is None  # Ruby drops trailing empty fields


@pytest.fixture
def client(monkeypatch):
    def select(q):
        if "<http://scta.info/resource/cod> <http://scta.info/property/hasSurface>" in q:
            return [CANVAS, {**CANVAS, "surface": R + "cod/1v", "surface_title": "1v"}]  # facing pages: one canvas
        if " a ?t } LIMIT 1" in q:
            return [{"t": R + "expression"}] if "work1" in q else []
        if "hasManifestation> ?m" in q:
            return [{"m": R + "work1/a", "m_shortid": "work1/a", "m_label": "A", "count": "3"},
                    {"m": R + "work1/critical", "m_shortid": "work1/critical", "m_label": "Crit", "count": "0"}]
        return []
    monkeypatch.setattr(iiif.sparql, "select", select)
    return TestClient(app_module.app)


def test_codex_manifest(client):
    j = client.get("/iiif/codex/cod/manifest").json()
    assert j["@id"] == "http://testserver/iiif/codex/cod/manifest"
    canvases = j["sequences"][0]["canvases"]
    assert len(canvases) == 1  # the second surface on the same canvas is skipped
    img = canvases[0]["images"][0]["resource"]
    assert (img["width"], img["height"]) == (1000, 2000)  # FIX: scta-site wrote the height as the width
    assert img["service"]["profile"] == "http://iiif.io/api/image/2/level2.json"


def test_expression_collection_skips_critical(client):
    j = client.get("/iiif/work1/collection").json()
    assert [m["@id"] for m in j["manifests"]] == ["http://testserver/iiif/work1/a/manifest"]


def test_routing_and_errors(client):
    r = client.get("/iiif/collection/scta", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "http://testserver/iiif/scta/collection"
    assert client.get("/iiif/nothing/collection").status_code == 404
    assert client.get("/iiif/codex/none/manifest").status_code == 404  # no surfaces and no official manifest
    assert client.get("/iiif/a/b/supplement/layer/comments").status_code == 404
    assert client.get("/iiif/iiif-presentation-context.jsonld").json()["@context"]
