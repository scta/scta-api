from pathlib import Path

from scta_text_service.extract import Options, clean, paragraphs

FIX = Path(__file__).parent / "fixtures" / "item.xml"


def test_drops_apparatus_notes_and_heads():
    ps = paragraphs(FIX, Options())
    assert [p.id for p in ps] == ["p1", "p2", None]
    assert ps[0].text == " Quaero utrum Deus sit et sic patet "


def test_corr_kept_only_inside_lem():
    ps = paragraphs(FIX, Options())
    assert "bonum" in ps[1].text and "malum" not in ps[1].text


def test_quotes_can_be_dropped_or_marked():
    assert "Ego sum" not in paragraphs(FIX, Options(quotes=False))[1].text
    assert '"Ego sum qui sum"' in paragraphs(FIX, Options(punctuation=True))[1].text


def test_element_selection_takes_descendant_ps_only():
    assert [p.id for p in paragraphs(FIX, Options(), element_id="d2")] == [None]


def test_clean_matches_xquery_quirks():
    assert clean("a|b, c", Options()) == "a|b c"  # '|' is kept, as in the XQuery character class
    assert clean("a & b", Options(amp_to_et=True)) == "a et b"
    assert clean("a b", Options()) == "a b"  # NBSP isn't a letter, so it becomes a space
