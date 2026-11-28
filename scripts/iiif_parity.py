"""Compare this app's IIIF output with the live scta.info, as parsed JSON.

    .venv/bin/python scripts/iiif_parity.py [PATH ...]      # default: a sample of every kind of route
    SCTA_NEW=http://localhost:8010 (default)
    SCTA_NEW_PREFIX=/api/iiif/v2 ...    # check the new paths instead of the /iiif alias (default /iiif)

Paths are given as scta.info has them (/iiif/...). The local origin and prefix are rewritten to
https://scta.info/iiif before comparing. Known deliberate differences
(docs/iiif.md) are reported as FIXED, not as failures:
- a codex manifest's image width (scta-site wrote the height);
- range labels that scta-site left null (a misspelt key in create_range2);
- notification timestamps.
"""

import json
import os
import sys

import httpx

OLD = "https://scta.info"
NEW = os.environ.get("SCTA_NEW", "http://localhost:8010")
NEW_PREFIX = os.environ.get("SCTA_NEW_PREFIX", "/iiif")

SAMPLE = [
    "/iiif/scta/collection", "/iiif/authors/collection", "/iiif/codices/collection",
    "/iiif/peter-plaoul/collection", "/iiif/sententiae/collection", "/iiif/plaoulcommentary/collection",
    "/iiif/codex/reims/manifest", "/iiif/plaoulcommentary/reims/manifest", "/iiif/pp-deFide/reims/manifest",
    "/iiif/plaoulcommentary/reims/ranges/toc/wrapper", "/iiif/plaoulcommentary/reims/supplement/ranges/toc",
    "/iiif/plaoulcommentary/reims/supplement/service/searchwithin",
    "/iiif/plaoulcommentary/reims/supplement/layer/transcription",
    "/iiif/plaoulcommentary/reims/service/searchwithin", "/iiif/plaoulcommentary/reims/layer/transcription",
    "/iiif/plaoulcommentary/reims/list/transcription/1r",
    "/iiif/plaoulcommentary/reims/notification/layer/transcription",
    "/iiif/iiif-presentation-context.jsonld",
]


def get(base, path):
    r = httpx.get(base + path, timeout=300)
    return r.status_code, r.text


def diffs(a, b, where="$", out=None):
    out = [] if out is None else out
    if type(a) is not type(b):
        out.append((where, a, b))
    elif isinstance(a, dict):
        for k in a.keys() | b.keys():
            if k not in a or k not in b:
                out.append((f"{where}.{k}", a.get(k, "<missing>"), b.get(k, "<missing>")))
            else:
                diffs(a[k], b[k], f"{where}.{k}", out)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append((f"{where}[len]", len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            diffs(x, y, f"{where}[{i}]", out)
    elif a != b:
        out.append((where, a, b))
    return out


def known(path, where, old, new):
    if where.endswith(".resource.width") and path.startswith("/iiif/codex/"):
        return True
    if where.endswith(".label") and old is None and new is not None:
        return True
    if where in ("$.updated", "$.published"):
        return True
    return False


def main(paths):
    failed = 0
    for path in paths:
        sa, ta = get(OLD, path)
        sb, tb = get(NEW, NEW_PREFIX + path.removeprefix("/iiif"))
        tb = tb.replace(NEW + NEW_PREFIX, OLD + "/iiif").replace(NEW, OLD)
        if sa != sb:
            print(f"DIFFERENT STATUS {sa}/{sb}  {path}")
            failed += 1
            continue
        try:
            a, b = json.loads(ta), json.loads(tb)
        except ValueError:
            print(("IDENTICAL " if ta == tb else "DIFFERENT (not JSON) ") + path)
            failed += ta != tb
            continue
        ds = diffs(a, b)
        real = [d for d in ds if not known(path, *d)]
        status = "IDENTICAL" if not ds else ("FIXED" if not real else "DIFFERENT")
        print(f"{status:9} {path}" + (f"  ({len(ds) - len(real)} known differences)" if ds and not real else ""))
        for w, x, y in real[:8]:
            print(f"    {w}: old={json.dumps(x)[:120]} new={json.dumps(y)[:120]}")
        failed += bool(real)
    print("PASS" if not failed else f"FAIL ({failed})")
    return failed


sys.exit(1 if main(sys.argv[1:] or SAMPLE) else 0)
