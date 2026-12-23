"""Inventory (development plan 3.3 Inventory, 3.4.3, rule R5).

The stock movement log is the source of truth. ``StockBalance`` is a cache of the sum
of movements per (product, warehouse), plus the stock value for weighted average cost
(``inventory.costing``). Only ``inventory.services.move_stock`` writes either.
Movements are never changed or deleted (database triggers, ``inventory/0003``).
"""

from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from apps.core.fields import MoneyField, QuantityField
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


def CostField(**kwargs):
    """Cost per unit: 4 decimal places, so averages do not drift."""
    return models.DecimalField(max_digits=14, decimal_places=4, **kwargs)


class MovementType(models.TextChoices):
    OPENING = "opening", _("Opening stock")
    PURCHASE = "purchase", _("Purchase")
    PURCHASE_RETURN = "purchase_return", _("Purchase return")
    SALE = "sale", _("Sale")
    SALE_RETURN = "sale_return", _("Sale return")
    ADJUSTMENT = "adjustment", _("Adjustment")
    TRANSFER_IN = "transfer_in", _("Transfer in")
    TRANSFER_OUT = "transfer_out", _("Transfer out")


class StockBalance(TenantModel):
    product = models.ForeignKey(
        "catalog.Product", on_delete=models.PROTECT, related_name="stock_balances"
    )
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="balances")
    quantity = QuantityField(default=0)
    value = MoneyField(default=0, help_text="Stock value at average cost.")
    avg_cost = CostField(default=0, help_text="Weighted average cost per unit.")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["business", "product", "warehouse"], name="stock_balance_unique"
            ),
            models.CheckConstraint(
                condition=~Q(quantity=0) | Q(value=0), name="stock_balance_empty_has_no_value"
            ),
            models.CheckConstraint(condition=Q(avg_cost__gte=0), name="stock_balance_avg_cost"),
        ]

    def __str__(self) -> str:
        return f"{self.product} @ {self.warehouse}: {self.quantity}"


class StockMovement(TenantModel):
    """One change of stock. ``value + cost_variance`` is its effect on the Inventory
    account; the source document posts exactly that."""

    product = models.ForeignKey(
        "catalog.Product", on_delete=models.PROTECT, related_name="stock_movements"
    )
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="movements")
    date = models.DateField()
    movement_type = models.CharField(max_length=20, choices=MovementType.choices)
    quantity = QuantityField(help_text="+ in, - out.")
    unit_cost = CostField()
    value = MoneyField(help_text="Value added to stock: + in, - out (cost of goods).")
    cost_variance = MoneyField(default=0, help_text="Negative-stock true-up; usually 0.")
    quantity_after = QuantityField()
    avg_cost_after = CostField()
    source_type = models.CharField(max_length=50)
    source_id = models.UUIDField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=["business", "product", "warehouse", "created_at"],
                name="stock_movement_product",
            ),
            models.Index(fields=["business", "date"], name="stock_movement_date"),
            models.Index(fields=["source_type", "source_id"], name="stock_movement_source"),
        ]
        constraints = [
            models.CheckConstraint(condition=~Q(quantity=0), name="stock_movement_quantity"),
            models.CheckConstraint(condition=Q(unit_cost__gte=0), name="stock_movement_unit_cost"),
        ]

    def __str__(self) -> str:
        return f"{self.movement_type} {self.quantity} {self.product} @ {self.warehouse}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("Stock movements cannot be changed. Post a correcting movement.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Stock movements cannot be deleted. Post a correcting movement.")


class StockTransfer(TenantModel):
    date = models.DateField()
    from_warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="+")
    to_warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="+")
    notes = models.TextField(blank=True)
    journal_entry = models.OneToOneField(
        "ledger.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="Only when a negative-stock true-up changed the stock value.",
    )

    class Meta:
        indexes = [models.Index(fields=["business", "date"], name="stock_transfer_date")]
        constraints = [
            models.CheckConstraint(
                condition=~Q(from_warehouse=models.F("to_warehouse")),
                name="stock_transfer_two_warehouses",
            ),
        ]

    def __str__(self) -> str:
        return f"Transfer {self.date}: {self.from_warehouse} -> {self.to_warehouse}"


class StockTransferLine(models.Model):
    id = models.BigAutoField(primary_key=True)
    transfer = models.ForeignKey(StockTransfer, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="+")
    quantity = QuantityField()
    value = MoneyField(help_text="Stock value moved.")

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=0), name="stock_transfer_line_qty"),
        ]

    def __str__(self) -> str:
        return f"{self.quantity} {self.product}"


class AdjustmentReason(models.TextChoices):
    DAMAGE = "damage", _("Damaged")
    EXPIRY = "expiry", _("Expired")
    THEFT = "theft", _("Lost or stolen")
    COUNT = "count", _("Stock count")
    FOUND = "found", _("Found")
    OTHER = "other", _("Other")


class StockAdjustment(TenantModel):
    date = models.DateField()
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=10, choices=AdjustmentReason.choices)
    notes = models.TextField(blank=True)
    value = MoneyField(default=0, help_text="Change in stock value: + gain, - loss.")
    journal_entry = models.OneToOneField(
        "ledger.JournalEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        indexes = [models.Index(fields=["business", "date"], name="stock_adjustment_date")]
        constraints = [
            models.CheckConstraint(
                condition=~Q(reason="other") | ~Q(notes=""), name="stock_adjustment_other_notes"
            ),
        ]


class StockAdjustmentLine(models.Model):
    id = models.BigAutoField(primary_key=True)
    adjustment = models.ForeignKey(StockAdjustment, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="+")
    counted_quantity = QuantityField(
        null=True, blank=True, help_text="Stock count: the quantity found."
    )
    quantity = QuantityField(help_text="Change: + found, - lost. 0 when a count matched.")
    unit_cost = CostField()
    value = MoneyField(help_text="Change in stock value.")

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(quantity=0) | Q(counted_quantity__isnull=False),
                name="stock_adjustment_line_qty",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.quantity} {self.product}"
