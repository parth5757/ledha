"""Inventory services. Stock movements come in Task 6."""

from django.db import transaction
from django.utils.translation import gettext as _

from apps.audit import services as audit
from apps.audit.models import AuditAction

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
