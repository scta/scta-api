"""IIIF building and routing, with SPARQL replaced by fixed rows. Parity with scta.info: scripts/iiif_parity.py."""

import json
import re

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
    j = client.get("/api/iiif/v2/codex/cod/manifest").json()
    assert j["@id"] == "http://testserver/api/iiif/v2/codex/cod/manifest"
    canvases = j["sequences"][0]["canvases"]
    assert len(canvases) == 1  # the second surface on the same canvas is skipped
    img = canvases[0]["images"][0]["resource"]
    assert (img["width"], img["height"]) == (1000, 2000)  # FIX: scta-site wrote the height as the width
    assert img["service"]["profile"] == "http://iiif.io/api/image/2/level2.json"


def test_expression_collection_skips_critical(client):
    j = client.get("/api/iiif/v2/work1/collection").json()
    assert [m["@id"] for m in j["manifests"]] == ["http://testserver/api/iiif/v2/work1/a/manifest"]


def test_routing_and_errors(client):
    r = client.get("/api/iiif/v2/collection/scta", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "http://testserver/api/iiif/v2/scta/collection"
    assert client.get("/api/iiif/v2/nothing/collection").status_code == 404
    assert client.get("/api/iiif/v2/codex/none/manifest").status_code == 404  # no surfaces and no official manifest
    assert client.get("/api/iiif/v2/a/b/supplement/layer/comments").status_code == 404
    assert client.get("/api/iiif/v2/iiif-presentation-context.jsonld").json()["@context"]


def test_legacy_alias_keeps_scta_site_urls(client):
    """/iiif/... serves the same JSON as /api/iiif/v2/..., with its URLs under /iiif (as scta-site gave them),
    except the annotation lists and search, which are new and only under /api/iiif/v2."""
    services = re.compile(r"http://testserver/api/iiif/v2/codex/[^/]+/(search|list/)")
    for path in ("/codex/cod/manifest", "/work1/collection"):
        new = client.get("/api/iiif/v2" + path).text
        old = client.get("/iiif" + path).text
        manifest_urls = lambda t: re.sub(r"http://testserver/api/iiif/v2/(?!codex/[^/]+/(search|list/))",  # noqa: E731
                                         "http://testserver/iiif/", t)
        assert old == manifest_urls(new)
        assert not re.search(r"/api/iiif/v2/(?!codex/[^/]+/(search|list/))", old)
    assert services.search(client.get("/iiif/codex/cod/manifest").text)
    r = client.get("/iiif/collection/scta", follow_redirects=False)
    assert r.headers["location"] == "http://testserver/iiif/scta/collection"
    assert client.get("/iiif/iiif-presentation-context.jsonld").status_code == 200


def test_official_manifest_loop_guard(monkeypatch):
    for url in ("https://scta.info/iiif/codex/x/manifest", "https://scta.info/api/iiif/v2/codex/x/manifest"):
        monkeypatch.setattr(iiif, "official_manifest_url", lambda codex, url=url: url)
        with pytest.raises(iiif.NotFound):
            iiif.official_manifest("x", iiif.Base("https://scta.info", "/api/iiif/v2"))


def test_manifests_point_to_the_line_index_services(client):
    for prefix in ("/api/iiif/v2", "/iiif"):  # the legacy alias too: the services have no legacy URL
        j = client.get(prefix + "/codex/cod/manifest").json()
        assert j["service"] == {"@context": "http://iiif.io/api/search/1/context.json",
                                "@id": "http://testserver/api/iiif/v2/codex/cod/search",
                                "profile": "http://iiif.io/api/search/1/search", "label": "Search within this manifest"}
        other = j["sequences"][0]["canvases"][0]["otherContent"]
        assert other == [{"@id": "http://testserver/api/iiif/v2/codex/cod/list/page/1r", "@type": "sc:AnnotationList"}]
        assert "exist.scta.info" not in json.dumps(j)
