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
from apps.catalog.models import Category, Product, Unit
from apps.inventory.models import (
    MovementType,
    StockAdjustment,
    StockBalance,
    StockMovement,
    StockTransfer,
    Warehouse,
)
from apps.ledger import services as ledger
from apps.ledger.models import Account, AccountType
from apps.parties.models import Party, PartyType
from apps.reference.models import TaxKind, TaxRate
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


def gst_rate(percent: str = "18", kind: str = TaxKind.TAXABLE) -> TaxRate:
    """A seeded GST rate that is in effect today."""
    from apps.core.dates import business_today

    return TaxRate.objects.in_effect(business_today()).get(
        kind=kind, rate=Decimal(percent), cess_rate=0
    )


def make_category(business: Business, **fields) -> Category:
    fields.setdefault("name", unique("Category"))
    return Category.objects.create(business=business, **fields)


def make_unit(business: Business, **fields) -> Unit:
    fields.setdefault("name", unique("Unit"))
    fields.setdefault("symbol", unique("u"))
    fields.setdefault("uqc_id", "NOS")
    return Unit.objects.create(business=business, **fields)


def make_product(business: Business, **fields) -> Product:
    fields.setdefault("name", unique("Product"))
    if "unit" not in fields:
        fields["unit"] = make_unit(business)
    if "tax_rate" not in fields:
        fields["tax_rate"] = gst_rate()
    return Product.objects.create(business=business, **fields)


def make_warehouse(business: Business, **fields) -> Warehouse:
    fields.setdefault("name", unique("Godown"))
    return Warehouse.objects.create(business=business, **fields)


def make_party(business: Business, type: str = PartyType.CUSTOMER, user=None, **fields) -> Party:
    """Through the service, so the party gets its ledger account (and opening entry)."""
    from apps.parties.services import create_party

    fields.setdefault("name", unique("Party"))
    return create_party(business=business, user=user, data={"type": type, **fields})


class PartyFactory(TenantFactory):
    model = Party

    def make(self, business):
        return make_party(business)

    def payload(self, business):
        return {"type": PartyType.CUSTOMER, "name": unique("Customer"), "phone": "9825012345"}


class CategoryFactory(TenantFactory):
    model = Category

    def make(self, business):
        return make_category(business)

    def payload(self, business):
        return {"name": unique("Category"), "parent": str(make_category(business).pk)}


class UnitFactory(TenantFactory):
    model = Unit

    def make(self, business):
        return make_unit(business)

    def payload(self, business):
        return {"name": unique("Unit"), "symbol": unique("u"), "uqc": "KGS"}


class ProductFactory(TenantFactory):
    model = Product

    def make(self, business):
        return make_product(business)

    def payload(self, business):
        return {
            "name": unique("Product"),
            "unit": str(make_unit(business).pk),
            "category": str(make_category(business).pk),
            "tax_rate": gst_rate().pk,
            "sale_price": "10.00",
        }


class WarehouseFactory(TenantFactory):
    model = Warehouse

    def make(self, business):
        return make_warehouse(business)

    def payload(self, business):
        return {"name": unique("Godown"), "address": "Station Road"}


def make_stock(
    business: Business,
    product: Product | None = None,
    warehouse: Warehouse | None = None,
    quantity="10",
    unit_cost="10.00",
    **fields,
) -> StockMovement:
    """Put stock in through move_stock (an opening movement, no journal entry)."""
    from datetime import date

    from apps.inventory.services import move_stock

    return move_stock(
        product=product or make_product(business),
        warehouse=warehouse or make_warehouse(business),
        quantity=Decimal(quantity),
        unit_cost=Decimal(unit_cost),
        movement_type=fields.pop("movement_type", MovementType.OPENING),
        date=fields.pop("date", date(2026, 6, 1)),
        source_type=fields.pop("source_type", "test"),
        **fields,
    )


class StockBalanceFactory(TenantFactory):
    model = StockBalance

    def make(self, business):
        movement = make_stock(business)
        return StockBalance.objects.get(product=movement.product, warehouse=movement.warehouse)

    def payload(self, business):
        return {}


class StockMovementFactory(TenantFactory):
    model = StockMovement

    def make(self, business):
        return make_stock(business)

    def payload(self, business):
        return {}


class StockTransferFactory(TenantFactory):
    model = StockTransfer

    def make(self, business):
        from apps.inventory.documents import create_transfer

        return create_transfer(business=business, user=None, data=self._data(business))

    def _data(self, business):
        from datetime import date

        movement = make_stock(business)
        return {
            "date": date(2026, 6, 2),
            "from_warehouse": movement.warehouse,
            "to_warehouse": make_warehouse(business),
            "lines": [{"product": movement.product, "quantity": Decimal("1")}],
        }

    def payload(self, business):
        data = self._data(business)
        return {
            "from_warehouse": str(data["from_warehouse"].pk),
            "to_warehouse": str(data["to_warehouse"].pk),
            "lines": [{"product": str(data["lines"][0]["product"].pk), "quantity": "1"}],
        }


class StockAdjustmentFactory(TenantFactory):
    model = StockAdjustment

    def make(self, business):
        from datetime import date

        from apps.inventory.documents import create_adjustment

        ledger.ensure_system_accounts(business=business, user=None)
        movement = make_stock(business)
        return create_adjustment(
            business=business,
            user=None,
            data={
                "date": date(2026, 6, 2),
                "warehouse": movement.warehouse,
                "reason": "damage",
                "lines": [{"product": movement.product, "quantity": Decimal("-1")}],
            },
            may_set_cost=True,
        )

    def payload(self, business):
        ledger.ensure_system_accounts(business=business, user=None)
        movement = make_stock(business)
        return {
            "warehouse": str(movement.warehouse.pk),
            "reason": "damage",
            "lines": [{"product": str(movement.product.pk), "quantity": "-1"}],
        }


TENANT_FACTORIES: dict[type, TenantFactory] = {
    factory.model: factory
    for factory in (
        GadgetFactory(),
        WidgetFactory(),
        MembershipFactory(),
        InviteFactory(),
        AccountFactory(),
        CategoryFactory(),
        UnitFactory(),
        ProductFactory(),
        WarehouseFactory(),
        PartyFactory(),
        StockBalanceFactory(),
        StockMovementFactory(),
        StockTransferFactory(),
        StockAdjustmentFactory(),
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
