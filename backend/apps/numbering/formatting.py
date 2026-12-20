"""Pure functions for financial years and document numbers (rule R7).

No database access here, so they are cheap to unit-test and can be mirrored in
``@ledha/domain`` for previews.
"""

import re
from datetime import date, timedelta

MAX_NUMBER_LENGTH = 16  # GST: invoice numbers are at most 16 characters.
# GST allows letters, digits, hyphen and slash in invoice numbers.
PREFIX_PATTERN = re.compile(r"^[A-Z0-9/-]*$")


class NumberFormatError(ValueError):
    pass


def financial_year_bounds(day: date, start_month: int = 4) -> tuple[date, date]:
    """First and last day of the financial year containing ``day`` (April to March by default)."""
    if not 1 <= start_month <= 12:
        raise ValueError(f"start_month must be 1-12, got {start_month}")
    start_year = day.year if day.month >= start_month else day.year - 1
    start = date(start_year, start_month, 1)
    end = date(start_year + 1, start_month, 1) - timedelta(days=1)
    return start, end


def fy_label(start: date, end: date) -> str:
    """'2627' for April 2026 to March 2027; '2026' for a calendar year."""
    if start.year == end.year:
        return f"{start.year}"
    return f"{start.year % 100:02d}{end.year % 100:02d}"


def validate_prefix(prefix: str) -> str:
    if not PREFIX_PATTERN.match(prefix):
        raise NumberFormatError("Prefix may only contain capital letters, digits, '-' and '/'.")
    return prefix


def format_number(*, prefix: str, fy: str, number: int, padding: int) -> str:
    """``INV/`` + ``2627`` + ``/`` + ``0001`` → ``INV/2627/0001``. At most 16 characters."""
    if number < 1:
        raise NumberFormatError("Document numbers start at 1.")
    validate_prefix(prefix)
    result = f"{prefix}{fy}/{number:0{padding}d}"
    if len(result) > MAX_NUMBER_LENGTH:
        raise NumberFormatError(
            f"'{result}' is {len(result)} characters; GST allows at most {MAX_NUMBER_LENGTH}."
        )
    return result
