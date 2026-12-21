"""Business setup wizard, business switcher and business settings (3.4.1)."""

import pytest

from apps.numbering.models import NumberSeries
from apps.tenancy.models import Business, Membership, Role
from apps.tenancy.permissions import Capability, capabilities_of
from tests.conftest import jwt_client
from tests.factories import make_business, make_gstin, make_member, make_user

pytestmark = pytest.mark.django_db

BUSINESSES = "/api/v1/businesses/"


def detail(business) -> str:
    return f"{BUSINESSES}{business.pk}/"


@pytest.fixture
def user():
    return make_user(email="owner@example.com")


def test_setup_wizard_creates_a_business(user):
    response = jwt_client(user).post(
        BUSINESSES,
        {
            "name": "Shree Ganesh Kirana",
            "state_code": "24",
            "gstin": make_gstin(),
            "invoice_prefix": "SGK/",
            "tax_inclusive_default": True,
        },
        format="json",
    )
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["role"] == Role.OWNER
    assert set(body["capabilities"]) == set(Capability.values)
    assert body["pan"] == "AAACR5055K"
    assert body["tax_inclusive_default"] is True

    business = Business.objects.get(pk=body["id"])
    assert Membership.objects.get(business=business).user == user
    assert NumberSeries.objects.get(business=business, doc_type="sales_invoice").prefix == "SGK/"


def test_the_new_business_is_usable_right_away(user):
    business_id = (
        jwt_client(user)
        .post(BUSINESSES, {"name": "Shop", "state_code": "24"}, format="json")
        .json()["id"]
    )
    response = jwt_client(user, **{"X-Business-ID": business_id}).get("/api/v1/members/")
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"state_code": "24"}, "name"),
        ({"name": "Shop"}, "state_code"),
        ({"name": "Shop", "state_code": "24", "gstin": make_gstin("27")}, "gstin"),
        ({"name": "Shop", "state_code": "24", "invoice_prefix": "INV#"}, "invoice_prefix"),
    ],
)
def test_setup_wizard_validation(user, body, field):
    response = jwt_client(user).post(BUSINESSES, body, format="json")
    assert response.status_code == 400, response.content
    assert response.json()["error"]["code"] == "validation_error"
    assert field in response.json()["error"]["fields"]
    assert not Business.objects.exists()


def test_list_shows_my_businesses_with_my_role(user):
    shop = make_business("Shop")
    warehouse = make_business("Godown")
    left = make_business("Old job")
    closed = make_business("Closed", is_active=False)
    make_business("Someone else's")
    make_member(shop, Role.OWNER, user=user)
    make_member(warehouse, Role.STORE_STAFF, user=user)
    make_member(left, Role.BILLING_STAFF, user=user, is_active=False)
    make_member(closed, Role.OWNER, user=user)

    response = jwt_client(user).get(BUSINESSES)
    assert response.status_code == 200
    rows = {row["name"]: row for row in response.json()}
    assert set(rows) == {"Shop", "Godown"}
    assert rows["Godown"]["role"] == Role.STORE_STAFF
    assert rows["Godown"]["capabilities"] == sorted(capabilities_of(Role.STORE_STAFF))


def test_retrieve(user):
    shop = make_business("Shop")
    make_member(shop, Role.ACCOUNTANT, user=user)
    response = jwt_client(user).get(detail(shop))
    assert response.status_code == 200
    assert response.json()["role"] == Role.ACCOUNTANT


@pytest.mark.parametrize("method", ["get", "patch"])
def test_another_business_is_404(user, method):
    mine, theirs = make_business(), make_business()
    make_member(mine, Role.OWNER, user=user)
    make_member(theirs, Role.OWNER)
    response = getattr(jwt_client(user), method)(detail(theirs), {"name": "Hacked"}, format="json")
    assert response.status_code == 404
    theirs.refresh_from_db()
    assert theirs.name != "Hacked"


def test_a_removed_member_gets_404(user):
    shop = make_business()
    make_member(shop, Role.OWNER, user=user, is_active=False)
    assert jwt_client(user).get(detail(shop)).status_code == 404


def test_owner_changes_settings(user):
    shop = make_business("Shop")
    make_member(shop, Role.OWNER, user=user)
    response = jwt_client(user).patch(
        detail(shop), {"allow_negative_stock": True, "city": "Ahmedabad"}, format="json"
    )
    assert response.status_code == 200, response.content
    assert response.json()["allow_negative_stock"] is True
    shop.refresh_from_db()
    assert shop.city == "Ahmedabad" and shop.name == "Shop"


@pytest.mark.parametrize(
    "role", [Role.ACCOUNTANT, Role.BILLING_STAFF, Role.STORE_STAFF, Role.DELIVERY]
)
def test_only_the_owner_changes_settings(user, role):
    shop = make_business("Shop")
    make_member(shop, role, user=user)
    response = jwt_client(user).patch(detail(shop), {"name": "Changed"}, format="json")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"
    shop.refresh_from_db()
    assert shop.name == "Shop"


def test_settings_validation(user):
    shop = make_business()
    make_member(shop, Role.OWNER, user=user)
    response = jwt_client(user).patch(detail(shop), {"gstin": "garbage"}, format="json")
    assert response.status_code == 400
    assert "gstin" in response.json()["error"]["fields"]


@pytest.mark.parametrize("method", ["put", "delete"])
def test_businesses_cannot_be_replaced_or_deleted(user, method):
    shop = make_business()
    make_member(shop, Role.OWNER, user=user)
    assert getattr(jwt_client(user), method)(detail(shop)).status_code == 405
