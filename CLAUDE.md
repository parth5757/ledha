# Ledha — Project Guide for Claude

## 1. Project Summary

**Ledha** is an accounting, billing and inventory SaaS for Indian SMEs and MSMEs (kirana shops, traders, small distributors). Target users know Tally, Vyapar or a handwritten bahi-khata and are not technical.

**Stack:**
- Backend: Django + DRF, PostgreSQL, Celery + Redis
- Web: React + Vite
- Mobile: Expo (React Native), Android primary
- Desktop: Electron (wraps the web build)
- Monorepo with pnpm workspaces for the JS side

---

## 2. Non-Negotiable Engineering Rules (R1–R10)

> From section 0.2 of the development plan. Read before writing any code.

| # | Rule | Why |
|---|------|-----|
| R1 | **Multi-tenant from day one.** Every business record belongs to a `Business`. | Ledha is SaaS. Adding tenancy later means rewriting every query. |
| R2 | **Money is `Decimal`, never `float`.** `DecimalField(max_digits=14, decimal_places=2)`. Quantities use 3 decimal places. | Floats produce ₹0.01 errors that break GST returns. |
| R3 | **Posted financial documents are never deleted.** Invoices and bills move Draft → Posted → Cancelled. Corrections go through credit or debit notes. | GST law requires an unbroken document trail. Your "CRUD delete" requirement applies only to **drafts** and **master data** (and master data is deactivated, not deleted, once it is used). |
| R4 | **The double-entry ledger is the source of truth for money.** Every money-affecting event writes balanced journal lines (total debit = total credit). Reports read from the ledger. | Without a ledger, Ledha is a billing app, not accounting software. P&L and balance sheet are impossible to get right otherwise. |
| R5 | **The stock movement log is the source of truth for inventory.** Current stock is a cached sum of movements. | You need history for valuation, audits and debugging "where did 12 units go?". |
| R6 | **GST rates, HSN codes and thresholds live in the database with effective dates.** Nothing tax-related is hard-coded. | GST rules change several times a year. |
| R7 | **Financial year is April–March.** Invoice number series reset per financial year, are unique per business per year, and are at most 16 characters. | GST invoice numbering rule. |
| R8 | **Every write is audited** (who, when, what changed, from which device). | Disputes between owner and staff are common. The audit log settles them. |
| R9 | **One API serves all three frontends.** The OpenAPI schema is the contract. | A solo developer cannot maintain three different backends. |
| R10 | **Business logic lives in the backend service layer**, never only in a frontend. Frontends may preview calculations but the server recalculates and is final. | A bug in the mobile app must not be able to create a wrong invoice. |

---

## 3. Portability Rules

Hosting is **not yet chosen**. All code must be portable.

- **PostgreSQL only.** Run locally via `docker-compose`. Never SQLite — not even in tests.
- **All configuration from environment variables.** Use `django-environ`. Required vars: `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `ALLOWED_HOSTS`, `DEBUG`. Never hardcode values.
- **File storage only through `django-storages`.** Use the local filesystem adapter in dev. The backend must not call cloud-storage APIs directly.
- **Backend has a `Dockerfile`** and a `/api/v1/health/` endpoint that returns 200 with database and Redis status.
- **Store all times in UTC.** Display conversion happens in the frontend.
- **No hosting-provider-specific code or config of any kind.** No AWS-isms, no Render-isms, no Fly.io-isms in source code or settings.

---

## 4. Repository Layout

```
ledha/
├── backend/                 Django project
│   ├── config/              settings (base, dev, staging, prod), urls, celery
│   ├── apps/                one Django app per domain (see development plan section 3.1)
│   ├── tests/
│   └── pyproject.toml
├── apps/
│   ├── web/                 React + Vite
│   ├── mobile/              Expo (React Native)
│   └── desktop/             Electron shell
├── packages/
│   ├── api-client/          generated TypeScript client from OpenAPI
│   ├── domain/              INR formatting, GST preview math, GSTIN/PAN validators,
│   │                        receipt layout engine, shared Zod schemas
│   └── ui-tokens/           colors, spacing, typography shared by web and mobile
├── infra/                   docker-compose, Caddyfile, backup scripts
├── docs/                    .md files, ADRs (architecture decision records)
└── .github/workflows/       CI/CD
```

---

## 5. Build Order

> From section 5 of the development plan. This is the dependency order, not a schedule. Building out of order means building twice.

1. Monorepo, CI, core patterns (tenancy, base model, service layer, numbering, audit, idempotency, error format)
2. Auth, businesses, roles, chart of accounts, posting engine (ledger)
3. Masters: categories, units, tax rates, products, parties, warehouses
4. Inventory service (movements, balances, average cost)
5. Purchases → Sales (with GST engine) → invoice PDF
6. Payments → expenses → banking → loans
7. Web app for all of the above, then mobile quick billing and printing, then Electron shell
8. Reports (accounting first: trial balance, P&L, balance sheet), then GST returns and export
9. HR and delivery
10. Offline mobile billing, data export, financial year closing

---

## 6. Definition of Done

> From section 4 of the development plan. A module is finished **only when all of these are true:**

1. Models, migrations, services, serializers, views, permissions exist.
2. Every money and stock effect goes through the ledger and stock services.
3. Unit tests for services and integration tests for the API pass, including the tenant-isolation test.
4. OpenAPI schema regenerated; API client updated.
5. Web screens complete; mobile/desktop screens complete if the module is in their scope.
6. Role permissions enforced and tested.
7. Audit log entries written.
8. Translations added (English, Hindi, Gujarati).
9. A real user (shop owner) has tried the flow at least once and their feedback is recorded.

---

## 7. Working Rules for Claude

- **Work on one task at a time.** Never start the next task unasked.
- **Always propose a plan** (files, models, services, endpoints, tests) and wait for approval before writing code.
- **Money is `Decimal`, never `float`.** Money in JSON is a string (e.g. `"1180.00"`).
- **Business logic lives in services**, never in views or serializers.
- **Every money or stock change** goes through the ledger and inventory services.
- **Never hand-write API types.** Regenerate the client from the OpenAPI schema.
- **Write tests with the code.** Run the full backend test suite before saying a task is done, and show the result.
- **Never weaken or delete a test to make it pass.** If a test seems wrong, stop and ask.
- **Never commit `.env` files or secrets.**
- **When the spec is unclear, ask instead of guessing.**

---

## 8. Commands

> Fill in once they exist.

```bash
# Start all services (backend, database, Redis, Celery)
# TODO

# Run backend tests
# TODO

# Run frontend tests (web)
# TODO

# Run frontend tests (mobile)
# TODO

# Lint (backend)
# TODO

# Lint (frontend)
# TODO

# Regenerate OpenAPI schema and API client
# TODO
```
