from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .health import OK, get_health
from .serializers import HealthSerializer


class HealthView(APIView):
    """Liveness and dependency check. Public: no login and no business needed."""

    authentication_classes = ()
    permission_classes = (AllowAny,)

    @extend_schema(
        operation_id="health_check",
        responses={200: HealthSerializer, 503: HealthSerializer},
    )
    def get(self, request: Request) -> Response:
        result = get_health()
        code = status.HTTP_200_OK if result["status"] == OK else status.HTTP_503_SERVICE_UNAVAILABLE
        return Response(HealthSerializer(result).data, status=code)
