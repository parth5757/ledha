"""Inventory (development plan 3.3 Inventory, 3.4.3).

Only ``Warehouse`` exists yet, in its minimal form, because ``create_business`` needs a
default one. Task 5 adds its API; Task 6 adds stock movements and balances.
"""

from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

from apps.core.models import TenantModel


class Warehouse(TenantModel):
    name = models.CharField(max_length=100)
    address = models.TextField(blank=True)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint("business", Lower("name"), name="warehouse_unique_name"),
            models.UniqueConstraint(
                fields=["business"], condition=Q(is_default=True), name="warehouse_one_default"
            ),
            models.CheckConstraint(
                condition=Q(is_default=False) | Q(is_active=True),
                name="warehouse_default_is_active",
            ),
        ]

    def __str__(self) -> str:
        return self.name
