"""Financial years and number formatting (rule R7, testing plan A1.2)."""

from datetime import date

import pytest

from apps.numbering.formatting import (
    NumberFormatError,
    financial_year_bounds,
    format_number,
    fy_label,
)


@pytest.mark.parametrize(
    ("day", "start", "end"),
    [
        (date(2027, 3, 31), date(2026, 4, 1), date(2027, 3, 31)),
        (date(2027, 4, 1), date(2027, 4, 1), date(2028, 3, 31)),
        (date(2026, 12, 20), date(2026, 4, 1), date(2027, 3, 31)),
        (date(2028, 2, 29), date(2027, 4, 1), date(2028, 3, 31)),
    ],
)
def test_april_to_march(day, start, end):
    assert financial_year_bounds(day) == (start, end)


def test_calendar_year_business():
    assert financial_year_bounds(date(2026, 7, 1), start_month=1) == (
        date(2026, 1, 1),
        date(2026, 12, 31),
    )


def test_invalid_start_month():
    with pytest.raises(ValueError):
        financial_year_bounds(date(2026, 1, 1), start_month=13)


def test_fy_label():
    assert fy_label(date(2026, 4, 1), date(2027, 3, 31)) == "2627"
    assert fy_label(date(2099, 4, 1), date(2100, 3, 31)) == "9900"
    assert fy_label(date(2026, 1, 1), date(2026, 12, 31)) == "2026"


def test_format_number():
    assert format_number(prefix="INV/", fy="2627", number=1, padding=4) == "INV/2627/0001"
    assert format_number(prefix="", fy="2627", number=12345, padding=4) == "2627/12345"


def test_sixteen_characters_is_the_limit():
    assert len(format_number(prefix="ABCDEF/", fy="2627", number=1, padding=4)) == 16
    with pytest.raises(NumberFormatError, match="at most 16"):
        format_number(prefix="ABCDEFG/", fy="2627", number=1, padding=4)


@pytest.mark.parametrize("prefix", ["inv/", "INV ", "INV#", "बिल/"])
def test_prefix_characters(prefix):
    with pytest.raises(NumberFormatError):
        format_number(prefix=prefix, fy="2627", number=1, padding=4)


def test_number_starts_at_one():
    with pytest.raises(NumberFormatError):
        format_number(prefix="INV/", fy="2627", number=0, padding=4)
