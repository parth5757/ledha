"""Read-only reference data for any logged-in user (no business needed)."""

from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets

from apps.core.dates import business_today
from apps.core.views import AccountScopedMixin

from .models import State, TaxRate, Uqc
from .serializers import StateSerializer, TaxRateQuerySerializer, TaxRateSerializer, UqcSerializer


class _ReferenceList(AccountScopedMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    pagination_class = None  # short, fixed lists


class StateViewSet(_ReferenceList):
    """GST state codes. Inactive codes are listed too, for old documents."""

    queryset = State.objects.all()
    serializer_class = StateSerializer


class UqcViewSet(_ReferenceList):
    """GST unit quantity codes, for units of measure."""

    queryset = Uqc.objects.all()
    serializer_class = UqcSerializer


class TaxRateViewSet(_ReferenceList):
    serializer_class = TaxRateSerializer
    queryset = TaxRate.objects.all()

    @extend_schema(
        parameters=[TaxRateQuerySerializer],
        description="GST rates that apply today (or on ``on``), or all of them.",
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):
            return queryset
        query = TaxRateQuerySerializer(data=self.request.query_params)
        query.is_valid(raise_exception=True)
        if query.validated_data["all"]:
            return queryset
        return queryset.in_effect(query.validated_data.get("on") or business_today())
