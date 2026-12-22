from rest_framework import serializers

from apps.core.serializers import TenantModelSerializer
from apps.tenancy.permissions import Capability, has_capability

from .models import Category, Product, Unit


class CategorySerializer(TenantModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "name", "parent", "is_active"]
        read_only_fields = ["is_active"]


class UnitSerializer(TenantModelSerializer):
    class Meta:
        model = Unit
        fields = ["id", "name", "symbol", "uqc", "is_active"]
        read_only_fields = ["is_active"]


class ProductSerializer(TenantModelSerializer):
    """purchase_price is left out of responses for roles that may not see cost (2.2.4)."""

    unit_symbol = serializers.CharField(source="unit.symbol", read_only=True)
    category_name = serializers.CharField(
        source="category.name", read_only=True, allow_null=True, default=None
    )
    tax_rate_label = serializers.CharField(source="tax_rate.label", read_only=True)
    purchase_price = serializers.DecimalField(
        max_digits=14,
        decimal_places=2,
        min_value=0,
        required=False,
        help_text="Missing in responses for roles that may not see cost.",
    )

    class Meta:
        model = Product
        fields = [
            "id",
            "name",
            "sku",
            "barcode",
            "category",
            "category_name",
            "unit",
            "unit_symbol",
            "hsn_code",
            "tax_rate",
            "tax_rate_label",
            "sale_price",
            "purchase_price",
            "mrp",
            "price_includes_tax",
            "min_stock",
            "is_service",
            "is_active",
        ]
        read_only_fields = ["is_active"]
        extra_kwargs = {
            "sale_price": {"min_value": 0},
            "mrp": {"min_value": 0},
            "min_stock": {"min_value": 0},
            "price_includes_tax": {
                "help_text": "Default: the business setting tax_inclusive_default."
            },
        }

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        if not has_capability(getattr(request, "membership", None), Capability.VIEW_COST):
            data.pop("purchase_price", None)
        return data
