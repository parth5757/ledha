"""Parties and their ledger accounts (development plan 3.3 Parties, R4)."""

from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from apps.audit.models import AuditAction, AuditLog
from apps.core.exceptions import ConflictError
from apps.ledger import services as ledger
from apps.ledger.integrity import check_ledger
from apps.ledger.models import Account, AccountType, JournalEntry, JournalLine
from apps.parties import services
from apps.parties.models import BalanceType, Party, PartyType
from apps.tenancy.services import create_business
from tests.conftest import run_commit_checks
from tests.factories import make_gstin, make_party, make_user

pytestmark = pytest.mark.django_db

FY_START = date(2026, 4, 1)


@pytest.fixture
def user():
    return make_user()


@pytest.fixture
def shop(user):
    from freezegun import freeze_time

    with freeze_time("2026-12-22 06:00:00"):  # first financial year: 2026-27
        return create_business(user=user, name="Shree Ganesh Kirana", state_code="24")


def create(shop, user, **data):
    data.setdefault("name", "Ramesh Traders")
    data.setdefault("type", PartyType.CUSTOMER)
    return services.create_party(business=shop, user=user, data=data)


def lines_of(entry):
    return sorted(
        (line.account.name, line.debit, line.credit, line.party_id)
        for line in entry.lines.select_related("account")
    )


# --- Ledger account ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("party_type", "account_type", "balance_type"),
    [
        (PartyType.CUSTOMER, AccountType.ASSET, BalanceType.RECEIVABLE),
        (PartyType.BOTH, AccountType.ASSET, BalanceType.RECEIVABLE),
        (PartyType.VENDOR, AccountType.LIABILITY, BalanceType.PAYABLE),
    ],
)
def test_party_gets_its_own_account(shop, user, party_type, account_type, balance_type):
    party = create(shop, user, type=party_type)
    account = party.ledger_account
    assert (account.name, account.type, account.business) == ("Ramesh Traders", account_type, shop)
    assert account.code.startswith("P-") and not account.is_system and account.is_active
    assert party.opening_balance_type == balance_type
    assert party.opening_entry is None
    logged = set(AuditLog.objects.filter(user=user).values_list("model", "action"))
    assert {("parties.Party", AuditAction.CREATE), ("ledger.Account", AuditAction.CREATE)} <= logged


def test_rename_and_type_change_follow_to_the_account(shop, user):
    party = create(shop, user)
    services.update_party(party, user=user, data={"name": "Ramesh & Sons", "type": "vendor"})
    account = Account.objects.get(pk=party.ledger_account_id)
    assert (account.name, account.type) == ("Ramesh & Sons", AccountType.LIABILITY)
    assert AuditLog.objects.filter(
        model="ledger.Account", action=AuditAction.UPDATE, object_id=str(account.pk)
    ).exists()


# --- Opening balance -----------------------------------------------------------------


def test_receivable_opening_balance(shop, user):
    party = create(shop, user, opening_balance=Decimal("1500.00"))
    entry = party.opening_entry
    assert entry.date == FY_START
    assert (entry.source_type, entry.source_id) == ("parties.opening_balance", party.pk)
    assert lines_of(entry) == [
        ("Opening Balance Equity", Decimal("0.00"), Decimal("1500.00"), None),
        ("Ramesh Traders", Decimal("1500.00"), Decimal("0.00"), party.pk),
    ]
    assert services.balance_of(party) == Decimal("1500.00")


def test_payable_opening_balance(shop, user):
    party = create(shop, user, type=PartyType.VENDOR, opening_balance=Decimal("800"))
    assert lines_of(party.opening_entry) == [
        ("Opening Balance Equity", Decimal("800.00"), Decimal("0.00"), None),
        ("Ramesh Traders", Decimal("0.00"), Decimal("800.00"), party.pk),
    ]
    assert services.balance_of(party) == Decimal("-800.00")


def test_customer_with_an_advance(shop, user):
    party = create(shop, user, opening_balance=Decimal("200"), opening_balance_type="payable")
    assert services.balance_of(party) == Decimal("-200.00")


def test_changing_the_opening_balance_reverses_and_reposts(shop, user):
    party = create(shop, user, opening_balance=Decimal("1500"))
    first = party.opening_entry
    party = services.update_party(party, user=user, data={"opening_balance": Decimal("1200")})

    assert hasattr(first, "reversed_by")
    first.refresh_from_db()
    reversal = JournalEntry.objects.get(reverses=first)
    assert reversal.date == FY_START  # the books at the start of the year are corrected
    assert party.opening_entry not in (None, first)
    assert services.balance_of(party) == Decimal("1200.00")
    run_commit_checks()
    assert check_ledger(shop) == []


def test_opening_balance_to_zero_and_back(shop, user):
    party = create(shop, user, opening_balance=Decimal("100"))
    party = services.update_party(party, user=user, data={"opening_balance": Decimal("0")})
    assert party.opening_entry is None and services.balance_of(party) == 0
    party = services.update_party(party, user=user, data={"opening_balance_type": "payable"})
    assert party.opening_entry is None  # nothing to post
    party = services.update_party(party, user=user, data={"opening_balance": Decimal("50")})
    assert services.balance_of(party) == Decimal("-50.00")
    assert JournalEntry.objects.filter(business=shop).count() == 3  # post, reverse, post


def test_other_edits_do_not_touch_the_books(shop, user):
    party = create(shop, user, opening_balance=Decimal("100"))
    services.update_party(party, user=user, data={"phone": "98250 12345", "name": "New"})
    assert JournalEntry.objects.filter(business=shop).count() == 1


# --- Validation ----------------------------------------------------------------------


def errors(caught):
    return caught.value.message_dict


def test_gstin_gives_state_and_pan(shop, user):
    gstin = make_gstin(state_code="27", pan="AAPFU0939F")
    party = create(shop, user, gstin=gstin.lower())
    assert (party.gstin, party.state_code, party.pan) == (gstin, "27", "AAPFU0939F")


def test_unregistered_party_defaults_to_the_business_state(shop, user):
    assert create(shop, user).state_code == "24"


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"gstin": make_gstin("27"), "state_code": "24"}, "gstin"),
        ({"gstin": make_gstin("24"), "pan": "ABCPE1234F"}, "pan"),
        ({"gstin": "24AAACR5055K1ZX"}, "gstin"),  # wrong check character
        ({"state_code": "99"}, "state_code"),
        ({"state_code": "28"}, "state_code"),  # retired
        ({"phone": "12345"}, "phone"),
        ({"name": "  "}, "name"),
    ],
)
def test_invalid_party(shop, user, data, field):
    with pytest.raises(ValidationError) as caught:
        create(shop, user, **data)
    assert field in errors(caught)
    assert not Party.objects.filter(business=shop).exists()
    assert not Account.objects.filter(business=shop, system_key="").exists()


def test_gstin_with_an_unknown_state_is_refused(shop, user):
    """A1.2: right format and check character, state code that does not exist."""
    with pytest.raises(ValidationError) as caught:
        create(shop, user, gstin=make_gstin("99"))
    assert "state_code" in errors(caught)


def test_foreign_customer(shop, user):
    assert create(shop, user, state_code="96").state_code == "96"


def test_gstin_is_unique_per_business(shop, user):
    gstin = make_gstin("24")
    create(shop, user, gstin=gstin)
    with pytest.raises(ValidationError) as caught:
        create(shop, user, gstin=gstin, name="Other")
    assert "gstin" in errors(caught)


# --- Deactivate and delete -----------------------------------------------------------


def test_deactivated_party_cannot_be_posted_to(shop, user):
    party = create(shop, user)
    party = services.set_party_active(party, user=user, active=False)
    assert not party.is_active
    assert not Account.objects.get(pk=party.ledger_account_id).is_active
    cash = ledger.system_account(shop, "cash")
    with pytest.raises(ledger.InvalidJournalLine):
        ledger.post_journal(
            business=shop,
            user=user,
            date=date(2026, 12, 1),
            lines=[ledger.Line(cash, debit=1), ledger.Line(party.ledger_account, credit=1)],
            source_type="test",
        )
    party = services.set_party_active(party, user=user, active=True)
    assert Account.objects.get(pk=party.ledger_account_id).is_active


def test_unused_party_is_deleted_with_its_account(shop, user):
    party = create(shop, user)
    party_id, account_id = party.pk, party.ledger_account_id
    services.delete_party(party, user=user)
    assert not Party.objects.filter(pk=party_id).exists()
    assert not Account.objects.filter(pk=account_id).exists()
    deleted = set(
        AuditLog.objects.filter(action=AuditAction.DELETE).values_list("object_id", flat=True)
    )
    assert {str(party_id), str(account_id)} <= deleted


def test_party_with_entries_cannot_be_deleted(shop, user):
    party = create(shop, user, opening_balance=Decimal("10"))
    with pytest.raises(ConflictError) as caught:
        services.delete_party(party, user=user)
    assert caught.value.code == "in_use"
    # Even after the opening balance is set back to 0: the history stays.
    party = services.update_party(party, user=user, data={"opening_balance": Decimal("0")})
    with pytest.raises(ConflictError):
        services.delete_party(party, user=user)


# --- Journal lines carry the party ---------------------------------------------------


def post(shop, *lines):
    return ledger.post_journal(
        business=shop, user=None, date=date(2026, 12, 1), lines=list(lines), source_type="test"
    )


def test_lines_on_a_party_account_are_tagged_with_the_party(shop, user):
    party = create(shop, user)
    sales, cash = ledger.system_account(shop, "sales"), ledger.system_account(shop, "cash")
    entry = post(
        shop,
        ledger.Line(party.ledger_account, debit=100),
        ledger.Line(sales, credit=100, party=party),  # any line may name the party
    )
    assert {line.party_id for line in entry.lines.all()} == {party.pk}
    reversal = ledger.reverse_journal(entry, user=None)
    assert {line.party_id for line in reversal.lines.all()} == {party.pk}
    untagged = post(shop, ledger.Line(cash, debit=1), ledger.Line(sales, credit=1))
    assert {line.party_id for line in untagged.lines.all()} == {None}


def test_party_account_cannot_carry_another_party(shop, user):
    one, other = create(shop, user), create(shop, user, name="Other")
    sales = ledger.system_account(shop, "sales")
    with pytest.raises(ledger.InvalidJournalLine) as caught:
        post(
            shop,
            ledger.Line(one.ledger_account, debit=1, party=other),
            ledger.Line(sales, credit=1),
        )
    assert "lines[0].party" in caught.value.fields


def test_another_business_party_is_refused(shop, user):
    from tests.factories import make_business

    foreign = make_party(make_business())
    cash, sales = ledger.system_account(shop, "cash"), ledger.system_account(shop, "sales")
    with pytest.raises(ledger.InvalidJournalLine) as caught:
        post(shop, ledger.Line(cash, debit=1, party=foreign), ledger.Line(sales, credit=1))
    assert "lines[0].party" in caught.value.fields
    assert not JournalLine.objects.filter(party=foreign).exists()
