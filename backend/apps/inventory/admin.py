from django.contrib import admin

from .models import Warehouse


@admin.register(Warehouse)
class WarehouseAdmin(admin.ModelAdmin):
    list_display = ("name", "business", "is_default", "is_active")
    list_filter = ("is_default", "is_active")
