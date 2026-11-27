"""OAI-PMH protocol behavior, with the SPARQL lookup replaced by fixed records."""

import pytest
from fastapi.testclient import TestClient
from lxml import etree

from scta_api import app as app_module
from scta_api import oai

NS = {"o": oai.OAI_NS, "dc": oai.DC_NS, "oai_dc": oai.OAI_DC_NS}
RECS = [oai.Record("http://scta.info/resource/plaoulcommentary", "Sentences Commentary", "Peter Plaoul",
                   "No Description Available"),
        oai.Record("http://scta.info/resource/x", "Tom & Jerry <glossa>", "Anon", "d")]


@pytest.fixture
def get(monkeypatch):
    monkeypatch.setattr(oai, "records", lambda wg="scta": RECS if wg == "scta" else [])
    c = TestClient(app_module.app)

    def get(query="", method="GET"):
        r = c.get(f"/oai?{query}") if method == "GET" else c.post("/oai", data=dict(p.split("=", 1) for p in query.split("&")))
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/xml")
        return etree.fromstring(r.content)
    return get


def error(doc):
    e = doc.find("o:error", NS)
    return e.get("code") if e is not None else None


def test_identify(get):
    d = get("verb=Identify")
    assert d.findtext("o:Identify/o:baseURL", namespaces=NS) == "http://testserver/oai"
    assert d.findtext("o:Identify/o:earliestDatestamp", namespaces=NS) == "2001-12-14"
    assert d.find("o:request", NS).get("verb") == "Identify"


def test_record_matches_the_old_service(get):
    d = get("verb=GetRecord&metadataPrefix=oai_dc&identifier=http://scta.info/resource/plaoulcommentary")
    rec = d.find("o:GetRecord/o:record", NS)
    assert rec.findtext("o:header/o:identifier", namespaces=NS) == "http://scta.info/resource/plaoulcommentary"
    assert rec.findtext("o:header/o:datestamp", namespaces=NS) == "2001-12-14"
    assert rec.findtext("o:header/o:setSpec", namespaces=NS) == "scta"
    dc = rec.find("o:metadata/oai_dc:dc", NS)
    assert [(etree.QName(e).localname, e.text) for e in dc] == [
        ("title", "Sentences Commentary"), ("creator", "Peter Plaoul"), ("description", "No Description Available"),
        ("date", "2001-12-14"), ("identifier", "http://scta.info/resource/plaoulcommentary")]


def test_values_are_escaped(get):
    d = get("verb=ListRecords&metadataPrefix=oai_dc")
    assert d.xpath("//dc:title/text()", namespaces=NS) == ["Sentences Commentary", "Tom & Jerry <glossa>"]


def test_post(get):
    assert len(get("verb=ListIdentifiers&metadataPrefix=oai_dc", method="POST").findall("o:ListIdentifiers/o:header", NS)) == 2


@pytest.mark.parametrize("query,code", [
    ("", "badVerb"),
    ("verb=Bogus", "badVerb"),
    ("verb=Identify&verb=Identify", "badVerb"),
    ("verb=Identify&foo=1", "badArgument"),
    ("verb=ListRecords", "badArgument"),
    ("verb=ListRecords&metadataPrefix=oai_dc&metadataPrefix=oai_dc", "badArgument"),
    ("verb=ListRecords&metadataPrefix=mods", "cannotDisseminateFormat"),
    ("verb=ListRecords&metadataPrefix=oai_dc&from=2001-12-14T00:00:00Z", "badArgument"),
    ("verb=ListRecords&metadataPrefix=oai_dc&from=2002-01-01&until=2001-01-01", "badArgument"),
    ("verb=ListRecords&metadataPrefix=oai_dc&from=2002-01-01", "noRecordsMatch"),
    ("verb=ListRecords&metadataPrefix=oai_dc&set=nope", "badArgument"),
    ("verb=ListRecords&metadataPrefix=oai_dc&set=scta:sententia", "noRecordsMatch"),
    ("verb=ListRecords&resumptionToken=abc", "badResumptionToken"),
    ("verb=ListRecords&resumptionToken=abc&metadataPrefix=oai_dc", "badArgument"),
    ("verb=GetRecord&metadataPrefix=oai_dc&identifier=http://scta.info/resource/none", "idDoesNotExist"),
    ("verb=ListMetadataFormats&identifier=http://scta.info/resource/none", "idDoesNotExist"),
])
def test_errors(get, query, code):
    d = get(query)
    assert error(d) == code
    if code in ("badVerb", "badArgument"):
        assert not d.find("o:request", NS).attrib  # the request is echoed only when it is valid
    assert d.find("o:GetRecord", NS) is None and d.find("o:ListRecords", NS) is None


@pytest.mark.parametrize("query", ["set=scta", "set=SCTA", "from=2001-12-14", "until=2001-12-14",
                                   "from=2001-01-01&until=2030-01-01"])
def test_selective_harvesting(get, query):
    d = get(f"verb=ListIdentifiers&metadataPrefix=oai_dc&{query}")
    assert error(d) is None and len(d.findall("o:ListIdentifiers/o:header", NS)) == 2


def test_list_sets(get):
    assert get("verb=ListSets").xpath("//o:setSpec/text()", namespaces=NS) == ["scta", "scta:sententia"]
