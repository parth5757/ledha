"""Stock documents: opening stock, transfers and adjustments (3.4.2, 3.4.3).

Each one locks every (product, warehouse) balance it touches first (``lock_balances``),
moves stock only through ``move_stock``, and posts the change in stock value to the
journal in the same transaction:

- opening stock: Dr Inventory / Cr Opening Balance Equity, dated the books' start;
- adjustment: gain Dr Inventory / Cr Stock Adjustment, loss the reverse;
- transfer: no entry (the stock stays in one Inventory account), except for a
  negative-stock true-up (``cost_variance``), posted against Stock Adjustment.

Documents post at once and are never edited; mistakes are fixed with another one.
"""

from decimal import Decimal

from django.db import transaction
from django.utils.translation import gettext as _

from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core.exceptions import ConflictError
from apps.core.services import FieldErrors, _user_or_none
from apps.ledger import services as ledger
from apps.numbering.services import books_start

from . import costing
from .models import (
    MovementType,
    StockAdjustment,
    StockAdjustmentLine,
    StockMovement,
    StockTransfer,
    StockTransferLine,
)
from .services import lock_balances, move_stock

ZERO = Decimal("0")
OPENING_SOURCE = "inventory.opening_stock"
TRANSFER_SOURCE = "inventory.StockTransfer"
ADJUSTMENT_SOURCE = "inventory.StockAdjustment"


def _post_value_change(
    business, *, user, date, change, counter_key, source_type, source_id, narration
):
    """Dr Inventory / Cr counter account for a gain; the reverse for a loss."""
    if change == 0:
        return None
    inventory = ledger.system_account(business, "inventory")
    counter = ledger.system_account(business, counter_key)
    amount = abs(change)
    debit, credit = (inventory, counter) if change > 0 else (counter, inventory)
    return ledger.post_journal(
        business=business,
        user=user,
        date=date,
        lines=[ledger.Line(debit, debit=amount), ledger.Line(credit, credit=amount)],
        source_type=source_type,
        source_id=source_id,
        narration=narration,
    )


def _check_usable(errors: FieldErrors, prefix: str, *, product=None, warehouse=None) -> None:
    """New documents need active, stocked products and active warehouses (A2.3)."""
    if product is not None:
        if not product.is_active:
            errors.add(f"{prefix}product", _("This product is deactivated."))
        elif product.is_service:
            errors.add(f"{prefix}product", _("Services have no stock."))
    if warehouse is not None and not warehouse.is_active:
        errors.add(f"{prefix}warehouse", _("This warehouse is deactivated."))


def _check_lines(errors: FieldErrors, lines) -> None:
    if not lines:
        errors.add("lines", _("Add at least one product."))
    seen = set()
    for index, line in enumerate(lines):
        product = line["product"]
        _check_usable(errors, f"lines[{index}].", product=product)
        if product.pk in seen:
            errors.add(f"lines[{index}].product", _("This product is already on another line."))
        seen.add(product.pk)


def _snapshot(document, lines) -> dict:
    return {**audit.snapshot(document), "lines": [audit.snapshot(line) for line in lines]}


# --- Opening stock -------------------------------------------------------------------


@transaction.atomic
def set_opening_stock(*, product, warehouse, quantity, unit_cost, user) -> StockMovement:
    """Opening stock of one product in one warehouse: once, before any other movement
    there. Later changes are adjustments."""
    business = product.business
    errors = FieldErrors()
    _check_usable(errors, "", product=product, warehouse=warehouse)
    errors.raise_if_any()
    lock_balances(business, [(product.pk, warehouse.pk)])
    if (
        StockMovement.objects.for_business(business)
        .filter(product=product, warehouse=warehouse)
        .exists()
    ):
        raise ConflictError(
            _("%(product)s already has stock movements in %(warehouse)s. Use an adjustment.")
            % {"product": product.name, "warehouse": warehouse.name},
            code="stock_already_moved",
        )
    day = books_start(business)
    movement = move_stock(
        product=product,
        warehouse=warehouse,
        quantity=quantity,
        unit_cost=unit_cost,
        movement_type=MovementType.OPENING,
        date=day,
        source_type=OPENING_SOURCE,
        source_id=product.pk,
        user=user,
    )
    _post_value_change(
        business,
        user=user,
        date=day,
        change=movement.value + movement.cost_variance,
        counter_key="opening_balance_equity",
        source_type=OPENING_SOURCE,
        source_id=product.pk,
        narration=_("Opening stock: %(product)s in %(warehouse)s")
        % {"product": product.name, "warehouse": warehouse.name},
    )
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=movement,
        after=audit.snapshot(movement),
    )
    return movement


# --- Transfers -----------------------------------------------------------------------


@transaction.atomic
def create_transfer(*, business, user, data: dict) -> StockTransfer:
    source, target = data["from_warehouse"], data["to_warehouse"]
    lines = data.get("lines") or []
    errors = FieldErrors()
    if source.pk == target.pk:
        errors.add("to_warehouse", _("Choose a different warehouse to transfer to."))
    _check_usable(errors, "from_", warehouse=source)
    _check_usable(errors, "to_", warehouse=target)
    _check_lines(errors, lines)
    errors.raise_if_any()

    lock_balances(
        business,
        [(line["product"].pk, wh.pk) for line in lines for wh in (source, target)],
    )
    transfer = StockTransfer.objects.create(
        business=business,
        created_by=_user_or_none(user),
        date=data["date"],
        from_warehouse=source,
        to_warehouse=target,
        notes=data.get("notes", ""),
    )
    created, variance = [], ZERO
    for index, line in enumerate(lines):
        common = {
            "product": line["product"],
            "date": transfer.date,
            "source_type": TRANSFER_SOURCE,
            "source_id": transfer.pk,
            "user": user,
        }
        out = move_stock(
            **common,
            warehouse=source,
            quantity=-line["quantity"],
            movement_type=MovementType.TRANSFER_OUT,
            field=f"lines[{index}].quantity",
        )
        into = move_stock(
            **common,
            warehouse=target,
            quantity=line["quantity"],
            movement_type=MovementType.TRANSFER_IN,
            value=-out.value,  # same cost on both sides
        )
        variance += out.cost_variance + into.cost_variance
        created.append(
            StockTransferLine.objects.create(
                transfer=transfer,
                product=line["product"],
                quantity=line["quantity"],
                value=-out.value,
            )
        )
    transfer.journal_entry = _post_value_change(
        business,
        user=user,
        date=transfer.date,
        change=variance,
        counter_key="stock_adjustment",
        source_type=TRANSFER_SOURCE,
        source_id=transfer.pk,
        narration=_("Stock transfer %(from)s → %(to)s: negative-stock cost true-up")
        % {"from": source.name, "to": target.name},
    )
    if transfer.journal_entry is not None:
        transfer.save(update_fields=["journal_entry"])
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=transfer,
        after=_snapshot(transfer, created),
    )
    return transfer


# --- Adjustments and stock counts ----------------------------------------------------


@transaction.atomic
def create_adjustment(*, business, user, data: dict, may_set_cost: bool) -> StockAdjustment:
    """Each line gives ``quantity`` (+ found, - lost) or ``counted_quantity`` (a stock
    count: the change is worked out from the current stock). Gains are valued at
    ``unit_cost`` if given (only roles that may see cost), else the current average,
    else the product's purchase price."""
    warehouse = data["warehouse"]
    lines = data.get("lines") or []
    errors = FieldErrors()
    _check_usable(errors, "", warehouse=warehouse)
    _check_lines(errors, lines)
    if data.get("reason") == "other" and not (data.get("notes") or "").strip():
        errors.add("notes", _("Say what happened when the reason is 'other'."))
    for index, line in enumerate(lines):
        given = [name for name in ("quantity", "counted_quantity") if line.get(name) is not None]
        if len(given) != 1:
            errors.add(f"lines[{index}]", _("Give either a quantity or a counted quantity."))
        elif line.get("quantity") == 0:
            errors.add(f"lines[{index}].quantity", _("The quantity cannot be 0."))
        if line.get("unit_cost") is not None and not may_set_cost:
            errors.add(f"lines[{index}].unit_cost", _("Your role cannot set stock cost."))
    errors.raise_if_any()

    balances = lock_balances(business, [(line["product"].pk, warehouse.pk) for line in lines])
    adjustment = StockAdjustment.objects.create(
        business=business,
        created_by=_user_or_none(user),
        date=data["date"],
        warehouse=warehouse,
        reason=data["reason"],
        notes=(data.get("notes") or "").strip(),
    )
    created, total = [], ZERO
    for index, line in enumerate(lines):
        product = line["product"]
        balance = balances[(str(product.pk), str(warehouse.pk))]
        counted = line.get("counted_quantity")
        change = counted - balance.quantity if counted is not None else line["quantity"]
        unit_cost, value = line.get("unit_cost"), ZERO
        if change:
            if change > 0 and unit_cost is None:
                unit_cost = balance.avg_cost or costing.cost(product.purchase_price)
            movement = move_stock(
                product=product,
                warehouse=warehouse,
                quantity=change,
                unit_cost=unit_cost if change > 0 else None,
                movement_type=MovementType.ADJUSTMENT,
                date=adjustment.date,
                source_type=ADJUSTMENT_SOURCE,
                source_id=adjustment.pk,
                user=user,
                field=f"lines[{index}].{'counted_quantity' if counted is not None else 'quantity'}",
            )
            value = movement.value + movement.cost_variance
            unit_cost = movement.unit_cost
        created.append(
            StockAdjustmentLine.objects.create(
                adjustment=adjustment,
                product=product,
                counted_quantity=counted,
                quantity=change,
                unit_cost=unit_cost or ZERO,
                value=value,
            )
        )
        total += value
    adjustment.value = total
    adjustment.journal_entry = _post_value_change(
        business,
        user=user,
        date=adjustment.date,
        change=total,
        counter_key="stock_adjustment",
        source_type=ADJUSTMENT_SOURCE,
        source_id=adjustment.pk,
        narration=_("Stock adjustment (%(reason)s) in %(warehouse)s")
        % {"reason": adjustment.get_reason_display(), "warehouse": warehouse.name},
    )
    adjustment.save(update_fields=["value", "journal_entry"])
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=adjustment,
        after=_snapshot(adjustment, created),
    )
    return adjustment
