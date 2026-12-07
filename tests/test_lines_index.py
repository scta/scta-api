"""The line index (lines_index.py): PAGE geometry joined with a witness's TEI by (surface, lb n)."""

import json
import sqlite3
import subprocess

import pytest

from scta_api import config, lines_build, lines_index, resolve
from scta_api.lines_index import Canvas, CodexInfo, Witness

PAGE = """<?xml version="1.0" encoding="UTF-8"?>
<PcGts xmlns="http://schema.primaresearch.org/PAGE/gts/pagecontent/2013-07-15">
  <Page imageFilename="{page}.jpg" imageWidth="1000" imageHeight="2000">
    <TextRegion id="r1" custom="structure {{type:image;}}"><Coords points="0,0 10,0 10,10 0,10"/>
      <TextLine id="i1"><Coords points="0,0 5,0 5,5 0,5"/></TextLine>
    </TextRegion>
    <TextRegion id="r2"><Coords points="100,100 500,100 500,900 100,900"/>
{lines}
    </TextRegion>
  </Page>
</PcGts>"""


def page(n_lines: int, name: str) -> str:
    lines = "\n".join(f'      <TextLine id="id-l{i}"><Coords points="110,{100 * i} 490,{100 * i} 490,{100 * i + 40} '
                      f'110,{100 * i + 40}"/></TextLine>' for i in range(1, n_lines + 1))
    return PAGE.format(page=name, lines=lines)


TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <text>
    <front><div xml:id="starts-on"><pb ed="#A" n="1-r"/><cb ed="#A" n="a"/></div></front>
    <body>
      <div xml:id="it1">
        <head>Quaestio 1</head>
        <p xml:id="p1"><lb ed="#A" n="3"/>Utrum <choice><orig>inquantum</orig><reg>in quantum</reg></choice> deus
          <lb ed="#A" n="4"/><choice><abbr>dns</abbr><expan>dominus</expan></choice> sit <quote>bo<lb ed="#A" n="5" break="no"/>nus</quote> et
          <choice><sic>verum</sic><corr>verus</corr></choice><note>nota <lb n="99"/>bene</note> &amp; sic</p>
        <p xml:id="p2">Primo<pb ed="#A" n="1-v"/>tamen<cb ed="#A" n="b"/><lb ed="#A" n="1"/>secundo
          <lb ed="#A" n="2"/>tertio <lb ed="#A" n="2"/>bis
          <lb ed="#A" n="7" type="fixed=2-r"/>alibi <lb ed="#A" n="12ra"/>vetus</p>
      </div>
    </body>
  </text>
</TEI>"""


@pytest.fixture(autouse=True)
def no_graph_codices(monkeypatch):
    """The build also indexes the graph's codices without coordinates: none here, unless a test says so."""
    monkeypatch.setattr(lines_index, "graph_codices", lambda: [])


@pytest.fixture
def setup(tmp_path, monkeypatch):
    texts = tmp_path / "texts"
    (texts / "repo" / "it1").mkdir(parents=True)
    (texts / "repo" / "it1" / "cod-x_it1.xml").write_text(TEI)
    coords = tmp_path / "coords" / "scta-coordinates" / "cod-x"
    coords.mkdir(parents=True)
    (coords / "1r.xml").write_text(page(5, "1r"))
    (coords / "1v.xml").write_text(page(3, "1v"))
    (coords / "2r.xml").write_text(page(8, "2r"))
    (coords / "3r.xml").write_text(page(4, "3r"))  # a page no TEI reaches
    monkeypatch.setattr(config, "TEXTS_DIR", texts)
    monkeypatch.setattr(config, "COORDINATES_DIR", tmp_path / "coords")
    monkeypatch.setattr(config, "COORDINATES_REPOS", ["scta/scta-coordinates"])
    monkeypatch.setattr(resolve, "_folders", {})
    info = CodexInfo({"1r": 1, "1v": 2, "2r": 3, "3r": 4},
                     witnesses=[Witness("it1/cod-x", "it1/cod-x/transcription",
                              "https://github.com/scta-texts/repo/raw/master/it1/cod-x_it1.xml", "it1", 1)])
    monkeypatch.setattr(lines_index, "codex_info", lambda codex: info)
    out = tmp_path / "lines.sqlite"
    summary = lines_index.build(out)
    db = sqlite3.connect(out)
    yield db, summary
    db.close()


def texts(db, page):
    return dict(db.execute("SELECT t.n, t.text FROM line_text t JOIN surface s ON s.key = t.surface "
                           "WHERE s.page = ? ORDER BY t.n", (page,)))


def test_geometry_counts_text_lines_in_region_order_without_image_regions(setup):
    db, _ = setup
    rows = db.execute("SELECT l.n, l.region, l.line_id, l.x, l.y, l.w, l.h, l.rx, l.ry, l.rw, l.rh FROM line l "
                      "JOIN surface s ON s.key = l.surface WHERE s.page = '1r' ORDER BY l.n").fetchall()
    assert [r[0] for r in rows] == [1, 2, 3, 4, 5]
    assert rows[0] == (1, 0, "id-l1", 110, 100, 380, 40, 100, 100, 400, 800)
    assert db.execute("SELECT width, height, lines FROM surface WHERE id = 'cod-x/1r'").fetchone() == (1000, 2000, 5)


def test_line_text_follows_the_diplomatic_rule(setup):
    db, _ = setup
    t = texts(db, "1r")
    # orig over reg, expan over abbr, sic over corr; head and note left out
    assert t[3] == "Utrum inquantum deus"
    assert t[4] == "dominus sit bo"
    assert t[5] == "nus et verum & sic Primo"  # p2 begins on the same line, with no lb of its own


def test_starts_on_pb_and_cb_give_the_first_surface(setup):
    db, _ = setup
    assert db.execute("SELECT col FROM line_text t JOIN surface s ON s.key = t.surface "
                      "WHERE s.page = '1r' AND t.n = 3").fetchone() == ("a",)


def test_a_fixed_lb_moves_to_its_page(setup):
    db, _ = setup
    assert texts(db, "2r") == {7: "alibi"}


def test_words_are_counted_on_the_plain_text_and_tagged_with_their_lines(setup):
    db, _ = setup
    segs = db.execute("SELECT s.pid, w.witness, s.first, s.last, f.page, s.n FROM segment s "
                      "JOIN witness w ON w.key = s.witness JOIN surface f ON f.key = s.surface "
                      "WHERE s.pid = 'p1' ORDER BY s.first, f.page, s.n").fetchall()
    # the plain text (as /texts gives it): reg kept, orig dropped; abbr and expan both kept (glued: one word);
    # sic kept, corr dropped outside a lemma; & counts as et; note and lb left out:
    # 1 Utrum 2 in 3 quantum 4 deus 5 dnsdominus 6 sit 7 bonus 8 et 9 verum 10 et 11 sic
    assert segs == [("p1", "cod-x", 1, 4, "1r", 3), ("p1", "cod-x", 5, 7, "1r", 4), ("p1", "cod-x", 7, 11, "1r", 5)]


def test_a_word_broken_across_lines_is_on_both(setup):
    db, _ = setup
    lines = db.execute("SELECT f.page, s.n FROM segment s JOIN surface f ON f.key = s.surface "
                       "WHERE s.pid = 'p1' AND 7 BETWEEN s.first AND s.last ORDER BY s.n").fetchall()
    assert lines == [("1r", 4), ("1r", 5)]


def test_problems_are_reported_not_repaired(setup):
    db, summary = setup
    probs = db.execute("SELECT surface, kind, detail FROM problem ORDER BY kind, surface").fetchall()
    kinds = {k for _, k, _ in probs}
    assert ("cod-x/1v", "lb-duplicate", "line 2") in probs
    assert ("cod-x/2r", "lb-bad-n", 'lb n="12ra"') in probs
    assert any(k == "text-without-line" and s == "cod-x/1v" for s, k, _ in probs)  # "tamen": after the pb, before an lb
    assert ("cod-x/1r", "line-without-lb", "lines 1-2 of 5") in probs
    assert ("cod-x/2r", "line-without-lb", "lines 1-6,8 of 8") in probs
    assert ("cod-x/3r", "page-without-text", "4 lines") in probs
    assert "word-count" not in kinds  # the walk counts like the corpus API
    assert summary["failed"] == {}


def test_lb_past_the_page_lines_and_pb_not_a_surface(tmp_path, monkeypatch):
    tei = TEI.replace('n="7" type="fixed=2-r"', 'n="9" type="fixed=2-r"').replace('n="1-v"', 'n="9-z"')
    texts_dir = tmp_path / "texts" / "repo" / "it1"
    texts_dir.mkdir(parents=True)
    (texts_dir / "cod-x_it1.xml").write_text(tei)
    coords = tmp_path / "coords" / "scta-coordinates" / "cod-x"
    coords.mkdir(parents=True)
    (coords / "1r.xml").write_text(page(5, "1r"))
    (coords / "2r.xml").write_text(page(8, "2r"))
    monkeypatch.setattr(config, "TEXTS_DIR", tmp_path / "texts")
    monkeypatch.setattr(config, "COORDINATES_DIR", tmp_path / "coords")
    monkeypatch.setattr(config, "COORDINATES_REPOS", ["scta/scta-coordinates"])
    monkeypatch.setattr(resolve, "_folders", {})
    info = CodexInfo({"1r": 1, "2r": 2}, witnesses=[Witness("it1/cod-x", "it1/cod-x/transcription",
                                                    "https://github.com/scta-texts/repo/raw/master/it1/cod-x_it1.xml",
                                                    "it1", 1)])
    monkeypatch.setattr(lines_index, "codex_info", lambda codex: info)
    lines_index.build(tmp_path / "l.sqlite")
    db = sqlite3.connect(tmp_path / "l.sqlite")
    probs = db.execute("SELECT surface, kind, detail FROM problem").fetchall()
    assert ("cod-x/9z", "pb-not-a-surface", 'pb n="9-z"') in probs
    assert ("cod-x/2r", "lb-without-geometry", "lb 9; the page has 8 lines") in probs
    assert not any(k == "no-page-file" and s == "cod-x/9z" for s, k, _ in probs)  # reported once, as pb-not-a-surface


def test_a_missing_document_is_reported(tmp_path, monkeypatch):
    coords = tmp_path / "coords" / "scta-coordinates" / "cod-x"
    coords.mkdir(parents=True)
    (coords / "1r.xml").write_text(page(2, "1r"))
    monkeypatch.setattr(config, "TEXTS_DIR", tmp_path / "texts")
    monkeypatch.setattr(config, "COORDINATES_DIR", tmp_path / "coords")
    monkeypatch.setattr(config, "COORDINATES_REPOS", ["scta/scta-coordinates"])
    monkeypatch.setattr(resolve, "_folders", {})
    info = CodexInfo({"1r": 1}, witnesses=[Witness("it1/cod-x", "it1/cod-x/transcription",
                                         "https://github.com/scta-texts/repo/raw/master/it1/nope.xml", "it1", 1)])
    monkeypatch.setattr(lines_index, "codex_info", lambda codex: info)
    lines_index.build(tmp_path / "l.sqlite")
    db = sqlite3.connect(tmp_path / "l.sqlite")
    kinds = {k for (k,) in db.execute("SELECT kind FROM problem")}
    assert kinds == {"no-document", "page-without-text"}


def test_every_surface_of_the_graph_and_the_codices_without_coordinates(tmp_path, monkeypatch):
    coords = tmp_path / "coords" / "scta-coordinates" / "cod-x"
    coords.mkdir(parents=True)
    (coords / "2r.xml").write_text(page(2, "2r"))
    monkeypatch.setattr(config, "TEXTS_DIR", tmp_path / "texts")
    monkeypatch.setattr(config, "COORDINATES_DIR", tmp_path / "coords")
    monkeypatch.setattr(config, "COORDINATES_REPOS", ["scta/scta-coordinates"])
    monkeypatch.setattr(resolve, "_folders", {})
    img = lambda p: Canvas(f"https://c/{p}", 500, 1000, f"https://img/{p}", 1000, 2000)  # noqa: E731
    x = CodexInfo({"1r": 1, "2r": 2, "2v": 3}, {p: img(p) for p in ("1r", "2r", "2v")}, title="X")
    y = CodexInfo({"10": 2, "9": 1}, {p: img(p) for p in ("9", "10")}, title="Y, a printed edition")

    def info_of(codex):
        assert codex == "cod-x", "a codex without coordinates has no witnesses to walk"
        return x
    monkeypatch.setattr(lines_index, "codex_info", info_of)
    monkeypatch.setattr(lines_index, "codex_surfaces", lambda codex: {"cod-y": y}[codex])
    monkeypatch.setattr(lines_index, "graph_codices", lambda: ["cod-x", "cod-y"])
    summary = lines_index.build(tmp_path / "l.sqlite")
    db = sqlite3.connect(tmp_path / "l.sqlite")
    # in the codex's order, with or without a page file; the pages without one have no lines but their image
    rows = db.execute("SELECT id, lines, image FROM surface ORDER BY key").fetchall()
    assert rows == [("cod-x/1r", 0, "https://img/1r"), ("cod-x/2r", 2, "https://img/2r"), ("cod-x/2v", 0, "https://img/2v"),
                    ("cod-y/9", 0, "https://img/9"), ("cod-y/10", 0, "https://img/10")]
    assert db.execute("SELECT id, coordinates, title FROM codex ORDER BY id").fetchall() == \
        [("cod-x", 1, "X"), ("cod-y", 0, "Y, a printed edition")]
    assert summary["codices"] == 2 and summary["without_coordinates"] == 1
    assert db.execute("SELECT count(*) FROM problem WHERE codex = 'cod-y'").fetchone() == (0,)


# --- the nightly build ----------------------------------------------------------------------------------------

@pytest.fixture
def fresh_status(monkeypatch):
    monkeypatch.setattr(lines_build, "STATUS", lines_build.Status())
    monkeypatch.setattr(lines_build, "sync_coordinates", lambda: {"scta/scta-coordinates": "unchanged"})


def _fake_run(setup_db_path=None, fail=False):
    def run(cmd, **kw):
        out = cmd[-1]
        if fail:
            return subprocess.CompletedProcess(cmd, 1, "", "Traceback ...\nUnavailable: 404")
        db = sqlite3.connect(out)
        db.executescript(lines_index.SCHEMA)
        db.execute("INSERT INTO codex (id, pages, lines, matched, problems) VALUES ('cod-x', 1, 2, 2, 0)")
        db.execute("INSERT INTO meta VALUES ('built', '2026-12-04 10:00:00')")
        db.execute("INSERT INTO meta VALUES ('format', ?)", (str(lines_index.FORMAT),))
        db.commit()
        db.close()
        return subprocess.CompletedProcess(cmd, 0, '{"codex": "cod-x"}\n' + json.dumps({"summary": {"failed": {}}}), "")
    return run


def test_build_once_swaps_in_a_complete_index(tmp_path, monkeypatch, fresh_status):
    monkeypatch.setattr(lines_build.subprocess, "run", _fake_run())
    path = tmp_path / "lines.sqlite"
    lines_build.build_once(path)
    assert path.is_file() and not (tmp_path / "lines.sqlite.building").exists()
    s = lines_build.STATUS.as_dict()
    assert (s["state"], s["codices"], s["lines"], s["built"]) == ("ready", 1, 2, "2026-12-04 10:00:00")
    assert s["coordinates"] == {"scta/scta-coordinates": "unchanged"}


def test_a_failed_build_keeps_the_old_index(tmp_path, monkeypatch, fresh_status):
    path = tmp_path / "lines.sqlite"
    monkeypatch.setattr(lines_build.subprocess, "run", _fake_run())
    lines_build.build_once(path)
    before = path.read_bytes()
    monkeypatch.setattr(lines_build.subprocess, "run", _fake_run(fail=True))
    lines_build._attempt(path)
    assert path.read_bytes() == before
    s = lines_build.STATUS.as_dict()
    assert s["state"] == "ready" and "404" in s["last_error"]


def test_sync_coordinates_reports_errors_without_raising(monkeypatch):
    monkeypatch.setattr(config, "COORDINATES_REPOS", ["scta/scta-coordinates"])

    def boom(*a, **kw):
        raise RuntimeError("GitHub down")
    monkeypatch.setattr(lines_build.texts_sync, "sync", boom)
    assert lines_build.sync_coordinates() == {"scta/scta-coordinates": "RuntimeError: GitHub down"}


def test_a_line_with_no_outline_still_counts(setup, tmp_path):
    # A stray TextLine with an empty outline: the TEI generated from the page file has an lb for it too, so
    # skipping it would shift every later line. It counts, has no box, and is reported.
    p = tmp_path / "coords" / "scta-coordinates" / "cod-x" / "1v.xml"
    p.write_text(page(3, "1v").replace('<TextLine id="id-l2"><Coords points="110,200 490,200 490,240 110,240"/>',
                                       '<TextLine id="id-l2"><Coords points=""/>'))
    width, height, lines = lines_index.read_page(p)
    assert [(l.n, l.line_id, l.box) for l in lines] == [(1, "id-l1", (110, 100, 380, 40)), (2, "id-l2", None),
                                                         (3, "id-l3", (110, 300, 380, 40))]
    lines_index.build(tmp_path / "again.sqlite")
    db = sqlite3.connect(tmp_path / "again.sqlite")
    assert db.execute("SELECT l.n, l.x FROM line l JOIN surface s ON s.key = l.surface WHERE s.page = '1v' "
                      "ORDER BY l.n").fetchall() == [(1, 110), (2, None), (3, 110)]
    assert db.execute("SELECT detail FROM problem WHERE kind = 'line-without-outline'").fetchall() == [("lines 2",)]
    db.close()


def test_codex_folders_need_not_start_with_cod(tmp_path, monkeypatch):
    root = tmp_path / "scta-coordinates"
    for name in ("cod-x", "maz", "scripts", ".github"):
        (root / name).mkdir(parents=True)
    (root / "cod-x" / "1r.xml").write_text(page(1, "1r"))
    (root / "maz" / "1r.xml").write_text(page(1, "1r"))
    (root / "scripts" / "export.py").write_text("")
    monkeypatch.setattr(config, "COORDINATES_DIR", tmp_path)
    monkeypatch.setattr(config, "COORDINATES_REPOS", ["scta/scta-coordinates"])
    assert sorted(lines_index.codex_dirs()) == ["cod-x", "maz"]


def _walk(body: str, starts: str = '<pb ed="#A" n="2-v"/><cb ed="#A" n="b"/>'):
    from lxml import etree
    xml = (f'<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><front><div xml:id="starts-on">{starts}</div></front>'
           f'<body><div xml:id="it2">{body}</div></body></text></TEI>')
    return lines_index.walk(etree.ElementTree(etree.fromstring(xml.encode())), "it2", {"2v", "3r"})


def test_text_before_an_items_first_lb_ends_the_line_before_it():
    # an item starting mid-line (Reims 2v): "Iuxta" ends line 78, where the previous item ends
    w = _walk('<p xml:id="q1">Iuxta <lb ed="#A" n="79"/>dicta sciendum</p>')
    assert w.lines[("2v", 78)][1] == ["Iuxta "]
    assert w.lines[("2v", 78)][0] == "b"
    assert ("2v", 78) in w.continued
    assert not any(k == "text-without-line" for _, k, _ in w.problems)
    assert w.paragraphs[0].chunks[0] == ("Iuxta ", ("2v", 78))  # its words are on line 78 too


@pytest.mark.parametrize("body", [
    '<p xml:id="q1">Iuxta <lb ed="#A" n="1"/>dicta</p>',                     # no line 0
    '<p xml:id="q1">Iuxta <cb ed="#A" n="c"/><lb ed="#A" n="5"/>dicta</p>',   # another column between
    '<p xml:id="q1">Iuxta <pb ed="#A" n="3-r"/><lb ed="#A" n="5"/>dicta</p>',  # another page between
    '<p xml:id="q1"><lb ed="#A" n="12ra"/>Iuxta <lb ed="#A" n="5"/>dicta</p>',  # after a bad lb: no guessing
])
def test_text_before_an_lb_stays_unplaced_when_the_line_cant_be_deduced(body):
    w = _walk(body)
    assert any(k == "text-without-line" for _, k, _ in w.problems)
    assert not w.continued


def test_a_deduced_line_shared_with_the_previous_item_is_not_a_problem(tmp_path, monkeypatch):
    texts = tmp_path / "texts"
    for item, body in [("it1", '<p xml:id="a1"><lb ed="#A" n="1"/>prima <lb ed="#A" n="2"/>secunda finis</p>'),
                       ("it2", '<p xml:id="b1">Iuxta <lb ed="#A" n="3"/>tertia</p>')]:
        (texts / "repo" / item).mkdir(parents=True)
        starts = '<pb ed="#A" n="1-r"/>'
        (texts / "repo" / item / f"cod-x_{item}.xml").write_text(
            f'<TEI xmlns="http://www.tei-c.org/ns/1.0"><text><front><div xml:id="starts-on">{starts}</div></front>'
            f'<body><div xml:id="{item}">{body}</div></body></text></TEI>')
    coords = tmp_path / "coords" / "scta-coordinates" / "cod-x"
    coords.mkdir(parents=True)
    (coords / "1r.xml").write_text(page(3, "1r"))
    monkeypatch.setattr(config, "TEXTS_DIR", texts)
    monkeypatch.setattr(config, "COORDINATES_DIR", tmp_path / "coords")
    monkeypatch.setattr(config, "COORDINATES_REPOS", ["scta/scta-coordinates"])
    monkeypatch.setattr(resolve, "_folders", {})
    info = CodexInfo({"1r": 1}, witnesses=[
        Witness(f"{i}/cod-x", f"{i}/cod-x/transcription", f"https://github.com/scta-texts/repo/raw/master/{i}/cod-x_{i}.xml",
                i, o) for o, i in enumerate(["it1", "it2"], 1)])
    monkeypatch.setattr(lines_index, "codex_info", lambda codex: info)
    lines_index.build(tmp_path / "lines.sqlite")
    db = sqlite3.connect(tmp_path / "lines.sqlite")
    rows = db.execute("SELECT t.n, t.text FROM line_text t ORDER BY t.n, t.witness").fetchall()
    assert rows == [(1, "prima"), (2, "secunda finis"), (2, "Iuxta"), (3, "tertia")]
    assert db.execute("SELECT kind FROM problem WHERE kind IN ('lb-in-two-items', 'text-without-line')").fetchall() == []


def test_deleted_words_are_not_counted_but_stay_in_the_line_text():
    from lxml import etree
    w = _walk('<p xml:id="q1"><lb ed="#A" n="3"/>bonum <del>quale</del> quatenus <lb ed="#A" n="4"/>'
              '<subst><add>hanc</add> <del>aut</del></subst> viam</p>')
    count, runs = lines_index.segments(w.paragraphs[0])
    assert count == 4  # bonum quatenus hanc viam
    assert runs == [(1, 2, ("2v", 3)), (3, 4, ("2v", 4))]
    assert "quale" in "".join(w.lines[("2v", 3)][1])  # the diplomatic line text keeps what is written
    body = etree.fromstring('<p xmlns="http://www.tei-c.org/ns/1.0">bonum <del>quale</del> quatenus</p>')
    assert lines_index.plain_word_count(body) == 2
