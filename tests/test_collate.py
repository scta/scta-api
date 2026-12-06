"""collate.py and MCP compare_witnesses: variant places from a CollateX table, located in the canonical words."""

from scta_api import collate, mcp, texts_sync

W = collate.Witness


def ws():
    return [W("critical", "p1/critical", "Critical", True, "Circa prologum in quo magister".split()),
            W("reims", "p1/reims", "Reims", False, "irca prologum magistri petri in quo Magister".split())]


# rows: one aligned place each, a cell per witness (critical, reims), as collatex() returns them
TABLE = [[["Circa "], ["irca "]], [["prologum "], ["prologum "]], [[], ["magistri ", "petri "]],
         [["in ", "quo ", "magister "], ["in ", "quo ", "Magister "]]]


def test_places_located_in_the_canonical_words():
    found = collate.places(ws(), TABLE)
    assert [(p.start, p.end, p.readings, p.spans) for p in found] == [
        (1, 1, {"critical": "Circa", "reims": "irca"}, {"critical": (1, 1), "reims": (1, 1)}),
        (2, 1, {"critical": "", "reims": "magistri petri"}, {"critical": (2, 1), "reims": (3, 4)})]  # added after 2
    assert found[1].addition and not found[0].addition


def test_spelling_ignored_on_request():
    table = [[["uel "], ["vel "]]]
    w = [W("critical", "p/critical", "C", True, ["uel"]), W("reims", "p/reims", "R", False, ["vel"])]
    assert len(collate.places(w, table)) == 1 and collate.places(w, table, ignore_spelling=True) == []


def test_collatex_columns_follow_its_witness_order(monkeypatch):
    class Answer:
        def raise_for_status(self): pass
        def json(self): return {"witnesses": ["reims", "critical"], "table": [[["irca "], ["Circa "]]]}
    monkeypatch.setattr(collate.httpx, "post", lambda *a, **k: Answer())
    assert collate.collatex(ws()) == [[["Circa "], ["irca "]]]


def test_compare_witnesses_text(monkeypatch):
    monkeypatch.setattr(texts_sync, "ready", lambda: True)
    monkeypatch.setattr(collate, "collate", lambda pid, only, spelling: (ws(), collate.places(ws(), TABLE), 4))
    out = mcp.compare_witnesses("http://scta.info/resource/p1")
    assert out.splitlines()[0] == "p1: 2 witnesses, 2 places where they differ (of 4 aligned places)."
    assert "1. p1@1-1\n   critical 1-1: Circa\n   reims 1-1: irca" in out
    assert "2. after p1@2-2 »prologum«  (…Circa prologum)\n   critical after 2: —\n   reims 3-4: magistri petri" in out


def test_compare_witnesses_errors(monkeypatch):
    monkeypatch.setattr(texts_sync, "ready", lambda: True)
    def fail(*a):
        raise collate.CollationError("p1 is not a paragraph: compare_witnesses collates one paragraph at a time")
    monkeypatch.setattr(collate, "collate", fail)
    assert mcp.compare_witnesses("p1").startswith("Can't collate: p1 is not a paragraph")
