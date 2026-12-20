from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.core.models import TenantModel


class DocType(models.TextChoices):
    SALES_INVOICE = "sales_invoice", _("Sales invoice")
    CREDIT_NOTE = "credit_note", _("Credit note")
    PURCHASE_BILL = "purchase_bill", _("Purchase bill")
    DEBIT_NOTE = "debit_note", _("Debit note")
    RECEIPT = "receipt", _("Payment receipt")
    PAYMENT = "payment", _("Payment voucher")


# Suggested prefixes for a new business (used by the setup wizard in Task 3).
DEFAULT_PREFIXES = {
    DocType.SALES_INVOICE: "INV/",
    DocType.CREDIT_NOTE: "CN/",
    DocType.PURCHASE_BILL: "PB/",
    DocType.DEBIT_NOTE: "DN/",
    DocType.RECEIPT: "RCT/",
    DocType.PAYMENT: "PAY/",
}


class NumberSeries(TenantModel):
    """One document number series per business, document type and financial year (R7).

    Only ``numbering.services`` changes ``next_number``, under ``select_for_update``.
    """

    doc_type = models.CharField(max_length=30, choices=DocType.choices)
    financial_year = models.ForeignKey(
        "tenancy.FinancialYear", on_delete=models.PROTECT, related_name="number_series"
    )
    prefix = models.CharField(max_length=10, blank=True)
    next_number = models.PositiveIntegerField(default=1)
    padding = models.PositiveSmallIntegerField(default=4)

    class Meta:
        verbose_name_plural = "number series"
        constraints = [
            models.UniqueConstraint(
                fields=["business", "doc_type", "financial_year"],
                name="number_series_unique_per_year",
            ),
            models.CheckConstraint(
                condition=Q(next_number__gte=1), name="number_series_next_positive"
            ),
            models.CheckConstraint(
                condition=Q(padding__gte=1, padding__lte=10), name="number_series_padding_range"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.doc_type} {self.financial_year} ({self.prefix})"
