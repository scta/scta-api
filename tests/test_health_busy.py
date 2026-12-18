"""/health and /ready answer while every other request is stuck waiting for the triplestore (app.py says why)."""

import asyncio
import threading

import httpx
import pytest

from scta_api import app as app_module, oai, resource

JSONLD = {"accept": "application/ld+json"}


@pytest.mark.parametrize("path, headers", [
    ("/api/resource/v1/resources/lectio1", {}),  # a plain route: fills the thread pool
    ("/resource/lectio1", JSONLD),               # async routes: must not hold the event loop
    ("/oai?verb=Identify", {}),
])
def test_health_answers_while_requests_are_stuck(monkeypatch, path, headers):
    release, started = threading.Event(), threading.Event()

    def stuck(*args, **kwargs):
        started.set()
        release.wait(10)
        return {} if "oai" not in path else b"<x/>"

    monkeypatch.setattr(resource, "jsonld", stuck)
    monkeypatch.setattr(oai, "respond", stuck)

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app_module.app), base_url="http://test") as c:
            slow = [asyncio.create_task(c.get(path, headers=headers)) for _ in range(60)]  # more than the 40 threads
            try:
                while not started.is_set():
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.1)
                assert not release.is_set() and not any(t.done() for t in slow)
                for check in ("/health", "/ready"):
                    r = await asyncio.wait_for(c.get(check), 2)
                    assert r.status_code in (200, 503)
                assert not any(t.done() for t in slow)
            finally:
                release.set()
            assert {r.status_code for r in await asyncio.gather(*slow)} == {200}

    asyncio.run(go())
