"""Compare this service's legacy CSV output with what exist.scta.info returns.

    .venv/bin/python scripts/parity.py csv lectio1/critical/transcription ...
    .venv/bin/python scripts/parity.py canonical plaoulcommentary ...

Rows are compared by paragraph id (rows whose id eXist generated, `tmp:...`, are compared by
position). Differences can come from the code *or* from the data: the local scta-texts clones may
not match the copy eXist has.
"""

import difflib
import sys
from pathlib import Path

import re

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from scta_text_service import config, legacy  # noqa: E402


_TMP = re.compile(r"^tmp:[^,]*,", re.M)


def fetch_exist(kind: str, the_id: str) -> str:
    if kind == "csv":
        url, params = f"{config.EXIST_BASE}/csv/{the_id}", {}
    else:
        url, params = f"{config.EXIST_BASE}/doc/csv-canonical.xq", {"eid": the_id}
    r = httpx.get(url, params=params, timeout=300)
    r.raise_for_status()
    return r.text


def rows(text: str) -> dict[str, str]:
    out = {}
    for n, line in enumerate(text.splitlines()):
        pid, _, rest = line.partition(",")
        out[f"#{n}" if pid.startswith("tmp:") else pid] = rest
    return out


def compare(kind: str, the_id: str) -> bool:
    theirs = fetch_exist(kind, the_id)
    try:
        ours = legacy.csv(the_id) if kind == "csv" else legacy.csv_canonical(the_id)
    except Exception as e:  # noqa: BLE001
        print(f"ERROR      {the_id}  {type(e).__name__}: {e}")
        return False
    if theirs == ours:
        print(f"IDENTICAL  {the_id}  ({len(theirs.splitlines())} rows)")
        return True
    if _TMP.sub("tmp,", theirs) == _TMP.sub("tmp,", ours):
        print(f"IDENTICAL* {the_id}  ({len(theirs.splitlines())} rows; only eXist's generated tmp: ids differ)")
        return True
    a, b = rows(theirs), rows(ours)
    only_a, only_b = a.keys() - b.keys(), b.keys() - a.keys()
    differ = [k for k in a.keys() & b.keys() if a[k] != b[k]]
    order_only = not only_a and not only_b and not differ
    print(f"{'ORDER ONLY' if order_only else 'DIFFERENT '} {the_id}  exist={len(a)} ours={len(b)} "
          f"only-exist={len(only_a)} only-ours={len(only_b)} text-differs={len(differ)}")
    for k in differ[:3]:
        print(f"  {k}:")
        for line in difflib.ndiff([a[k]], [b[k]]):
            if line[0] in "?+-":
                print("    " + line[:300])
    for k in sorted(only_a)[:3]:
        print(f"  only in exist: {k}")
    for k in sorted(only_b)[:3]:
        print(f"  only ours:     {k}")
    return order_only


if __name__ == "__main__":
    kind, ids = sys.argv[1], sys.argv[2:]
    ok = sum(compare(kind, i) for i in ids)
    print(f"\n{ok}/{len(ids)} match")
