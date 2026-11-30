"""The corpus API's /texts: profile and formats, on a local fixture (no SPARQL: the resolution is built by hand)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module
from scta_api.routers import corpus as corpus_router
from scta_api import text
from scta_api.resolve import Resolution, Unit

FIX = Path(__file__).parent / "fixtures" / "item.xml"


def res(fragment=None, structure_type="structureItem"):
    r = Resolution("item1", "expression", structure_type, "item1/critical/transcription", "work1")
    r.units.append(Unit("https://github.com/scta-texts/work1/raw/master/item1/item1.xml", FIX, fragment,
                        "item1", "item1/critical/transcription"))
    return r


def test_plain_profile_keeps_punctuation_and_trims():
    units = text.units(res(), text.TextOptions()).units
    assert [u.id for u in units] == ["p1", "p2", "tmp:item1:2"]
    assert units[0].text == "Quaero utrum Deus sit, et sic patet."
    assert units[1].text.endswith('"Ego sum qui sum".')  # quote marked, no inner spaces, bibl dropped
    assert units[2].tmp_id


def test_strip_and_exclude_quotes():
    u = text.units(res(), text.TextOptions(quotes=False, punctuation=False)).units[1]
    assert u.text == "Dico quod bonum"


def test_nested_p_is_not_its_own_unit(tmp_path):
    f = tmp_path / "n.xml"
    f.write_text('<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><body><div>'
                 '<p xml:id="a">Outer <note><p xml:id="b">in a note</p></note> text</p>'
                 '<p xml:id="c">Next</p></div></body></text></TEI>')
    r = Resolution("x", "expression", "structureItem", "x/critical/transcription", "w")
    r.units.append(Unit("doc", f, None, "x", "x/critical/transcription"))
    assert [(u.id, u.text) for u in text.units(r, text.TextOptions()).units] == [("a", "Outer text"), ("c", "Next")]


def test_fragment_paragraph_and_division():
    assert [u.id for u in text.units(res("p2", "structureBlock"), text.TextOptions()).units] == ["p2"]
    assert [u.id for u in text.units(res("d2", "structureDivision"), text.TextOptions()).units] == ["tmp:item1:0"]


def test_ampersand_and_pilcrow():
    assert text.clean("¶ a & b , c", text.TextOptions()) == "¶ a et b, c"  # keep: all punctuation, ¶ too


def test_strip_leaves_only_words():
    strip = text.TextOptions(punctuation=False)
    assert text.clean('¶ "Dixit," § 3 & §4 etc.', strip) == "Dixit § 3 et § 4 etc"
    assert text.clean("æternitas, ęquus; cœli", strip) == "æternitas ęquus cœli"  # letters beyond ASCII stay
    assert text.clean("attritione/attractionem", text.TextOptions(punctuation=False)) == "attritione attractionem"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(corpus_router, "resolve", lambda the_id: res())
    return TestClient(app_module.app)


def test_formats(client):
    j = client.get("/api/corpus/v1/texts/item1").json()
    assert j["units"][2] == {"id": "tmp:item1:2", "item": "item1", "transcription": "item1/critical/transcription",
                             "text": "Sine id.", "temporaryId": True}
    csv_ = client.get("/api/corpus/v1/texts/item1?format=csv").text.splitlines()
    assert csv_[0] == "id,toplevel,item,transcription,text"
    # <choice><corr>malum</corr><orig>malus</orig></choice> contributes nothing: orig is always dropped and
    # corr outside a <lem> is too (the inherited eXist rules; an open question in docs/api-design.md)
    assert csv_[2].endswith('"Dico quod bonum ""Ego sum qui sum""."')
    assert client.get("/api/corpus/v1/texts/item1", headers={"Accept": "text/plain"}).text.splitlines()[0] == units_txt0()
    assert client.get("/api/corpus/v1/texts/item1?format=xml").text.startswith("<?xml")
    assert client.get("/api/corpus/v1/texts/item1?format=pdf").status_code == 400


def units_txt0():
    return "Quaero utrum Deus sit, et sic patet."


def test_query_form(client):
    path = client.get("/api/corpus/v1/texts/item1?format=csv")
    for value in ("item1", "http://scta.info/resource/item1", "https://scta.info/resource/item1/"):
        r = client.get("/api/corpus/v1/texts", params={"resource": value, "format": "csv"})
        assert r.status_code == 200 and r.text == path.text
        assert r.headers["content-location"] == "http://testserver/api/corpus/v1/texts/item1?format=csv"
        assert r.headers["link"] == '<http://testserver/api/corpus/v1/texts/item1?format=csv>; rel="canonical"'
    assert "content-location" not in path.headers
    assert client.get("/api/corpus/v1/texts/item1?resource=item1").status_code == 400  # both
    assert client.get("/api/corpus/v1/texts").status_code == 422  # neither: a missing required parameter
    assert client.get("/api/corpus/v1/texts?resource=").status_code == 400
    assert client.get("/api/corpus/v1/texts?resource=http://www.wikidata.org/entity/Q1").status_code == 404
