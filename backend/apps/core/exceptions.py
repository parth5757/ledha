"""Exceptions raised by services and views.

Every one of them is rendered in the standard error format (development plan 3.2.5):

    {"error": {"code": "...", "message": "...", "fields": {...}}}
"""

from django.utils.translation import gettext_lazy as _
from rest_framework import status


class LedhaError(Exception):
    """Base for errors that carry a machine-readable code and an HTTP status."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "error"
    default_message = _("The request could not be completed.")

    def __init__(self, message=None, *, code=None, fields=None, status_code=None):
        self.message = message if message is not None else self.default_message
        self.code = code or self.default_code
        self.fields = fields or {}
        if status_code is not None:
            self.status_code = status_code
        super().__init__(str(self.message))


class BusinessRuleError(LedhaError):
    """A request that is well-formed but breaks a business rule (e.g. insufficient stock)."""

    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "business_rule_violation"


class ConflictError(LedhaError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"
    default_message = _("The request conflicts with the current state of the resource.")


class BusinessRequired(LedhaError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "business_required"
    default_message = _("Send the X-Business-ID header with a valid business id.")


class BusinessForbidden(LedhaError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "business_forbidden"
    default_message = _("You do not have access to this business.")
