"""/api/corpus/v1/locate: recorded passages found again in a corrected text, or in another witness."""

import pytest
from fastapi.testclient import TestClient

from scta_api import app as app_module
from scta_api import locate
from scta_api.locate import Passage, across, align
from scta_api.resolve import NotFound, Resolution, Unit

CRITICAL = {
    "p1": "Quantum ad primum, sciendum est quod fides est habitus infusus et non acquisitus, et hoc patet.",
    "p2": "Ad secundum dico quod Deus potest hoc facere de potentia absoluta, et non aliter.",
}
REIMS = {  # against the critical text: adds `igitur`, reads `actus` for `habitus`, omits `infusus et`
    "p1": "Quantum ad primum igitur sciendum est quod fides est actus non adquisitus et hoc patet",
    "p2": "Ad secundum dico quod Deus potest hoc facere de potencia absoluta et non aliter",
}


@pytest.fixture
def texts(tmp_path, monkeypatch):
    """Two witnesses of item1; `texts.write(witness, paragraphs)` corrects one."""
    def write(witness, paragraphs):
        ps = "".join(f'<p xml:id="{i}">{t}</p>' for i, t in paragraphs.items())
        (tmp_path / f"{witness}.xml").write_text(
            f'<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><body><div xml:id="item1">{ps}</div></body></text></TEI>')
        locate.text._parsed.cache_clear()

    def resolve(the_id):
        head, *rest = the_id.split("/")
        witness = rest[0] if rest else "critical"
        f = tmp_path / f"{witness}.xml"
        if head == "work1":
            return Resolution(the_id, "expression", "structureCollection", "", "work1")
        if not f.exists() or (head != "item1" and f'"{head}"' not in f.read_text()):
            raise NotFound(the_id)
        t = f"{head}/{witness}/transcription"
        st = "structureItem" if head == "item1" else "structureBlock"
        r = Resolution(the_id, "transcription", st, t, "work1")
        r.units.append(Unit("doc", f, None if head == "item1" else head, "item1", t))
        return r

    monkeypatch.setattr(locate, "resolve", resolve)
    write("critical", CRITICAL)
    write("reims", REIMS)
    return write


def find(shown, source, *a, **k):
    p = locate.Shown(shown).locate(Passage(source, *a, **k))
    return (p.status, p.after) if p.status == "omitted" else (p.status, p.start, p.end) if p.start else (p.status,)


C, R = "p1/critical/transcription", "p1/reims/transcription"


# --- the same transcription ---

def test_unchanged_text(texts):
    assert find(C, C, 8, 10, "est habitus infusus") == ("same", 8, 10)
    assert find(C, C, 8, 10) == ("same", 8, 10)               # only a range: nothing to check it by
    assert find(C, C, 8, 40) == ("lost",)                     # ... but it must fit


def test_words_added_before_it(texts):
    texts("critical", {"p1": "Item. " + CRITICAL["p1"], "p2": CRITICAL["p2"]})
    assert find(C, C, 8, 10, "est habitus infusus") == ("moved", 9, 11)


def test_a_repeated_word_is_told_apart_by_its_neighbours(texts):
    # `et` is words 11 and 14; a word lost at the start makes the old 14 the new 13
    assert find(C, C, 11, 11, "et", "infusus", "non") == ("same", 11, 11)
    texts("critical", {"p1": CRITICAL["p1"].replace("Quantum ", ""), "p2": ""})
    assert find(C, C, 14, 14, "et", prefix="infusus et non acquisitus", suffix="hoc patet") == ("moved", 13, 13)
    assert find(C, C, 14, 14, "et") == ("lost",)              # no neighbours recorded: no guess


def test_an_accidental_word_at_the_old_place_is_not_it(texts):
    texts("critical", {"p1": "a b c d et e f quod fides est habitus infusus et non acquisitus ergo sic", "p2": ""})
    assert find(C, C, 5, 5, "et", prefix="fides est habitus infusus", suffix="non acquisitus ergo") == ("moved", 13, 13)


def test_split_or_joined_words_are_the_same_words(texts):
    texts("critical", {"p1": CRITICAL["p1"].replace("infusus", "infu sus"), "p2": ""})
    assert find(C, C, 8, 10, "est habitus infusus") == ("moved", 8, 11)
    assert find(C, C, 12, 13, "non acquisitus") == ("moved", 13, 14)


def test_spelling_and_punctuation_do_not_count(texts):
    assert find(C, C, 6, 8, "Quod, FIDES est") == ("same", 6, 8)


def test_corrected_words(texts):
    texts("critical", {"p1": CRITICAL["p1"].replace("habitus", "actus"), "p2": ""})
    kw = dict(prefix="sciendum est quod fides est", suffix="infusus et non acquisitus et")
    assert find(C, C, 9, 9, "habitus", **kw) == ("different", 9, 9)
    assert find(C, C, 9, 9, "habitus") == ("lost",)           # not alike, and no neighbours to find the place by
    assert find(C, C, 9, 9, "actuus") == ("different", 9, 9)  # alike, at its place


def test_deleted_words(texts):
    texts("critical", {"p1": CRITICAL["p1"].replace("infusus ", ""), "p2": ""})
    assert find(C, C, 10, 10, "infusus", prefix="quod fides est habitus", suffix="et non acquisitus") == ("omitted", 9)


def test_at_the_edges_of_the_paragraph(texts):
    texts("critical", {"p1": CRITICAL["p1"].replace("Quantum", "Quoad"), "p2": ""})
    assert find(C, C, 1, 1, "Quantum", prefix="", suffix="ad primum sciendum") == ("different", 1, 1)


def test_a_split_paragraph(texts):
    texts("critical", {"p1": "Quantum ad primum,", "p3": CRITICAL["p1"][19:], "p2": CRITICAL["p2"]})
    place = locate.Shown("item1").locate(Passage(C, 8, 10, "est habitus infusus"))
    assert (place.status, place.paragraph, place.start, place.end) == ("moved", "p3", 5, 7)


# --- another witness ---

def test_the_same_words_in_another_witness(texts):
    assert find(R, C, 4, 5, "sciendum est") == ("same", 5, 6)
    assert find(C, R, 5, 6) == ("same", 4, 5)


def test_another_reading(texts):
    place = locate.Shown(R).locate(Passage("p1", 9, 9, "habitus"))  # the expression: its canonical text
    assert (place.status, place.start, place.text) == ("different", 10, "actus")


def test_omitted_in_another_witness(texts):
    texts("reims", {"p1": CRITICAL["p1"].replace("infusus ", ""), "p2": ""})
    assert find(R, C, 10, 10, "infusus") == ("omitted", 9)
    assert find(R, C, 9, 11, "habitus infusus et") == ("different", 9, 10)


def test_the_source_corrected_and_another_witness_shown(texts):
    texts("critical", {"p1": "Item. " + CRITICAL["p1"], "p2": ""})
    assert find(R, C, 4, 5, "sciendum est") == ("same", 5, 6)


def test_a_transposed_passage(texts):
    texts("reims", {"p1": "et hoc patet Quantum ad primum sciendum est quod fides est habitus infusus et non acquisitus",
                    "p2": ""})
    assert find(R, C, 14, 16, "et hoc patet") == ("same", 1, 3)


def test_a_witness_with_another_text_altogether(texts):
    texts("reims", {"p1": " ".join(f"verbum{n}" for n in range(60)), "p2": ""})
    texts("critical", {"p1": " ".join(f"aliud{n}" for n in range(60)), "p2": ""})
    assert find(R, C, 20, 22) == ("lost",)


def test_across_a_long_difference_goes_word_by_word():
    a = "unde dicit magister quattuor verba hic scripta ergo".split()
    b = "unde dixit magistri haec quatuor uerba scribta ibi etiam ergo".split()
    assert across(align(a, b), a, b, (3, 4)) == (4, 5)        # quattuor -> quatuor
    assert across(align(a, b), a, b, (5, 6)) == (6, 6)        # hic: nothing between uerba and scribta
    b = "unde dixit magistri haec quatuor uerba ibi etiam scribta ergo".split()
    assert across(align(a, b), a, b, (5, 6)) == (6, 8)        # hic: what stands between them


# --- the route ---

@pytest.fixture
def client(texts, monkeypatch):
    from scta_api.routers import corpus
    monkeypatch.setattr(corpus, "require_texts", lambda: None)
    return TestClient(app_module.app)


URL = "/api/corpus/v1/locate"


def test_a_whole_item_at_once(client):
    r = client.post(URL, json={"in": "http://scta.info/resource/item1/reims/transcription", "passages": [
        {"source": "http://scta.info/resource/p1/critical/transcription", "start": 9, "exact": "habitus"},
        {"source": "p2", "start": 5, "end": 6, "exact": "Deus potest"},
        {"source": "p9", "start": 1}]})
    assert r.status_code == 200
    assert r.json() == {"in": "item1/reims/transcription", "transcription": "item1/reims/transcription", "passages": [
        {"status": "different", "paragraph": "p1", "start": 10, "end": 10, "text": "actus"},
        {"status": "same", "paragraph": "p2", "start": 5, "end": 6, "text": "Deus potest"},
        {"status": "lost", "reason": "paragraph p9 is not in item1/reims/transcription"}]}


def test_one_lookup_per_witness(texts, monkeypatch):
    asked, real = [], locate.resolve
    monkeypatch.setattr(locate, "resolve", lambda i: asked.append(i) or real(i))
    shown = locate.Shown("item1/critical/transcription")
    for source in (C, R, "p2/critical/transcription", "p2/reims/transcription"):
        assert shown.locate(Passage(source, 1, 3)).status == "same"
    assert asked == ["item1/critical/transcription", "item1/reims/transcription"]


def test_bad_requests(client):
    def status(**body):
        return client.post(URL, json=body).status_code
    assert status(**{"in": "item9/no/transcription", "passages": []}) == 404
    assert status(**{"in": "work1", "passages": []}) == 400
    assert status(**{"in": "p1", "passages": [{"source": "p1"}]}) == 422
    assert status(**{"in": "p1", "passages": [{"source": "p1", "start": 5, "end": 3}]}) == 422
    assert status(**{"in": "p1", "passages": [{"source": "p1", "end": 3, "exact": "x"}]}) == 422
    assert status(**{"in": "p1", "passages": [{"source": "item1", "start": 1}]}) == 200
