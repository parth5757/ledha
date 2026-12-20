# Ledha — Testing Plan

Two parts:
- **Part A — Before deployment:** everything that must pass before a release reaches production.
- **Part B — After deployment:** checks that run on the live system, right after a release and continuously.

For accounting software, a bug is not "the button looks wrong". A bug is "the shop owner filed a wrong GST return" or "stock says 40 but the shelf has 12". Testing effort goes where the money, tax and stock are.

---

## 0. Tools and test layout

| Layer | Tool |
|---|---|
| Backend unit & integration | `pytest`, `pytest-django`, `factory_boy`, `freezegun`, `hypothesis` (property-based tests) |
| Backend coverage | `pytest-cov` (target ≥ 90% on `services`, `gst`, `ledger`, `inventory`) |
| API contract | `drf-spectacular` schema check, `schemathesis` (fuzzes every endpoint from the OpenAPI schema) |
| Concurrency | `pytest` with threads/processes against a real PostgreSQL (never SQLite) |
| Shared TS packages | Vitest |
| Web components | Vitest + React Testing Library |
| Web end-to-end | Playwright |
| Mobile | Jest + React Native Testing Library; Maestro for end-to-end flows on an Android emulator and a real device |
| Desktop | Playwright's Electron support for end-to-end; manual printer tests |
| Load | k6 or Locust |
| Security | `bandit`, `pip-audit`, `pnpm audit`, OWASP ZAP baseline scan, manual checklist |
| Accessibility | axe (Playwright integration) |

Test data: factories create a full business (owner, GSTIN in Gujarat, two warehouses, 50 products across GST rates, 20 customers, 10 vendors). Never use production data in tests.

```
backend/tests/
  unit/          pure functions: GST math, numbering, amount in words, validators
  services/      service-layer tests with the database
  api/           endpoint tests: permissions, validation, tenant isolation
  invariants/    accounting and stock invariants, property-based
  concurrency/   parallel posting tests
  gst/           GSTR-1 / GSTR-3B golden-file tests
```

---

# PART A — Before deployment

## A1. Unit tests: calculation core

### A1.1 GST line calculation — required test vectors
Business state: Gujarat (24). All values in ₹.

| # | Case | Input | Expected |
|---|---|---|---|
| 1 | Intra-state, exclusive, 18% | qty 1, rate 1000 | taxable 1000.00, CGST 90.00, SGST 90.00, total 1180.00 |
| 2 | Inter-state (customer in Maharashtra), 18% | qty 1, rate 1000 | taxable 1000.00, IGST 180.00, total 1180.00 |
| 3 | Inclusive pricing, 18% | qty 1, MRP 118 | taxable 100.00, CGST 9.00, SGST 9.00, total 118.00 |
| 4 | Inclusive, odd amount, 5% | qty 3, rate 35 | gross 105.00, taxable 100.00, tax 5.00 split 2.50/2.50 |
| 5 | Odd paisa split, 5% | taxable 10.10 | tax 0.51 (0.505 rounded half up) → CGST 0.25, SGST 0.26 (difference on SGST) |
| 6 | Discount before tax | qty 2, rate 500, discount 100, 12% | taxable 900.00, tax 108.00 |
| 7 | 0% / exempt item | rate 50 | tax 0.00; appears in nil/exempt section of GSTR-1 |
| 8 | Mixed rates on one invoice | lines at 5%, 12%, 18% | per-rate tax correct; HSN summary groups by HSN + rate |
| 9 | Cess | product with cess rate | cess calculated on taxable value, separate field |
| 10 | Round-off | total 1179.60 | round-off +0.40, grand total 1180.00 |
| 11 | Round-off down | total 1180.49 | round-off −0.49, grand total 1180.00 |
| 12 | Fractional quantity | 1.250 kg × 80, 5% | taxable 100.00, tax 5.00 |
| 13 | Composition scheme business | any | no tax lines, document titled Bill of Supply |
| 14 | Unregistered customer, same state | | treated as B2C, CGST+SGST |
| 15 | Rate change by effective date | invoice dated before/after a rate change | correct rate for each date |

The **same vectors** run against the TypeScript preview in `@ledha/domain` (Vitest). Backend and frontend must produce identical numbers; a mismatch fails CI.

### A1.2 Other unit tests
- Amount in words, Indian system: 0, 1, 15, 100, 1,00,000 ("One Lakh"), 1,23,45,678.50 ("One Crore Twenty-Three Lakh … and Fifty Paise").
- `validateGSTIN`: valid, wrong length, wrong state code, wrong checksum, lowercase input normalized.
- PAN validation.
- Invoice number formatting: prefix, padding, FY label (`2627`), max 16 characters enforced.
- Financial year detection: 31-Mar and 1-Apr boundaries.
- Weighted average cost: in 10 @ 100, in 10 @ 120 → avg 110; out 5 → cost 550, avg stays 110.
- Interest calculation for loans (simple interest, partial periods).
- Salary calculation: full month, half days, leave, advance deduction, joining mid-month.
- Delivery status machine: every allowed transition passes; every disallowed one raises.

## A2. Service and integration tests (backend with PostgreSQL)

### A2.1 Sales
- Post invoice → number assigned, stock reduced per warehouse, revenue journal balanced, COGS journal correct, audit entry written.
- Post with insufficient stock → rejected when negative stock disallowed; accepted and flagged when allowed.
- Server ignores client-sent totals: send wrong totals, server stores correct ones.
- Cash sale → payment and allocation created, payment status "paid".
- Cancel → status cancelled, number retained, stock restored, reversal journal created, original journal untouched.
- Cannot edit a posted invoice (API returns error); can edit a draft.
- Cannot delete a posted invoice; can delete a draft.
- Credit note → stock in, output tax reversed, customer balance reduced, linked to original.
- Product edited after posting → old invoice's HSN/rate unchanged.
- PDF generated with all mandatory GST fields; Hindi/Gujarati text renders (check text extraction from PDF).

### A2.2 Purchases
- Post bill → stock in, average cost updated, input tax booked only for ITC-eligible lines, vendor credited.
- Cancel bill after some stock sold → blocked (or flagged) correctly.
- Debit note → stock out, input tax reversed.

### A2.3 Inventory
- Transfer: total stock across warehouses unchanged, cost preserved.
- Adjustment requires a reason, creates a journal entry.
- Opening stock creates movement and opening balance equity entry.
- Deactivated product cannot be added to new invoices but old invoices display fine.

### A2.4 Payments, banking, loans, expenses
- Partial payment, payment across multiple invoices, overpayment becomes advance, later allocation of advance.
- Bank CSV import: column mapping, duplicate detection on re-import, malformed rows reported with row numbers.
- Reconciliation match/unmatch keeps journal untouched.
- Borrow given/taken: disbursement, repayment, interest each post correct journal lines; outstanding correct.
- Expense with GST: input tax booked; without GST: full amount to expense.

### A2.5 HR and delivery
- Salary run → expense and payable journals; paying clears payable.
- Delivery role user sees only own deliveries; cash collected on delivery posts to the staff cash account.

### A2.6 Numbering
- Series resets on 1 April.
- Two businesses have independent series.
- Device-reserved blocks never overlap; block exhaustion handled.

## A3. Accounting and stock invariants (property-based)

Use `hypothesis` to generate random sequences of operations (purchases, sales, returns, payments, transfers, adjustments, cancellations) for a business, then assert:

| Invariant | Check |
|---|---|
| I1 | Every journal entry: Σ debit = Σ credit |
| I2 | Trial balance: Σ all debits = Σ all credits for the business |
| I3 | For every (product, warehouse): `StockBalance.quantity` = Σ `StockMovement.quantity` |
| I4 | Inventory account balance = Σ (stock quantity × average cost) within ₹1 rounding tolerance |
| I5 | Each party's ledger balance = invoices − credit notes − allocated payments (receivables side; mirror for payables) |
| I6 | Invoice `amount_paid` = Σ its allocations |
| I7 | GSTR-1 total taxable value and tax = totals from posted sales minus credit notes for the period |
| I8 | Output tax ledger balance for the period = GST computed in GSTR-3B section 3.1 |
| I9 | No journal line or stock movement belongs to a different business than its source document |
| I10 | P&L net profit = change in equity from operations for the period |

These same checks become the **nightly production integrity job** (Part B).

## A4. Concurrency tests (real PostgreSQL)

- 20 parallel sales of the same product with stock 10 and negative stock disallowed → exactly 10 succeed, stock ends at 0, never negative.
- 50 parallel invoice posts → 50 unique, consecutive numbers, no duplicates.
- Same request sent twice with the same `Idempotency-Key` in parallel → one invoice created.
- Parallel transfer A→B and B→A of the same product → no deadlock (test finishes within timeout), totals preserved.
- Payment allocation to the same invoice from two requests → cannot over-allocate.

## A5. API tests

### A5.1 Tenant isolation (most important security test)
For **every** endpoint generated from the URL conf:
- User of Business A requests Business B's object IDs → 404 (not 403, to avoid revealing existence).
- User of Business A sends `X-Business-ID` of Business B → 403.
- Create with a foreign key pointing to Business B's object (e.g., B's product on A's invoice) → validation error.
- List endpoints never return B's rows.
Write this as one parametrized test that discovers endpoints automatically, so new endpoints are covered without remembering.

### A5.2 Permissions
Matrix test: every role × every endpoint × every method → expected allow/deny. Billing staff responses must not contain `purchase_price`, `margin`, or cost fields.

### A5.3 Validation and contract
- `schemathesis` run against the OpenAPI schema: no 500 errors for any generated input.
- Error responses follow the standard error format.
- Money fields are strings with two decimals.
- Pagination, filters and search behave as documented.

### A5.4 Auth
- Login, refresh rotation, reuse of an old refresh token rejected, logout blacklists token.
- Rate limits on login/OTP/password reset trigger.
- Deactivated membership loses access immediately on next request.

## A6. GST report tests (golden files)

- Build a fixed dataset for one month: B2B intra and inter-state, B2C small and large inter-state, credit notes (registered/unregistered), exempt sales, cancelled invoices, purchases with and without ITC.
- Expected GSTR-1 JSON and GSTR-3B figures are written by hand **and checked by a Chartered Accountant once**. Store them as golden files.
- Test compares generated output to golden files exactly.
- Before each release that touches GST: generate JSON from the test dataset and validate it with the official GST offline tool/portal validator.
- Data quality screen lists every intentionally broken record in a seeded "bad data" set (missing HSN, invalid GSTIN, etc.).

## A7. Report tests
- Every report against the fixed dataset returns known totals.
- Date range boundaries inclusive; financial-year filters correct.
- Excel and PDF exports open without errors; totals in the export equal on-screen totals.
- Billing staff cannot access cost or profit reports.

## A8. Frontend tests

### A8.1 Web (Vitest + Testing Library)
- Invoice editor: adding lines updates totals; switching customer state switches CGST/SGST ↔ IGST; inclusive pricing toggle; keyboard shortcuts work.
- Forms show server validation errors on the correct field.
- Money formatting in Indian grouping.
- Role-based UI hides restricted actions.
- Translations: no missing keys in Hindi and Gujarati (a test scans translation files).

### A8.2 Web end-to-end (Playwright)
Critical journeys, run in CI:
1. Register → business setup wizard → add product → add customer → create and post invoice → download PDF.
2. Purchase bill → stock increases → sale → stock decreases → stock report correct.
3. Partial payment → outstanding report updated.
4. Sales return → stock and outstanding updated.
5. Generate GSTR-1 for the month → export JSON.
6. Invite staff with billing role → staff cannot see reports.
7. Bank CSV import → reconcile one line.
8. Switch business → data changes completely.
Run on Chromium, Firefox, WebKit, and a mobile viewport. Include axe accessibility checks on key pages.

### A8.3 Mobile
- Unit/component tests for cart, totals, offline queue logic.
- Maestro flows on an Android emulator: login → quick bill → post → share PDF; barcode scan with a test image; delivery person marks delivered.
- **Offline tests:**
  - Airplane mode → create 5 bills → all print with valid reserved numbers → reconnect → all 5 appear on server once, in order.
  - Kill the app mid-sync → restart → no duplicates (idempotency).
  - Server rejects one queued bill → it appears in "needs attention"; others sync.
  - Reserved number block nearly exhausted while offline → user warned.
- Real devices: at least one low-end Android phone (2–3 GB RAM, older Android version) and one recent one. Kirana shops use cheap phones.

### A8.4 Bluetooth printer test matrix (manual, on the supported printer model)

| Test | Expected |
|---|---|
| First pairing from settings | Paired, test print succeeds |
| Print 1-line bill, 40-line bill | Correct layout, no cut-off text, paper cut/feed correct |
| 58 mm and 80 mm layouts | Columns aligned, totals right-aligned |
| Long product names | Wrapped, not overflowing |
| Hindi/Gujarati business name | Readable (bitmap) or falls back as designed |
| Printer turned off before print | Clear error, bill still saved, reprint option |
| Paper runs out mid-print | Error shown, reprint works |
| Bluetooth turned off on phone | Prompt to enable |
| App restart | Auto-reconnects to last printer |
| 20 bills in a row quickly | No dropped or garbled prints |
| Phone + printer 5 m apart / through counter | Prints or fails gracefully |

### A8.5 Desktop (Electron)
- Installs on a clean Windows 10 and Windows 11 machine (no dev tools installed).
- Login, billing, printing to an A4 printer and a USB thermal printer.
- USB barcode scanner adds items in the invoice screen.
- Auto-update from version N to N+1 works and keeps the user logged in.
- Security: renderer has no access to Node (`window.require` undefined), navigation to external sites blocked, only the preload API exposed.
- Behaviour when internet drops: clear "offline" banner, no data loss in a form being edited (draft kept locally).

## A9. Performance tests (staging, production-like size)

Seed a business with 100,000 invoices, 5,000 products, 2,000 parties, 1,000,000 stock movements.

| Operation | Target (p95) |
|---|---|
| Product search | < 200 ms |
| Post an invoice with 20 lines | < 500 ms |
| Invoice list page | < 300 ms |
| Stock summary | < 1 s |
| Trial balance / P&L for a year | < 3 s |
| GSTR-1 for a month | < 5 s (or async job) |
| PDF generation | < 3 s in background |

Load test with k6: 50 concurrent users doing a realistic mix (70% billing, 20% lookups, 10% reports) for 15 minutes on the production-size VPS. No errors, targets met, memory stable. Use `django-debug-toolbar`/`nplusone` in development to catch N+1 queries; add a test that asserts the number of queries for list endpoints.

## A10. Security tests

- [ ] Tenant isolation suite (A5.1) passes
- [ ] Permission matrix (A5.2) passes
- [ ] `bandit`, `pip-audit`, `pnpm audit` — no high/critical issues
- [ ] OWASP ZAP baseline scan on staging — no high findings
- [ ] SQL injection attempts on search/filter params → no errors, no data leak (ORM only; review any raw SQL)
- [ ] XSS: product name `<script>alert(1)</script>` renders as text in web, PDF and thermal receipt
- [ ] File upload: only images/PDF accepted, size limit enforced, files served from object storage with non-guessable URLs or signed URLs
- [ ] CSV import: formula injection (`=CMD(...)`) neutralized in Excel exports
- [ ] Brute-force login throttled
- [ ] JWTs expire; refresh rotation and blacklist work
- [ ] PAN/Aadhaar/bank numbers encrypted at rest and masked in API responses and logs
- [ ] No secrets in the repo (`gitleaks` in CI)
- [ ] `check --deploy` clean; security headers present on API and web

## A11. Migration and data tests
- Run all migrations from zero on an empty database.
- Restore a copy of the staging database (anonymized) and run the new migrations on it; time them.
- Old app version (previous mobile/desktop release) works against the new API — run the previous release's API test suite against the new backend.

## A12. User acceptance testing (UAT)
Before the first public release, and before any big feature:
- 2–3 real shop owners use the staging build in their shop for a full week of real billing (dual-running alongside their current method).
- Their accountant/CA reviews one month's GSTR-1, GSTR-3B, P&L and stock report.
- Watch them use it in person. Record every hesitation. Fix the top problems before launch.

## A13. Release gate (all must be true)
- [ ] All automated tests green in CI (backend, invariants, concurrency, API, GST golden files, web, mobile, Playwright)
- [ ] Coverage targets met on core modules
- [ ] Performance targets met on staging
- [ ] Security checklist complete
- [ ] Printer matrix passed for this release (if mobile/desktop changed)
- [ ] Migrations tested on a staging copy; pre-deploy backup plan ready
- [ ] Release notes written (English, Hindi, Gujarati for user-facing changes)

---

# PART B — After deployment

## B1. Immediately after each production deploy (smoke tests, automated in CD)
Run against production with a dedicated **internal test business** (flagged so it is excluded from metrics and never shown to others):
1. `GET /api/v1/health/` → 200, database and Redis OK.
2. Login as the test user, refresh token.
3. Create a draft invoice → post → PDF job completes → PDF downloads.
4. Stock of the test product decreased; cancel the invoice → stock restored.
5. Product search returns results.
6. One report (trial balance) loads.
7. Web app at `app.ledha.in` loads, login works (Playwright smoke run).
8. Sentry: no new error types in the 15 minutes after deploy.
9. Celery worker and beat running (`celery inspect ping`).
If any step fails → rollback (deployment guide, section 12).

## B2. Mobile and desktop releases
- Staged rollout (10–20%) on Play Store; watch Sentry crash-free sessions and ANR rate for 24–48 hours before 100%.
- Install the store build on a real device and run: login, quick bill, print, offline bill, sync.
- Desktop: install the published release on a clean Windows machine; verify an existing installation auto-updates.
- Check that `min_supported_version` in `/app-config/` is set correctly.

## B3. Continuous monitoring (always on)

| Check | Frequency | Action on failure |
|---|---|---|
| Uptime `/health/` | Every minute | Alert immediately |
| Error rate and new errors (Sentry) | Real time | Investigate same day; critical within hours |
| API p95 latency | Continuous | Investigate if over target for 15 min |
| Disk, memory, CPU | Continuous | Alert at thresholds |
| Celery queue length and failed tasks | Continuous | Alert on failures |
| Backup completed | Nightly | Alert if missing |
| SSL certificate expiry | Daily | Alert 14 days before |

## B4. Nightly data integrity job (production)
A Celery beat task runs invariants I1–I9 from section A3 for every business:
- Unbalanced journal entries.
- Trial balance not zero.
- Stock balance ≠ sum of movements.
- Invoice `amount_paid` ≠ sum of allocations.
- Cross-tenant references.
- Offline queue items stuck for more than 24 hours.
Any failure → alert you with the business and record IDs. **Never auto-fix accounting data**; investigate, find the bug, fix the code, then correct data with an audited adjustment.

## B5. Periodic checks

| Check | Frequency |
|---|---|
| Restore drill from backup (deployment guide 7.2) | Monthly |
| Dependency vulnerability scan (`pip-audit`, `pnpm audit`, Dependabot) | Weekly |
| OWASP ZAP scan of production web and API | Monthly |
| Review GST rule changes (CBIC notifications, GSTN schema updates); update rates/exporters and golden files | Monthly, and before each return due date |
| Compare one pilot customer's GSTR-1 export with what the portal accepts | Each filing period at first |
| Review slow queries (`pg_stat_statements`) | Monthly |
| Access review: who has server, database, GitHub, store access | Quarterly |
| Rollback drill on staging | Quarterly |
| Financial year rollover test on staging before 1 April | Yearly (March) |

## B6. User-facing verification
- In-app "report a problem" with automatic attachment of app version, business id and last request ids.
- Track: bills created per shop per day, print failures, sync failures, report export failures. A drop in bills for a shop usually means they stopped using Ledha; call them.
- After each release, contact 2–3 active shop owners and ask whether anything broke.

## B7. Incident handling
1. Detect (alert or user report).
2. Assess: is money, tax or stock data wrong, or is it only availability?
3. Contain: rollback, disable the feature with a feature flag, or put the app in read-only mode.
4. Fix and verify with the integrity job.
5. Tell affected users clearly what happened and what they need to do (for example, re-check an invoice).
6. Write a short postmortem and add a test that would have caught it.
