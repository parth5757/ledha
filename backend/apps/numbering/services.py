"""Document numbering (development plan 3.2.3, rule R7).

``next_number()`` locks the series row with ``select_for_update()``, takes the number and
increments it, so parallel posts never get the same number. Call it inside the
transaction that posts the document: if posting fails, the number is not used up.
Gaps exist only for cancelled documents, which keep their number.
"""

from datetime import date

from django.db import IntegrityError, transaction
from django.utils.translation import gettext as _

from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core.exceptions import BusinessRuleError
from apps.core.services import duplicates_as_conflict
from apps.tenancy.models import FinancialYear

from .formatting import NumberFormatError, financial_year_bounds, format_number, fy_label
from .models import NumberSeries


class NumberSeriesMissing(BusinessRuleError):
    default_code = "number_series_missing"


class FinancialYearClosed(BusinessRuleError):
    default_code = "financial_year_closed"


def financial_year_for(business, day: date) -> FinancialYear:
    """The business's financial year containing ``day``, created on first use."""
    start, end = financial_year_bounds(day, business.fy_start_month)
    year, _created = FinancialYear.objects.get_or_create(
        business=business, start_date=start, defaults={"end_date": end}
    )
    return year


def books_start(business) -> date:
    """First day of the business's first financial year: the date of opening balances
    and opening stock."""
    first = FinancialYear.objects.for_business(business).order_by("start_date").first()
    if first is None:  # every business has one from create_business
        raise ValueError("The business has no financial year.")
    return first.start_date


def _check_format(*, prefix: str, year: FinancialYear, padding: int, number: int = 1) -> None:
    try:
        format_number(
            prefix=prefix,
            fy=fy_label(year.start_date, year.end_date),
            number=number,
            padding=padding,
        )
    except NumberFormatError as exc:
        raise BusinessRuleError(str(exc), code="invalid_number_format") from None


@transaction.atomic
def create_series(
    *, business, user, doc_type: str, financial_year: FinancialYear, prefix: str, padding: int = 4
) -> NumberSeries:
    if financial_year.business_id != business.pk:
        raise ValueError("The financial year belongs to a different business.")
    _check_format(prefix=prefix, year=financial_year, padding=padding)
    with duplicates_as_conflict():
        series = NumberSeries.objects.create(
            business=business,
            created_by=user if getattr(user, "is_authenticated", False) else None,
            doc_type=doc_type,
            financial_year=financial_year,
            prefix=prefix,
            padding=padding,
        )
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=series,
        after=audit.snapshot(series),
    )
    return series


def _locked_series(business, doc_type: str, year: FinancialYear) -> NumberSeries:
    queryset = NumberSeries.objects.for_business(business).select_for_update()
    try:
        return queryset.get(doc_type=doc_type, financial_year=year)
    except NumberSeries.DoesNotExist:
        pass

    # First document of a new financial year: continue last year's prefix and padding.
    previous = (
        NumberSeries.objects.for_business(business)
        .filter(doc_type=doc_type, financial_year__start_date__lt=year.start_date)
        .order_by("-financial_year__start_date")
        .first()
    )
    if previous is None:
        raise NumberSeriesMissing(
            _("No number series is set up for %(doc_type)s.") % {"doc_type": doc_type}
        )
    try:
        with transaction.atomic():
            NumberSeries.objects.create(
                business=business,
                doc_type=doc_type,
                financial_year=year,
                prefix=previous.prefix,
                padding=previous.padding,
            )
    except IntegrityError:
        pass  # A parallel request created it first; lock that one below.
    return queryset.get(doc_type=doc_type, financial_year=year)


@transaction.atomic
def next_number(*, business, doc_type: str, day: date) -> str:
    """Take the next document number for ``day``'s financial year, e.g. ``INV/2627/0001``."""
    year = financial_year_for(business, day)
    if year.is_closed:
        raise FinancialYearClosed(_("The financial year %(year)s is closed.") % {"year": str(year)})
    series = _locked_series(business, doc_type, year)
    try:
        number = format_number(
            prefix=series.prefix,
            fy=fy_label(year.start_date, year.end_date),
            number=series.next_number,
            padding=series.padding,
        )
    except NumberFormatError as exc:
        raise BusinessRuleError(str(exc), code="invalid_number_format") from None
    series.next_number += 1
    series.save(update_fields=["next_number", "updated_at"])
    return number
