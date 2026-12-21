"""Throttles for login, registration and password reset (development plan 3.2.6).

Two keys per sensitive endpoint: the client IP (stops one machine trying many accounts)
and the account being tried (stops many machines trying one account). The IP comes from
DRF's ``get_ident``, which trusts ``X-Forwarded-For`` only as far as ``NUM_PROXIES`` says.
Rates are in ``REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]``.
"""

import hashlib

from django.core.exceptions import ValidationError
from rest_framework.throttling import SimpleRateThrottle

from apps.core.validators import normalize_email, normalize_phone


class IPThrottle(SimpleRateThrottle):
    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


def _canonical(identifier: str) -> str:
    identifier = identifier.strip()
    if "@" in identifier:
        return normalize_email(identifier)
    try:
        return normalize_phone(identifier)
    except ValidationError:
        return identifier.lower()


class AccountThrottle(SimpleRateThrottle):
    """Keyed on the email or phone in the request body (hashed, never stored raw)."""

    field = "identifier"

    def get_cache_key(self, request, view):
        data = request.data if isinstance(request.data, dict) else {}
        value = data.get(self.field)
        if not isinstance(value, str) or not value.strip():
            return None  # the serializer rejects it; the IP throttle still counts it
        digest = hashlib.sha256(_canonical(value).encode()).hexdigest()
        return self.cache_format % {"scope": self.scope, "ident": digest}


class LoginIPThrottle(IPThrottle):
    scope = "login"


class LoginAccountThrottle(AccountThrottle):
    scope = "login_account"


class RegisterThrottle(IPThrottle):
    scope = "register"


class PasswordResetIPThrottle(IPThrottle):
    scope = "password_reset"


class PasswordResetAccountThrottle(AccountThrottle):
    scope = "password_reset_account"
    field = "email"
