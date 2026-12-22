from apps.core.serializers import TenantModelSerializer

from .models import Warehouse


class WarehouseSerializer(TenantModelSerializer):
    class Meta:
        model = Warehouse
        fields = ["id", "name", "address", "is_default", "is_active"]
        read_only_fields = ["is_default", "is_active"]
