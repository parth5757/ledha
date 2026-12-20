from django.contrib import admin

from .models import Business, FinancialYear, Membership


@admin.register(Business)
class BusinessAdmin(admin.ModelAdmin):
    list_display = ("name", "state_code", "is_active", "created_at")
    search_fields = ("name",)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "business", "role", "is_active")
    list_filter = ("role", "is_active")


@admin.register(FinancialYear)
class FinancialYearAdmin(admin.ModelAdmin):
    list_display = ("business", "start_date", "end_date", "is_closed")
