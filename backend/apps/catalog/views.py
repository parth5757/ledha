from django.db.models import Q
from drf_spectacular.utils import extend_schema, extend_schema_view

from apps.core.search import fuzzy_search, search_parameter
from apps.core.viewsets import ExcelImportMixin, MasterViewSet
from apps.tenancy.permissions import CanManageMasters

from . import imports, services
from .models import Category, Product, Unit
from .serializers import CategorySerializer, ProductSerializer, UnitSerializer


class CatalogViewSet(MasterViewSet):
    """Every member may read the catalog; owner and accountant change it."""

    permission_classes = (CanManageMasters,)
    read_permission_classes = ()


class CategoryViewSet(CatalogViewSet):
    queryset = Category.objects.all().order_by("name", "pk")
    serializer_class = CategorySerializer
    filterset_fields = ("parent", "is_active")

    def create_object(self, data):
        return services.create_category(
            business=self.request.business, user=self.request.user, data=data
        )

    def update_object(self, instance, data):
        return services.update_category(instance, user=self.request.user, data=data)


class UnitViewSet(CatalogViewSet):
    queryset = Unit.objects.all().order_by("name", "pk")
    serializer_class = UnitSerializer
    filterset_fields = ("is_active",)

    def create_object(self, data):
        return services.create_unit(
            business=self.request.business, user=self.request.user, data=data
        )

    def update_object(self, instance, data):
        return services.update_unit(instance, user=self.request.user, data=data)


@extend_schema_view(list=extend_schema(parameters=[search_parameter("SKU or barcode")]))
class ProductViewSet(ExcelImportMixin, CatalogViewSet):
    import_columns = imports.COLUMNS
    import_sheet = "Products"
    import_permission_classes = (CanManageMasters,)
    queryset = Product.objects.select_related("unit", "category", "tax_rate").order_by("name", "pk")
    serializer_class = ProductSerializer
    filterset_fields = ("category", "unit", "is_active", "is_service")

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if self.action != "list":
            return queryset
        term = self.request.query_params.get("search", "").strip()
        return fuzzy_search(queryset, term, exact=Q(sku=term.upper()) | Q(barcode=term))

    def create_object(self, data):
        return services.create_product(
            business=self.request.business, user=self.request.user, data=data
        )

    def update_object(self, instance, data):
        return services.update_product(instance, user=self.request.user, data=data)

    def import_row(self, values):
        return imports.import_product(
            business=self.request.business, user=self.request.user, values=values
        )
