"""Inventory services: warehouses, and ``move_stock``: the only function that changes
stock (development plan 3.4.3, rule R5).

``move_stock`` inserts a ``StockMovement`` and updates the ``StockBalance`` under
``select_for_update``, using weighted average cost (``inventory.costing``). It writes no
journal entries: the caller posts ``movement.value`` (and ``movement.cost_variance``)
in the same transaction, so the Inventory account always equals the stock value.

Locking: a document that moves several (product, warehouse) pairs first calls
``lock_balances`` with all of them. Rows are locked in one fixed order (product id,
then warehouse id), so two documents touching the same pairs can never deadlock.
"""

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils.translation import gettext as _

from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core import services as core
from apps.core.exceptions import BusinessRuleError

from . import costing
from .models import StockBalance, StockMovement, Warehouse


@transaction.atomic
def create_default_warehouse(*, business, user) -> Warehouse:
    warehouse = Warehouse.objects.create(
        business=business,
        created_by=user,
        name=_("Main"),
        address=business.address,
        is_default=True,
    )
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=warehouse,
        after=audit.snapshot(warehouse),
    )
    return warehouse


def clean_warehouse(data: dict, *, business, current: Warehouse | None = None) -> dict:
    from django.core.exceptions import ValidationError
    from django.db.models.functions import Lower

    data = {key: value.strip() if isinstance(value, str) else value for key, value in data.items()}
    if "name" in data:
        if not data["name"]:
            raise ValidationError({"name": [_("Enter a name.")]})
        others = Warehouse.objects.for_business(business).annotate(n=Lower("name"))
        if current is not None:
            others = others.exclude(pk=current.pk)
        if others.filter(n=data["name"].lower()).exists():
            raise ValidationError({"name": [_("Another warehouse already has this name.")]})
    return data


def create_warehouse(*, business, user, data: dict) -> Warehouse:
    data = clean_warehouse(data, business=business)
    return core.create_object(Warehouse, business=business, user=user, data=data)


def update_warehouse(warehouse: Warehouse, *, user, data: dict) -> Warehouse:
    data = clean_warehouse(data, business=warehouse.business, current=warehouse)
    return core.update_object(warehouse, user=user, data=data)


def _refuse_if_default(warehouse: Warehouse, message) -> None:
    if warehouse.is_default:
        raise BusinessRuleError(message, code="default_warehouse")


@transaction.atomic
def set_warehouse_active(warehouse: Warehouse, *, user, active: bool) -> Warehouse:
    warehouse = Warehouse.objects.select_for_update().get(pk=warehouse.pk)
    if not active:
        _refuse_if_default(
            warehouse, _("The default warehouse cannot be deactivated. Make another default first.")
        )
    return core.update_object(warehouse, user=user, data={"is_active": active})


@transaction.atomic
def delete_warehouse(warehouse: Warehouse, *, user) -> None:
    warehouse = Warehouse.objects.select_for_update().get(pk=warehouse.pk)
    _refuse_if_default(
        warehouse, _("The default warehouse cannot be deleted. Make another default first.")
    )
    core.delete_object(warehouse, user=user)


@transaction.atomic
def make_default_warehouse(warehouse: Warehouse, *, user) -> Warehouse:
    """The default warehouse is where billing takes and puts stock unless told otherwise."""
    # Lock all of the business's warehouses, so two switches cannot leave two defaults.
    warehouses = Warehouse.objects.for_business(warehouse.business).select_for_update()
    list(warehouses.order_by("pk").values("pk"))
    warehouse = Warehouse.objects.get(pk=warehouse.pk)
    if warehouse.is_default:
        return warehouse
    if not warehouse.is_active:
        raise BusinessRuleError(
            _("Reactivate this warehouse before making it the default."), code="inactive"
        )
    for old in warehouses.filter(is_default=True):
        core.update_object(old, user=user, data={"is_default": False})
    return core.update_object(warehouse, user=user, data={"is_default": True})


# --- Stock movements -------------------------------------------------------------------


class InsufficientStock(BusinessRuleError):
    default_code = "insufficient_stock"

    def __init__(self, *, product, warehouse, available: Decimal, field: str | None = None):
        message = _("Only %(qty)s %(unit)s of %(product)s in %(warehouse)s.") % {
            "qty": available.normalize() if available else 0,
            "unit": product.unit.symbol,
            "product": product.name,
            "warehouse": warehouse.name,
        }
        super().__init__(message, fields={field: [message]} if field else None)
        self.product, self.warehouse, self.available = product, warehouse, available


def _decimal(value, name: str, places: Decimal) -> Decimal:
    if isinstance(value, float):  # rule R2: a bug in the caller
        raise TypeError(f"{name} must be Decimal, int or str, never float")
    try:
        number = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"{name} is not a number: {value!r}") from None
    if not number.is_finite() or number != number.quantize(places):
        raise ValueError(f"{name} has more decimal places than allowed: {value!r}")
    return number


def lock_balances(business, pairs) -> dict[tuple, StockBalance]:
    """Create any missing balance rows and lock all of them, in a fixed order.

    ``pairs`` are (product id, warehouse id). Must run inside a transaction.
    """
    keys = sorted({(str(p), str(w)) for p, w in pairs})
    # INSERT ... ON CONFLICT DO NOTHING: two first movements cannot both create the row.
    StockBalance.objects.bulk_create(
        [StockBalance(business=business, product_id=p, warehouse_id=w) for p, w in keys],
        ignore_conflicts=True,
    )
    rows = (
        StockBalance.objects.for_business(business)
        .filter(product_id__in={p for p, _w in keys}, warehouse_id__in={w for _p, w in keys})
        .select_for_update()
        .order_by("product_id", "warehouse_id")
    )
    locked = {(str(row.product_id), str(row.warehouse_id)): row for row in rows}
    return {key: locked[key] for key in keys}


@transaction.atomic
def move_stock(
    *,
    product,
    warehouse,
    quantity,
    movement_type: str,
    date,
    source_type: str,
    source_id=None,
    unit_cost=None,
    value=None,
    user=None,
    field: str | None = None,
) -> StockMovement:
    """Move ``quantity`` (+ in, - out) of ``product`` in ``warehouse``.

    Inward needs ``unit_cost`` (or ``value``). Outward is costed at the weighted
    average unless ``value`` (negative) is given. Raises ``InsufficientStock`` (422)
    when stock would go below zero and the business does not allow negative stock;
    ``field`` names the input field for that error (e.g. ``lines[2].quantity``).
    """
    business = product.business
    if warehouse.business_id != business.pk:
        raise ValueError("The product and the warehouse belong to different businesses.")
    if product.is_service:
        raise BusinessRuleError(
            _("%(product)s is a service; services have no stock.") % {"product": product.name},
            code="service_has_no_stock",
            fields={field: [_("Services have no stock.")]} if field else None,
        )
    if not source_type:
        raise ValueError("move_stock needs a source_type, e.g. 'sales.SalesInvoice'.")
    quantity = _decimal(quantity, "quantity", costing.QUANTITY_PLACES)
    if unit_cost is not None:
        unit_cost = _decimal(unit_cost, "unit_cost", costing.COST_PLACES)
    if value is not None:
        value = _decimal(value, "value", costing.CENT)

    key = (str(product.pk), str(warehouse.pk))
    balance = lock_balances(business, [key])[key]
    state = costing.StockState(balance.quantity, balance.value, balance.avg_cost)
    if quantity < 0 and state.quantity + quantity < 0 and not business.allow_negative_stock:
        raise InsufficientStock(
            product=product,
            warehouse=warehouse,
            available=max(state.quantity, Decimal(0)),
            field=field,
        )
    effect = costing.apply(
        state,
        quantity,
        unit_cost=unit_cost,
        value=value,
        fallback_cost=product.purchase_price,
    )
    balance.quantity = effect.after.quantity
    balance.value = effect.after.value
    balance.avg_cost = effect.after.avg_cost
    balance.save(update_fields=["quantity", "value", "avg_cost", "updated_at"])
    return StockMovement.objects.create(
        business=business,
        created_by=core._user_or_none(user),
        product=product,
        warehouse=warehouse,
        date=date,
        movement_type=movement_type,
        quantity=quantity,
        unit_cost=effect.unit_cost,
        value=effect.value,
        cost_variance=effect.variance,
        quantity_after=effect.after.quantity,
        avg_cost_after=effect.after.avg_cost,
        source_type=source_type,
        source_id=source_id,
    )
