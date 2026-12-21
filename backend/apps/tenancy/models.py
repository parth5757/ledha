"""Businesses, memberships, invites and financial years (development plan 3.3 Tenancy).

Create businesses with ``tenancy.services.create_business``, never directly: it also sets
up the owner, financial year, warehouse, number series and chart of accounts.
The logo comes with the ``files`` app.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.core.models import TenantModel
from apps.core.validators import GSTIN_REGEX, PAN_REGEX, STATE_CODE_REGEX, STORED_PHONE_REGEX


class Business(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200, help_text="Trade name, printed on invoices.")
    legal_name = models.CharField(max_length=200, blank=True)
    gstin = models.CharField(max_length=15, blank=True, help_text="Empty if not GST-registered.")
    pan = models.CharField(max_length=10, blank=True)
    state_code = models.CharField(max_length=2, help_text="GST state code, e.g. 24 for Gujarat.")
    address = models.TextField(blank=True)
    city = models.CharField(max_length=100, blank=True)
    pincode = models.CharField(max_length=6, blank=True)
    phone = models.CharField(max_length=13, blank=True)
    email = models.EmailField(blank=True)
    fy_start_month = models.PositiveSmallIntegerField(default=4)
    tax_inclusive_default = models.BooleanField(
        default=False, help_text="New products and invoices treat prices as including GST."
    )
    allow_negative_stock = models.BooleanField(default=False)
    composition_scheme = models.BooleanField(default=False)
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
            models.CheckConstraint(
                condition=Q(state_code__regex=STATE_CODE_REGEX), name="business_state_code_format"
            ),
            models.CheckConstraint(
                condition=Q(gstin="")
                | (Q(gstin__regex=GSTIN_REGEX) & Q(gstin__startswith=F("state_code"))),
                name="business_gstin_format_and_state",
            ),
            models.CheckConstraint(
                condition=Q(pan="") | Q(pan__regex=PAN_REGEX), name="business_pan_format"
            ),
            models.CheckConstraint(
                condition=Q(phone="") | Q(phone__regex=STORED_PHONE_REGEX),
                name="business_phone_format",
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


class InviteStatus(models.TextChoices):
    PENDING = "pending", _("Pending")
    ACCEPTED = "accepted", _("Accepted")
    REVOKED = "revoked", _("Revoked")
    # Not stored: a pending invite past ``expires_at`` is shown as expired.
    EXPIRED = "expired", _("Expired")


class Invite(TenantModel):
    """An invitation to join a business with a role (development plan 3.4.1).

    The invitee gets a signed, expiring token (``tenancy.services.invite_token``). The
    token is not stored; this row says whether it can still be used. ``created_by`` is
    the person who sent the invite.
    """

    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=13, blank=True)
    role = models.CharField(max_length=20, choices=Role.choices)
    status = models.CharField(
        max_length=10,
        choices=[c for c in InviteStatus.choices if c[0] != InviteStatus.EXPIRED],
        default=InviteStatus.PENDING,
    )
    expires_at = models.DateTimeField()
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    accepted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["business", "status"], name="invite_business_status")]
        constraints = [
            models.CheckConstraint(
                condition=~Q(email="") | ~Q(phone=""), name="invite_email_or_phone"
            ),
            models.CheckConstraint(
                condition=Q(phone="") | Q(phone__regex=STORED_PHONE_REGEX),
                name="invite_phone_format",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.email or self.phone} → {self.business} ({self.role})"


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
