from django.db import models

from apps.core.fields import MoneyField, QuantityField
from apps.core.models import TenantModel


class Gadget(TenantModel):
    name = models.CharField(max_length=100)
    price = MoneyField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["business", "name"], name="test_gadget_unique_name"),
        ]


class Widget(TenantModel):
    """Has a foreign key and a many-to-many to another tenant model."""

    name = models.CharField(max_length=100)
    gadget = models.ForeignKey(Gadget, on_delete=models.PROTECT, related_name="widgets")
    extras = models.ManyToManyField(Gadget, blank=True, related_name="+")
    quantity = QuantityField(default=0)
