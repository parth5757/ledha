"""National reference data: GST state codes, unit quantity codes, GST rates (rule R6).

These tables are shared by every business (not tenant data). They are loaded from the
JSON files in ``data/`` by ``manage.py load_reference_data``; a rate change is a data
change there, never a code change. The API only reads them.
"""

from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.core.validators import STATE_CODE_REGEX


class StateKind(models.TextChoices):
    STATE = "state", _("State")
    UNION_TERRITORY = "union_territory", _("Union territory")
    OTHER_TERRITORY = "other_territory", _("Other territory")
    FOREIGN = "foreign", _("Outside India")


class State(models.Model):
    """A GST state code: the first two digits of a GSTIN, and the place of supply."""

    code = models.CharField(max_length=2, primary_key=True)
    name = models.CharField(max_length=100)
    kind = models.CharField(max_length=20, choices=StateKind.choices)
    is_active = models.BooleanField(
        default=True, help_text="Inactive codes are kept for old documents only."
    )

    class Meta:
        ordering = ["code"]
        constraints = [
            models.CheckConstraint(
                condition=Q(code__regex=STATE_CODE_REGEX), name="state_code_format"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.code} {self.name}"


class Uqc(models.Model):
    """GST Unique Quantity Code (NOS, KGS, LTR, ...), reported in the HSN summary."""

    code = models.CharField(max_length=3, primary_key=True)
    description = models.CharField(max_length=50)

    class Meta:
        ordering = ["code"]
        verbose_name = "UQC"
        constraints = [
            models.CheckConstraint(condition=Q(code__regex=r"^[A-Z]{3}$"), name="uqc_code_format"),
        ]

    def __str__(self) -> str:
        return self.code


class TaxKind(models.TextChoices):
    TAXABLE = "taxable", _("Taxable")
    NIL_RATED = "nil_rated", _("Nil rated")
    EXEMPT = "exempt", _("Exempt")
    NON_GST = "non_gst", _("Non-GST")


class TaxRateQuerySet(models.QuerySet):
    def in_effect(self, on):
        """Rates that apply on date ``on``."""
        return self.filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=on), effective_from__lte=on
        )


class TaxRate(models.Model):
    """A GST rate with the dates it applies. ``rate`` is the total (CGST + SGST, or IGST).

    Products point to one; the invoice copies the numbers onto its lines (3.3 Sales).
    """

    kind = models.CharField(max_length=10, choices=TaxKind.choices, default=TaxKind.TAXABLE)
    rate = models.DecimalField(max_digits=5, decimal_places=2)
    cess_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True, help_text="Last day; empty = open.")

    objects = TaxRateQuerySet.as_manager()

    class Meta:
        ordering = ["kind", "rate", "cess_rate", "effective_from"]
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "rate", "cess_rate", "effective_from"], name="tax_rate_unique"
            ),
            models.CheckConstraint(
                condition=Q(rate__gte=0, rate__lte=100, cess_rate__gte=0, cess_rate__lte=400),
                name="tax_rate_range",
            ),
            models.CheckConstraint(
                condition=Q(kind="taxable") | Q(rate=0, cess_rate=0),
                name="tax_rate_untaxed_is_zero",
            ),
            models.CheckConstraint(
                condition=Q(effective_to__isnull=True) | Q(effective_to__gte=F("effective_from")),
                name="tax_rate_dates_ordered",
            ),
        ]

    def __str__(self) -> str:
        return self.label

    @property
    def label(self) -> str:
        if self.kind != TaxKind.TAXABLE:
            return str(TaxKind(self.kind).label)
        text = f"GST {self.rate.normalize():f}%"
        if self.cess_rate:
            text += f" + Cess {self.cess_rate.normalize():f}%"
        return text

    def is_in_effect(self, on) -> bool:
        return self.effective_from <= on and (self.effective_to is None or on <= self.effective_to)
