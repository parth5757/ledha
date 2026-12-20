# Ledha — Building with Claude Code

Step-by-step guide to building Ledha with Claude Code, from an empty folder to a working v1 a shop owner can test.

This guide replaces the earlier chat instructions. Follow it in order.

---

## 1. How to use Claude Code on this project

Five rules. Breaking them is how projects like this end up rewritten.

1. **One task per session.** Never ask Claude Code to "build the plan". Each task in section 5 is one session.
2. **Plan first, code second.** Use plan mode (press `Shift+Tab` until the prompt shows plan mode). Read the plan, correct it, then approve.
3. **You review every diff in money, stock and tax code.** If you cannot explain why a journal entry balances, do not commit it.
4. **Commit after every working task.** If Claude Code makes a mess, `git checkout .` or `git reset --hard` takes you back.
5. **`/clear` between tasks.** A long conversation fills the context and quality drops. CLAUDE.md carries the rules into each new session.

**Signs a task is too big:** more than ~15 files changed, tests keep failing in new ways, or you have gone back and forth more than 5–6 times. Stop, `/clear`, split it.

---

## 2. One-time setup (you do this, outside Claude Code)

### 2.1 Install
- Git, Docker Desktop, Python 3.12, Node.js LTS, pnpm (`npm i -g pnpm`).
- A code editor (VS Code).
- Claude Code (already installed).

### 2.2 Create the project
```bash
mkdir ledha
cd ledha
git init
mkdir docs
```
Put these files in `docs/`:
- `Ledha_Development_Plan.md` (the spec)
- `Ledha_Testing_Plan.md` (the tests)
- `Ledha_Claude_Code_Guide.md` (this file)

Do **not** put the deployment guide in `docs/` yet. Hosting is not decided, and Claude Code will try to follow anything it finds there. Keep it somewhere else until you need it.

### 2.3 Create a private GitHub repo
```bash
git add docs
git commit -m "Add project docs"
git branch -M main
git remote add origin git@github.com:parth5757/ledha.git
git push -u origin main
```
Keep the repo private.

---

## 3. Session 0 — create CLAUDE.md

Open a terminal in the `ledha` folder, run `claude`, and paste:

```
Read docs/Ledha_Development_Plan.md and docs/Ledha_Testing_Plan.md fully.

Create CLAUDE.md at the repo root. Every future session will follow it. It must contain:

1. Project summary: Ledha, accounting/billing/inventory SaaS for Indian SMEs and MSMEs.
   Stack: Django + DRF, PostgreSQL, React (web), Expo React Native (mobile), Electron (desktop).

2. Engineering rules R1–R10 from section 0.2 of the development plan, copied exactly.

3. Portability rules (hosting is NOT chosen yet):
   - PostgreSQL only, run locally via docker-compose. Never SQLite, not even in tests.
   - All configuration from environment variables (django-environ, DATABASE_URL, REDIS_URL).
   - File storage only through django-storages (local filesystem in dev).
   - Backend has a Dockerfile and a /api/v1/health/ endpoint.
   - Store times in UTC.
   - No hosting-provider-specific code or config of any kind.

4. Repo layout from section 1.2 of the development plan.

5. Build order from section 5 of the development plan.

6. Definition of Done from section 4 of the development plan.

7. Working rules for Claude:
   - Work on one task at a time; never start the next task unasked.
   - Always propose a plan (files, models, services, endpoints, tests) and wait for approval before writing code.
   - Money is Decimal, never float. Money in JSON is a string.
   - Business logic lives in services, never in views or serializers.
   - Every money or stock change goes through the ledger and inventory services.
   - Never hand-write API types; regenerate the client from OpenAPI.
   - Write tests with the code. Run the full backend test suite before saying a task is done, and show the result.
   - Never weaken or delete a test to make it pass. If a test seems wrong, stop and ask me.
   - Never commit .env files or secrets.
   - When the spec is unclear, ask me instead of guessing.

8. Commands section (fill in once they exist): how to start services, run backend tests, run frontend tests, lint, regenerate the API client.

Do not write any application code. Show me CLAUDE.md when done.
```

**Your job:** read CLAUDE.md line by line. Fix anything wrong. Commit it:
```bash
git add CLAUDE.md && git commit -m "Add CLAUDE.md"
```

---

## 4. The prompt template for every task

Every task in section 5 uses this shape. Start in plan mode.

```
Task <N>: <name>
Spec: docs/Ledha_Development_Plan.md sections <...>
Tests: docs/Ledha_Testing_Plan.md sections <...>
<extra instructions from the task>

Make a plan first. Wait for my approval. Then implement, run all tests, and show me the output.
```

After Claude Code says it is done, run the **review checklist** (section 6), commit, then `/clear`.

---

## 5. Task sequence

Do these in order. Do not skip ahead. Each task lists what to paste and what you must check yourself.

### Phase A — Foundation

#### Task 1: Monorepo skeleton
```
Task 1: Monorepo skeleton
Spec: development plan sections 1.2, 1.3, 3.1
Set up:
- backend/ Django project, settings split into base/dev/test, config from env vars, .env.example
- docker-compose.yml with PostgreSQL 16 and Redis 7 for local development
- backend Dockerfile and a /api/v1/health/ endpoint that checks the database and Redis
- pytest + pytest-django running against PostgreSQL, ruff for linting
- pnpm workspace with empty apps/web, apps/mobile, apps/desktop, packages/api-client, packages/domain, packages/ui-tokens
- GitHub Actions CI: backend lint + tests with a Postgres service, frontend lint + typecheck
- .gitignore covering .env, node_modules, venvs, build output
Create empty Django apps listed in section 3.1 only if needed for structure; no models yet.
Update the Commands section of CLAUDE.md.
No business features.
```
**You check:** `docker compose up -d` works, `/api/v1/health/` returns 200, tests run, CI goes green on GitHub.

#### Task 2: Core patterns
```
Task 2: Core patterns
Spec: development plan 3.2.1–3.2.8 (except Celery jobs beyond basic setup)
Tests: testing plan A5.1, A5.3 error format
Build: TenantModel base, TenantManager, business middleware reading X-Business-ID,
TenantViewSet, service-layer convention, standard error format, idempotency (3.2.4),
audit log (3.2.7), numbering service with select_for_update (3.2.3, R7), basic Celery setup.
Include the automatic tenant-isolation test that discovers every endpoint (A5.1),
so future endpoints are covered without extra work.
```
**You check:** read the tenant isolation test. Make sure it really discovers endpoints and would fail if a viewset forgot to filter by business.

#### Task 3: Auth, businesses and roles
```
Task 3: Users, authentication, businesses, roles
Spec: development plan 3.4.1, 2.2.4 roles, 3.2.6 auth and security, 3.3 Tenancy
Tests: testing plan A5.2 permissions matrix, A5.4 auth
Include: custom User model (must exist before the first migrate), JWT with refresh rotation
and blacklist, Argon2, throttling on login/reset, create_business service that sets up
FinancialYear, default Warehouse, NumberSeries in one transaction.
Leave chart of accounts creation as a hook; Task 4 fills it.
```
**You check:** a user of business A cannot see business B. A billing-staff user gets 403 on owner-only endpoints.

#### Task 4: Ledger (the heart of the system)
```
Task 4: Chart of accounts and posting engine
Spec: development plan R4, 3.3 Money (Account, JournalEntry, JournalLine), system accounts list
Tests: testing plan A3 invariants I1 and I2, written as property-based tests with hypothesis
Build: system accounts created per business in create_business, a single post_journal()
service that refuses unbalanced entries, reversal entries (never edit or delete posted entries),
DB constraint that each line has exactly one of debit/credit non-zero.
Add trial balance as the first report endpoint.
```
**You check:** try to post an unbalanced entry through the shell. It must fail. Read the hypothesis test and understand it.

**Commit and tag:** `git tag foundation-done`. If anything in Tasks 1–4 feels shaky, fix it now. Every later task sits on these four.

### Phase B — Masters and inventory

#### Task 5: Master data
```
Task 5: Masters
Spec: development plan 3.3 Catalog, Parties, Inventory (Warehouse only); 3.4.2
Tests: testing plan A1.2 GSTIN/PAN validation
Build: Category, Unit (with UQC), TaxRate with effective dates, Product, Party, Warehouse.
Seed data commands: GST rates, UQC units, Indian state codes.
Deactivate instead of delete once a record is used.
Excel bulk import for products and parties: validate the whole file first, report row errors,
import in one transaction.
```

#### Task 6: Inventory service
```
Task 6: Inventory
Spec: development plan 3.4.3, R5
Tests: testing plan A1.2 weighted average, A2.3, A3 invariants I3 and I4, A4 concurrency tests
Build: move_stock() as the only function that changes stock, weighted average cost,
StockBalance locked with select_for_update in consistent order, transfers, adjustments with
reason and journal entry, opening stock with journal entry, negative-stock setting.
Concurrency tests must run against real PostgreSQL with parallel threads.
```
**You check:** run the concurrency test several times. It must pass every time, not just once.

### Phase C — Tax, purchases, sales, money

#### Task 7: GST engine (line math only)
```
Task 7: GST calculation engine
Spec: development plan 3.4.12 "Line calculation" only (not GSTR-1/3B yet)
Tests: testing plan A1.1, all 15 test vectors, exactly as written
Build a pure-Python module with Decimal and ROUND_HALF_UP. No database access in the math.
Also build the same calculation in packages/domain (TypeScript, decimal.js) and run the same
15 vectors there with Vitest. Backend and frontend must produce identical results.
```
**You check:** work out vectors 3, 4, 5 and 10 by hand on paper. Make sure the expected values in the tests are right, not just that the tests pass.

#### Task 8: Purchases
```
Task 8: Purchases
Spec: development plan 3.4.4, 3.3 Sales and purchases
Tests: testing plan A2.2, A3 invariants
Draft → posted → cancelled. post_bill() in one transaction: recalculate, stock in, journal, number, audit.
Debit notes. Server ignores client totals.
```

#### Task 9: Sales and invoices
```
Task 9: Sales invoices
Spec: development plan 3.4.5, R3, R7
Tests: testing plan A2.1, A3 invariants, A4 concurrency (numbering and stock)
post_invoice() exactly as the 8 steps in 3.4.5. Cash sale creates payment in the same transaction.
Cancel and credit notes. HSN and rate copied onto lines at posting.
```
**You check:** post a sale in the Django shell, then look at the journal lines and stock movements it created. Do the debits and credits make sense to you?

#### Task 10: Invoice PDF
```
Task 10: Invoice PDF
Spec: development plan 3.4.5 PDF paragraph
WeasyPrint, HTML template, all mandatory GST fields, amount in words (Indian system),
Bill of Supply for composition businesses, Noto fonts for Hindi and Gujarati.
Generated in a Celery task; endpoint returns job id, then file.
```
**You check:** open the PDF. Compare it with a real GST invoice from any shop.

#### Task 11: Payments and expenses
```
Task 11: Payments and expenses
Spec: development plan 3.4.6, 3.4.9
Tests: testing plan A2.4 (payments and expenses parts), A3 invariants I5 and I6
Receipts, payments, allocation to multiple documents, advances, outstanding from the ledger.
Expenses with optional input GST and receipt photo.
```

#### Task 12: Core reports
```
Task 12: Core reports
Spec: development plan 3.4.13, accounting, sales, purchases, receivables/payables, inventory rows only
Tests: testing plan A7
Trial balance (exists), P&L, balance sheet, party ledger, day book, sales register,
purchase register, outstanding with ageing, stock summary, low stock.
Export to Excel and PDF via Celery.
```

**Commit and tag:** `git tag backend-v1-done`.

### Phase D — Frontends

#### Task 13: Shared frontend packages
```
Task 13: Shared frontend foundation
Spec: development plan 2.1
Generate packages/api-client from the OpenAPI schema (drf-spectacular + openapi-typescript or orval),
add a CI check that fails if the schema is stale.
Complete packages/domain: formatINR, amountInWords, validateGSTIN, validatePAN,
Zod schemas, receipt layout engine for 32 and 48 columns.
```

#### Task 14: Web app shell
```
Task 14: Web app shell
Spec: development plan 2.2.1, 2.1 auth and business switching
Vite + React + TypeScript + Tailwind + shadcn/ui + TanStack Query + React Router.
Login, register, business setup wizard, business switcher, layout with sidebar, role-aware menu,
i18next with English, Hindi, Gujarati from the first screen. Silent token refresh.
```

#### Task 15: Web masters and inventory screens
```
Task 15: Web masters and inventory
Spec: development plan 2.2.3 rows Masters, Inventory, Warehouses
List screens with server-side pagination, filters, search; forms with server validation errors.
```

#### Task 16: Web invoice and purchase editors
```
Task 16: Invoice and purchase editors
Spec: development plan 2.2.2, 2.2.3 rows Sales and Purchases
Tests: testing plan A8.1, A8.2 journeys 1–4
Keyboard-first invoice editor with live totals from packages/domain. Server is final.
Playwright tests for journeys 1–4.
```
**You check:** create 10 invoices using only the keyboard. If it is slower than writing a bill by hand, the screen is not done.

#### Task 17: Web payments, expenses, reports, dashboard
```
Task 17: Web money screens, reports, dashboard
Spec: development plan 2.2.3 rows Dashboard, Payments, Expenses, Reports, Settings, Audit
```

**Commit and tag:** `git tag web-v1-done`.

#### Task 18: Mobile app shell and quick billing
```
Task 18: Mobile app and quick billing
Spec: development plan 2.3.1, 2.3.2 (quick billing, stock, money, dashboard rows only)
Expo with a development build (not Expo Go), Expo Router, same api-client and domain packages.
Login, business switch, POS screen with product search and barcode scan, cart, post invoice,
share PDF. Android first.
```

#### Task 19: Bluetooth printing
**Buy the printer before this task.** Pick one model and support only that one.
```
Task 19: Bluetooth thermal printing
Spec: development plan 2.3.3
Tests: testing plan A8.4 matrix (I will run it manually)
Target printer: <model name>. Receipt engine from packages/domain → ESC/POS encoder → Bluetooth transport.
Pairing screen, test print, remember printer, auto-reconnect, clear errors for printer off / no paper.
```
**You check:** run the full A8.4 printer matrix yourself on a real phone and the real printer.

#### Task 20: Offline quick billing
```
Task 20: Offline quick billing
Spec: development plan 2.3.4
Tests: testing plan A8.3 offline tests
Reserved number blocks per device, SQLite cache and queue, idempotency keys, ordered sync,
"needs attention" list for rejected bills.
```

### Phase E — Stop and test with real shops

Stop building here. Do not start Phase F until 2–3 shops have used Ledha for real billing for at least two weeks (testing plan A12).

This is also the point to decide hosting. Bring the deployment guide back into `docs/` and pick providers then.

### Phase F — After real users (build only what shops ask for)

Use the same prompt template. Order depends on what users actually ask for:
- GSTR-1, GSTR-3B, HSN summary, JSON export (3.4.12 returns part; testing plan A6). Get a CA to check the golden files.
- Banking import and reconciliation (3.4.8)
- Borrow given and taken (3.4.7)
- Employees and salary (3.4.10)
- Delivery management (3.4.11)
- Desktop app (2.4)
- Data export and financial year closing (3.4.14)

---

## 6. Review checklist after every task

Before you commit:
- [ ] All tests pass. You saw the output yourself, not just Claude saying so.
- [ ] `git diff --stat` — no surprise files changed, no `.env` added.
- [ ] No `float` anywhere in money code: `grep -rn "float" backend/apps`
- [ ] No test was deleted, skipped or weakened (`git diff` on `tests/`).
- [ ] New endpoints are covered by the tenant isolation test automatically.
- [ ] Any money or stock change goes through `post_journal()` / `move_stock()`, not direct model writes.
- [ ] You can explain the main change in two sentences.
- [ ] CLAUDE.md commands are still correct.

Then:
```bash
git add -A
git commit -m "Task <N>: <name>"
git push
```
and `/clear` in Claude Code.

---

## 7. When things go wrong

| Problem | What to do |
|---|---|
| Claude Code goes off plan or starts the next task | Press `Esc` to stop it. Say: "Stop. Only do task N as approved." |
| Tests keep failing after several tries | Stop. `/clear`. New session: "Task N is half done. Read the failing test output and the relevant files, explain the cause before changing anything." |
| Code is a mess | `git reset --hard` to the last commit. Re-run the task with a smaller scope. |
| Claude changes a test to make it pass | Reject it. Ask why the test fails. Decide yourself whether the test or the code is wrong. |
| Spec is unclear or wrong | Fix `docs/Ledha_Development_Plan.md` first, commit, then continue. The docs must match the code. |
| You don't understand what was built | Ask: "Explain how <function> works, step by step, with an example." Don't commit until you do. |

---

## 8. Honest notes

- Phase A matters most. If Tasks 1–4 are solid, the rest goes faster. If they are rushed, every later task fights them.
- Claude Code writes code fast. Your job is to be the reviewer who catches wrong accounting. That skill is what makes the product trustworthy.
- Phase E is not optional. Ledha succeeds when a shop owner bills with it every day, not when it has many modules.
