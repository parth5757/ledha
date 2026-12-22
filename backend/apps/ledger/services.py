"""Posting engine (development plan R4, 3.3 Money).

``post_journal`` is the only way money gets into the books. Every module (sales,
purchases, payments, stock adjustments) builds a list of ``Line`` objects and calls it
inside its own transaction. Posted entries are never edited or deleted; mistakes are
corrected with ``reverse_journal`` (or a credit/debit note in the owning module).

Amounts must be ``Decimal`` (or int/str), at most 2 decimal places, and are never
rounded here: rounding is the caller's job (e.g. an explicit Round Off line), so a
silent rounding can never hide a calculation error.
"""

from dataclasses import dataclass
from datetime import date as Date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils.translation import gettext as _

from apps.audit import services as audit
from apps.audit.models import AuditAction
from apps.core.dates import business_today
from apps.core.exceptions import BusinessRuleError, ConflictError
from apps.core.fields import MONEY_DECIMAL_PLACES, MONEY_MAX_DIGITS
from apps.core.services import duplicates_as_conflict
from apps.numbering.services import FinancialYearClosed, financial_year_for

from .chart import SYSTEM_ACCOUNTS
from .models import Account, JournalEntry, JournalLine

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
MAX_AMOUNT = Decimal(10) ** (MONEY_MAX_DIGITS - MONEY_DECIMAL_PLACES)


@dataclass(frozen=True)
class Line:
    """One journal line. ``party`` tags it with a customer or vendor; a line on a
    party's own ledger account gets that party automatically."""

    account: Account
    debit: Decimal | int | str = ZERO
    credit: Decimal | int | str = ZERO
    party: object = None  # parties.Party


class InvalidJournalLine(BusinessRuleError):
    default_code = "invalid_journal_line"


class UnbalancedEntry(BusinessRuleError):
    default_code = "unbalanced_entry"


# --- Chart of accounts ---------------------------------------------------------------------


@transaction.atomic
def ensure_system_accounts(*, business, user) -> list[Account]:
    """Create the system accounts a business does not have yet. Safe to call again."""
    existing = set(
        Account.objects.for_business(business)
        .exclude(system_key="")
        .values_list("system_key", flat=True)
    )
    created = []
    for spec in SYSTEM_ACCOUNTS:
        if spec.key in existing:
            continue
        account = Account.objects.create(
            business=business,
            created_by=user if getattr(user, "is_authenticated", False) else None,
            code=spec.code,
            name=spec.name,
            type=spec.type,
            is_system=True,
            system_key=spec.key,
        )
        audit.record(
            business=business,
            user=user,
            action=AuditAction.CREATE,
            instance=account,
            after=audit.snapshot(account),
        )
        created.append(account)
    return created


def system_account(business, key: str) -> Account:
    """A system account by key, e.g. ``system_account(business, "output_cgst")``."""
    return Account.objects.for_business(business).get(system_key=key)


# --- Validation -----------------------------------------------------------------------------


def _amount(value, field: str) -> Decimal:
    if isinstance(value, float):
        # Rule R2. A float here is a bug in the caller, not something a user can fix.
        raise TypeError(f"{field}: money must be Decimal, int or str, never float")
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise InvalidJournalLine(
            _("Amounts must be numbers."), fields={field: [_("Not a number.")]}
        ) from None
    problem = None
    if not amount.is_finite():
        problem = _("Not a number.")
    elif amount < 0:
        problem = _("Amounts cannot be negative.")
    elif amount.as_tuple().exponent < -MONEY_DECIMAL_PLACES:
        problem = _("At most 2 decimal places (paise). Round before posting.")
    elif amount >= MAX_AMOUNT:
        problem = _("Amount is too large.")
    if problem:
        raise InvalidJournalLine(problem, fields={field: [problem]})
    return amount.quantize(CENT)


def _clean_lines(lines, *, business, allow_inactive: bool) -> list[tuple]:
    """Returns (account, debit, credit, party id) per line."""
    from apps.parties.models import Party

    lines = list(lines)
    if len(lines) < 2:
        raise InvalidJournalLine(_("A journal entry needs at least two lines."))

    account_ids = {line.account.pk for line in lines}
    accounts = Account.objects.for_business(business).filter(pk__in=account_ids)
    if not allow_inactive:
        accounts = accounts.filter(is_active=True)
    known = {account.pk: account for account in accounts}
    party_ids = {line.party.pk for line in lines if line.party is not None}
    parties = set(
        Party.objects.for_business(business).filter(pk__in=party_ids).values_list("pk", flat=True)
    )
    account_party = dict(
        Party.objects.for_business(business)
        .filter(ledger_account_id__in=account_ids)
        .values_list("ledger_account_id", "pk")
    )

    cleaned = []
    for index, line in enumerate(lines):
        debit = _amount(line.debit, f"lines[{index}].debit")
        credit = _amount(line.credit, f"lines[{index}].credit")
        if (debit > 0) == (credit > 0):
            message = _("Each line needs either a debit or a credit, not both and not neither.")
            raise InvalidJournalLine(message, fields={f"lines[{index}]": [message]})
        account = known.get(line.account.pk)
        if account is None:
            # Another business's account looks the same as an unknown one.
            message = _("This account does not exist or is inactive.")
            raise InvalidJournalLine(message, fields={f"lines[{index}].account": [message]})
        party_id = line.party.pk if line.party is not None else account_party.get(account.pk)
        if line.party is not None and party_id not in parties:
            message = _("This party does not exist.")
            raise InvalidJournalLine(message, fields={f"lines[{index}].party": [message]})
        if account.pk in account_party and party_id != account_party[account.pk]:
            message = _("A party's own account can only carry that party.")
            raise InvalidJournalLine(message, fields={f"lines[{index}].party": [message]})
        cleaned.append((account, debit, credit, party_id))

    total_debit = sum((line[1] for line in cleaned), ZERO)
    total_credit = sum((line[2] for line in cleaned), ZERO)
    if total_debit != total_credit:
        raise UnbalancedEntry(
            _("Debits (%(debit)s) and credits (%(credit)s) must be equal.")
            % {"debit": total_debit, "credit": total_credit}
        )
    return cleaned


# --- Posting ----------------------------------------------------------------------------------


def _line_snapshot(line: JournalLine) -> dict:
    snapshot = {
        "account": str(line.account_id),
        "debit": str(line.debit),
        "credit": str(line.credit),
    }
    if line.party_id:
        snapshot["party"] = str(line.party_id)
    return snapshot


def _post(
    *,
    business,
    user,
    date: Date,
    narration: str,
    lines,
    source_type: str,
    source_id,
    reverses: JournalEntry | None = None,
) -> JournalEntry:
    if not source_type:
        raise ValueError("post_journal needs a source_type, e.g. 'sales.SalesInvoice'.")
    cleaned = _clean_lines(lines, business=business, allow_inactive=reverses is not None)

    year = financial_year_for(business, date)
    if year.is_closed:
        raise FinancialYearClosed(_("The financial year %(year)s is closed.") % {"year": str(year)})

    entry = JournalEntry.objects.create(
        business=business,
        created_by=user if getattr(user, "is_authenticated", False) else None,
        date=date,
        narration=narration,
        source_type=source_type,
        source_id=source_id,
        financial_year=year,
        is_reversal=reverses is not None,
        reverses=reverses,
    )
    created = JournalLine.objects.bulk_create(
        [
            JournalLine(
                business=business,
                entry=entry,
                account=account,
                party_id=party_id,
                date=date,
                debit=debit,
                credit=credit,
            )
            for account, debit, credit, party_id in cleaned
        ]
    )
    audit.record(
        business=business,
        user=user,
        action=AuditAction.POST,
        instance=entry,
        after={**audit.snapshot(entry), "lines": [_line_snapshot(line) for line in created]},
    )
    return entry


@transaction.atomic
def post_journal(
    *,
    business,
    user,
    date: Date,
    lines,
    source_type: str,
    source_id=None,
    narration: str = "",
) -> JournalEntry:
    """Post one balanced entry. Raises (and writes nothing) if anything is wrong:
    fewer than two lines, a line with both or neither side, negative or sub-paisa
    amounts, an unknown or inactive account, debits ≠ credits, or a closed year."""
    return _post(
        business=business,
        user=user,
        date=date,
        narration=narration,
        lines=lines,
        source_type=source_type,
        source_id=source_id,
    )


@transaction.atomic
def reverse_journal(
    entry: JournalEntry, *, user, date: Date | None = None, narration: str | None = None
) -> JournalEntry:
    """Cancel an entry's effect with a mirror entry (debits and credits swapped).

    The original stays untouched. An entry can be reversed once; a reversal itself
    cannot be reversed (post the correct entry again instead). Works even if an
    account has since been deactivated.
    """
    entry = JournalEntry.objects.select_for_update().select_related("business").get(pk=entry.pk)
    if entry.is_reversal:
        raise BusinessRuleError(
            _("A reversal cannot be reversed. Post the correct entry instead."),
            code="cannot_reverse_reversal",
        )
    if JournalEntry.objects.filter(reverses=entry).exists():
        raise ConflictError(_("This entry has already been reversed."), code="already_reversed")

    date = date or max(business_today(), entry.date)
    if date < entry.date:
        raise BusinessRuleError(
            _("A reversal cannot be dated before the entry it reverses."),
            code="reversal_before_entry",
        )
    lines = [
        Line(account=line.account, debit=line.credit, credit=line.debit, party=line.party)
        for line in entry.lines.select_related("account", "party")
    ]
    with duplicates_as_conflict():  # a parallel reversal loses on the unique link
        return _post(
            business=entry.business,
            user=user,
            date=date,
            narration=narration or _("Reversal of: %(narration)s") % {"narration": entry.narration},
            lines=lines,
            source_type=entry.source_type,
            source_id=entry.source_id,
            reverses=entry,
        )
