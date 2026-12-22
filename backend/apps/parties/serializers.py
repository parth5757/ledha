from rest_framework import serializers

from apps.core.fields import MONEY_DECIMAL_PLACES
from apps.core.serializers import TenantModelSerializer

from .models import Party


class PartySerializer(TenantModelSerializer):
    balance = serializers.DecimalField(
        max_digits=18,
        decimal_places=MONEY_DECIMAL_PLACES,
        read_only=True,
        help_text="From the ledger. Positive: they owe us. Negative: we owe them.",
    )

    class Meta:
        model = Party
        fields = [
            "id",
            "type",
            "name",
            "gstin",
            "pan",
            "state_code",
            "phone",
            "email",
            "billing_address",
            "shipping_address",
            "opening_balance",
            "opening_balance_type",
            "credit_limit",
            "balance",
            "ledger_account",
            "is_active",
        ]
        read_only_fields = ["ledger_account", "is_active"]
        extra_kwargs = {
            "opening_balance": {"min_value": 0},
            "credit_limit": {"min_value": 0},
            "state_code": {
                "required": False,
                "help_text": "Default: the GSTIN's state, or the business's state.",
            },
            "opening_balance_type": {
                "required": False,
                "help_text": "Default: payable for vendors, receivable otherwise.",
            },
            # Format checks (with friendly messages) are in parties.services.
            "phone": {"max_length": 20},
        }
