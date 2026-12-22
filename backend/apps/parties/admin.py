from django.contrib import admin

from .models import Party


@admin.register(Party)
class PartyAdmin(admin.ModelAdmin):
    list_display = ("name", "type", "gstin", "state_code", "business", "is_active")
    list_filter = ("type",)
    search_fields = ("name", "gstin", "phone")
    readonly_fields = ("ledger_account", "opening_entry")
