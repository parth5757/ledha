from drf_spectacular.utils import extend_schema
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.viewsets import MasterViewSet
from apps.tenancy.permissions import CanManageMasters

from . import services
from .models import Warehouse
from .serializers import WarehouseSerializer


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
