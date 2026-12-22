"""Lookups other apps use to check codes against the reference data."""

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from apps.core.dates import business_today

from .models import State, StateKind, TaxRate


def check_state_code(code: str, *, allow_foreign: bool = False) -> str:
    """``code`` must be a current GST state code. Raises ValidationError otherwise."""
    state = State.objects.filter(code=code, is_active=True).first()
    if state is None or (state.kind == StateKind.FOREIGN and not allow_foreign):
        raise ValidationError(
            _("%(code)s is not a GST state code.") % {"code": code}, code="invalid_state"
        )
    return code


def check_tax_rate_in_effect(tax_rate: TaxRate, on=None) -> TaxRate:
    on = on or business_today()
    if not tax_rate.is_in_effect(on):
        raise ValidationError(
            _("%(rate)s does not apply on %(date)s.") % {"rate": tax_rate.label, "date": on},
            code="tax_rate_not_in_effect",
        )
    return tax_rate
