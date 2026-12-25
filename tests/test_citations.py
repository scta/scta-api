"""The citations index (citations_index.py), built from a fake graph, and the citations API (routers/citations.py)."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module, citations_index as idx, config

P = "/api/citations/v1"
R = "http://scta.info/resource/"
QUOTE, REF = f"{R}structureElementQuote", f"{R}structureElementRef"

# Two citing works (wa, wb), one cited work (lombard: paragraphs l1, l2 in book lb1) and a Bible verse.
CITATIONS = [
    # wa: a quote of l1@1-4 (twice the same row: a second structureElementText), a ref to l2 (whole), a Bible quote
    {"e": f"{R}wa-q1", "type": QUOTE, "para": f"{R}wa-p1", "work": f"{R}wa", "text": "\n  veteris ac\n novae ",
     "note": " Sent. I, d. 1 ", "src": f"{R}l1", "start": "1", "end": "4"},
    {"e": f"{R}wa-q1", "type": QUOTE, "para": f"{R}wa-p1", "work": f"{R}wa", "text": "another text",
     "src": f"{R}l1", "start": "1", "end": "4"},
    {"e": f"{R}wa-r1", "type": REF, "para": f"{R}wa-p2", "work": f"{R}wa", "text": "ut supra", "src": f"{R}l2"},
    {"e": f"{R}wa-q2", "type": QUOTE, "para": f"{R}wa-p2", "work": f"{R}wa", "text": "fides spes caritas",
     "src": f"{R}Icor13_13"},
    # wb: a quote of l1@10-20, and one element citing two sources
    {"e": f"{R}wb-q1", "type": QUOTE, "para": f"{R}wb-p1", "work": f"{R}wb", "text": "x", "src": f"{R}l1",
     "start": "10", "end": "20"},
    {"e": f"{R}wb-q2", "type": QUOTE, "para": f"{R}wb-p1", "work": f"{R}wb", "text": "y", "src": f"{R}l1",
     "start": "3", "end": "12"},
    {"e": f"{R}wb-q2", "type": QUOTE, "para": f"{R}wb-p1", "work": f"{R}wb", "text": "y", "src": f"{R}l2",
     "start": "1", "end": "2"},
    {"e": f"{R}wb-x", "type": f"{R}somethingElse", "para": f"{R}wb-p1", "work": f"{R}wb", "src": f"{R}l2"},
]
ELEMENT_MEMBERS = [{"e": f"{R}{e}", "a": f"{R}{a}"} for e, a in [
    ("wa-q1", "wa"), ("wa-q1", "wa-i1"), ("wa-r1", "wa"), ("wa-r1", "wa-i1"), ("wa-q2", "wa"), ("wa-q2", "wa-i1"),
    ("wb-q1", "wb"), ("wb-q2", "wb")]]
SOURCE_MEMBERS = [{"src": f"{R}{s}", "a": f"{R}{a}"} for s, a in [
    ("l1", "lombard"), ("l1", "lb1"), ("l2", "lombard"), ("l2", "lb1"), ("Icor13_13", "bible")]]
BLOCK, ITEM, COLLECTION = "structureBlock", "structureItem", "structureCollection"
RESOURCES = [{"r": f"{R}{r}", "lt": lt, "t": t, "work": f"{R}{w}", "ord": o, "level": lv, "st": f"{R}{st}", "up": f"{R}{up}"}
             for r, lt, t, w, o, lv, st, up in [
    ("lombard", "Sententiae", "Sententiae", "lombard", "", "1", COLLECTION, "sententiae"),
    ("lb1", "Sententiae, Liber 1", " Liber\n 1 ", "lombard", "0001", "2", COLLECTION, "lombard"),
    ("l1", "Sententiae, Liber 1, l1", "l1", "lombard", "1", "3", BLOCK, "lb1"),
    # in the graph twice, with a second parent: the first by id is kept
    ("l2", "Sententiae, Liber 1, l2", "l2", "lombard", "2", "3", BLOCK, "zz-other"),
    ("l2", "Sententiae, Liber 1, l2", "l2", "lombard", "2", "3", BLOCK, "lb1"),
    ("Icor13_13", "Biblia, I Cor 13:13", "13", "bible", "1", "2", BLOCK, "bible"),
    ("wa", "Commentarius", "Commentarius", "wa", "", "1", COLLECTION, "sententiae"),
    ("wa-i1", "Commentarius, Quaestio 1", "Quaestio 1", "wa", "1", "2", ITEM, "wa"),
    ("wa-p1", "Commentarius, wa-p1", "wa-p1", "wa", "1", "3", BLOCK, "wa-i1"),
    ("wa-p2", "Commentarius, wa-p2", "wa-p2", "wa", "2", "3", BLOCK, "wa-i1"),
    ("wb-p1", "Lectura, wb-p1", "wb-p1", "wb", "1", "2", BLOCK, "wb")]]
# a division without an id, which the graph takes to be in one work, and a paragraph of another work in it
RESOURCES += [{"r": R, "lt": "Sententiae, ?", "work": f"{R}lombard", "level": "2", "up": f"{R}lombard"},
              {"r": f"{R}wa-p3", "lt": "Commentarius, wa-p3", "work": f"{R}wa", "level": "3", "up": R}]
RESOURCES.insert(0, {"r": f"i{R}l1"})   # an IRI mistyped in a text: the same short id as l1, and nothing else
WORKS = [{"w": f"{R}{w}", "t": t, "au": f"{R}{a}", "aut": at} for w, t, a, at in [
    ("wa", "Commentarius", "a1", "Author A"), ("wb", "Lectura", "a2", "Author B"),
    ("lombard", "Sententiae", "pl", "Peter Lombard")]] + [{"w": f"{R}bible", "t": "Biblia"}, {"w": f"{R}uncited", "t": "Neither cites nor is cited"}]

WORKS[0] |= {"born": "1225", "died": "1274"}
WORKS[1] |= {"born": "c. 1300"}   # not a year: no date
GROUPS = [{"g": f"{R}{g}", "t": t, "w": f"{R}{w}"} for g, t, w in [
    ("sententiae", "Sentences Commentaries", "wa"), ("scta", "SCTA", "wa"), ("scta", "SCTA", "lombard"), ("other", "Other", "uncited")]]
# distinctio is the category of the other two; an "x" type is on a resource nothing cites
TYPES = [{"t": f"{R}liber1", "title": "Book 1"}, {"t": f"{R}distinctio", "title": "Distinctio"}, {"t": f"{R}unused", "title": "Unused"},
         {"t": f"{R}liber1-distinctio1", "title": "Book 1 Distinctio 1", "parent": f"{R}liber1", "cat": f"{R}distinctio"}]
RESOURCE_TYPES = [{"r": f"{R}{r}", "t": f"{R}{t}"} for r, t in [
    ("lb1", "liber1"), ("wa-i1", "liber1-distinctio1"), ("wa-i1", "liber1"), ("wa-i1", "distinctio"), ("elsewhere", "unused")]]


@pytest.fixture
def index(tmp_path, monkeypatch):
    answers = {idx.Q_CITATIONS: CITATIONS, idx.Q_ELEMENT_MEMBERS: ELEMENT_MEMBERS,
               idx.Q_SOURCE_MEMBERS: SOURCE_MEMBERS, idx.Q_RESOURCES: RESOURCES, idx.Q_WORKS: WORKS,
               idx.Q_GROUPS: GROUPS, idx.Q_TYPES: TYPES, idx.Q_RESOURCE_TYPES: RESOURCE_TYPES}
    monkeypatch.setattr(idx, "rows", lambda q: iter(answers[q]))
    path = tmp_path / "citations.sqlite"
    summary = idx.build(path)
    monkeypatch.setattr(config, "CITATIONS_INDEX", str(path))
    return summary


@pytest.fixture
def client(index):
    return TestClient(app_module.app)


def test_build(index, tmp_path):
    assert index["citations"] == 6           # the duplicate row and the unknown element type are left out
    assert index["with_range"] == 4
    assert idx.info(tmp_path / "citations.sqlite")["citations"] == 6


def test_from_a_work_in_text_order(client):
    d = client.get(f"{P}/from/wa").json()
    assert d["total"] == 3
    assert [c["element"] for c in d["citations"]] == ["wa-q1", "wa-q2", "wa-r1"]  # wa-p1, then wa-p2 by id
    q = d["citations"][0]
    assert q["text"] == "veteris ac novae" and q["citation"] == "Sent. I, d. 1"
    assert q["citing"] == {"paragraph": "wa-p1", "title": "Commentarius, wa-p1", "work": "wa",
                           "work_title": "Commentarius", "author": "a1", "author_title": "Author A"}
    assert q["cited"]["segment"] == "l1@1-4" and q["cited"]["author_title"] == "Peter Lombard"
    assert d["citations"][2]["cited"]["segment"] is None   # a ref to the whole paragraph


def test_from_a_paragraph_and_filters(client):
    assert client.get(f"{P}/from/wa-p2").json()["total"] == 2
    assert client.get(f"{P}/from/wa?kind=ref").json()["total"] == 1
    assert [c["cited"]["id"] for c in client.get(f"{P}/from/wa?cited_within=bible").json()["citations"]] \
        == ["Icor13_13"]


def test_from_grouped_by_cited_work(client):
    d = client.get(f"{P}/from/wa?group=work").json()
    assert d["groups"] == [{"id": "lombard", "title": "Sententiae", "count": 2},
                           {"id": "bible", "title": "Biblia", "count": 1}]


def test_from_rejects_a_range(client):
    assert client.get(f"{P}/from/wa-p1@1-3").status_code == 400


def test_to_a_paragraph_a_range_and_a_work(client):
    assert client.get(f"{P}/to/l1").json()["total"] == 3
    d = client.get(f"{P}/to/l1@2-5").json()   # overlaps 1-4 and 3-12, not 10-20
    assert {c["element"] for c in d["citations"]} == {"wa-q1", "wb-q2"}
    assert d["start"] == 2 and d["end"] == 5 and d["match"] == "overlap"
    w = client.get(f"{P}/to/l1@1-12?match=within").json()   # 1-4 and 3-12 lie inside; 10-20 doesn't
    assert {c["element"] for c in w["citations"]} == {"wa-q1", "wb-q2"}
    assert client.get(f"{P}/to/l2@1-1").json()["total"] == 1   # the whole-paragraph ref is left out
    assert client.get(f"{P}/to/lombard").json()["total"] == 5
    assert client.get(f"{P}/to/lombard?citing_within=wb").json()["total"] == 3


def test_to_grouped_by_citing_work(client):
    d = client.get(f"{P}/to/lb1?group=work").json()
    assert d["groups"] == [{"id": "wb", "title": "Lectura", "count": 3},
                           {"id": "wa", "title": "Commentarius", "count": 2}]


def test_paging_and_csv(client):
    d = client.get(f"{P}/to/lombard?limit=2").json()
    assert len(d["citations"]) == 2 and d["next"].endswith("/to/lombard?limit=2&offset=2")
    r = client.get(f"{P}/to/l1?format=csv")
    assert r.headers["content-type"].startswith("text/csv") and r.headers["x-total-count"] == "3"
    lines = r.text.strip().split("\n")
    assert lines[0].startswith("element,kind,text,citation") and len(lines) == 4


def test_resource_parameter_is_an_alternative(client):
    r = client.get(f"{P}/to", params={"resource": f"{R}l1"})
    assert r.json()["total"] == 3 and r.headers["content-location"].endswith("/to/l1")


def test_unknown_resource_is_empty_and_bad_range_400(client):
    assert client.get(f"{P}/to/nothing").json()["total"] == 0
    assert client.get(f"{P}/to/l1@5-2").status_code == 400


def test_no_index_is_503(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CITATIONS_INDEX", str(tmp_path / "none.sqlite"))
    assert TestClient(app_module.app).get(f"{P}/to/l1").status_code == 503


def test_mcp_find_citations(index):
    from scta_api import mcp_services
    out = mcp_services.find_citations("l1@2-5")
    assert "2 citations of l1@2-5" in out and "[wa-q1]" in out and "Author A" in out
    out = mcp_services.find_citations("wa", direction="from", group="work")
    assert "lombard" in out and "— 2" in out
    assert "No citations" in mcp_services.find_citations("nothing")


def test_mcp_find_citations_says_what_it_leaves_out(index):
    from scta_api.mcp_services import find_citations
    assert "citing works: 2" in find_citations("l1") and "find_text_reuse with id='l1'" in find_citations("l1")
    assert "with these words as text" in find_citations("l1@2-5")
    assert "one paragraph at a time" in find_citations("lombard", group="work")
    assert "find_text_reuse with id='wa-p1'" in find_citations("wa-p1", direction="from")
    assert "find_text_reuse" not in find_citations("lombard", offset=2, limit=1)  # only on the first page


def _export(client):
    r = client.get(f"{P}/export")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in r.text.splitlines()]


def test_export_has_everything_and_says_how_much(client):
    head, *records = _export(client)
    assert head["record"] == "index" and head["built"]
    for kind in ("group", "expression_type", "work", "resource", "citation"):
        assert head[f"{kind}s"] == sum(r["record"] == kind for r in records)
    assert head["citations"] == 6
    assert {r["id"] for r in records if r["record"] == "work"} == {"wa", "wb", "lombard", "bible"}  # not "uncited"
    q = next(r for r in records if r.get("element") == "wa-q1")
    assert q == {"record": "citation", "element": "wa-q1", "kind": "quote", "text": "veteris ac novae",
                 "citation": "Sent. I, d. 1", "citing": "wa-p1", "cited": "l1", "start": 1, "end": 4}


def test_export_gives_null_for_a_paragraph_without_an_id(index, client):
    db = sqlite3.connect(config.CITATIONS_INDEX)
    db.execute("UPDATE citation SET paragraph = '' WHERE element = 'wa-r1'")
    db.commit()
    db.close()
    assert next(r for r in _export(client) if r.get("element") == "wa-r1")["citing"] is None


def test_export_leads_from_a_paragraph_up_to_its_work(client):
    res = {r["id"]: r for r in _export(client) if r["record"] == "resource"}
    assert res["lb1"] == {"record": "resource", "id": "lb1", "title": "Sententiae, Liber 1", "label": "Liber 1",
                          "type": "structureCollection", "level": 2, "order": 1, "parent": "lombard", "work": "lombard",
                          "expression_types": ["liber1"]}
    assert res["l2"]["parent"] == "lb1"
    assert res["l1"]["title"] == "Sententiae, Liber 1, l1" and res["l1"]["parent"] == "lb1"
    assert "" not in res and res["wa-p3"]["parent"] == "wa"
    path, cur = [], "wa-p2"
    while cur:
        path.append(cur)
        cur = res[cur]["parent"]
    assert path == ["wa-p2", "wa-i1", "wa"]   # stops at the work, not at its work group


def test_export_says_what_works_can_be_compared_by(client):
    records = _export(client)
    works = {r["id"]: r for r in records if r["record"] == "work"}
    assert works["wa"] == {"record": "work", "id": "wa", "title": "Commentarius", "author": "a1", "author_title": "Author A",
                           "author_born": 1225, "author_died": 1274, "groups": ["scta", "sententiae"]}
    assert works["wb"]["author_born"] is None and works["wb"]["groups"] == []
    assert [r["id"] for r in records if r["record"] == "group"] == ["scta", "sententiae"]   # not "other": nothing in it cites
    assert [r for r in records if r["record"] == "expression_type"] == [
        {"record": "expression_type", "id": "liber1", "title": "Book 1", "parent": None},
        {"record": "expression_type", "id": "liber1-distinctio1", "title": "Book 1 Distinctio 1", "parent": "liber1"}]
    res = {r["id"]: r for r in records if r["record"] == "resource"}
    assert res["wa-i1"]["expression_types"] == ["liber1", "liber1-distinctio1"]   # not the category
    assert res["l1"]["expression_types"] == []


def test_export_without_an_index_is_503(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CITATIONS_INDEX", str(tmp_path / "none.sqlite"))
    assert TestClient(app_module.app).get(f"{P}/export").status_code == 503
