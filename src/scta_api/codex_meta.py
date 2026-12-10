"""A codex's date and place, parsed from the CDF strings the graph carries (sctap:publicationDate, publicationPlace).

The convention is the cdf-schema readme's ("Date and place"): dates in a subset of EDTF, places as "City, Region"
with the region from a fixed list. scta-rdf copies the strings as they are; this is where they become numbers and
regions, so viewers can sort and filter codices by date and place. A string that doesn't parse is kept as written,
with no values, and reported (lines_index: problem kinds date-not-parsed, place-not-parsed).
"""

import re
from dataclasses import dataclass

# The cdf-schema readme's list ("place"): historical areas, not modern states. Change it there first.
REGIONS = ("France", "Italy", "Iberia", "German lands", "Switzerland", "Low Countries", "British Isles",
           "Central Europe", "North America")


@dataclass(frozen=True)
class Date:
    not_before: int | None  # the first year, or None when only the end is known (/1300)
    not_after: int | None   # the last year, or None when only the start is known (0779/)
    approximate: bool = False  # ~ on either end
    uncertain: bool = False    # ? on either end


_YEAR = r"(\d{4})([~?]?)"


def _end(s: str) -> tuple[int, int, str] | None:
    """One end of a date: (first, last, flags). 1552, 12XX (a century), 127X (a decade), with ~ or ?."""
    m = re.fullmatch(r"(\d{2})XX([~?]?)", s)
    if m:
        y = int(m.group(1)) * 100
        return y, y + 99, m.group(2)
    m = re.fullmatch(r"(\d{3})X([~?]?)", s)
    if m:
        y = int(m.group(1)) * 10
        return y, y + 9, m.group(2)
    m = re.fullmatch(_YEAR, s)
    if m:
        y = int(m.group(1))
        return y, y, m.group(2)
    return None


def parse_date(s: str | None) -> Date | None:
    """The years of a CDF date, or None if it doesn't follow the convention. An empty date is None too: test the
    string first to tell "undated" from "not parsed"."""
    s = (s or "").strip()
    if not s:
        return None
    if "/" not in s:
        e = _end(s)
        return Date(e[0], e[1], e[2] == "~", e[2] == "?") if e else None
    start, _, end = s.partition("/")
    a = _end(start) if start else None
    b = _end(end) if end else None
    if (start and a is None) or (end and b is None) or (a is None and b is None):
        return None
    first, last = (a[0] if a else None), (b[1] if b else None)
    if first is not None and last is not None and first > last:
        return None
    flags = (a[2] if a else "") + (b[2] if b else "")
    return Date(first, last, "~" in flags, "?" in flags)


def parse_place(s: str | None) -> str | None:
    """The region of a CDF place ("Paris, France" -> "France", "France" -> "France"), or None if its last part is
    not on the list."""
    last = (s or "").rsplit(",", 1)[-1].strip()
    return last if last in REGIONS else None


def century(d: Date | None) -> int | None:
    """The century a date counts in, as its first year (1200 for the thirteenth century): the middle of its range,
    or its known end when the other is unknown."""
    if d is None:
        return None
    ends = [y for y in (d.not_before, d.not_after) if y is not None]
    return (sum(ends) // len(ends)) // 100 * 100


def century_title(c: int) -> str:
    n = c // 100 + 1
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix} century"
