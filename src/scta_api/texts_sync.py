"""Keep a copy of the scta-texts repos in the container, downloaded from GitHub.

Turned on with `SCTA_TEXTS_SYNC=github` (deployment). Off by default, so local development reads the clones in
`SCTA_TEXTS_DIR` and this module never touches them.

- **At startup** every repo of the `scta-texts` org that isn't archived is downloaded (about 45 s on a fast
  connection, 2026-11-28); text routes answer 503
  until the first sync has finished (`ready()`), the SPARQL-only routes work at once.
- **Nightly** (`SCTA_TEXTS_SYNC_AT`, default 04:00 in `SCTA_CACHE_TZ`: after the 02:30 scta-rdf build, before the
  05:00 cache reset) only the repos pushed since the last sync are downloaded again, and repos deleted or
  archived on GitHub are removed.

How:
- Which repos, and which changed: the org's repo list from the GitHub API (three requests for ~290 repos; each
  entry has `pushed_at`). No token is needed at that rate; `SCTA_GITHUB_TOKEN`, if set, is sent anyway.
- The files: `https://github.com/scta-texts/<repo>/archive/HEAD.tar.gz` (the default branch, no history). A
  plain download, not an API call, so the API rate limit doesn't apply.
- Each repo is unpacked into `TEXTS_DIR/.store/<repo>@<n>/`, and `TEXTS_DIR/<repo>` is a symlink to it. A new
  version replaces the symlink in one step (`os.replace`), so a request never sees a half-unpacked repo; the
  old version is then deleted. `TEXTS_DIR/.sync.json` records each repo's `pushed_at`.
- A repo that fails to download keeps its old copy and is retried at the next sync; failures show in /health.
- A repo with no commits has no archive (GitHub answers with an HTML page): it is noted as empty, not failed,
  and not downloaded again until it is pushed to. (The repo list's `size` can't tell: it is 0 for some repos
  with files.)

Run one sync by hand (into any folder): `python -m scta_api.texts_sync DIR [--only repo1,repo2]`.
"""

import json
import logging
import os
import shutil
import tarfile
import tempfile
import threading
import time as time_mod
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from . import config

log = logging.getLogger("scta_api.texts_sync")

API = "https://api.github.com"
ARCHIVE = "https://github.com/{org}/{repo}/archive/HEAD.tar.gz"
STORE = ".store"
STATE = ".sync.json"
EMPTY = "empty "  # state value prefix for a repo with no commits: nothing to download until it is pushed to


class EmptyRepo(Exception):
    """GitHub has no archive for a repo without commits; it answers 200 with an HTML page instead."""


class Status:
    """What /health shows, and what the text routes check (`ready`)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state = "disabled"  # disabled | loading | ready
        self.last_sync: str | None = None
        self.last_error: str | None = None
        self.repos = 0
        self.updated = 0
        self.failed: list[str] = []
        self.empty: list[str] = []
        self.next_sync: str | None = None

    def as_dict(self) -> dict:
        with self.lock:
            return {"state": self.state, "last_sync": self.last_sync, "repos": self.repos, "updated": self.updated,
                    "failed": self.failed, "empty": self.empty, "last_error": self.last_error, "next_sync": self.next_sync}


STATUS = Status()


def enabled() -> bool:
    return config.TEXTS_SYNC == "github"


def ready() -> bool:
    """True when the texts can be read: always for local clones; after the first sync when syncing."""
    return not enabled() or STATUS.state == "ready"


# --- one sync ------------------------------------------------------------------------------------------

def list_repos(client: httpx.Client, org: str) -> dict[str, str]:
    """{repo name: pushed_at} for every repo of the org that isn't archived (the API pages 100 at a time). Archiving a
    text's repo on GitHub is how it is retired: the next sync drops it. (The list's `size` is not used: GitHub reports 0
    for some repos that have files.)"""
    repos, page = {}, 1
    headers = {"Accept": "application/vnd.github+json"}
    if config.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"
    while True:
        r = client.get(f"{API}/orgs/{org}/repos", params={"per_page": 100, "page": page, "type": "all"},
                       headers=headers)
        r.raise_for_status()
        batch = r.json()
        repos.update({x["name"]: x["pushed_at"] for x in batch if not x.get("archived")})
        if len(batch) < 100:
            return repos
        page += 1


def _read_state(root: Path) -> dict[str, str]:
    try:
        return json.loads((root / STATE).read_text())
    except (FileNotFoundError, ValueError):
        return {}


def _write_state(root: Path, state: dict[str, str]):
    tmp = root / f"{STATE}.tmp"
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
    os.replace(tmp, root / STATE)


def install(client: httpx.Client, root: Path, org: str, repo: str):
    """Download one repo's default branch and swap it in: root/<repo> -> root/.store/<repo>@<n>."""
    store = root / STORE
    store.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{repo}-", dir=store))
    try:
        archive = work / "archive.tar.gz"  # streamed to disk: the coordinate repo's archive is hundreds of MB
        with client.stream("GET", ARCHIVE.format(org=org, repo=repo), follow_redirects=True) as r:
            r.raise_for_status()
            with archive.open("wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        with archive.open("rb") as f:
            if f.read(2) != b"\x1f\x8b":  # not gzip
                raise EmptyRepo(repo)
        unpacked = work / "unpacked"
        with tarfile.open(archive, mode="r:gz") as tar:
            tar.extractall(unpacked, filter="data")  # "data": no absolute paths, no escaping the folder, no devices
        tops = [p for p in unpacked.iterdir()]
        if len(tops) != 1 or not tops[0].is_dir():
            raise ValueError(f"{repo}: unexpected archive layout {[p.name for p in tops]}")
        target = store / f"{repo}@{time_mod.time_ns()}"
        tops[0].rename(target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    link = root / repo
    old = os.path.realpath(link) if link.is_symlink() else None
    tmp_link = root / f".{repo}.link"
    if tmp_link.is_symlink() or tmp_link.exists():
        tmp_link.unlink()
    tmp_link.symlink_to(Path(STORE) / target.name)  # relative, so the folder can move
    os.replace(tmp_link, link)  # the swap: one step
    if old and Path(old) != target:
        shutil.rmtree(old, ignore_errors=True)


def remove(root: Path, repo: str):
    link = root / repo
    if link.is_symlink():
        target = os.path.realpath(link)
        link.unlink()
        shutil.rmtree(target, ignore_errors=True)


def sync(root: Path, org: str = "scta-texts", only: set[str] | None = None, client: httpx.Client | None = None,
         workers: int | None = None) -> dict:
    """Bring root up to date with GitHub: download new and changed repos, remove deleted ones.
    Returns {"repos", "updated", "removed", "failed", "empty"}. Raises if the repo list can't be fetched."""
    root.mkdir(parents=True, exist_ok=True)
    own = client is None
    client = client or httpx.Client(timeout=300, headers={"User-Agent": "scta-api texts sync"})
    try:
        remote = list_repos(client, org)
        if only is not None:
            remote = {k: v for k, v in remote.items() if k in only}
        state = _read_state(root)
        def stale(r, pushed):
            if state.get(r) == EMPTY + pushed:  # known empty, not pushed to since
                return False
            return state.get(r) != pushed or not (root / r).is_symlink()
        todo = sorted(r for r, pushed in remote.items() if stale(r, pushed))
        gone = sorted(r for r in state if r not in remote and (only is None or r in only))
        failed, done, empty = [], [], sorted(r for r, p in remote.items() if state.get(r) == EMPTY + p)

        def one(repo):
            try:
                install(client, root, org, repo)
                return repo, None
            except Exception as e:  # noqa: BLE001: one repo's failure must not stop the others (EmptyRepo too)
                return repo, e

        with ThreadPoolExecutor(max_workers=workers or config.TEXTS_SYNC_WORKERS) as pool:
            for repo, err in pool.map(one, todo):
                if err is None:
                    state[repo] = remote[repo]
                    done.append(repo)
                elif isinstance(err, EmptyRepo):
                    remove(root, repo)  # pushed to, then emptied: drop the old copy
                    state[repo] = EMPTY + remote[repo]
                    empty.append(repo)
                else:
                    log.warning("texts sync: %s failed: %s", repo, err)
                    failed.append(repo)
        for repo in gone:
            remove(root, repo)
            state.pop(repo, None)
        _write_state(root, state)
        return {"repos": len(remote), "updated": len(done), "removed": len(gone), "failed": failed,
                "empty": sorted(empty)}
    finally:
        if own:
            client.close()


# --- the schedule ----------------------------------------------------------------------------------------

def next_run(now: datetime | None = None) -> datetime:
    """The next SCTA_TEXTS_SYNC_AT (local time in SCTA_CACHE_TZ) after now."""
    tz = ZoneInfo(config.CACHE_TZ)
    now = (now or datetime.now(tz)).astimezone(tz)
    at = time.fromisoformat(config.TEXTS_SYNC_AT)
    run = datetime.combine(now.date(), at, tzinfo=tz)
    return run if run > now else datetime.combine(now.date() + timedelta(days=1), at, tzinfo=tz)


def _run_once(root: Path):
    started = datetime.now(ZoneInfo(config.CACHE_TZ))
    log.info("texts sync: starting (%s)", root)
    result = sync(root)
    with STATUS.lock:
        STATUS.last_sync = started.isoformat(timespec="seconds")
        STATUS.repos, STATUS.updated, STATUS.failed = result["repos"], result["updated"], result["failed"]
        STATUS.empty = result["empty"]
        STATUS.last_error = None
        STATUS.state = "ready"
    log.info("texts sync: done in %.0fs: %s", (datetime.now(started.tzinfo) - started).total_seconds(), result)


def _loop(root: Path):
    delay = 30
    while True:  # the first sync: retry until GitHub answers, waiting longer each time (up to 15 minutes)
        try:
            _run_once(root)
            break
        except Exception as e:  # noqa: BLE001
            with STATUS.lock:
                STATUS.last_error = f"{type(e).__name__}: {e}"
            log.warning("texts sync: first sync failed (%s); retrying in %ss", e, delay)
            time_mod.sleep(delay)
            delay = min(delay * 2, 900)
    while True:  # then nightly; a failed night keeps the old files and is retried the next night
        nxt = next_run()
        with STATUS.lock:
            STATUS.next_sync = nxt.isoformat(timespec="seconds")
        time_mod.sleep(max(1.0, (nxt - datetime.now(nxt.tzinfo)).total_seconds()))
        try:
            _run_once(root)
        except Exception as e:  # noqa: BLE001
            with STATUS.lock:
                STATUS.last_error = f"{type(e).__name__}: {e}"
            log.warning("texts sync: nightly sync failed: %s", e)


def start():
    """Start syncing in a background thread (called once at app startup when SCTA_TEXTS_SYNC=github)."""
    if not enabled():
        return
    # Files left by an earlier run of this instance (SCTA_TEXTS_DIR in the Nomad allocation folder survives a task
    # restart): serve them at once; the startup sync then only updates what changed (each repo swapped in one step).
    with STATUS.lock:
        STATUS.state = "ready" if (config.TEXTS_DIR / STATE).is_file() else "loading"
    threading.Thread(target=_loop, args=(config.TEXTS_DIR,), name="texts-sync", daemon=True).start()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Download or update the scta-texts repos into DIR.")
    ap.add_argument("dir", type=Path)
    ap.add_argument("--only", help="comma-separated repo names (for testing)")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    t = time_mod.time()
    print(sync(a.dir, only=set(a.only.split(",")) if a.only else None), f"{time_mod.time() - t:.1f}s")
