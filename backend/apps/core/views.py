from drf_spectacular.openapi import AutoSchema
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .health import OK, get_health
from .serializers import HealthSerializer


class PublicView(APIView):
    """Base for endpoints that work without login (register, login, refresh, reset).

    No authenticator runs, so a stale ``Authorization`` header cannot break login.
    Failed logins and bad tokens still answer 401 with a ``WWW-Authenticate`` header.
    Every public view must also be listed in ``PUBLIC_VIEWS`` in tests/api/isolation.py.
    """

    authentication_classes = ()
    permission_classes = (AllowAny,)

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'


class AccountScopedMixin:
    """For endpoints that need a logged-in user but no business (profile, business list).

    They work on ``request.user`` only and never read ``X-Business-ID``. The isolation
    test checks that each one answers 401 ``not_authenticated`` without login.
    """

    permission_classes = (IsAuthenticated,)


class HealthView(APIView):
    """Liveness and dependency check. Public: no login and no business needed."""

    authentication_classes = ()
    permission_classes = (AllowAny,)
    # Not throttled: throttling needs Redis, and this endpoint must report a Redis outage.
    throttle_classes = ()
    schema = AutoSchema()

    @extend_schema(
        operation_id="health_check",
        responses={200: HealthSerializer, 503: HealthSerializer},
    )
    def get(self, request: Request) -> Response:
        result = get_health()
        code = status.HTTP_200_OK if result["status"] == OK else status.HTTP_503_SERVICE_UNAVAILABLE
        return Response(HealthSerializer(result).data, status=code)
