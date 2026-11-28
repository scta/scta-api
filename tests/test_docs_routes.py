"""The interactive API docs are served under /api/ (scta.info/docs belongs to scta-docs)."""

from fastapi.testclient import TestClient

from scta_api import app as app_module


def test_docs_under_api():
    c = TestClient(app_module.app)
    assert c.get("/api/docs").status_code == 200
    assert "/api/openapi.json" in c.get("/api/docs").text
    assert c.get("/api/openapi.json").json()["info"]["title"] == "scta-api"
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
