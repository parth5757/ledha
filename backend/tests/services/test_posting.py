"""post_journal and reverse_journal (rule R4, development plan 3.3 Money)."""

from datetime import date
from decimal import Decimal

import pytest

from apps.audit.models import AuditAction, AuditLog
from apps.core.exceptions import BusinessRuleError, ConflictError
from apps.ledger import services
from apps.ledger.integrity import check_ledger
from apps.ledger.models import JournalEntry, JournalLine
from apps.ledger.services import Line
from apps.numbering.services import FinancialYearClosed, financial_year_for
from tests.conftest import run_commit_checks
from tests.factories import make_account, make_business, make_member, post

pytestmark = pytest.mark.django_db

DAY = date(2026, 6, 1)


@pytest.fixture
def business():
    business = make_business()
    services.ensure_system_accounts(business=business, user=None)
    return business


@pytest.fixture
def owner(business):
    return make_member(business)


@pytest.fixture
def cash(business):
    return services.system_account(business, "cash")


@pytest.fixture
def sales(business):
    return services.system_account(business, "sales")


@pytest.fixture
def cgst(business):
    return services.system_account(business, "output_cgst")


def journal_rows():
    return JournalEntry.objects.count(), JournalLine.objects.count()


def test_post_a_cash_sale(business, owner, cash, sales, cgst):
    sgst = services.system_account(business, "output_sgst")
    entry = services.post_journal(
        business=business,
        user=owner,
        date=DAY,
        narration="Cash sale INV/2627/0001",
        source_type="sales.SalesInvoice",
        lines=[
            Line(cash, debit=Decimal("1180.00")),
            Line(sales, credit=Decimal("1000.00")),
            Line(cgst, credit="90"),
            Line(sgst, credit=90),
        ],
    )
    run_commit_checks()
    lines = list(entry.lines.order_by("id"))
    assert [(line.account, line.debit, line.credit) for line in lines] == [
        (cash, Decimal("1180.00"), Decimal("0.00")),
        (sales, Decimal("0.00"), Decimal("1000.00")),
        (cgst, Decimal("0.00"), Decimal("90.00")),
        (sgst, Decimal("0.00"), Decimal("90.00")),
    ]
    assert all(line.business == business and line.date == DAY for line in lines)
    assert entry.financial_year == financial_year_for(business, DAY)
    assert check_ledger(business) == []


def test_posting_is_audited_with_the_lines(business, owner, cash, sales):
    entry = post(business, (cash, sales, "250.50"), user=owner)
    log = AuditLog.objects.get(model="ledger.JournalEntry", object_id=str(entry.pk))
    assert log.action == AuditAction.POST and log.user == owner
    assert log.after["lines"] == [
        {"account": str(cash.pk), "debit": "250.50", "credit": "0.00"},
        {"account": str(sales.pk), "debit": "0.00", "credit": "250.50"},
    ]


@pytest.mark.parametrize(
    ("lines", "code", "field"),
    [
        (lambda c, s: [Line(c, debit=100), Line(s, credit=99)], "unbalanced_entry", None),
        (lambda c, s: [Line(c, debit="0.01"), Line(s, credit=0), Line(s, credit=0)], None, None),
        (lambda c, s: [Line(c, debit=100)], "invalid_journal_line", None),
        (lambda c, s: [], "invalid_journal_line", None),
        (
            lambda c, s: [Line(c, debit=100, credit=100), Line(s, credit=0)],
            "invalid_journal_line",
            "lines[0]",
        ),
        (lambda c, s: [Line(c), Line(s, credit=0)], "invalid_journal_line", "lines[0]"),
        (
            lambda c, s: [Line(c, debit=-5), Line(s, credit=-5)],
            "invalid_journal_line",
            "lines[0].debit",
        ),
        (
            lambda c, s: [Line(c, debit="10.005"), Line(s, credit="10.005")],
            "invalid_journal_line",
            "lines[0].debit",
        ),
        (
            lambda c, s: [Line(c, debit="abc"), Line(s, credit=1)],
            "invalid_journal_line",
            "lines[0].debit",
        ),
        (
            lambda c, s: [Line(c, debit="NaN"), Line(s, credit=1)],
            "invalid_journal_line",
            "lines[0].debit",
        ),
        (
            lambda c, s: [Line(c, debit=10**12), Line(s, credit=10**12)],
            "invalid_journal_line",
            "lines[0].debit",
        ),
    ],
)
def test_bad_entries_are_refused_and_write_nothing(business, cash, sales, lines, code, field):
    before = journal_rows()
    with pytest.raises(BusinessRuleError) as caught:
        services.post_journal(
            business=business, user=None, date=DAY, source_type="test", lines=lines(cash, sales)
        )
    if code:
        assert caught.value.code == code
    if field:
        assert field in caught.value.fields
    assert caught.value.status_code == 422
    assert journal_rows() == before


def test_unbalanced_message_shows_both_totals(business, cash, sales):
    with pytest.raises(services.UnbalancedEntry) as caught:
        services.post_journal(
            business=business,
            user=None,
            date=DAY,
            source_type="test",
            lines=[Line(cash, debit="1180.00"), Line(sales, credit="1179.99")],
        )
    assert "1180.00" in str(caught.value.message) and "1179.99" in str(caught.value.message)


def test_floats_are_a_programming_error(business, cash, sales):
    with pytest.raises(TypeError, match="never float"):
        services.post_journal(
            business=business,
            user=None,
            date=DAY,
            source_type="test",
            lines=[Line(cash, debit=0.1), Line(sales, credit=0.1)],
        )


def test_another_business_account_is_refused(business, cash):
    other = make_business()
    services.ensure_system_accounts(business=other, user=None)
    foreign = services.system_account(other, "sales")
    before = journal_rows()
    with pytest.raises(BusinessRuleError) as caught:
        post(business, (cash, foreign, "10"))
    assert "lines[1].account" in caught.value.fields
    assert journal_rows() == before


def test_inactive_account_is_refused(business, cash):
    retired = make_account(business, is_active=False)
    with pytest.raises(BusinessRuleError):
        post(business, (retired, cash, "10"))


def test_closed_financial_year_is_refused(business, cash, sales):
    year = financial_year_for(business, DAY)
    year.is_closed = True
    year.save()
    with pytest.raises(FinancialYearClosed):
        post(business, (cash, sales, "10"), day=DAY)
    post(business, (cash, sales, "10"), day=date(2027, 4, 1))  # next year is open


def test_source_type_is_required(business, cash, sales):
    with pytest.raises(ValueError):
        post(business, (cash, sales, "10"), source_type="")


def test_same_account_on_both_sides_is_allowed(business, cash):
    """Moving money between two lines of one account nets to zero; still balanced."""
    post(business, (cash, cash, "10"))
    run_commit_checks()


# --- Reversal ------------------------------------------------------------------------------


def test_reversal_mirrors_the_entry(business, owner, cash, sales):
    original = post(business, (cash, sales, "500"), user=owner)
    reversal = services.reverse_journal(original, user=owner, date=date(2026, 6, 5))
    run_commit_checks()

    assert reversal.is_reversal and reversal.reverses == original
    assert reversal.date == date(2026, 6, 5)
    assert reversal.source_type == original.source_type
    assert [(line.account, line.debit, line.credit) for line in reversal.lines.order_by("id")] == [
        (cash, Decimal("0.00"), Decimal("500.00")),
        (sales, Decimal("500.00"), Decimal("0.00")),
    ]
    # The original is untouched, and the two net to zero on every account.
    assert original.lines.count() == 2
    for account in (cash, sales):
        lines = JournalLine.objects.filter(account=account)
        assert sum(line.debit - line.credit for line in lines) == 0
    assert AuditLog.objects.filter(object_id=str(reversal.pk), action=AuditAction.POST).exists()


def test_reverse_once(business, cash, sales):
    original = post(business, (cash, sales, "500"))
    services.reverse_journal(original, user=None, date=DAY)
    with pytest.raises(ConflictError) as caught:
        services.reverse_journal(original, user=None, date=DAY)
    assert caught.value.code == "already_reversed"


def test_a_reversal_cannot_be_reversed(business, cash, sales):
    reversal = services.reverse_journal(post(business, (cash, sales, "5")), user=None, date=DAY)
    with pytest.raises(BusinessRuleError) as caught:
        services.reverse_journal(reversal, user=None, date=DAY)
    assert caught.value.code == "cannot_reverse_reversal"


def test_reversal_cannot_predate_the_entry(business, cash, sales):
    original = post(business, (cash, sales, "5"), day=DAY)
    with pytest.raises(BusinessRuleError) as caught:
        services.reverse_journal(original, user=None, date=date(2026, 5, 31))
    assert caught.value.code == "reversal_before_entry"


def test_reversal_works_after_an_account_is_deactivated(business, cash):
    temporary = make_account(business)
    original = post(business, (temporary, cash, "5"))
    type(temporary).objects.filter(pk=temporary.pk).update(is_active=False)
    services.reverse_journal(original, user=None, date=DAY)
    run_commit_checks()


def test_reversal_into_a_closed_year_is_refused(business, cash, sales):
    original = post(business, (cash, sales, "5"), day=DAY)
    year = financial_year_for(business, DAY)
    year.is_closed = True
    year.save()
    with pytest.raises(FinancialYearClosed):
        services.reverse_journal(original, user=None, date=DAY)
    services.reverse_journal(original, user=None, date=date(2027, 4, 1))


# --- Chart of accounts -------------------------------------------------------------------------


def test_ensure_system_accounts_is_idempotent(business):
    assert services.ensure_system_accounts(business=business, user=None) == []


def test_ensure_system_accounts_adds_only_missing_ones(business):
    services.system_account(business, "round_off")
    from apps.ledger.models import Account

    Account.objects.filter(business=business, system_key="round_off").delete()
    created = services.ensure_system_accounts(business=business, user=None)
    assert [a.system_key for a in created] == ["round_off"]
