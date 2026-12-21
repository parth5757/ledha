"""Chart of accounts and trial balance endpoints."""

from datetime import date

import pytest
from freezegun import freeze_time

from apps.ledger import services
from apps.ledger.chart import SYSTEM_ACCOUNTS
from apps.tenancy.models import Role
from tests.conftest import api_client
from tests.factories import make_member, post

pytestmark = pytest.mark.django_db

ACCOUNTS = "/api/v1/accounts/"
TB = "/api/v1/reports/trial-balance/"


@pytest.fixture
def books(business_a):
    services.ensure_system_accounts(business=business_a, user=None)

    def account(key):
        return services.system_account(business_a, key)

    return account


def rows_by_key(body) -> dict:
    return {row["system_key"]: row for row in body["rows"]}


def test_accounts_list(client_a, books):
    response = client_a.get(ACCOUNTS, {"page_size": 100})
    assert response.status_code == 200
    rows = response.json()["results"]
    assert [row["code"] for row in rows] == sorted(spec.code for spec in SYSTEM_ACCOUNTS)
    cash = next(row for row in rows if row["system_key"] == "cash")
    assert cash["normal_balance"] == "debit" and cash["is_system"] is True
    sales = next(row for row in rows if row["system_key"] == "sales")
    assert sales["normal_balance"] == "credit"


def test_accounts_filter_by_type(client_a, books):
    rows = client_a.get(ACCOUNTS, {"type": "income"}).json()["results"]
    assert {row["system_key"] for row in rows} == {"sales", "interest_income"}


def test_accounts_are_read_only(client_a, books):
    account_id = books("cash").pk
    assert client_a.post(ACCOUNTS, {"code": "9", "name": "X", "type": "asset"}).status_code == 405
    assert client_a.patch(f"{ACCOUNTS}{account_id}/", {"name": "X"}).status_code == 405
    assert client_a.delete(f"{ACCOUNTS}{account_id}/").status_code == 405


@freeze_time("2026-12-21 06:00:00")
def test_trial_balance(client_a, business_a, books):
    cash, bank, sales, cgst, sgst, capital = (
        books(k) for k in ("cash", "bank", "sales", "output_cgst", "output_sgst", "capital")
    )
    post(business_a, (cash, capital, "50000.00"), day=date(2026, 4, 1))
    post(
        business_a,
        (cash, sales, "1000.00"),
        (cash, cgst, "90.00"),
        (cash, sgst, "90.00"),
        day=date(2026, 6, 10),
    )
    post(business_a, (bank, cash, "20000.00"), day=date(2026, 7, 1))

    response = client_a.get(TB)
    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["date_from"], body["date_to"]) == ("2026-04-01", "2026-12-21")  # FY so far
    assert body["is_balanced"] is True
    rows = rows_by_key(body)
    assert set(rows) == {"cash", "bank", "sales", "output_cgst", "output_sgst", "capital"}
    assert rows["cash"]["closing_debit"] == "31180.00"
    assert rows["cash"]["period_debit"] == "51180.00"
    assert rows["cash"]["period_credit"] == "20000.00"
    assert rows["sales"]["closing_credit"] == "1000.00"
    assert rows["sales"]["closing_debit"] == "0.00"
    assert rows["capital"]["closing_credit"] == "50000.00"
    totals = body["totals"]
    assert totals["closing_debit"] == totals["closing_credit"] == "51180.00"
    assert [row["code"] for row in body["rows"]] == sorted(row["code"] for row in body["rows"])


def test_trial_balance_period_and_opening(client_a, business_a, books):
    cash, sales = books("cash"), books("sales")
    post(business_a, (cash, sales, "100.00"), day=date(2026, 5, 1))
    post(business_a, (cash, sales, "40.00"), day=date(2026, 6, 1))
    post(business_a, (cash, sales, "7.00"), day=date(2026, 7, 1))

    body = client_a.get(TB, {"date_from": "2026-06-01", "date_to": "2026-06-30"}).json()
    cash_row = rows_by_key(body)["cash"]
    assert cash_row["opening_debit"] == "100.00"
    assert (cash_row["period_debit"], cash_row["period_credit"]) == ("40.00", "0.00")
    assert cash_row["closing_debit"] == "140.00"  # July is outside the period
    assert body["totals"]["opening_debit"] == body["totals"]["opening_credit"] == "100.00"


def test_reversed_entries_still_show_their_movement(client_a, business_a, books):
    entry = post(business_a, (books("cash"), books("sales"), "10.00"), day=date(2026, 6, 1))
    services.reverse_journal(entry, user=None, date=date(2026, 6, 2))
    body = client_a.get(TB, {"date_from": "2026-04-01", "date_to": "2026-06-30"}).json()
    cash_row = rows_by_key(body)["cash"]
    assert (cash_row["period_debit"], cash_row["period_credit"]) == ("10.00", "10.00")
    assert (cash_row["closing_debit"], cash_row["closing_credit"]) == ("0.00", "0.00")


def test_include_zero_lists_every_active_account(client_a, books):
    body = client_a.get(TB, {"include_zero": "true", "date_to": "2026-06-30"}).json()
    assert len(body["rows"]) == len(SYSTEM_ACCOUNTS)
    assert client_a.get(TB, {"date_to": "2026-06-30"}).json()["rows"] == []


@pytest.mark.parametrize(
    "params",
    [
        {"date_from": "2026-07-01", "date_to": "2026-06-01"},
        {"date_from": "2026-13-01"},
        {"date_from": "2099-01-01"},  # after today (the default date_to)
    ],
)
def test_trial_balance_bad_dates(client_a, books, params):
    response = client_a.get(TB, params)
    assert response.status_code == 400
    assert "date_from" in response.json()["error"]["fields"]


@pytest.mark.parametrize("role", [Role.BILLING_STAFF, Role.STORE_STAFF, Role.DELIVERY])
def test_staff_cannot_see_the_books(business_a, books, role):
    client = api_client(make_member(business_a, role), business_a)
    for url in (TB, ACCOUNTS):
        response = client.get(url)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "permission_denied"


def test_accountant_can_see_the_books(business_a, books):
    client = api_client(make_member(business_a, Role.ACCOUNTANT), business_a)
    assert client.get(TB).status_code == 200
    assert client.get(ACCOUNTS).status_code == 200
