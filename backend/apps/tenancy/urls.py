from django.urls import path
from rest_framework.routers import SimpleRouter

from . import views

router = SimpleRouter()
router.register("businesses", views.BusinessViewSet, basename="business")
router.register("members", views.MemberViewSet, basename="member")
router.register("invites", views.InviteViewSet, basename="invite")

urlpatterns = [
    path("auth/invites/preview/", views.InvitePreviewView.as_view(), name="invite-preview"),
    path("auth/invites/accept/", views.InviteAcceptView.as_view(), name="invite-accept"),
    *router.urls,
]
