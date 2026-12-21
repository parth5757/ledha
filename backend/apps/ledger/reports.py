"""Accounting reports read from journal lines only (rule R4, development plan 3.4.13)."""

from dataclasses import dataclass, field
from datetime import date as Date
from decimal import Decimal

from django.db.models import Q, Sum

from .models import Account, JournalLine

ZERO = Decimal("0.00")


@dataclass
class TrialBalanceRow:
    account: Account
    opening_debit: Decimal = ZERO
    opening_credit: Decimal = ZERO
    period_debit: Decimal = ZERO
    period_credit: Decimal = ZERO
    closing_debit: Decimal = ZERO
    closing_credit: Decimal = ZERO

    @property
    def is_zero(self) -> bool:
        return not any(
            (self.opening_debit, self.opening_credit, self.period_debit, self.period_credit)
        )


@dataclass
class TrialBalance:
    date_from: Date
    date_to: Date
    rows: list[TrialBalanceRow]
    totals: TrialBalanceRow = field(default_factory=lambda: TrialBalanceRow(account=None))

    @property
    def is_balanced(self) -> bool:
        t = self.totals
        return (
            t.opening_debit == t.opening_credit
            and t.period_debit == t.period_credit
            and t.closing_debit == t.closing_credit
        )


def _split(balance: Decimal) -> tuple[Decimal, Decimal]:
    """A net balance as (debit, credit) columns: one of them is zero."""
    return (balance, ZERO) if balance >= 0 else (ZERO, -balance)


def trial_balance(business, *, date_from: Date, date_to: Date, include_zero: bool = False):
    """Opening balance (before ``date_from``), movements in the period and closing
    balance (up to ``date_to``) per account, from journal lines only.

    Until financial-year closing exists (Task 10), income and expense accounts carry
    their balances from earlier years into the opening column.
    """
    sums = (
        JournalLine.objects.for_business(business)
        .filter(date__lte=date_to)
        .values("account_id")
        .annotate(
            opening_debit=Sum("debit", filter=Q(date__lt=date_from), default=ZERO),
            opening_credit=Sum("credit", filter=Q(date__lt=date_from), default=ZERO),
            period_debit=Sum("debit", filter=Q(date__gte=date_from), default=ZERO),
            period_credit=Sum("credit", filter=Q(date__gte=date_from), default=ZERO),
        )
    )
    by_account = {row["account_id"]: row for row in sums}

    report = TrialBalance(date_from=date_from, date_to=date_to, rows=[])
    totals = report.totals
    for account in Account.objects.for_business(business).order_by("code", "pk"):
        found = by_account.get(account.pk)
        if found is None and not (include_zero and account.is_active):
            continue
        found = found or {}
        row = TrialBalanceRow(account=account)
        row.opening_debit, row.opening_credit = _split(
            found.get("opening_debit", ZERO) - found.get("opening_credit", ZERO)
        )
        row.period_debit = found.get("period_debit", ZERO)
        row.period_credit = found.get("period_credit", ZERO)
        row.closing_debit, row.closing_credit = _split(
            row.opening_debit - row.opening_credit + row.period_debit - row.period_credit
        )
        if row.is_zero and not include_zero:
            continue
        report.rows.append(row)
        for name in (
            "opening_debit",
            "opening_credit",
            "period_debit",
            "period_credit",
            "closing_debit",
            "closing_credit",
        ):
            setattr(totals, name, getattr(totals, name) + getattr(row, name))
    return report
