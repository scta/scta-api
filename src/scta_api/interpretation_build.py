"""When the interpretation index (interpretation_index.py) is built.

- **At startup**, once the texts are there: always, since it takes seconds (deployed, the texts the sync downloaded;
  locally, the clones, so interpretations not yet pushed are served too). Until the first build, an index left by
  an earlier run is served if it has this code's FORMAT.
- **Daily** at `SCTA_INTERPRETATION_BUILD_AT` (default 04:45 in `SCTA_CACHE_TZ`, after the 04:00 texts sync), when
  the texts sync is on. An interpretation.json pushed today is served tomorrow morning (or after a restart).
- **How:** in a child process (`python -m scta_api.interpretation_index`), at low priority, so parsing the JSON
  doesn't hold up requests; it writes a new file and renames it over the old one when complete.
- **State** in /health (`interpretation`); /ready waits for a first index.
"""

import json
import logging
import os
import subprocess
import sys
import threading
import time as time_mod
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config, interpretation_index, texts_sync

log = logging.getLogger("scta_api.interpretation_build")


class Status:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = "off"   # off | waiting (for the texts or the first build) | ready | failed (no index yet)
        self.built = None
        self.files = None
        self.interpretations = None
        self.skipped = []    # files that didn't parse
        self.duplicates = 0  # ids already loaded from another file
        self.last_error = None
        self.next_build = None

    def as_dict(self):
        with self.lock:
            return {k: v for k, v in self.__dict__.items() if k != "lock"}

    def take(self, info: dict):
        with self.lock:
            self.state, self.built = "ready", info.get("built")
            self.files, self.interpretations = info.get("files"), info.get("interpretations")
            self.skipped, self.duplicates = info.get("skipped", []), len(info.get("duplicates", []))


STATUS = Status()


def build_once(path: Path):
    proc = subprocess.run([sys.executable, "-m", "scta_api.interpretation_index", str(path),
                           "--texts-dir", str(config.TEXTS_DIR)],
                          capture_output=True, text=True, preexec_fn=lambda: os.nice(10))
    if proc.returncode != 0:
        path.with_name(path.name + ".building").unlink(missing_ok=True)
        err = (proc.stderr.strip().splitlines() or ["no output"])[-1]
        raise RuntimeError(f"interpretation index build failed (exit {proc.returncode}): {err}")
    info = interpretation_index.info(path) or {}
    STATUS.take(info)
    with STATUS.lock:
        STATUS.last_error = None
    log.info("interpretation index: %s interpretations from %s files (%d skipped)",
             info.get("interpretations"), info.get("files"), len(info.get("skipped", [])))


def _attempt(path: Path):
    try:
        build_once(path)
    except Exception as e:  # noqa: BLE001: keep the old index; retried at the next run
        with STATUS.lock:
            STATUS.last_error = f"{type(e).__name__}: {e}"
            if STATUS.built is None:
                STATUS.state = "failed"
        log.warning("interpretation index: %s", e)


def next_run(now: datetime | None = None) -> datetime:
    tz = ZoneInfo(config.CACHE_TZ)
    now = (now or datetime.now(tz)).astimezone(tz)
    run = datetime.combine(now.date(), time.fromisoformat(config.INTERPRETATION_BUILD_AT), tzinfo=tz)
    return run if run > now else run + timedelta(days=1)


def _loop(path: Path):
    while not texts_sync.ready():
        time_mod.sleep(10)
    _attempt(path)
    while texts_sync.enabled():  # locally the clones only change by hand: rebuild with the CLI, or restart
        nxt = next_run()
        with STATUS.lock:
            STATUS.next_build = nxt.isoformat(timespec="seconds")
        time_mod.sleep(max(1.0, (nxt - datetime.now(nxt.tzinfo)).total_seconds()))
        _attempt(path)


def start():
    """Start the builds (called once at app startup)."""
    path = Path(config.INTERPRETATION_INDEX)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_name(path.name + ".building").unlink(missing_ok=True)  # left by a build that was cut off
    info = interpretation_index.info(path)
    if info:
        STATUS.take(info)  # an index from an earlier run: served until the startup build replaces it
    else:
        with STATUS.lock:
            STATUS.state = "waiting"
    threading.Thread(target=_loop, args=(path,), name="interpretation-build", daemon=True).start()
