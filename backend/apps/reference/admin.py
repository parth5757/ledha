from django.contrib import admin

from .models import State, TaxRate, Uqc


@admin.register(State)
class StateAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "kind", "is_active")


@admin.register(Uqc)
class UqcAdmin(admin.ModelAdmin):
    list_display = ("code", "description")


@admin.register(TaxRate)
class TaxRateAdmin(admin.ModelAdmin):
    list_display = ("label", "kind", "rate", "cess_rate", "effective_from", "effective_to")
    list_filter = ("kind",)
