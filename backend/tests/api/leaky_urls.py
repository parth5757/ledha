"""Deliberately broken endpoints. Used only to prove the isolation checks catch leaks."""

from django.urls import include, path
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.routers import SimpleRouter
from rest_framework.views import APIView

from apps.core.views import AccountScopedMixin
from apps.tenancy.views import MemberViewSet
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


class LeakyMemberViewSet(MemberViewSet):
    """Forgot the role permission: every member can manage people."""

    permission_classes = ()


class UnscopedView(APIView):
    """A plain view that bypasses TenantViewSet entirely."""

    def get(self, request):
        return Response([])


class OpenAccountView(AccountScopedMixin, APIView):
    """An account-scoped view that dropped the login requirement."""

    permission_classes = (AllowAny,)

    def get(self, request):
        return Response({})


router = SimpleRouter()
router.register("leaky/gadgets", LeakyGadgetViewSet, basename="leaky-gadget")
router.register("leaky/widgets", LeakyWidgetViewSet, basename="leaky-widget")
router.register("leaky/members", LeakyMemberViewSet, basename="leaky-member")

urlpatterns = [
    path("api/v1/", include(router.urls)),
    path("api/v1/unscoped/", UnscopedView.as_view(), name="unscoped"),
    path("api/v1/open-account/", OpenAccountView.as_view(), name="open-account"),
]
