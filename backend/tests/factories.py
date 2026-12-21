"""Test data builders.

``TENANT_FACTORIES`` maps every tenant model that has an API endpoint to a factory. The
tenant-isolation test (tests/api/test_tenant_isolation.py) fails for an endpoint whose
model has no factory here, so every new endpoint gets covered.
"""

import itertools
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from apps.accounts.models import User
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountType
from apps.tenancy.models import Business, Invite, Membership, Role
from tests.tenant_testapp.models import Gadget, Widget

_counter = itertools.count(1)


def unique(prefix: str) -> str:
    return f"{prefix}-{next(_counter)}"


def make_gstin(state_code: str = "24", pan: str = "AAACR5055K", entity: str = "1") -> str:
    """A GSTIN with a correct check character."""
    from apps.core.validators import gstin_check_char

    first_14 = f"{state_code}{pan}{entity}Z"
    return first_14 + gstin_check_char(first_14)


def make_business(name: str | None = None, **fields) -> Business:
    fields.setdefault("state_code", "24")  # Gujarat
    return Business.objects.create(name=name or unique("Business"), **fields)


def make_user(username: str | None = None, password: str = "pw", **fields) -> User:
    return User.objects.create_user(
        username=username or unique("user"), password=password, **fields
    )


def make_member(business: Business, role: str = Role.OWNER, user: User | None = None, **fields):
    user = user or make_user()
    Membership.objects.create(business=business, user=user, role=role, **fields)
    return user


def make_membership(business: Business, role: str = Role.BILLING_STAFF, **fields) -> Membership:
    user = make_user(email=f"{unique('member')}@example.com")
    return Membership.objects.create(business=business, user=user, role=role, **fields)


def make_invite(business: Business, role: str = Role.BILLING_STAFF, **fields) -> Invite:
    fields.setdefault("email", f"{unique('invitee')}@example.com")
    fields.setdefault("expires_at", timezone.now() + timedelta(days=7))
    return Invite.objects.create(business=business, role=role, **fields)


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


def make_account(business: Business, type: str = AccountType.ASSET, **fields) -> Account:
    fields.setdefault("code", unique("T"))
    fields.setdefault("name", unique("Account"))
    return Account.objects.create(business=business, type=type, **fields)


def post(business: Business, *pairs, day=None, user=None, source_type="test"):
    """Post one entry. ``pairs`` are (debit account, credit account, amount) tuples."""
    from datetime import date

    lines = []
    for debit_account, credit_account, amount in pairs:
        lines.append(ledger.Line(account=debit_account, debit=Decimal(amount)))
        lines.append(ledger.Line(account=credit_account, credit=Decimal(amount)))
    return ledger.post_journal(
        business=business,
        user=user,
        date=day or date(2026, 6, 1),
        lines=lines,
        source_type=source_type,
    )


class AccountFactory(TenantFactory):
    model = Account

    def make(self, business):
        return make_account(business)

    def payload(self, business):
        return {}


class MembershipFactory(TenantFactory):
    model = Membership

    def make(self, business):
        return make_membership(business)

    def payload(self, business):
        return {"role": Role.ACCOUNTANT}


class InviteFactory(TenantFactory):
    model = Invite

    def make(self, business):
        return make_invite(business)

    def payload(self, business):
        return {"email": f"{unique('invitee')}@example.com", "role": Role.BILLING_STAFF}


TENANT_FACTORIES: dict[type, TenantFactory] = {
    factory.model: factory
    for factory in (
        GadgetFactory(),
        WidgetFactory(),
        MembershipFactory(),
        InviteFactory(),
        AccountFactory(),
    )
}


# --- Reports -------------------------------------------------------------------------
#
# ``REPORT_FACTORIES`` maps every report view to a factory that puts data into one
# business and finds that data in a report response. The isolation test seeds two
# businesses and checks that one business's report never shows the other's data.


class ReportFactory:
    def seed(self, business: Business) -> set[str]:
        """Write data the report must show; return markers that identify it."""
        raise NotImplementedError

    def markers(self, response_json) -> set[str]:
        """The markers present in a report response."""
        raise NotImplementedError


class TrialBalanceFactory(ReportFactory):
    def seed(self, business):
        from apps.core.dates import business_today
        from apps.ledger.services import ensure_system_accounts, system_account

        ensure_system_accounts(business=business, user=None)
        account = make_account(business)
        # Today: the report's default period is this financial year up to today.
        capital = system_account(business, "capital")
        post(business, (account, capital, "100.00"), day=business_today())
        return {str(account.pk)}

    def markers(self, response_json):
        return {row["account_id"] for row in response_json["rows"]}


def _report_factories() -> dict:
    from apps.ledger.views import TrialBalanceView

    return {TrialBalanceView: TrialBalanceFactory()}


REPORT_FACTORIES = _report_factories()
