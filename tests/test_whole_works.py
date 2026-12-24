"""Whole works are answered one document at a time (docs/api-design.md, "Whole works"): the same bytes as when the whole
answer was built in memory, with only a document or two alive at once."""

import csv
import io
import json
import weakref

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from scta_api import app as app_module, extract, legacy, sparql, text, tree
from scta_api.resolve import Resolution, Unit
from scta_api.routers import corpus as corpus_router

N = 12
TEI = "http://www.tei-c.org/ns/1.0"


def tei(i):
    return (f'<?xml version="1.0"?><!-- before --><TEI xmlns="{TEI}" xmlns:x="http://x.org/"><text><body>'
            f'<div xml:id="i{i}"><p xml:id="p{i}" x:a="1">Verbum {i} &amp; <lb/>„é”</p><p>sine id</p></div>'
            f'</body></text></TEI>')


@pytest.fixture
def work(tmp_path, monkeypatch):
    """work1: N items, one of them with no file. `i0` is its first item."""
    units = []
    for i in range(N):
        f = tmp_path / f"i{i}.xml"
        if i != 5:
            f.write_text(tei(i), encoding="utf-8")
        units.append(Unit(f"doc{i}", f, None, f"i{i}", f"i{i}/critical/transcription"))

    def resolve(the_id):
        if the_id == "work1":
            return Resolution("work1", "expression", "structureCollection", "work1/critical/transcription", "work1", units)
        if the_id == "none":
            return Resolution("none", "expression", "structureCollection", "", "none", units[5:6])
        return Resolution(the_id, "expression", "structureItem", f"{the_id}/critical/transcription", "work1",
                          units[int(the_id[1:]):][:1])

    monkeypatch.setattr(corpus_router, "resolve", resolve)
    text.PARSED.clear()
    return resolve


@pytest.fixture
def client(work):
    return TestClient(app_module.app)


def files(work):
    return [u.path for u in work("work1").units if u.path.is_file()]


def test_tree(client, work):
    r = client.get("/api/corpus/v1/views/tree/work1")
    nodes = [tree.element(etree.parse(str(f)).find(f".//{{{TEI}}}div")) for f in files(work)]
    assert r.text == json.dumps(nodes, ensure_ascii=False, separators=(",", ":"))
    assert r.headers["content-type"] == "application/json"
    assert "content-length" not in r.headers  # sent as it is made


def test_an_item_is_still_sent_whole(client):
    for path in ("views/tree/i0", "texts/i0", "texts/i0?format=csv", "texts/i0?format=txt", "texts/i0?format=xml"):
        r = client.get(f"/api/corpus/v1/{path}", headers={"accept-encoding": "identity"})
        assert r.status_code == 200 and int(r.headers["content-length"]) == len(r.content)


def test_nothing_found_is_a_404(client):
    assert client.get("/api/corpus/v1/views/tree/none").status_code == 404


def test_texts_json_csv_txt(client, work):
    result = text.units(work("work1"), text.TextOptions())
    assert len(result.units) == 2 * (N - 1) and result.missing == ["doc5"]
    r = client.get("/api/corpus/v1/texts/work1")
    assert r.text == json.dumps({
        "id": "work1", "type": "expression", "structureType": "structureCollection", "toplevel": "work1",
        "transcription": "work1/critical/transcription", "profile": "plain",
        "options": {"quotes": "include", "punctuation": "keep"},
        "units": [{"id": u.id, "item": u.item, "transcription": u.transcription, "text": u.text,
                   **({"temporaryId": True} if u.tmp_id else {})} for u in result.units],
        "missing": ["doc5"]}, ensure_ascii=False, separators=(",", ":"))
    rows = list(csv.reader(io.StringIO(client.get("/api/corpus/v1/texts/work1?format=csv").text)))
    assert rows[0][0] == "id" and [row[4] for row in rows[1:]] == [u.text for u in result.units]
    r = client.get("/api/corpus/v1/texts/work1?format=txt")
    assert r.text == "".join(u.text + "\n" for u in result.units)
    assert r.headers["content-type"] == "text/plain; charset=utf-8"
    assert client.get("/api/corpus/v1/texts/work1?profile=no").status_code == 400


def test_texts_xml_is_one_corpus(client, work):
    corpus = etree.Element(f"{{{TEI}}}teiCorpus", nsmap={None: TEI})
    for f in files(work):
        corpus.append(extract.parse(f).getroot())
    whole = etree.tostring(corpus, encoding="utf-8", xml_declaration=True)
    assert client.get("/api/corpus/v1/texts/work1?format=xml").content == whole
    empty = etree.Element(f"{{{TEI}}}teiCorpus", nsmap={None: TEI})
    assert b"".join(text.xml(work("none"))) == etree.tostring(empty, encoding="utf-8", xml_declaration=True)


@pytest.mark.parametrize("n", [0, 1, 2, 7])
def test_legacy_tree(work, monkeypatch, n):
    targets = [legacy.Target(f, None, "work1") for f in files(work)[:n]]
    monkeypatch.setattr(sparql, "select", lambda q: [])
    monkeypatch.setattr(legacy, "_targets", lambda the_id, rows: targets)
    trees = [[tree.element(extract.parse(t.path).find(f".//{{{TEI}}}div"), exist_quirks=True)] for t in targets]
    r = TestClient(app_module.app).get("/exist/apps/scta-app/tei-to-json.xq?transcriptionid=x")
    assert r.text == tree.dumps(trees[0] if n == 1 else trees)
    assert r.headers["content-type"] == "application/json;charset=utf-8"


@pytest.mark.parametrize("path", ["/api/corpus/v1/views/tree/work1", "/api/corpus/v1/texts/work1",
                                  "/api/corpus/v1/texts/work1?format=xml", "legacy"])
def test_documents_are_released(client, work, monkeypatch, path):
    """However long the work, no more than two parsed documents are alive when another is read."""
    alive, most = weakref.WeakSet(), 0

    class Doc:  # lxml's trees can't be weakly referenced: a stand-in that owns one
        def __init__(self, doc):
            self.doc = doc

        def __getattr__(self, name):
            return getattr(self.doc, name)

    real = etree.parse

    def parse(p):
        nonlocal most
        d = Doc(real(str(p)))
        alive.add(d)
        most = max(most, len(alive))
        return d

    monkeypatch.setattr(tree, "parse", parse)
    monkeypatch.setattr(text, "parse", parse)
    if path == "legacy":
        targets = [legacy.Target(f, None, "work1") for f in files(work)]
        assert len(list(legacy.tree_nodes(targets))) == N - 1
    else:
        assert client.get(path).status_code == 200
    assert 1 <= most <= 2
    assert text.PARSED.size == 0  # a work's documents aren't cached


def test_parsed_cache_is_limited_by_size(tmp_path):
    fs = []
    for i in range(4):
        fs.append(tmp_path / f"{i}.xml")
        fs[i].write_text(tei(i), encoding="utf-8")
    size = fs[0].stat().st_size
    cache = text.ParsedCache(max_bytes=2 * size + 20)
    a = cache.get(fs[0])
    assert cache.get(fs[0]) is a
    cache.get(fs[1])
    cache.get(fs[0])  # used again: file 1 is now the oldest
    cache.get(fs[2])
    assert cache.get(fs[0]) is a and cache.size == 2 * size
    fs[0].write_text(tei(77), encoding="utf-8")  # changed on disk: read again, and counted once
    assert cache.get(fs[0]) is not a and cache.size == fs[0].stat().st_size + size
    small = text.ParsedCache(max_bytes=10)
    small.get(fs[0])
    assert small.size == 0
