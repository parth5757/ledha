"""Categories, units and products through the API."""

import pytest

from apps.catalog.models import Product
from apps.tenancy.models import Business, Role
from tests.conftest import api_client
from tests.factories import gst_rate, make_category, make_member, make_product, make_unit

pytestmark = pytest.mark.django_db

PRODUCTS = "/api/v1/products/"
UNITS = "/api/v1/units/"
CATEGORIES = "/api/v1/categories/"


@pytest.fixture
def pcs(business_a):
    return make_unit(business_a, name="Pieces", symbol="Pcs")


def test_create_and_read_a_product(client_a, pcs):
    category = make_category(pcs.business, name="Grocery")
    response = client_a.post(
        PRODUCTS,
        {
            "name": "Tata Salt 1kg",
            "sku": "ts-1",
            "barcode": "8901058000015",
            "category": str(category.pk),
            "unit": str(pcs.pk),
            "hsn_code": "2501",
            "tax_rate": gst_rate("5").pk,
            "sale_price": "28.00",
            "purchase_price": "24.50",
            "mrp": "30.00",
            "price_includes_tax": True,
            "min_stock": "10.5",
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["sku"] == "TS-1"
    assert (body["unit_symbol"], body["category_name"], body["tax_rate_label"]) == (
        "Pcs",
        "Grocery",
        "GST 5%",
    )
    assert (body["sale_price"], body["purchase_price"], body["mrp"]) == ("28.00", "24.50", "30.00")
    assert body["min_stock"] == "10.500"
    assert body["is_active"] is True
    assert client_a.get(f"{PRODUCTS}{body['id']}/").json() == body


def test_validation_errors_name_the_field(client_a, pcs):
    response = client_a.post(
        PRODUCTS,
        {"name": "X", "unit": str(pcs.pk), "tax_rate": gst_rate().pk, "hsn_code": "99831"},
        format="json",
    )
    assert response.status_code == 400
    assert "hsn_code" in response.json()["error"]["fields"]


def test_is_active_is_not_writable(client_a, business_a):
    product = make_product(business_a)
    client_a.patch(f"{PRODUCTS}{product.pk}/", {"is_active": False}, format="json")
    product.refresh_from_db()
    assert product.is_active is True


def test_deactivate_and_reactivate(client_a, business_a):
    product = make_product(business_a)
    response = client_a.post(f"{PRODUCTS}{product.pk}/deactivate/")
    assert response.status_code == 200 and response.json()["is_active"] is False
    active = client_a.get(PRODUCTS, {"is_active": "true"}).json()["results"]
    assert str(product.pk) not in {row["id"] for row in active}
    # Still readable, for old documents.
    assert client_a.get(f"{PRODUCTS}{product.pk}/").status_code == 200
    response = client_a.post(f"{PRODUCTS}{product.pk}/reactivate/")
    assert response.json()["is_active"] is True


def test_delete_a_used_unit_is_refused(client_a, business_a, pcs):
    make_product(business_a, unit=pcs)
    response = client_a.delete(f"{UNITS}{pcs.pk}/")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "in_use"
    assert "Deactivate" in response.json()["error"]["message"]
    assert client_a.post(f"{UNITS}{pcs.pk}/deactivate/").status_code == 200


def test_delete_an_unused_product(client_a, business_a):
    product = make_product(business_a)
    assert client_a.delete(f"{PRODUCTS}{product.pk}/").status_code == 204
    assert not Product.objects.filter(pk=product.pk).exists()


def test_a_new_business_has_the_default_units(owner_a):
    response = api_client(owner_a).post(
        "/api/v1/businesses/", {"name": "New Shop", "state_code": "24"}, format="json"
    )
    business = Business.objects.get(pk=response.json()["id"])
    units = api_client(owner_a, business).get(UNITS).json()["results"]
    assert {u["symbol"]: u["uqc"] for u in units}["Kg"] == "KGS"


def test_unit_create(client_a):
    response = client_a.post(UNITS, {"name": "Tray", "symbol": "Tray", "uqc": "NOS"}, format="json")
    assert response.status_code == 201, response.content
    assert response.json()["uqc"] == "NOS"
    response = client_a.post(
        UNITS, {"name": "Tray 2", "symbol": "tray", "uqc": "NOS"}, format="json"
    )
    assert response.status_code == 400
    assert "symbol" in response.json()["error"]["fields"]
    response = client_a.post(UNITS, {"name": "X", "symbol": "X", "uqc": "XYZ"}, format="json")
    assert "uqc" in response.json()["error"]["fields"]


def test_category_tree(client_a):
    root = client_a.post(CATEGORIES, {"name": "Grocery"}, format="json").json()
    child = client_a.post(
        CATEGORIES, {"name": "Pulses", "parent": root["id"]}, format="json"
    ).json()
    assert child["parent"] == root["id"]
    children = client_a.get(CATEGORIES, {"parent": root["id"]}).json()["results"]
    assert [c["name"] for c in children] == ["Pulses"]
    response = client_a.patch(f"{CATEGORIES}{root['id']}/", {"parent": child["id"]}, format="json")
    assert response.status_code == 400
    assert "parent" in response.json()["error"]["fields"]


# --- Search ------------------------------------------------------------------------


@pytest.fixture
def shelf(business_a):
    return {
        name: make_product(business_a, name=name, sku=sku, barcode=barcode)
        for name, sku, barcode in [
            ("Tata Salt 1kg", "TS1", "8901058000015"),
            ("Tata Tea Gold 500g", "TTG", ""),
            ("Aashirvaad Atta 5kg", "AA5", "8901725181222"),
            ("Parle-G Biscuit", "PG", ""),
        ]
    }


def search(client, term) -> list[str]:
    response = client.get(PRODUCTS, {"search": term})
    assert response.status_code == 200
    return [row["name"] for row in response.json()["results"]]


def test_search_by_part_of_the_name(client_a, shelf):
    assert set(search(client_a, "tata")) == {"Tata Salt 1kg", "Tata Tea Gold 500g"}
    assert search(client_a, "tata salt")[0] == "Tata Salt 1kg"
    assert search(client_a, "atta") == ["Aashirvaad Atta 5kg"]


def test_search_tolerates_typos(client_a, shelf):
    assert search(client_a, "aashirwad")[0] == "Aashirvaad Atta 5kg"
    assert search(client_a, "biscut")[0] == "Parle-G Biscuit"


def test_search_by_exact_sku_or_barcode(client_a, shelf):
    assert search(client_a, "ttg") == ["Tata Tea Gold 500g"]
    assert search(client_a, "8901725181222") == ["Aashirvaad Atta 5kg"]


def test_search_finds_nothing_for_nonsense(client_a, shelf):
    assert search(client_a, "qwxz") == []


# --- Cost is hidden from roles that may not see it (2.2.4, A5.2) --------------------


@pytest.mark.parametrize(
    ("role", "sees_cost"),
    [
        (Role.OWNER, True),
        (Role.ACCOUNTANT, True),
        (Role.BILLING_STAFF, False),
        (Role.STORE_STAFF, False),
        (Role.DELIVERY, False),
    ],
)
def test_purchase_price_only_for_roles_that_see_cost(business_a, role, sees_cost):
    product = make_product(business_a, purchase_price="24.50")
    client = api_client(make_member(business_a, role), business_a)
    for row in (
        client.get(PRODUCTS).json()["results"][0],
        client.get(f"{PRODUCTS}{product.pk}/").json(),
        client.get(PRODUCTS, {"search": product.name}).json()["results"][0],
    ):
        assert ("purchase_price" in row) is sees_cost
        assert "24.50" not in str(row.values()) or sees_cost
