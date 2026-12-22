"""Chart of accounts and journal (development plan 3.3 Money, rule R4).

The journal is the source of truth for money. Rows are only ever added:
- each line has exactly one of debit/credit above zero (CHECK constraint);
- each entry has at least two lines and balances, checked by a deferred constraint
  trigger at commit, so even code that bypasses ``post_journal`` cannot commit an
  unbalanced entry;
- triggers refuse UPDATE and DELETE on entries and lines. Corrections are reversals.
The triggers are in migration 0002.
"""

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.core.fields import MoneyField
from apps.core.models import TenantManager, TenantModel

from . import chart


class AccountType(models.TextChoices):
    ASSET = chart.ASSET, _("Asset")
    LIABILITY = chart.LIABILITY, _("Liability")
    EQUITY = chart.EQUITY, _("Equity")
    INCOME = chart.INCOME, _("Income")
    EXPENSE = chart.EXPENSE, _("Expense")


# Accounts whose balance is normally on the debit side; the rest are credit-normal.
DEBIT_NORMAL_TYPES = frozenset({AccountType.ASSET, AccountType.EXPENSE})


class Account(TenantModel):
    code = models.CharField(max_length=20)
    name = models.CharField(max_length=150)
    type = models.CharField(max_length=10, choices=AccountType.choices)
    is_system = models.BooleanField(default=False)
    system_key = models.CharField(
        max_length=40, blank=True, help_text="Set on system accounts; services look them up by it."
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.UniqueConstraint(fields=["business", "code"], name="account_unique_code"),
            models.UniqueConstraint(
                fields=["business", "system_key"],
                condition=~Q(system_key=""),
                name="account_unique_system_key",
            ),
            models.CheckConstraint(
                condition=Q(is_system=False, system_key="")
                | (Q(is_system=True) & ~Q(system_key="")),
                name="account_system_key_iff_system",
            ),
            models.CheckConstraint(
                condition=Q(is_system=False) | Q(is_active=True),
                name="account_system_always_active",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"

    @property
    def is_debit_normal(self) -> bool:
        return self.type in DEBIT_NORMAL_TYPES


class JournalEntry(TenantModel):
    date = models.DateField()
    narration = models.CharField(max_length=500, blank=True)
    source_type = models.CharField(
        max_length=50, help_text="What created the entry, e.g. sales.SalesInvoice or manual."
    )
    source_id = models.UUIDField(null=True, blank=True)
    financial_year = models.ForeignKey(
        "tenancy.FinancialYear", on_delete=models.PROTECT, related_name="journal_entries"
    )
    is_reversal = models.BooleanField(default=False)
    reverses = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )

    class Meta:
        verbose_name_plural = "journal entries"
        indexes = [
            models.Index(fields=["business", "date"], name="journal_entry_business_date"),
            models.Index(
                fields=["business", "source_type", "source_id"], name="journal_entry_source"
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(is_reversal=False, reverses__isnull=True)
                | Q(is_reversal=True, reverses__isnull=False),
                name="journal_entry_reversal_link",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.date} {self.narration or self.source_type}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("Posted journal entries cannot be changed. Post a reversal.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Posted journal entries cannot be deleted. Post a reversal.")


class JournalLine(models.Model):
    id = models.BigAutoField(primary_key=True)
    business = models.ForeignKey("tenancy.Business", on_delete=models.PROTECT, related_name="+")
    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="lines")
    party = models.ForeignKey(
        "parties.Party",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="journal_lines",
        help_text="The customer or vendor this line is about (party statements).",
    )
    date = models.DateField(help_text="Copy of the entry's date, for report indexes.")
    debit = MoneyField(default=0)
    credit = MoneyField(default=0)

    objects = TenantManager()

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index(fields=["business", "account", "date"], name="journal_line_account_date"),
            models.Index(fields=["business", "date"], name="journal_line_business_date"),
            models.Index(fields=["business", "party", "date"], name="journal_line_party_date"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(debit__gt=0, credit=0) | Q(credit__gt=0, debit=0),
                name="journal_line_one_side",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.account} Dr {self.debit} Cr {self.credit}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("Journal lines cannot be changed. Post a reversal.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("Journal lines cannot be deleted. Post a reversal.")
