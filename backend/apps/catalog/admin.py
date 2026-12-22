from django.contrib import admin

from .models import Category, Product, Unit


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "parent", "business", "is_active")
    list_select_related = ("parent", "business")


@admin.register(Unit)
class UnitAdmin(admin.ModelAdmin):
    list_display = ("name", "symbol", "uqc", "business", "is_active")


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "sku", "unit", "tax_rate", "sale_price", "business", "is_active")
    list_select_related = ("unit", "tax_rate", "business")
    search_fields = ("name", "sku", "barcode")
