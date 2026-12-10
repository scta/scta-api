"""The lines API (/api/lines/v1) and the MCP tool get_line_image, over a small index built from fixtures."""

import pytest
from fastapi.testclient import TestClient

from scta_api import config, lines, lines_index, mcp, resolve
from scta_api.app import app
from scta_api.lines_index import Canvas, CodexInfo, Witness

from test_lines_index import TEI, page

SERVICE = "https://images.example/cod-x/{}.jpg"


@pytest.fixture
def client(tmp_path, monkeypatch):
    texts = tmp_path / "texts" / "repo" / "it1"
    texts.mkdir(parents=True)
    (texts / "cod-x_it1.xml").write_text(TEI)
    coords = tmp_path / "coords" / "scta-coordinates" / "cod-x"
    coords.mkdir(parents=True)
    for name, n in (("1r", 5), ("1v", 3), ("2r", 8)):
        (coords / f"{name}.xml").write_text(page(n, name))
    monkeypatch.setattr(config, "TEXTS_DIR", tmp_path / "texts")
    monkeypatch.setattr(config, "COORDINATES_DIR", tmp_path / "coords")
    monkeypatch.setattr(config, "COORDINATES_REPOS", ["scta/scta-coordinates"])
    monkeypatch.setattr(resolve, "_folders", {})
    # the canvas is half the PAGE image's size (1000 x 2000), the served image the same size as the PAGE image
    canvases = {p: Canvas(f"https://c/{p}", 500, 1000, SERVICE.format(p), 1000, 2000) for p in ("1r", "1v", "2r")}
    info = CodexInfo({"1r": 1, "1v": 2, "2r": 3}, canvases,
                     [Witness("it1/cod-x", "it1/cod-x/transcription",
                              "https://github.com/scta-texts/repo/raw/master/it1/cod-x_it1.xml", "it1", 1,
                              expression="work1")], title="Codex X, ms. 1",
                     type="manuscript", date="1275/1300", place="Paris, France")
    monkeypatch.setattr(lines_index, "codex_info", lambda codex: info)
    # and a codex the graph has but the coordinate repos don't: its pages, no lines
    y = CodexInfo({"9": 1, "10": 2}, {p: Canvas(f"https://c/y{p}", 500, 1000, f"https://images.example/cod-y/{p}.jpg",
                                               1000, 2000) for p in ("9", "10")}, title="Y",
                     type="book", date="1299A", place="Venice")  # not in the cdf-schema convention
    monkeypatch.setattr(lines_index, "codex_surfaces", lambda codex: y)
    monkeypatch.setattr(lines_index, "graph_codices", lambda: ["cod-x", "cod-y"])
    out = tmp_path / "lines.sqlite"
    lines_index.build(out)
    monkeypatch.setattr(config, "LINES_INDEX", str(out))
    return TestClient(app)


B = "/api/lines/v1"


def test_codices_and_codex(client):
    cs = client.get(f"{B}/codices").json()["codices"]
    assert cs[0]["codex"] == "cod-x" and cs[0]["lines"] == 16 and cs[0]["matched"] == 6
    c = client.get(f"{B}/codices/cod-x").json()
    assert [s["id"] for s in c["surfaces"]] == ["cod-x/1r", "cod-x/1v", "cod-x/2r"]
    assert c["problems"]["lb-duplicate"] == 1
    assert client.get(f"{B}/codices/cod-nope").status_code == 404


def test_a_codex_without_coordinates_has_its_pages_without_lines(client):
    cs = {c["codex"]: c for c in client.get(f"{B}/codices").json()["codices"]}
    assert cs["cod-x"]["coordinates"] is True and cs["cod-y"]["coordinates"] is False and cs["cod-y"]["title"] == "Y"
    s = client.get(f"{B}/surfaces/cod-y/9").json()
    assert s["lines"] == [] and s["image"]["service"] == "https://images.example/cod-y/9.jpg"
    assert (s["previous"], s["next"]) == (None, "cod-y/10")
    assert client.get(f"{B}/surfaces/cod-y/11").status_code == 404


def test_report_explains_each_kind(client):
    r = client.get(f"{B}/codices/cod-x/report", params={"kind": "lb-bad-n"}).json()
    assert r["total"] == 1
    assert r["kinds"]["lb-bad-n"]["problems"][0]["surface"] == "cod-x/2r"
    assert "not a number" in r["kinds"]["lb-bad-n"]["meaning"]


def test_surface_boxes_are_in_canvas_coordinates_and_crops_in_image_pixels(client):
    s = client.get(f"{B}/surfaces/cod-x/1r", params={"pad": 0}).json()
    assert s["canvas"] == "https://c/1r" and s["canvasSize"] == [500, 1000] and s["next"] == "cod-x/1v"
    line3 = next(l for l in s["lines"] if l["n"] == 3)
    assert line3["id"] == "cod-x/1r/3"
    assert line3["box"] == [55, 150, 190, 20]  # PAGE 110,300,380,40, halved
    assert line3["image"] == "https://images.example/cod-x/1r.jpg/110,300,380,40/full/0/default.jpg"
    assert line3["text"] == "Utrum inquantum deus" and line3["column"] == "a"
    assert next(l for l in s["lines"] if l["n"] == 1)["text"] is None  # a line with a box but no text


def test_line_has_its_words_and_neighbours(client):
    l = client.get(f"{B}/lines/cod-x/1r/4").json()
    assert l["words"] == [{"paragraph": "p1", "witness": "cod-x", "first": 5, "last": 7,
                           "segment": "p1/cod-x@5-7"}]
    assert (l["previous"], l["next"]) == ("cod-x/1r/3", "cod-x/1r/5")
    assert client.get(f"{B}/lines/cod-x/1r/5").json()["next"] == "cod-x/1v/1"
    assert client.get(f"{B}/lines/cod-x/1r/99").status_code == 404


def test_line_image_redirects_to_the_padded_crop(client):
    r = client.get(f"{B}/lines/cod-x/1r/3/image", params={"through": 4, "pad": 10, "width": 600},
                   follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "https://images.example/cod-x/1r.jpg/100,290,400,160/600,/0/default.jpg"
    assert client.get(f"{B}/lines/cod-x/1r/4/image", params={"through": 3}).status_code == 400


def test_zones_of_a_paragraph_and_of_a_word_range(client):
    z = client.get(f"{B}/zones/p1/cod-x", params={"pad": 0}).json()
    assert z["words"] == 11 and len(z["zones"]) == 1
    zone = z["zones"][0]
    assert zone["lines"] == ["cod-x/1r/3", "cod-x/1r/4", "cod-x/1r/5"]
    assert zone["box"] == [55, 150, 190, 120]
    assert zone["sharedLastLine"]  # p2 begins on line 5
    r = client.get(f"{B}/zones/p1/cod-x@7").json()
    assert [l for zz in r["zones"] for l in zz["lines"]] == ["cod-x/1r/4", "cod-x/1r/5"]  # bonus: on both lines
    w = client.get(f"{B}/zones/p1").json()["witnesses"][0]
    assert (w["witness"], w["title"]) == ("cod-x", "Codex X, ms. 1")  # the codex's title, a label for people
    assert client.get(f"{B}/zones/p1/cod-y").status_code == 404
    assert client.get(f"{B}/zones/p1/cod-x@0").status_code == 400


def test_zones_across_a_page_break(client):
    z = client.get(f"{B}/zones/p2/cod-x").json()
    assert [(zz["surface"], zz["column"]) for zz in z["zones"]][:2] == [("cod-x/1r", "a"), ("cod-x/1v", "b")]


def test_search(client):
    r = client.get(f"{B}/search", params={"q": "uerum", "codex": "cod-x"}).json()  # v = u
    assert r["total"] == 1 and r["results"][0]["id"] == "cod-x/1r/5"
    assert client.get(f"{B}/search", params={"q": "!!"}).status_code == 400


def test_no_index_is_503(client, monkeypatch):
    monkeypatch.setattr(config, "LINES_INDEX", None)
    assert client.get(f"{B}/codices").status_code == 503


def test_get_line_image(client, monkeypatch):
    fetched = []
    monkeypatch.setattr(mcp, "_fetch", lambda url: fetched.append(url) or b"\xff\xd8jpeg")
    out = mcp.get_line_image("http://scta.info/resource/cod-x/1r/3-4", padding=0)
    assert "cod-x/1r/3: Utrum inquantum deus" in out[0] and len(out) == 2
    assert fetched == ["https://images.example/cod-x/1r.jpg/110,300,380,140/1200,/0/default.jpg"]
    out = mcp.get_line_image("p1/cod-x@7")
    assert "words 7-7 of 11" in out[0] and len(out) == 2
    assert "cod-x" in mcp.get_line_image("p1")[0]
    monkeypatch.setattr(config, "LINES_INDEX", None)
    assert "aren't available" in mcp.get_line_image("cod-x/1r/3")[0]


def test_a_line_with_no_outline_has_no_box_or_image(tmp_path, monkeypatch):
    s = lines.Surface(key=1, id="cod-x/1r", codex="cod-x", page="1r", ord=1, width=1000, height=2000, lines=1,
                      canvas="https://c/1r", canvas_w=500, canvas_h=1000, image=SERVICE.format("1r"),
                      image_w=1000, image_h=2000)
    none = (None, None, None, None)
    assert s.canvas_box(none) is None and s.image_url(none) is None
    assert lines.union([none]) is None


# --- IIIF annotation lists and search (/api/iiif/v2), from the line index -----------------------------------

V2 = "http://testserver/api/iiif/v2"


def test_iiif_line_list(client):
    j = client.get("/api/iiif/v2/codex/cod-x/list/lines/1r").json()
    assert j["@id"] == f"{V2}/codex/cod-x/list/lines/1r" and j["@type"] == "sc:AnnotationList"
    # lines 3-5 of 1r have text (lines 1-2 have none: left out); boxes in canvas coordinates (half the image)
    assert [a["@id"] for a in j["resources"]] == [f"{V2}/codex/cod-x/annotation/1r/{n}" for n in (3, 4, 5)]
    a = j["resources"][0]
    assert a["on"] == "https://c/1r#xywh=55,150,190,20"
    assert a["resource"] == {"@type": "cnt:ContentAsText", "format": "text/plain", "chars": "Utrum inquantum deus"}
    assert a["label"] == "1r, column a, line 3"


def test_iiif_page_list(client):
    j = client.get("/api/iiif/v2/codex/cod-x/list/page/1r").json()
    [a] = j["resources"]
    assert a["on"] == "https://c/1r" and a["resource"]["chars"].startswith("Utrum inquantum deus\ndominus sit")
    assert client.get("/api/iiif/v2/codex/cod-x/list/page/9r").status_code == 404


def test_iiif_search_within_a_codex_and_a_manifestation(client):
    j = client.get("/api/iiif/v2/codex/cod-x/search?q=deus").json()
    assert j["@context"] == "http://iiif.io/api/search/1/context.json"
    assert j["within"]["total"] == 1 and j["startIndex"] == 0 and "next" not in j
    assert j["resources"][0]["@id"] == f"{V2}/codex/cod-x/annotation/1r/3"
    assert j["@id"] == f"{V2}/codex/cod-x/search?q=deus&page=1"
    m = client.get("/api/iiif/v2/work1/cod-x/search?q=deus&motivation=painting").json()
    assert m["within"]["total"] == 1 and m["ignored"] == ["motivation"]
    assert client.get("/api/iiif/v2/work2/cod-x/search?q=deus").status_code == 404
    assert client.get("/api/iiif/v2/codex/cod-x/search?q=deus&page=0").status_code == 400
    assert client.get("/iiif/codex/cod-x/search?q=deus").status_code == 404   # no legacy URL


# --- a codex's type, date and place; search filters and facets ----------------------------------------------------

def test_codices_have_type_date_and_place(client):
    cs = {c["codex"]: c for c in client.get(f"{B}/codices").json()["codices"]}
    assert cs["cod-x"]["type"] == "manuscript"
    assert cs["cod-x"]["date"] == {"label": "1275/1300", "notBefore": 1275, "notAfter": 1300}
    assert cs["cod-x"]["place"] == {"label": "Paris, France", "region": "France"}
    assert "not_before" not in cs["cod-x"] and "region" not in cs["cod-x"]
    c = client.get(f"{B}/codices/cod-x").json()
    assert c["title"] == "Codex X, ms. 1" and c["date"]["notBefore"] == 1275


def test_dates_and_places_outside_the_convention_are_kept_and_reported(client):
    y = {c["codex"]: c for c in client.get(f"{B}/codices").json()["codices"]}["cod-y"]
    assert y["date"] == {"label": "1299A", "notBefore": None, "notAfter": None}
    assert y["place"] == {"label": "Venice", "region": None}
    r = client.get(f"{B}/codices/cod-y/report").json()
    assert r["kinds"]["date-not-parsed"]["problems"][0]["detail"] == "1299A"
    assert r["kinds"]["place-not-parsed"]["problems"][0]["detail"] == "Venice"


def test_search_facets_in_the_corpus_search_shape(client):
    j = client.get(f"{B}/search", params={"q": "deus", "facets": "codex,codexType,region,century", "limit": 0}).json()
    assert j["results"] == [] and j["total"] > 0
    f = j["facets"]
    assert f["codex"] == {"count": 1, "values": [{"id": "cod-x", "title": "Codex X, ms. 1", "count": j["total"]}]}
    assert f["codexType"]["values"] == [{"id": "manuscript", "title": "Manuscripts", "count": j["total"]}]
    assert f["region"]["values"][0]["id"] == "France"
    assert f["century"]["values"] == [{"id": "1200", "title": "13th century", "count": j["total"]}]
    assert "facets" not in client.get(f"{B}/search", params={"q": "deus"}).json()
    assert client.get(f"{B}/search", params={"q": "deus", "facets": "author"}).status_code == 400


def test_search_filters_by_codex_type_region_and_date(client):
    total = client.get(f"{B}/search", params={"q": "deus", "limit": 0}).json()["total"]
    count = lambda **p: client.get(f"{B}/search", params={"q": "deus", "limit": 0, **p}).json()["total"]  # noqa: E731
    assert count(codexType="manuscript") == total and count(codexType="book") == 0
    assert count(region="France") == total and count(region=["Italy", "unplaced"]) == 0
    assert count(dateFrom=1250, dateTo=1280) == total   # overlaps 1275/1300
    assert count(dateFrom=1301) == 0 and count(dateTo=1274) == 0
    j = client.get(f"{B}/search", params={"q": "deus", "region": "France", "dateFrom": 1250}).json()
    assert j["filters"] == {"region": ["France"], "dateFrom": 1250} and len(j["results"]) == min(total, 20)
    assert client.get(f"{B}/search", params={"q": "deus", "region": "Narnia"}).status_code == 400
    assert client.get(f"{B}/search", params={"q": "deus", "dateFrom": 1400, "dateTo": 1300}).status_code == 400
