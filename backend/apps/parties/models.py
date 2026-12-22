"""Customers and vendors (development plan 3.3 Parties).

Each party has its own ledger account (``ledger_account``): customers and "both" under
assets (receivables), vendors under liabilities (payables). What a party owes or is
owed is that account's balance; there is no stored balance. The opening balance is a
journal entry (``opening_entry``), replaced by reverse-and-repost when it changes.

Write through ``parties.services``.
"""

from django.contrib.postgres.indexes import GinIndex, OpClass
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Upper
from django.utils.translation import gettext_lazy as _

from apps.core.fields import MoneyField
from apps.core.models import TenantModel
from apps.core.validators import GSTIN_REGEX, PAN_REGEX, STATE_CODE_REGEX, STORED_PHONE_REGEX


class PartyType(models.TextChoices):
    CUSTOMER = "customer", _("Customer")
    VENDOR = "vendor", _("Vendor")
    BOTH = "both", _("Customer and vendor")


class BalanceType(models.TextChoices):
    RECEIVABLE = "receivable", _("They owe us")
    PAYABLE = "payable", _("We owe them")


class Party(TenantModel):
    type = models.CharField(max_length=10, choices=PartyType.choices)
    name = models.CharField(max_length=150)
    gstin = models.CharField(max_length=15, blank=True, help_text="Empty if unregistered.")
    pan = models.CharField(max_length=10, blank=True)
    state_code = models.CharField(max_length=2, help_text="GST state code: place of supply.")
    phone = models.CharField(max_length=13, blank=True)
    email = models.EmailField(blank=True)
    billing_address = models.TextField(blank=True)
    shipping_address = models.TextField(blank=True)
    opening_balance = MoneyField(default=0)
    opening_balance_type = models.CharField(max_length=10, choices=BalanceType.choices)
    credit_limit = MoneyField(null=True, blank=True, help_text="Empty = no limit.")
    ledger_account = models.OneToOneField(
        "ledger.Account", on_delete=models.PROTECT, related_name="party"
    )
    opening_entry = models.OneToOneField(
        "ledger.JournalEntry",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        help_text="The journal entry of the current opening balance.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name_plural = "parties"
        ordering = ["name", "pk"]
        indexes = [
            models.Index(fields=["business", "type"], name="party_business_type"),
            GinIndex(OpClass(Upper("name"), name="gin_trgm_ops"), name="party_name_trgm"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["business", "gstin"], condition=~Q(gstin=""), name="party_unique_gstin"
            ),
            models.CheckConstraint(condition=~Q(name=""), name="party_name_required"),
            models.CheckConstraint(
                condition=Q(state_code__regex=STATE_CODE_REGEX), name="party_state_code_format"
            ),
            models.CheckConstraint(
                condition=Q(gstin="")
                | (Q(gstin__regex=GSTIN_REGEX) & Q(gstin__startswith=F("state_code"))),
                name="party_gstin_format_and_state",
            ),
            models.CheckConstraint(
                condition=Q(pan="") | Q(pan__regex=PAN_REGEX), name="party_pan_format"
            ),
            models.CheckConstraint(
                condition=Q(phone="") | Q(phone__regex=STORED_PHONE_REGEX),
                name="party_phone_format",
            ),
            models.CheckConstraint(
                condition=Q(opening_balance__gte=0)
                & (Q(credit_limit__isnull=True) | Q(credit_limit__gte=0)),
                name="party_amounts_not_negative",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def is_customer(self) -> bool:
        return self.type in (PartyType.CUSTOMER, PartyType.BOTH)
