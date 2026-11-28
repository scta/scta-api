"""The SPARQL result cache: emptied once per build, refilled by requests.

Why: crawlers and scrapers ask for the same resources again and again; without a cache each request is
several SPARQL queries to Fuseki. With one, a query runs once per build per instance.

How it stays correct:
- Every entry is stored under the current **build label**. When the label changes, the cache starts over
  empty (old entries are dropped, nothing is re-run) and refills as requests come in.
- The label today comes from the clock: the date of the most recent daily reset (`SCTA_CACHE_RESET`, default
  05:00, in `SCTA_CACHE_TZ`, default America/New_York). The nightly scta-rdf build starts at 02:30 and is done
  long before 05:00. Every instance reads the same clock, so all of them switch at the same moment and serve
  the same build.
- Later the label can come from a build marker written into the graph at the end of the scta-rdf build
  (`build_label()` is the only thing to change); then the cache starts over exactly when a build finishes.

Bounded like the old lru_cache: at most `SCTA_CACHE_SIZE` queries (default 4096), least recently used dropped.
Errors are not cached (the exception propagates and the next request tries again); empty results are.
"""

import threading
from collections import OrderedDict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import config


def build_label(now: datetime | None = None) -> str:
    """The build the cache belongs to: the local date of the most recent daily reset, e.g. '2026-11-28'.

    Before 05:00 on the 29th it is still '2026-11-28' (yesterday's reset); from 05:00 it is '2026-11-29'."""
    tz = ZoneInfo(config.CACHE_TZ)
    local = (now or datetime.now(tz)).astimezone(tz)
    reset = time.fromisoformat(config.CACHE_RESET)
    day = local.date() if local.time() >= reset else local.date() - timedelta(days=1)
    return day.isoformat()


class QueryCache:
    """{query: rows} for one build label, least recently used dropped beyond `size`. Thread-safe: FastAPI runs
    plain (non-async) endpoints in a thread pool, so several requests can use it at once."""

    def __init__(self, size: int):
        self.size = size
        self.label: str | None = None
        self._entries: OrderedDict[str, tuple] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def _check_label(self) -> str:
        label = build_label()
        if label != self.label:  # a new build: start over, empty
            self.label = label
            self._entries.clear()
            self.hits = self.misses = 0
        return label

    def get(self, query: str, fetch) -> tuple:
        """The cached rows for `query`, or `fetch(query)` stored under the current label."""
        with self._lock:
            label = self._check_label()
            if query in self._entries:
                self._entries.move_to_end(query)
                self.hits += 1
                return self._entries[query]
            self.misses += 1
        rows = fetch(query)  # outside the lock: slow, and other requests shouldn't wait for it
        with self._lock:
            if self.label == label:  # don't store a result from before a reset into the new build
                self._entries[query] = rows
                self._entries.move_to_end(query)
                while len(self._entries) > self.size:
                    self._entries.popitem(last=False)
        return rows

    def clear(self):
        with self._lock:
            self.label = None
            self._entries.clear()
            self.hits = self.misses = 0

    def state(self) -> dict:
        with self._lock:
            self._check_label()
            return {"build": self.label, "queries": len(self._entries), "size": self.size,
                    "hits": self.hits, "misses": self.misses,
                    "reset": f"daily at {config.CACHE_RESET} {config.CACHE_TZ}"}
