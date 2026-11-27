"""Compare this app's OAI-PMH records with the live scta.info/oai, field by field.

    .venv/bin/python scripts/oai_parity.py [BASE]      # BASE defaults to http://localhost:8010/oai

What must match (what WorldCat has harvested): the set of identifiers, and per record the datestamp,
setSpec, and every dc field. Order, whitespace, namespaces-as-written and responseDate are ignored.
The old service doesn't escape values, so its response may fail to parse if a value ever holds `&` or `<`.
"""

import sys

import httpx
from lxml import etree

OLD = "https://scta.info/oai"
NEW = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8010/oai"
NS = {"o": "http://www.openarchives.org/OAI/2.0/", "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/"}


def fetch(base, **params):
    r = httpx.get(base, params=params, timeout=300)
    r.raise_for_status()
    return etree.fromstring(r.content)


def records(doc):
    out = {}
    for rec in doc.iterfind(".//o:record", NS):
        h = rec.find("o:header", NS)
        ident = h.findtext("o:identifier", namespaces=NS).strip()
        dc = rec.find("o:metadata/oai_dc:dc", NS)
        out[ident] = (h.findtext("o:datestamp", namespaces=NS).strip(),
                      tuple(s.text.strip() for s in h.iterfind("o:setSpec", NS)),
                      tuple((etree.QName(e).localname, (e.text or "").strip()) for e in dc))
    return out


def main():
    ok = True
    old, new = records(fetch(OLD, verb="ListRecords", metadataPrefix="oai_dc")), \
        records(fetch(NEW, verb="ListRecords", metadataPrefix="oai_dc"))
    print(f"ListRecords: old {len(old)} records, new {len(new)}")
    for label, ids in (("only in old", old.keys() - new.keys()), ("only in new", new.keys() - old.keys())):
        if ids:
            ok = False
            print(f"  {label}: {len(ids)}: {', '.join(sorted(ids)[:10])}")
    diff = [i for i in old.keys() & new.keys() if old[i] != new[i]]
    for i in sorted(diff)[:10]:
        print(f"  differs {i}:\n    old {old[i]}\n    new {new[i]}")
    ok &= not diff
    print(f"  {len(old.keys() & new.keys()) - len(diff)} identical records, {len(diff)} differ")

    ids_old = {e.text.strip() for e in fetch(OLD, verb="ListIdentifiers", metadataPrefix="oai_dc").iterfind(".//o:identifier", NS)}
    ids_new = {e.text.strip() for e in fetch(NEW, verb="ListIdentifiers", metadataPrefix="oai_dc").iterfind(".//o:identifier", NS)}
    print(f"ListIdentifiers: {'same' if ids_old == ids_new else 'DIFFERENT'} ({len(ids_old)} / {len(ids_new)})")
    ok &= ids_old == ids_new

    for ident in sorted(old)[:: max(1, len(old) // 10)]:
        a = records(fetch(OLD, verb="GetRecord", metadataPrefix="oai_dc", identifier=ident))
        b = records(fetch(NEW, verb="GetRecord", metadataPrefix="oai_dc", identifier=ident))
        same = a == b
        ok &= same
        print(f"GetRecord {ident}: {'same' if same else 'DIFFERENT'}")

    fmt = lambda d: [(e.findtext("o:metadataPrefix", namespaces=NS), e.findtext("o:metadataNamespace", namespaces=NS))
                     for e in d.iterfind(".//o:metadataFormat", NS)]
    a, b = fmt(fetch(OLD, verb="ListMetadataFormats")), fmt(fetch(NEW, verb="ListMetadataFormats"))
    print(f"ListMetadataFormats: {'same' if a == b else f'DIFFERENT {a} / {b}'}")
    ok &= a == b
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


main()
