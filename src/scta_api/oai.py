"""OAI-PMH 2.0 over the expressions of the `scta` work group, in Dublin Core.

Ported from scta-site (`lib/oai_functions.rb`). What WorldCat has already harvested stays the same:
- the records: the same SPARQL as before, so the same 384 expressions (an expression missing a title,
  an author with a title, or a description is left out, as before);
- identifiers `http://scta.info/resource/<id>`, record setSpec `scta`, metadata format `oai_dc`;
- the datestamp 2001-12-14 on every record, and the same dc fields with the same values.

What is fixed (all protocol bugs in the old code):
- unknown verbs and bad arguments get OAI errors instead of an Identify response;
- `set`, `from` and `until` are honoured; unknown identifiers give idDoesNotExist;
- values are XML-escaped (the XML is built with lxml, not string concatenation);
- responseDate is the real time; earliestDatestamp uses the declared day granularity;
- ListSets lists `scta`, matching the records' setSpec (it said `SCTA`; `SCTA` is still accepted
  as an alias in `set=`).

All records fit in one response (no resumptionTokens), as before.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone

from lxml import etree

from .sparql import SCTA, select

OAI_NS = "http://www.openarchives.org/OAI/2.0/"
OAI_DC_NS = "http://www.openarchives.org/OAI/2.0/oai_dc/"
DC_NS = "http://purl.org/dc/elements/1.1/"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
XSI_LOC = f"{{{XSI_NS}}}schemaLocation"

DATESTAMP = "2001-12-14"  # every record's datestamp; keep it, or harvesters re-harvest everything
WORK_GROUP = "scta"
REPOSITORY_NAME = "Scholastic Commentaries Text Archive"
ADMIN_EMAIL = "jcwitt@loyola.edu"

FORMATS = {"oai_dc": ("http://www.openarchives.org/OAI/2.0/oai_dc.xsd", OAI_DC_NS)}

# setSpec -> (name, description, work group whose expressions are members)
SETS = {
    "scta": ("Scholastic Commentaries and Texts Archive",
             "Top Level Collection for the Scholastic Commentaries and Texts Archive", "scta"),
    "scta:sententia": ("Sentences Commentaries", "A work group for the Sentences Commentary Tradition", "sententia"),
}
SET_ALIASES = {"SCTA": "scta", "SCTA:sententia": "scta:sententia"}  # the spellings the old ListSets used

# verb -> (required arguments, optional arguments)
VERBS = {
    "Identify": (set(), set()),
    "ListMetadataFormats": (set(), {"identifier"}),
    "ListSets": (set(), {"resumptionToken"}),
    "ListIdentifiers": ({"metadataPrefix"}, {"from", "until", "set", "resumptionToken"}),
    "ListRecords": ({"metadataPrefix"}, {"from", "until", "set", "resumptionToken"}),
    "GetRecord": ({"identifier", "metadataPrefix"}, set()),
}


class OAIError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class Record:
    identifier: str
    title: str
    creator: str
    description: str


_QUERY = """
SELECT ?expression ?expression_label ?author_title ?expression_description
{{
  <{wg}> <http://scta.info/property/hasExpression> ?expression .
  ?expression <http://purl.org/dc/elements/1.1/title> ?expression_label .
  ?expression <http://www.loc.gov/loc.terms/relators/AUT> ?expression_author .
  ?expression_author <http://purl.org/dc/elements/1.1/title> ?author_title .
  ?expression <http://purl.org/dc/elements/1.1/description> ?expression_description .
  ?expression <http://scta.info/property/shortId> ?expression_shortid .
}}
ORDER BY ?expression
"""


def records(work_group: str = WORK_GROUP) -> list[Record]:
    """The expressions of a work group that have everything a record needs (as the old query required)."""
    seen, out = set(), []
    for r in select(_QUERY.format(wg=SCTA + work_group)):
        if r["expression"] in seen:  # a second author or title: the old code repeated the record; keep the first
            continue
        seen.add(r["expression"])
        out.append(Record(r["expression"], r["expression_label"], r["author_title"], r["expression_description"]))
    return out


def find(identifier: str) -> Record:
    for r in records():
        if r.identifier == identifier:
            return r
    raise OAIError("idDoesNotExist", f"no record {identifier}")


# --- the response ---------------------------------------------------------------------------------

def _el(parent, tag, text=None, ns=OAI_NS, **attrs):
    e = etree.SubElement(parent, f"{{{ns}}}{tag}", attrs)
    if text is not None:
        e.text = text
    return e


def _dc(parent, rec: Record):
    dc = etree.SubElement(parent, f"{{{OAI_DC_NS}}}dc", nsmap={"oai_dc": OAI_DC_NS, "dc": DC_NS, "xsi": XSI_NS})
    dc.set(XSI_LOC, f"{OAI_DC_NS} http://www.openarchives.org/OAI/2.0/oai_dc.xsd")
    for tag, value in (("title", rec.title), ("creator", rec.creator), ("description", rec.description),
                       ("date", DATESTAMP), ("identifier", rec.identifier)):
        _el(dc, tag, value, ns=DC_NS)
    return dc


def _header(parent, rec: Record):
    h = _el(parent, "header")
    _el(h, "identifier", rec.identifier)
    _el(h, "datestamp", DATESTAMP)
    _el(h, "setSpec", "scta")
    return h


def _record(parent, rec: Record):
    r = _el(parent, "record")
    _header(r, rec)
    _dc(_el(r, "metadata"), rec)


def _day(value: str, name: str) -> date:
    """A from/until value. The repository's granularity is a day, so a time is a badArgument."""
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
    except ValueError:
        pass
    raise OAIError("badArgument", f"{name} must be a date YYYY-MM-DD (the repository's granularity), got {value!r}")


def _selected(args: dict[str, str]) -> list[Record]:
    if "resumptionToken" in args:
        raise OAIError("badResumptionToken", "this repository issues no resumption tokens")
    if args["metadataPrefix"] not in FORMATS:
        raise OAIError("cannotDisseminateFormat", f"unknown metadataPrefix {args['metadataPrefix']!r}")
    start = _day(args["from"], "from") if "from" in args else None
    end = _day(args["until"], "until") if "until" in args else None
    if start and end and start > end:
        raise OAIError("badArgument", "from is later than until")
    spec = args.get("set")
    if spec is not None:
        spec = SET_ALIASES.get(spec, spec)
        if spec not in SETS:
            raise OAIError("badArgument", f"unknown set {args['set']!r}")
    stamp = date.fromisoformat(DATESTAMP)
    if (start and stamp < start) or (end and stamp > end):
        raise OAIError("noRecordsMatch", "no records in that date range")
    recs = records(SETS[spec][2]) if spec else records()
    if not recs:
        raise OAIError("noRecordsMatch", "no records match")
    return recs


def _check(verb: str | None, args: dict[str, list[str]]) -> dict[str, str]:
    if verb not in VERBS:
        raise OAIError("badVerb", "missing verb" if verb is None else f"illegal verb {verb!r}")
    required, optional = VERBS[verb]
    repeated = [k for k, v in args.items() if len(v) > 1]
    if repeated:
        raise OAIError("badArgument", f"repeated argument: {', '.join(repeated)}")
    names = set(args)
    if "resumptionToken" in names and names - {"resumptionToken"}:
        raise OAIError("badArgument", "resumptionToken is an exclusive argument")
    if illegal := names - required - optional:
        raise OAIError("badArgument", f"illegal argument for {verb}: {', '.join(sorted(illegal))}")
    if "resumptionToken" not in names and (missing := required - names):
        raise OAIError("badArgument", f"missing argument for {verb}: {', '.join(sorted(missing))}")
    return {k: v[0] for k, v in args.items()}


def respond(params: list[tuple[str, str]], base_url: str, now: datetime | None = None) -> bytes:
    """The OAI-PMH response document for a request's (name, value) pairs, verb included."""
    now = now or datetime.now(timezone.utc)
    root = etree.Element(f"{{{OAI_NS}}}OAI-PMH", nsmap={None: OAI_NS, "xsi": XSI_NS})
    root.set(XSI_LOC, f"{OAI_NS} http://www.openarchives.org/OAI/2.0/OAI-PMH.xsd")
    _el(root, "responseDate", now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    request = _el(root, "request", base_url)

    grouped: dict[str, list[str]] = {}
    for k, v in params:
        grouped.setdefault(k, []).append(v)
    verbs = grouped.pop("verb", [None])
    verb = verbs[0] if len(verbs) == 1 else "repeated verb"

    try:
        args = _check(verb, grouped)
        for k, v in [("verb", verb), *args.items()]:
            request.set(k, v)
        _verb(root, verb, args, base_url)
    except OAIError as e:
        if e.code in ("badVerb", "badArgument"):  # the protocol: echo the arguments only if they were valid
            request.attrib.clear()
        _el(root, "error", e.message, code=e.code)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", pretty_print=True)


def _verb(root, verb: str, args: dict[str, str], base_url: str):
    if verb == "Identify":
        i = _el(root, "Identify")
        for tag, value in (("repositoryName", REPOSITORY_NAME), ("baseURL", base_url), ("protocolVersion", "2.0"),
                           ("adminEmail", ADMIN_EMAIL), ("earliestDatestamp", DATESTAMP),
                           ("deletedRecord", "transient"), ("granularity", "YYYY-MM-DD")):
            _el(i, tag, value)
    elif verb == "ListMetadataFormats":
        if "identifier" in args:
            find(args["identifier"])
        lm = _el(root, "ListMetadataFormats")
        for prefix, (schema, ns) in FORMATS.items():
            mf = _el(lm, "metadataFormat")
            _el(mf, "metadataPrefix", prefix)
            _el(mf, "schema", schema)
            _el(mf, "metadataNamespace", ns)
    elif verb == "ListSets":
        if "resumptionToken" in args:
            raise OAIError("badResumptionToken", "this repository issues no resumption tokens")
        ls = _el(root, "ListSets")
        for spec, (name, description, _wg) in SETS.items():
            s = _el(ls, "set")
            _el(s, "setSpec", spec)
            _el(s, "setName", name)
            dc = etree.SubElement(_el(s, "setDescription"), f"{{{OAI_DC_NS}}}dc",
                                  nsmap={"oai_dc": OAI_DC_NS, "dc": DC_NS, "xsi": XSI_NS})
            dc.set(XSI_LOC, f"{OAI_DC_NS} http://www.openarchives.org/OAI/2.0/oai_dc.xsd")
            _el(dc, "description", description, ns=DC_NS)
    elif verb == "GetRecord":
        if args["metadataPrefix"] not in FORMATS:
            raise OAIError("cannotDisseminateFormat", f"unknown metadataPrefix {args['metadataPrefix']!r}")
        rec = find(args["identifier"])
        _record(_el(root, "GetRecord"), rec)
    elif verb == "ListIdentifiers":
        recs = _selected(args)
        li = _el(root, "ListIdentifiers")
        for r in recs:
            _header(li, r)
    elif verb == "ListRecords":
        recs = _selected(args)
        lr = _el(root, "ListRecords")
        for r in recs:
            _record(lr, r)
