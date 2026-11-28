"""The `tree` view and the legacy tei-to-json.xq (tree.py): rules from docs/api-design.md, "/views"."""

from fastapi.testclient import TestClient
from lxml import etree

from scta_api import app as app_module
from scta_api import tree

TEI = '<p xmlns="http://www.tei-c.org/ns/1.0" xml:id="p1" n="1">fi<lb break="no" n="3"/>dei &amp; <name ref="#J">iacobus</name> dicit<!-- V5vb --><pb n="5-r"/><cb n="a"/> sine</p>'


def p():
    return etree.fromstring(TEI)


def test_breaks_removed_and_text_joined():
    t = tree.element(p())
    assert t["node-name"] == "p"
    assert t["attributes"] == [{"name": "xml:id", "value": "p1"}, {"name": "n", "value": "1"}]
    kids = t["child-nodes"]
    assert kids[0] == {"node-type": "text", "value": "fidei & "}  # <lb break="no"/> removed: one word
    assert kids[1]["node-name"] == "name" and kids[1]["child-nodes"] == [{"node-type": "text", "value": "iacobus"}]
    assert kids[2] == {"node-type": "text", "value": " dicit"}
    assert kids[3] == {"type": "unknown", "node": "<!-- V5vb -->"}  # comments stay, as eXist gives them
    assert kids[4] == {"node-type": "text", "value": " sine"}  # pb and cb removed


def test_exist_quirks_only_for_the_legacy_route():
    assert tree.element(p(), exist_quirks=True)["child-nodes"][0]["value"] == "fidei &amp; "


def test_dumps_is_jacksons_layout():
    assert tree.dumps([{"a": "x", "b": []}, {"c": [{"d": "\n\"é"}]}]) == (
        '[ {\n  "a" : "x",\n  "b" : [ ]\n}, {\n  "c" : [ {\n    "d" : "\\n\\"é"\n  } ]\n} ]')


def test_views_listing():
    r = TestClient(app_module.app).get("/api/corpus/v1/views").json()
    assert [v["name"] for v in r["views"]] == ["tree"] and r["views"][0]["version"] == tree.VERSION
