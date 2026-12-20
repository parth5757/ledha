"""Numbering service (development plan 3.2.3, rule R7, testing plan A2.6 and A4)."""

import threading
from datetime import date

import pytest
from django.db import connection, transaction

from apps.audit.models import AuditLog
from apps.core.exceptions import BusinessRuleError, ConflictError
from apps.numbering.models import DocType, NumberSeries
from apps.numbering.services import (
    FinancialYearClosed,
    NumberSeriesMissing,
    create_series,
    financial_year_for,
    next_number,
)
from tests.factories import make_business, make_member

INVOICE = DocType.SALES_INVOICE
FY_2627 = date(2026, 6, 15)


def setup_series(business, user=None, prefix="INV/", padding=4, day=FY_2627):
    return create_series(
        business=business,
        user=user,
        doc_type=INVOICE,
        financial_year=financial_year_for(business, day),
        prefix=prefix,
        padding=padding,
    )


@pytest.mark.django_db
class TestNextNumber:
    def test_consecutive_numbers(self, business_a):
        setup_series(business_a)
        numbers = [
            next_number(business=business_a, doc_type=INVOICE, day=FY_2627) for _ in range(3)
        ]
        assert numbers == ["INV/2627/0001", "INV/2627/0002", "INV/2627/0003"]

    def test_series_resets_on_first_april(self, business_a):
        setup_series(business_a)
        assert next_number(business=business_a, doc_type=INVOICE, day=date(2027, 3, 31)) == (
            "INV/2627/0001"
        )
        assert next_number(business=business_a, doc_type=INVOICE, day=date(2027, 4, 1)) == (
            "INV/2728/0001"
        )
        assert next_number(business=business_a, doc_type=INVOICE, day=date(2027, 3, 31)) == (
            "INV/2627/0002"
        )
        new_year = NumberSeries.objects.get(financial_year__start_date=date(2027, 4, 1))
        assert (new_year.prefix, new_year.padding) == ("INV/", 4)

    def test_two_businesses_have_independent_series(self, business_a, business_b):
        setup_series(business_a)
        setup_series(business_b)
        next_number(business=business_a, doc_type=INVOICE, day=FY_2627)
        next_number(business=business_a, doc_type=INVOICE, day=FY_2627)
        assert next_number(business=business_b, doc_type=INVOICE, day=FY_2627) == "INV/2627/0001"

    def test_doc_types_are_independent(self, business_a):
        setup_series(business_a)
        create_series(
            business=business_a,
            user=None,
            doc_type=DocType.CREDIT_NOTE,
            financial_year=financial_year_for(business_a, FY_2627),
            prefix="CN/",
        )
        next_number(business=business_a, doc_type=INVOICE, day=FY_2627)
        assert next_number(business=business_a, doc_type=DocType.CREDIT_NOTE, day=FY_2627) == (
            "CN/2627/0001"
        )

    def test_failed_post_does_not_use_up_the_number(self, business_a):
        setup_series(business_a)
        with pytest.raises(RuntimeError), transaction.atomic():
            next_number(business=business_a, doc_type=INVOICE, day=FY_2627)
            raise RuntimeError("posting failed after numbering")
        assert next_number(business=business_a, doc_type=INVOICE, day=FY_2627) == "INV/2627/0001"

    def test_missing_series(self, business_a):
        with pytest.raises(NumberSeriesMissing) as caught:
            next_number(business=business_a, doc_type=INVOICE, day=FY_2627)
        assert caught.value.status_code == 422

    def test_closed_financial_year(self, business_a):
        series = setup_series(business_a)
        series.financial_year.is_closed = True
        series.financial_year.save()
        with pytest.raises(FinancialYearClosed):
            next_number(business=business_a, doc_type=INVOICE, day=FY_2627)

    def test_number_growing_past_sixteen_characters_is_refused(self, business_a):
        series = setup_series(business_a, prefix="ABCDEF/", padding=4)
        NumberSeries.objects.filter(pk=series.pk).update(next_number=10000)
        with pytest.raises(BusinessRuleError) as caught:
            next_number(business=business_a, doc_type=INVOICE, day=FY_2627)
        assert caught.value.code == "invalid_number_format"
        assert NumberSeries.objects.get(pk=series.pk).next_number == 10000

    def test_financial_year_follows_business_start_month(self):
        business = make_business(fy_start_month=1)
        year = financial_year_for(business, date(2026, 12, 31))
        assert (year.start_date, year.end_date) == (date(2026, 1, 1), date(2026, 12, 31))


@pytest.mark.django_db
class TestCreateSeries:
    def test_writes_audit(self, business_a, owner_a):
        series = setup_series(business_a, user=owner_a)
        entry = AuditLog.objects.get(object_id=str(series.pk))
        assert entry.action == "create"
        assert entry.after["prefix"] == "INV/"

    def test_refuses_numbers_longer_than_sixteen(self, business_a):
        with pytest.raises(BusinessRuleError) as caught:
            setup_series(business_a, prefix="ABCDEFGHI/", padding=4)
        assert caught.value.code == "invalid_number_format"

    def test_refuses_lowercase_prefix(self, business_a):
        with pytest.raises(BusinessRuleError):
            setup_series(business_a, prefix="inv/")

    def test_one_series_per_type_and_year(self, business_a):
        setup_series(business_a)
        with pytest.raises(ConflictError):
            setup_series(business_a, prefix="B/")

    def test_financial_year_must_belong_to_business(self, business_a, business_b):
        with pytest.raises(ValueError):
            create_series(
                business=business_a,
                user=None,
                doc_type=INVOICE,
                financial_year=financial_year_for(business_b, FY_2627),
                prefix="INV/",
            )


@pytest.mark.django_db(transaction=True)
def test_parallel_posts_get_unique_consecutive_numbers():
    """Testing plan A4: parallel posts → unique, consecutive numbers, no duplicates."""
    business = make_business()
    make_member(business)
    setup_series(business)
    workers = 20
    barrier = threading.Barrier(workers)
    numbers, errors = [], []

    def post():
        try:
            barrier.wait()
            with transaction.atomic():
                numbers.append(next_number(business=business, doc_type=INVOICE, day=FY_2627))
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=post) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert sorted(numbers) == [f"INV/2627/{n:04d}" for n in range(1, workers + 1)]


@pytest.mark.django_db(transaction=True)
def test_parallel_first_numbers_of_a_new_year_share_one_series():
    business = make_business()
    setup_series(business)
    workers = 10
    barrier = threading.Barrier(workers)
    numbers, errors = [], []

    def post():
        try:
            barrier.wait()
            numbers.append(next_number(business=business, doc_type=INVOICE, day=date(2027, 4, 1)))
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=post) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert sorted(numbers) == [f"INV/2728/{n:04d}" for n in range(1, workers + 1)]
