from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("accounts", views.AccountViewSet, basename="account")

urlpatterns = [
    path("reports/trial-balance/", views.TrialBalanceView.as_view(), name="report-trial-balance"),
    *router.urls,
]
