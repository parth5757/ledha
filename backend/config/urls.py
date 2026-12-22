from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView

from apps.core.views import HealthView

api_v1_patterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("", include("apps.accounts.urls")),
    path("", include("apps.tenancy.urls")),
    path("", include("apps.ledger.urls")),
    path("", include("apps.reference.urls")),
    path("", include("apps.catalog.urls")),
    path("", include("apps.parties.urls")),
    path("", include("apps.inventory.urls")),
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include(api_v1_patterns)),
]

# Errors outside DRF views (unknown URLs, crashes) also use the standard error format.
handler404 = "apps.core.exception_handler.handler404"
handler500 = "apps.core.exception_handler.handler500"
