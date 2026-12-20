from rest_framework import serializers

STATUS_CHOICES = ["ok", "error"]


class HealthSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=STATUS_CHOICES)
    database = serializers.ChoiceField(choices=STATUS_CHOICES)
    redis = serializers.ChoiceField(choices=STATUS_CHOICES)
