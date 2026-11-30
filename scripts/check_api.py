"""Check the corpus API's /texts against the legacy output (itself byte-identical to eXist, see parity.py).

    .venv/bin/python scripts/check_api.py canonical plaoulcommentary ...   # vs csv-canonical.xq?eid=
    .venv/bin/python scripts/check_api.py csv lectio1/critical/transcription ...   # vs /csv/<id>

With punctuation=strip, every paragraph's text should equal the legacy text, trimmed and with
'&' -> 'et', and the new API's '§' words left out (the word rule counts '§' as a word since 2026-11-29;
the legacy output drops it). Expected differences: paragraphs with no xml:id (ids not comparable), and nested <p>s,
which the new API doesn't list as separate units.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from scta_api import legacy, text  # noqa: E402
from scta_api.extract import Options  # noqa: E402
from scta_api.resolve import resolve  # noqa: E402


def legacy_rows(kind: str, the_id: str) -> list[tuple[str, str]]:
    # the legacy rules, but with '&' -> 'et' (csv-canonical.xq does that; csv.xq drops the '&')
    query = legacy._canonical_query if kind == "canonical" else legacy._csv_query
    targets = legacy._targets(the_id, legacy.sparql.select(query(the_id)))
    out = legacy._render(targets, Options(amp_to_et=True), "json")
    rows = []
    for line in out.splitlines():
        pid, _, rest = line.partition(",")
        body = rest.rsplit(", ", 1)[0]
        rows.append((pid, " ".join(body.split())))
    return rows


def check(kind: str, the_id: str) -> bool:
    res = resolve(the_id)
    new = text.units(res, text.TextOptions(punctuation=False)).units
    # '§' is a word in the new API (the word rule), dropped by the legacy rules: compare without it
    new_by_id = {u.id: " ".join(w for w in u.text.split() if w != "§") for u in new if not u.tmp_id}
    old = legacy_rows(kind, the_id)
    old_by_id = {pid: t for pid, t in old if not pid.startswith("tmp:")}
    only_old = old_by_id.keys() - new_by_id.keys()
    only_new = new_by_id.keys() - old_by_id.keys()
    differ = [k for k in old_by_id.keys() & new_by_id.keys() if old_by_id[k] != new_by_id[k]]
    ok = not only_old and not only_new and not differ
    order_same = [k for k, _ in old if k in new_by_id] == [u.id for u in new if u.id in old_by_id]
    print(f"{'OK   ' if ok else 'DIFF '} {the_id}: legacy={len(old)} new={len(new)} "
          f"only-legacy={len(only_old)} only-new={len(only_new)} text-differs={len(differ)} "
          f"order={'same' if order_same else 'DIFFERENT'}")
    for k in sorted(only_old)[:3]:
        print(f"    only legacy: {k}")
    for k in sorted(only_new)[:3]:
        print(f"    only new:    {k}")
    for k in differ[:2]:
        print(f"    {k}\n      legacy: {old_by_id[k][:200]}\n      new:    {new_by_id[k][:200]}")
    return ok


if __name__ == "__main__":
    kind, ids = sys.argv[1], sys.argv[2:]
    n = sum(check(kind, i) for i in ids)
    print(f"\n{n}/{len(ids)} OK")
