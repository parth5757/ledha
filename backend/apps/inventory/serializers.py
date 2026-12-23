from decimal import Decimal

from rest_framework import serializers

from apps.core.fields import QUANTITY_DECIMAL_PLACES
from apps.core.serializers import HidesCostMixin, TenantModelSerializer

from .models import (
    StockAdjustment,
    StockAdjustmentLine,
    StockBalance,
    StockMovement,
    StockTransfer,
    StockTransferLine,
    Warehouse,
)


class WarehouseSerializer(TenantModelSerializer):
    class Meta:
        model = Warehouse
        fields = ["id", "name", "address", "is_default", "is_active"]
        read_only_fields = ["is_default", "is_active"]


def _quantity(**kwargs):
    return serializers.DecimalField(max_digits=14, decimal_places=QUANTITY_DECIMAL_PLACES, **kwargs)


def _cost(**kwargs):
    return serializers.DecimalField(max_digits=14, decimal_places=4, **kwargs)


MIN_QUANTITY = Decimal("0.001")
COST_HELP = "Missing for roles that may not see cost."


class StockBalanceSerializer(HidesCostMixin, TenantModelSerializer):
    cost_fields = ("avg_cost", "value")

    product_name = serializers.CharField(source="product.name", read_only=True)
    sku = serializers.CharField(source="product.sku", read_only=True)
    unit_symbol = serializers.CharField(source="product.unit.symbol", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    min_stock = _quantity(source="product.min_stock", read_only=True)
    is_low = serializers.BooleanField(read_only=True, help_text="At or below min_stock.")

    class Meta:
        model = StockBalance
        fields = [
            "id",
            "product",
            "product_name",
            "sku",
            "unit_symbol",
            "warehouse",
            "warehouse_name",
            "quantity",
            "avg_cost",
            "value",
            "min_stock",
            "is_low",
        ]
        read_only_fields = fields
        extra_kwargs = {
            "avg_cost": {"help_text": "Weighted average cost. " + COST_HELP},
            "value": {"help_text": "Stock value. " + COST_HELP},
        }


class StockMovementSerializer(HidesCostMixin, TenantModelSerializer):
    cost_fields = ("unit_cost", "value", "cost_variance", "avg_cost_after")

    product_name = serializers.CharField(source="product.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "date",
            "movement_type",
            "product",
            "product_name",
            "warehouse",
            "warehouse_name",
            "quantity",
            "unit_cost",
            "value",
            "cost_variance",
            "quantity_after",
            "avg_cost_after",
            "source_type",
            "source_id",
            "created_at",
            "created_by",
        ]
        read_only_fields = fields


# --- Transfers -----------------------------------------------------------------------


class StockTransferLineSerializer(HidesCostMixin, TenantModelSerializer):
    cost_fields = ("value",)

    product_name = serializers.CharField(source="product.name", read_only=True)
    quantity = _quantity(min_value=MIN_QUANTITY)

    class Meta:
        model = StockTransferLine
        fields = ["product", "product_name", "quantity", "value"]
        read_only_fields = ["value"]
        extra_kwargs = {"value": {"help_text": "Stock value moved. " + COST_HELP}}


class StockTransferSerializer(TenantModelSerializer):
    lines = StockTransferLineSerializer(many=True)

    class Meta:
        model = StockTransfer
        fields = [
            "id",
            "date",
            "from_warehouse",
            "to_warehouse",
            "notes",
            "lines",
            "journal_entry",
            "created_at",
            "created_by",
        ]
        read_only_fields = ["journal_entry", "created_at", "created_by"]
        extra_kwargs = {"date": {"required": False, "help_text": "Default: today (India)."}}


# --- Adjustments ---------------------------------------------------------------------


class StockAdjustmentLineSerializer(HidesCostMixin, TenantModelSerializer):
    cost_fields = ("unit_cost", "value")

    product_name = serializers.CharField(source="product.name", read_only=True)
    quantity = _quantity(required=False, allow_null=True, help_text="Change: + found, - lost.")
    counted_quantity = _quantity(
        required=False,
        allow_null=True,
        min_value=0,
        help_text="Stock count: the quantity found. Give this or quantity.",
    )
    unit_cost = _cost(
        required=False,
        allow_null=True,
        min_value=0,
        help_text="Cost of found stock (only roles that see cost). Default: the average. "
        + COST_HELP,
    )

    class Meta:
        model = StockAdjustmentLine
        fields = ["product", "product_name", "quantity", "counted_quantity", "unit_cost", "value"]
        read_only_fields = ["value"]
        extra_kwargs = {"value": {"help_text": "Change in stock value. " + COST_HELP}}


class StockAdjustmentSerializer(HidesCostMixin, TenantModelSerializer):
    cost_fields = ("value",)

    lines = StockAdjustmentLineSerializer(many=True)

    class Meta:
        model = StockAdjustment
        fields = [
            "id",
            "date",
            "warehouse",
            "reason",
            "notes",
            "lines",
            "value",
            "journal_entry",
            "created_at",
            "created_by",
        ]
        read_only_fields = ["value", "journal_entry", "created_at", "created_by"]
        extra_kwargs = {
            "date": {"required": False, "help_text": "Default: today (India)."},
            "notes": {"help_text": "Required when the reason is 'other'."},
            "value": {"help_text": "Change in stock value: + gain, - loss. " + COST_HELP},
        }


# --- Opening stock -------------------------------------------------------------------


class OpeningStockSerializer(serializers.Serializer):
    warehouse = serializers.PrimaryKeyRelatedField(queryset=Warehouse.objects.all())
    quantity = _quantity(min_value=MIN_QUANTITY)
    unit_cost = _cost(min_value=0, help_text="Cost per unit, excluding GST.")

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get("request")
        TenantModelSerializer._restrict(fields["warehouse"], getattr(request, "business", None))
        return fields
