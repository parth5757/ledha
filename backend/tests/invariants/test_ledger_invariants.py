"""Ledger invariants, property-based (testing plan A3: I1 and I2).

Hypothesis generates random sequences of operations on one business: balanced entries
(1-4 transfers between 8 accounts), attempts at unbalanced entries, reversals of
random earlier entries (some already reversed, some reversals themselves), new parties
with opening balances, and changes to those opening balances. After every operation:
- I1: every entry balances (checked by ``check_ledger`` and by the database's
  commit-time trigger);
- I2: the whole ledger balances.
At the end, a trial balance for a random date window must balance and match, account by
account, balances computed independently from the operations that succeeded.

Later tasks add purchases, sales, returns, payments and stock operations here.
"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.extra.django import TestCase

from apps.core.exceptions import BusinessRuleError, ConflictError
from apps.ledger import services
from apps.ledger.integrity import check_ledger
from apps.ledger.models import AccountType, JournalEntry, JournalLine
from apps.ledger.reports import trial_balance
from apps.ledger.services import Line
from apps.numbering.services import financial_year_for
from apps.parties import services as parties
from apps.parties.models import BalanceType, PartyType
from tests.conftest import run_commit_checks
from tests.factories import make_account, make_business

FIRST_DAY, LAST_DAY = date(2025, 4, 1), date(2027, 3, 31)  # two financial years
N_ACCOUNTS = 8

amounts = st.decimals(
    min_value=Decimal("0.01"), max_value=Decimal("999999999.99"), places=2, allow_nan=False
)
days = st.dates(min_value=FIRST_DAY, max_value=LAST_DAY)
transfers = st.lists(
    st.tuples(st.integers(0, N_ACCOUNTS - 1), st.integers(0, N_ACCOUNTS - 1), amounts),
    min_size=1,
    max_size=4,
)
openings = st.one_of(st.just(Decimal("0.00")), amounts)
balance_types = st.sampled_from(BalanceType.values)
operations = st.lists(
    st.one_of(
        st.tuples(st.just("post"), days, transfers),
        st.tuples(
            st.just("unbalanced"),
            days,
            transfers,
            st.decimals(min_value=Decimal("0.01"), max_value=Decimal("1000"), places=2),
        ),
        st.tuples(st.just("reverse"), st.integers(0, 100), st.integers(0, 60)),
        st.tuples(
            st.just("party"),
            st.sampled_from(PartyType.values),
            openings,
            balance_types,
        ),
        st.tuples(st.just("reopen"), st.integers(0, 100), openings, balance_types),
    ),
    min_size=1,
    max_size=12,
)

SETTINGS = settings(
    max_examples=60,
    deadline=None,
    database=None,  # no .hypothesis/ folder in the repo
    suppress_health_check=[HealthCheck.too_slow],
)


def lines_for(accounts, transfer_list) -> list[Line]:
    lines = []
    for debit_index, credit_index, amount in transfer_list:
        lines.append(Line(accounts[debit_index], debit=amount))
        lines.append(Line(accounts[credit_index], credit=amount))
    return lines


class LedgerInvariantTests(TestCase):
    def make_books(self):
        business = make_business()
        services.ensure_system_accounts(business=business, user=None)
        financial_year_for(business, FIRST_DAY)  # the first year: opening balances go here
        accounts = [
            services.system_account(business, key)
            for key in ("cash", "bank", "sales", "output_cgst", "capital")
        ] + [make_account(business, type=t) for t in AccountType.values[:3]]
        assert len(accounts) == N_ACCOUNTS
        return business, accounts

    def assert_healthy(self, business):
        run_commit_checks()  # the database's own commit-time balance check
        self.assertEqual(check_ledger(business), [])

    @SETTINGS
    @given(ops=operations, window=st.tuples(days, days))
    def test_ledger_invariants_hold(self, ops, window):
        business, accounts = self.make_books()
        # What the books must contain: (account id, date, debit, credit) of every line.
        expected_lines: list[tuple] = []
        entries: list[JournalEntry] = []
        party_list = []
        equity = services.system_account(business, "opening_balance_equity")

        def expect_opening(party, amount, balance_type, sign=1):
            """Lines of an opening entry (sign=-1: of its reversal)."""
            if not amount:
                return
            own, eq = party.ledger_account_id, equity.pk
            debit_account, credit_account = (
                (own, eq) if (balance_type == BalanceType.RECEIVABLE) == (sign == 1) else (eq, own)
            )
            expected_lines.append((debit_account, FIRST_DAY, amount, Decimal(0)))
            expected_lines.append((credit_account, FIRST_DAY, Decimal(0), amount))

        for op in ops:
            if op[0] == "post":
                _, day, transfer_list = op
                lines = lines_for(accounts, transfer_list)
                entry = services.post_journal(
                    business=business, user=None, date=day, lines=lines, source_type="test"
                )
                entries.append(entry)
                expected_lines += [
                    (line.account.pk, day, Decimal(line.debit), Decimal(line.credit))
                    for line in lines
                ]

            elif op[0] == "unbalanced":
                _, day, transfer_list, extra = op
                lines = lines_for(accounts, transfer_list)
                lines[0] = Line(lines[0].account, debit=lines[0].debit + extra)
                before = (JournalEntry.objects.count(), JournalLine.objects.count())
                with self.assertRaises(services.UnbalancedEntry):
                    services.post_journal(
                        business=business, user=None, date=day, lines=lines, source_type="test"
                    )
                self.assertEqual(
                    (JournalEntry.objects.count(), JournalLine.objects.count()), before
                )

            elif op[0] == "party":
                _, party_type, amount, balance_type = op
                party = parties.create_party(
                    business=business,
                    user=None,
                    data={
                        "type": party_type,
                        "name": f"Party {len(party_list)}",
                        "opening_balance": amount,
                        "opening_balance_type": balance_type,
                    },
                )
                party_list.append(party)
                expect_opening(party, amount, balance_type)

            elif op[0] == "reopen":
                _, pick, amount, balance_type = op
                if not party_list:
                    continue
                party = party_list[pick % len(party_list)]
                old = (party.opening_balance, party.opening_balance_type)
                party = parties.update_party(
                    party,
                    user=None,
                    data={"opening_balance": amount, "opening_balance_type": balance_type},
                )
                party_list[pick % len(party_list)] = party
                if old != (amount, balance_type):
                    expect_opening(party, *old, sign=-1)
                    expect_opening(party, amount, balance_type)
                self.assertEqual(
                    parties.balance_of(party), self.party_balance(party, expected_lines)
                )

            else:
                _, pick, days_later = op
                if not entries:
                    continue
                entry = entries[pick % len(entries)]
                can_reverse = (
                    not entry.is_reversal
                    and not JournalEntry.objects.filter(reverses=entry).exists()
                )
                day = entry.date + timedelta(days=days_later)
                if not can_reverse:
                    with self.assertRaises((BusinessRuleError, ConflictError)):
                        services.reverse_journal(entry, user=None, date=day)
                    continue
                reversal = services.reverse_journal(entry, user=None, date=day)
                entries.append(reversal)
                expected_lines += [
                    (line.account_id, day, line.credit, line.debit) for line in entry.lines.all()
                ]

            self.assert_healthy(business)

        self.assert_trial_balance(business, accounts, expected_lines, *sorted(window))

    def assert_trial_balance(self, business, accounts, expected_lines, date_from, date_to):
        report = trial_balance(business, date_from=date_from, date_to=date_to, include_zero=True)
        self.assertTrue(report.is_balanced)  # I2

        opening, period_debit, period_credit = (defaultdict(Decimal) for _ in range(3))
        for account_id, day, debit, credit in expected_lines:
            if day < date_from:
                opening[account_id] += debit - credit
            elif day <= date_to:
                period_debit[account_id] += debit
                period_credit[account_id] += credit

        rows = {row.account.pk: row for row in report.rows}
        account_ids = {account.pk for account in accounts} | {line[0] for line in expected_lines}
        for account_id in account_ids:
            row = rows[account_id]
            self.assertEqual(row.opening_debit - row.opening_credit, opening[account_id])
            self.assertEqual(row.period_debit, period_debit[account_id])
            self.assertEqual(row.period_credit, period_credit[account_id])
            self.assertEqual(
                row.closing_debit - row.closing_credit,
                opening[account_id] + period_debit[account_id] - period_credit[account_id],
            )
            # A balance sits on one side only.
            self.assertTrue(row.opening_debit == 0 or row.opening_credit == 0)
            self.assertTrue(row.closing_debit == 0 or row.closing_credit == 0)

    @staticmethod
    def party_balance(party, expected_lines) -> Decimal:
        own = party.ledger_account_id
        return sum(
            (debit - credit for account, _day, debit, credit in expected_lines if account == own),
            Decimal(0),
        )

    @SETTINGS
    @given(transfer_list=transfers, day=days)
    def test_a_reversed_entry_nets_to_zero(self, transfer_list, day):
        business, accounts = self.make_books()
        entry = services.post_journal(
            business=business,
            user=None,
            date=day,
            lines=lines_for(accounts, transfer_list),
            source_type="test",
        )
        services.reverse_journal(entry, user=None, date=day)
        self.assert_healthy(business)
        report = trial_balance(business, date_from=FIRST_DAY, date_to=LAST_DAY)
        for row in report.rows:
            self.assertEqual(row.closing_debit, 0)
            self.assertEqual(row.closing_credit, 0)
