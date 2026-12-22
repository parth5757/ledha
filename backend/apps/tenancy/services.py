"""Businesses, memberships and invites (development plan 3.4.1).

- ``create_business`` sets up everything a new business needs in one transaction.
- People are never deleted. Removing someone deactivates their Membership; access ends
  on their next request, because every request checks the membership.
- A business always keeps at least one active owner.
- Invites carry a signed, expiring token. Only the person it was sent to (same email
  or mobile number) can accept it, and only once.
"""

from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core.dates import business_today
from apps.core.exceptions import BusinessRuleError, ConflictError, LedhaError
from apps.core.validators import (
    gstin_pan,
    gstin_state_code,
    normalize_email,
    normalize_gstin,
    normalize_pan,
    normalize_phone,
    validate_pincode,
    validate_state_code,
)
from apps.inventory.services import create_default_warehouse
from apps.numbering import services as numbering
from apps.numbering.models import DEFAULT_PREFIXES, DocType
from apps.reference.services import check_state_code

from . import setup
from .models import Business, Invite, InviteStatus, Membership, Role

# Fields the owner may set when creating or editing a business.
BUSINESS_FIELDS = (
    "name",
    "legal_name",
    "gstin",
    "pan",
    "state_code",
    "address",
    "city",
    "pincode",
    "phone",
    "email",
    "tax_inclusive_default",
    "allow_negative_stock",
    "composition_scheme",
)

INVITE_SALT = "ledha.tenancy.invite"


# --- Business details ----------------------------------------------------------------


def _clean_business(data: dict, *, current: Business | None = None) -> dict:
    """Normalise and cross-check the business fields. Raises field errors.

    ``data`` holds only the fields being set; ``current`` supplies the others.
    """
    data = {key: value for key, value in data.items() if key in BUSINESS_FIELDS}
    errors: dict[str, list[str]] = {}

    def clean(field, normalise):
        value = data.get(field)
        if isinstance(value, str):
            value = value.strip()
            data[field] = value
        if value:
            try:
                data[field] = normalise(value)
            except ValidationError as exc:
                errors[field] = exc.messages

    for name in ("name", "legal_name", "address", "city"):
        if isinstance(data.get(name), str):
            data[name] = data[name].strip()
    if "name" in data and not data["name"]:
        errors["name"] = [_("Enter the business name.")]
    clean("gstin", normalize_gstin)
    clean("pan", normalize_pan)
    clean("pincode", validate_pincode)
    clean("phone", normalize_phone)
    clean("email", normalize_email)
    if "state_code" in data or current is None:
        try:
            data["state_code"] = check_state_code(validate_state_code(data.get("state_code", "")))
        except ValidationError as exc:
            errors["state_code"] = exc.messages
    if errors:
        raise ValidationError(errors)

    def final(field, default=""):
        return data[field] if field in data else getattr(current, field, default)

    gstin, pan, state = final("gstin"), final("pan"), final("state_code")
    if gstin:
        if gstin_state_code(gstin) != state:
            errors["gstin"] = [
                _("This GSTIN belongs to state %(gstin_state)s, but the business is in %(state)s.")
                % {"gstin_state": gstin_state_code(gstin), "state": state}
            ]
        if not pan:
            data["pan"] = gstin_pan(gstin)  # a GSTIN contains the PAN
        elif pan != gstin_pan(gstin):
            errors["pan"] = [_("The PAN does not match the PAN inside the GSTIN.")]
    if final("composition_scheme", False) and not gstin:
        errors["composition_scheme"] = [_("Only GST-registered businesses use composition.")]
    if errors:
        raise ValidationError(errors)
    return data


def _invoice_prefix_error(exc: BusinessRuleError) -> ValidationError:
    return ValidationError({"invoice_prefix": [str(exc.message)]})


@transaction.atomic
def create_business(*, user, invoice_prefix: str | None = None, **fields) -> Business:
    """Create a business and everything it needs to start billing, all or nothing:

    the business, the user as owner, the current financial year, the default warehouse,
    a number series per document type, the chart of accounts and the default units.
    """
    data = _clean_business(fields)
    business = Business.objects.create(**data)
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=business,
        after=audit.snapshot(business),
    )

    membership = Membership.objects.create(
        business=business, user=user, role=Role.OWNER, created_by=user
    )
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=membership,
        after=audit.snapshot(membership),
    )

    year = numbering.financial_year_for(business, business_today())
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=year,
        after=audit.snapshot(year),
    )

    create_default_warehouse(business=business, user=user)

    prefixes = dict(DEFAULT_PREFIXES)
    if invoice_prefix is not None:
        prefixes[DocType.SALES_INVOICE] = invoice_prefix.strip().upper()
    for doc_type, prefix in prefixes.items():
        try:
            numbering.create_series(
                business=business,
                user=user,
                doc_type=doc_type,
                financial_year=year,
                prefix=prefix,
            )
        except BusinessRuleError as exc:
            raise _invoice_prefix_error(exc) from None

    setup.create_chart_of_accounts(business=business, user=user)
    setup.create_default_units(business=business, user=user)
    return business


@transaction.atomic
def update_business(business: Business, *, user, data: dict) -> Business:
    business = Business.objects.select_for_update().get(pk=business.pk)
    data = _clean_business(data, current=business)
    before = audit.snapshot(business)
    for name, value in data.items():
        setattr(business, name, value)
    business.save()
    audit.record(
        business=business,
        user=user,
        action=AuditAction.UPDATE,
        instance=business,
        before=before,
        after=audit.snapshot(business),
    )
    return business


def businesses_of(user):
    """Active businesses where ``user`` has an active membership."""
    return Business.objects.filter(
        is_active=True,
        pk__in=Membership.objects.filter(user=user, is_active=True).values("business_id"),
    )


# --- Memberships ------------------------------------------------------------------------


def _lock_memberships(business) -> None:
    """Lock the business's memberships, in a fixed order, so two owners changing each
    other at the same moment cannot both succeed and leave no owner."""
    list(Membership.objects.for_business(business).select_for_update().order_by("pk").values("pk"))


def _ensure_an_owner_remains(business) -> None:
    has_owner = (
        Membership.objects.for_business(business)
        .filter(role=Role.OWNER, is_active=True, user__is_active=True)
        .exists()
    )
    if not has_owner:
        raise BusinessRuleError(
            _("A business needs at least one active owner. Make someone else owner first."),
            code="last_owner",
        )


def _save_membership(membership: Membership, *, user, before: dict) -> Membership:
    membership.save()
    _ensure_an_owner_remains(membership.business)
    audit.record(
        business=membership.business,
        user=user,
        action=AuditAction.UPDATE,
        instance=membership,
        before=before,
        after=audit.snapshot(membership),
    )
    return membership


@transaction.atomic
def change_role(membership: Membership, *, user, role: str) -> Membership:
    _lock_memberships(membership.business)
    membership = Membership.objects.select_related("business").get(pk=membership.pk)
    if membership.user_id == user.pk:
        raise BusinessRuleError(
            _("You cannot change your own role. Ask another owner."), code="own_role"
        )
    before = audit.snapshot(membership)
    membership.role = role
    return _save_membership(membership, user=user, before=before)


@transaction.atomic
def deactivate_membership(membership: Membership, *, user) -> Membership:
    """Remove someone from the business. Their user and their history stay."""
    _lock_memberships(membership.business)
    membership = Membership.objects.select_related("business").get(pk=membership.pk)
    before = audit.snapshot(membership)
    membership.is_active = False
    return _save_membership(membership, user=user, before=before)


@transaction.atomic
def reactivate_membership(membership: Membership, *, user) -> Membership:
    _lock_memberships(membership.business)
    membership = Membership.objects.select_related("business").get(pk=membership.pk)
    before = audit.snapshot(membership)
    membership.is_active = True
    return _save_membership(membership, user=user, before=before)


# --- Invites ------------------------------------------------------------------------------


class InviteInvalid(LedhaError):
    default_code = "invite_invalid"
    default_message = _("This invite link is not valid. Ask for a new one.")


def invite_token(invite: Invite) -> str:
    """Signed and timestamped; changing any character makes it invalid."""
    return signing.dumps({"invite": str(invite.pk)}, salt=INVITE_SALT)


def invite_link(token: str) -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/join/{token}"


def display_status(invite: Invite) -> str:
    if invite.status == InviteStatus.PENDING and invite.expires_at <= timezone.now():
        return InviteStatus.EXPIRED
    return invite.status


def _clean_contact(email: str, phone: str) -> tuple[str, str]:
    email = normalize_email(email)
    try:
        phone = normalize_phone(phone) if phone and phone.strip() else ""
    except ValidationError as exc:
        raise ValidationError({"phone": exc.messages}) from None
    if not email and not phone:
        raise ValidationError({"email": [_("Give an email address or a mobile number.")]})
    return email, phone


def _contact_filter(email: str, phone: str) -> Q:
    query = Q(pk__in=[])
    if email:
        query |= Q(email__iexact=email)
    if phone:
        query |= Q(phone=phone)
    return query


@transaction.atomic
def create_invite(*, business, user, role: str, email: str = "", phone: str = "") -> Invite:
    """Invite someone. Earlier pending invites to the same person are revoked, so the
    newest link is the only one that works. Sets ``invite.token`` (shown only now)."""
    from .tasks import send_invite_email

    email, phone = _clean_contact(email, phone)
    already = Membership.objects.for_business(business).filter(
        is_active=True, user__in=User.objects.filter(_contact_filter(email, phone))
    )
    if already.exists():
        raise ConflictError(
            _("This person is already a member of the business."), code="already_member"
        )

    earlier = Invite.objects.for_business(business).filter(
        _contact_filter(email, phone), status=InviteStatus.PENDING
    )
    for old in earlier.select_for_update():
        _set_status(old, InviteStatus.REVOKED, user=user)

    invite = Invite.objects.create(
        business=business,
        created_by=user,
        email=email,
        phone=phone,
        role=role,
        expires_at=timezone.now() + timedelta(days=settings.INVITE_MAX_AGE_DAYS),
    )
    audit.record(
        business=business,
        user=user,
        action=AuditAction.CREATE,
        instance=invite,
        after=audit.snapshot(invite),
    )
    if email:
        # The worker makes its own token: no secret passes through the broker.
        invite_id = str(invite.pk)
        transaction.on_commit(lambda: send_invite_email.delay(invite_id))
    invite.token = invite_token(invite)
    return invite


def _set_status(invite: Invite, status: str, *, user, **fields) -> Invite:
    before = audit.snapshot(invite)
    invite.status = status
    for name, value in fields.items():
        setattr(invite, name, value)
    invite.save()
    audit.record(
        business=invite.business,
        user=user,
        action=AuditAction.UPDATE,
        instance=invite,
        before=before,
        after=audit.snapshot(invite),
    )
    return invite


@transaction.atomic
def revoke_invite(invite: Invite, *, user) -> Invite:
    invite = Invite.objects.select_for_update().select_related("business").get(pk=invite.pk)
    if invite.status != InviteStatus.PENDING:
        raise BusinessRuleError(
            _("Only pending invites can be revoked."), code="invite_not_pending"
        )
    return _set_status(invite, InviteStatus.REVOKED, user=user)


def _invite_from_token(token: str, *, lock: bool = False) -> Invite:
    """The usable invite behind ``token``, or InviteInvalid with a reason."""
    try:
        payload = signing.loads(
            token,
            salt=INVITE_SALT,
            max_age=timedelta(days=settings.INVITE_MAX_AGE_DAYS),
        )
    except signing.SignatureExpired:
        raise InviteInvalid(
            _("This invite has expired. Ask for a new one."), code="invite_expired"
        ) from None
    except signing.BadSignature:
        raise InviteInvalid() from None

    queryset = Invite.objects.select_related("business", "created_by")
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    invite = queryset.filter(pk=payload.get("invite")).first()
    if invite is None or not invite.business.is_active:
        raise InviteInvalid()
    status = display_status(invite)
    if status == InviteStatus.EXPIRED:
        raise InviteInvalid(_("This invite has expired. Ask for a new one."), code="invite_expired")
    if status == InviteStatus.REVOKED:
        raise InviteInvalid(_("This invite was cancelled."), code="invite_revoked")
    if status == InviteStatus.ACCEPTED:
        raise InviteInvalid(_("This invite has already been used."), code="invite_used")
    return invite


def preview_invite(token: str) -> Invite:
    """What the invite is for, so the app can show it before login or accept."""
    return _invite_from_token(token)


def _is_for(invite: Invite, user) -> bool:
    return bool(
        (invite.email and user.email and invite.email.lower() == user.email.lower())
        or (invite.phone and user.phone and invite.phone == user.phone)
    )


@transaction.atomic
def accept_invite(*, user, token: str) -> Membership:
    invite = _invite_from_token(token, lock=True)
    if not _is_for(invite, user):
        raise BusinessRuleError(
            _(
                "This invite was sent to someone else. Log in with the email or mobile "
                "number it was sent to."
            ),
            code="invite_wrong_account",
        )
    business = invite.business
    membership = (
        Membership.objects.for_business(business).select_for_update().filter(user=user).first()
    )
    if membership is not None and membership.is_active:
        raise ConflictError(_("You are already a member of this business."), code="already_member")

    if membership is None:
        membership = Membership.objects.create(
            business=business, user=user, role=invite.role, created_by=invite.created_by
        )
        audit.record(
            business=business,
            user=user,
            action=AuditAction.CREATE,
            instance=membership,
            after=audit.snapshot(membership),
        )
    else:  # someone removed earlier comes back, with the invited role
        before = audit.snapshot(membership)
        membership.is_active = True
        membership.role = invite.role
        membership.save()
        audit.record(
            business=business,
            user=user,
            action=AuditAction.UPDATE,
            instance=membership,
            before=before,
            after=audit.snapshot(membership),
        )

    _set_status(
        invite, InviteStatus.ACCEPTED, user=user, accepted_by=user, accepted_at=timezone.now()
    )
    return membership
