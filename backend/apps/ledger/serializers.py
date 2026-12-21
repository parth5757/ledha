from rest_framework import serializers

from apps.core.fields import MONEY_DECIMAL_PLACES
from apps.core.serializers import TenantModelSerializer

from .models import Account, AccountType


class AccountSerializer(TenantModelSerializer):
    normal_balance = serializers.SerializerMethodField(
        help_text="The side where this account's balance normally sits."
    )

    class Meta:
        model = Account
        fields = [
            "id",
            "code",
            "name",
            "type",
            "normal_balance",
            "is_system",
            "system_key",
            "is_active",
        ]
        read_only_fields = fields

    def get_normal_balance(self, account) -> str:
        return "debit" if account.is_debit_normal else "credit"


def _money(**kwargs):
    # Totals can exceed one line's 14 digits.
    return serializers.DecimalField(max_digits=18, decimal_places=MONEY_DECIMAL_PLACES, **kwargs)


class TrialBalanceQuerySerializer(serializers.Serializer):
    date_from = serializers.DateField(
        required=False, help_text="First day of the period. Default: start of this financial year."
    )
    date_to = serializers.DateField(required=False, help_text="Last day. Default: today (India).")
    include_zero = serializers.BooleanField(
        default=False, help_text="Also list active accounts with no entries."
    )

    def validate(self, attrs):
        start, end = attrs.get("date_from"), attrs.get("date_to")
        if start and end and start > end:
            raise serializers.ValidationError({"date_from": ["Must be on or before date_to."]})
        return attrs


class _Amounts(serializers.Serializer):
    opening_debit = _money()
    opening_credit = _money()
    period_debit = _money()
    period_credit = _money()
    closing_debit = _money()
    closing_credit = _money()


class TrialBalanceRowSerializer(_Amounts):
    account_id = serializers.UUIDField(source="account.id")
    code = serializers.CharField(source="account.code")
    name = serializers.CharField(source="account.name")
    type = serializers.ChoiceField(source="account.type", choices=AccountType.choices)
    system_key = serializers.CharField(source="account.system_key")


class TrialBalanceSerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    rows = TrialBalanceRowSerializer(many=True)
    totals = _Amounts()
    is_balanced = serializers.BooleanField(help_text="Always true unless the ledger is corrupt.")
