"""Businesses, memberships and financial years.

Only the fields the core patterns need exist here. Task 3 adds the rest (GSTIN, PAN,
address, logo, settings) and the create_business service.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.core.models import TenantModel


class Business(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    state_code = models.CharField(max_length=2, help_text="GST state code, e.g. 24 for Gujarat.")
    fy_start_month = models.PositiveSmallIntegerField(default=4)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "businesses"
        constraints = [
            models.CheckConstraint(
                condition=Q(fy_start_month__gte=1, fy_start_month__lte=12),
                name="business_fy_start_month_valid",
            ),
        ]

    def __str__(self) -> str:
        return self.name


class Role(models.TextChoices):
    """Roles from development plan 2.2.4. Permission classes come in Task 3."""

    OWNER = "owner", _("Owner")
    ACCOUNTANT = "accountant", _("Accountant")
    BILLING_STAFF = "billing_staff", _("Billing staff")
    STORE_STAFF = "store_staff", _("Store/warehouse staff")
    DELIVERY = "delivery", _("Delivery person")


class Membership(TenantModel):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="memberships"
    )
    role = models.CharField(max_length=20, choices=Role.choices)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["business", "user"], name="membership_unique_user"),
        ]

    def __str__(self) -> str:
        return f"{self.user} @ {self.business} ({self.role})"


class FinancialYear(TenantModel):
    start_date = models.DateField()
    end_date = models.DateField()
    is_closed = models.BooleanField(default=False)

    class Meta:
        ordering = ["-start_date"]
        constraints = [
            models.UniqueConstraint(
                fields=["business", "start_date"], name="financial_year_unique_start"
            ),
            models.CheckConstraint(
                condition=Q(end_date__gt=F("start_date")), name="financial_year_end_after_start"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.start_date:%Y}-{self.end_date:%y}"
