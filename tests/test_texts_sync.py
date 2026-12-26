"""Downloading the scta-texts repos from GitHub (texts_sync.py), with GitHub replaced by a mock."""

import io
import json
import tarfile
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module
from scta_api import config, texts_sync


def tarball(repo: str, files: dict[str, str]) -> bytes:
    """A GitHub-style archive: everything under one top folder <repo>-<sha>/."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"{repo}-abc123/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class FakeGitHub:
    def __init__(self):
        self.repos = {}  # name -> (pushed_at, {path: text})
        self.downloads = []
        self.broken = set()
        self.archived = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            page = int(request.url.params["page"])
            names = sorted(self.repos)[(page - 1) * 100:page * 100]
            return httpx.Response(200, json=[{"name": n, "pushed_at": self.repos[n][0],
                                              "archived": n in self.archived} for n in names])
        repo = request.url.path.split("/")[2]
        self.downloads.append(repo)
        if repo in self.broken:
            return httpx.Response(500)
        if not self.repos[repo][1]:  # a repo without commits: GitHub answers with an HTML page
            return httpx.Response(200, html="<html>This repository is empty.</html>")
        return httpx.Response(200, content=tarball(repo, self.repos[repo][1]))

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


@pytest.fixture
def gh():
    return FakeGitHub()


def test_first_sync_downloads_everything(gh, tmp_path):
    gh.repos = {"plaoul": ("t1", {"lectio1/lectio1.xml": "<TEI>1</TEI>"}), "rome": ("t1", {"a/a.xml": "<TEI/>"})}
    result = texts_sync.sync(tmp_path, client=gh.client())
    assert result == {"repos": 2, "updated": 2, "removed": 0, "failed": [], "empty": []}
    assert (tmp_path / "plaoul" / "lectio1" / "lectio1.xml").read_text() == "<TEI>1</TEI>"
    assert (tmp_path / "plaoul").is_symlink()
    assert json.loads((tmp_path / ".sync.json").read_text()) == {"plaoul": "t1", "rome": "t1"}


def test_nightly_sync_downloads_only_what_changed_and_removes_deleted(gh, tmp_path):
    gh.repos = {"plaoul": ("t1", {"l.xml": "old"}), "rome": ("t1", {"r.xml": "r"}), "gone": ("t1", {"g.xml": "g"})}
    texts_sync.sync(tmp_path, client=gh.client())
    old_target = (tmp_path / "plaoul").resolve()
    gh.downloads.clear()
    gh.repos["plaoul"] = ("t2", {"l.xml": "new"})
    del gh.repos["gone"]
    result = texts_sync.sync(tmp_path, client=gh.client())
    assert gh.downloads == ["plaoul"]
    assert result == {"repos": 2, "updated": 1, "removed": 1, "failed": [], "empty": []}
    assert (tmp_path / "plaoul" / "l.xml").read_text() == "new"
    assert not old_target.exists()  # the old version is deleted after the swap
    assert not (tmp_path / "gone").exists()
    assert sorted(p.name for p in (tmp_path / ".store").iterdir()) == sorted(
        p.resolve().name for p in (tmp_path / "plaoul", tmp_path / "rome"))  # nothing left behind


def test_archived_repos_are_not_downloaded_and_are_removed_once_archived(gh, tmp_path):
    gh.repos = {"plaoul": ("t1", {"l.xml": "x"}), "retired": ("t1", {"r.xml": "r"}), "old": ("t1", {"o.xml": "o"})}
    gh.archived = {"old"}
    assert texts_sync.sync(tmp_path, client=gh.client())["repos"] == 2
    assert not (tmp_path / "old").exists()
    gh.archived.add("retired")
    result = texts_sync.sync(tmp_path, client=gh.client())
    assert (result["repos"], result["removed"]) == (1, 1)
    assert not (tmp_path / "retired").exists()


def test_a_failed_repo_keeps_its_old_copy_and_is_retried(gh, tmp_path):
    gh.repos = {"plaoul": ("t1", {"l.xml": "old"})}
    texts_sync.sync(tmp_path, client=gh.client())
    gh.repos["plaoul"] = ("t2", {"l.xml": "new"})
    gh.broken = {"plaoul"}
    assert texts_sync.sync(tmp_path, client=gh.client())["failed"] == ["plaoul"]
    assert (tmp_path / "plaoul" / "l.xml").read_text() == "old"
    gh.broken = set()
    assert texts_sync.sync(tmp_path, client=gh.client())["updated"] == 1  # still marked old: retried
    assert (tmp_path / "plaoul" / "l.xml").read_text() == "new"


def test_more_than_one_page_of_repos(gh, tmp_path):
    gh.repos = {f"r{i:03}": ("t", {"x.xml": str(i)}) for i in range(150)}
    assert texts_sync.sync(tmp_path, client=gh.client())["repos"] == 150


def test_empty_repos_are_noted_not_failed_and_not_retried(gh, tmp_path):
    gh.repos = {"plaoul": ("t1", {"l.xml": "x"}), "blank": ("t1", {})}
    r = texts_sync.sync(tmp_path, client=gh.client())
    assert (r["failed"], r["empty"], r["updated"]) == ([], ["blank"], 1)
    gh.downloads.clear()
    assert texts_sync.sync(tmp_path, client=gh.client())["empty"] == ["blank"]
    assert gh.downloads == []  # not downloaded again until it is pushed to
    gh.repos["blank"] = ("t2", {"b.xml": "now"})
    texts_sync.sync(tmp_path, client=gh.client())
    assert (tmp_path / "blank" / "b.xml").read_text() == "now"


def test_archives_cannot_write_outside_the_folder(gh, tmp_path):
    gh.repos = {"evil": ("t", {"../../escape.xml": "x"})}
    assert texts_sync.sync(tmp_path / "texts", client=gh.client())["failed"] == ["evil"]
    assert not list(tmp_path.rglob("escape.xml"))


def test_next_run_is_four_new_york_time(monkeypatch):
    ny = ZoneInfo("America/New_York")
    assert texts_sync.next_run(datetime(2026, 11, 28, 3, 0, tzinfo=ny)) == datetime(2026, 11, 28, 4, 0, tzinfo=ny)
    assert texts_sync.next_run(datetime(2026, 11, 28, 4, 0, tzinfo=ny)) == datetime(2026, 11, 29, 4, 0, tzinfo=ny)


def test_text_routes_answer_503_while_loading(monkeypatch):
    monkeypatch.setattr(config, "TEXTS_SYNC", "github")
    monkeypatch.setattr(texts_sync.STATUS, "state", "loading")
    c = TestClient(app_module.app)
    r = c.get("/api/corpus/v1/texts/lectio1")
    assert r.status_code == 503 and r.headers["retry-after"] == "120"
    assert c.get("/exist/apps/scta-app/csv/lectio1/critical/transcription").status_code == 503
    texts = c.get("/health").json()["texts"]
    assert texts["source"] == "github" and texts["state"] == "loading"


def test_local_clones_are_always_ready(monkeypatch):
    monkeypatch.setattr(config, "TEXTS_SYNC", "")
    assert texts_sync.ready() and not texts_sync.enabled()


@pytest.mark.parametrize("earlier_run, state", [(True, "ready"), (False, "loading")])
def test_start_serves_files_from_an_earlier_run(tmp_path, monkeypatch, earlier_run, state):
    """After a task restart the texts folder (in the Nomad allocation folder) still holds the last sync: serve it."""
    if earlier_run:
        (tmp_path / texts_sync.STATE).write_text("{}")
    monkeypatch.setattr(config, "TEXTS_DIR", tmp_path)
    monkeypatch.setattr(texts_sync, "enabled", lambda: True)
    monkeypatch.setattr(texts_sync, "STATUS", texts_sync.Status())
    monkeypatch.setattr(texts_sync.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: None})())
    texts_sync.start()
    assert texts_sync.STATUS.state == state
