"""503 + Retry-After when the triplestore can't answer (e.g. 404 while the nightly build swaps Fuseki's dataset);
a malformed query (400) is this app's bug and stays a 500."""

import httpx
import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module
from scta_api import sparql


def fake_get(status=None, exc=None):
    def get(url, **kw):
        if exc:
            raise exc
        return httpx.Response(status, request=httpx.Request("GET", url), text="")
    return get


@pytest.fixture(autouse=True)
def empty_cache():
    sparql.CACHE.clear()
    yield
    sparql.CACHE.clear()


@pytest.mark.parametrize("kw", [dict(status=404), dict(status=502), dict(status=503),
                                dict(exc=httpx.ConnectError("refused")), dict(exc=httpx.ReadTimeout("slow"))])
def test_unavailable_triplestore_is_503(monkeypatch, kw):
    monkeypatch.setattr(sparql.httpx, "get", fake_get(**kw))
    r = TestClient(app_module.app).get("/api/resource/v1/resources/lectio1")
    assert r.status_code == 503 and r.headers["retry-after"] == "120"
    assert "triplestore" in r.json()["detail"]


def test_bad_query_stays_500(monkeypatch):
    monkeypatch.setattr(sparql.httpx, "get", fake_get(status=400))
    r = TestClient(app_module.app, raise_server_exceptions=False).get("/api/resource/v1/resources/lectio1")
    assert r.status_code == 500


def test_failures_are_not_cached(monkeypatch):
    monkeypatch.setattr(sparql.httpx, "get", fake_get(status=404))
    with pytest.raises(sparql.Unavailable):
        sparql.select("SELECT * {}")
    assert sparql.CACHE.state()["queries"] == 0
