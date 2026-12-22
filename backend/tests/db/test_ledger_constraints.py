"""The database itself refuses broken journal data, even when code skips post_journal.

See apps/ledger/migrations/0002_journal_triggers.py.
"""

from datetime import date
from decimal import Decimal

import pytest
from django.db import IntegrityError, connection, transaction

from apps.ledger import services
from apps.ledger.models import JournalEntry, JournalLine
from apps.numbering.services import financial_year_for
from tests.conftest import run_commit_checks
from tests.factories import make_business, post

pytestmark = pytest.mark.django_db

DAY = date(2026, 6, 1)


@pytest.fixture
def business():
    business = make_business()
    services.ensure_system_accounts(business=business, user=None)
    return business


@pytest.fixture
def cash(business):
    return services.system_account(business, "cash")


@pytest.fixture
def sales(business):
    return services.system_account(business, "sales")


def raw_entry(business, day=DAY) -> JournalEntry:
    return JournalEntry.objects.create(
        business=business,
        date=day,
        source_type="test",
        financial_year=financial_year_for(business, day),
    )


def raw_line(entry, account, debit="0", credit="0", **fields) -> JournalLine:
    fields.setdefault("business", entry.business)
    fields.setdefault("date", entry.date)
    return JournalLine.objects.create(
        entry=entry, account=account, debit=Decimal(debit), credit=Decimal(credit), **fields
    )


def refused(action) -> IntegrityError:
    """``action`` must fail inside a savepoint (immediately or at the commit checks).

    Everything it wrote is rolled back. Note: Django's test teardown also runs the
    deferred checks, so leftovers outside the savepoint would fail the test there."""
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        action()
        run_commit_checks()
    return caught.value


@pytest.mark.parametrize(
    ("debit", "credit"), [("0", "0"), ("5", "5"), ("-5", "0"), ("0", "-5"), ("-5", "5")]
)
def test_line_must_have_exactly_one_positive_side(business, cash, debit, credit):
    error = refused(lambda: raw_line(raw_entry(business), cash, debit, credit))
    assert "journal_line_one_side" in str(error)


def test_unbalanced_entry_cannot_be_committed(business, cash, sales):
    def write():
        entry = raw_entry(business)
        raw_line(entry, cash, debit="100")
        raw_line(entry, sales, credit="99")

    assert "not balanced" in str(refused(write))


@pytest.mark.parametrize("line_count", [0, 1])
def test_entry_needs_two_lines(business, cash, line_count):
    def write():
        entry = raw_entry(business)
        if line_count:
            raw_line(entry, cash, debit="100")

    assert "not balanced" in str(refused(write))


def test_balanced_raw_entry_is_accepted(business, cash, sales):
    entry = raw_entry(business)
    raw_line(entry, cash, debit="100")
    raw_line(entry, sales, credit="100")
    run_commit_checks()


def test_line_cannot_use_another_business_account(business, cash):
    other = make_business()
    services.ensure_system_accounts(business=other, user=None)
    foreign = services.system_account(other, "sales")
    error = refused(lambda: raw_line(raw_entry(business), foreign, credit="1"))
    assert "does not match" in str(error)


def test_line_cannot_claim_another_business(business, cash):
    other = make_business()
    refused(lambda: raw_line(raw_entry(business), cash, debit="1", business=other))


def test_line_date_must_match_the_entry(business, cash):
    error = refused(lambda: raw_line(raw_entry(business), cash, debit="1", date=date(2026, 6, 2)))
    assert "does not match its entry date" in str(error)


def test_posted_lines_cannot_be_updated(business, cash, sales):
    post(business, (cash, sales, "100"))
    error = refused(lambda: JournalLine.objects.update(debit=Decimal("1")))
    assert "cannot be changed or deleted" in str(error)


def test_posted_entries_cannot_be_updated(business, cash, sales):
    post(business, (cash, sales, "100"))
    refused(lambda: JournalEntry.objects.update(narration="edited"))


def test_posted_lines_cannot_be_deleted(business, cash, sales):
    post(business, (cash, sales, "100"))
    refused(lambda: JournalLine.objects.all().delete())


def test_posted_entries_cannot_be_deleted_even_with_raw_sql(business, cash, sales):
    post(business, (cash, sales, "100"))

    def delete():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM ledger_journalline")

    refused(delete)
    assert JournalLine.objects.count() == 2


def test_model_methods_refuse_changes(business, cash, sales):
    entry = post(business, (cash, sales, "100"))
    with pytest.raises(RuntimeError):
        entry.save()
    with pytest.raises(RuntimeError):
        entry.delete()
    line = entry.lines.first()
    with pytest.raises(RuntimeError):
        line.save()
    with pytest.raises(RuntimeError):
        line.delete()


def test_reversal_link_needs_the_flag(business, cash, sales):
    original = post(business, (cash, sales, "100"))

    def write():
        entry = JournalEntry.objects.create(
            business=business,
            date=DAY,
            source_type="test",
            financial_year=original.financial_year,
            reverses=original,
            is_reversal=False,
        )
        raw_line(entry, cash, credit="100")
        raw_line(entry, sales, debit="100")

    assert "journal_entry_reversal_link" in str(refused(write))


def test_line_cannot_carry_another_business_party(business, cash):
    from tests.factories import make_party

    foreign_party = make_party(make_business())

    def write():
        entry = raw_entry(business)
        raw_line(entry, cash, debit="1", party=foreign_party)

    assert "does not match its party" in str(refused(write))
