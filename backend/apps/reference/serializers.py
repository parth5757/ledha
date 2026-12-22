from rest_framework import serializers

from .models import State, TaxRate, Uqc


class StateSerializer(serializers.ModelSerializer):
    class Meta:
        model = State
        fields = ["code", "name", "kind", "is_active"]


class UqcSerializer(serializers.ModelSerializer):
    class Meta:
        model = Uqc
        fields = ["code", "description"]


class TaxRateSerializer(serializers.ModelSerializer):
    label = serializers.CharField(read_only=True, help_text='e.g. "GST 18%" or "Exempt".')

    class Meta:
        model = TaxRate
        fields = ["id", "kind", "rate", "cess_rate", "label", "effective_from", "effective_to"]


class TaxRateQuerySerializer(serializers.Serializer):
    on = serializers.DateField(
        required=False, help_text="Only rates that apply on this date. Default: today (India)."
    )
    all = serializers.BooleanField(
        default=False, help_text="Every rate, including those no longer (or not yet) in effect."
    )
