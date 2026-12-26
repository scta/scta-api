"""/exist/apps/scta-app/document/{id}: eXist's constructor.xq. Print clients read the <body> it always has."""

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from scta_api import app as app_module, legacy, sparql

TEI = "http://www.tei-c.org/ns/1.0"
NS = {"t": TEI}


@pytest.fixture
def get(tmp_path, monkeypatch):
    targets = []
    for i in range(6):
        f = tmp_path / f"i{i}.xml"
        if i != 1:
            f.write_text(f'<TEI xmlns="{TEI}"><text><front><div/></front><body><div xml:id="i{i}">'
                         f'<p xml:id="p{i}">Verbum <q xml:id="q{i}">„é” &amp;</q></p> tail</div></body></text></TEI>', "utf-8")
        targets.append(legacy.Target(f, None, "w"))
    monkeypatch.setattr(sparql, "select", lambda q: [])

    def get(the_id, ts):
        monkeypatch.setattr(legacy, "_targets", lambda *_: ts)
        r = TestClient(app_module.app).get(f"/exist/apps/scta-app/document/{the_id}")
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/xml")
        return etree.fromstring(r.content)
    get.targets = targets
    return get


def test_item_and_collection(get):
    assert get("i0/critical/transcription", get.targets[:1]).xpath("t:text/t:body/t:div/@xml:id", namespaces=NS) == ["i0"]
    whole = get("w/critical/transcription", get.targets)  # i1 has no file
    assert whole.xpath("t:text/t:body/t:div/@xml:id", namespaces=NS) == ["i0", "i2", "i3", "i4", "i5"]


@pytest.mark.parametrize("the_id", ["p0", "q0"])
def test_a_fragment_is_wrapped_in_a_body(get, the_id):
    t = legacy.Target(get.targets[0].path, the_id, "w")
    body = get(f"{the_id}/critical/transcription", [t]).find("t:text/t:body", NS)
    assert [e.get("{http://www.w3.org/XML/1998/namespace}id") for e in body] == [the_id] and body[0].tail is None


def test_unknown_id_and_escaping(get):
    doc = get("a&b<c", [])
    assert len(doc.find("t:text/t:body", NS)) == 0 and doc.findtext(".//t:title", None, NS).endswith("/a&b<c")
