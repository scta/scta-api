"""IIIF Presentation 2 for the SCTA: collections, manifests, ranges, layers, annotation lists.

Ported from scta-site (`app.rb` /iiif routes, `lib/collections.rb`, `lib/manifests.rb`, `lib/ranges.rb`,
`lib/custom_functions.rb`, `lib/notifications.rb`). The output is the same JSON, built from the same SPARQL,
so viewers (Mirador at mirador.scta.info, LombardPress) and aggregators see no change; `scripts/iiif_parity.py`
checks it against the live scta.info. The few deliberate differences (bug fixes) are listed in `docs/iiif.md`
and marked FIX below.

`o` is a `Base`: the public origin ('https://scta.info' when deployed; `f"{o}"` gives it, for the logo) and
the IIIF prefix under it (`o.iiif`): https://scta.info/api/iiif/v2, or https://scta.info/iiif on the legacy
alias, which so gives scta-site's URLs unchanged. scta-site wrote 'https://scta.info' literally in manifests and
ranges, and the request's base URL in collections; here every IIIF URL is built from `o.iiif`.
IRIs that come from the graph (canvases, images, annotations) are passed through untouched.

Annotation lists and search come from the line index (`lines.py`), not eXist (since 2026-12-04; design:
docs/lines-redesign.md, step 4): a page's lines with their boxes and text (`line_list`), a page's whole text
(`page_list`), and IIIF Search API 1.0 within a codex or a manifestation (`search_within`). They are new
resources with no scta-site URL, so their URLs are always under /api/iiif/v2, also in what the legacy alias serves.
A codex not in the line index has no lists and no hits: its data is to be finished and exported, not worked around.
"""

import math
import re
from datetime import datetime, timezone
from urllib.parse import urlencode

from dataclasses import dataclass

import httpx

from . import lines, sparql


@dataclass(frozen=True)
class Base:
    origin: str  # https://scta.info
    path: str    # /api/iiif/v2, or /iiif (the legacy alias)

    @property
    def iiif(self) -> str:
        return self.origin + self.path

    def __str__(self) -> str:
        return self.origin

    def __format__(self, spec: str) -> str:  # f"{o}/logo.png"
        return format(self.origin, spec)

R = "http://scta.info/resource/"
P = "http://scta.info/property/"
DC = "http://purl.org/dc/elements/1.1/"
ATTRIBUTION = "Data provided by the Scholastic Commentaries and Texts Archive"
LICENSE = "https://creativecommons.org/publicdomain/zero/1.0/"
CONTEXT = "http://iiif.io/api/presentation/2/context.json"
SEARCH_CONTEXT = "http://iiif.io/api/search/1/context.json"
SERVICES = "/api/iiif/v2"   # where the line-index services live, whatever prefix served the manifest
SEARCH_PAGE = 100           # hits per page of search results

NotFound = sparql.NotFound


# --- helpers reproducing Ruby behaviour -----------------------------------------------------------

def to_i(v) -> int:
    """Ruby's String#to_i: the leading integer, 0 if none (nil.to_i is 0 too)."""
    m = re.match(r"\s*([+-]?\d+)", v or "")
    return int(m.group(1)) if m else 0


def rsplit_last(s: str | None, sep: str) -> str | None:
    """Ruby's `s.split(sep).last`: trailing empty fields are dropped; nil if nothing is left."""
    if not s:
        return None
    parts = s.split(sep)
    while parts and parts[-1] == "":
        parts.pop()
    return parts[-1] if parts else None


def uniq(rows: list[dict]) -> list[dict]:
    """Ruby's Array#uniq on query solutions: drop exact duplicates, keep the first, keep the order."""
    seen, out = set(), []
    for r in rows:
        k = tuple(sorted(r.items()))
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def last_seg(s: str) -> str:
    return s.split("/")[-1] if s else ""


def image_context(canvas: str) -> str:
    # scta-site's "temporary" rule for older image servers
    if "gallica.bnf.fr" in canvas or "iiif.lib.harvard.edu" in canvas:
        return "http://iiif.io/api/image/1/context.json"
    return "http://iiif.io/api/image/2/context.json"


def resource_type(the_id: str) -> str | None:
    """The short rdf:type of a resource ('person', 'workGroup', ...); NotFound if it has none."""
    rows = sparql.select(f"SELECT ?t {{ {sparql.iri(the_id)} a ?t }} LIMIT 1")
    if not rows:
        raise NotFound(the_id)
    return last_seg(rows[0]["t"])


# --- collections ---------------------------------------------------------------------------------

def collection(the_id: str, o: Base) -> dict:
    """/iiif/{id}/collection: chooses the kind of collection as scta-site did."""
    if the_id in ("authors", "scta"):
        return all_person_collection(o)
    if the_id == "codices":
        return all_codices_collection(o)
    t = resource_type(the_id)
    if t == "person":
        return person_collection(the_id, o)
    if t == "workGroup":
        return wg_collection(the_id, o)
    return expression_collection(the_id, o)


def wg_collection(wg: str, o: Base) -> dict:
    rows = sparql.select(f"""
  SELECT ?expression ?expression_shortid ?expression_label ?wg_label
  {{
    {sparql.iri(wg)} <{P}hasExpression> ?expression .
    {sparql.iri(wg)} <{DC}title> ?wg_label .
    ?expression <{DC}title> ?expression_label .
    ?expression <{P}shortId> ?expression_shortid .
  }}
  """)
    if not rows:
        raise NotFound(wg)
    return {"@id": f"{o.iiif}/{wg}/collection", "@type": "sc:Collection", "label": rows[0]["wg_label"],
            "collections": [{"@id": f"{o.iiif}/{r['expression_shortid']}/collection", "@type": "sc:Collection",
                             "label": r["expression_label"]} for r in rows]}


def official_manifest_url(codex: str) -> str:
    rows = sparql.select(f"""
  SELECT ?manifest
  {{
    {sparql.iri(codex)} <{P}hasCodexItem> ?icodex .
    ?icodex <{P}hasOfficialManifest> ?manifest .
  }}
  """)
    return rows[0]["manifest"] if rows else ""


def expression_collection(eid: str, o: Base) -> dict:
    rows = sparql.select(f"""
  SELECT ?m ?m_shortid ?m_label (COUNT(?surface) AS ?count)
  {{
    {sparql.iri(eid)} <{P}hasManifestation> ?m .
    ?m <{DC}title> ?m_label .
    ?m <{P}shortId> ?m_shortid .
    OPTIONAL
    {{
      ?m <{P}hasStructureItem> ?item .
      ?item <{P}isOnSurface> ?surface .
    }}
  }}
  GROUP BY ?m_shortid ?m ?m_label
  """)
    manifests = []
    for r in rows:
        if "critical" in r["m_shortid"]:  # born-digital editions have no images
            continue
        if to_i(r.get("count")) < 1:
            mid = official_manifest_url(last_seg(r["m_shortid"]))
            if mid == "http://localhost:3030/ds/data?default":
                # FIX: scta-site referred to an undefined variable here and answered 500 for the whole collection
                mid = f"{o.iiif}/{r['m_shortid']}/manifest"
        else:
            mid = f"{o.iiif}/{r['m_shortid']}/manifest"
        manifests.append({"@id": mid, "@type": "sc:Manifest", "label": r["m_label"]})
    return {"@id": f"{o.iiif}/{eid}/collection", "@type": "sc:Collection", "label": eid, "manifests": manifests}


def person_collection(pid: str, o: Base) -> dict:
    rows = sparql.select(f"""
  SELECT ?expression ?expression_title ?expression_short_id
  {{
    ?expression a <{R}expression> .
    ?expression <{P}level> '1' .
    ?expression <http://www.loc.gov/loc.terms/relators/AUT> {sparql.iri(pid)} .
    ?expression <{DC}title> ?expression_title .
    ?expression <{P}shortId> ?expression_short_id
  }}
  """)
    return {"@id": f"{o.iiif}/{pid}/collection", "@type": "sc:Collection", "label": pid,
            "collections": [{"@id": f"{o.iiif}/{r['expression_short_id']}/collection", "@type": "sc:Collection",
                             "label": r["expression_title"]} for r in rows]}


def all_person_collection(o: Base) -> dict:
    rows = sparql.select(f"""
  SELECT DISTINCT ?author ?author_short_id ?author_title
  {{
    ?expression <{P}level> '1' .
    ?expression <http://www.loc.gov/loc.terms/relators/AUT> ?author .
    ?author <{P}shortId> ?author_short_id .
    ?author <{DC}title> ?author_title .
  }}
  ORDER BY ?author_title
  """)
    return {"@id": f"{o.iiif}/authors/collection", "@type": "sc:Collection", "label": "SCTA Authors",
            "collections": [{"@id": f"{o.iiif}/{r['author_short_id']}/collection", "@type": "sc:Collection",
                             "label": r["author_title"]} for r in rows]}


def all_codices_collection(o: Base) -> dict:
    rows = sparql.select(f"""
  SELECT ?codex ?codexTitle ?codexItem ?manifest
  {{
    ?codex a <{R}codex> .
    ?codex <{P}hasCodexItem> ?codexItem .
    ?codex <{DC}title> ?codexTitle .
    ?codexItem <{P}hasOfficialManifest> ?manifest .
  }}
  ORDER BY ?codexTitle
  """)
    return {"@id": f"{o.iiif}/codices/collection", "@type": "sc:Collection", "label": "SCTA Codices",
            "manifests": [{"@id": r["manifest"], "@type": "sc:Manifest", "label": r["codexTitle"]} for r in rows]}


# --- manifests -----------------------------------------------------------------------------------

_IMAGE = f"""
    OPTIONAL{{
    ?canvas <http://iiif.io/api/presentation/2#hasImageAnnotations> ?bn .
    }}
    OPTIONAL{{
    ?canvas <http://www.shared-canvas.org/ns/hasImageAnnotations> ?bn .
    }}
    ?bn <http://www.w3.org/1999/02/22-rdf-syntax-ns#first> ?anno .
    ?anno <http://www.w3.org/ns/oa#hasBody> ?resource .
    ?resource <http://www.w3.org/2003/12/exif/ns#height> ?image_height .
    ?resource <http://www.w3.org/2003/12/exif/ns#width> ?image_width .
    ?resource <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> ?image_type .
    ?resource <{DC}format> ?image_format .
    OPTIONAL{{
      ?resource <http://rdfs.org/sioc/services#has_service> ?image_service .
    }}
    OPTIONAL{{
      ?resource <http://www.shared-canvas.org/ns/hasRelatedService> ?image_service .
    }}
    OPTIONAL{{
      ?image_service <http://usefulinc.com/ns/doap#implements> ?image_service_profile .
    }}
    OPTIONAL{{
      ?image_service <http://purl.org/dc/terms/conformsTo> ?image_service_profile .
    }}
"""
_SELECT = ("?surface ?surface_title ?isurface ?canvas ?canvas_label ?canvas_width ?canvas_height ?image_height "
           "?image_width ?image_type ?image_format ?image_service ?image_service_profile ?anno ?resource")


def _canvas(r: dict, label, other_content: list | None, int_size: bool = True, image_width_key: str = "image_width"):
    c = {
        "@id": r["canvas"],
        "@type": "sc:Canvas",
        "label": label,
        "height": to_i(r.get("canvas_height")) if int_size else r.get("canvas_height"),
        "width": to_i(r.get("canvas_width")) if int_size else r.get("canvas_width"),
        "images": [{
            "@id": r.get("anno"),
            "@type": "oa:Annotation",
            "motivation": "sc:painting",
            "on": r["canvas"],
            "resource": {
                "@id": r.get("resource"),
                "@type": "dctypes:Image",
                "format": r.get("image_format"),
                "height": to_i(r.get("image_height")),
                "width": to_i(r.get(image_width_key)),
                "service": {
                    "@context": image_context(r["canvas"]),
                    "@id": r.get("image_service"),
                    "profile": r.get("image_service_profile") or "http://iiif.io/api/image/2/level2.json",
                },
            },
        }],
    }
    if other_content is not None:
        c["otherContent"] = other_content
    return c


def codex_manifest(codex: str, o: Base) -> dict | str:
    """/iiif/codex/{codex}/manifest. With no surfaces in the graph, the codex's official manifest (fetched
    and returned as is, a str) if it has one, as scta-site did; else NotFound."""
    rows = sparql.select(f"""
  SELECT {_SELECT}
  {{
    {sparql.iri(codex)} <{P}hasSurface> ?surface .
    ?surface <{DC}title> ?surface_title .
    ?surface <{P}hasISurface> ?isurface .
    ?surface <{P}order> ?order .
    ?isurface <{P}hasCanvas> ?canvas .
    ?canvas <http://www.w3.org/2003/12/exif/ns#width> ?canvas_width .
    ?canvas <http://www.w3.org/2003/12/exif/ns#height> ?canvas_height .
    {_IMAGE}
  }}
  ORDER BY ?order
  """)
    if not rows:
        return official_manifest(codex, o)
    canvases, previous = [], ""
    for r in rows:
        if r["canvas"] != previous:  # two surfaces on one canvas (facing pages): one canvas
            other = [{"@id": page_list_url(_surface_id(r["surface"]), o), "@type": "sc:AnnotationList"}]
            # FIX: scta-site put the image's height in its width here
            canvases.append(_canvas(r, r.get("surface_title"), other))
        previous = r["canvas"]
    return {
        "@context": CONTEXT,
        "@id": f"{o.iiif}/codex/{codex}/manifest",
        "@type": "sc:Manifest",
        "label": codex,
        "description": "Manifest Description",
        "license": LICENSE,
        "service": search_service(f"{services(o).iiif}/codex/{codex}/search"),
        "sequences": [_sequence(f"{o.iiif}/codex/{codex}/sequence/normal", canvases)],
    }


def official_manifest(codex: str, o: Base) -> str:
    url = official_manifest_url(codex)
    # scta-site fetched any official manifest URL once; one pointing back at scta.info's own codex manifest
    # would loop, and it guarded against that with an attempt counter. Same effect here.
    if not url.startswith(("http://", "https://")) or re.search(r"/iiif/(v\d+/)?codex/", url) and "scta.info" in url:
        raise NotFound(codex)
    try:
        r = httpx.get(url, timeout=30, follow_redirects=True)
        r.raise_for_status()
    except httpx.HTTPError:
        raise NotFound(codex) from None
    return r.text


def _sequence(sid: str, canvases: list) -> dict:
    return {"@context": CONTEXT, "@id": sid, "@type": "sc:Sequence", "label": "Current page order",
            "viewingDirection": "left-to-right", "viewingHint": "paged", "canvases": canvases}


def expression_manifest(mid: str, o: Base) -> dict:
    """/iiif/{expression}/{manifestation}/manifest: the pages of one manifestation, with its table of contents."""
    rows = uniq(sparql.select(f"""SELECT {_SELECT}
 {{
   {sparql.iri(mid)} <{P}hasStructureItem> ?item .
   ?item <{P}isOnSurface> ?surface .
   ?surface <{DC}title> ?surface_title .
   ?surface <{P}hasISurface> ?isurface .
   ?surface <{P}order> ?order .
   ?isurface <{P}hasCanvas> ?canvas .
   ?canvas <http://www.w3.org/2000/01/rdf-schema#label> ?canvas_label .
   ?canvas <http://www.w3.org/2003/12/exif/ns#width> ?canvas_width .
   ?canvas <http://www.w3.org/2003/12/exif/ns#height> ?canvas_height .
   {_IMAGE}
 }}
 ORDER BY ?order"""))
    canvases, previous = [], ""
    for r in rows:
        if r["canvas"] != previous:
            surface = r["surface"].split("/resource/")[-1]
            other = [{"@id": line_list_url(surface, o), "@type": "sc:AnnotationList", "label": "by line"}]
            canvases.append(_canvas(r, r.get("surface_title"), other))
        previous = r["canvas"]
    return {
        "@context": CONTEXT,
        "@id": f"{o.iiif}/{mid}/manifest",
        "@type": "sc:Manifest",
        "label": mid,
        "description": "Manifest Description",
        "license": LICENSE,
        "service": search_service(f"{services(o).iiif}/{mid}/search"),
        "sequences": [_sequence(f"{o.iiif}/{mid}/sequence/normal", canvases)],
        "structures": ranges(mid, o),
    }


def custom_manifest(shortid: str, o: Base) -> dict:
    """/iiif/custom/{id}/manifest: every page holding an instance of {id} (e.g. a person or work quoted)."""
    if shortid == "marginalNote":
        line = (f"?quote <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{R}marginalNote> .\n"
                f"           ?quote <{P}isPartOfStructureBlock> ?paragraph_manifestation .\n"
                f"           ?paragraph_manifestation <{P}isManifestationOf> ?paragraph .")
    else:
        line = (f"?quote <{P}isInstanceOf> {sparql.iri(shortid)} .\n"
                f"            ?quote <{P}isPartOfStructureBlock> ?paragraph .")
    rows = uniq(sparql.select(f"""
  SELECT ?top_level ?top_level_title {_SELECT}
  {{
    ?quote <{P}structureType> <{R}structureElement> .
  \t{line}
    ?paragraph <{P}isPartOfTopLevelExpression> ?top_level .
    ?top_level <{DC}title> ?top_level_title .
  \t?paragraph <{P}hasManifestation> ?manifestation .
    ?manifestation <{P}isOnSurface> ?surface .
    ?surface <{DC}title> ?surface_title .
    ?surface <{P}hasISurface> ?isurface .
    ?surface <{P}order> ?order .
    ?isurface <{P}hasCanvas> ?canvas .
    ?canvas <http://www.w3.org/2000/01/rdf-schema#label> ?canvas_label .
    ?canvas <http://www.w3.org/2003/12/exif/ns#width> ?canvas_width .
    ?canvas <http://www.w3.org/2003/12/exif/ns#height> ?canvas_height .
    {_IMAGE}
  }}
  ORDER BY ?top_level
  """))
    # scta-site wrote canvas height/width here unconverted, as strings
    canvases = [_canvas(r, f"{r.get('canvas_label', '')} - {r.get('top_level_title', '')}", None, int_size=False)
                for r in rows]
    return {
        "@context": CONTEXT,
        "@id": f"{o.iiif}/custom/manifest",
        "@type": "sc:Manifest",
        "label": f"custom query generated manifest for {shortid}",
        "description": f"custom query generated manifest showing canvases with instances of {R}{shortid}",
        "license": LICENSE,
        "sequences": [_sequence(f"{o.iiif}/custom/sequence/normal", canvases)],
    }


# --- ranges (table of contents) --------------------------------------------------------------------

def _range(o, mid, rid, rtype_fields: dict, desc_name: str) -> dict:
    return {"@id": rid, **rtype_fields, "attribution": ATTRIBUTION,
            "description": f"A range for Sentences Commentary {desc_name}",
            "logo": f"{o}/logo.png", "license": LICENSE}


def ranges(mid: str, o: Base) -> list[dict]:
    """scta-site's create_range: a manifestation of a work divided into top divisions (books) and items.
    Falls back to `ranges_toplevel` (create_range2), then `ranges_division` (create_range3)."""
    rows = sparql.select(f"""
  SELECT ?wrapper_title ?topdivision ?topdivision_title ?item ?item_expression ?order ?title ?longTitle ?witness ?canvas ?surface_order
  {{
    {sparql.iri(mid)} <{P}isManifestationOf> ?wrapper_expression.
    ?wrapper_expression <{DC}title> ?wrapper_title .
    {sparql.iri(mid)} <http://purl.org/dc/terms/hasPart> ?topdivision .
    ?topdivision <{P}isManifestationOf> ?topdivision_expression .
    ?topdivision_expression <{DC}title> ?topdivision_title .
    ?topdivision <{P}hasStructureItem> ?item .
    ?item <{P}isManifestationOf> ?item_expression .
    ?item_expression <{P}totalOrderNumber> ?order .
    ?item_expression <{DC}title> ?title .
    ?item_expression <{P}longTitle> ?longTitle .
    ?item <{P}isOnSurface> ?surface .
    ?surface <{P}order> ?surface_order .
    ?surface <{P}hasISurface> ?isurface .
    ?isurface <{P}hasCanvas> ?canvas
  }}
  ORDER BY ?order ?surface_order
  """)
    if not rows:
        return ranges_toplevel(mid, o)
    return _division_ranges(rows, mid, o, "longTitle")


def _division_ranges(rows: list[dict], mid: str, o: Base, title_key: str) -> list[dict]:
    """The shared body of create_range and create_range3 (they differ only in the query and the label field)."""
    base = f"{o.iiif}/{mid}/range"
    msname = last_seg(mid)
    topdivisions = list(dict.fromkeys((r["topdivision"], r.get("topdivision_title")) for r in rows))
    items = list(dict.fromkeys((r["item"], r.get("title"), r.get(title_key), r["topdivision"],
                                r.get("topdivision_title")) for r in rows))
    sets = [([r for r in rows if r["item"] == item], label, top, top_title)
            for item, _title, label, top, top_title in items]

    top_ids, item_ranges = [], []
    for r_i, (top_id, _top_title) in enumerate(topdivisions, 1):
        top_ids.append(f"{base}/r1-{r_i}")
        # scta-site numbered an item by its position among *all* items, not within its division
        for n, (rs, label, item_top, item_top_title) in enumerate(sets, 1):
            if item_top == top_id:
                item_ranges.append({"top": f"{base}/r1-{r_i}", "id": f"{base}/r1-{r_i}-{n}", "set": rs,
                                    "label": label, "top_title": item_top_title})

    out = [_range(o, mid, f"{base}/r1", {"@type": "sc:Range", "label": rows[0].get("wrapper_title"),
                                          "viewingHint": "top", "ranges": top_ids}, mid)]
    for r_i, (_top_id, top_title) in enumerate(topdivisions, 1):
        out.append(_range(o, mid, f"{base}/r1-{r_i}", {
            "within": f"{base}/r1", "@type": "sc:Range", "label": top_title,
            "ranges": [ir["id"] for ir in item_ranges if ir["top"] == f"{base}/r1-{r_i}"]}, mid))
    for ir in item_ranges:
        label = rsplit_last(ir["label"], f"{ir['top_title'] or ''}, ")
        out.append(_range(o, mid, ir["id"], {
            "within": ir["top"], "@type": "sc:Range", "label": label,
            "canvases": [r.get("canvas", "") for r in ir["set"]]}, msname))
    return out


def ranges_toplevel(mid: str, o: Base) -> list[dict]:
    """scta-site's create_range2: a work without top divisions, from its collection and item levels."""
    base = f"{o.iiif}/{mid}/range"
    rows = sparql.select(f"""
  SELECT ?expression ?expression_title ?level ?part ?part_title ?part_longTitle ?part_order ?part_level ?canvas ?part_child ?part_child_order ?part_parent ?part_order ?part_child_longTitle ?surface_order
  {{
    {sparql.iri(mid)} <{P}isManifestationOf> ?expression .
    ?expression <{DC}title> ?expression_title .
  \t?expression <{P}level> ?level .
  \t?part <{P}isPartOfTopLevelExpression> ?expression .
    ?part <{P}totalOrderNumber> ?part_order .
    ?part <{P}structureType> ?structureType .
    ?part <{DC}title> ?part_title .
    ?part <{P}longTitle> ?part_longTitle .
    FILTER (?structureType = <{R}structureCollection> || ?structureType =  <{R}structureItem>)
      ?part <{P}level> ?part_level .
    OPTIONAL{{
\t     ?part <http://purl.org/dc/terms/isPartOf> ?part_parent .
\t    }}
    OPTIONAL{{
      ?part <http://purl.org/dc/terms/hasPart> ?part_child .
      FILTER (?structureType = <{R}structureCollection> || ?structureType =  <{R}structureItem>)
      ?part_child <{P}longTitle> ?part_child_longTitle .
      ?part_child <{P}totalOrderNumber> ?part_child_order .
    }}
    OPTIONAL{{
      ?part <{P}hasManifestation> ?part_manifestation .
      ?part_manifestation <{P}isPartOfTopLevelManifestation> {sparql.iri(mid)} .
      ?part_manifestation <{P}isOnSurface> ?surface .
      ?surface <{P}order> ?surface_order .
      ?surface <{P}hasISurface> ?isurface .
      ?isurface <{P}hasCanvas> ?canvas
    }}
  }}
 ORDER BY ?part_order ?part_child_order ?surface_order""")
    if not rows:
        return ranges_division(mid, o)

    groups = []
    for part in dict.fromkeys(r["part"] for r in rows):
        mine = [r for r in rows if r["part"] == part]
        last = mine[-1]
        groups.append({
            "part": part,
            "children": [(r.get("part_child", ""), r.get("part_child_order")) for r in mine],
            "canvases": [c for c in dict.fromkeys(r.get("canvas", "") for r in mine) if c],
            "parent": last.get("part_parent", ""),
            "level": last.get("part_level", ""),
            "title": last.get("part_title", ""),
        })

    out = []
    for g in groups:
        rid, parent = last_seg(g["part"]), last_seg(g["parent"])
        if g["children"][0][0] != "":
            # one entry per query row, duplicates included, sorted by the children's order (as scta-site did)
            children = sorted(g["children"], key=lambda c: c[1] or "")
            out.append(_range(o, mid, f"{base}/{rid}", {
                "within": f"{base}/{parent}", "@type": "sc:Range",
                # FIX: scta-site read a misspelt key here (part_itle), so every such label was null
                "label": g["title"],
                "ranges": [f"{base}/{last_seg(c[0])}" for c in children]}, mid))
        elif g["canvases"]:  # an item with no pages in this manifestation gets no range
            out.append(_range(o, mid, f"{base}/{rid}", {
                "within": f"{base}/{parent}", "@type": "sc:Range", "label": g["title"],
                "canvases": g["canvases"]}, mid))
    top = [f"{base}/{last_seg(g['part'])}" for g in groups if g["level"] == "2"]
    out.append(_range(o, mid, f"{base}/{last_seg(rows[0]['expression'])}", {
        "@type": "sc:Range", "label": rows[0].get("expression_title"), "viewingHint": "top", "ranges": top}, mid))
    return out


def ranges_division(mid: str, o: Base) -> list[dict]:
    """scta-site's create_range3: a manifestation of a part below the top level (e.g. one book)."""
    rows = sparql.select(f"""
  SELECT ?wrapper_title ?topdivision ?topdivision_title ?item ?item_expression ?order ?title ?witness ?canvas ?surface_order
  {{
    {sparql.iri(mid)} <{P}isPartOfTopLevelManifestation> ?topLevelManifestation .
    ?topLevelManifestation <http://purl.org/dc/terms/hasPart> ?topdivision .
    ?topdivision <{P}shortId> '{mid}' .
    ?topdivision <{P}isManifestationOf> ?wrapper_expression .
    ?wrapper_expression <{DC}title> ?wrapper_title .
    ?topdivision <{P}isManifestationOf> ?topdivision_expression .
    ?topdivision_expression <{DC}title> ?topdivision_title .
    ?topdivision <{P}hasStructureItem> ?item .
    ?item <{P}isManifestationOf> ?item_expression .
    ?item_expression <{P}totalOrderNumber> ?order .
    ?item_expression <{DC}title> ?title .
    ?item <{P}isOnSurface> ?surface .
    ?surface <{P}order> ?surface_order .
    ?surface <{P}hasISurface> ?isurface .
    ?isurface <{P}hasCanvas> ?canvas
  }}
  ORDER BY ?order ?surface_order
  """)
    return _division_ranges(rows, mid, o, "title") if rows else []


def toc_wrapper(mid: str, o: Base) -> dict:
    return {"@id": f"{o.iiif}/{mid}/ranges/toc/wrapper", "@type": "sc:Range", "label": mid,
            "viewingHint": "wrapper", "attribution": ATTRIBUTION,
            "description": f"A range list for Sentences Commentary {mid}", "logo": f"{o}/logo.png",
            "license": LICENSE, "ranges": ranges(mid, o)}


# --- layers, annotation lists, search, supplements, notifications ----------------------------------

def searchwithin(mid: str, o: Base) -> dict:
    return search_service(f"{services(o).iiif}/{mid}/search")


def transcription_layer(mid: str, o: Base) -> dict:
    rows = sparql.select(f"""
          SELECT ?canvas ?surface_title ?order ?surface
          {{
          {sparql.iri(mid)} <{P}hasStructureItem> ?item .
          ?item <{P}isManifestationOf> ?item_expression .
          ?item_expression <{DC}title> ?title .
          ?item <{P}isOnSurface> ?surface .
          ?surface <{DC}title> ?surface_title .
          ?surface <{P}order> ?order .
          ?surface <{P}hasISurface> ?isurface .
          ?isurface <{P}hasCanvas> ?canvas .
        }}
          ORDER BY ?order
          """)
    lists = list({(page_list_url(_surface_id(r["surface"]), o), r["canvas"]): None for r in rows})
    return {"@context": CONTEXT, "@id": f"{o.iiif}/{mid}/layer/transcription", "@type": "sc:Layer",
            "label": "Diplomatic Transcription", "attribution": ATTRIBUTION,
            "description": f"Transcription layer published by the Sentences Commentary {mid}",
            "logo": f"{o}/logo.png", "license": LICENSE,
            "otherContent": [{"@id": i, "sc:forCanvas": c} for i, c in lists]}


def transcription_list(expressionpart: str, manifestationpart: str, folio: str, o: Base) -> dict:
    """/iiif/{e}/{m}/list/transcription/{folio}: one annotation per paragraph zone on a page."""
    mid = f"{expressionpart}/{manifestationpart}"
    f = sparql.iri(f"{manifestationpart}/{folio}")
    rows = sparql.select(f"""SELECT ?x ?y ?w ?h ?position ?paragraph ?plaintext ?canvasid ?pnumber
          {{
          ?zone <{P}isPartOfSurface> {f} .
          {f} <{P}hasISurface> ?isurface .
          ?isurface <{P}hasCanvas> ?canvasid .
          ?zone <{P}ulx> ?x .
          ?zone <{P}uly> ?y .
          ?zone <{P}width> ?w .
          ?zone <{P}height> ?h .
          ?zone <{P}position> ?position .
          ?paragraphManifestation <{P}isOnZone> ?zone  .
          ?paragraphManifestation <{P}isManifestationOf> ?paragraphExpression .
          ?paragraphManifestation <{P}hasCanonicalTranscription> ?paragraph.
          ?paragraphExpression <{P}paragraphNumber> ?pnumber .
          ?paragraph <{P}plaintext> ?plaintext .
          }}
          ORDER BY ?pnumber ?position
          """)
    annotations = []
    for r in rows:
        pid = r["paragraph"].split("/resource/")[-1]
        try:
            text = httpx.get(r["plaintext"], timeout=30, follow_redirects=True).text
        except httpx.HTTPError:
            text = ""
        annotations.append({
            "@type": "oa:Annotation",
            "@id": f"{o.iiif}/{mid}/annotation/{pid}/{r['position']}",
            "motivation": "sc:painting",
            "resource": {"@id": r["plaintext"], "@type": "dctypes:Text",
                         "chars": f"{text}</br> Metadata avaialble for this paragraph here: "
                                  f"<a href='{r['paragraph']}'>{r['paragraph']}</a>.",
                         "format": "text/html"},
            "on": f"{r['canvasid']}#xywh={r['x']},{r['y']},{r['w']},{r['h']}",
        })
    return {"@context": "http://iiif.io/api/presentation/2/context.jsonld",
            "@id": f"{o.iiif}/{mid}/list/{folio}", "@type": "sc:AnnotationList",
            "within": {"@id": f"{o.iiif}/{mid}/layer/transcription", "@type": "sc:Layer",
                       "label": "Diplomatic Transcription"},
            "resources": annotations}


SUPPLEMENT_TYPES = {"ranges/toc": "rangelist", "service/searchwithin": "searchwithin",
                    "layer/transcription": "layerTranscription"}


def supplement(mid: str, kind: str, o: Base) -> dict:
    rows = sparql.select(f"SELECT ?manifestOfficial {{ {sparql.iri(mid)} <{P}manifestOfficial> ?manifestOfficial . }}")
    manifest = rows[0]["manifestOfficial"] if rows else f"{o.iiif}/{mid}/manifest"
    common = {"within": [manifest], "viewingHint": "http://iiif.io/api/services/webmention/discard",
              "attribution": ATTRIBUTION}
    tail = {"logo": f"{o}/logo.png", "license": LICENSE}
    if kind == "rangelist":
        return {"@id": f"{o.iiif}/{mid}/supplement/ranges/toc", "@type": "sc:supplement",
                "profile": "http://iiif.io/api/0.1/supplement/ranges", **common,
                "description": f"A range list for Sentences Commentary {mid}", **tail, "ranges": ranges(mid, o)}
    if kind == "searchwithin":
        return {"@id": f"{o.iiif}/{mid}/supplement/search/searchwithin", "@type": "sc:supplement",
                "profile": "http://iiif.io/api/0.1/supplement/service", **common,
                "description": f"A search within service for Sentences Commentary {mid}", **tail,
                "service": searchwithin(mid, o)}
    return {"@id": f"{o.iiif}/{mid}/supplement/layer/transcription", "@type": "sc:supplement",
            "profile": "http://iiif.io/api/0.1/supplement/layer", **common,
            "description": f"Layers published by the Sentences Commentary {mid}", **tail,
            "layer": f"{o.iiif}/{mid}/layer/transcription"}


def _ruby_utc_now() -> str:
    # Ruby's Time#to_json: "2026-11-27 21:32:33 UTC"
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def notification(mid: str, kind: str, o: Base) -> dict:
    rows = sparql.select(f"""
          SELECT ?manifestOfficial
          {{
          {sparql.iri(mid)} <{P}hasStructureItem> ?item .
          ?item <{P}isOnSurface> ?surface .
          ?codex <{P}hasSurface> ?surface .
          ?codex <{P}hasCodexItem> ?codexItem .
          ?codexItem <{P}hasOfficialManifest> ?manifestOfficial .
          }}
          """)
    manifest = rows[0]["manifestOfficial"] if rows else f"{o.iiif}/{mid}/manifest"
    now = _ruby_utc_now()
    if kind == "rangelist":
        return {"@context": "https://iiif.io/api/presentation/2/context.json", "@type": "Announce",
                "motivation": "supplementing", "published": now,
                "actor": {"@id": o.origin, "label": "SCTA"}, "target": manifest,
                "object": {"@id": f"{o.iiif}/{mid}/ranges/toc/wrapper", "@type": "sc:Range",
                           "attribution": ATTRIBUTION, "description": f"A Table of Contents for {mid}",
                           "license": "https://creativecommons.org/licenses/by-sa/4.0/", "logo": f"{o}/logo.png"}}
    if kind == "searchwithin":
        return {"@id": f"{o.iiif}/{mid}/notification/service/searchwithin", "@type": "Announce",
                "target": [manifest], "source": "http://scta.info", "updated": now,
                "object": f"{o.iiif}/{mid}/service/searchwithin"}
    return {"@id": f"{o.iiif}/{mid}/notification/layer/transcription", "@type": "Announce",
            "target": [manifest], "source": "http://scta.info", "updated": now,
            "object": f"{o.iiif}/{mid}/layer/transcription"}


# --- annotation lists and search from the line index -----------------------------------------------

def services(o: Base) -> Base:
    """The base of the line-index services: always /api/iiif/v2 (they have no legacy URL)."""
    return Base(o.origin, SERVICES)


def _surface_id(surface_iri: str) -> str:
    """http://scta.info/resource/cod-x/1r -> cod-x/1r"""
    return surface_iri.split("/resource/")[-1]


def line_list_url(surface: str, o: Base) -> str:
    codex, page = surface.split("/", 1)
    return f"{services(o).iiif}/codex/{codex}/list/lines/{page}"


def page_list_url(surface: str, o: Base) -> str:
    codex, page = surface.split("/", 1)
    return f"{services(o).iiif}/codex/{codex}/list/page/{page}"


def search_service(url: str) -> dict:
    return {"@context": SEARCH_CONTEXT, "@id": url, "profile": "http://iiif.io/api/search/1/search",
            "label": "Search within this manifest"}


def _line_annotation(line: dict, canvas: str, o: Base) -> dict:
    """One line as an annotation on its canvas. Its id carries the line's number (<codex>/<page>/<n>): clients
    find a line by it, never by its position in a list (a line with no box is left out of lists)."""
    codex, page, n = line["id"].rsplit("/", 2)
    x, y, w, h = line["box"]
    label = f"{page}" + (f", column {line['column']}" if line.get("column") else "") + f", line {n}"
    return {"@id": f"{services(o).iiif}/codex/{codex}/annotation/{page}/{n}", "@type": "oa:Annotation",
            "motivation": "sc:painting", "label": label,
            "resource": {"@type": "cnt:ContentAsText", "format": "text/plain", "chars": line["text"]},
            "on": f"{canvas}#xywh={x},{y},{w},{h}"}


def line_list(codex: str, page: str, o: Base) -> dict:
    """/codex/{codex}/list/lines/{page}: the page's lines that have a box and text, in order, one annotation each."""
    with lines.connect() as db:
        s = lines.surface(db, codex, page)
    if not s["canvas"]:
        raise lines.NotFound(f"{codex}/{page} has no canvas in the graph")
    return {"@context": CONTEXT, "@id": line_list_url(f"{codex}/{page}", o), "@type": "sc:AnnotationList",
            "label": f"{codex} {page}, by line",
            "resources": [_line_annotation(l, s["canvas"], o) for l in s["lines"] if l["box"] and l["text"]]}


def page_list(codex: str, page: str, o: Base) -> dict:
    """/codex/{codex}/list/page/{page}: the page's whole text (its lines, one per line) as one annotation on the
    canvas. From the TEI, so a page with text but no coordinates yet has it too."""
    with lines.connect() as db:
        s = lines.surface(db, codex, page)
    if not s["canvas"]:
        raise lines.NotFound(f"{codex}/{page} has no canvas in the graph")
    text = "\n".join(l["text"] for l in s["lines"] if l["text"])
    resources = [{"@id": f"{services(o).iiif}/codex/{codex}/annotation/{page}", "@type": "oa:Annotation",
                  "motivation": "sc:painting", "label": f"{page}, transcription",
                  "resource": {"@type": "cnt:ContentAsText", "format": "text/plain", "chars": text},
                  "on": s["canvas"]}] if text else []
    return {"@context": CONTEXT, "@id": page_list_url(f"{codex}/{page}", o), "@type": "sc:AnnotationList",
            "label": f"{codex} {page}, transcription", "resources": resources}


def search_within(q: str, page: int, o: Base, codex: str | None = None, manifestation: str | None = None,
                  ignored: list[str] | None = None) -> dict:
    """IIIF Search API 1.0 within a codex (/codex/{codex}/search) or a manifestation (/{e}/{m}/search): the lines
    whose text matches q (the corpus search's syntax), with boxes, SEARCH_PAGE a page; page counts from 1."""
    if page < 1:
        raise ValueError("page counts from 1")
    base = f"{services(o).iiif}/codex/{codex}/search" if codex else f"{services(o).iiif}/{manifestation}/search"
    url = lambda p: f"{base}?{urlencode({'q': q, 'page': p})}"  # noqa: E731
    with lines.connect() as db:
        r = lines.search_lines(db, q, codex, limit=SEARCH_PAGE, offset=(page - 1) * SEARCH_PAGE,
                               manifestation=manifestation, boxed=True)
    last = max(1, math.ceil(r["total"] / SEARCH_PAGE))
    out = {"@context": SEARCH_CONTEXT, "@id": url(page), "@type": "sc:AnnotationList",
           "within": {"@type": "sc:Layer", "total": r["total"], "first": url(1), "last": url(last)},
           "startIndex": (page - 1) * SEARCH_PAGE,
           "resources": [_line_annotation(l, l["canvas"], o) for l in r["results"] if l["canvas"]]}
    if page < last:
        out["next"] = url(page + 1)
    if page > 1:
        out["prev"] = url(page - 1)
    if ignored:
        out["ignored"] = ignored
    return out
