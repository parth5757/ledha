"""Customers and vendors through the API."""

import pytest
from freezegun import freeze_time

from apps.parties.models import Party
from apps.tenancy.models import Role
from apps.tenancy.services import create_business
from tests.conftest import api_client
from tests.factories import make_gstin, make_member, make_user

pytestmark = pytest.mark.django_db

URL = "/api/v1/parties/"


@pytest.fixture
def owner():
    return make_user()


@pytest.fixture
def shop(owner):
    with freeze_time("2026-12-22 06:00:00"):
        return create_business(user=owner, name="Shop", state_code="24")


@pytest.fixture
def client(owner, shop):
    return api_client(owner, shop)


def add(client, **data):
    data.setdefault("type", "customer")
    data.setdefault("name", "Ramesh Traders")
    return client.post(URL, data, format="json")


def test_create_with_opening_balance(client):
    response = add(client, opening_balance="1500.00", phone="98250 12345")
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["balance"] == "1500.00"
    assert body["opening_balance_type"] == "receivable"
    assert (body["phone"], body["state_code"]) == ("+919825012345", "24")
    assert body["ledger_account"]
    assert client.get(f"{URL}{body['id']}/").json() == body


def test_edit_opening_balance_updates_the_balance(client):
    party = add(client, type="vendor", opening_balance="800").json()
    assert party["balance"] == "-800.00"
    response = client.patch(f"{URL}{party['id']}/", {"opening_balance": "500"}, format="json")
    assert response.status_code == 200
    assert response.json()["balance"] == "-500.00"
    listed = client.get(URL).json()["results"]
    assert next(p for p in listed if p["id"] == party["id"])["balance"] == "-500.00"


def test_validation_error_names_the_field(client):
    response = add(client, gstin=make_gstin("27"), state_code="24")
    assert response.status_code == 400
    assert "gstin" in response.json()["error"]["fields"]


def test_delete_with_entries_is_refused(client):
    party = add(client, opening_balance="10").json()
    response = client.delete(f"{URL}{party['id']}/")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "in_use"
    assert client.post(f"{URL}{party['id']}/deactivate/").json()["is_active"] is False


def test_delete_unused_party(client):
    party = add(client).json()
    assert client.delete(f"{URL}{party['id']}/").status_code == 204
    assert not Party.objects.filter(pk=party["id"]).exists()


def test_filter_by_type(client):
    add(client, name="Cust")
    add(client, name="Vend", type="vendor")
    add(client, name="Both", type="both")
    names = {p["name"] for p in client.get(URL, {"type": "vendor"}).json()["results"]}
    assert names == {"Vend"}


def test_search(client):
    gstin = make_gstin("24", pan="AAPFU0939F")
    add(client, name="Ramesh Traders", phone="9825012345")
    add(client, name="Mahalaxmi Stores", gstin=gstin)
    add(client, name="Patel Brothers")

    def search(term):
        return [p["name"] for p in client.get(URL, {"search": term}).json()["results"]]

    assert search("ramesh") == ["Ramesh Traders"]
    assert search("mahalakshmi")[0] == "Mahalaxmi Stores"  # spelling variant
    assert search(gstin.lower()) == ["Mahalaxmi Stores"]
    assert search("98250 12345") == ["Ramesh Traders"]
    assert search("zzzz") == []


# --- Billing staff add customers at the counter --------------------------------------


@pytest.fixture
def billing(shop):
    return api_client(make_member(shop, Role.BILLING_STAFF), shop)


def test_billing_staff_can_add_a_customer(billing):
    response = add(billing, name="Walk-in Ravi")
    assert response.status_code == 201
    assert Party.objects.get(pk=response.json()["id"]).created_by is not None


@pytest.mark.parametrize("party_type", ["vendor", "both"])
def test_billing_staff_cannot_add_vendors(billing, party_type):
    response = add(billing, type=party_type)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"
    assert not Party.objects.exists()


def test_billing_staff_cannot_edit(billing, client):
    party = add(client).json()
    response = billing.patch(f"{URL}{party['id']}/", {"name": "X"}, format="json")
    assert response.status_code == 403
