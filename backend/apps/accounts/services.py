"""Accounts: registration, login tokens, profile and passwords (development plan 3.4.1).

Rules:
- A user needs an email or a mobile number (or both). Both are unique.
- Changing or resetting a password logs the user out on every device: all their
  refresh tokens are blacklisted. Access tokens are short-lived (15 minutes) and run out
  on their own.
- Password reset works by email only. Users with only a phone number cannot reset
  their password until SMS OTP exists.
- Every write is audited without a business (these events belong to the user).
"""

from django.contrib.auth import authenticate as django_authenticate
from django.contrib.auth.models import update_last_login
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode
from django.utils.translation import gettext as _
from rest_framework import exceptions
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core.exceptions import LedhaError
from apps.core.validators import normalize_email, normalize_phone

from .models import User

PROFILE_FIELDS = ("full_name", "email", "phone", "language")


class InvalidCredentials(exceptions.AuthenticationFailed):
    default_detail = _("The email/mobile number or password is wrong.")
    default_code = "invalid_credentials"


class ResetLinkInvalid(LedhaError):
    default_code = "reset_link_invalid"
    default_message = _("This password reset link is invalid or has expired. Ask for a new one.")


# --- Tokens --------------------------------------------------------------------------


def issue_tokens(user: User) -> dict[str, str]:
    """A new refresh token (recorded as outstanding) and its access token."""
    refresh = RefreshToken.for_user(user)
    return {"access": str(refresh.access_token), "refresh": str(refresh)}


def login(*, request, identifier: str, password: str) -> tuple[User, dict[str, str]]:
    user = django_authenticate(request, identifier=identifier, password=password)
    if user is None:
        raise InvalidCredentials()
    update_last_login(None, user)
    return user, issue_tokens(user)


def _parse_refresh(raw: str) -> RefreshToken:
    """Checks signature, expiry and the blacklist."""
    try:
        return RefreshToken(raw)
    except TokenError as exc:
        raise InvalidToken(str(exc)) from None


@transaction.atomic
def rotate_refresh_token(raw: str) -> dict[str, str]:
    """Swap a refresh token for a new pair. The old one is blacklisted, so it works once.

    The outstanding-token row is locked, so two parallel refreshes with the same token
    cannot both succeed.
    """
    token = _parse_refresh(raw)
    outstanding = OutstandingToken.objects.select_for_update().filter(jti=token["jti"]).first()
    if outstanding is None or BlacklistedToken.objects.filter(token=outstanding).exists():
        raise InvalidToken(_("Token is blacklisted"))
    user = User.objects.filter(pk=token.payload.get("user_id"), is_active=True).first()
    if user is None:
        raise exceptions.AuthenticationFailed(
            _("No active account found for the given token."), code="no_active_account"
        )
    BlacklistedToken.objects.create(token=outstanding)
    return issue_tokens(user)


def logout(raw: str) -> None:
    """Blacklist one refresh token (this device)."""
    _parse_refresh(raw).blacklist()


def logout_everywhere(user: User) -> int:
    """Blacklist every refresh token of ``user`` that has not expired yet."""
    tokens = OutstandingToken.objects.filter(
        user=user, expires_at__gt=timezone.now(), blacklistedtoken__isnull=True
    )
    created = BlacklistedToken.objects.bulk_create(
        [BlacklistedToken(token=token) for token in tokens], ignore_conflicts=True
    )
    return len(created)


# --- Registration and profile ----------------------------------------------------------


def _clean_contact(data: dict, *, user: User | None = None) -> dict:
    """Normalise email/phone, check that one is present and that neither is taken."""
    data = dict(data)
    if "email" in data:
        data["email"] = normalize_email(data["email"])
    if "phone" in data:
        try:
            data["phone"] = normalize_phone(data["phone"]) if data["phone"] else ""
        except ValidationError as exc:
            raise ValidationError({"phone": exc.messages}) from None

    email = data.get("email", user.email if user else "")
    phone = data.get("phone", user.phone if user else "")
    if not email and not phone:
        raise ValidationError(
            {"email": [_("Give an email address or a mobile number.")]}, code="contact_required"
        )

    others = User.objects.exclude(pk=user.pk) if user else User.objects.all()
    errors = {}
    if data.get("email") and others.filter(email__iexact=data["email"]).exists():
        errors["email"] = [_("Another account already uses this email address.")]
    if data.get("phone") and others.filter(phone=data["phone"]).exists():
        errors["phone"] = [_("Another account already uses this mobile number.")]
    if errors:
        raise ValidationError(errors, code="duplicate")
    return data


def _check_password(password: str, user: User, field: str) -> None:
    try:
        validate_password(password, user=user)
    except ValidationError as exc:
        raise ValidationError({field: exc.messages}) from None


@transaction.atomic
def register_user(
    *, full_name: str, password: str, email: str = "", phone: str = "", language: str = "en"
) -> User:
    data = _clean_contact({"email": email, "phone": phone})
    user = User(full_name=full_name.strip(), language=language, **data)
    user.username = user.id.hex  # internal; people log in with email or phone
    _check_password(password, user, "password")
    user.set_password(password)
    user.save()
    audit.record(
        business=None,
        user=user,
        action=AuditAction.CREATE,
        instance=user,
        after=audit.snapshot(user),
    )
    return user


@transaction.atomic
def update_profile(user: User, *, data: dict) -> User:
    user = User.objects.select_for_update().get(pk=user.pk)
    data = _clean_contact({k: v for k, v in data.items() if k in PROFILE_FIELDS}, user=user)
    before = audit.snapshot(user)
    for name, value in data.items():
        setattr(user, name, value.strip() if isinstance(value, str) else value)
    user.save()
    audit.record(
        business=None,
        user=user,
        action=AuditAction.UPDATE,
        instance=user,
        before=before,
        after=audit.snapshot(user),
    )
    return user


# --- Passwords ---------------------------------------------------------------------------


@transaction.atomic
def change_password(user: User, *, current_password: str, new_password: str) -> dict[str, str]:
    """Change the password, log out every device and return new tokens for this one."""
    user = User.objects.select_for_update().get(pk=user.pk)
    if not user.check_password(current_password):
        raise ValidationError({"current_password": [_("The current password is wrong.")]})
    _check_password(new_password, user, "new_password")
    user.set_password(new_password)
    user.save(update_fields=["password"])
    logout_everywhere(user)
    audit.record(business=None, user=user, action=AuditAction.PASSWORD_CHANGE, instance=user)
    return issue_tokens(user)


def request_password_reset(*, email: str) -> None:
    """Email a reset link if an active account with a usable password has this email.

    Says nothing either way, so the endpoint cannot be used to find out who has an
    account. The link is built in the worker, so no secret passes through the broker.
    """
    from .tasks import send_password_reset_email

    user = User.objects.filter(email__iexact=normalize_email(email), is_active=True).first()
    if user is None or not user.has_usable_password():
        return
    user_id = str(user.pk)
    transaction.on_commit(lambda: send_password_reset_email.delay(user_id))


def _user_from_uid(uid: str) -> User | None:
    try:
        pk = force_str(urlsafe_base64_decode(uid))
        return User.objects.select_for_update().filter(pk=pk, is_active=True).first()
    except (ValueError, TypeError, ValidationError, UnicodeDecodeError):
        return None


@transaction.atomic
def confirm_password_reset(*, uid: str, token: str, new_password: str) -> User:
    """Set a new password from a reset link. The link stops working once it is used."""
    user = _user_from_uid(uid)
    if user is None or not default_token_generator.check_token(user, token):
        raise ResetLinkInvalid()
    _check_password(new_password, user, "new_password")
    user.set_password(new_password)
    user.save(update_fields=["password"])
    logout_everywhere(user)
    audit.record(business=None, user=user, action=AuditAction.PASSWORD_RESET, instance=user)
    return user
