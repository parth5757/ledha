"""Test data builders.

``TENANT_FACTORIES`` maps every tenant model that has an API endpoint to a factory. The
tenant-isolation test (tests/api/test_tenant_isolation.py) fails for an endpoint whose
model has no factory here, so every new endpoint gets covered.
"""

import itertools
from decimal import Decimal

from apps.accounts.models import User
from apps.tenancy.models import Business, Membership, Role
from tests.tenant_testapp.models import Gadget, Widget

_counter = itertools.count(1)


def unique(prefix: str) -> str:
    return f"{prefix}-{next(_counter)}"


def make_business(name: str | None = None, **fields) -> Business:
    fields.setdefault("state_code", "24")  # Gujarat
    return Business.objects.create(name=name or unique("Business"), **fields)


def make_user(username: str | None = None, **fields) -> User:
    return User.objects.create_user(username=username or unique("user"), password="pw", **fields)


def make_member(business: Business, role: str = Role.OWNER, user: User | None = None, **fields):
    user = user or make_user()
    Membership.objects.create(business=business, user=user, role=role, **fields)
    return user


class TenantFactory:
    """Builds rows of one tenant model, and valid API create payloads for it."""

    model = None

    def make(self, business: Business):
        raise NotImplementedError

    def payload(self, business: Business) -> dict:
        """A valid create/update body for this model's endpoint, inside ``business``."""
        raise NotImplementedError


class GadgetFactory(TenantFactory):
    model = Gadget

    def make(self, business):
        return Gadget.objects.create(
            business=business, name=unique("Gadget"), price=Decimal("10.00")
        )

    def payload(self, business):
        return {"name": unique("Gadget"), "price": "99.50"}


class WidgetFactory(TenantFactory):
    model = Widget

    def make(self, business):
        widget = Widget.objects.create(
            business=business, name=unique("Widget"), gadget=GadgetFactory().make(business)
        )
        widget.extras.add(GadgetFactory().make(business))
        return widget

    def payload(self, business):
        return {
            "name": unique("Widget"),
            "gadget": str(GadgetFactory().make(business).pk),
            "extras": [str(GadgetFactory().make(business).pk)],
            "quantity": "1.250",
        }


TENANT_FACTORIES: dict[type, TenantFactory] = {
    factory.model: factory for factory in (GadgetFactory(), WidgetFactory())
}
