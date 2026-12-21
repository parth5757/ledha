# ADR 0003 — Chart of accounts and posting engine

Status: accepted (Task 4) · Spec: development plan R4, 3.3 Money ·
Tests: testing plan A3 (I1, I2)

## Decisions

- The journal (`apps.ledger`) is the only source of truth for money. Reports read
  journal lines and nothing else. No balances are cached.
- `ledger.services.post_journal(business, user, date, lines, source_type, source_id,
  narration)` is the **only** way to write to the ledger.
  - Other modules build `Line(account, debit=…, credit=…)` lists and call it inside
    their own transaction.
  - It refuses the entry and writes nothing (422) when there are fewer than 2 lines.
  - It refuses a line with both or neither side, a negative amount, more than 2
    decimal places (never rounded silently), or an unknown or inactive account
    (another business's account looks unknown).
  - It refuses debits ≠ credits (`unbalanced_entry`), and a date in a closed
    financial year.
  - Floats raise `TypeError` (R2).
  - Each posting is audited as `post`, with all its lines.
- `reverse_journal(entry, user, date)` corrects an entry by posting its mirror.
  - Posted entries are never edited or deleted.
  - An entry can be reversed once (`already_reversed`, 409). A reversal cannot be
    reversed, and it cannot be dated before the original.
  - Reversals work even if an account has since been deactivated.
- **The database enforces this too.** A bug that bypasses the service still cannot
  corrupt the books:
  - **CHECK constraint `journal_line_one_side`:** exactly one of debit/credit is
    > 0.
  - **Deferred constraint triggers, at COMMIT:** every entry has ≥ 2 lines and
    Σ debit = Σ credit.
  - **BEFORE INSERT trigger:** a line's business matches its entry and account, and
    its date matches the entry's date.
  - **BEFORE UPDATE/DELETE triggers:** posted entries and lines cannot be changed,
    even by `queryset.update()` or raw SQL. TRUNCATE (test resets only) is not
    affected.
  - These live in migration `ledger/0002` (PostgreSQL only, as everywhere).
  - Django's test teardown runs deferred checks (`SET CONSTRAINTS ALL IMMEDIATE`), so
    every database test already verifies that the entries it left balance.
    `tests.conftest.run_commit_checks()` runs them mid-test.
- `JournalLine` copies the entry's `date` and `business`. Reports then filter on the
  index `(business, account, date)` without a join.
- **System accounts** (`ledger/chart.py`, 24 accounts):
  - These are the accounts listed in 3.3, plus Stock Adjustment, Output Cess and
    Input Cess (decision, Task 4).
  - `tenancy.setup.create_chart_of_accounts` creates them in `create_business`'s
    transaction.
  - Code finds them by `system_key` (`system_account(business, "output_cgst")`),
    never by code or name. Frontends translate their names by key.
  - Migration `ledger/0003` gave businesses that existed before Task 4 their
    accounts. It did not write audit entries.
- **Party accounts:** one `Account` per party, as 3.3 says (decision, Task 4). They
  are created in Task 5, together with `JournalLine.party`.
- **Trial balance:** `GET /reports/trial-balance/?date_from&date_to&include_zero`.
  - One row per account: opening, period debit/credit and closing, with balances in
    debit/credit columns.
  - The default period is the current financial year up to today (India date).
  - Until financial-year closing exists (Task 10), income and expense accounts carry
    earlier years' balances into the opening column.
- **`GET /accounts/`** is a read-only chart of accounts. Custom accounts and manual
  journal vouchers come with banking and expenses (decision, Task 4).
- **Permissions:** both endpoints are for owner and accountant (`view_reports` /
  `manage_accounts`). Billing, store and delivery staff get 403 (2.2.4).

## Reports in the test harness

- Reports subclass `apps.core.viewsets.TenantReportView`. It shares
  `TenantScopedMixin` with the tenant viewsets: login, then business, then role.
- The isolation test discovers reports. It checks 401 without login and 403 with
  another business's header.
- It also seeds data in two businesses using the report's entry in
  `REPORT_FACTORIES` (`tests/factories.py`). Business A's report must show A's data
  and none of B's.
- A new report fails the test until it has a factory, and the permissions matrix
  needs a row for it.

## Invariants (A3)

- `ledger.integrity.check_ledger(business)` returns every broken invariant:
  - I1 (each entry balances and has ≥ 2 lines)
  - I2 (the business's ledger balances)
  - I9 (lines match their entry's business and date)

  The nightly integrity job (Part B) will call it.
- `tests/invariants/test_ledger_invariants.py` (hypothesis) runs random sequences
  of balanced posts, unbalanced attempts and reversals.
  - After every step it checks the invariants and the database's commit-time
    check.
  - At the end it compares the trial balance, account by account, with balances
    computed independently from the operations.
  - A mutation check (breaking the opening-balance filter) made it fail as
    expected.
  - Later tasks add sales, purchases, payments and stock operations to the same test.

## Open points

- `post_journal` does not lock the financial year row. Year closing (Task 10) must
  make sure no posting slips in while a year is being closed.
