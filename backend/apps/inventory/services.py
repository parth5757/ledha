"""Inventory services: warehouses. Stock movements come in Task 6."""

from django.db import transaction
from django.utils.translation import gettext as _

from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core import services as core
from apps.core.exceptions import BusinessRuleError

from .models import Warehouse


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
