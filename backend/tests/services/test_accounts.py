"""Accounts services: token blacklist, database constraints, audit snapshot."""

import pytest
from django.db import IntegrityError
from rest_framework_simplejwt.exceptions import InvalidToken
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from apps.accounts import services
from apps.accounts.backends import find_user
from apps.audit.services import snapshot
from tests.factories import make_user

pytestmark = pytest.mark.django_db


def test_logout_everywhere_blacklists_every_live_refresh_token():
    user, other = make_user(), make_user()
    for _ in range(3):
        services.issue_tokens(user)
    other_refresh = services.issue_tokens(other)["refresh"]

    assert services.logout_everywhere(user) == 3
    assert services.logout_everywhere(user) == 0  # already blacklisted
    assert BlacklistedToken.objects.filter(token__user=user).count() == 3
    assert services.rotate_refresh_token(other_refresh)["refresh"]  # others untouched


def test_rotation_blacklists_exactly_the_used_token():
    user = make_user()
    raw = services.issue_tokens(user)["refresh"]
    services.rotate_refresh_token(raw)
    assert OutstandingToken.objects.filter(user=user).count() == 2
    assert BlacklistedToken.objects.filter(token__user=user).count() == 1
    with pytest.raises(InvalidToken):
        services.rotate_refresh_token(raw)


def test_refresh_token_unknown_to_the_server_is_refused():
    """A validly signed token whose outstanding row is gone (e.g. flushed) cannot rotate."""
    user = make_user()
    raw = services.issue_tokens(user)["refresh"]
    OutstandingToken.objects.filter(user=user).delete()
    with pytest.raises(InvalidToken):
        services.rotate_refresh_token(raw)


def test_database_refuses_duplicate_email_in_another_case():
    make_user(email="a@example.com")
    with pytest.raises(IntegrityError):
        make_user(email="A@example.com")


def test_database_refuses_duplicate_phone():
    make_user(phone="+919825012345")
    with pytest.raises(IntegrityError):
        make_user(phone="+919825012345")


def test_database_refuses_unnormalised_phone():
    with pytest.raises(IntegrityError):
        make_user(phone="9825012345")


def test_many_users_without_email_or_phone_are_allowed():
    """Admin accounts made with createsuperuser have neither."""
    make_user()
    make_user()


def test_snapshot_never_contains_the_password_hash():
    user = make_user(email="a@example.com")
    data = snapshot(user)
    assert "password" not in data
    assert data["email"] == "a@example.com"


@pytest.mark.parametrize("identifier", ["", "   ", "@", "not a phone"])
def test_find_user_with_junk(identifier):
    make_user(email="a@example.com")
    assert find_user(identifier) is None
