"""URLconf for tests: the real one plus the test-only tenant endpoints."""

from django.urls import include, path
from rest_framework.routers import SimpleRouter

from config.urls import handler404, handler500
from config.urls import urlpatterns as base_urlpatterns
from tests.tenant_testapp.views import GadgetViewSet, WidgetViewSet

router = SimpleRouter()
router.register("test/gadgets", GadgetViewSet, basename="test-gadget")
router.register("test/widgets", WidgetViewSet, basename="test-widget")

urlpatterns = [*base_urlpatterns, path("api/v1/", include(router.urls))]

__all__ = ["handler404", "handler500", "urlpatterns"]
