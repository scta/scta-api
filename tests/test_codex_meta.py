"""A codex's date and place, parsed from the CDF strings (the cdf-schema readme's convention)."""

import pytest

from scta_api.codex_meta import Date, century, century_title, parse_date, parse_place


@pytest.mark.parametrize("s, d", [
    ("1552", Date(1552, 1552)),
    ("1275/1300", Date(1275, 1300)),
    ("12XX", Date(1200, 1299)),
    ("08XX", Date(800, 899)),
    ("127X", Date(1270, 1279)),
    ("1300~", Date(1300, 1300, approximate=True)),
    ("1300?", Date(1300, 1300, uncertain=True)),
    ("1275~/1300", Date(1275, 1300, approximate=True)),
    ("0779/", Date(779, None)),
    ("/1300", Date(None, 1300)),
    ("0780/0800", Date(780, 800)),
    ("13XX/14XX", Date(1300, 1499)),
    (" 1552 ", Date(1552, 1552)),
])
def test_dates_in_the_convention(s, d):
    assert parse_date(s) == d


@pytest.mark.parametrize("s", ["", None, "1299A", "779", "18. Jh.", "1300/1200", "/", "1300/abc", "s. XIII"])
def test_dates_outside_it_are_none(s):
    assert parse_date(s) is None


def test_places_take_the_region_from_the_last_part():
    assert parse_place("Paris, France") == "France"
    assert parse_place("France") == "France"
    assert parse_place("Frankfurt am Main, German lands") == "German lands"
    assert parse_place("Paris") is None and parse_place("place") is None and parse_place("") is None
    assert parse_place(None) is None


def test_century_is_the_middle_of_the_range_or_the_known_end():
    assert century(parse_date("1275/1300")) == 1200   # middle 1287
    assert century(parse_date("1290/1330")) == 1300   # middle 1310
    assert century(parse_date("0779/")) == 700
    assert century(parse_date("/1300")) == 1300
    assert century(None) is None
    assert [century_title(c) for c in (0, 100, 200, 1000, 1200, 1300)] == \
        ["1st century", "2nd century", "3rd century", "11th century", "13th century", "14th century"]
