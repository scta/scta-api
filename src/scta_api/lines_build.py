"""Each instance builds its own line index (lines_index.py), in the background, like the search index.

Turned on with the texts sync (`SCTA_TEXTS_SYNC=github`, deployment); the index goes to `SCTA_LINES_INDEX`
(deployed: next to the texts in the Nomad allocation folder, so a task restart keeps it).

- **When:** at startup if there is no index yet (once the texts are ready), and daily at `SCTA_LINES_BUILD_AT`
  (default 05:45 in `SCTA_CACHE_TZ`: after the 04:00 texts sync and the 05:00 cache reset), plus the same few
  minutes per instance as the search build.
- **First the coordinates:** each repo of `SCTA_COORDINATES_REPOS` (`org/repo`) is brought up to date in
  `SCTA_COORDINATES_DIR` with the texts sync's code: downloaded again only when GitHub says it was pushed since
  (one request for the org's repo list), unpacked beside the old copy and swapped in one step. A failed download keeps
  the old copy, and the build goes on with it.
- **How:** in a separate process (`python -m scta_api.lines_index`) at low priority, writing a new file that is
  renamed over the old one only when complete, so a failed build (Fuseki down, say) leaves yesterday's index serving.
  About 1-2 minutes for the first 23 codices (2026-12-04, on a Mac).
- **State** in /health (`lines`).
"""

import json
import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time as time_mod
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config, lines_index, search_build, texts_sync

log = logging.getLogger("scta_api.lines_build")


class Status:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = "off"         # off | waiting (for the texts) | building | ready | failed (no index yet)
        self.built = None
        self.codices = None
        self.lines = None
        self.matched = None        # lines with both a box and text
        self.problems = None
        self.failed_codices = []
        self.coordinates = {}      # repo -> last sync result or error
        self.seconds = None
        self.building_since = None
        self.last_error = None
        self.next_build = None

    def as_dict(self):
        with self.lock:
            return {k: v for k, v in self.__dict__.items() if k != "lock"}


STATUS = Status()


def enabled() -> bool:
    return texts_sync.enabled() and bool(config.LINES_INDEX)


def read_index(path: Path):
    """What the index file says about itself, or None if there is none."""
    if not path.is_file():
        return None
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            built = db.execute("SELECT value FROM meta WHERE name = 'built'").fetchone()
            fmt = db.execute("SELECT value FROM meta WHERE name = 'format'").fetchone()
            if (fmt[0] if fmt else "1") != str(lines_index.FORMAT):
                return None  # built by code with another format: rebuild, don't serve it
            codices, lines, matched, problems = db.execute(
                "SELECT count(*), coalesce(sum(lines), 0), coalesce(sum(matched), 0), coalesce(sum(problems), 0) "
                "FROM codex").fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return None
    return {"built": built[0] if built else None, "codices": codices, "lines": lines, "matched": matched,
            "problems": problems}


def next_run(now: datetime | None = None) -> datetime:
    tz = ZoneInfo(config.CACHE_TZ)
    now = (now or datetime.now(tz)).astimezone(tz)
    at = time.fromisoformat(config.LINES_BUILD_AT)
    run = datetime.combine(now.date(), at, tzinfo=tz) + search_build._offset()
    return run if run > now else run + timedelta(days=1)


def sync_coordinates() -> dict:
    """Bring each coordinate repo up to date in COORDINATES_DIR. {repo: result or error}; never raises."""
    out = {}
    for full in config.COORDINATES_REPOS:
        org, _, repo = full.partition("/")
        try:
            r = texts_sync.sync(config.COORDINATES_DIR, org=org, only={repo}, workers=1)
            if r["repos"] == 0:
                raise RuntimeError(f"{full} not found on GitHub")
            out[full] = "failed" if r["failed"] else ("updated" if r["updated"] else "unchanged")
        except Exception as e:  # noqa: BLE001: keep the old copy; the build goes on with it
            out[full] = f"{type(e).__name__}: {e}"
            log.warning("coordinates sync: %s: %s", full, e)
    return out


def build_once(path: Path) -> dict:
    """Sync the coordinates, build a new index next to `path` in a child process, then put it in place."""
    coordinates = sync_coordinates()
    with STATUS.lock:
        STATUS.coordinates = coordinates
    tmp = path.with_name(path.name + ".building")
    started = time_mod.time()
    with STATUS.lock:
        STATUS.state = "building" if STATUS.built is None else STATUS.state
        STATUS.building_since = datetime.now(ZoneInfo(config.CACHE_TZ)).isoformat(timespec="seconds")
    log.info("line index: building (%s)", path)
    cmd = [sys.executable, "-m", "scta_api.lines_index", str(tmp)]
    proc = subprocess.run(cmd, capture_output=True, text=True, preexec_fn=lambda: os.nice(10))
    lines = [l for l in proc.stdout.splitlines() if l.startswith('{"summary"')]
    summary = json.loads(lines[-1]).get("summary") if lines else None
    if proc.returncode != 0 or not summary:
        tmp.unlink(missing_ok=True)
        err = (proc.stderr.strip().splitlines() or ["no output"])[-1]
        raise RuntimeError(f"line index build failed (exit {proc.returncode}): {err}")
    os.replace(tmp, path)
    info = read_index(path) or {}
    with STATUS.lock:
        STATUS.state = "ready"
        for k in ("built", "codices", "lines", "matched", "problems"):
            setattr(STATUS, k, info.get(k))
        STATUS.failed_codices = sorted(summary.get("failed", {}))
        STATUS.seconds = round(time_mod.time() - started)
        STATUS.building_since = None
        STATUS.last_error = None
    log.info("line index: done in %.0fs: %s", time_mod.time() - started, info)
    return summary


def _attempt(path: Path):
    try:
        build_once(path)
    except Exception as e:  # noqa: BLE001: keep the old index; retried at the next run
        with STATUS.lock:
            STATUS.last_error = f"{type(e).__name__}: {e}"
            STATUS.building_since = None
            if STATUS.built is None:
                STATUS.state = "failed"
        log.warning("line index: %s", e)


def _loop(path: Path):
    while not texts_sync.ready():
        time_mod.sleep(30)
    if STATUS.built is None:
        _attempt(path)
    while True:
        nxt = next_run()
        with STATUS.lock:
            STATUS.next_build = nxt.isoformat(timespec="seconds")
        time_mod.sleep(max(1.0, (nxt - datetime.now(nxt.tzinfo)).total_seconds()))
        _attempt(path)


def start():
    """Start the background builds (called once at app startup)."""
    if not enabled():
        return
    path = Path(config.LINES_INDEX)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_name(path.name + ".building").unlink(missing_ok=True)
    info = read_index(path)
    with STATUS.lock:
        if info:
            STATUS.state = "ready"
            for k in ("built", "codices", "lines", "matched", "problems"):
                setattr(STATUS, k, info[k])
        else:
            STATUS.state = "waiting"
    threading.Thread(target=_loop, args=(path,), name="lines-build", daemon=True).start()
