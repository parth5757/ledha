"""Warehouses: exactly one active default (development plan 3.3 Inventory)."""

import pytest

from apps.inventory.models import Warehouse
from tests.factories import make_warehouse

pytestmark = pytest.mark.django_db

URL = "/api/v1/warehouses/"


@pytest.fixture
def main(business_a):
    return make_warehouse(business_a, name="Main", is_default=True)


def defaults(business) -> list[str]:
    return list(
        Warehouse.objects.filter(business=business, is_default=True).values_list("name", flat=True)
    )


def test_list_puts_the_default_first(client_a, main, business_a):
    make_warehouse(business_a, name="A Godown")
    names = [w["name"] for w in client_a.get(URL).json()["results"]]
    assert names == ["Main", "A Godown"]


def test_create_is_never_default(client_a, main, business_a):
    response = client_a.post(URL, {"name": "Godown", "is_default": True}, format="json")
    assert response.status_code == 201
    assert response.json()["is_default"] is False
    assert defaults(business_a) == ["Main"]


def test_names_are_unique(client_a, main):
    response = client_a.post(URL, {"name": " main "}, format="json")
    assert response.status_code == 400
    assert "name" in response.json()["error"]["fields"]


def test_make_default_moves_the_flag(client_a, main, business_a):
    godown = make_warehouse(business_a, name="Godown")
    response = client_a.post(f"{URL}{godown.pk}/make-default/")
    assert response.status_code == 200 and response.json()["is_default"] is True
    assert defaults(business_a) == ["Godown"]
    # Again: nothing changes.
    assert client_a.post(f"{URL}{godown.pk}/make-default/").status_code == 200
    assert defaults(business_a) == ["Godown"]


def test_inactive_warehouse_cannot_become_default(client_a, main, business_a):
    godown = make_warehouse(business_a, name="Godown", is_active=False)
    response = client_a.post(f"{URL}{godown.pk}/make-default/")
    assert response.status_code == 422
    assert defaults(business_a) == ["Main"]


@pytest.mark.parametrize(("method", "suffix"), [("post", "deactivate/"), ("delete", "")])
def test_default_cannot_be_deactivated_or_deleted(client_a, main, method, suffix):
    response = getattr(client_a, method)(f"{URL}{main.pk}/{suffix}")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "default_warehouse"
    main.refresh_from_db()
    assert main.is_active


def test_other_warehouses_can_be_deactivated_and_deleted(client_a, main, business_a):
    godown = make_warehouse(business_a, name="Godown")
    assert client_a.post(f"{URL}{godown.pk}/deactivate/").json()["is_active"] is False
    assert client_a.delete(f"{URL}{godown.pk}/").status_code == 204
