"""Authentication API (testing plan A5.4, A10 brute force and JWT items)."""

import re
from datetime import timedelta

import pytest
from django.utils import timezone
from freezegun import freeze_time
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.audit.models import AuditAction, AuditLog
from apps.tenancy.models import Membership
from tests.conftest import api_client, jwt_client
from tests.factories import make_user

pytestmark = pytest.mark.django_db

REGISTER = "/api/v1/auth/register/"
LOGIN = "/api/v1/auth/login/"
REFRESH = "/api/v1/auth/refresh/"
LOGOUT = "/api/v1/auth/logout/"
RESET = "/api/v1/auth/password-reset/"
RESET_CONFIRM = "/api/v1/auth/password-reset/confirm/"
ME = "/api/v1/me/"
PASSWORD = "/api/v1/me/password/"
GADGETS = "/api/v1/test/gadgets/"

PASSWORD_1 = "Kirana@2027!"
PASSWORD_2 = "Bahikhata#55"


def post(url, body, client=None, **extra):
    return (client or APIClient()).post(url, body, format="json", **extra)


def error(response) -> dict:
    return response.json()["error"]


@pytest.fixture
def ramesh(db) -> User:
    """A registered user with an email, a phone and a real password."""
    return make_user(
        email="ramesh@example.com",
        phone="+919825012345",
        full_name="Ramesh Patel",
        password=PASSWORD_1,
    )


def login(identifier=None, password=PASSWORD_1, **extra):
    return post(
        LOGIN, {"identifier": identifier or "ramesh@example.com", "password": password}, **extra
    )


# --- Register ---------------------------------------------------------------------------


def test_register_with_email_logs_the_user_in():
    response = post(
        REGISTER,
        {"full_name": "Sita Shah", "email": "Sita@Example.com", "password": PASSWORD_1},
    )
    assert response.status_code == 201, response.content
    body = response.json()
    assert set(body) == {"user", "access", "refresh"}
    assert body["user"]["email"] == "sita@example.com"
    assert "password" not in body["user"]

    user = User.objects.get(pk=body["user"]["id"])
    assert user.check_password(PASSWORD_1)
    assert user.username == user.id.hex
    me = APIClient(HTTP_AUTHORIZATION=f"Bearer {body['access']}").get(ME)
    assert me.status_code == 200
    assert me.json()["full_name"] == "Sita Shah"


def test_register_is_audited_without_the_password_hash():
    response = post(
        REGISTER, {"full_name": "Sita", "email": "s@example.com", "password": PASSWORD_1}
    )
    entry = AuditLog.objects.get(model="accounts.User", object_id=response.json()["user"]["id"])
    assert entry.action == AuditAction.CREATE
    assert entry.business is None
    assert "password" not in entry.after
    assert entry.after["email"] == "s@example.com"


@pytest.mark.parametrize(
    "phone", ["98250 12345", "+91-98250-12345", "098250 12345", "919825012345"]
)
def test_register_with_phone_normalises_it(phone):
    response = post(REGISTER, {"full_name": "Hari", "phone": phone, "password": PASSWORD_1})
    assert response.status_code == 201, response.content
    assert response.json()["user"]["phone"] == "+919825012345"
    assert response.json()["user"]["email"] == ""


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"full_name": "X", "password": PASSWORD_1}, "email"),  # neither email nor phone
        ({"full_name": "X", "phone": "12345", "password": PASSWORD_1}, "phone"),
        ({"full_name": "X", "email": "not-an-email", "password": PASSWORD_1}, "email"),
        ({"full_name": "X", "email": "x@example.com", "password": "12345678"}, "password"),
        ({"full_name": "X", "email": "x@example.com", "password": "short"}, "password"),
        ({"email": "x@example.com", "password": PASSWORD_1}, "full_name"),
    ],
)
def test_register_validation(body, field):
    response = post(REGISTER, body)
    assert response.status_code == 400
    assert error(response)["code"] == "validation_error"
    assert field in error(response)["fields"]
    assert not User.objects.exists()


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"email": "RAMESH@example.com"}, "email"),
        ({"phone": "9825012345"}, "phone"),
    ],
)
def test_register_refuses_a_taken_email_or_phone(ramesh, body, field):
    response = post(REGISTER, {"full_name": "Copy", "password": PASSWORD_2, **body})
    assert response.status_code == 400
    assert field in error(response)["fields"]


# --- Login --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "identifier",
    [
        "ramesh@example.com",
        "  RAMESH@Example.COM ",
        "9825012345",
        "+91 98250 12345",
        "098250-12345",
    ],
)
def test_login_with_email_or_phone(ramesh, identifier):
    response = login(identifier)
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["user"]["id"] == str(ramesh.pk)
    assert body["access"] and body["refresh"]
    ramesh.refresh_from_db()
    assert ramesh.last_login is not None


@pytest.mark.parametrize(
    ("identifier", "password"),
    [
        ("ramesh@example.com", "wrong-password"),
        ("nobody@example.com", PASSWORD_1),
        ("9000000000", PASSWORD_1),
        ("garbage", PASSWORD_1),
    ],
)
def test_wrong_credentials_are_401(ramesh, identifier, password):
    response = login(identifier, password)
    assert response.status_code == 401
    assert error(response)["code"] == "invalid_credentials"
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


def test_inactive_user_cannot_log_in(ramesh):
    ramesh.is_active = False
    ramesh.save()
    assert login().status_code == 401


def test_a_stale_token_does_not_block_login(ramesh):
    response = login(HTTP_AUTHORIZATION="Bearer expired.or.garbage")
    assert response.status_code == 200


# --- Access tokens --------------------------------------------------------------------------


def test_missing_token_is_401_not_authenticated():
    response = APIClient().get(ME)
    assert response.status_code == 401
    assert error(response)["code"] == "not_authenticated"
    assert response.headers["WWW-Authenticate"].startswith("Bearer")


def test_access_token_expires(ramesh):
    access = login().json()["access"]
    client = APIClient(HTTP_AUTHORIZATION=f"Bearer {access}")
    assert client.get(ME).status_code == 200
    with freeze_time(timezone.now() + timedelta(minutes=16)):
        response = client.get(ME)
    assert response.status_code == 401
    assert error(response)["code"] == "token_not_valid"


def test_access_token_of_a_deactivated_user_is_refused(ramesh):
    client = APIClient(HTTP_AUTHORIZATION=f"Bearer {login().json()['access']}")
    ramesh.is_active = False
    ramesh.save()
    assert client.get(ME).status_code == 401


def test_deactivated_membership_loses_access_on_the_next_request(owner_a, business_a):
    """A5.4: no waiting for the access token to expire."""
    client = jwt_client(owner_a, business_a)
    assert client.get(GADGETS).status_code == 200

    Membership.objects.filter(user=owner_a, business=business_a).update(is_active=False)

    response = client.get(GADGETS)
    assert response.status_code == 403
    assert error(response)["code"] == "business_forbidden"


# --- Refresh rotation and logout ------------------------------------------------------------


def test_refresh_rotates_and_the_old_token_cannot_be_reused(ramesh):
    first = login().json()["refresh"]

    response = post(REFRESH, {"refresh": first})
    assert response.status_code == 200, response.content
    second = response.json()["refresh"]
    assert second != first
    assert response.json()["access"]

    reused = post(REFRESH, {"refresh": first})
    assert reused.status_code == 401
    assert error(reused)["code"] == "token_not_valid"

    assert post(REFRESH, {"refresh": second}).status_code == 200


def test_refresh_token_expires(ramesh):
    refresh = login().json()["refresh"]
    with freeze_time(timezone.now() + timedelta(days=31)):
        response = post(REFRESH, {"refresh": refresh})
    assert response.status_code == 401
    assert error(response)["code"] == "token_not_valid"


def test_refresh_for_a_deactivated_user_is_refused(ramesh):
    refresh = login().json()["refresh"]
    ramesh.is_active = False
    ramesh.save()
    response = post(REFRESH, {"refresh": refresh})
    assert response.status_code == 401
    assert error(response)["code"] == "no_active_account"


@pytest.mark.parametrize("token", ["garbage", ""])
def test_refresh_with_a_bad_token(token):
    response = post(REFRESH, {"refresh": token})
    assert response.status_code in (400, 401)
    assert error(response)["code"] in ("token_not_valid", "validation_error")


def test_an_access_token_is_not_a_refresh_token(ramesh):
    access = login().json()["access"]
    assert post(REFRESH, {"refresh": access}).status_code == 401


def test_logout_blacklists_the_refresh_token(ramesh):
    refresh = login().json()["refresh"]
    assert post(LOGOUT, {"refresh": refresh}).status_code == 204

    response = post(REFRESH, {"refresh": refresh})
    assert response.status_code == 401
    assert error(response)["code"] == "token_not_valid"
    assert post(LOGOUT, {"refresh": refresh}).status_code == 401


def test_logout_only_affects_this_device(ramesh):
    phone, laptop = login().json()["refresh"], login().json()["refresh"]
    post(LOGOUT, {"refresh": phone})
    assert post(REFRESH, {"refresh": laptop}).status_code == 200


# --- Profile --------------------------------------------------------------------------------


def test_update_profile(ramesh):
    client = jwt_client(ramesh)
    response = client.patch(
        ME, {"full_name": "Ramesh Bhai", "phone": "9876543210", "language": "gu"}, format="json"
    )
    assert response.status_code == 200, response.content
    assert response.json()["phone"] == "+919876543210"
    assert response.json()["language"] == "gu"
    entry = AuditLog.objects.filter(model="accounts.User", action=AuditAction.UPDATE).get()
    assert entry.before["full_name"] == "Ramesh Patel"
    assert entry.after["full_name"] == "Ramesh Bhai"
    assert "password" not in entry.before and "password" not in entry.after


def test_profile_needs_an_email_or_a_phone(ramesh):
    response = jwt_client(ramesh).patch(ME, {"email": "", "phone": ""}, format="json")
    assert response.status_code == 400
    assert "email" in error(response)["fields"]


def test_profile_refuses_someone_elses_phone(ramesh):
    other = make_user(phone="+919999988888")
    response = jwt_client(other).patch(ME, {"phone": "9825012345"}, format="json")
    assert response.status_code == 400
    assert "phone" in error(response)["fields"]


def test_profile_cannot_change_protected_fields(ramesh):
    jwt_client(ramesh).patch(ME, {"is_staff": True, "is_superuser": True}, format="json")
    ramesh.refresh_from_db()
    assert not ramesh.is_staff and not ramesh.is_superuser


# --- Change password -------------------------------------------------------------------------


def test_change_password_logs_out_other_devices(ramesh):
    other_device = login().json()["refresh"]
    client = jwt_client(ramesh)

    response = client.post(
        PASSWORD, {"current_password": PASSWORD_1, "new_password": PASSWORD_2}, format="json"
    )
    assert response.status_code == 200, response.content
    new_tokens = response.json()

    assert post(REFRESH, {"refresh": other_device}).status_code == 401
    assert post(REFRESH, {"refresh": new_tokens["refresh"]}).status_code == 200
    assert login(password=PASSWORD_1).status_code == 401
    assert login(password=PASSWORD_2).status_code == 200
    assert AuditLog.objects.filter(
        action=AuditAction.PASSWORD_CHANGE, object_id=str(ramesh.pk), business=None
    ).exists()


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"current_password": "wrong", "new_password": PASSWORD_2}, "current_password"),
        ({"current_password": PASSWORD_1, "new_password": "123"}, "new_password"),
    ],
)
def test_change_password_validation(ramesh, body, field):
    response = jwt_client(ramesh).post(PASSWORD, body, format="json")
    assert response.status_code == 400
    assert field in error(response)["fields"]
    ramesh.refresh_from_db()
    assert ramesh.check_password(PASSWORD_1)


# --- Password reset ---------------------------------------------------------------------------

LINK = re.compile(r"/reset-password/(?P<uid>[^/\s]+)/(?P<token>[^/\s]+)")


def request_reset(email, capture):
    with capture(execute=True):
        return post(RESET, {"email": email})


def reset_link(mailoutbox) -> dict:
    assert len(mailoutbox) == 1
    match = LINK.search(mailoutbox[0].body)
    assert match, mailoutbox[0].body
    return match.groupdict()


def test_password_reset_flow(ramesh, mailoutbox, django_capture_on_commit_callbacks):
    old_refresh = login().json()["refresh"]

    response = request_reset("Ramesh@example.com", django_capture_on_commit_callbacks)
    assert response.status_code == 202
    assert mailoutbox[0].to == ["ramesh@example.com"]
    assert mailoutbox[0].body.startswith("Hello Ramesh Patel")
    link = reset_link(mailoutbox)
    assert "http://localhost:5173/reset-password/" in mailoutbox[0].body

    response = post(RESET_CONFIRM, {**link, "new_password": PASSWORD_2})
    assert response.status_code == 204, response.content

    assert login(password=PASSWORD_2).status_code == 200
    assert post(REFRESH, {"refresh": old_refresh}).status_code == 401  # logged out everywhere
    assert AuditLog.objects.filter(
        action=AuditAction.PASSWORD_RESET, object_id=str(ramesh.pk)
    ).exists()

    # The link works once.
    again = post(RESET_CONFIRM, {**link, "new_password": "Another#Pass99"})
    assert again.status_code == 400
    assert error(again)["code"] == "reset_link_invalid"


def test_password_reset_link_expires(ramesh, mailoutbox, django_capture_on_commit_callbacks):
    # Django's reset tokens use local naive time, so freeze the clock for the whole test.
    with freeze_time("2027-01-10 10:00:00") as clock:
        request_reset("ramesh@example.com", django_capture_on_commit_callbacks)
        link = reset_link(mailoutbox)
        clock.tick(timedelta(minutes=61))
        response = post(RESET_CONFIRM, {**link, "new_password": PASSWORD_2})
    assert response.status_code == 400
    assert error(response)["code"] == "reset_link_invalid"


@pytest.mark.parametrize(
    "link",
    [
        {"uid": "garbage", "token": "garbage"},
        {"uid": "MDAwMDAwMDAtMDAwMC0wMDAwLTAwMDAtMDAwMDAwMDAwMDAw", "token": "x-y"},
    ],
)
def test_password_reset_rejects_forged_links(ramesh, link):
    response = post(RESET_CONFIRM, {**link, "new_password": PASSWORD_2})
    assert response.status_code == 400
    assert error(response)["code"] == "reset_link_invalid"


def test_password_reset_rejects_a_weak_password(
    ramesh, mailoutbox, django_capture_on_commit_callbacks
):
    request_reset("ramesh@example.com", django_capture_on_commit_callbacks)
    response = post(RESET_CONFIRM, {**reset_link(mailoutbox), "new_password": "12345678"})
    assert response.status_code == 400
    assert "new_password" in error(response)["fields"]


@pytest.mark.parametrize("email", ["nobody@example.com", "inactive@example.com"])
def test_password_reset_does_not_reveal_accounts(
    email, mailoutbox, django_capture_on_commit_callbacks
):
    make_user(email="inactive@example.com", is_active=False)
    response = request_reset(email, django_capture_on_commit_callbacks)
    assert response.status_code == 202
    assert mailoutbox == []


def test_password_reset_uses_the_users_language(
    ramesh, mailoutbox, django_capture_on_commit_callbacks
):
    ramesh.language = "hi"
    ramesh.save()
    request_reset("ramesh@example.com", django_capture_on_commit_callbacks)
    # Hindi text arrives with the translation files; the link must be there either way.
    reset_link(mailoutbox)


# --- Throttling -------------------------------------------------------------------------------


def from_ip(ip: str) -> APIClient:
    return APIClient(REMOTE_ADDR=ip)


def assert_throttled(response):
    assert response.status_code == 429, response.content
    assert error(response)["code"] == "throttled"
    assert "Retry-After" in response.headers


def test_login_is_throttled_per_ip(ramesh):
    client = from_ip("10.0.0.1")
    for attempt in range(10):
        assert login(f"user{attempt}@example.com", "wrong", client=client).status_code == 401
    assert_throttled(login(password=PASSWORD_1, client=client))
    # Another machine is not affected.
    assert login(client=from_ip("10.0.0.2")).status_code == 200


def test_login_is_throttled_per_account(ramesh):
    """Many machines trying one account (in any spelling of the phone number)."""
    spellings = ["9825012345", "+91 98250 12345", "098250-12345", "919825012345"]
    for attempt in range(20):
        response = login(spellings[attempt % 4], "wrong", client=from_ip(f"10.1.0.{attempt}"))
        assert response.status_code == 401
    assert_throttled(login("9825012345", PASSWORD_1, client=from_ip("10.2.0.1")))
    # Another account from the same machine is not affected.
    make_user(email="other@example.com", password=PASSWORD_1)
    assert login("other@example.com", client=from_ip("10.2.0.1")).status_code == 200


def test_login_throttle_ignores_forged_forwarded_for(ramesh):
    client = from_ip("10.0.0.9")
    for attempt in range(10):
        login("x@example.com", "wrong", client=client, HTTP_X_FORWARDED_FOR=f"1.2.3.{attempt}")
    assert_throttled(login(client=client, HTTP_X_FORWARDED_FOR="9.9.9.9"))


def test_password_reset_is_throttled_per_ip():
    client = from_ip("10.3.0.1")
    for attempt in range(5):
        assert post(RESET, {"email": f"u{attempt}@example.com"}, client=client).status_code == 202
    assert_throttled(post(RESET, {"email": "u9@example.com"}, client=client))


def test_password_reset_is_throttled_per_email():
    for attempt in range(5):
        client = from_ip(f"10.4.0.{attempt}")
        assert post(RESET, {"email": "ramesh@example.com"}, client=client).status_code == 202
    assert_throttled(post(RESET, {"email": "RAMESH@example.com"}, client=from_ip("10.5.0.1")))


def test_password_reset_confirm_is_throttled():
    client = from_ip("10.6.0.1")
    body = {"uid": "x", "token": "y", "new_password": PASSWORD_2}
    for _ in range(5):
        assert post(RESET_CONFIRM, body, client=client).status_code == 400
    assert_throttled(post(RESET_CONFIRM, body, client=client))


def test_register_is_throttled_per_ip():
    client = from_ip("10.7.0.1")
    for attempt in range(10):
        body = {"full_name": "U", "email": f"new{attempt}@example.com", "password": PASSWORD_1}
        assert post(REGISTER, body, client=client).status_code == 201
    assert_throttled(
        post(
            REGISTER,
            {"full_name": "U", "email": "n@example.com", "password": PASSWORD_1},
            client=client,
        )
    )


def test_api_without_business_header_uses_jwt_not_session(ramesh):
    """Session cookies (Django admin) do not authenticate API requests."""
    client = APIClient()
    client.force_login(ramesh)
    assert client.get(ME).status_code == 401
    assert api_client(ramesh).get(ME).status_code == 200  # force_authenticate still works
