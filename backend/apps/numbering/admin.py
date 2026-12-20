from django.contrib import admin

from .models import NumberSeries


@admin.register(NumberSeries)
class NumberSeriesAdmin(admin.ModelAdmin):
    list_display = ("business", "doc_type", "financial_year", "prefix", "next_number", "padding")
    list_filter = ("doc_type",)
    readonly_fields = ("next_number",)
