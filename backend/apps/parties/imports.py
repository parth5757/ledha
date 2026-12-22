"""Party import from Excel. Rows go through ``parties.services.create_party``: each
party gets its ledger account and opening balance entry, as through the API."""

from rest_framework import serializers

from apps.core.excel import CellText, Column
from apps.core.fields import MONEY_DECIMAL_PLACES

from . import services
from .models import BalanceType, PartyType

COLUMNS = (
    Column(
        "type",
        "Type",
        required=True,
        example="customer",
        help="customer, vendor or both.",
    ),
    Column("name", "Name", required=True, example="Ramesh Traders"),
    Column("gstin", "GSTIN", example="", help="Empty if unregistered.", text=True),
    Column("pan", "PAN", example="", help="Taken from the GSTIN if empty.", text=True),
    Column(
        "state_code",
        "State code",
        example="24",
        help="2-digit GST state code. Empty: from the GSTIN, or your business's state.",
        text=True,
    ),
    Column("phone", "Phone", example="9825012345", text=True),
    Column("email", "Email", example=""),
    Column("billing_address", "Billing address", example="Station Road, Rajkot"),
    Column("shipping_address", "Shipping address", example=""),
    Column("opening_balance", "Opening balance", example="1500.00"),
    Column(
        "opening_balance_type",
        "Balance type",
        example="receivable",
        help="receivable (they owe us) or payable (we owe them). Empty: by type.",
    ),
    Column("credit_limit", "Credit limit", example="", help="Empty for no limit."),
)


def _lower(value):
    return str(value).strip().lower() if value is not None else value


def _money(**kwargs):
    return serializers.DecimalField(
        max_digits=14, decimal_places=MONEY_DECIMAL_PLACES, min_value=0, required=False, **kwargs
    )


class PartyRowSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=PartyType.choices)
    name = CellText(max_length=150)
    gstin = CellText(max_length=20, required=False)
    pan = CellText(max_length=20, required=False)
    state_code = CellText(max_length=2, required=False)
    phone = CellText(max_length=20, required=False)
    email = CellText(max_length=254, required=False)
    billing_address = CellText(required=False)
    shipping_address = CellText(required=False)
    opening_balance = _money()
    opening_balance_type = serializers.ChoiceField(choices=BalanceType.choices, required=False)
    credit_limit = _money()


def import_party(*, business, user, values: dict):
    values = dict(values)
    for name in ("type", "opening_balance_type"):
        if name in values:
            values[name] = _lower(values[name])
    if isinstance(values.get("state_code"), int):  # Excel turns "07" into 7
        values["state_code"] = f"{values['state_code']:02d}"
    row = PartyRowSerializer(data=values)
    row.is_valid(raise_exception=True)
    return services.create_party(business=business, user=user, data=dict(row.validated_data))
