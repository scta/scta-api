"""The interpretation index (interpretation_index.py) and the interpretation API (routers/interpretation.py), on a
small texts folder. The routes and their answers are those of the former scta-interpretation service."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module, config, interpretation_index as idx

P = "/api/interpretation/v1"


def write(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def item_file(section: str):
    return {
        "_metadata": {"schema_version": "1.0", "generated_at": "2026-01-01T00:00:00Z", "model": "test-model",
                      "prompt_version": "v1", "source_commit": "abc123", "generation_method": "hierarchical"},
        f"{section}-d1e1": {"summary": "A paragraph about divine omnipresence.", "claims": ["God is everywhere"],
                            "concepts": ["Omnipresence", "Anselm"],
                            "_metadata": {"level": "paragraph", "generation_method": "source_text_with_context",
                                          "context_ids": [f"{section}-d1e0"]}},
        f"{section}-d1e2": {"summary": "A second paragraph.", "claims": [], "concepts": [],
                            "_metadata": {"level": "paragraph"}},
        section: {"summary": "The whole question.", "claims": ["x"], "concepts": ["omnipresence "],
                  "_metadata": {"level": "item", "input_ids": [f"{section}-d1e1", f"{section}-d1e2"]}},
    }


@pytest.fixture
def texts(tmp_path):
    t = tmp_path / "texts"
    write(t / "worka" / "worka-s1" / "interpretation.json", item_file("worka-s1"))
    write(t / "worka" / "interpretation.json",
          {"_metadata": {"schema_version": "1.0"}, "worka": {"summary": "The whole work.", "concepts": [],
                                                              "_metadata": {"level": "work"}}})
    write(t / "workb" / "workb-s1" / "interpretation.json", item_file("workb-s1"))
    (t / "workb" / "broken").mkdir()
    (t / "workb" / "broken" / "interpretation.json").write_text("{not json")
    write(t / "workc" / "workc-s1" / "interpretation.json", {"worka-s1-d1e2": {"summary": "duplicate"}})
    (t / ".store" / "x").mkdir(parents=True)
    write(t / ".store" / "x" / "interpretation.json", {"hidden": {}})
    return t


@pytest.fixture
def index(texts, tmp_path, monkeypatch):
    out = tmp_path / "interpretations.sqlite"
    summary = idx.build(texts, out)
    monkeypatch.setattr(config, "INTERPRETATION_INDEX", out)
    return summary


def test_build(index, tmp_path):
    assert index["files"] == 5 and index["interpretations"] == 7
    assert len(index["skipped"]) == 1 and "broken" in index["skipped"][0]
    assert index["duplicates"] == ["worka-s1-d1e2 in workc/workc-s1/interpretation.json "
                                   "(kept worka/worka-s1/interpretation.json)"]
    assert idx.info(tmp_path / "interpretations.sqlite")["interpretations"] == 7
    assert not (tmp_path / "interpretations.sqlite.building").exists()


def test_records(index):
    r = idx.get("worka-s1-d1e1")
    assert r["work_id"] == "worka" and r["section_id"] == "worka-s1" and r["level"] == "paragraph"
    assert r["model"] == "test-model" and r["generation_method"] == "source_text_with_context"
    assert r["context_ids"] == ["worka-s1-d1e0"] and r["input_ids"] is None
    assert idx.get("worka")["section_id"] == "worka" and idx.get("worka")["claims"] == []
    assert idx.get("worka-s1-d1e2")["summary"] == "A second paragraph."  # the first file wins a duplicate
    assert idx.get("nope") is None


def test_queries(index):
    assert idx.by_concept(" OMNIPRESENCE") == ["worka-s1-d1e1", "worka-s1", "workb-s1-d1e1", "workb-s1"]
    assert idx.by_text("everywhere") == ["worka-s1-d1e1", "workb-s1-d1e1"]
    found, missing = idx.get_many(["workb-s1", "nope", "worka"])
    assert [f["id"] for f in found] == ["workb-s1", "worka"] and missing == ["nope"]
    assert idx.count() == 7


def test_unavailable_without_index(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "INTERPRETATION_INDEX", tmp_path / "none.sqlite")
    with pytest.raises(idx.Unavailable):
        idx.get("x")
    r = TestClient(app_module.app).get(f"{P}/interpretations/x")
    assert r.status_code == 503 and r.headers["retry-after"]


@pytest.fixture
def c(index):
    return TestClient(app_module.app)


def test_routes(c):
    assert c.get(f"{P}/health").json() == {"status": "ok", "interpretations": 7}
    assert c.get(f"{P}/").json()["service"] == "SCTA interpretation API"
    r = c.get(f"{P}/interpretations/worka-s1-d1e1").json()
    assert r["concepts"] == ["Omnipresence", "Anselm"] and list(r) == idx.FIELDS
    assert c.get(f"{P}/interpretations/worka-s1-d1e1", params={"field": "summary"}).json() == {
        "id": "worka-s1-d1e1", "field": "summary", "value": "A paragraph about divine omnipresence."}
    bad = c.get(f"{P}/interpretations/worka-s1-d1e1", params={"field": "source_path"})
    assert bad.status_code == 400 and bad.json()["detail"] == "invalid field: source_path"
    missing = c.get(f"{P}/interpretations/nope")
    assert missing.status_code == 404 and missing.json()["detail"] == "id not found"


def test_batch(c):
    want = {"data": ["worka", "workb-s1"], "missing": ["nope"]}
    for r in (c.post(f"{P}/interpretations/batch", json={"ids": ["worka", "nope", "workb-s1"]}),
              c.get(f"{P}/interpretations/batch", params={"ids": "worka,nope,workb-s1"}),
              c.get(f"{P}/interpretations/batch?ids=worka&ids=nope&ids=workb-s1")):
        d = r.json()
        assert {"data": [x["id"] for x in d["data"]], "missing": d["missing"]} == want


def test_search(c):
    assert c.get(f"{P}/search/concept", params={"concept": "anselm"}).json() == {
        "data": ["worka-s1-d1e1", "workb-s1-d1e1"]}
    full = c.get(f"{P}/search/text", params={"q": "whole", "full": "true"}).json()["data"]
    assert [x["id"] for x in full] == ["worka", "worka-s1", "workb-s1"] and full[0]["summary"] == "The whole work."


def test_cors_allows_post(c):
    r = c.options(f"{P}/interpretations/batch", headers={"Origin": "https://example.org",
                                                         "Access-Control-Request-Method": "POST"})
    assert r.status_code == 200 and "POST" in r.headers["access-control-allow-methods"]
