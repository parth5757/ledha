"""Admin. Stock is read-only here: it changes only through inventory.services
(move_stock) and inventory.documents."""

from django.contrib import admin

from apps.ledger.admin import ReadOnlyAdmin

from .models import (
    StockAdjustment,
    StockAdjustmentLine,
    StockBalance,
    StockMovement,
    StockTransfer,
    StockTransferLine,
    Warehouse,
)


@admin.register(Warehouse)
class WarehouseAdmin(admin.ModelAdmin):
    list_display = ("name", "business", "is_default", "is_active")
    list_filter = ("is_default", "is_active")


@admin.register(StockBalance)
class StockBalanceAdmin(ReadOnlyAdmin):
    list_display = ("product", "warehouse", "quantity", "value", "avg_cost", "business")
    search_fields = ("product__name", "product__sku")


@admin.register(StockMovement)
class StockMovementAdmin(ReadOnlyAdmin):
    list_display = ("date", "movement_type", "product", "warehouse", "quantity", "value")
    list_filter = ("movement_type",)
    search_fields = ("product__name", "source_type")


class _ReadOnlyInline(admin.TabularInline):
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class StockTransferLineInline(_ReadOnlyInline):
    model = StockTransferLine
    fields = readonly_fields = ("product", "quantity", "value")


@admin.register(StockTransfer)
class StockTransferAdmin(ReadOnlyAdmin):
    list_display = ("date", "from_warehouse", "to_warehouse", "business")
    inlines = (StockTransferLineInline,)


class StockAdjustmentLineInline(_ReadOnlyInline):
    model = StockAdjustmentLine
    fields = readonly_fields = ("product", "counted_quantity", "quantity", "unit_cost", "value")


@admin.register(StockAdjustment)
class StockAdjustmentAdmin(ReadOnlyAdmin):
    list_display = ("date", "warehouse", "reason", "value", "business")
    list_filter = ("reason",)
    inlines = (StockAdjustmentLineInline,)
