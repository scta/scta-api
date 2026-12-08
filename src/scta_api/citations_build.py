"""When the citations index (citations_index.py) is built.

- **At startup**, if there is no index of this code's FORMAT (an index left by an earlier run, or inherited by a new
  allocation, is served as it is: it is at most a day old).
- **Daily** at `SCTA_CITATIONS_BUILD_AT` (default 05:30 in `SCTA_CACHE_TZ`), after the nightly scta-rdf build has
  been loaded (the SPARQL cache is emptied at 05:00 for the same reason). The index reads only the triplestore, so
  this does not depend on the texts sync.
- **How:** in a child process (`python -m scta_api.citations_index`), at low priority; it writes a new file and
  renames it over the old one when complete. If the triplestore is down (e.g. the nightly swap runs late), the old
  index keeps serving and the build is retried in an hour.
- **State** in /health (`citations`); /ready waits for a first index.
"""

import logging
import os
import subprocess
import sys
import threading
import time as time_mod
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import citations_index, config

log = logging.getLogger("scta_api.citations_build")

RETRY = 3600  # seconds after a failed build


class Status:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = "off"   # off | waiting (for the first build) | ready | failed (no index yet)
        self.built = None
        self.citations = None
        self.with_range = None
        self.last_error = None
        self.next_build = None

    def as_dict(self):
        with self.lock:
            return {k: v for k, v in self.__dict__.items() if k != "lock"}

    def take(self, info: dict):
        with self.lock:
            self.state, self.built = "ready", info.get("built")
            self.citations, self.with_range = info.get("citations"), info.get("with_range")


STATUS = Status()


def build_once(path: Path):
    proc = subprocess.run([sys.executable, "-m", "scta_api.citations_index", str(path)],
                          capture_output=True, text=True, preexec_fn=lambda: os.nice(10))
    if proc.returncode != 0:
        path.with_name(path.name + ".building").unlink(missing_ok=True)
        err = (proc.stderr.strip().splitlines() or ["no output"])[-1]
        raise RuntimeError(f"citations index build failed (exit {proc.returncode}): {err}")
    info = citations_index.info(path) or {}
    STATUS.take(info)
    with STATUS.lock:
        STATUS.last_error = None
    log.info("citations index: %s citations (%s with a word range)", info.get("citations"), info.get("with_range"))


def _attempt(path: Path) -> bool:
    try:
        build_once(path)
        return True
    except Exception as e:  # noqa: BLE001: keep the old index; retried later
        with STATUS.lock:
            STATUS.last_error = f"{type(e).__name__}: {e}"
            if STATUS.built is None:
                STATUS.state = "failed"
        log.warning("citations index: %s", e)
        return False


def next_run(now: datetime | None = None) -> datetime:
    tz = ZoneInfo(config.CACHE_TZ)
    now = (now or datetime.now(tz)).astimezone(tz)
    run = datetime.combine(now.date(), time.fromisoformat(config.CITATIONS_BUILD_AT), tzinfo=tz)
    return run if run > now else run + timedelta(days=1)


def _sleep_until(when: datetime):
    with STATUS.lock:
        STATUS.next_build = when.isoformat(timespec="seconds")
    time_mod.sleep(max(1.0, (when - datetime.now(when.tzinfo)).total_seconds()))


def _loop(path: Path, have_index: bool):
    if not have_index:
        while not _attempt(path):
            _sleep_until(datetime.now(ZoneInfo(config.CACHE_TZ)) + timedelta(seconds=RETRY))
    while True:
        _sleep_until(next_run())
        while not _attempt(path):
            _sleep_until(datetime.now(ZoneInfo(config.CACHE_TZ)) + timedelta(seconds=RETRY))


def start():
    """Start the builds (called once at app startup)."""
    path = Path(config.CITATIONS_INDEX)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_name(path.name + ".building").unlink(missing_ok=True)  # left by a build that was cut off
    info = citations_index.info(path)
    if info:
        STATUS.take(info)
    else:
        with STATUS.lock:
            STATUS.state = "waiting"
    threading.Thread(target=_loop, args=(path, bool(info)), name="citations-build", daemon=True).start()
