"""The SPARQL result cache: emptied at the daily reset, refilled by requests (cache.py)."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module
from scta_api import cache

NY = ZoneInfo("America/New_York")


def test_build_label_changes_at_five_new_york_time():
    assert cache.build_label(datetime(2026, 11, 29, 4, 59, tzinfo=NY)) == "2026-11-28"
    assert cache.build_label(datetime(2026, 11, 29, 5, 0, tzinfo=NY)) == "2026-11-29"
    # the server's own clock zone doesn't matter: 09:59 UTC is 04:59 in New York (EST)
    assert cache.build_label(datetime(2026, 11, 29, 9, 59, tzinfo=timezone.utc)) == "2026-11-28"
    # daylight saving time: in July 05:00 New York is 09:00 UTC
    assert cache.build_label(datetime(2026, 7, 1, 9, 0, tzinfo=timezone.utc)) == "2026-07-01"


@pytest.fixture
def clock(monkeypatch):
    """A cache whose build label is set by the test."""
    now = {"label": "day1"}
    monkeypatch.setattr(cache, "build_label", lambda: now["label"])
    return now


def counting_fetch():
    calls = []

    def fetch(q):
        calls.append(q)
        return (q.upper(),)
    return fetch, calls


def test_hit_then_reset_on_new_build(clock):
    c, (fetch, calls) = cache.QueryCache(10), counting_fetch()
    assert c.get("a", fetch) == ("A",) and c.get("a", fetch) == ("A",)
    assert calls == ["a"]  # the second request came from the cache
    clock["label"] = "day2"
    assert c.get("a", fetch) == ("A",)
    assert calls == ["a", "a"]  # a new build: asked Fuseki again
    assert c.state()["queries"] == 1 and c.state()["build"] == "day2"


def test_least_recently_used_dropped(clock):
    c, (fetch, calls) = cache.QueryCache(2), counting_fetch()
    c.get("a", fetch), c.get("b", fetch), c.get("a", fetch), c.get("c", fetch)  # b is the least recently used
    c.get("a", fetch), c.get("b", fetch)
    assert calls == ["a", "b", "c", "b"]


def test_errors_are_not_cached(clock):
    c = cache.QueryCache(10)
    with pytest.raises(RuntimeError):
        c.get("a", lambda q: (_ for _ in ()).throw(RuntimeError("Fuseki down")))
    assert c.get("a", lambda q: ("ok",)) == ("ok",)


def test_a_result_fetched_across_the_reset_is_not_stored_in_the_new_build(clock):
    c = cache.QueryCache(10)

    def slow_fetch(q):  # the reset happens while this query runs
        clock["label"] = "day2"
        return ("old",)
    assert c.get("a", slow_fetch) == ("old",)
    assert c.get("a", lambda q: ("new",)) == ("new",)


def test_health_shows_the_cache():
    state = TestClient(app_module.app).get("/health").json()["cache"]
    assert set(state) == {"build", "queries", "size", "hits", "misses", "reset"}
    assert state["reset"] == "daily at 05:00 America/New_York"
