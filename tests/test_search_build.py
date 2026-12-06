"""search_build.py: each instance builds its own index in a child process and swaps it in only when complete."""

import json
import sqlite3
import subprocess
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scta_api import config, search_build
from scta_api.search_index import FORMAT, SCHEMA


def _make_index(path, paragraphs=3, built="2026-11-30 10:00:00"):
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    db.execute("INSERT INTO term (kind, id, title) VALUES ('work', 'w1', 'Work')")
    for i in range(paragraphs):
        db.execute("INSERT INTO para (id, work, words, stable) VALUES (?, 1, 'a b', 1)", (f"p{i}",))
    db.execute("INSERT INTO meta VALUES ('built', ?)", (built,))
    db.execute("INSERT INTO meta VALUES ('format', ?)", (str(FORMAT),))
    db.commit()
    db.close()


@pytest.fixture(autouse=True)
def fresh_status(monkeypatch):
    monkeypatch.setattr(search_build, "STATUS", search_build.Status())


def fake_run(paragraphs=5, fail=False):
    def run(cmd, **kw):
        out = cmd[-1]
        if fail:
            return subprocess.CompletedProcess(cmd, 1, "", "Traceback ...\nUnavailable: the SPARQL endpoint answered 404")
        _make_index(out, paragraphs)
        return subprocess.CompletedProcess(cmd, 0, '{"work": "w1"}\n' + json.dumps({"summary": {"failed": {"x": "e"}}}), "")
    return run


def test_build_swaps_in_a_complete_index(tmp_path, monkeypatch):
    path = tmp_path / "search.sqlite"
    _make_index(path, paragraphs=1)
    monkeypatch.setattr(search_build.subprocess, "run", fake_run(paragraphs=5))
    search_build.build_once(path)
    st = search_build.STATUS.as_dict()
    assert st["state"] == "ready" and st["paragraphs"] == 5 and st["failed_works"] == ["x"] and st["last_error"] is None
    assert not (tmp_path / "search.sqlite.building").exists()


def test_failed_build_keeps_the_old_index(tmp_path, monkeypatch):
    path = tmp_path / "search.sqlite"
    _make_index(path, paragraphs=1)
    search_build.STATUS.built, search_build.STATUS.state = "earlier", "ready"
    monkeypatch.setattr(search_build.subprocess, "run", fake_run(fail=True))
    search_build._attempt(path)
    st = search_build.STATUS.as_dict()
    assert st["state"] == "ready" and "404" in st["last_error"]
    assert search_build._read_index(path)["paragraphs"] == 1


def test_first_build_failing_is_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(search_build.subprocess, "run", fake_run(fail=True))
    search_build._attempt(tmp_path / "search.sqlite")
    assert search_build.STATUS.state == "failed"


def test_start_uses_an_index_from_an_earlier_run(tmp_path, monkeypatch):
    path = tmp_path / "search.sqlite"
    _make_index(path, paragraphs=2)
    (tmp_path / "search.sqlite.building").write_text("half written")
    monkeypatch.setattr(config, "SEARCH_INDEX", str(path))
    monkeypatch.setattr(search_build, "enabled", lambda: True)
    monkeypatch.setattr(search_build.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: None})())
    search_build.start()
    st = search_build.STATUS.as_dict()
    assert st["state"] == "ready" and st["paragraphs"] == 2 and st["built"] == "2026-11-30 10:00:00"
    assert not (tmp_path / "search.sqlite.building").exists()


def test_next_run_is_after_the_cache_reset_with_an_offset(monkeypatch):
    monkeypatch.setenv("NOMAD_ALLOC_ID", "abc")
    tz = ZoneInfo(config.CACHE_TZ)
    nxt = search_build.next_run(datetime(2026, 11, 30, 4, 0, tzinfo=tz))
    assert nxt.date().day == 30 and (nxt.hour, nxt.minute) >= (5, 15) and nxt.hour == 5
    assert search_build.next_run(datetime(2026, 11, 30, 6, 0, tzinfo=tz)).day == 1
