"""Each instance builds its own search index (search_index.py), in the background.

Turned on with the texts sync (`SCTA_TEXTS_SYNC=github`, deployment); the index goes to `SCTA_SEARCH_INDEX`
(deployed: next to the texts in the Nomad allocation folder, so a task restart keeps it).

- **When:** at startup if there is no index yet (once the texts are ready), and daily at `SCTA_SEARCH_BUILD_AT`
  (default 05:15 in `SCTA_CACHE_TZ`: after the 04:00 texts sync and the 05:00 cache reset that follows the nightly
  scta-rdf build), plus a few minutes that differ by instance, so two instances don't query Fuseki at once.
- **How:** in a separate process (`python -m scta_api.search_index`), at low priority, so the build's CPU work
  (parsing every TEI file) doesn't hold up requests the way a thread would (the GIL). It writes a new file and
  renames it over the old one only when complete: requests always read a whole index, and a failed build (e.g.
  Fuseki down during the nightly swap) leaves the previous one serving. About 9 minutes for the whole corpus on the
  cluster (2026-11-29; 45 on a Mac against the public SPARQL endpoint); memory about 0.5 GB at the peak.
- **State** in /health (`search`), checked by scta-nomad's `scripts/api-health.sh`.
"""

import json
import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time as time_mod
import zlib
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config, search_index, texts_sync

log = logging.getLogger("scta_api.search_build")


class Status:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = "off"         # off | waiting (for the texts) | building | ready | failed (no index yet)
        self.built = None          # when the index in use was built
        self.paragraphs = None
        self.works = None
        self.failed_works = []
        self.seconds = None        # duration of the last successful build
        self.building_since = None
        self.last_error = None
        self.next_build = None

    def as_dict(self):
        with self.lock:
            return {k: v for k, v in self.__dict__.items() if k != "lock"}


STATUS = Status()


def enabled() -> bool:
    return texts_sync.enabled() and bool(config.SEARCH_INDEX)


def _read_index(path: Path):
    """What the index file says about itself (when built, how many paragraphs), or None if there is none."""
    if not path.is_file():
        return None
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            built = db.execute("SELECT value FROM meta WHERE name = 'built'").fetchone()
            fmt = db.execute("SELECT value FROM meta WHERE name = 'format'").fetchone()
            if (fmt[0] if fmt else "1") != str(search_index.FORMAT):
                return None  # built by code with another format: rebuild, don't serve it
            paragraphs = db.execute("SELECT count(*) FROM para").fetchone()[0]
            works = db.execute("SELECT count(*) FROM term WHERE kind = 'work'").fetchone()[0]
        finally:
            db.close()
    except sqlite3.Error:
        return None
    return {"built": built[0] if built else None, "paragraphs": paragraphs, "works": works}


def _offset() -> timedelta:
    """A few minutes (0-29) that differ by instance, so the instances' nightly builds don't query Fuseki at once."""
    key = os.environ.get("NOMAD_ALLOC_ID") or os.environ.get("HOSTNAME") or ""
    return timedelta(minutes=zlib.crc32(key.encode()) % 30)


def next_run(now: datetime | None = None) -> datetime:
    tz = ZoneInfo(config.CACHE_TZ)
    now = (now or datetime.now(tz)).astimezone(tz)
    at = time.fromisoformat(config.SEARCH_BUILD_AT)
    run = datetime.combine(now.date(), at, tzinfo=tz) + _offset()
    return run if run > now else run + timedelta(days=1)


def build_once(path: Path) -> dict:
    """Build a new index next to `path` in a child process, then put it in place. Returns the build's summary."""
    tmp = path.with_name(path.name + ".building")
    started = time_mod.time()
    with STATUS.lock:
        STATUS.state = "building" if STATUS.built is None else STATUS.state
        STATUS.building_since = datetime.now(ZoneInfo(config.CACHE_TZ)).isoformat(timespec="seconds")
    log.info("search index: building (%s)", path)
    cmd = [sys.executable, "-m", "scta_api.search_index", str(tmp)]
    proc = subprocess.run(cmd, capture_output=True, text=True, preexec_fn=lambda: os.nice(10))
    lines = [l for l in proc.stdout.splitlines() if l.startswith("{")]
    summary = json.loads(lines[-1]).get("summary") if lines else None
    if proc.returncode != 0 or not summary:
        tmp.unlink(missing_ok=True)
        err = (proc.stderr.strip().splitlines() or ["no output"])[-1]
        raise RuntimeError(f"index build failed (exit {proc.returncode}): {err}")
    os.replace(tmp, path)  # one step: requests open the new file from now on
    info = _read_index(path) or {}
    with STATUS.lock:
        STATUS.state = "ready"
        STATUS.built = info.get("built")
        STATUS.paragraphs = info.get("paragraphs")
        STATUS.works = info.get("works")
        STATUS.failed_works = sorted(summary.get("failed", {}))
        STATUS.seconds = round(time_mod.time() - started)
        STATUS.building_since = None
        STATUS.last_error = None
    log.info("search index: done in %.0fs: %s paragraphs, failed works: %s", time_mod.time() - started,
             info.get("paragraphs"), STATUS.failed_works)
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
        log.warning("search index: %s", e)


def _loop(path: Path):
    while not texts_sync.ready():  # the build reads the texts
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
    path = Path(config.SEARCH_INDEX)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_name(path.name + ".building").unlink(missing_ok=True)  # left by a build that was cut off
    info = _read_index(path)
    with STATUS.lock:
        if info:  # an index from an earlier run of this instance (the allocation folder survives a restart)
            STATUS.state, STATUS.built = "ready", info["built"]
            STATUS.paragraphs, STATUS.works = info["paragraphs"], info["works"]
        else:
            STATUS.state = "waiting"
    threading.Thread(target=_loop, args=(path,), name="search-build", daemon=True).start()
