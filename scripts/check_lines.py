"""Compare a line index (lines_index.py) with the old joined files, simpleXmlCoordinates (eXist's line data).

    .venv/bin/python scripts/check_lines.py LINES.sqlite [cod-x ...] [--old DIR] [--samples 5]

For each codex and each line in both: is the text the same (compared on letters only, lower case, so spacing and
punctuation don't count), and is the box the same (the line's own corners: topLeft/bottomRight, as convert.py
measured them; equal only where the page image wasn't scaled to the served image)? Prints counts per codex and a
few differing lines. The old text came from eXist's folio-lines-xml.xq (or lineTextFromTei.py) at the time the
files were made, so a difference can be a TEI correction made since, or a different text rule (the old one kept
abbr and expan both, and dropped head).
"""

import argparse
import re
import sqlite3
from pathlib import Path

from lxml import etree

NEW = "{http://new}"
DEFAULT_OLD = Path.home() / "Projects/scta/scta-coordinates-raw/output/simpleXmlCoordinates"
_LETTERS = re.compile(r"[^\w]|_|\d")


def norm(text: str) -> str:
    return _LETTERS.sub("", text.lower())


def old_lines(path: Path) -> dict[int, tuple[str, tuple[int, int, int, int] | None]]:
    out = {}
    for line in etree.parse(str(path)).getroot().iter(NEW + "line"):
        if line.findtext(NEW + "column") == "imageregions":
            continue
        n = int(line.findtext(NEW + "lineNumber"))
        tl, br = line.findtext(NEW + "topLeft"), line.findtext(NEW + "bottomRight")
        box = None
        if tl and br:
            (x1, y1), (x2, y2) = (map(int, tl.split(",")), map(int, br.split(",")))
            box = (x1, y1, x2, y2)
        out[n] = (line.findtext(NEW + "text") or "", box)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("index", type=Path)
    ap.add_argument("codex", nargs="*")
    ap.add_argument("--old", type=Path, default=DEFAULT_OLD)
    ap.add_argument("--samples", type=int, default=3)
    a = ap.parse_args()
    db = sqlite3.connect(a.index)
    codices = a.codex or [r[0] for r in db.execute("SELECT DISTINCT codex FROM surface ORDER BY codex")]
    print("codex          compared  same-text  same-box  only-new-text  only-old-text")
    for codex in codices:
        folder = a.old / codex
        if not folder.is_dir():
            print(f"{codex:14} no old files")
            continue
        compared = same_text = same_box = only_new = only_old = 0
        samples = []
        for key, page in db.execute("SELECT key, page FROM surface WHERE codex = ? ORDER BY ord, page", (codex,)):
            f = folder / f"{page}.xml"
            if not f.exists():
                continue
            old = old_lines(f)
            texts = {}
            for n, text in db.execute("SELECT n, text FROM line_text WHERE surface = ? ORDER BY n, witness", (key,)):
                texts[n] = (texts[n] + " " + text) if n in texts else text
            boxes = {n: (x, y, x + w, y + h) for n, x, y, w, h in
                     db.execute("SELECT n, x, y, w, h FROM line WHERE surface = ?", (key,))}
            for n, (otext, obox) in old.items():
                ntext = texts.get(n, "")
                if not ntext and not otext.strip():
                    continue
                if ntext and not otext.strip():
                    only_new += 1
                    continue
                if otext.strip() and not ntext:
                    only_old += 1
                    continue
                compared += 1
                if norm(ntext) == norm(otext):
                    same_text += 1
                elif len(samples) < a.samples:
                    samples.append(f"  {codex}/{page} line {n}\n    old: {otext}\n    new: {ntext}")
                if obox and boxes.get(n) == obox:
                    same_box += 1
        pct = lambda k: f"{100 * k / compared:6.2f}%" if compared else "     -"
        print(f"{codex:14} {compared:8}  {pct(same_text):>9}  {pct(same_box):>8}  {only_new:13}  {only_old:13}")
        for s in samples:
            print(s)


if __name__ == "__main__":
    main()
