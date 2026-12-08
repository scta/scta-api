"""/ready (the deploy and routing check) and the index format check that decides whether an inherited index is used."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module
from scta_api import citations_build, lines_build, lines_index, search_build, search_index, texts_sync


@pytest.fixture
def states(monkeypatch):
    monkeypatch.setattr(texts_sync, "STATUS", texts_sync.Status())
    monkeypatch.setattr(search_build, "STATUS", search_build.Status())
    monkeypatch.setattr(lines_build, "STATUS", lines_build.Status())
    monkeypatch.setattr(citations_build, "STATUS", citations_build.Status())

    def set_(texts, search, lines):
        texts_sync.STATUS.state, search_build.STATUS.state, lines_build.STATUS.state = texts, search, lines
    return set_


def test_ready_when_everything_is_there(states):
    states("ready", "ready", "ready")
    r = TestClient(app_module.app).get("/ready")
    assert r.status_code == 200 and r.json() == {"ready": True}


def test_ready_locally_with_nothing_to_build(states):
    states("disabled", "off", "off")
    assert TestClient(app_module.app).get("/ready").status_code == 200


@pytest.mark.parametrize("texts, search, lines, missing", [
    ("loading", "waiting", "waiting", ["texts", "search", "lines"]),
    ("ready", "building", "ready", ["search"]),
    ("ready", "ready", "failed", ["lines"]),
])
def test_not_ready_says_what_is_missing(states, texts, search, lines, missing):
    states(texts, search, lines)
    r = TestClient(app_module.app).get("/ready")
    assert r.status_code == 503 and r.json()["waiting for"] == missing


def test_health_stays_200_while_not_ready(states):
    states("loading", "waiting", "waiting")
    assert TestClient(app_module.app).get("/health").status_code == 200


def _search_index(path, fmt):
    db = sqlite3.connect(path)
    db.executescript(search_index.SCHEMA)
    db.execute("INSERT INTO meta VALUES ('built', '2026-12-05 10:00:00')")
    if fmt is not None:
        db.execute("INSERT INTO meta VALUES ('format', ?)", (fmt,))
    db.commit()
    db.close()


def _lines_index(path, fmt):
    db = sqlite3.connect(path)
    db.executescript(lines_index.SCHEMA)
    db.execute("INSERT INTO meta VALUES ('built', '2026-12-05 10:00:00')")
    if fmt is not None:
        db.execute("INSERT INTO meta VALUES ('format', ?)", (fmt,))
    db.commit()
    db.close()


@pytest.mark.parametrize("make, read, current", [
    (_search_index, search_build._read_index, search_index.FORMAT),
    (_lines_index, lines_build.read_index, lines_index.FORMAT),
])
def test_an_index_of_another_format_is_not_used(tmp_path, make, read, current):
    same, unrecorded, other = tmp_path / "a.sqlite", tmp_path / "b.sqlite", tmp_path / "c.sqlite"
    make(same, str(current))
    make(unrecorded, None)        # written before formats were recorded: format 1
    make(other, str(current + 1))
    assert read(same) is not None
    assert (read(unrecorded) is not None) == (current == 1)
    assert read(other) is None
