from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ("full_name", "email", "phone", "is_active", "is_staff", "date_joined")
    search_fields = ("full_name", "email", "phone", "username")
    ordering = ("-date_joined",)
    fieldsets = (
        *DjangoUserAdmin.fieldsets,
        ("Ledha", {"fields": ("full_name", "phone", "language")}),
    )
