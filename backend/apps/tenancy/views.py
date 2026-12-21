"""Businesses, members and invites. Views validate input and call ``tenancy.services``."""

from drf_spectacular.utils import extend_schema
from rest_framework import exceptions, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.throttles import IPThrottle
from apps.core.views import AccountScopedMixin, PublicView
from apps.core.viewsets import PartialUpdateMixin, TenantGenericViewSet

from . import services
from .models import Business, Invite, Membership
from .permissions import CanManageUsers, Capability, HasCapability, has_capability
from .serializers import (
    BusinessCreateSerializer,
    BusinessSerializer,
    BusinessUpdateSerializer,
    InvitePreviewSerializer,
    InviteSerializer,
    InviteTokenSerializer,
    MembershipSerializer,
)


class InviteThrottle(IPThrottle):
    scope = "invite"


def _roles_of(user) -> dict:
    return dict(
        Membership.objects.filter(user=user, is_active=True).values_list("business_id", "role")
    )


# --- Businesses (logged in, no X-Business-ID) -------------------------------------------


class BusinessViewSet(
    AccountScopedMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """The businesses the user belongs to. Picking one = sending its id as X-Business-ID.

    Another business's id is a 404, as for tenant endpoints.
    """

    serializer_class = BusinessSerializer
    pagination_class = None  # a person belongs to a handful of businesses

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Business.objects.none()
        return services.businesses_of(self.request.user).order_by("name", "pk")

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if not getattr(self, "swagger_fake_view", False):
            context["roles"] = _roles_of(self.request.user)
        return context

    def _output(self, business, code=status.HTTP_200_OK):
        return Response(
            BusinessSerializer(business, context={"roles": _roles_of(self.request.user)}).data,
            status=code,
        )

    @extend_schema(
        request=BusinessCreateSerializer,
        responses={201: BusinessSerializer},
        description=(
            "Setup wizard: creates the business with you as owner, the current financial "
            "year, the default warehouse, the document number series and the accounts."
        ),
    )
    def create(self, request):
        serializer = BusinessCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        business = services.create_business(user=request.user, **serializer.validated_data)
        return self._output(business, status.HTTP_201_CREATED)

    @extend_schema(
        request=BusinessUpdateSerializer,
        responses={200: BusinessSerializer, 403: None},
        description="Change business details and settings. Owner only.",
    )
    def partial_update(self, request, pk=None):
        business = self.get_object()
        membership = Membership.objects.get(business=business, user=request.user)
        if not has_capability(membership, Capability.MANAGE_BUSINESS):
            raise exceptions.PermissionDenied(HasCapability.message)
        serializer = BusinessUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        business = services.update_business(
            business, user=request.user, data=serializer.validated_data
        )
        return self._output(business)


# --- Members and invites (tenant endpoints, owner only) ---------------------------------


class MemberViewSet(
    TenantGenericViewSet,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    PartialUpdateMixin,
):
    """People in the business. PATCH changes the role. Nobody is ever deleted:
    ``deactivate`` removes access, ``reactivate`` gives it back."""

    queryset = Membership.objects.select_related("user")
    serializer_class = MembershipSerializer
    permission_classes = (CanManageUsers,)

    def update_object(self, instance, data: dict):
        if "role" not in data:
            return instance
        return services.change_role(instance, user=self.request.user, role=data["role"])

    @extend_schema(request=None, responses={200: MembershipSerializer})
    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        membership = services.deactivate_membership(self.get_object(), user=request.user)
        return Response(self.get_serializer(membership).data)

    @extend_schema(request=None, responses={200: MembershipSerializer})
    @action(detail=True, methods=["post"])
    def reactivate(self, request, pk=None):
        membership = services.reactivate_membership(self.get_object(), user=request.user)
        return Response(self.get_serializer(membership).data)


class InviteViewSet(
    TenantGenericViewSet,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
):
    """Invite people by email or mobile number. The create response holds the link
    (and token) once, so the owner can also share it on WhatsApp."""

    queryset = Invite.objects.select_related("created_by", "accepted_by")
    serializer_class = InviteSerializer
    permission_classes = (CanManageUsers,)

    def create_object(self, data: dict):
        return services.create_invite(
            business=self.request.business,
            user=self.request.user,
            role=data["role"],
            email=data.get("email", ""),
            phone=data.get("phone", ""),
        )

    @extend_schema(request=None, responses={200: InviteSerializer})
    @action(detail=True, methods=["post"])
    def revoke(self, request, pk=None):
        invite = services.revoke_invite(self.get_object(), user=request.user)
        return Response(self.get_serializer(invite).data)


# --- Joining a business through an invite -------------------------------------------------


class InvitePreviewView(PublicView):
    throttle_classes = (InviteThrottle,)

    @extend_schema(
        operation_id="invite_preview",
        request=InviteTokenSerializer,
        responses={200: InvitePreviewSerializer},
        description="What an invite is for, shown before the invitee logs in or registers.",
    )
    def post(self, request):
        serializer = InviteTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        invite = services.preview_invite(serializer.validated_data["token"])
        return Response(InvitePreviewSerializer(invite).data)


class InviteAcceptView(AccountScopedMixin, APIView):
    throttle_classes = (InviteThrottle,)

    @extend_schema(
        operation_id="invite_accept",
        request=InviteTokenSerializer,
        responses={200: BusinessSerializer},
        description=(
            "Join the business. Your email or mobile number must be the one the invite was sent to."
        ),
    )
    def post(self, request):
        serializer = InviteTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = services.accept_invite(
            user=request.user, token=serializer.validated_data["token"]
        )
        return Response(
            BusinessSerializer(membership.business, context={"roles": _roles_of(request.user)}).data
        )
