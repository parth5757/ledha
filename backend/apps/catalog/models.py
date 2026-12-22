"""Catalog: categories, units and products (development plan 3.3 Catalog, 3.4.2).

Write through ``catalog.services``; it checks the rules a database constraint cannot
(category cycles, MRP, tax rate dates, inactive references).
Opening stock comes with stock movements (Task 6).
"""

from django.contrib.postgres.indexes import GinIndex, OpClass
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower, Upper

from apps.core.fields import MoneyField, QuantityField
from apps.core.models import TenantModel
from apps.core.validators import HSN_REGEX


class Category(TenantModel):
    name = models.CharField(max_length=100)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint(
                "business",
                "parent",
                Lower("name"),
                name="category_unique_name",
                nulls_distinct=False,  # two top-level categories cannot share a name
            ),
            models.CheckConstraint(condition=~Q(name=""), name="category_name_required"),
        ]

    def __str__(self) -> str:
        return self.name


class Unit(TenantModel):
    """A unit of measure ("Pcs", "Kg"), mapped to its GST UQC for returns."""

    name = models.CharField(max_length=50)
    symbol = models.CharField(max_length=20)
    uqc = models.ForeignKey("reference.Uqc", on_delete=models.PROTECT, related_name="+")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "pk"]
        constraints = [
            models.UniqueConstraint("business", Lower("symbol"), name="unit_unique_symbol"),
            models.UniqueConstraint("business", Lower("name"), name="unit_unique_name"),
            models.CheckConstraint(
                condition=~Q(name="") & ~Q(symbol=""), name="unit_name_symbol_required"
            ),
        ]

    def __str__(self) -> str:
        return self.symbol


class Product(TenantModel):
    name = models.CharField(max_length=200)
    sku = models.CharField(max_length=50, blank=True)
    barcode = models.CharField(max_length=50, blank=True)
    category = models.ForeignKey(
        Category, null=True, blank=True, on_delete=models.PROTECT, related_name="products"
    )
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="products")
    hsn_code = models.CharField(max_length=8, blank=True, help_text="HSN, or SAC for services.")
    tax_rate = models.ForeignKey("reference.TaxRate", on_delete=models.PROTECT, related_name="+")
    sale_price = MoneyField(default=0)
    purchase_price = MoneyField(default=0)
    mrp = MoneyField(null=True, blank=True, help_text="Maximum retail price, including tax.")
    price_includes_tax = models.BooleanField(
        default=False, help_text="sale_price includes GST (typical for retail)."
    )
    min_stock = QuantityField(default=0, help_text="Low-stock alert level.")
    is_service = models.BooleanField(default=False, help_text="Services have no stock.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name", "pk"]
        indexes = [
            GinIndex(OpClass(Upper("name"), name="gin_trgm_ops"), name="product_name_trgm"),
        ]
        constraints = [
            models.UniqueConstraint(
                "business", Upper("sku"), condition=~Q(sku=""), name="product_unique_sku"
            ),
            models.UniqueConstraint(
                fields=["business", "barcode"],
                condition=~Q(barcode=""),
                name="product_unique_barcode",
            ),
            models.CheckConstraint(condition=~Q(name=""), name="product_name_required"),
            models.CheckConstraint(
                condition=Q(hsn_code="") | Q(hsn_code__regex=HSN_REGEX),
                name="product_hsn_format",
            ),
            models.CheckConstraint(
                condition=Q(sale_price__gte=0, purchase_price__gte=0, min_stock__gte=0)
                & (Q(mrp__isnull=True) | Q(mrp__gte=0)),
                name="product_amounts_not_negative",
            ),
        ]

    def __str__(self) -> str:
        return self.name
