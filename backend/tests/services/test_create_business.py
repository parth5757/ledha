"""create_business: everything a new business needs, in one transaction (3.4.1)."""

from datetime import date

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from freezegun import freeze_time

from apps.audit.models import AuditLog
from apps.catalog.models import Unit
from apps.catalog.services import DEFAULT_UNITS
from apps.inventory.models import Warehouse
from apps.ledger.chart import SYSTEM_ACCOUNTS
from apps.ledger.models import Account
from apps.numbering.models import DEFAULT_PREFIXES, DocType, NumberSeries
from apps.numbering.services import next_number
from apps.tenancy import services, setup
from apps.tenancy.models import Business, FinancialYear, Membership, Role
from tests.factories import make_gstin, make_user

pytestmark = pytest.mark.django_db

ALL_TABLES = (
    Business,
    Membership,
    FinancialYear,
    Warehouse,
    NumberSeries,
    Account,
    Unit,
    AuditLog,
)


def counts():
    return {model.__name__: model.objects.count() for model in ALL_TABLES}


@pytest.fixture
def owner():
    return make_user(email="owner@example.com")


def create(owner, **fields):
    fields.setdefault("name", "Shree Ganesh Kirana")
    fields.setdefault("state_code", "24")
    return services.create_business(user=owner, **fields)


@freeze_time("2026-12-21 10:00:00")
def test_creates_everything(owner):
    business = create(owner, gstin=make_gstin(), invoice_prefix="sgk/")

    membership = Membership.objects.get(business=business)
    assert (membership.user, membership.role, membership.is_active) == (owner, Role.OWNER, True)

    year = FinancialYear.objects.get(business=business)
    assert (year.start_date, year.end_date) == (date(2026, 4, 1), date(2027, 3, 31))

    warehouse = Warehouse.objects.get(business=business)
    assert warehouse.is_default and warehouse.is_active and warehouse.name == "Main"

    series = {s.doc_type: s for s in NumberSeries.objects.filter(business=business)}
    assert set(series) == set(DocType.values)
    assert all(s.financial_year == year and s.next_number == 1 for s in series.values())
    assert series[DocType.SALES_INVOICE].prefix == "SGK/"
    assert series[DocType.PURCHASE_BILL].prefix == DEFAULT_PREFIXES[DocType.PURCHASE_BILL]
    assert next_number(
        business=business, doc_type=DocType.SALES_INVOICE, day=date(2026, 12, 21)
    ) == ("SGK/2627/0001")

    assert business.pan == "AAACR5055K"  # taken from the GSTIN


def test_creates_the_system_accounts(owner):
    business = create(owner)
    accounts = {a.system_key: a for a in Account.objects.filter(business=business)}
    assert set(accounts) == {spec.key for spec in SYSTEM_ACCOUNTS}
    for spec in SYSTEM_ACCOUNTS:
        account = accounts[spec.key]
        assert (account.code, account.name, account.type) == (spec.code, spec.name, spec.type)
        assert account.is_system and account.is_active and account.created_by == owner


def test_every_record_is_audited(owner):
    business = create(owner)
    logged = set(
        AuditLog.objects.filter(business=business, user=owner).values_list("model", flat=True)
    )
    assert logged == {
        "tenancy.Business",
        "tenancy.Membership",
        "tenancy.FinancialYear",
        "inventory.Warehouse",
        "numbering.NumberSeries",
        "ledger.Account",
        "catalog.Unit",
    }


def test_creates_the_default_units(owner):
    business = create(owner)
    units = Unit.objects.filter(business=business)
    assert {(u.name, u.symbol, u.uqc_id) for u in units} == set(DEFAULT_UNITS)
    assert all(u.is_active and u.created_by == owner for u in units)


@pytest.mark.parametrize("state_code", ["98", "96", "25"])
def test_state_code_must_be_a_current_gst_state(owner, state_code):
    """98 does not exist, 96 is "other country", 25 was merged into 26 in 2020."""
    with pytest.raises(ValidationError) as caught:
        create(owner, state_code=state_code, gstin="")
    assert "state_code" in caught.value.message_dict


@pytest.mark.parametrize(
    ("utc_moment", "fy_start"),
    [
        ("2027-03-31 18:00:00", date(2026, 4, 1)),  # 23:30 in India, still FY 2026-27
        ("2027-03-31 18:31:00", date(2027, 4, 1)),  # 00:01 on 1 April in India: FY 2027-28
    ],
)
def test_financial_year_uses_the_india_date(owner, utc_moment, fy_start):
    with freeze_time(utc_moment):
        business = create(owner)
    assert FinancialYear.objects.get(business=business).start_date == fy_start


def test_chart_of_accounts_hook_runs_inside_the_transaction(owner, monkeypatch):
    seen = {}

    def hook(*, business, user):
        seen["business"] = business
        seen["user"] = user
        seen["in_transaction"] = connection.in_atomic_block
        seen["series"] = NumberSeries.objects.filter(business=business).count()

    monkeypatch.setattr(setup, "create_chart_of_accounts", hook)
    business = create(owner)
    assert seen == {
        "business": business,
        "user": owner,
        "in_transaction": True,
        "series": len(DocType.values),
    }


@pytest.mark.parametrize(
    "step",
    [
        "apps.tenancy.setup.create_chart_of_accounts",
        "apps.ledger.services.ensure_system_accounts",
        "apps.catalog.services.ensure_default_units",
        "apps.tenancy.services.create_default_warehouse",
        "apps.numbering.services.create_series",
    ],
)
def test_a_failing_step_rolls_everything_back(owner, monkeypatch, step):
    before = counts()

    def boom(**kwargs):
        raise RuntimeError("step failed")

    monkeypatch.setattr(step, boom)
    with pytest.raises(RuntimeError):
        create(owner)
    assert counts() == before


def test_bad_invoice_prefix_is_a_field_error_and_creates_nothing(owner):
    before = counts()
    with pytest.raises(ValidationError) as caught:
        create(owner, invoice_prefix="INVOICE-LONG/")  # INVOICE-LONG/2627/0001 > 16 chars
    assert "invoice_prefix" in caught.value.message_dict
    assert counts() == before


@pytest.mark.parametrize(
    ("fields", "field"),
    [
        ({"name": "  "}, "name"),
        ({"state_code": "GJ"}, "state_code"),
        ({"gstin": "24AAACR5055K1ZX"}, "gstin"),  # bad check character
        ({"gstin": make_gstin(state_code="27")}, "gstin"),  # Maharashtra GSTIN, Gujarat business
        ({"gstin": make_gstin(), "pan": "AAAPZ1234C"}, "pan"),  # PAN not inside the GSTIN
        ({"pan": "123"}, "pan"),
        ({"pincode": "12"}, "pincode"),
        ({"phone": "12345"}, "phone"),
        ({"composition_scheme": True}, "composition_scheme"),  # needs a GSTIN
    ],
)
def test_validation(owner, fields, field):
    with pytest.raises(ValidationError) as caught:
        create(owner, **fields)
    assert field in caught.value.message_dict
    assert not Business.objects.exists()


def test_values_are_normalised(owner):
    business = create(
        owner,
        name="  Shree Ganesh  ",
        gstin=make_gstin().lower(),
        phone="98250 12345",
        email="Shop@Example.com",
        composition_scheme=True,
    )
    assert business.name == "Shree Ganesh"
    assert business.gstin == make_gstin()
    assert business.phone == "+919825012345"
    assert business.email == "shop@example.com"


def test_unregistered_business_needs_no_gstin(owner):
    business = create(owner)
    assert business.gstin == "" and business.pan == ""


def test_update_business_checks_against_stored_values(owner):
    business = create(owner)
    with pytest.raises(ValidationError) as caught:
        services.update_business(business, user=owner, data={"gstin": make_gstin("27")})
    assert "gstin" in caught.value.message_dict

    services.update_business(
        business, user=owner, data={"gstin": make_gstin(), "allow_negative_stock": True}
    )
    business.refresh_from_db()
    assert business.pan == "AAACR5055K" and business.allow_negative_stock
    entry = AuditLog.objects.filter(model="tenancy.Business", action="update").get()
    assert entry.before["gstin"] == "" and entry.after["gstin"] == make_gstin()


def test_update_ignores_fields_that_are_not_settings(owner):
    business = create(owner)
    services.update_business(business, user=owner, data={"is_active": False, "fy_start_month": 1})
    business.refresh_from_db()
    assert business.is_active and business.fy_start_month == 4
