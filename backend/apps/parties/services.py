"""Parties: customers and vendors with their own ledger accounts (3.3 Parties, R4).

- Creating a party creates its ledger account (asset for customers and "both",
  liability for vendors) and posts the opening balance, all in one transaction.
- The opening balance is dated the first day of the business's first financial year:
  receivable = Dr party / Cr Opening Balance Equity, payable = the reverse.
- Changing the opening balance (or its type) reverses the old entry and posts a new
  one; posted entries are never edited.
- Renaming a party renames its account; changing its type moves the account between
  assets and liabilities.
- Deactivating a party deactivates its account too, so nothing new can be posted to it.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import ProtectedError, RestrictedError
from django.utils.translation import gettext as _

from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core.exceptions import ConflictError
from apps.core.services import FieldErrors, _user_or_none, duplicates_as_conflict
from apps.core.validators import (
    gstin_pan,
    gstin_state_code,
    normalize_email,
    normalize_gstin,
    normalize_pan,
    normalize_phone,
    validate_state_code,
)
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountType
from apps.reference.services import check_state_code
from apps.tenancy.models import FinancialYear

from .models import BalanceType, Party, PartyType

FIELDS = (
    "type",
    "name",
    "gstin",
    "pan",
    "state_code",
    "phone",
    "email",
    "billing_address",
    "shipping_address",
    "opening_balance",
    "opening_balance_type",
    "credit_limit",
)
OPENING_SOURCE = "parties.opening_balance"


def account_type_for(party_type: str) -> str:
    return AccountType.LIABILITY if party_type == PartyType.VENDOR else AccountType.ASSET


def default_balance_type(party_type: str) -> str:
    return BalanceType.PAYABLE if party_type == PartyType.VENDOR else BalanceType.RECEIVABLE


# --- Validation ----------------------------------------------------------------------


def clean_party(data: dict, *, business, current: Party | None = None) -> dict:
    data = {key: value for key, value in data.items() if key in FIELDS}
    for key, value in data.items():
        if isinstance(value, str):
            data[key] = value.strip()
    errors = FieldErrors()

    def final(name, default=""):
        return data[name] if name in data else getattr(current, name, default)

    if "name" in data and not data["name"]:
        errors.add("name", _("Enter the party name."))
    for name, normalise in (
        ("gstin", normalize_gstin),
        ("pan", normalize_pan),
        ("phone", normalize_phone),
        ("email", normalize_email),
    ):
        if data.get(name):
            cleaned = errors.check(name, normalise, data[name])
            data[name] = cleaned if cleaned is not None else data[name]

    gstin = final("gstin")
    if current is None and not data.get("state_code"):
        # Unregistered parties default to the business's state; a GSTIN names its own.
        data["state_code"] = gstin_state_code(gstin) if gstin else business.state_code
    if "state_code" in data:
        errors.check(
            "state_code",
            lambda code: check_state_code(validate_state_code(code), allow_foreign=True),
            data["state_code"],
        )
    if gstin and "gstin" not in errors.errors:
        state = final("state_code")
        if gstin_state_code(gstin) != state:
            errors.add(
                "gstin",
                _("This GSTIN belongs to state %(gstin_state)s, but the party is in %(state)s.")
                % {"gstin_state": gstin_state_code(gstin), "state": state},
            )
        pan = final("pan")
        if not pan:
            data["pan"] = gstin_pan(gstin)
        elif pan != gstin_pan(gstin):
            errors.add("pan", _("The PAN does not match the PAN inside the GSTIN."))
        others = Party.objects.for_business(business).filter(gstin=gstin)
        if current is not None:
            others = others.exclude(pk=current.pk)
        if "gstin" in data and others.exists():
            errors.add("gstin", _("Another party already has this GSTIN."))

    if current is None and not data.get("opening_balance_type"):
        data["opening_balance_type"] = default_balance_type(data.get("type", ""))
    errors.raise_if_any()
    return data


# --- Opening balance -----------------------------------------------------------------


def opening_date(business):
    first = FinancialYear.objects.for_business(business).order_by("start_date").first()
    if first is None:  # every business has one from create_business
        raise ValueError("The business has no financial year.")
    return first.start_date


def _post_opening(party: Party, *, user):
    amount = party.opening_balance
    if not amount:
        return None
    equity = ledger.system_account(party.business, "opening_balance_equity")
    own = party.ledger_account
    if party.opening_balance_type == BalanceType.RECEIVABLE:
        lines = [ledger.Line(own, debit=amount), ledger.Line(equity, credit=amount)]
    else:
        lines = [ledger.Line(equity, debit=amount), ledger.Line(own, credit=amount)]
    return ledger.post_journal(
        business=party.business,
        user=user,
        date=opening_date(party.business),
        lines=lines,
        source_type=OPENING_SOURCE,
        source_id=party.pk,
        narration=_("Opening balance: %(name)s") % {"name": party.name},
    )


def _replace_opening(party: Party, *, user) -> None:
    if party.opening_entry is not None:
        old = party.opening_entry
        ledger.reverse_journal(old, user=user, date=old.date)
    party.opening_entry = _post_opening(party, user=user)


# --- Create, update, (de)activate, delete ---------------------------------------------


def _audit(action, instance, *, user, before=None):
    audit.record(
        business=instance.business,
        user=user,
        action=action,
        instance=instance,
        before=before,
        after=audit.snapshot(instance),
    )


@transaction.atomic
def create_party(*, business, user, data: dict) -> Party:
    data = clean_party(data, business=business)
    party = Party(business=business, created_by=_user_or_none(user), **data)
    account = Account.objects.create(
        business=business,
        created_by=_user_or_none(user),
        code=f"P-{party.pk.hex[:8].upper()}",
        name=party.name,
        type=account_type_for(party.type),
    )
    _audit(AuditAction.CREATE, account, user=user)
    party.ledger_account = account
    with duplicates_as_conflict():
        party.save()
    party.opening_entry = _post_opening(party, user=user)
    if party.opening_entry is not None:
        party.save(update_fields=["opening_entry"])
    _audit(AuditAction.CREATE, party, user=user)
    return party


def _sync_account(party: Party, *, user, **changes) -> None:
    account = Account.objects.select_for_update().get(pk=party.ledger_account_id)
    changes = {key: value for key, value in changes.items() if getattr(account, key) != value}
    if not changes:
        return
    before = audit.snapshot(account)
    for key, value in changes.items():
        setattr(account, key, value)
    account.save(update_fields=[*changes, "updated_at"])
    _audit(AuditAction.UPDATE, account, user=user, before=before)


@transaction.atomic
def update_party(party: Party, *, user, data: dict) -> Party:
    party = Party.objects.select_for_update().select_related("business").get(pk=party.pk)
    data = clean_party(data, business=party.business, current=party)
    before = audit.snapshot(party)
    opening_before = (party.opening_balance, party.opening_balance_type)
    for key, value in data.items():
        setattr(party, key, value)
    _sync_account(party, user=user, name=party.name, type=account_type_for(party.type))
    if (party.opening_balance, party.opening_balance_type) != opening_before:
        _replace_opening(party, user=user)
    with duplicates_as_conflict():
        party.save()
    _audit(AuditAction.UPDATE, party, user=user, before=before)
    return party


@transaction.atomic
def set_party_active(party: Party, *, user, active: bool) -> Party:
    party = Party.objects.select_for_update().get(pk=party.pk)
    _sync_account(party, user=user, is_active=active)
    if party.is_active != active:
        before = audit.snapshot(party)
        party.is_active = active
        party.save(update_fields=["is_active", "updated_at"])
        _audit(AuditAction.UPDATE, party, user=user, before=before)
    return party


@transaction.atomic
def delete_party(party: Party, *, user) -> None:
    """Only a party nothing was ever posted for (no opening balance, no documents)."""
    party = Party.objects.select_for_update().get(pk=party.pk)
    account = party.ledger_account
    snapshots = [(party, audit.snapshot(party)), (account, audit.snapshot(account))]
    in_use = ConflictError(
        _("This party has entries in the books, so it cannot be deleted. Deactivate it."),
        code="in_use",
    )
    if party.opening_entry_id is not None:
        raise in_use
    try:
        with transaction.atomic():
            party.delete()
            account.delete()
    except (ProtectedError, RestrictedError):
        raise in_use from None
    for instance, before in snapshots:
        audit.record(
            business=account.business,
            user=user,
            action=AuditAction.DELETE,
            model=audit.model_label(instance),
            object_id=before["id"],
            before=before,
        )


def balance_of(party: Party) -> Decimal:
    """Debit minus credit on the party's account: positive means they owe us."""
    from django.db.models import Sum

    totals = party.ledger_account.lines.aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return (totals["debit"] or Decimal(0)) - (totals["credit"] or Decimal(0))
