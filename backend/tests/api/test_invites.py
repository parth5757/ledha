"""Inviting people and joining a business (3.4.1)."""

import pytest
from rest_framework.test import APIClient

from apps.tenancy.models import Invite, InviteStatus, Role
from tests.conftest import jwt_client
from tests.factories import make_user

pytestmark = pytest.mark.django_db

INVITES = "/api/v1/invites/"
PREVIEW = "/api/v1/auth/invites/preview/"
ACCEPT = "/api/v1/auth/invites/accept/"
REGISTER = "/api/v1/auth/register/"


def create(client, **body):
    body.setdefault("role", Role.BILLING_STAFF)
    return client.post(INVITES, body, format="json")


def test_create_returns_the_link_once(client_a):
    response = create(client_a, email="sita@example.com")
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["status"] == InviteStatus.PENDING
    assert body["token"] and body["accept_url"] == f"http://localhost:5173/join/{body['token']}"

    listed = client_a.get(INVITES).json()["results"]
    assert [row["id"] for row in listed] == [body["id"]]
    assert listed[0]["token"] is None and listed[0]["accept_url"] is None
    assert client_a.get(f"{INVITES}{body['id']}/").json()["token"] is None


def test_create_validation(client_a):
    response = create(client_a)
    assert response.status_code == 400
    assert "email" in response.json()["error"]["fields"]
    response = create(client_a, phone="123")
    assert "phone" in response.json()["error"]["fields"]


def test_whole_flow_by_phone(client_a, business_a):
    """Owner invites by phone and shares the link on WhatsApp; the person registers and joins."""
    token = create(client_a, phone="98250 12345", role=Role.STORE_STAFF).json()["token"]

    preview = APIClient().post(PREVIEW, {"token": token}, format="json")
    assert preview.status_code == 200
    assert preview.json() == {
        "business_name": business_a.name,
        "role": Role.STORE_STAFF,
        "invited_by": preview.json()["invited_by"],
        "sent_to": "+91******2345",
        "expires_at": preview.json()["expires_at"],
    }

    stranger = make_user(email="stranger@example.com")
    response = jwt_client(stranger).post(ACCEPT, {"token": token}, format="json")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invite_wrong_account"

    session = (
        APIClient()
        .post(
            REGISTER,
            {"full_name": "Mohan", "phone": "+919825012345", "password": "Godown@2027"},
            format="json",
        )
        .json()
    )
    mohan = APIClient(HTTP_AUTHORIZATION=f"Bearer {session['access']}")
    response = mohan.post(ACCEPT, {"token": token}, format="json")
    assert response.status_code == 200, response.content
    assert response.json()["id"] == str(business_a.pk)
    assert response.json()["role"] == Role.STORE_STAFF

    mohan.credentials(
        HTTP_AUTHORIZATION=f"Bearer {session['access']}", HTTP_X_BUSINESS_ID=str(business_a.pk)
    )
    assert mohan.get("/api/v1/test/gadgets/").status_code == 200
    assert mohan.get("/api/v1/members/").status_code == 403  # store staff: no user management

    again = mohan.post(ACCEPT, {"token": token}, format="json")
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invite_used"


def test_preview_masks_email(client_a):
    token = create(client_a, email="sita@example.com").json()["token"]
    assert APIClient().post(PREVIEW, {"token": token}, format="json").json()["sent_to"] == (
        "s***@example.com"
    )


@pytest.mark.parametrize("token", ["garbage", "a" * 400])
def test_preview_bad_token(token):
    response = APIClient().post(PREVIEW, {"token": token}, format="json")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invite_invalid"


def test_revoke(client_a):
    body = create(client_a, email="sita@example.com").json()
    response = client_a.post(f"{INVITES}{body['id']}/revoke/")
    assert response.status_code == 200
    assert response.json()["status"] == InviteStatus.REVOKED
    preview = APIClient().post(PREVIEW, {"token": body["token"]}, format="json")
    assert preview.json()["error"]["code"] == "invite_revoked"
    again = client_a.post(f"{INVITES}{body['id']}/revoke/")
    assert again.status_code == 422


def test_create_is_idempotent(client_a):
    first = client_a.post(
        INVITES,
        {"email": "sita@example.com", "role": Role.ACCOUNTANT},
        format="json",
        HTTP_IDEMPOTENCY_KEY="invite-sita-1",
    )
    second = client_a.post(
        INVITES,
        {"email": "sita@example.com", "role": Role.ACCOUNTANT},
        format="json",
        HTTP_IDEMPOTENCY_KEY="invite-sita-1",
    )
    assert second.status_code == 201
    assert second.headers["Idempotent-Replayed"] == "true"
    assert second.json() == first.json()
    assert Invite.objects.count() == 1


def test_accept_needs_login():
    response = APIClient().post(ACCEPT, {"token": "x"}, format="json")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"


def test_preview_is_throttled():
    client = APIClient(REMOTE_ADDR="10.9.0.1")
    for _ in range(30):
        assert client.post(PREVIEW, {"token": "x"}, format="json").status_code == 400
    response = client.post(PREVIEW, {"token": "x"}, format="json")
    assert response.status_code == 429
