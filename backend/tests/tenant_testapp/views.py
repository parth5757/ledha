from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core import services
from apps.core.serializers import TenantModelSerializer
from apps.core.viewsets import TenantViewSet

from .models import Gadget, Widget


class GadgetSerializer(TenantModelSerializer):
    class Meta:
        model = Gadget
        fields = ["id", "name", "price", "is_active", "business"]


class WidgetSerializer(TenantModelSerializer):
    class Meta:
        model = Widget
        fields = ["id", "name", "gadget", "extras", "quantity"]


class GadgetViewSet(TenantViewSet):
    queryset = Gadget.objects.all()
    serializer_class = GadgetSerializer

    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        gadget = services.update_object(
            self.get_object(), user=request.user, data={"is_active": False}
        )
        return Response(self.get_serializer(gadget).data)


class WidgetViewSet(TenantViewSet):
    queryset = Widget.objects.select_related("gadget").prefetch_related("extras")
    serializer_class = WidgetSerializer
