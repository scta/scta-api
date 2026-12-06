"""The search prototype (search.py, search_index.py): normalization, query parsing, word ranges, filters,
facets, on a small index built by hand (no SPARQL)."""

import sqlite3

import pytest

from scta_api import search as s
from scta_api.search_index import SCHEMA, INDEXES, normalize


def test_normalize_one_word_to_one_word():
    assert normalize("Vel") == "uel" and normalize("caelum") == "celum" and normalize("cælum") == "celum"
    assert normalize("ęquus") == "equus" and normalize("Iesus") == normalize("Jesus") == "iesus"
    assert normalize("§") == "§"


def test_parse_normalizes_words_not_operators():
    q = s.parse('Vel NOT "Potentia Absoluta" NEAR(caelum terra, 5) potent*')
    assert q.fts == 'uel NOT "potentia absoluta" NEAR ( celum terra , 5 ) potent*'
    # terms after NOT aren't highlighted
    assert q.terms == [(["uel"], False), (["celum"], False), (["terra"], False), (["potent"], True)]
    with pytest.raises(s.QueryError):
        s.parse("AND OR")


def test_parse_caret_marks_terms_that_come_first():
    q = s.parse('^Omnis anima ^"huius edicti"')
    assert q.fts == '^ omnis anima ^ "huius edicti"' and q.first == {0, 2}
    words = "omnis anima omnis".split()
    assert s.ranges(words, [(["omnis"], False)], q.first & {0}) == [(1, 1)]
    assert s.ranges(words, [(["omnis"], False)]) == [(1, 1), (3, 3)]


def test_parse_phrase_prefix():
    q = s.parse('^"Cum ade"*')
    assert q.fts == '^ "cum ade"*' and q.terms == [(["cum", "ade"], True)]
    assert s.ranges("Cum adeo scripta".split(), q.terms, q.first) == [(1, 2)]


def test_ranges_are_one_based_and_inclusive():
    words = "Deus de potentia absoluta potuit sed de potentia ordinata non".split()
    assert s.ranges(words, [(["potentia", "absoluta"], False)]) == [(3, 4)]
    assert s.ranges(words, [(["potent"], True)]) == [(3, 3), (8, 8)]  # not "potuit"
    assert s.ranges(words, [(["deus"], False)]) == [(1, 1)]


@pytest.fixture
def db():
    db = sqlite3.connect(":memory:")
    db.executescript(SCHEMA)
    terms = [(1, "work", "w1", "Work One", 1, None), (2, "work", "w2", "Work Two", 1, None),
             (3, "structure", "w1-l1", "Liber 1", 2, None), (4, "structure", "w1-l2", "Liber 2", 2, None),
             (5, "structure", "w1-q1", "Quaestio 1", 3, None), (6, "author", "a1", "Author One", None, None),
             (7, "author", "a2", "Author Two", None, None), (8, "workGroup", "scta", "SCTA", None, None),
             (9, "expressionType", "liber1-distinctio17", "Book 1 Distinctio 17", None, None),
             (10, "expressionType", "liber1", "Book 1", None, None), (11, "structure", "w2-q1", "Q", 2, None),
             (12, "question", "w1-q1", "Utrum caritas augeatur", 3, 1), (13, "incipit", "w2-q1", "Deus caritas est", 2, 2)]
    db.executemany("INSERT INTO term VALUES (?, ?, ?, ?, ?, ?)", terms)
    db.executemany("INSERT INTO work_author VALUES (?, ?)", [(1, 6), (2, 7)])
    paras = [(1, "p1", 1, 5, 1, "Caritas augetur per additionem", 1),
             (2, "p2", 1, 5, 2, "Utrum caritas sit aliquid creatum in anima", 1),
             (3, "p3", 1, 4, 3, "Vel caritas vel fides", 1),
             (4, "p4", 2, 11, 1, "Deus caritas est", 0)]
    for rowid, pid, work, item, ord_, words, stable in paras:
        db.execute("INSERT INTO para VALUES (?, ?, ?, ?, ?, ?, ?)", (rowid, pid, work, item, ord_, words, stable))
        db.execute("INSERT INTO fts (rowid, norm) VALUES (?, ?)", (rowid, " ".join(normalize(w) for w in words.split())))
    members = {1: [1, 3, 5, 6, 8, 9, 10, 12], 2: [1, 3, 5, 6, 8, 9, 10, 12], 3: [1, 4, 6, 8], 4: [2, 11, 7, 8, 13]}
    db.executemany("INSERT INTO member VALUES (?, ?)", [(k, p) for p, ks in members.items() for k in ks])
    db.execute("INSERT INTO qfts (rowid, norm) VALUES (12, 'utrum caritas augeatur')")
    db.execute("INSERT INTO incipit VALUES (13, 'Digest, Liber 2, 14, 1', 'De iudiciis\nDe pactis.')")
    db.execute("INSERT INTO ifts (rowid, incipit, title) VALUES (13, 'deus caritas est', 'de iudiciis de pactis.')")
    db.executescript(INDEXES)
    return db


def test_search_hits_snippets_and_ids(db):
    r = s.search(db, "caritas", context=2)
    assert r["total"] == 4
    p2 = next(x for x in r["results"] if x["id"] == "p2")
    assert p2["hits"] == [{"id": "p2@2-2", "range": "2-2", "before": "Utrum", "hit": "caritas", "after": "sit aliquid"}]
    assert p2["work"] == {"id": "w1", "title": "Work One"} and p2["author"] == [{"id": "a1", "title": "Author One"}]
    assert next(x for x in r["results"] if x["id"] == "p4")["stable"] is False


def test_normalized_matching(db):
    assert [x["id"] for x in s.search(db, "uel")["results"]] == ["p3"]
    assert s.search(db, "uel")["results"][0]["hitCount"] == 2


def test_filters_and_facets(db):
    r = s.search(db, "caritas", {"expressionType": ["liber1"]}, facets=("work", "author"))
    assert {x["id"] for x in r["results"]} == {"p1", "p2"}
    assert r["facets"]["work"] == {"count": 1, "values": [{"id": "w1", "title": "Work One", "count": 2}]}
    r = s.search(db, "caritas", {"author": ["a1", "a2"], "within": ["w1"]}, facets=("within",))
    assert r["total"] == 3
    assert {(f["id"], f["count"]) for f in r["facets"]["within"]["values"]} == {("w1-l1", 2), ("w1-l2", 1)}
    assert r["query"]["titles"] == {"a1": "Author One", "a2": "Author Two", "w1": "Work One"}
    with pytest.raises(s.QueryError):
        s.search(db, "caritas", {"within": ["nope"]})


def test_facet_lists_full_or_cut(db):
    r = s.search(db, "caritas", {"within": ["w1"]}, facets=("author", "within"), facet_limit=1)
    assert r["facets"]["author"]["count"] == 1 and len(r["facets"]["author"]["values"]) == 1  # authors: in full
    assert r["facets"]["within"]["count"] == 2 and len(r["facets"]["within"]["values"]) == 1   # parts: cut
    r = s.search(db, "caritas", {"within": ["w1"]}, facets=("within",), facet_limit=0)
    assert len(r["facets"]["within"]["values"]) == 2


def test_question_facet_with_title_filter(db):
    r = s.search(db, "caritas", facets=("question",))
    assert r["facets"]["question"] == {"count": 1, "values": [
        {"id": "w1-q1", "title": "Utrum caritas augeatur", "count": 2, "work": "Work One"}]}
    r = s.search(db, "caritas", facets=("question",), question_filter="utrum fides")
    assert r["facets"]["question"]["values"] == [] and r["facets"]["question"]["matching"] == 0
    # choosing a question: the within filter, with the question's id
    assert s.search(db, "caritas", {"within": ["w1-q1"]})["total"] == 2


def test_search_question_titles(db):
    r = s.search(db, "augeatur", target="questions", facets=("work", "question"))
    assert r["total"] == 1 and r["query"]["target"] == "questions"
    assert r["results"][0] == {"id": "w1-q1", "title": "Utrum caritas augeatur", "work": {"id": "w1", "title": "Work One"},
                               "author": [{"id": "a1", "title": "Author One"}], "paragraphs": 2, "titleHits": ["3-3"]}
    assert r["facets"] == {"work": {"count": 1, "values": [{"id": "w1", "title": "Work One", "count": 2}]}}
    assert s.search(db, "augeatur", {"author": ["a2"]}, target="questions")["total"] == 0  # filters: its paragraphs'
    assert s.search(db, "fides", target="questions")["total"] == 0


def test_search_incipits(db):
    r = s.search(db, "caritas", target="incipits")
    assert r["total"] == 1 and r["query"]["target"] == "incipits"
    assert r["results"][0] == {
        "id": "w2-q1", "incipit": "Deus caritas est", "longTitle": "Digest, Liber 2, 14, 1",
        "titles": [{"title": "De iudiciis", "hits": []}, {"title": "De pactis.", "hits": []}],
        "work": {"id": "w2", "title": "Work Two"}, "author": [{"id": "a2", "title": "Author Two"}], "paragraphs": 1,
        "incipitHits": ["2-2"]}
    # title alone, with a prefix; the word ranges ignore punctuation
    r = s.search(db, "", target="incipits", title="de pact*")
    assert r["total"] == 1 and r["results"][0]["titles"][1]["hits"] == ["1-1", "2-2"] and r["results"][0]["incipitHits"] == []
    assert s.search(db, "caritas", target="incipits", title="de fide")["total"] == 0
    # ^: only at the start of the incipit
    assert s.search(db, "^caritas", target="incipits")["total"] == 0
    assert s.search(db, '^"deus caritas"', target="incipits")["results"][0]["incipitHits"] == ["1-2"]
    assert s.search(db, '^"deus car"*', target="incipits")["results"][0]["incipitHits"] == ["1-2"]
    # filters: its paragraphs'
    assert s.search(db, "caritas", {"author": ["a1"]}, target="incipits")["total"] == 0
    # the title isn't searched as the incipit, nor the incipit as a title
    assert s.search(db, "pactis", target="incipits")["total"] == 0
    assert s.search(db, "", target="incipits", title="deus")["total"] == 0
    with pytest.raises(s.QueryError):
        s.search(db, "", target="incipits")
    assert s.search(db, "^d*", target="incipits", sort="alphabetical")["total"] == 1
    with pytest.raises(s.QueryError):
        s.search(db, "caritas", sort="alphabetical")
    with pytest.raises(s.QueryError):
        s.search(db, "caritas", title="de pactis")


def test_within_a_paragraph(db):
    r = s.search(db, "caritas", {"within": ["p2"]})
    assert [x["id"] for x in r["results"]] == ["p2"]
    assert [x["id"] for x in s.search(db, "caritas", {"within": ["p2", "w2"]})["results"]] in (["p2", "p4"], ["p4", "p2"])
    assert s.search(db, "caritas", {"within": ["p2"]}, sort="text")["total"] == 1


def test_sort_text_only_within_one_work(db):
    r = s.search(db, "caritas", {"within": ["w1"]}, sort="text")
    assert [x["id"] for x in r["results"]] == ["p1", "p2", "p3"]
    with pytest.raises(s.QueryError):
        s.search(db, "caritas", sort="text")


def test_route(db, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from scta_api import app as app_module
    from scta_api import config
    path = tmp_path / "search.sqlite"
    db.execute(f"VACUUM INTO '{path}'")
    c = TestClient(app_module.app)
    monkeypatch.setattr(config, "SEARCH_INDEX", None)
    assert c.get("/api/corpus/v1/search?q=caritas").status_code == 503
    monkeypatch.setattr(config, "SEARCH_INDEX", str(path))
    r = c.get("/api/corpus/v1/search", params={"q": "caritas", "within": "w1", "facets": "within,author",
                                               "sort": "text", "context": 1})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["total"] == 3 and j["results"][0]["hits"][0] == {"id": "p1@1-1", "range": "1-1", "before": "",
                                                               "hit": "Caritas", "after": "augetur"}
    assert set(j["facets"]) == {"within", "author"}
    assert c.get("/api/corpus/v1/search", params={"q": "caritas", "within": "nope"}).status_code == 400
    assert c.get("/api/corpus/v1/search", params={"q": "caritas", "sort": "text"}).status_code == 400
    r = c.get("/api/corpus/v1/search", params={"target": "incipits", "title": "de pactis", "within": "w2"})
    assert r.status_code == 200 and r.json()["results"][0]["id"] == "w2-q1", r.text
    assert c.get("/api/corpus/v1/search", params={"target": "incipits"}).status_code == 400
    assert c.get("/api/corpus/v1/search").status_code == 400
    assert "/api/corpus/v1/search" in c.get("/api/corpus/v1/openapi.json").json()["paths"]
