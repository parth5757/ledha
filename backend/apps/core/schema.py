"""OpenAPI schema: the standard error responses, and the headers of tenant endpoints."""

from drf_spectacular.openapi import AutoSchema
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter

from . import idempotency, tenancy
from .serializers import ErrorResponseSerializer

BUSINESS_HEADER = OpenApiParameter(
    name=tenancy.HEADER,
    type=OpenApiTypes.UUID,
    location=OpenApiParameter.HEADER,
    required=True,
    description="Business the request works on. The user needs an active membership in it.",
)

IDEMPOTENCY_HEADER = OpenApiParameter(
    name=idempotency.HEADER,
    type=OpenApiTypes.STR,
    location=OpenApiParameter.HEADER,
    required=False,
    description=(
        "Optional key (up to 255 characters). Repeating a request with the same key "
        "within 48 hours returns the first response instead of creating a duplicate."
    ),
)


class ErrorAutoSchema(AutoSchema):
    """Documents the standard error responses (``ErrorResponse``) of an endpoint.

    The default schema class for every API view.
    """

    def _error_codes(self) -> list[str]:
        codes = ["400", "401"]
        if "{" in self.path:  # detail route: the object may not exist (or be another business's)
            codes.append("404")
        if self.method in ("POST", "PUT", "PATCH", "DELETE"):
            codes.append("409")
        if self.method in ("POST", "PUT", "PATCH"):
            codes.append("422")
        codes.append("429")  # every endpoint is throttled
        return codes

    def _map_basic_serializer(self, serializer, direction):
        # Cost fields (HidesCostMixin) are missing for roles that may not see cost, so
        # the schema must not promise them.
        schema = super()._map_basic_serializer(serializer, direction)
        hidden = set(getattr(serializer, "cost_fields", ()))
        if hidden and "required" in schema:
            schema["required"] = [name for name in schema["required"] if name not in hidden]
            if not schema["required"]:
                del schema["required"]
        return schema

    def _get_response_bodies(self, direction="response"):
        responses = super()._get_response_bodies(direction)
        for code in self._error_codes():
            responses.setdefault(
                code,
                self._get_response_for_code(ErrorResponseSerializer, code, direction=direction),
            )
        return responses


class TenantAutoSchema(ErrorAutoSchema):
    def get_override_parameters(self):
        parameters = [*super().get_override_parameters(), BUSINESS_HEADER]
        if self.method == "POST":
            parameters.append(IDEMPOTENCY_HEADER)
        return parameters

    def _error_codes(self) -> list[str]:
        return sorted({*super()._error_codes(), "403"})
