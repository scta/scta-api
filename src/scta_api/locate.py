"""Where are these words in the text I'm showing? (`POST /api/corpus/v1/locate`; docs/corpus-api.md)

A passage is remembered as a word range in one transcription, usually with the words themselves (`exact`) and a few
on either side (`prefix`, `suffix`), as in W3C's TextQuoteSelector. Later the range may be wrong, for two reasons:
- the text was corrected, so its words are counted differently now (`_again`);
- the reader is looking at another witness of the paragraph (`_across`).

Both give one of these statuses:
- `same`: the same words (in the same transcription: at the same range too);
- `moved`: the same words, in the same transcription, at another range;
- `different`: the same place, but it reads otherwise;
- `omitted`: nothing is at that place; `after` is the word it would follow;
- `lost`: not found. A guess is never given as a find: a lone `et` with no context to tell it from others is lost.

Words are compared as the search index normalizes them (case, v/u, j/i, ae/e, diacritics), and by their letters only,
so a word that has since been split or joined (`addu co`, `adduco`) still counts as the same.
Two witnesses are aligned directly (difflib on words). CollateX (collate.py) is for collating many at once.
"""

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property

from . import text
from .resolve import NotFound, resolve
from .search_index import normalize

KEEP = text.TextOptions(punctuation=True)
CONTEXT = 5        # words of prefix and suffix that count
SIMILAR = 0.8      # how alike (by characters) words must be to be a changed form of the quoted ones


@dataclass(frozen=True)
class Passage:
    source: str                 # the transcription (or manifestation, expression) the range was counted in
    start: int | None = None    # words, from 1, both included
    end: int | None = None
    exact: str | None = None
    prefix: str | None = None   # None: not recorded. "": recorded, and nothing comes before (the paragraph's start)
    suffix: str | None = None


@dataclass(frozen=True)
class Place:
    status: str
    paragraph: str | None = None
    start: int | None = None
    end: int | None = None
    after: int | None = None
    text: str | None = None
    reason: str | None = None


def _norm(s: str) -> list[str]:
    return [normalize(w) for w in text.clean(s, text.TextOptions(punctuation=False)).split()]


class Paragraph:
    """One paragraph of one transcription, as normalized words. Ranges here are 0-based, the end excluded."""

    def __init__(self, unit: text.TextUnit):
        self.id, self.transcription, self.text = unit.id, unit.transcription, unit.text
        self.words = _norm(unit.text)

    @cached_property
    def _letters(self) -> tuple[str, dict[int, int], dict[int, int]]:
        starts, ends, n = {}, {}, 0
        for i, w in enumerate(self.words):
            starts[n] = i
            n += len(w)
            ends[n] = i + 1
        return "".join(self.words), starts, ends

    def find(self, want: list[str]) -> list[tuple[int, int]]:
        """Every run of whole words with the letters of `want`."""
        letters, starts, ends = self._letters
        w, out, at = "".join(want), [], -1
        while w and (at := letters.find(w, at + 1)) >= 0:
            if at in starts and at + len(w) in ends:
                out.append((starts[at], ends[at + len(w)]))
        return out

    def same(self, span: tuple[int, int], want: list[str]) -> bool:
        return "".join(self.words[span[0]:span[1]]) == "".join(want)

    def place(self, status: str, span: tuple[int, int]) -> Place:
        a, b = span
        if a == b:
            return Place("omitted", self.id, after=a)
        cut = text.cut(self.text, text.Segment(self.id, a + 1, b))
        return Place(status, self.id, a + 1, b, text=cut.text)


def _range(p: Passage) -> tuple[int, int] | None:
    return (p.start - 1, p.end) if p.start else None


# --- the same transcription, perhaps corrected since ---------------------------------------------------------


def _context(par: Paragraph, span: tuple[int, int], p: Passage) -> int:
    """How many of the recorded neighbouring words are still next to `span`. One word of slack on either side, for
    a neighbour split or joined."""
    before, after = _norm(p.prefix or "")[-CONTEXT:], _norm(p.suffix or "")[:CONTEXT]
    a, b = span
    near = Counter(before) & Counter(par.words[max(0, a - len(before) - 1):a])
    near2 = Counter(after) & Counter(par.words[b:b + len(after) + 1])
    return near.total() + near2.total()


def _pick(par: Paragraph, p: Passage, want: list[str]) -> tuple[int, int] | None:
    """The occurrence of the quoted words that is the recorded one, or None if that can't be told."""
    hits = par.find(want)
    if not hits:
        return None
    old = _range(p)
    here = next((h for h in hits if old and h[0] == old[0]), None)
    if p.prefix or p.suffix:
        best = max(hits, key=lambda h: (_context(par, h, p), h == here, -abs(h[0] - old[0]) if old else 0))
        score = _context(par, best, p)
        # another occurrence must have clearly better company than the one at the recorded place
        if here and score - _context(par, here, p) < 3:
            return here
        return best if score >= 2 or (len(hits) == 1 and len(want) >= 3) else None
    if here:
        return here
    if len(hits) > 1:
        return None
    # one word, found once, with nothing to check it by: only if it is close to where it was
    return hits[0] if len(want) >= 2 or not old or abs(hits[0][0] - old[0]) <= 10 else None


def _between(par: Paragraph, p: Passage, n: int) -> tuple[int, int] | None:
    """The gap between the recorded neighbours, when the quoted words are no longer between them."""
    if p.prefix is None or p.suffix is None or not (p.prefix or p.suffix):
        return None
    before, after, words = _norm(p.prefix)[-CONTEXT:], _norm(p.suffix)[:CONTEXT], par.words

    def run(pairs):
        k = 0
        for x, y in pairs:
            if x != y:
                break
            k += 1
        return k

    # at each position, how many recorded words touch it without a break; an empty side means the paragraph's edge
    left = {i: run(zip(reversed(before), reversed(words[:i]))) for i in range(len(words) + 1)} if before else {0: 0}
    right = {j: run(zip(after, words[j:])) for j in range(len(words) + 1)} if after else {len(words): 0}
    left = {i: k for i, k in left.items() if k >= min(2, len(before))}
    right = {j: k for j, k in right.items() if k >= min(2, len(after))}
    old = p.start - 1 if p.start else None
    found = [(ki + kj, -abs(i - old) if old is not None else 0, -(j - i), i, j)
             for i, ki in left.items() for j, kj in right.items() if i <= j <= i + 2 * n + 5]
    return max(found)[3:] if found else None


def _alike(par: Paragraph, p: Passage, want: list[str]) -> tuple[int, int] | None:
    """A slightly changed form of the quoted words: at the recorded range or, for three words or more, anywhere."""
    def ratio(span):
        return SequenceMatcher(None, " ".join(par.words[span[0]:span[1]]), " ".join(want), autojunk=False).ratio()

    old, n = _range(p), len(want)
    if old and old[1] <= len(par.words) and ratio(old) >= SIMILAR:
        return old
    if n < 3:
        return None
    m, best, at = SequenceMatcher(None, autojunk=False), SIMILAR, None
    m.set_seq2(" ".join(want))
    for i in range(max(1, len(par.words) - n + 1)):
        m.set_seq1(" ".join(par.words[i:i + n]))
        if m.real_quick_ratio() > best and m.quick_ratio() > best and (r := m.ratio()) > best:
            best, at = r, (i, min(i + n, len(par.words)))
    return at


def _again(par: Paragraph, p: Passage) -> tuple[str, tuple[int, int]] | None:
    """The passage in the transcription it was recorded in."""
    old, want = _range(p), _norm(p.exact or "")
    if not want:  # only a range: nothing to check it against
        return ("same", old) if old and old[1] <= len(par.words) else None
    if hit := _pick(par, p, want):
        return ("same" if old in (None, hit) else "moved"), hit
    if span := _between(par, p, len(want)) or _alike(par, p, want):
        return "different", span
    return None


# --- another witness -------------------------------------------------------------------------------------------


def _pairs(a: list[str], b: list[str]) -> list[int | None]:
    """For each word of `a`, its counterpart in `b` (None: it has none), where the two read differently throughout:
    the alignment with the most characters in common."""
    score = [[0.0] * (len(b) + 1) for _ in range(len(a) + 1)]
    like = [[SequenceMatcher(None, x, y, autojunk=False).ratio() for y in b] for x in a]
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(b) - 1, -1, -1):
            score[i][j] = max(like[i][j] + score[i + 1][j + 1], score[i + 1][j], score[i][j + 1])
    out, i, j = [None] * len(a), 0, 0
    while i < len(a) and j < len(b):
        if like[i][j] >= 0.5 and score[i][j] == like[i][j] + score[i + 1][j + 1]:
            out[i] = j
            i, j = i + 1, j + 1
        elif score[i + 1][j] >= score[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


MAX_BLOCK = 40  # words: a longer stretch with nothing in common isn't aligned word by word


def align(a: list[str], b: list[str]) -> list[tuple[str, int, int, int, int]]:
    return SequenceMatcher(None, a, b, autojunk=False).get_opcodes()


def across(ops: list, a: list[str], b: list[str], span: tuple[int, int]) -> tuple[int, int] | None:
    """The range of `b` that corresponds to `span` of `a`; an empty range where `b` has nothing; None if the two
    differ too much there to say."""
    s, e = span
    got: list[tuple[int, int]] = []
    gap = None
    for op, a1, a2, b1, b2 in ops:
        x, y = max(s, a1), min(e, a2)
        if x >= y:
            continue
        if op == "equal" or (op == "replace" and a2 - a1 == b2 - b1 <= 3):
            got.append((b1 + x - a1, b1 + y - a1))
        elif op == "delete":
            gap = b1 if gap is None else gap
        elif (x, y) == (a1, a2) or max(a2 - a1, b2 - b1) <= 3:
            got.append((b1, b2))
        elif max(a2 - a1, b2 - b1) > MAX_BLOCK:
            return None
        else:
            pairs = _pairs(a[a1:a2], b[b1:b2])
            if hit := [b1 + j for j in pairs[x - a1:y - a1] if j is not None]:
                got.append((hit[0], hit[-1] + 1))
                continue
            # nothing like these words: what stands between the nearest words that do have a counterpart
            lo = next((b1 + j + 1 for j in reversed(pairs[:x - a1]) if j is not None), b1)
            hi = next((b1 + j for j in pairs[y - a1:] if j is not None), b2)
            if lo < hi:
                got.append((lo, hi))
            elif gap is None:
                gap = lo
    if got:
        lo, hi = got[0][0], got[-1][1]
        return (lo, hi) if hi - lo <= 2 * (e - s) + 10 else None
    return None if gap is None else (gap, gap)


# --- a request ------------------------------------------------------------------------------------------------


class Shown:
    """The text on the reader's screen: a paragraph, division or item of one transcription."""

    def __init__(self, the_id: str):
        self.resolution = resolve(the_id)
        units = text.units(self.resolution, KEEP).units
        self.paragraphs = {u.id: Paragraph(u) for u in units}
        self._items = {u.id: u.item for u in units}
        self._witnesses: dict[str, dict[str, Paragraph]] = {}  # item transcription -> its paragraphs
        self._sources: dict[str, Paragraph | None | str] = {}
        self._ops: dict[str, list] = {}

    def _source(self, the_id: str) -> Paragraph | None | str:
        """The paragraph a passage was recorded in; None if it is gone; a string if it can't have word ranges."""
        if the_id not in self._sources:
            if known := self._from_item(the_id):
                self._sources[the_id] = known
                return known
            try:
                res = resolve(the_id)
                if res.structure_type != "structureBlock":
                    self._sources[the_id] = f"{the_id} is not a paragraph: word ranges name words of one paragraph"
                else:
                    us = text.units(res, KEEP).units
                    self._sources[the_id] = Paragraph(us[0]) if us else None
            except NotFound:
                self._sources[the_id] = None
        return self._sources[the_id]

    def _from_item(self, the_id: str) -> Paragraph | None:
        """The paragraph `<pid>/<witness>/transcription`, read from its item's transcription by that witness: one
        lookup in the graph for all the paragraphs of an item, not one each."""
        pid, *rest = the_id.split("/")
        if len(rest) != 2 or pid not in self._items:
            return None
        if self.paragraphs[pid].transcription.split("/")[1:] == rest:
            return self.paragraphs[pid]
        item = "/".join([self._items[pid], *rest])
        if item not in self._witnesses:
            try:
                self._witnesses[item] = {u.id: Paragraph(u) for u in text.units(resolve(item), KEEP).units}
            except NotFound:
                self._witnesses[item] = {}
        return self._witnesses[item].get(pid)

    def locate(self, p: Passage) -> Place:
        source = self._source(p.source)
        if isinstance(source, str):
            return Place("lost", reason=source)
        pid = source.id if source else p.source.split("/")[0]
        here = self.paragraphs.get(pid)
        want = _norm(p.exact or "")

        if source and here and source.transcription != here.transcription:
            found = _again(source, p)
            if found:
                key = source.transcription + " " + pid
                ops = self._ops.setdefault(key, align(source.words, here.words))
                span = across(ops, source.words, here.words, found[1])
                said = want or source.words[found[1][0]:found[1][1]]
                if span and here.same(span, said):
                    return here.place("same", span)
                # aligned elsewhere or nowhere, though the words are there: the witnesses put them in another place
                if len(said) >= 3 and len(hits := here.find(said)) == 1:
                    return here.place("same", hits[0])
                if span:
                    return here.place("different", span)
            elif len(want) >= 3 and len(hits := here.find(want)) == 1:
                return here.place("same", hits[0])
            return Place("lost", reason="the two witnesses differ too much here" if found
                         else f"the words are no longer in {p.source}")

        if here and (found := _again(here, p)):
            return here.place(*found)
        # the paragraph was split, merged or renamed: its words may be in another one shown
        if len(want) >= 3:
            hits = [(q, h) for q in self.paragraphs.values() if q is not here for h in q.find(want)]
            if len(hits) == 1:
                return hits[0][0].place("moved", hits[0][1])
        return Place("lost", reason="the words were not found" if here
                     else f"paragraph {pid} is not in {self.resolution.transcription or self.resolution.id}")
