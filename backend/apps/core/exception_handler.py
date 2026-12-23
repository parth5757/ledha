"""Renders every API error in one format (development plan 3.2.5, testing plan A5.3).

{"error": {"code": "insufficient_stock",
           "message": "Only 3 units of Tata Salt 1kg in Main Shop",
           "fields": {"lines[2].quantity": ["Exceeds available stock"]}}}
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404, JsonResponse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.serializers import as_serializer_error
from rest_framework.views import exception_handler as drf_exception_handler
from rest_framework.views import set_rollback

from .exceptions import LedhaError

logger = logging.getLogger(__name__)

NON_FIELD_KEYS = {"non_field_errors", "__all__"}


def error_body(code: str, message: str, fields: dict | None = None) -> dict:
    return {"error": {"code": code, "message": str(message), "fields": fields or {}}}


def flatten_errors(detail, path: str = "") -> tuple[dict[str, list[str]], list[str]]:
    """Turn DRF's nested error detail into ``{"lines[2].quantity": [...]}``.

    Returns (field errors, errors that belong to no field). Errors that belong to a
    nested object as a whole are reported under that object's path.
    """
    fields: dict[str, list[str]] = {}
    general: list[str] = []

    def add(key: str, messages: list[str]) -> None:
        if not messages:
            return
        if key:
            fields.setdefault(key, []).extend(messages)
        else:
            general.extend(messages)

    def walk(node, current: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in NON_FIELD_KEYS:
                    walk(value, current)
                elif isinstance(key, int):
                    # A list's items: DRF >= 3.16 reports many=True errors as
                    # {index: errors}, only for the items that have errors.
                    walk(value, f"{current}[{key}]")
                else:
                    walk(value, f"{current}.{key}" if current else str(key))
        elif isinstance(node, list):
            if all(not isinstance(item, (dict, list)) for item in node):
                add(current, [str(item) for item in node])
            else:
                for index, item in enumerate(node):
                    if item in ({}, [], None):
                        continue
                    walk(item, f"{current}[{index}]")
        elif node is not None:
            add(current, [str(node)])

    walk(detail, path)
    return fields, general


def _from_validation_error(exc: exceptions.ValidationError) -> dict:
    fields, general = flatten_errors(exc.detail)
    message = " ".join(general) if general else _("Some fields are invalid.")
    return error_body("validation_error", message, fields)


def _code_for(exc: exceptions.APIException) -> str:
    codes = exc.get_codes()
    if isinstance(codes, str):
        return codes
    return exc.default_code


# Token errors carry technical text ("Given token not valid for any token type").
# Clients refresh on token_not_valid; people see this message.
FRIENDLY_MESSAGES = {
    "token_not_valid": gettext_lazy("Your session has expired. Please log in again."),
}


def _api_error(exc: exceptions.APIException) -> dict:
    detail = exc.detail
    if isinstance(detail, dict):
        # simplejwt: {"detail": "...", "code": "token_not_valid", "messages": [...]}
        code = str(detail.get("code") or exc.default_code)
        message = detail.get("detail") or exc.default_detail
    else:
        code, message = _code_for(exc), detail
    return error_body(code, FRIENDLY_MESSAGES.get(code, message))


def exception_handler(exc, context):
    if isinstance(exc, LedhaError):
        set_rollback()
        return Response(error_body(exc.code, exc.message, exc.fields), status=exc.status_code)

    if isinstance(exc, DjangoValidationError):
        exc = exceptions.ValidationError(as_serializer_error(exc))

    response = drf_exception_handler(exc, context)
    if response is None:
        # Unexpected error: let Django log it and answer through handler500.
        return None

    if isinstance(exc, exceptions.ValidationError):
        response.data = _from_validation_error(exc)
    elif isinstance(exc, (Http404, exceptions.NotFound)):
        response.data = error_body("not_found", _("Not found."))
    elif isinstance(exc, exceptions.APIException):
        response.data = _api_error(exc)
    else:
        # Django PermissionDenied, converted by DRF.
        response.data = error_body("permission_denied", response.data.get("detail", ""))
    return response


# --- Errors raised outside DRF views (unknown URLs, crashes) -------------------------


def handler404(request, exception=None):
    return JsonResponse(error_body("not_found", _("Not found.")), status=status.HTTP_404_NOT_FOUND)


def handler500(request):
    return JsonResponse(
        error_body("server_error", _("Something went wrong on our side. Please try again.")),
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )
