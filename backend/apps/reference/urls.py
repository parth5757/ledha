from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("reference/states", views.StateViewSet, basename="state")
router.register("reference/uqc", views.UqcViewSet, basename="uqc")
router.register("reference/tax-rates", views.TaxRateViewSet, basename="tax-rate")

urlpatterns = router.urls
