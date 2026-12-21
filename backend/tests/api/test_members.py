"""People in a business: list, change role, remove and bring back (3.4.1)."""

import pytest

from apps.tenancy.models import Membership, Role
from tests.conftest import jwt_client
from tests.factories import make_member, make_membership

pytestmark = pytest.mark.django_db

MEMBERS = "/api/v1/members/"
GADGETS = "/api/v1/test/gadgets/"


def url(membership, suffix="") -> str:
    return f"{MEMBERS}{membership.pk}/{suffix}"


def test_list_members(client_a, owner_a, business_a):
    staff = make_membership(business_a, Role.BILLING_STAFF)
    response = client_a.get(MEMBERS)
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()["results"]}
    assert set(rows) == {str(staff.pk), str(Membership.objects.get(user=owner_a).pk)}
    assert rows[str(staff.pk)]["user"]["email"] == staff.user.email
    assert rows[str(staff.pk)]["role"] == Role.BILLING_STAFF


def test_change_role(client_a, business_a):
    staff = make_membership(business_a, Role.BILLING_STAFF)
    response = client_a.patch(url(staff), {"role": Role.ACCOUNTANT}, format="json")
    assert response.status_code == 200, response.content
    assert response.json()["role"] == Role.ACCOUNTANT


def test_only_the_role_can_be_changed(client_a, business_a):
    staff = make_membership(business_a)
    client_a.patch(url(staff), {"is_active": False, "user": "x"}, format="json")
    staff.refresh_from_db()
    assert staff.is_active


def test_invalid_role(client_a, business_a):
    response = client_a.patch(url(make_membership(business_a)), {"role": "boss"}, format="json")
    assert response.status_code == 400
    assert "role" in response.json()["error"]["fields"]


def test_cannot_change_own_role(client_a, owner_a):
    mine = Membership.objects.get(user=owner_a)
    response = client_a.patch(url(mine), {"role": Role.ACCOUNTANT}, format="json")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "own_role"


def test_last_owner_cannot_leave(client_a, owner_a):
    response = client_a.post(url(Membership.objects.get(user=owner_a), "deactivate/"))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "last_owner"


def test_removed_person_loses_access_on_the_next_request(client_a, business_a):
    staff = make_member(business_a, Role.BILLING_STAFF)
    staff_client = jwt_client(staff, business_a)
    assert staff_client.get(GADGETS).status_code == 200

    membership = Membership.objects.get(user=staff)
    response = client_a.post(url(membership, "deactivate/"))
    assert response.status_code == 200
    assert response.json()["is_active"] is False

    assert staff_client.get(GADGETS).status_code == 403
    assert client_a.post(url(membership, "reactivate/")).json()["is_active"] is True
    assert staff_client.get(GADGETS).status_code == 200


@pytest.mark.parametrize("method", ["put", "delete"])
def test_people_are_never_deleted_or_replaced(client_a, business_a, method):
    staff = make_membership(business_a)
    assert getattr(client_a, method)(url(staff)).status_code == 405
    assert client_a.post(MEMBERS, {"role": Role.OWNER}, format="json").status_code == 405
    assert Membership.objects.filter(pk=staff.pk).exists()
