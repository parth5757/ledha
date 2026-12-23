import django_filters
from django.db.models import BooleanField, Case, F, Q, Value, When
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import mixins
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.dates import business_today
from apps.core.pagination import LongListCursorPagination
from apps.core.search import fuzzy_search, search_parameter
from apps.core.viewsets import MasterViewSet, TenantGenericViewSet
from apps.tenancy.permissions import (
    CanManageMasters,
    CanManageStock,
    CanViewStock,
    Capability,
    has_capability,
)

from . import documents, services
from .models import (
    StockAdjustment,
    StockBalance,
    StockMovement,
    StockTransfer,
    Warehouse,
)
from .serializers import (
    StockAdjustmentSerializer,
    StockBalanceSerializer,
    StockMovementSerializer,
    StockTransferSerializer,
    WarehouseSerializer,
)


class WarehouseViewSet(MasterViewSet):
    """Shops and godowns. Exactly one active warehouse is the default."""

    queryset = Warehouse.objects.all().order_by("-is_default", "name", "pk")
    serializer_class = WarehouseSerializer
    permission_classes = (CanManageMasters,)
    read_permission_classes = ()
    filterset_fields = ("is_active",)

    def create_object(self, data):
        return services.create_warehouse(
            business=self.request.business, user=self.request.user, data=data
        )

    def update_object(self, instance, data):
        return services.update_warehouse(instance, user=self.request.user, data=data)

    def delete_object(self, instance):
        services.delete_warehouse(instance, user=self.request.user)

    def set_active(self, instance, active):
        return services.set_warehouse_active(instance, user=self.request.user, active=active)

    @extend_schema(request=None, description="Make this the default warehouse.")
    @action(detail=True, methods=["post"], url_path="make-default")
    def make_default(self, request, pk=None):
        warehouse = services.make_default_warehouse(self.get_object(), user=request.user)
        return Response(self.get_serializer(warehouse).data)


# --- Stock summary and movement history -------------------------------------------------


class StockBalanceFilter(django_filters.FilterSet):
    category = django_filters.UUIDFilter(field_name="product__category")
    low_stock = django_filters.BooleanFilter(
        field_name="is_low", help_text="Only products at or below their minimum stock."
    )

    class Meta:
        model = StockBalance
        fields = ["warehouse", "product", "category", "low_stock"]


@extend_schema_view(list=extend_schema(parameters=[search_parameter("SKU or barcode")]))
class StockBalanceViewSet(TenantGenericViewSet, mixins.ListModelMixin):
    """Stock summary: quantity (and, for roles that see cost, value) per product and
    warehouse."""

    queryset = (
        StockBalance.objects.select_related("product__unit", "warehouse")
        .annotate(
            is_low=Case(
                When(
                    Q(product__min_stock__gt=0) & Q(quantity__lte=F("product__min_stock")),
                    then=Value(True),
                ),
                default=Value(False),
                output_field=BooleanField(),
            )
        )
        .order_by("product__name", "warehouse__name", "pk")
    )
    serializer_class = StockBalanceSerializer
    permission_classes = (CanViewStock,)
    filterset_class = StockBalanceFilter

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        term = self.request.query_params.get("search", "").strip()
        exact = Q(product__sku=term.upper()) | Q(product__barcode=term)
        return fuzzy_search(queryset, term, exact=exact, name_field="product__name")


class StockMovementFilter(django_filters.FilterSet):
    date_from = django_filters.DateFilter(field_name="date", lookup_expr="gte")
    date_to = django_filters.DateFilter(field_name="date", lookup_expr="lte")

    class Meta:
        model = StockMovement
        fields = ["product", "warehouse", "movement_type", "date_from", "date_to"]


class StockMovementViewSet(TenantGenericViewSet, mixins.ListModelMixin, mixins.RetrieveModelMixin):
    """Movement history, newest first: where every unit came from and went."""

    queryset = StockMovement.objects.select_related("product", "warehouse")
    serializer_class = StockMovementSerializer
    permission_classes = (CanViewStock,)
    filterset_class = StockMovementFilter
    pagination_class = LongListCursorPagination


# --- Transfers and adjustments ---------------------------------------------------------


class _StockDocumentViewSet(
    TenantGenericViewSet,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
):
    """Posted at once; never edited or deleted (fix mistakes with another document)."""

    permission_classes = (CanManageStock,)

    def _with_date(self, data):
        return {**data, "date": data.get("date") or business_today()}


class StockTransferViewSet(_StockDocumentViewSet):
    queryset = StockTransfer.objects.select_related(
        "from_warehouse", "to_warehouse"
    ).prefetch_related("lines__product")
    serializer_class = StockTransferSerializer
    filterset_fields = ("from_warehouse", "to_warehouse")

    def create_object(self, data):
        transfer = documents.create_transfer(
            business=self.request.business, user=self.request.user, data=self._with_date(data)
        )
        return self.get_queryset().get(pk=transfer.pk)


class StockAdjustmentViewSet(_StockDocumentViewSet):
    queryset = StockAdjustment.objects.select_related("warehouse").prefetch_related(
        "lines__product"
    )
    serializer_class = StockAdjustmentSerializer
    filterset_fields = ("warehouse", "reason")

    def create_object(self, data):
        adjustment = documents.create_adjustment(
            business=self.request.business,
            user=self.request.user,
            data=self._with_date(data),
            may_set_cost=has_capability(self.request.membership, Capability.VIEW_COST),
        )
        return self.get_queryset().get(pk=adjustment.pk)
