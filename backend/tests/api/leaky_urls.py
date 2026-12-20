"""Deliberately broken endpoints. Used only to prove the isolation checks catch leaks."""

from django.urls import include, path
from rest_framework.response import Response
from rest_framework.routers import SimpleRouter
from rest_framework.views import APIView

from tests.tenant_testapp.models import Gadget
from tests.tenant_testapp.views import GadgetViewSet, WidgetSerializer, WidgetViewSet


class LeakyGadgetViewSet(GadgetViewSet):
    """Forgot to filter by business."""

    def get_queryset(self):
        return Gadget.objects.order_by("created_at")


class LeakyWidgetSerializer(WidgetSerializer):
    """Accepts foreign keys from any business."""

    @staticmethod
    def _restrict(field, business):
        return None


class LeakyWidgetViewSet(WidgetViewSet):
    serializer_class = LeakyWidgetSerializer


class UnscopedView(APIView):
    """A plain view that bypasses TenantViewSet entirely."""

    def get(self, request):
        return Response([])


router = SimpleRouter()
router.register("leaky/gadgets", LeakyGadgetViewSet, basename="leaky-gadget")
router.register("leaky/widgets", LeakyWidgetViewSet, basename="leaky-widget")

urlpatterns = [
    path("api/v1/", include(router.urls)),
    path("api/v1/unscoped/", UnscopedView.as_view(), name="unscoped"),
]
