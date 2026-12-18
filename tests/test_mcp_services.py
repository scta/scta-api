"""The MCP tools of mcp_services.py: similarity with that service faked, interpretations over a small index."""

import json

import httpx
import pytest

from scta_api import config, interpretation_index as idx, mcp_services as ms

SIM = "http://sim/api/similarity/v1"


def summary(i, title, author="Thomas Aquinas", qt=None, parent="p", work="w"):
    return {"id": i, "title": title, "structure_type": "structureItem", "author": {"id": "a", "name": author},
            "question_title": qt, "parent": parent, "work": work}


class Fake:
    """Answers httpx.request like the two services; records the calls."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw))
        status, body = self.routes.get((method, url), (404, {"detail": "not found"}))
        if isinstance(body, Exception):
            raise body
        return httpx.Response(status, json=body, request=httpx.Request(method, url))


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(config, "SIMILARITY_URL", SIM)

    def install(routes):
        f = Fake(routes)
        monkeypatch.setattr(ms.httpx, "request", f)
        return f
    return install


def similar(results, covered=True, reason=None):
    return {"resource": summary("q1", "Scriptum, Liber 1, Quaestio 2"), "by": "text", "covered": covered,
            "reason": reason, "results": results, "parents": {}}


def test_find_similar_lists_ids_scores_and_next_page(fake):
    rs = [{**summary(f"r{n}", f"Work {n}", qt="Utrum deus sit ubique" if n == 1 else None),
           "score": 0.5 - n / 100, "scores": {"text": 0.5 - n / 100, "citations": 0.2 if n == 1 else None}}
          for n in range(1, 4)]
    f = fake({("GET", f"{SIM}/resources/q1/similar"): (200, similar(rs))})
    out = ms.find_similar("http://scta.info/resource/q1", limit=2, offset=1)
    assert f.calls[0][2]["params"] == {"by": "text", "limit": 3, "exclude": "family"}
    assert "results 2–3" in out and "[r1]" not in out
    assert "2. [r2] Thomas Aquinas, Work 2" in out and "text 0.48" in out
    assert "offset=3" in out


def test_find_similar_options_uncovered_and_unknown(fake):
    f = fake({("GET", f"{SIM}/resources/q1/similar"): (200, similar([], covered=False,
                                                                    reason="titles: it has no question title"))})
    out = ms.find_similar("q1", by="titles", exclude_own_parts=False, exclude_work=True, include_paragraphs=True)
    assert f.calls[0][2]["params"]["exclude"] == "work"
    assert "structureBlock" in f.calls[0][2]["params"]["structure_type"]
    assert out.endswith("no results by titles: it has no question title.")
    assert "No resource 'nope'" in ms.find_similar("nope")


def test_service_down_or_starting(fake):
    fake({("GET", f"{SIM}/resources/q1/similar"): (503, {"detail": "release 2026.10 is building"}),
          ("GET", f"{SIM}/resources/q2/similar"): (200, httpx.ConnectError("refused"))})
    assert "starting" in ms.find_similar("q1")
    assert "didn't answer" in ms.find_similar("q2")


def test_find_text_reuse_by_id_and_by_passage(fake):
    hit = {**summary("ps62_4", "Biblia, Psalmi, Caput 62", author="Biblia"), "score": 0.3, "scores": {"reuse": 0.3}}
    f = fake({("GET", f"{SIM}/blocks/b1/text-reuse"): (200, {"resource": summary("b1", ", Liber 11", "Augustine"),
                                                             "covered": True, "results": [hit]}),
              ("POST", f"{SIM}/text-reuse"): (200, {"text": "x", "results": [hit]}),
              ("GET", f"{SIM}/blocks/q1/text-reuse"): (200, {"resource": summary("q1", "Q"), "covered": False,
                                                             "reason": "it is not a block", "results": []})})
    assert "(Augustine, Liber 11)" in ms.find_text_reuse(id="b1") and "[ps62_4]" in ms.find_text_reuse(id="b1")
    assert "1. [ps62_4] Biblia, Biblia, Psalmi, Caput 62 — 0.30" in ms.find_text_reuse(text="omne datum optimum")
    assert f.calls[-1][2]["json"] == {"text": "omne datum optimum", "limit": 15}
    assert "Give a paragraph id" in ms.find_text_reuse(id="q1")
    assert "either id" in ms.find_text_reuse()


@pytest.fixture
def interps(tmp_path, monkeypatch):
    texts = tmp_path / "texts"
    (texts / "w" / "s").mkdir(parents=True)
    para = {"level": "paragraph", "model": "m", "prompt_version": "v1", "generated_at": "2026-09-24T00:00:00Z",
            "source_commit": "af9ba6cc2b"}
    (texts / "w" / "s" / "interpretation.json").write_text(json.dumps({
        "s-p1": {"summary": "Asks whether God is everywhere.", "claims": ["God is everywhere."],
                 "concepts": ["divine ubiquity"], "_metadata": para},
        **{f"s-{x}": {"summary": "word " * 100, "concepts": ["Divine ubiquity"], "_metadata": para} for x in "abc"},
    }))
    out = tmp_path / "i.sqlite"
    idx.build(texts, out)
    monkeypatch.setattr(config, "INTERPRETATION_INDEX", out)


def test_get_interpretation(interps):
    out = ms.get_interpretation("http://scta.info/resource/s-p1")
    assert out.startswith("s-p1 (paragraph, in work w, section s)")
    assert "Summary: Asks whether God is everywhere." in out and "- God is everywhere." in out
    assert "Concepts: divine ubiquity" in out and "m, v1, 2026-09-24, from text version af9ba6c" in out
    assert "No interpretation of 'p2'" in ms.get_interpretation("p2")


def test_search_interpretations_pages(interps):
    out = ms.search_interpretations(concept="divine ubiquity", offset=2, limit=1)
    assert "4 interpretations match concept 'divine ubiquity'; results 3–3." in out
    assert "3. [s-b] (paragraph, work w) word" in out and out.count("word") < 80 and "offset=3" in out
    assert "1 interpretations match 'everywhere'" in ms.search_interpretations(text="everywhere")
    assert "either concept" in ms.search_interpretations()


def test_interpretations_not_built_yet(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "INTERPRETATION_INDEX", tmp_path / "none.sqlite")
    assert "still being built" in ms.get_interpretation("x")
    assert "still being built" in ms.search_interpretations(text="x")


def test_search_interpretations_takes_works_in_turn(tmp_path, monkeypatch):
    texts = tmp_path / "texts"
    for work, n in (("a", 1), ("b", 3), ("c", 2)):
        (texts / work / "s").mkdir(parents=True)
        (texts / work / "s" / "interpretation.json").write_text(json.dumps({
            **{f"s-{work}{x}": {"summary": "On charity.", "_metadata": {"level": "paragraph"}} for x in range(n)},
            f"s-{work}q": {"summary": "On charity.", "_metadata": {"level": "item"}}}))
    idx.build(texts, tmp_path / "i.sqlite")
    monkeypatch.setattr(config, "INTERPRETATION_INDEX", tmp_path / "i.sqlite")
    first = ms.search_interpretations(text="charity", limit=3)
    assert [first.index(f"[s-{w}q]") for w in "bca"] == sorted(first.index(f"[s-{w}q]") for w in "bca")
    assert "In 3 works: b (4), c (3), a (2)." in first and "Only 3 works have interpretations" in first
    rest = ms.search_interpretations(text="charity", offset=3, limit=50)
    ids = [line.split("[")[1].split("]")[0] for out in (first, rest) for line in out.splitlines() if "] (" in line]
    assert len(ids) == len(set(ids)) == 9  # the pages neither repeat nor miss any
    assert "Only 3 works" not in rest  # said once, on the first page
    assert "Only 3 works have interpretations" in ms.search_interpretations(text="nihil")


def test_find_text_reuse_says_what_else_to_try(fake):
    hit = {**summary("p9", "T"), "score": 0.3, "scores": {"reuse": 0.3}}
    fake({("GET", f"{SIM}/blocks/b1/text-reuse"): (200, {"resource": summary("b1", "B"), "covered": True,
                                                         "results": [hit]})})
    out = ms.find_text_reuse(id="b1")
    assert "find_citations with id='b1'" in out and "search_texts" in out and "Only the best" not in out
    assert "Only the best 1" in ms.find_text_reuse(id="b1", limit=1)
