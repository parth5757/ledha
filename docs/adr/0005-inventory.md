# ADR 0005 — Inventory: stock movements, weighted average cost, transfers, adjustments

Status: accepted (Task 6) · Spec: development plan 3.4.3, rule R5 · Tests: testing plan
A1.2 (weighted average), A2.3, A3 (I3, I4), A4 (concurrency)

## The rule: `move_stock()` is the only way stock changes (R5)

- `apps.inventory.services.move_stock()` is the one function that changes stock. Every
  caller (opening stock, transfers and adjustments now; purchases, sales and returns in
  Task 7) goes through it.
- Each call writes one **`StockMovement`** (the source of truth) and updates one
  **`StockBalance`** (a cache: quantity, value and average cost per product and
  warehouse).
- A movement records what it did: quantity, unit cost, value, the negative-stock
  true-up (`cost_variance`), the quantity and average cost after it, and its source
  (`source_type`, `source_id`), so "where did 12 units go?" is one query.
- **Movements are never changed or deleted.** The model refuses `save()` on an existing
  row and `delete()`. A database trigger (`inventory_refuse_change`) refuses UPDATE and
  DELETE even from raw SQL. A mistake is corrected with another movement.
- **Tenancy in the database:** a trigger (`inventory_matches_business`) refuses a
  movement or balance whose product or warehouse belongs to another business (I9).
- `move_stock()` does **not** post journal entries. Its result says what the movement
  is worth (`value`, `cost_variance`), and the caller posts them, because only the
  caller knows the other side (Opening Balance Equity, Stock Adjustment, COGS, a
  vendor…).
- Services (`is_service`) have no stock: `service_has_no_stock`.
- Quantities have 3 places, costs 4 and values 2. Floats are refused (`TypeError`),
  and so are extra places.

## Weighted average cost (`apps.inventory.costing`, pure)

- The balance stores **quantity, value (2 places) and average cost (4 places)**. The
  value is the real figure; the average is value / quantity, rounded.
- **In:** value += quantity × unit cost (rounded to 2 places). The average is
  recalculated.
- **Out:** the value taken is value × out / quantity, rounded. The last unit out takes
  **all** the remaining value, so rounding never leaves paise behind at zero stock.
  The average does not change.
- Example (A1.2): 10 in at 100 and 10 in at 120 give an average of 110. Then 5 out are
  costed 550.00, and the average stays 110.
- A transfer moves an exact **value** (`value=`), not a unit cost, so no rounding is
  created or lost between warehouses.

### Negative stock (decision, Task 6)

- Allowed only when the business setting `allow_negative_stock` is on. Otherwise a
  movement that takes stock **down** below zero is refused with `insufficient_stock`
  (422). The error names the line field, e.g. `lines[0].quantity`, and says how much
  is there.
- **Stock coming in is never refused**, even into stock that is still negative after
  the setting was switched off. Otherwise negative stock could never be fixed. Hypothesis
  found this case; it is pinned in the invariant test.
- **Selling short** is costed at the last average or, with no history, the product's
  purchase price.
- **Coming back** to zero or above: the stock is valued afresh at the incoming cost.
  The difference between what the short units were costed at and what they really cost
  is the **`cost_variance`** (the true-up) on that inward movement.
- **The Inventory account moves by `value + cost_variance` for every movement**, so the
  ledger and the stock value stay exactly equal (I4).
  - Transfers and adjustments post the true-up against Stock Adjustment.
  - Task 7 posts it against COGS for purchases.

## Locking and concurrency (A4)

- `lock_balances()` first creates any missing balance rows (`INSERT … ON CONFLICT DO
  NOTHING`, so two first movements cannot both create one). It then locks the rows it
  needs with `SELECT … FOR UPDATE`, **always ordered by (product, warehouse)**.
- One consistent order means two documents that touch the same rows in different
  orders cannot deadlock (A→B and B→A transfers).
- Documents lock **all** their rows before moving anything, inside one transaction.
  Any failure rolls the whole document back.
- Concurrency tests run against real PostgreSQL with real threads, each on its own
  connection and committing (`tests/concurrency/test_stock_concurrency.py`):
  - 20 parallel sales of 1 with 10 in stock: exactly 10 succeed, and stock ends at 0.
  - Transfers in both directions at once: no deadlock, and totals are kept.
  - A race to create the first balance row: one row results.
  - Mixed gains and losses: I1–I4 still hold.
- Without `select_for_update` all four tests fail; this was checked by removing it.

## Documents

### Opening stock (decision, Task 6)

- `POST /products/{id}/opening-stock/` with warehouse, quantity and unit cost (owner and
  accountant: master setup).
- Dated the **first day of the books** (`numbering.books_start`, the start of the first
  financial year), the same date as party opening balances.
- Posts Dr Inventory / Cr Opening Balance Equity. Nothing is posted at zero cost.
- **Allowed once per product and warehouse, before any other movement there**
  (`stock_already_moved`, 409). Later corrections are stock adjustments.

### Transfers (`/stock/transfers/`)

- From one warehouse to another, one or more lines.
- Each line goes out at the source's average and comes in at exactly that value. Stock
  stays in one Inventory account, so there is normally **no journal entry**. The only
  exception is a negative-stock true-up at the target.

### Adjustments (`/stock/adjustments/`)

- A **reason** is required: damage, expiry, theft, count, found or other. "Other"
  needs notes.
- Each line gives either a **quantity** (+ or −) or, for a stock count, the **counted
  quantity**, from which the change is worked out. A line where the count matches is
  kept on the document, with no movement.
- Losses go out at the average. Gains come in at the average, else at the purchase
  price.
- An explicit unit cost may be given only by roles that see cost. Store staff would
  otherwise be able to set a cost they are not allowed to see.
- Posts Dr Stock Adjustment / Cr Inventory for a loss, and the reverse for a gain.
  `value` is the net effect.

### General

- Transfers and adjustments are **posted at once**: no draft, no edit, no delete.
- Out of scope for Task 6 (decision):
  - document numbers for transfers and adjustments
  - cancelling them (a reversing document does the job)
  - opening stock in the Excel import
  - batch and expiry tracking

## API

- `GET /stock/summary/`: one row per product and warehouse.
  - Fields: quantity, minimum stock and `is_low` (the minimum is above 0 and stock is
    at or below it).
  - Filters: warehouse, product, category, `low_stock`.
  - Search: the product name (fuzzy), or an exact SKU or barcode.
- `GET /stock/movements/[{id}/]`: history, newest first, cursor-paginated.
  - Filters: product, warehouse, `movement_type`, `date_from`, `date_to`.
- `GET|POST /stock/transfers/`, `GET|POST /stock/adjustments/`, and `GET` on each
  `{id}/`. A missing date defaults to today in the business's time zone.

## Cost visibility (2.2.4)

- `core.serializers.HidesCostMixin` leaves a serializer's `cost_fields` out of responses
  for roles without `view_cost`.
  - Catalog: `Product.purchase_price` (refactored onto the mixin; the contract is
    unchanged).
  - Stock summary: `avg_cost`, `value`.
  - Movements: `unit_cost`, `value`, `cost_variance`, `avg_cost_after`.
  - Transfer lines: `value`.
  - Adjustments and their lines: `value`, `unit_cost`.
- The schema hook (`core.schema`) takes `cost_fields` out of `required`, so the
  generated TypeScript types make them optional.
- Tests: role-parametrized tests check that the fields, and the figures themselves,
  are absent for billing and store staff on every list, detail and search, and on
  transfer and adjustment responses (`tests/api/test_stock.py`).

## Permissions

| Action | Capability | Roles |
|---|---|---|
| Stock summary, movement history | `view_stock` (new) | owner, accountant, billing staff, store staff |
| Transfers, adjustments (read and create) | `manage_stock` | owner, store staff |
| Opening stock | `manage_masters` | owner, accountant |
| Cost figures in any of these | `view_cost` | owner, accountant |

Delivery staff see no stock. The full table is in `tests/api/test_permissions_matrix.py`.

## Invariants (`apps.inventory.integrity.check_stock`)

- **I3:** each balance's quantity equals the sum of its movements.
- **I4:**
  - The Inventory account equals the sum of stock values, **exactly**.
  - For each balance, quantity × average cost is within ₹1 of its value. Above 20,000
    units the bound is quantity × ₹0.00005 instead, since the average has 4 places.
- **I9:** no movement or balance points at another business's product or warehouse.
- Checked after every step of a property-based test (`tests/invariants/
  test_stock_invariants.py`):
  - Random openings, adjustments, counts and transfers over 3 products and 3
    warehouses, with negative stock switched on and off.
  - A shadow model predicts every quantity and every refusal.
  - Pinned examples always cover a transfer true-up and topping up negative stock
    after the setting is switched off.

## Notes

- **Average cost follows posting order, not document date.** A movement dated in the
  past does not re-cost later movements. Back-dated purchases (Task 7) will need a
  decision: re-costing, or accepting this, as Vyapar does.
- Errors on a line of a nested document come back as `lines[1].quantity`, from DRF
  and services alike. DRF 3.16+ reports `many=True` errors as `{index: …}`; the core
  error handler now maps that shape too (it was latent since Task 2).
- **Deferred (decision, Task 6 review):** a field that is optional on input is also typed
  optional in responses, though every response includes it (e.g. `Product.sku`,
  `StockAdjustmentLine.quantity`). This affects the whole schema, not just inventory;
  fixing it would change many generated types. Left as it is for now.
