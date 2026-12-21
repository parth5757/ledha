"""Role changes and removing people (3.4.1). Users are never deleted."""

import pytest

from apps.accounts.models import User
from apps.audit.models import AuditLog
from apps.core.exceptions import BusinessRuleError
from apps.tenancy import services
from apps.tenancy.models import Membership, Role
from tests.factories import make_business, make_member, make_membership

pytestmark = pytest.mark.django_db


@pytest.fixture
def business():
    return make_business()


@pytest.fixture
def owner(business):
    return make_member(business, Role.OWNER)


def membership_of(user, business):
    return Membership.objects.get(user=user, business=business)


def test_change_role_is_audited(business, owner):
    staff = make_membership(business, Role.BILLING_STAFF)
    services.change_role(staff, user=owner, role=Role.ACCOUNTANT)
    staff.refresh_from_db()
    assert staff.role == Role.ACCOUNTANT
    entry = AuditLog.objects.get(model="tenancy.Membership", object_id=str(staff.pk))
    assert (entry.before["role"], entry.after["role"], entry.user) == (
        Role.BILLING_STAFF,
        Role.ACCOUNTANT,
        owner,
    )


def test_cannot_change_own_role(business, owner):
    with pytest.raises(BusinessRuleError) as caught:
        services.change_role(membership_of(owner, business), user=owner, role=Role.ACCOUNTANT)
    assert caught.value.code == "own_role"


def test_owner_can_demote_another_owner(business, owner):
    partner = make_membership(business, Role.OWNER)
    services.change_role(partner, user=owner, role=Role.ACCOUNTANT)
    partner.refresh_from_db()
    assert partner.role == Role.ACCOUNTANT


def test_deactivate_keeps_the_user_and_the_history(business, owner):
    staff = make_membership(business)
    services.deactivate_membership(staff, user=owner)
    staff.refresh_from_db()
    assert staff.is_active is False
    assert User.objects.filter(pk=staff.user_id, is_active=True).exists()
    assert AuditLog.objects.filter(model="tenancy.Membership", object_id=str(staff.pk)).exists()


def test_reactivate(business, owner):
    staff = make_membership(business, is_active=False)
    services.reactivate_membership(staff, user=owner)
    staff.refresh_from_db()
    assert staff.is_active is True


def test_last_owner_cannot_leave(business, owner):
    with pytest.raises(BusinessRuleError) as caught:
        services.deactivate_membership(membership_of(owner, business), user=owner)
    assert caught.value.code == "last_owner"
    assert membership_of(owner, business).is_active


def test_an_owner_can_leave_when_another_owner_remains(business, owner):
    make_membership(business, Role.OWNER)
    services.deactivate_membership(membership_of(owner, business), user=owner)
    assert not membership_of(owner, business).is_active


def test_inactive_owners_do_not_count(business, owner):
    partner = make_membership(business, Role.OWNER, is_active=False)
    with pytest.raises(BusinessRuleError):
        services.deactivate_membership(membership_of(owner, business), user=owner)
    assert partner.is_active is False


def test_deactivating_a_user_account_does_not_leave_an_owner(business, owner):
    """An owner whose user account is disabled does not count as an owner."""
    partner = make_membership(business, Role.OWNER)
    User.objects.filter(pk=partner.user_id).update(is_active=False)
    with pytest.raises(BusinessRuleError):
        services.deactivate_membership(membership_of(owner, business), user=owner)


def test_other_businesses_are_not_affected(business, owner):
    other = make_business()
    make_member(other, Role.OWNER, user=owner)
    staff = make_membership(business)
    services.deactivate_membership(staff, user=owner)
    assert membership_of(owner, other).is_active
