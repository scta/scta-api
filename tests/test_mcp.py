"""The MCP server at /mcp: real JSON-RPC over HTTP through the app, on the local fixture (no SPARQL)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module
from scta_api import citations_build, mcp
from scta_api.resolve import Resolution, Unit
from scta_api.sparql import NotFound

FIX = Path(__file__).parent / "fixtures" / "item.xml"
HEADERS = {"Accept": "application/json, text/event-stream", "Host": "scta.info"}


def fixture_resolve(the_id):
    if the_id != "item1":
        raise NotFound(f"{the_id} not found")
    r = Resolution("item1", "expression", "structureItem", "item1/critical/transcription", "work1")
    r.units.append(Unit("https://github.com/scta-texts/work1/raw/master/item1/item1.xml", FIX, None,
                        "item1", "item1/critical/transcription"))
    return r


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(mcp, "resolve", fixture_resolve)
    monkeypatch.setattr(citations_build, "start", lambda: None)  # no build from the live triplestore in tests
    with TestClient(app_module.app) as c:  # runs the lifespan, which starts the MCP session manager
        yield c


def rpc(client, method, params=None, id=1):
    r = client.post("/mcp", headers=HEADERS,
                    json={"jsonrpc": "2.0", "id": id, "method": method, "params": params or {}})
    assert r.status_code == 200, r.text
    return r.json()


def call(client, **arguments):
    return rpc(client, "tools/call", {"name": "get_text", "arguments": arguments})["result"]


def test_tools_list_describes_get_text(client):
    rpc(client, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "test", "version": "0"}})
    tools = {t["name"]: t for t in rpc(client, "tools/list")["result"]["tools"]}
    t = tools["get_text"]
    assert "paragraph by paragraph" in t["description"]
    assert t["inputSchema"]["required"] == ["id"]
    assert t["inputSchema"]["properties"]["limit"]["maximum"] == mcp.MAX_PARAGRAPHS
    assert t["annotations"]["readOnlyHint"] is True


def test_get_text_pages(client):
    first = call(client, id="item1", limit=2)["content"][0]["text"]
    assert "paragraphs 1–2 of 3" in first
    assert "[p1] Quaero utrum Deus sit, et sic patet." in first
    assert "offset=2" in first
    rest = call(client, id="item1", offset=2)["content"][0]["text"]
    assert "paragraphs 3–3 of 3" in rest and "[tmp:item1:2]" in rest and "More:" not in rest


def test_get_text_names_the_interpretation_of_a_long_text(client, monkeypatch):
    monkeypatch.setattr(mcp.interpretation_index, "get", lambda i: {"id": i})
    text = lambda **kw: call(client, id="item1", **kw)["content"][0]["text"]
    assert "get_interpretation with id='item1'" in text(limit=2)
    assert "get_interpretation" not in text()  # it all fits: no need for a summary
    assert "get_interpretation" not in text(offset=1, limit=1)


def test_get_text_unknown_id_and_bad_args(client):
    assert "No text for 'nope'" in call(client, id="nope")["content"][0]["text"]
    bad = call(client, id="item1", limit=500)  # over the limit: the SDK rejects it
    assert bad["isError"] is True


def test_root_lists_mcp(client):
    assert "/mcp" in client.get("/").json()["apis"]["mcp"]


# --- the other tools, called directly (the HTTP layer is the same for all; tools/list checks they're served) ---

from scta_api import nav, resource


def test_tools_list_has_all_tools(client):
    names = {t["name"] for t in rpc(client, "tools/list")["result"]["tools"]}
    assert names == {"get_text", "get_structure", "search_texts", "get_metadata", "locate_segment", "get_line_image",
                     "compare_witnesses", "find_similar", "find_text_reuse", "get_interpretation",
                     "search_interpretations", "find_citations"}


def test_get_structure(monkeypatch):
    N = nav.Node
    monkeypatch.setattr(nav, "node", lambda i: N("work1", "Work One", "expression", "structureCollection", 1))
    monkeypatch.setattr(nav, "parent", lambda i: N("sententiae", "Sentences Commentaries", "workGroup", None, None))
    monkeypatch.setattr(nav, "children", lambda i, k: [N(f"q{n}", f"Quaestio {n}", "expression", "structureItem", 2)
                                                       for n in range(1, 6)])
    monkeypatch.setattr(nav, "versions", lambda i, t: [N("work1/critical", "Critical", "manifestation", None, None, True),
                                                       N("work1/reims", "Reims", "manifestation", None, None)])
    out = mcp.get_structure("work1", limit=2)
    assert out.splitlines()[0] == "work1 — Work One (expression, structureCollection, level 1)"
    assert "Part of: sententiae — Sentences Commentaries" in out
    assert "Parts (1–2 of 5):" in out and "  2. q2 — Quaestio 2" in out and "offset=2" in out
    assert "work1/critical — Critical [default]" in out
    assert out.splitlines()[-1] == "  work1/reims — Reims"  # not the default: no mark
    page2 = mcp.get_structure("work1", offset=4, limit=2)
    assert "Parts (5–5 of 5):" in page2 and "More:" not in page2


def test_get_structure_unknown(monkeypatch):
    def nope(i):
        raise NotFound(i)
    monkeypatch.setattr(nav, "node", nope)
    assert mcp.get_structure("nope") == "No SCTA resource with id 'nope'."


def test_search_texts_merges_neighbouring_hits(monkeypatch, tmp_path):
    idx = tmp_path / "search.sqlite"
    idx.write_bytes(b"")
    monkeypatch.setattr(mcp.config, "SEARCH_INDEX", str(idx))
    hit = lambda s, e, h, b="", a="": {"id": f"p1@{s}-{e}", "range": f"{s}-{e}", "hit": h, "before": b, "after": a}
    found = {"total": 12, "results": [{
        "id": "p1", "work": {"id": "w1", "title": "Work One"}, "author": [{"id": "a1", "title": "Author One"}],
        "item": {"id": "q1", "title": "Quaestio 1"}, "hitCount": 3,
        "hits": [hit(6, 6, "caritas", "vtrum", "augeri possit"), hit(7, 7, "augeri", "vtrum caritas", "possit"),
                 hit(13, 13, "caritas", "dico quod", "simpliciter")]}]}
    seen = {}
    def fake(db, q, filters, **kw):
        seen.update(filters=filters, **kw)
        return found
    monkeypatch.setattr(mcp.search, "search", fake)
    out = mcp.search_texts("caritas augeri", author="a1", limit=1)
    assert seen["filters"] == {"author": ["a1"], "within": []} and seen["target"] == "paragraphs"
    assert "12 paragraphs match 'caritas augeri'; results 1–1." in out
    assert "1. [p1] Author One, Work One [w1], Quaestio 1 [q1]" in out
    assert "p1@6-7: …vtrum »caritas augeri« possit…" in out and "p1@13-13" in out
    assert "offset=1" in out
    assert seen["facets"] == ("work",) and "find_text_reuse" not in out
    found["facets"] = {"work": {"count": 2, "values": [{"id": "w1", "count": 11}, {"id": "w2", "count": 1}]}}
    out = mcp.search_texts('"caritas augeri"', limit=1)
    assert "(All 12 are in 2 works: w1 (11), w2 (1).)" in out and "find_text_reuse" in out
    mcp.search_texts("caritas", offset=1)
    assert seen["facets"] == ()


def test_search_texts_incipits(monkeypatch, tmp_path):
    idx = tmp_path / "search.sqlite"
    idx.write_bytes(b"")
    monkeypatch.setattr(mcp.config, "SEARCH_INDEX", str(idx))
    found = {"total": 1, "results": [{
        "id": "bgy6gt-d1e455-Dd1e104", "incipit": "Huius edicti aequitas", "longTitle": "Digest, Liber 2, 14, 1",
        "titles": [{"title": "De pactis.", "hits": ["1-2"]}], "work": {"id": "bgy6gt", "title": "Digest"},
        "author": [], "paragraphs": 3, "incipitHits": ["1-2"]}]}
    seen = {}
    def fake(db, q, filters, **kw):
        seen.update(q=q, **kw)
        return found
    monkeypatch.setattr(mcp.search, "search", fake)
    out = mcp.search_texts('^"huius edicti"', search_in="incipits", title="de pactis", within="bgy6gt")
    assert seen["target"] == "incipits" and seen["title"] == "de pactis"
    assert "1 incipits match '^\"huius edicti\"' with title 'de pactis'" in out
    assert ("1. bgy6gt-d1e455-Dd1e104 — Huius edicti aequitas  (Digest, Liber 2, 14, 1; under: De pactis.; "
            "Digest [bgy6gt]; 3 paragraphs)") in out


def test_search_texts_without_index(monkeypatch):
    monkeypatch.setattr(mcp.config, "SEARCH_INDEX", None)
    assert "isn't available" in mcp.search_texts("deus")


def test_get_metadata(monkeypatch):
    S, P, D = "http://scta.info/resource/", "http://scta.info/property/", "http://purl.org/dc/elements/1.1/"
    V = resource.Value
    props = {resource.RDF_TYPE: [V(S + "codex", True)], D + "title": [V("Reims 506", False)],
             P + "hasSurface": [V(S + f"reims/{n}r", True) for n in (10, 2, 1)] + [V(S, True)],
             "http://www.w3.org/ns/ldp#inbox": [V("http://inbox.scta.info/x", True)]}
    linked = {S + f"reims/{n}r": {D + "title": [f"{n}r"], P + "order": [f"{n:04}"]} for n in (10, 2, 1)}
    monkeypatch.setattr(resource, "triples", lambda i: (props, linked, {}))
    out = mcp.get_metadata("reims")
    assert out.splitlines()[:2] == ["reims (codex)", "title: Reims 506"]
    assert "hasSurface (3):\n  reims/1r — 1r\n  reims/2r — 2r\n  reims/10r — 10r" in out  # in order; bare namespace dropped
    assert "inbox" not in out


def test_locate_segment_exact_and_close(monkeypatch):
    def para(the_id):
        r = Resolution(the_id, "expression", "structureBlock", f"{the_id}/critical/transcription", "work1")
        r.units.append(Unit("https://github.com/scta-texts/work1/raw/master/item1/item1.xml", FIX, the_id,
                            the_id, r.transcription))
        return r
    monkeypatch.setattr(mcp, "resolve", para)
    exact = mcp.locate_segment("p2", "Ego, sum qui SUM")  # punctuation and case ignored
    assert exact.startswith("Found 1 time in p2:") and "p2@4-7: " in exact and "»Ego sum qui sum«" in exact
    close = mcp.locate_segment("p2", "Ego sum quis sum")
    assert close.startswith("Not found exactly") and "»Ego sum qui sum«" in close
    assert mcp.locate_segment("p2", "nihil omnino simile hic").startswith("Not found in p2")


def test_locate_segment_only_paragraphs(client):  # the client fixture resolves item1, a structureItem
    out = mcp.locate_segment("item1", "Ego sum qui sum")
    assert out.startswith("item1 is not a paragraph (item)")


def test_user_docs_list_every_tool(client):
    """docs/mcp.md (published on scta.info/docs) documents each tool, with its parameters in order."""
    import re
    doc = (Path(__file__).parent.parent / "docs" / "mcp.md").read_text()
    rows = dict(re.findall(r"^\| `(\w+)\(([^)]*)\)` \|", doc, re.M))
    for t in rpc(client, "tools/list")["result"]["tools"]:
        assert t["name"] in rows, f"{t['name']} is missing from the tools table in docs/mcp.md"
        assert rows[t["name"]].split(", ") == list(t["inputSchema"]["properties"]), t["name"]
    assert set(rows) == {t["name"] for t in rpc(client, "tools/list")["result"]["tools"]}


def test_get_text_segment_and_full_uri(monkeypatch):
    def para(the_id):
        if the_id == "item1":
            return fixture_resolve(the_id)
        r = Resolution(the_id, "expression", "structureBlock", f"{the_id}/critical/transcription", "work1")
        r.units.append(Unit("https://github.com/scta-texts/work1/raw/master/item1/item1.xml", FIX, the_id,
                            "item1", r.transcription))
        return r
    monkeypatch.setattr(mcp, "resolve", para)
    monkeypatch.setattr(mcp.texts_sync, "ready", lambda: True)
    out = mcp.get_text("http://scta.info/resource/p1@3-5")
    assert out.splitlines() == ["p1@3-5: words 3–5 of 7 in paragraph p1 (transcription p1/critical/transcription).",
                                "  …Quaero utrum »Deus sit, et« sic patet…"]
    assert "shortened to p1@6-7" in mcp.get_text("p1@6-99")
    assert "only 7 words" in mcp.get_text("p1@8")
    assert mcp.get_text("item1@1-2").startswith("item1 is not a paragraph (item)")
    assert mcp.get_text("https://scta.info/resource/item1").startswith("item1 (expression)")  # a full URI for a plain id
