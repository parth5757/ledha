# ADR 0004 — Masters: reference data, catalog, parties, warehouses, Excel import

Status: accepted (Task 5) · Spec: development plan 3.3 Catalog, Parties, Inventory
(Warehouse), 3.4.2 · Tests: testing plan A1.2 (GSTIN/PAN)

## Reference data (`apps.reference`)

- `State`, `Uqc` and `TaxRate` are **global tables**: national data, not per business
  (decision, Task 5). The API reads them under `/reference/…` for any logged-in user,
  with no `X-Business-ID`. Only Ledha changes them.
- The data lives in versioned JSON files in `apps/reference/data/` (rule R6).
  - `manage.py load_reference_data [--only states|uqc|gst_rates]` updates the
    tables. It is safe to run again and prints what it created or updated.
  - Rows are never deleted. A retired code is marked `is_active: false`, and a rate
    that ends gets `effective_to`.
  - Migration `reference/0002` loaded the files the first time.
- **States:** the 36 states and union territories plus 96 (other country) and 97
  (other territory). 25 (Daman and Diu, merged in 2020) and 28 (Andhra Pradesh before
  2014) are kept but inactive.
  - Businesses must use a current code that is not foreign.
  - Parties may use 96 (foreign customers).
  - A GSTIN's first two digits must be a current state (A1.2 "wrong state code").
- **GST rates:**
  - `TaxRate(kind, rate, cess_rate, effective_from, effective_to)`. `kind` separates
    taxable rates from exempt, nil-rated and non-GST supplies, which GSTR-1 reports
    separately.
  - The rate after 22-09-2025: 12% ended on 21-09-2025 and 40% started on
    22-09-2025. 28% stays open-ended for tobacco. 0.1%, 0.25%, 1.5%, 3%, 5% and 18%
    are open-ended.
  - **This list must be reviewed by someone who knows GST before go-live.**
  - Cess combinations are added as rows when needed.
- **Tests:** a `transaction=True` test empties every table when it ends, so an
  autouse fixture in `tests/conftest.py` reloads the reference data afterwards.

## Catalog (`apps.catalog`)

- **`Category`:** names are unique under the same parent, ignoring case (top level
  too: `nulls_distinct=False`). A category can't be moved inside itself.
- **`Unit`:** name and symbol are each unique per business, and each unit maps to a
  UQC. `create_business` creates 8 defaults (Pcs, Kg, Ltr, Box, Dzn, Mtr, Pkt, Bag).
  Migration `catalog/0002` added them to existing businesses, without audit entries.
- **`Product`** has the 3.3 fields:
  - The SKU is stored in capitals. SKU and barcode are each unique per business when
    filled in.
  - `price_includes_tax` defaults to the business setting.
  - The selling price including tax can't exceed MRP (rounded to paise).
  - A newly chosen GST rate must apply today. An existing product keeps an expired
    rate until someone changes it.
  - A newly chosen unit or category must be active.
- **HSN is optional** (deviation from the plan, which required SAC for services):
  - Small and unregistered businesses don't need HSN codes, and the GST module
    reports missing HSN as a data problem rather than an error.
  - When a code is entered: goods use 4, 6 or 8 digits not starting with 99; services
    use an SAC (99xx or 99xxxx).
  - Only the format is checked; there is no HSN master.
- Opening stock comes with stock movements (Task 6).

## Parties (`apps.parties`)

- `Party` has the 3.3 fields: type customer/vendor/both, GSTIN, state, phone, email,
  billing and shipping addresses, opening balance and type, credit limit and ledger
  account. `pan` was added; it is filled in from the GSTIN.
- **Each party has its own ledger account** (decision, Task 4): customers and "both"
  under assets, vendors under liabilities. The account code is `P-` plus 8 characters
  of the party id.
  - Renaming a party renames its account, and changing its type moves the account
    between assets and liabilities.
  - Deactivating a party deactivates its account, so nothing new can be posted to it.
- **The balance is the account's balance** (`balance`: debit minus credit, positive
  means they owe us). No balance is stored.
- **Opening balance:**
  - It is posted dated the start of the business's first financial year. Receivable is
    Dr party / Cr Opening Balance Equity; payable is the reverse.
  - Changing it reverses the old entry (same date) and posts the new one, because posted
    entries are never edited.
  - `Party.opening_entry` points to the current entry.
- **`JournalLine.party`** tags a line with a customer or vendor, for party statements.
  - A line on a party's own account gets that party automatically and can't carry
    another party.
  - Another business's party is refused by `post_journal` and by the database trigger
    (`ledger/0004` extends `ledger_line_matches_entry`).
- A GSTIN is unique per business, and its state must equal the party's state. An
  unregistered party's state defaults to the business's state.
- **Delete:** a party is deleted, together with its account, only if nothing was ever
  posted for it. Once it has an opening balance it can only be deactivated, even if
  the balance is later set back to 0.

## Warehouses (`apps.inventory`)

- The API covers create, edit, delete, deactivate and `make-default`.
- Exactly one active warehouse is the default (database constraints from Task 2). The
  default can't be deactivated or deleted. An inactive warehouse can't become the
  default. New warehouses are never the default.

## Deactivate instead of delete (R3)

- `core.viewsets.MasterViewSet` provides list, create, retrieve, PATCH, delete,
  `deactivate` and `reactivate`.
- Delete works only while nothing refers to the record. Otherwise it answers 409
  `in_use` with "deactivate it instead": `PROTECT` foreign keys do the checking, so
  Task 6/7 tables block it automatically.
- Inactive records stay readable (old documents show them) and pickers use
  `?is_active=true`. `is_active` itself is changed only through the two actions.

## Search

- `?search=` on products and parties (`core.search.fuzzy_search`). A row matches on:
  - an exact code: SKU or barcode; GSTIN or the last 10 digits of a phone number;
  - part of the name;
  - a similar name, which catches typos (`pg_trgm` word similarity ≥ 0.5 on a GIN
    trigram index on `UPPER(name)`).
- Exact codes come first, then the most similar names. The trigram extension is
  created by `catalog/0001` and `parties/0001`.

## Excel import (`core.excel`, 3.4.2)

- **Endpoints:** `POST /products/import/` and `POST /parties/import/` (multipart:
  `file`, `dry_run`), and `GET …/import-template/`, which gives headers, an example
  row and a help sheet. Owner and accountant only.
- **How it works:**
  - The whole file is read first. File problems (not .xlsx, over 2 MB, over 2,000
    rows, unknown or missing columns) give 400 `invalid_import_file`.
  - Each row is created through the module's service, in a savepoint, all inside one
    transaction, so imports follow the API's rules (party ledger accounts, opening
    entries, audit).
  - Any row error: everything is rolled back, and the response is 400
    `import_rows_invalid` with every error keyed `rows[<Excel row>].<column>`.
    Otherwise it is committed (201). A dry run is always rolled back (200).
- **Cell values:**
  - Values are read, not formulas. A formula with no saved value is a row error.
  - Numbers become `Decimal` (never float) and codes stay text (barcodes, HSN, a
    state code stored as `7` becomes `07`).
  - Headers match ignoring case, spaces, `*` and underscores.
- **Imports only create records.** Products name their category (created if new), unit
  (symbol or name) and GST rate (`18`, `5%`, `exempt`, `nil`, `non-gst`). Duplicates
  inside the file are caught because earlier rows are already saved in the
  transaction.
- An `Idempotency-Key` on an import works: the fingerprint hashes the file contents.

## Permissions

| | Read | Write |
|---|---|---|
| Categories, units, products, warehouses | every role | owner, accountant (`manage_masters`) |
| Parties | every role but delivery (`view_parties`, new capability) | owner, accountant; billing staff may **create customers** only |
| Imports and templates | — | owner, accountant |
| Reference data | any logged-in user | Ledha only (data files) |

- `purchase_price` is left out of product responses for roles without `view_cost`.

## Invariants

- The hypothesis ledger test (`tests/invariants`) now also creates parties with
  random opening balances and changes them.
- Its shadow model predicts the opening entries and the reverse-and-repost lines on
  its own. A mutation check (skipping the reversal) made it fail as expected.

## Open points

- The GST rate list needs review (above), including whether 1.5% applies.
- **Opening balance date:** a party's opening balance is dated the first financial
  year that exists. If a later posting creates an earlier year, new opening balances
  move to that year. Old ones stay where they were, which is still correct for
  balances after both dates.
- Price lists, opening stock, an HSN master and updating records through import are
  not built yet.
- The TypeScript `validateGSTIN`/`validatePAN` (`@ledha/domain`) come with the web
  forms.
