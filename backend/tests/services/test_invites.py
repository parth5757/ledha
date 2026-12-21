"""Invites: signed, expiring, single-use, only for the invited person (3.4.1)."""

from datetime import timedelta

import pytest
from django.core import signing
from django.core.exceptions import ValidationError
from django.utils import timezone
from freezegun import freeze_time

from apps.core.exceptions import BusinessRuleError, ConflictError
from apps.tenancy import services
from apps.tenancy.models import Invite, InviteStatus, Membership, Role
from tests.factories import make_business, make_member, make_user

pytestmark = pytest.mark.django_db


@pytest.fixture
def business():
    return make_business("Shree Ganesh Kirana")


@pytest.fixture
def owner(business):
    return make_member(business, Role.OWNER, user=make_user(full_name="Ramesh"))


@pytest.fixture
def sita():
    return make_user(email="sita@example.com", phone="+919825012345", full_name="Sita")


def invite(business, owner, **fields):
    fields.setdefault("role", Role.BILLING_STAFF)
    if "phone" not in fields:
        fields.setdefault("email", "sita@example.com")
    return services.create_invite(business=business, user=owner, **fields)


def test_create_invite(business, owner):
    created = invite(business, owner, email="Sita@Example.com")
    assert created.email == "sita@example.com"
    assert created.status == InviteStatus.PENDING
    assert created.created_by == owner
    assert timedelta(days=6, hours=23) < created.expires_at - timezone.now() <= timedelta(days=7)
    assert created.token
    assert services.preview_invite(created.token) == created


def test_invite_by_phone(business, owner):
    created = invite(business, owner, phone="98250 12345")
    assert created.phone == "+919825012345" and created.email == ""


def test_invite_needs_email_or_phone(business, owner):
    with pytest.raises(ValidationError):
        services.create_invite(business=business, user=owner, role=Role.ACCOUNTANT)


def test_invite_emails_the_link(business, owner, mailoutbox, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        created = invite(business, owner)
    assert len(mailoutbox) == 1
    mail = mailoutbox[0]
    assert mail.to == ["sita@example.com"]
    assert "Shree Ganesh Kirana" in mail.subject
    assert "Ramesh invited you" in mail.body
    assert "Billing staff" in mail.body
    token = mail.body.split("/join/")[1].split()[0]
    assert services.preview_invite(token) == created  # the worker's own token works too


def test_phone_invite_sends_no_email(
    business, owner, mailoutbox, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        invite(business, owner, phone="9825012345")
    assert mailoutbox == []


def test_a_new_invite_revokes_the_earlier_one(business, owner):
    first = invite(business, owner)
    second = invite(business, owner, role=Role.ACCOUNTANT)
    first.refresh_from_db()
    assert first.status == InviteStatus.REVOKED
    with pytest.raises(services.InviteInvalid) as caught:
        services.preview_invite(first.token)
    assert caught.value.code == "invite_revoked"
    assert services.preview_invite(second.token) == second


def test_cannot_invite_an_active_member(business, owner, sita):
    make_member(business, Role.ACCOUNTANT, user=sita)
    with pytest.raises(ConflictError) as caught:
        invite(business, owner, phone="9825012345")
    assert caught.value.code == "already_member"


def test_accept_creates_the_membership(business, owner, sita):
    created = invite(business, owner, role=Role.STORE_STAFF)
    membership = services.accept_invite(user=sita, token=created.token)
    assert (membership.business, membership.user, membership.role) == (
        business,
        sita,
        Role.STORE_STAFF,
    )
    created.refresh_from_db()
    assert created.status == InviteStatus.ACCEPTED
    assert created.accepted_by == sita and created.accepted_at is not None


def test_accept_matches_phone(business, owner, sita):
    created = invite(business, owner, phone="+91 98250 12345")
    assert services.accept_invite(user=sita, token=created.token).user == sita


def test_accept_matches_email_in_any_case(business, owner):
    user = make_user(email="sita@example.com")
    created = invite(business, owner, email="SITA@example.com")
    assert services.accept_invite(user=user, token=created.token).user == user


def test_only_the_invited_person_can_accept(business, owner):
    stranger = make_user(email="someone.else@example.com")
    created = invite(business, owner)
    with pytest.raises(BusinessRuleError) as caught:
        services.accept_invite(user=stranger, token=created.token)
    assert caught.value.code == "invite_wrong_account"
    assert not Membership.objects.filter(user=stranger).exists()


def test_invite_works_once(business, owner, sita):
    created = invite(business, owner)
    services.accept_invite(user=sita, token=created.token)
    with pytest.raises(services.InviteInvalid) as caught:
        services.accept_invite(user=sita, token=created.token)
    assert caught.value.code == "invite_used"


def test_expired_invite(business, owner, sita):
    created = invite(business, owner)
    with freeze_time(timezone.now() + timedelta(days=7, minutes=1)):
        with pytest.raises(services.InviteInvalid) as caught:
            services.accept_invite(user=sita, token=created.token)
        assert caught.value.code == "invite_expired"
        assert services.display_status(created) == InviteStatus.EXPIRED


def test_expiry_in_the_database_wins_over_the_token(business, owner, sita):
    created = invite(business, owner)
    Invite.objects.filter(pk=created.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(services.InviteInvalid) as caught:
        services.accept_invite(user=sita, token=created.token)
    assert caught.value.code == "invite_expired"


@pytest.mark.parametrize(
    "tamper",
    [
        lambda token: token[:-1] + ("A" if token[-1] != "A" else "B"),
        lambda token: "x" + token,
        lambda token: "",
        # Correctly signed, but with another purpose (salt): e.g. a token from elsewhere.
        lambda token: signing.dumps(
            {"invite": signing.loads(token, salt=services.INVITE_SALT)["invite"]}
        ),
    ],
)
def test_tampered_token(business, owner, sita, tamper):
    created = invite(business, owner)
    with pytest.raises(services.InviteInvalid) as caught:
        services.accept_invite(user=sita, token=tamper(created.token))
    assert caught.value.code == "invite_invalid"


def test_revoked_invite(business, owner, sita):
    created = invite(business, owner)
    services.revoke_invite(created, user=owner)
    with pytest.raises(services.InviteInvalid) as caught:
        services.accept_invite(user=sita, token=created.token)
    assert caught.value.code == "invite_revoked"
    with pytest.raises(BusinessRuleError):
        services.revoke_invite(created, user=owner)  # only pending invites


def test_invite_to_an_inactive_business(business, owner, sita):
    created = invite(business, owner)
    business.is_active = False
    business.save()
    with pytest.raises(services.InviteInvalid):
        services.accept_invite(user=sita, token=created.token)


def test_accept_reactivates_a_removed_member_with_the_new_role(business, owner, sita):
    make_member(business, Role.BILLING_STAFF, user=sita, is_active=False)
    created = invite(business, owner, role=Role.ACCOUNTANT)
    membership = services.accept_invite(user=sita, token=created.token)
    assert Membership.objects.filter(user=sita, business=business).count() == 1
    assert membership.is_active and membership.role == Role.ACCOUNTANT


def test_accept_when_already_a_member(business, owner, sita):
    created = invite(business, owner)
    make_member(business, Role.ACCOUNTANT, user=sita)  # joined another way meanwhile
    with pytest.raises(ConflictError):
        services.accept_invite(user=sita, token=created.token)
