# Ledha — Development Plan

**Product:** Ledha, accounting, billing and inventory software for Indian SMEs and MSMEs
**Stack:** Django + DRF · PostgreSQL · React (web) · React Native / Expo (mobile) · Electron (desktop)
**Author's stance:** Written as the plan a solo, experienced full-stack developer would follow. It says **what** to build and **how** to build it. It does not assign dates.

---

## 0. Rules that apply to the whole project

Read this section before writing any code. Most accounting software fails because these rules get broken early and then cannot be fixed without rewriting.

### 0.1 Who Ledha is for (v1)
- Small Indian businesses: kirana and retail shops, traders, small distributors.
- One owner, 0–10 staff, 1–3 locations (warehouses/shops).
- Users who know Tally, Vyapar, or a handwritten bahi-khata, and are not technical.

### 0.2 Non-negotiable engineering rules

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

### 0.3 Explicitly out of scope for v1
Saying no is part of the plan. These are real features, deliberately postponed:
- **e-Invoicing (IRN) and e-Way bill API integration.** e-Invoicing is mandatory only above a turnover threshold most kirana shops do not reach. Add once you have customers who need it.
- **Direct filing to the GST portal.** v1 exports the JSON file; the user uploads it. Direct filing needs GSP access.
- **Automatic bank feeds.** v1 supports manual entry and CSV/Excel statement import.
- **Statutory payroll** (PF, ESI, TDS on salary). v1 does attendance, salary and advances only.
- **Full offline desktop.** v1 desktop needs internet. Offline is supported only for mobile quick billing (section 2.3.4).
- **iOS Bluetooth printing with cheap printers.** Most cheap 58 mm printers use Bluetooth Classic (SPP), which iOS does not allow without Apple MFi certification. Android is the primary mobile platform.

---

## 1. Architecture

### 1.1 System overview

```
 ┌──────────────┐  ┌──────────────┐  ┌──────────────────┐
 │  Web (React) │  │ Mobile (Expo)│  │ Desktop(Electron)│
 │   browser    │  │  Android/iOS │  │ wraps web build  │
 └──────┬───────┘  └──────┬───────┘  └────────┬─────────┘
        │   shared: @ledha/api-client, @ledha/domain     │
        └────────────────┬────────────────────┬─────────┘
                         │ HTTPS  /api/v1/    │
                ┌────────▼────────────────────▼───┐
                │   Django + DRF  (Gunicorn)      │
                │   service layer · permissions   │
                └───┬───────────────┬─────────────┘
                    │               │
           ┌────────▼───┐   ┌───────▼────────┐   ┌──────────────┐
           │ PostgreSQL │   │ Redis + Celery │──▶│ Object store │
           │ (truth)    │   │ PDFs, exports, │   │ PDFs, images │
           └────────────┘   │ nightly checks │   └──────────────┘
                            └────────────────┘
```

### 1.2 Repository layout (one monorepo)

```
ledha/
├── backend/                 Django project
│   ├── config/              settings (base, dev, staging, prod), urls, celery
│   ├── apps/                one Django app per domain (section 3.1)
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
├── docs/                    these .md files, ADRs (architecture decision records)
└── .github/workflows/       CI/CD
```

Use **pnpm workspaces** for the JavaScript side. The backend is a normal Python project inside the same repo.

### 1.3 The API contract workflow
1. Write or change a DRF serializer/view.
2. `drf-spectacular` generates `openapi.yaml`.
3. `openapi-typescript` (or `orval`) regenerates `packages/api-client`.
4. All three frontends import typed functions and types from `@ledha/api-client`.
5. CI fails if the committed schema differs from the generated one. Nobody hand-writes API types.

---

## 2. Frontend

### 2.1 Shared foundation (used by web, mobile and desktop)

| Concern | Choice | How |
|---|---|---|
| Language | TypeScript, `strict: true` | No `any` in domain code. |
| Server state | TanStack Query | Every API call goes through a query or mutation hook. Cache keys include `businessId`. |
| Local UI state | Zustand | Only for UI state (open drawers, current cart). Never cache server data here. |
| Forms | React Hook Form + Zod | Zod schemas live in `@ledha/domain` so web and mobile validate the same way. |
| Money display | `Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' })` | Indian grouping: ₹1,23,456.00. Money travels as **strings** in JSON, never JS numbers. Use `decimal.js` for any preview math. |
| Dates | `date-fns` | Display `DD-MM-YYYY`. Send ISO `YYYY-MM-DD`. |
| Languages | `i18next` | English, Hindi, Gujarati at launch. All UI text in translation files from the first screen. |
| Auth | JWT access + refresh | Access token in memory. Refresh token: httpOnly cookie (web), `expo-secure-store` (mobile), Electron `safeStorage` (desktop). Silent refresh on 401. |
| Business switching | `X-Business-ID` header | A user can belong to several businesses. The selected one is sent on every request. |
| Errors | One error boundary + toast system | Show the server's validation messages field by field. |

**Shared `@ledha/domain` package must contain:**
- `formatINR`, `amountInWords` (Indian system: lakh, crore) for invoices.
- `validateGSTIN` (15 chars, state code, checksum) and `validatePAN`.
- `previewInvoiceTotals(lines, isInterState, isTaxInclusive)`. Preview only; the server recalculates.
- Receipt layout engine: turns an invoice into lines of text for 32-column (58 mm) and 48-column (80 mm) printers. Used by mobile and desktop.
- Zod schemas for every form.

---

### 2.2 Web app (React + Vite) — the full product

The web app has **every** feature. It is the reference implementation that mobile and desktop are measured against.

#### 2.2.1 Technical setup
- Vite, React Router (data routers with lazy-loaded routes per module).
- UI: Tailwind CSS + a headless component library (shadcn/ui or Radix). Do not build a component library from scratch.
- Tables: TanStack Table with server-side pagination, sorting and filters. Virtualize long lists.
- Charts: Recharts for the dashboard.
- PDF: the server generates PDFs. The web app shows them in a preview and downloads them.

#### 2.2.2 Keyboard-first billing
Tally users never touch the mouse. The invoice screen must support:
- `Alt+N` new invoice, `Enter` moves to the next field, `F2` product search, `Ctrl+S` save draft, `Ctrl+P` post and print.
- Product search by name, SKU or barcode with fuzzy matching, results within 200 ms.
- Adding a line: pick product → quantity → rate pre-filled → discount → tax auto-filled from the product.
- Running totals visible at all times: taxable value, CGST, SGST, IGST, round-off, grand total, amount in words.

#### 2.2.3 Screens by module

| Module | Screens |
|---|---|
| Auth & onboarding | Register, login, forgot password, verify email/phone, **business setup wizard** (name, GSTIN, state, address, financial year start, invoice prefix, logo, tax-inclusive pricing yes/no), invite staff |
| Dashboard | Today's sales, receivables, payables, cash and bank balance, low stock, top products, sales trend |
| Masters | Product categories, products (with HSN, GST rate, unit, barcode, opening stock per warehouse, min stock), units, customers, vendors (GSTIN lookup validation, opening balance, credit limit) |
| Sales | Invoice list (filters: date, party, status, payment status), invoice editor, invoice view/print/share, sales return (credit note), sales order / quotation (optional) |
| Purchases | Purchase bill list, purchase editor, purchase return (debit note) |
| Inventory | Stock summary (per warehouse), stock movement history per product, stock adjustment (damage, theft, count correction with reason), stock transfer between warehouses, physical stock count sheet |
| Warehouses | Warehouse list, details, stock in that warehouse |
| Payments | Receive payment (allocate against invoices), make payment (allocate against bills), payment history |
| Borrowings | Money lent (borrow given), money borrowed (borrow taken), repayments, interest entries, outstanding |
| Banking | Bank and cash accounts, statement lines, CSV/Excel statement import with column mapping, reconciliation screen (match statement lines to Ledha entries) |
| Expenses | Expense categories, expense entry with receipt photo and optional input GST |
| Employees | Employee list and profile, attendance calendar, salary structure, salary run, advances, salary slip |
| Delivery | Delivery orders created from invoices, assign delivery person, status board (Pending → Dispatched → Delivered / Failed), proof of delivery |
| Reports | Report hub (section 3.4.13), each with date range, filters, export to PDF and Excel |
| GST | GSTR-1 preview by section, GSTR-3B preview, HSN summary, JSON export, list of documents with GST data problems (missing HSN, invalid GSTIN) |
| Settings | Business profile, users and roles, invoice series, print templates, tax settings, backup/export of all data |
| Audit | Activity log with filters (user, module, date) |

#### 2.2.4 Roles (enforced by the backend, reflected by the UI)
- **Owner:** everything, including deleting drafts, cancelling posted documents, settings, users.
- **Accountant:** all accounting, reports, GST. No user management.
- **Billing staff:** create invoices and receive payments. Cannot see purchase cost, profit, or reports.
- **Store/warehouse staff:** stock movements, transfers, purchases receipt. No money screens.
- **Delivery person:** only their assigned deliveries (mobile only).

The UI hides what a role cannot do, but **the backend is the real gate**.

---

### 2.3 Mobile app (Expo React Native) — focused, not a copy of the web app

Do not try to put all 15 modules on a phone. A kirana owner uses the phone for billing, checking stock and collecting money.

#### 2.3.1 Technical setup
- Expo with a **development build** (custom dev client). Expo Go cannot load Bluetooth native modules.
- Expo Router for navigation.
- Same `@ledha/api-client` and `@ledha/domain` packages.
- Local storage: `expo-sqlite` for the offline billing queue and the product cache.
- Barcode scanning: `expo-camera`.
- Android is the primary target. iOS ships later, without Bluetooth Classic printing.

#### 2.3.2 Mobile scope

| Area | Features |
|---|---|
| Quick billing (POS) | Product grid/search, barcode scan, cart, customer optional (walk-in default), payment mode (cash/UPI/credit), post, print, share PDF via WhatsApp |
| Stock | Stock lookup, low-stock list, quick stock adjustment |
| Money | Receive payment, record expense with camera photo, party balance lookup |
| Dashboard | Today's sales, collections, outstanding |
| Delivery app | Separate mode for the delivery role: my deliveries, map link, mark delivered with photo/signature |
| Settings | Printer pairing, business switch, language |

#### 2.3.3 Bluetooth thermal printing (how to build it)
1. **Pick one printer model and support only that one in v1** (for example a 58 mm Xprinter or similar). Buy it before writing the code.
2. Use a React Native ESC/POS Bluetooth library. Evaluate maintained options at the time of building; prefer one you can fork, since these libraries are often abandoned.
3. Layering:
   - `@ledha/domain` receipt engine → produces lines of text (header, items, tax summary, totals, footer).
   - Mobile `escpos` encoder → turns lines into ESC/POS bytes (bold, alignment, cut, feed).
   - Bluetooth transport → pairs, connects, sends bytes, reports errors.
4. Receipt content for a GST bill: business name, address, GSTIN, invoice number, date, items (name, qty, rate, amount), HSN-wise tax summary, CGST/SGST or IGST, round-off, total, amount in words, payment mode, footer text.
5. Handle: printer off, out of paper, connection dropped mid-print, reprint, Gujarati/Hindi text (cheap printers often cannot print Indic scripts in text mode; render those lines as a bitmap image, or print item names in English only in v1).
6. Remember the last printer. Auto-reconnect. Test print button in settings.

#### 2.3.4 Offline quick billing (the only offline feature in v1)
Shops lose internet. A bill must still print.
1. Keep a local cache of products, prices, tax rates and customers in SQLite. Sync on app start and every few minutes.
2. Each device is given a **reserved block of invoice numbers** from its own series (for example `M1/2627/0001` to `0200`) while online. Offline bills use numbers from that block, so the printed number is final and legal.
3. Offline invoices are stored with a client-generated UUID and an **idempotency key**.
4. When online, the queue uploads in order. The server re-validates and posts. If the server rejects one (for example product deleted), show it in a "needs attention" list. Never silently drop a bill.
5. Stock can go negative because of offline sales. The business setting "allow negative stock" decides whether the server accepts it or flags it.

---

### 2.4 Desktop app (Electron) — the web app plus native powers

#### 2.4.1 What it is
- The Electron shell loads the **same built web app** (`apps/web/dist`). No separate UI codebase.
- Extra native features exposed through a small, explicit preload API:
  - Silent printing to the default or chosen printer (A4 and thermal) via `webContents.print`.
  - USB thermal printers via ESC/POS (reuse the receipt engine).
  - Barcode scanner support (USB scanners act as keyboards; no work needed beyond focus handling).
  - "Download full backup" to a local folder.
  - Auto-update.

#### 2.4.2 Security settings (mandatory)
- `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`.
- The preload script exposes only named functions (`window.ledha.printReceipt(data)`), never `ipcRenderer` itself.
- Load only from the bundled files or the official app domain. Block navigation to other origins.
- Store the refresh token with Electron `safeStorage`.

#### 2.4.3 Platform
- Windows first (that is where Indian SMEs are). Build with `electron-builder` (NSIS installer).
- macOS and Linux later.
- Auto-update via `electron-updater` from GitHub Releases or your own download server.

---

## 3. Backend (Django + DRF + PostgreSQL)

### 3.1 Django apps

| App | Responsibility |
|---|---|
| `accounts` | Custom `User` model (email and/or phone login), authentication, password reset, OTP (optional) |
| `tenancy` | `Business`, `Membership` (user ↔ business with role), business settings, financial years |
| `parties` | Customers and vendors (one `Party` model with a type), addresses, GSTIN, opening balances |
| `catalog` | Categories, products, units, HSN codes, tax rates with effective dates, barcodes |
| `inventory` | Warehouses, stock movements, stock balances, transfers, adjustments, stock counts |
| `sales` | Sales invoices, invoice lines, credit notes (sales returns), sales orders |
| `purchases` | Purchase bills, bill lines, debit notes (purchase returns) |
| `payments` | Receipts, payments, allocations to invoices/bills |
| `banking` | Bank and cash accounts, statement lines, imports, reconciliation |
| `loans` | Borrow given, borrow taken, repayments, interest |
| `expenses` | Expense categories, expenses |
| `ledger` | Chart of accounts, journal entries, journal lines, posting engine |
| `hr` | Employees, attendance, salary structures, salary runs, advances |
| `delivery` | Delivery orders, assignments, status events, proof of delivery |
| `gst` | GSTR-1 and GSTR-3B computation, HSN summary, JSON exporters (versioned) |
| `reports` | Report queries and export jobs |
| `numbering` | Document number series per business, per financial year, per document type, per device |
| `audit` | Audit log |
| `files` | Uploaded files (logos, receipts, proof photos) in object storage |
| `core` | Base models, mixins, exceptions, pagination, idempotency, utilities |

### 3.2 Core patterns (build these first; every module depends on them)

#### 3.2.1 Tenant-scoped base model
```python
class TenantModel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    business = models.ForeignKey("tenancy.Business", on_delete=models.PROTECT, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey("accounts.User", null=True, on_delete=models.SET_NULL, related_name="+")

    objects = TenantManager()   # .for_business(business) is the only way views query

    class Meta:
        abstract = True
```
- Middleware reads `X-Business-ID`, checks the user has an active `Membership`, and puts the business on `request.business`.
- A base viewset (`TenantViewSet`) always filters `get_queryset()` by `request.business` and sets it on create.
- A test (section in the testing plan) tries to read every endpoint with another business's ID and must get 404.

#### 3.2.2 Service layer
- Views validate input (serializers) and call a service. Services hold the business logic.
- Example: `sales.services.post_invoice(invoice, user)` does numbering, tax calculation, stock movements, journal entries and audit, inside **one** `transaction.atomic()`.
- Services never trust totals sent by the client. They recalculate everything.

#### 3.2.3 Concurrency
- Stock: lock the `StockBalance` rows involved with `select_for_update()` in a consistent order (by product id, then warehouse id) to avoid deadlocks.
- Number series: lock the series row with `select_for_update()`, increment, save. Gaps are allowed only for cancelled documents (which keep their number).

#### 3.2.4 Idempotency
- Every create/post endpoint accepts an `Idempotency-Key` header.
- Store `(business, key) → response` for 48 hours. A repeated request returns the stored response instead of creating a duplicate. This protects against double-taps and offline queue retries.

#### 3.2.5 API conventions
- Base path `/api/v1/`. Versioning by URL.
- Cursor pagination for long lists, page-number pagination for small ones.
- Filtering with `django-filter`, search with Postgres trigram (`pg_trgm`) on product and party names.
- One error format:
  ```json
  { "error": { "code": "insufficient_stock", "message": "Only 3 units of Tata Salt 1kg in Main Shop", "fields": { "lines[2].quantity": ["Exceeds available stock"] } } }
  ```
- Money as strings: `"1180.00"`.

#### 3.2.6 Auth and security
- `djangorestframework-simplejwt` with refresh rotation and blacklist.
- Argon2 password hashing.
- DRF throttling: strict on login/OTP/password reset, normal elsewhere.
- Role permissions as DRF permission classes (`IsOwner`, `CanPostSales`, `CanViewCost`, …) mapped from `Membership.role`.
- Field-level hiding: serializers drop `purchase_price`, `margin` for roles without `CanViewCost`.

#### 3.2.7 Audit log
- `AuditLog(business, user, action, model, object_id, before, after, ip, device, timestamp)`.
- Written by the service layer, not by signals (signals miss bulk operations and are hard to reason about).

#### 3.2.8 Background jobs
- Celery + Redis for: PDF generation, Excel/PDF report exports, email, nightly integrity checks, scheduled reminders.
- Jobs return a job id; the frontend polls `/api/v1/jobs/{id}` or gets the file link when done.

---

### 3.3 Data model (key tables)

Only important fields are listed. All tenant tables inherit `TenantModel`.

**Tenancy**
- `Business`: name, legal_name, gstin (nullable), pan, state_code, address, phone, email, logo, fy_start_month (default 4), tax_inclusive_default, allow_negative_stock, composition_scheme (bool).
- `Membership`: user, business, role, is_active.
- `FinancialYear`: business, start_date, end_date, is_closed.

**Catalog**
- `Category`: name, parent (nullable, for subcategories).
- `Unit`: name, symbol, UQC code (GST unit code such as NOS, KGS, LTR).
- `TaxRate`: rate (0, 0.25, 3, 5, 12, 18, 28 …), cess_rate, effective_from, effective_to. Rates are stored as data, so a change in the GST structure is a data update, not a code release.
- `Product`: name, sku, barcode, category, unit, hsn_code, tax_rate, sale_price, purchase_price, mrp, price_includes_tax, min_stock, is_service, is_active.

**Parties**
- `Party`: type (customer/vendor/both), name, gstin, state_code, phone, email, billing_address, shipping_address, opening_balance, opening_balance_type (receivable/payable), credit_limit, ledger_account (FK).

**Inventory**
- `Warehouse`: name, address, is_default.
- `StockMovement`: product, warehouse, quantity (+in / −out), unit_cost, movement_type (purchase, sale, sale_return, purchase_return, adjustment, transfer_in, transfer_out, opening), source_type, source_id, date.
- `StockBalance`: product, warehouse, quantity, avg_cost. Unique on (business, product, warehouse). Updated only by the inventory service.
- `StockTransfer`, `StockAdjustment` with lines.

**Sales and purchases** (same shape)
- `SalesInvoice`: number, date, party (nullable for walk-in), place_of_supply_state, is_inter_state, status (draft/posted/cancelled), price_includes_tax, subtotal, discount_total, taxable_total, cgst_total, sgst_total, igst_total, cess_total, round_off, grand_total, amount_paid, payment_status, warehouse, notes, device_id, client_uuid.
- `SalesInvoiceLine`: product, description, hsn_code, quantity, unit, rate, discount, taxable_value, tax_rate, cgst, sgst, igst, cess, line_total. HSN and rate are **copied** onto the line at posting time so later product edits do not change old invoices.
- `CreditNote` / `CreditNoteLine`: linked to the original invoice, with reason.
- `PurchaseBill`, `PurchaseBillLine`, `DebitNote` mirror these, plus vendor's bill number and date, and `itc_eligible` per line.

**Money**
- `Account` (chart of accounts): code, name, type (asset, liability, equity, income, expense), is_system. System accounts are created per business at setup: Cash, Bank, Sales, Purchases, Output CGST/SGST/IGST, Input CGST/SGST/IGST, Inventory, COGS, Round Off, Salary Expense, Salary Payable, Loans Receivable, Loans Payable, Interest Income, Interest Expense, Capital, Opening Balance Equity, and one account per party.
- `JournalEntry`: date, narration, source_type, source_id, is_reversal, reverses (FK).
- `JournalLine`: entry, account, debit, credit, party (nullable). Database constraint: exactly one of debit/credit is non-zero; service check: total debit = total credit per entry.
- `Payment`: direction (in/out), party, date, amount, mode (cash, UPI, bank transfer, cheque, card), account (cash/bank), reference.
- `PaymentAllocation`: payment, document_type, document_id, amount.
- `BankAccount`: name, bank, account number (masked display), ifsc, ledger_account.
- `BankStatementLine`: bank_account, date, description, debit, credit, balance, reference, matched_journal_line (nullable).
- `Loan`: direction (given/taken), party, principal, interest_rate, interest_type, start_date, due_date, status.
- `LoanTransaction`: loan, type (disbursement, repayment, interest), amount, date.
- `Expense`: category, date, amount, tax_rate, input_gst, paid_from_account, vendor (nullable), attachment.

**HR and delivery**
- `Employee`: name, phone, role, join_date, salary_type (monthly/daily), salary_amount, bank details (masked), is_active, linked user (nullable, for delivery staff login).
- `Attendance`: employee, date, status (present, absent, half_day, leave).
- `SalaryRun` / `SalaryLine`: month, employee, days, gross, advances deducted, net, payment link.
- `DeliveryOrder`: invoice, address, assigned_to (employee), status, scheduled_date, delivered_at, proof_photo, notes.
- `DeliveryEvent`: delivery_order, status, timestamp, user, note.

**Numbering and system**
- `NumberSeries`: business, doc_type, financial_year, prefix, next_number, padding, device (nullable).
- `IdempotencyRecord`, `AuditLog`, `ExportJob`.

Indexes to add from the start: `(business, date)` on every document table, `(business, party)`, `(business, status)`, `(business, product, warehouse)` on stock tables, trigram indexes on names.

---

### 3.4 Modules: what to build and how

#### 3.4.1 Users, authentication and businesses
- **What:** register, login, logout, refresh, password reset, profile, create business, invite users by email/phone, accept invite, switch business, change roles, deactivate users.
- **How:**
  - Registration creates `User` only. The setup wizard creates `Business`, default `FinancialYear`, default `Warehouse`, system `Account`s, default `NumberSeries` — all in one transaction (`tenancy.services.create_business`).
  - Invites are signed tokens with expiry.
  - Removing a user deactivates the `Membership`; it never deletes the user (their audit history must stay).

#### 3.4.2 Product categories and products
- **What:** full CRUD, bulk import from Excel, opening stock per warehouse, barcode, price lists (later).
- **How:**
  - Delete is allowed only if the product has never been used in a document or movement. Otherwise deactivate.
  - Opening stock creates `StockMovement(type=opening)` and a journal entry (Dr Inventory, Cr Opening Balance Equity).
  - Bulk import: validate the whole file first, show row-level errors, then import in one transaction.

#### 3.4.3 Warehouses and inventory
- **What:** warehouse CRUD, stock summary, movement history, adjustments, transfers, stock count.
- **How:**
  - One function writes stock: `inventory.services.move_stock(product, warehouse, qty, unit_cost, type, source)`. It inserts a `StockMovement` and updates `StockBalance` under `select_for_update`.
  - **Valuation: weighted average cost.** On every inward movement: `new_avg = (old_qty*old_avg + in_qty*in_cost) / (old_qty + in_qty)`. Outward movements use the current average as `unit_cost`, which gives cost of goods sold. FIFO is more accurate but much more complex; weighted average is accepted practice for small businesses.
  - Transfer = one `transfer_out` and one `transfer_in` movement in the same transaction, at the same cost.
  - Adjustment requires a reason and creates a journal entry (Dr Stock Loss / Cr Inventory, or reverse).
  - Negative stock: blocked unless the business setting allows it.

#### 3.4.4 Purchases
- **What:** purchase bill CRUD (draft), post, cancel, purchase return (debit note), attach vendor bill image.
- **How — on post (`purchases.services.post_bill`):**
  1. Recalculate all lines and totals (section 3.4.12).
  2. For each stock line: `move_stock(+qty, unit_cost=taxable_value/qty, type=purchase)`.
  3. Journal: Dr Inventory (taxable value of stock items) / Dr Expense (service items), Dr Input CGST/SGST/IGST (if ITC eligible), Cr Vendor account (grand total). Round-off to Round Off account.
  4. Assign internal number, set status posted, write audit log.
- **On cancel:** reverse stock movements and create a reversal journal entry. Block cancel if the stock has already been sold and stock would go negative (unless allowed).
- **Debit note:** returns goods to the vendor; stock out, reverses input tax proportionally, reduces vendor balance.

#### 3.4.5 Sales and invoice generation
- **What:** invoice CRUD (draft), post, print (A4 PDF and thermal), share link/WhatsApp, cancel, sales return (credit note), sales orders.
- **How — on post (`sales.services.post_invoice`):**
  1. Lock and take the next number from the correct series (per FY, per device for mobile).
  2. Determine inter-state: business `state_code` ≠ `place_of_supply_state` → IGST; otherwise CGST + SGST.
  3. Recalculate lines and totals.
  4. Check stock and, for each line, `move_stock(−qty, type=sale)`; record COGS from average cost.
  5. Journal entry 1 (revenue): Dr Customer account or Cash (if paid at counter) for grand total; Cr Sales (taxable); Cr Output CGST/SGST/IGST; Dr/Cr Round Off.
  6. Journal entry 2 (cost): Dr COGS, Cr Inventory, for the cost of goods sold.
  7. If paid at the counter, create the `Payment` and allocation in the same transaction.
  8. Queue PDF generation.
- **PDF:** WeasyPrint with HTML templates. Required GST invoice fields: supplier name, address, GSTIN; invoice number and date; customer name, address, GSTIN (if registered); place of supply; HSN, description, quantity, unit, rate, taxable value, tax rate and amount per tax type; total; amount in words; signature line. Mark "Bill of Supply" instead of "Tax Invoice" for composition-scheme businesses.
- **Cancel:** status cancelled, number kept, stock and journal reversed. A cancelled invoice still appears in the GST documents-issued summary.
- **Credit note:** linked to original invoice, stock back in (if goods returned), reverses output tax and revenue, reduces customer balance.

#### 3.4.6 Payments
- **What:** receive money from customers, pay vendors, advance payments, allocate to one or many documents, view outstanding.
- **How:**
  - Receipt: Dr Cash/Bank, Cr Customer. Allocations update `amount_paid` and `payment_status` on invoices.
  - Payment: Dr Vendor, Cr Cash/Bank.
  - Unallocated amounts stay as advance on the party account and can be allocated later.
  - Outstanding = party ledger balance, not a sum of invoice fields. The invoice fields are a convenience cache and a nightly check compares them.

#### 3.4.7 Borrow given and borrow taken
- **What:** record loans to and from people/businesses, repayments, interest, due dates, outstanding and reminders.
- **How:**
  - Given: Dr Loans Receivable (party), Cr Cash/Bank. Repayment received: Dr Cash/Bank, Cr Loans Receivable. Interest earned: Dr Loans Receivable, Cr Interest Income.
  - Taken: Dr Cash/Bank, Cr Loans Payable. Repayment: Dr Loans Payable, Cr Cash/Bank. Interest: Dr Interest Expense, Cr Loans Payable.
  - Interest calculated on demand (simple interest in v1), posted only when the user confirms.

#### 3.4.8 Bank statement entry and reconciliation
- **What:** bank accounts, manual statement lines, CSV/Excel import, match lines to Ledha entries, create entries from unmatched lines.
- **How:**
  - Import: user maps columns once per bank; save the mapping. Detect duplicates by (date, amount, reference).
  - Auto-match suggestions: same amount, date within ±3 days, same bank account.
  - Unmatched bank line → user creates an expense, receipt or payment from it in one click.
  - Reconciliation report: bank balance per statement vs balance per Ledha.

#### 3.4.9 Expense tracking
- **What:** categories, expense entry with optional GST and receipt photo, recurring expenses (rent, electricity) later.
- **How:** Dr Expense category account, Dr Input GST (if claimable), Cr Cash/Bank/Vendor. Each category maps to an expense account in the chart of accounts.

#### 3.4.10 Employee management
- **What:** employee CRUD, attendance, salary structure, monthly salary run, advances, salary slips.
- **How:**
  - Salary run for a month: for each active employee, calculate payable days from attendance, gross, minus advances. User reviews and confirms.
  - Confirm: Dr Salary Expense, Cr Salary Payable (per employee). Paying: Dr Salary Payable, Cr Cash/Bank. Advance: Dr Employee Advance, Cr Cash/Bank; deducted in the run.
  - Store PAN/Aadhaar/bank numbers encrypted at field level and show masked. Collect only what the business needs.

#### 3.4.11 Delivery management
- **What:** create a delivery from an invoice, assign staff, track status, proof of delivery, delivery report.
- **How:**
  - Status machine: `pending → assigned → dispatched → delivered | failed → (re-assigned)`. Invalid transitions are rejected by the service.
  - Each change writes a `DeliveryEvent`.
  - Delivery staff log in on mobile with the delivery role and see only their assignments.
  - Collect cash on delivery: delivery person records the receipt, which posts to a "Cash with delivery staff" account until handed over.

#### 3.4.12 GST engine
- **Line calculation** (all `Decimal`, rounding `ROUND_HALF_UP` to 2 places):
  - Tax-exclusive: `taxable = qty × rate − discount`; `tax = taxable × gst_rate / 100`.
  - Tax-inclusive (kirana MRP pricing): `gross = qty × rate − discount`; `taxable = gross × 100 / (100 + gst_rate)`; `tax = gross − taxable`.
  - Intra-state: `cgst = sgst = tax / 2` (round each; put any 1-paisa difference on SGST). Inter-state: `igst = tax`.
  - Invoice round-off to the nearest rupee as a separate line.
- **GSTR-1** (from posted sales, credit/debit notes, cancelled documents): B2B, B2CL (large inter-state B2C, threshold stored in config), B2CS (aggregated by state and rate), credit/debit notes registered and unregistered, exports, nil/exempt/non-GST, HSN summary, documents issued.
- **GSTR-3B**: outward taxable supplies, inter-state supplies to unregistered persons by state, eligible ITC from purchases and expenses, exempt inward supplies, tax payable summary.
- **Export:** JSON in the format the GST offline tool/portal accepts. Keep each exporter in a versioned module (`gst/exporters/gstr1_v<N>.py`) because the schema changes. Validate exports against the official offline tool before every release.
- **Data quality screen:** list invoices with missing HSN, invalid GSTIN, wrong place of supply, B2B invoices without customer GSTIN, before the user exports.
- **Composition scheme businesses:** no tax charged on invoices, "Bill of Supply" format, different return (CMP-08/GSTR-4). Support the invoice format in v1; returns for composition can come later.

#### 3.4.13 Reports
All reports have date range and filters, and export to PDF and Excel (`openpyxl`). Large exports run in Celery.

| Group | Reports | Source |
|---|---|---|
| Accounting | Day book, cash book, bank book, trial balance, profit & loss, balance sheet, general ledger, party ledger | Journal lines |
| Sales | Sales register, by customer, by product, by category, by period, by staff, sales returns | Posted invoices and lines |
| Purchases | Purchase register, by vendor, by product, purchase returns | Posted bills |
| Receivables/Payables | Outstanding with ageing (0–30, 31–60, 61–90, 90+), payment collection | Ledger + allocations |
| Inventory | Stock summary, stock by warehouse, stock movement, low stock, stock valuation, fast/slow moving, dead stock | Stock movements/balances |
| Profit | Gross profit by invoice, product and category (sales − COGS); net profit via P&L | Journal + movements |
| Expenses | By category, by period | Expenses + ledger |
| Loans | Outstanding loans given/taken, interest | Loan transactions |
| HR | Attendance summary, salary register | HR tables |
| Delivery | Deliveries by status, by staff, failed deliveries | Delivery tables |
| GST | GSTR-1, GSTR-3B, HSN summary, input vs output tax | GST engine |

**How:** write report queries with the Django ORM aggregations or raw SQL where clearer; always filter by `business` first. Add database indexes for each report's filter columns. If a report becomes slow, add a summary table refreshed by Celery, not caching hacks.

#### 3.4.14 Data export and account closure
- The owner can export all business data (Excel + JSON) at any time. This builds trust: they are not locked in.
- Financial year closing: lock the year so posted documents in it cannot be changed; carry forward balances.

---

## 4. Definition of done (for every module)

A module is finished only when all of these are true:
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

## 5. Dependency order (what must exist before what)

This is not a schedule. It is the order of dependencies; building out of order means building twice.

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

## 6. Honest risks

| Risk | Reality | Mitigation |
|---|---|---|
| Scope | This is a multi-year product for a team. One developer cannot finish all of it to production quality quickly. | Ship a narrow v1: billing, inventory, payments, basic reports, GST export, Android printing. Add the rest after real users. |
| Three frontends | Triple the UI work and testing. | Desktop reuses the web build entirely. Mobile has reduced scope. |
| GST correctness | Wrong numbers mean penalties for your users and loss of trust. | Data-driven rates, versioned exporters, test vectors (see testing plan), a CA reviews outputs before launch. |
| Competition | Vyapar, myBillBook, Tally, Zoho Books already exist and are cheap. | Win on a niche: local language, fast thermal billing, personal onboarding in your city. |
| Data loss | One lost database ends the product. | Backups and restore drills (see deployment guide). |
