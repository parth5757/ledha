"""Accounts endpoints. Views validate input and call ``apps.accounts.services``."""

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.views import AccountScopedMixin, PublicView

from . import services
from .serializers import (
    LoginSerializer,
    PasswordChangeSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    ProfileUpdateSerializer,
    RefreshSerializer,
    RegisterSerializer,
    SessionSerializer,
    TokenPairSerializer,
    UserSerializer,
)
from .throttles import (
    LoginAccountThrottle,
    LoginIPThrottle,
    PasswordResetAccountThrottle,
    PasswordResetIPThrottle,
    RegisterThrottle,
)


def _valid(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _session(user, tokens) -> dict:
    return SessionSerializer({"user": user, **tokens}).data


class RegisterView(PublicView):
    throttle_classes = (RegisterThrottle,)

    @extend_schema(
        operation_id="auth_register",
        request=RegisterSerializer,
        responses={201: SessionSerializer},
    )
    def post(self, request):
        user = services.register_user(**_valid(RegisterSerializer, request))
        return Response(_session(user, services.issue_tokens(user)), status=status.HTTP_201_CREATED)


class LoginView(PublicView):
    throttle_classes = (LoginIPThrottle, LoginAccountThrottle)

    @extend_schema(
        operation_id="auth_login", request=LoginSerializer, responses={200: SessionSerializer}
    )
    def post(self, request):
        data = _valid(LoginSerializer, request)
        user, tokens = services.login(
            request=request, identifier=data["identifier"], password=data["password"]
        )
        return Response(_session(user, tokens))


class RefreshView(PublicView):
    @extend_schema(
        operation_id="auth_refresh",
        request=RefreshSerializer,
        responses={200: TokenPairSerializer},
        description="Swap a refresh token for a new pair. The old refresh token stops working.",
    )
    def post(self, request):
        tokens = services.rotate_refresh_token(_valid(RefreshSerializer, request)["refresh"])
        return Response(TokenPairSerializer(tokens).data)


class LogoutView(PublicView):
    @extend_schema(
        operation_id="auth_logout",
        request=RefreshSerializer,
        responses={204: None},
        description="Blacklist this device's refresh token. Works with an expired access token.",
    )
    def post(self, request):
        services.logout(_valid(RefreshSerializer, request)["refresh"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class PasswordResetRequestView(PublicView):
    throttle_classes = (PasswordResetIPThrottle, PasswordResetAccountThrottle)

    @extend_schema(
        operation_id="auth_password_reset_request",
        request=PasswordResetRequestSerializer,
        responses={202: None},
        description=(
            "Emails a reset link if an account has this email. Always answers 202, so it "
            "does not reveal who has an account."
        ),
    )
    def post(self, request):
        services.request_password_reset(**_valid(PasswordResetRequestSerializer, request))
        return Response(status=status.HTTP_202_ACCEPTED)


class PasswordResetConfirmView(PublicView):
    throttle_classes = (PasswordResetIPThrottle,)

    @extend_schema(
        operation_id="auth_password_reset_confirm",
        request=PasswordResetConfirmSerializer,
        responses={204: None},
        description="Set a new password from the emailed link. Logs out every device.",
    )
    def post(self, request):
        services.confirm_password_reset(**_valid(PasswordResetConfirmSerializer, request))
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(AccountScopedMixin, APIView):
    @extend_schema(operation_id="me_retrieve", responses={200: UserSerializer})
    def get(self, request):
        return Response(UserSerializer(request.user).data)

    @extend_schema(
        operation_id="me_update", request=ProfileUpdateSerializer, responses={200: UserSerializer}
    )
    def patch(self, request):
        user = services.update_profile(request.user, data=_valid(ProfileUpdateSerializer, request))
        return Response(UserSerializer(user).data)


class PasswordChangeView(AccountScopedMixin, APIView):
    @extend_schema(
        operation_id="me_password_change",
        request=PasswordChangeSerializer,
        responses={200: TokenPairSerializer},
        description=(
            "Change the password. Logs out every device and returns new tokens for this one."
        ),
    )
    def post(self, request):
        tokens = services.change_password(request.user, **_valid(PasswordChangeSerializer, request))
        return Response(TokenPairSerializer(tokens).data)
