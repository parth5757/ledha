"""Stock summary, movement history, transfers, adjustments and opening stock
through the API (development plan 3.4.3)."""

from decimal import Decimal as D

import pytest
from freezegun import freeze_time

from apps.inventory import documents
from apps.inventory.models import StockBalance, StockMovement
from apps.ledger.models import JournalEntry
from apps.tenancy.models import Role
from apps.tenancy.services import create_business
from tests.conftest import api_client
from tests.factories import make_member, make_product, make_user, make_warehouse

pytestmark = pytest.mark.django_db

SUMMARY = "/api/v1/stock/summary/"
MOVEMENTS = "/api/v1/stock/movements/"
TRANSFERS = "/api/v1/stock/transfers/"
ADJUSTMENTS = "/api/v1/stock/adjustments/"


def opening_stock_url(product):
    return f"/api/v1/products/{product.pk}/opening-stock/"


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


@pytest.fixture
def main(shop):
    return shop.warehouse_set.get(is_default=True)


@pytest.fixture
def godown(shop):
    return make_warehouse(shop, name="Godown")


@pytest.fixture
def salt(shop, main, owner):
    product = make_product(
        shop, name="Tata Salt 1kg", sku="TS1", purchase_price=D("20"), min_stock=D(5)
    )
    documents.set_opening_stock(
        product=product, warehouse=main, quantity=D(10), unit_cost=D("18.50"), user=owner
    )
    return product


def as_role(shop, role):
    return api_client(make_member(shop, role), shop)


# --- Opening stock --------------------------------------------------------------------


def test_opening_stock(client, shop, main):
    product = make_product(shop, name="Sugar")
    response = client.post(
        opening_stock_url(product),
        {"warehouse": str(main.pk), "quantity": "25.5", "unit_cost": "40"},
        format="json",
    )
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["movement_type"] == "opening"
    assert (body["quantity"], body["value"], body["date"]) == ("25.500", "1020.00", "2026-04-01")
    assert JournalEntry.objects.filter(
        source_type="inventory.opening_stock", source_id=product.pk
    ).exists()

    again = client.post(
        opening_stock_url(product),
        {"warehouse": str(main.pk), "quantity": "1", "unit_cost": "1"},
        format="json",
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "stock_already_moved"


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"quantity": "0", "unit_cost": "1"}, "quantity"),
        ({"quantity": "1.0001", "unit_cost": "1"}, "quantity"),
        ({"quantity": "1", "unit_cost": "-1"}, "unit_cost"),
        ({"quantity": "1"}, "unit_cost"),
    ],
)
def test_opening_stock_validation(client, shop, main, payload, field):
    product = make_product(shop)
    response = client.post(
        opening_stock_url(product), {"warehouse": str(main.pk), **payload}, format="json"
    )
    assert response.status_code == 400
    assert field in response.json()["error"]["fields"]


def test_opening_stock_in_another_business_warehouse_is_refused(client, shop):
    other = create_business(user=make_user(), name="Other", state_code="24")
    response = client.post(
        opening_stock_url(make_product(shop)),
        {"warehouse": str(other.warehouse_set.get().pk), "quantity": "1", "unit_cost": "1"},
        format="json",
    )
    assert response.status_code == 400
    assert "warehouse" in response.json()["error"]["fields"]


# --- Summary and history ---------------------------------------------------------------


def test_stock_summary(client, salt, main, godown, shop):
    oil = make_product(shop, name="Groundnut Oil 1L")
    documents.set_opening_stock(
        product=oil, warehouse=godown, quantity=D(3), unit_cost=D(150), user=None
    )
    rows = client.get(SUMMARY).json()["results"]
    assert [(r["product_name"], r["warehouse_name"], r["quantity"]) for r in rows] == [
        ("Groundnut Oil 1L", "Godown", "3.000"),
        ("Tata Salt 1kg", main.name, "10.000"),
    ]
    salt_row = rows[1]
    assert (salt_row["value"], salt_row["avg_cost"], salt_row["sku"]) == (
        "185.00",
        "18.5000",
        "TS1",
    )
    assert (salt_row["min_stock"], salt_row["is_low"]) == ("5.000", False)

    assert len(client.get(SUMMARY, {"warehouse": str(godown.pk)}).json()["results"]) == 1
    assert client.get(SUMMARY, {"search": "salt"}).json()["results"][0]["sku"] == "TS1"
    assert client.get(SUMMARY, {"search": "ts1"}).json()["results"][0]["sku"] == "TS1"
    assert client.get(SUMMARY, {"low_stock": "true"}).json()["results"] == []

    client.post(
        ADJUSTMENTS,
        {
            "warehouse": str(main.pk),
            "reason": "damage",
            "lines": [{"product": str(salt.pk), "quantity": "-6"}],
        },
        format="json",
    )
    low = client.get(SUMMARY, {"low_stock": "true"}).json()["results"]
    assert [(r["product_name"], r["quantity"], r["is_low"]) for r in low] == [
        ("Tata Salt 1kg", "4.000", True)
    ]


def test_movement_history_newest_first_with_filters(client, salt, main, godown):
    client.post(
        TRANSFERS,
        {
            "from_warehouse": str(main.pk),
            "to_warehouse": str(godown.pk),
            "date": "2026-12-01",
            "lines": [{"product": str(salt.pk), "quantity": "4"}],
        },
        format="json",
    )
    rows = client.get(MOVEMENTS, {"product": str(salt.pk)}).json()["results"]
    assert [r["movement_type"] for r in rows][-1] == "opening"
    assert {r["movement_type"] for r in rows[:2]} == {"transfer_in", "transfer_out"}
    out = client.get(MOVEMENTS, {"movement_type": "transfer_out"}).json()["results"]
    assert [(r["quantity"], r["quantity_after"], r["value"]) for r in out] == [
        ("-4.000", "6.000", "-74.00")
    ]
    assert client.get(MOVEMENTS, {"date_from": "2026-12-02"}).json()["results"] == []
    assert len(client.get(MOVEMENTS, {"date_to": "2026-04-01"}).json()["results"]) == 1
    detail = client.get(f"{MOVEMENTS}{out[0]['id']}/").json()
    assert detail["warehouse_name"] == main.name


# --- Transfers and adjustments ---------------------------------------------------------


@freeze_time("2026-12-22 06:00:00")
def test_transfer(client, salt, main, godown):
    response = client.post(
        TRANSFERS,
        {
            "from_warehouse": str(main.pk),
            "to_warehouse": str(godown.pk),
            "notes": "For the weekend rush",
            "lines": [{"product": str(salt.pk), "quantity": "2.5"}],
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["date"] == "2026-12-22"  # today in the business's time zone (frozen)
    assert body["lines"][0]["value"] == "46.25"
    assert client.get(f"{TRANSFERS}{body['id']}/").json()["notes"] == "For the weekend rush"
    assert StockBalance.objects.get(product=salt, warehouse=godown).quantity == D("2.5")


def test_transfer_beyond_stock_points_at_the_line(client, salt, main, godown):
    response = client.post(
        TRANSFERS,
        {
            "from_warehouse": str(main.pk),
            "to_warehouse": str(godown.pk),
            "lines": [{"product": str(salt.pk), "quantity": "11"}],
        },
        format="json",
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "insufficient_stock"
    assert "lines[0].quantity" in error["fields"]


@pytest.mark.parametrize(
    ("payload", "field"),
    [
        ({"lines": []}, "lines"),
        ({"to_warehouse": None}, "to_warehouse"),
        ({"lines": [{"quantity": "1"}]}, "lines[0].product"),
        ({"lines": [{"product": "PRODUCT", "quantity": "0"}]}, "lines[0].quantity"),
    ],
)
def test_transfer_validation(client, salt, main, godown, payload, field):
    data = {
        "from_warehouse": str(main.pk),
        "to_warehouse": str(godown.pk),
        "lines": [{"product": str(salt.pk), "quantity": "1"}],
        **payload,
    }
    for line in data["lines"]:
        if line.get("product") == "PRODUCT":
            line["product"] = str(salt.pk)
    response = client.post(TRANSFERS, data, format="json")
    assert response.status_code == 400
    assert field in response.json()["error"]["fields"], response.json()


def test_adjustment_and_stock_count(client, salt, main):
    response = client.post(
        ADJUSTMENTS,
        {
            "warehouse": str(main.pk),
            "reason": "count",
            "lines": [{"product": str(salt.pk), "counted_quantity": "8"}],
        },
        format="json",
    )
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["value"] == "-37.00"
    line = body["lines"][0]
    assert (line["counted_quantity"], line["quantity"], line["value"]) == (
        "8.000",
        "-2.000",
        "-37.00",
    )
    assert JournalEntry.objects.filter(
        source_type="inventory.StockAdjustment", source_id=body["id"]
    ).exists()


def test_adjustment_reason_other_needs_notes(client, salt, main):
    response = client.post(
        ADJUSTMENTS,
        {
            "warehouse": str(main.pk),
            "reason": "other",
            "lines": [{"product": str(salt.pk), "quantity": "1"}],
        },
        format="json",
    )
    assert response.status_code == 400
    assert "notes" in response.json()["error"]["fields"]


def test_store_staff_cannot_set_a_cost(shop, salt, main):
    payload = {
        "warehouse": str(main.pk),
        "reason": "found",
        "lines": [{"product": str(salt.pk), "quantity": "1", "unit_cost": "1"}],
    }
    response = as_role(shop, Role.STORE_STAFF).post(ADJUSTMENTS, payload, format="json")
    assert response.status_code == 400
    assert "lines[0].unit_cost" in response.json()["error"]["fields"]
    del payload["lines"][0]["unit_cost"]
    assert (
        as_role(shop, Role.STORE_STAFF).post(ADJUSTMENTS, payload, format="json").status_code == 201
    )


def test_documents_cannot_be_edited_or_deleted(client, salt, main):
    created = client.post(
        ADJUSTMENTS,
        {
            "warehouse": str(main.pk),
            "reason": "damage",
            "lines": [{"product": str(salt.pk), "quantity": "-1"}],
        },
        format="json",
    ).json()
    for method in ("put", "patch", "delete"):
        assert (
            getattr(client, method)(f"{ADJUSTMENTS}{created['id']}/", {}, format="json").status_code
            == 405
        )
        movement = StockMovement.objects.filter(product=salt).first()
        assert (
            getattr(client, method)(f"{MOVEMENTS}{movement.pk}/", {}, format="json").status_code
            == 405
        )


def test_product_with_stock_cannot_be_deleted(client, salt):
    response = client.delete(f"/api/v1/products/{salt.pk}/")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "in_use"


# --- Cost visibility (the same rule as purchase_price in the catalog) --------------------

COST_ROLES = [
    (Role.OWNER, True),
    (Role.ACCOUNTANT, True),
    (Role.BILLING_STAFF, False),
    (Role.STORE_STAFF, False),
]


@pytest.mark.parametrize(("role", "sees_cost"), COST_ROLES)
def test_stock_cost_only_for_roles_that_see_cost(shop, salt, role, sees_cost):
    client = as_role(shop, role)
    summary = client.get(SUMMARY).json()["results"][0]
    history = client.get(MOVEMENTS).json()["results"][0]
    detail = client.get(f"{MOVEMENTS}{history['id']}/").json()
    searched = client.get(SUMMARY, {"search": "salt"}).json()["results"][0]

    for row in (summary, searched):
        assert row["quantity"] == "10.000"
        assert ("avg_cost" in row, "value" in row) == (sees_cost, sees_cost)
    for row in (history, detail):
        assert row["quantity"] == "10.000"
        for field in ("unit_cost", "value", "cost_variance", "avg_cost_after"):
            assert (field in row) is sees_cost
    for row in (summary, searched, history, detail):
        # 18.50 a unit, 185.00 in all: neither may leak through any other field.
        assert sees_cost or not {"18.5000", "18.50", "185.00"} & {str(v) for v in row.values()}


@pytest.mark.parametrize("sees_cost", [True, False])
def test_transfer_and_adjustment_cost_hidden_from_store_staff(
    shop, owner, salt, main, godown, sees_cost
):
    client = api_client(owner, shop) if sees_cost else as_role(shop, Role.STORE_STAFF)
    transfer = client.post(
        TRANSFERS,
        {
            "from_warehouse": str(main.pk),
            "to_warehouse": str(godown.pk),
            "lines": [{"product": str(salt.pk), "quantity": "1"}],
        },
        format="json",
    ).json()
    adjustment = client.post(
        ADJUSTMENTS,
        {
            "warehouse": str(main.pk),
            "reason": "damage",
            "lines": [{"product": str(salt.pk), "quantity": "-1"}],
        },
        format="json",
    ).json()
    for body in (transfer, client.get(f"{TRANSFERS}{transfer['id']}/").json()):
        assert ("value" in body["lines"][0]) is sees_cost
    for body in (adjustment, client.get(f"{ADJUSTMENTS}{adjustment['id']}/").json()):
        assert ("value" in body) is sees_cost
        assert ("value" in body["lines"][0], "unit_cost" in body["lines"][0]) == (
            sees_cost,
            sees_cost,
        )
        assert body["lines"][0]["quantity"] == "-1.000"


def test_another_business_cannot_see_the_stock(salt):
    other = create_business(user=(stranger := make_user()), name="Other", state_code="24")
    client = api_client(stranger, other)
    assert client.get(SUMMARY).json()["results"] == []
    assert client.get(MOVEMENTS).json()["results"] == []
    movement = StockMovement.objects.get(product=salt)
    assert client.get(f"{MOVEMENTS}{movement.pk}/").status_code == 404
