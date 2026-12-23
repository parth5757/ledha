"""Inventory services (development plan 3.4.3, R5; testing plan A2.3)."""

from datetime import date
from decimal import Decimal as D

import pytest
from django.core.exceptions import ValidationError
from freezegun import freeze_time

from apps.audit.models import AuditAction, AuditLog
from apps.catalog.models import Unit
from apps.core.exceptions import BusinessRuleError, ConflictError
from apps.inventory import documents
from apps.inventory.integrity import check_stock
from apps.inventory.models import MovementType, StockBalance, StockMovement
from apps.inventory.services import InsufficientStock, move_stock
from apps.ledger.integrity import check_ledger
from apps.ledger.models import JournalEntry
from apps.ledger.services import system_account
from apps.tenancy.services import create_business
from tests.conftest import run_commit_checks
from tests.factories import make_business, make_product, make_stock, make_user, make_warehouse

pytestmark = pytest.mark.django_db

DAY = date(2026, 12, 1)


@pytest.fixture
def user():
    return make_user()


@pytest.fixture
def shop(user):
    with freeze_time("2026-12-22 06:00:00"):
        return create_business(user=user, name="Shop", state_code="24")


@pytest.fixture
def main(shop):
    return shop.warehouse_set.get(is_default=True)


@pytest.fixture
def godown(shop):
    return make_warehouse(shop, name="Godown")


@pytest.fixture
def salt(shop):
    pcs = Unit.objects.get(business=shop, symbol="Pcs")
    return make_product(shop, name="Tata Salt 1kg", unit=pcs, purchase_price=D("20"))


def balance(product, warehouse) -> StockBalance:
    return StockBalance.objects.get(product=product, warehouse=warehouse)


def move(product, warehouse, quantity, unit_cost=None, **kwargs):
    return move_stock(
        product=product,
        warehouse=warehouse,
        quantity=D(quantity),
        unit_cost=None if unit_cost is None else D(unit_cost),
        movement_type=kwargs.pop("movement_type", MovementType.ADJUSTMENT),
        date=DAY,
        source_type="test",
        **kwargs,
    )


def healthy(business):
    run_commit_checks()
    assert check_ledger(business) == []
    assert check_stock(business) == []


def entry_lines(entry) -> dict:
    return {line.account.system_key: (line.debit, line.credit) for line in entry.lines.all()}


def inventory_balance(business) -> D:
    account = system_account(business, "inventory")
    lines = account.lines.all()
    return sum((line.debit - line.credit for line in lines), D(0))


# --- move_stock ----------------------------------------------------------------------


def test_move_stock_records_the_movement_and_the_balance(salt, main, user):
    move(salt, main, "10", "100", user=user)
    movement = move(salt, main, "-4")
    assert (movement.quantity, movement.value, movement.unit_cost) == (D(-4), D("-400.00"), D(100))
    assert (movement.quantity_after, movement.avg_cost_after) == (D(6), D(100))
    stock = balance(salt, main)
    assert (stock.quantity, stock.value, stock.avg_cost) == (D(6), D("600.00"), D(100))


def test_stock_cannot_go_negative_by_default(salt, main):
    move(salt, main, "3", "10")
    with pytest.raises(InsufficientStock) as caught:
        move(salt, main, "-5", field="lines[0].quantity")
    assert caught.value.code == "insufficient_stock"
    assert caught.value.message == "Only 3 Pcs of Tata Salt 1kg in Main."
    assert "lines[0].quantity" in caught.value.fields
    assert balance(salt, main).quantity == D(3)
    assert StockMovement.objects.filter(product=salt).count() == 1


def test_negative_stock_when_the_business_allows_it(shop, salt, main):
    shop.allow_negative_stock = True
    shop.save()
    move(salt, main, "2", "50")
    move(salt, main, "-5")
    assert balance(salt, main).quantity == D(-3)
    inward = move(salt, main, "10", "60")
    assert inward.cost_variance == D("-30.00")
    assert balance(salt, main).value == D("420.00")


def test_switching_negative_stock_off_still_lets_stock_come_in(shop, salt, main):
    shop.allow_negative_stock = True
    shop.save()
    move(salt, main, "-5", movement_type=MovementType.SALE)
    shop.allow_negative_stock = False
    shop.save()
    move(salt, main, "2", "20")  # still -3, but rising: allowed
    assert balance(salt, main).quantity == D(-3)
    with pytest.raises(InsufficientStock) as caught:
        move(salt, main, "-1", movement_type=MovementType.SALE)
    assert caught.value.message == "Only 0 Pcs of Tata Salt 1kg in Main."


def test_services_have_no_stock(shop, main):
    service = make_product(shop, is_service=True, hsn_code="998314")
    with pytest.raises(BusinessRuleError) as caught:
        move(service, main, "1", "1")
    assert caught.value.code == "service_has_no_stock"


@pytest.mark.parametrize(
    ("quantity", "unit_cost", "error"),
    [
        (1.5, D(1), TypeError),  # never float (R2)
        (D(1), 1.5, TypeError),
        (D("1.0005"), D(1), ValueError),  # more than 3 places
        (D(1), D("1.00001"), ValueError),
    ],
)
def test_bad_numbers(salt, main, quantity, unit_cost, error):
    with pytest.raises(error):
        move_stock(
            product=salt,
            warehouse=main,
            quantity=quantity,
            unit_cost=unit_cost,
            movement_type=MovementType.ADJUSTMENT,
            date=DAY,
            source_type="test",
        )


def test_another_business_warehouse_is_refused(salt):
    with pytest.raises(ValueError):
        move(salt, make_warehouse(make_business()), "1", "1")


def test_movements_are_never_changed(salt, main):
    movement = move(salt, main, "1", "1")
    with pytest.raises(RuntimeError):
        movement.save()
    with pytest.raises(RuntimeError):
        movement.delete()


# --- Opening stock (A2.3) ------------------------------------------------------------


def test_opening_stock_creates_movement_and_opening_balance_entry(shop, salt, main, user):
    movement = documents.set_opening_stock(
        product=salt, warehouse=main, quantity=D(50), unit_cost=D("18.50"), user=user
    )
    assert movement.movement_type == MovementType.OPENING
    assert movement.date == date(2026, 4, 1)  # first day of the books
    entry = JournalEntry.objects.get(source_type="inventory.opening_stock", source_id=salt.pk)
    lines = entry_lines(entry)
    assert lines == {
        "inventory": (D("925.00"), D(0)),
        "opening_balance_equity": (D(0), D("925.00")),
    }
    assert AuditLog.objects.filter(
        model="inventory.StockMovement", action=AuditAction.CREATE, user=user
    ).exists()
    healthy(shop)


def test_opening_stock_only_once_and_before_other_movements(shop, salt, main, godown, user):
    documents.set_opening_stock(
        product=salt, warehouse=main, quantity=D(5), unit_cost=D(1), user=user
    )
    with pytest.raises(ConflictError) as caught:
        documents.set_opening_stock(
            product=salt, warehouse=main, quantity=D(5), unit_cost=D(1), user=user
        )
    assert caught.value.code == "stock_already_moved"
    # Another warehouse is fine.
    documents.set_opening_stock(
        product=salt, warehouse=godown, quantity=D(2), unit_cost=D(1), user=user
    )


def test_opening_stock_at_zero_cost_posts_no_entry(shop, salt, main, user):
    documents.set_opening_stock(
        product=salt, warehouse=main, quantity=D(5), unit_cost=D(0), user=user
    )
    assert not JournalEntry.objects.filter(business=shop).exists()
    healthy(shop)


def test_deactivated_product_or_warehouse_cannot_get_opening_stock(shop, salt, main, user):
    salt.is_active = False
    salt.save()
    main_inactive = make_warehouse(shop, is_active=False)
    for warehouse, field in ((main, "product"), (main_inactive, "warehouse")):
        with pytest.raises(ValidationError) as caught:
            documents.set_opening_stock(
                product=salt, warehouse=warehouse, quantity=D(1), unit_cost=D(1), user=user
            )
        assert field in caught.value.message_dict


# --- Transfers (A2.3) ----------------------------------------------------------------


def transfer(shop, user, source, target, *lines, **extra):
    return documents.create_transfer(
        business=shop,
        user=user,
        data={
            "date": DAY,
            "from_warehouse": source,
            "to_warehouse": target,
            "lines": [{"product": p, "quantity": D(q)} for p, q in lines],
            **extra,
        },
    )


def test_transfer_keeps_total_stock_and_cost(shop, salt, main, godown, user):
    move(salt, main, "10", "100")
    move(salt, main, "10", "120")  # average 110
    before = (D(20), D("2200.00"))
    t = transfer(shop, user, main, godown, (salt, "5"))
    at_main, at_godown = balance(salt, main), balance(salt, godown)
    assert (at_main.quantity + at_godown.quantity, at_main.value + at_godown.value) == before
    assert (at_godown.quantity, at_godown.value, at_godown.avg_cost) == (D(5), D("550.00"), D(110))
    assert t.lines.get().value == D("550.00")
    assert t.journal_entry is None  # stock stays in one Inventory account
    types = set(
        StockMovement.objects.filter(source_id=t.pk).values_list("movement_type", flat=True)
    )
    assert types == {MovementType.TRANSFER_OUT, MovementType.TRANSFER_IN}
    assert AuditLog.objects.filter(model="inventory.StockTransfer", object_id=str(t.pk)).exists()


def test_transfer_into_a_warehouse_with_different_cost_averages_there(
    shop, salt, main, godown, user
):
    move(salt, main, "10", "100")
    move(salt, godown, "10", "80")
    transfer(shop, user, main, godown, (salt, "10"))
    assert balance(salt, godown).avg_cost == D(90)


def test_transfer_needs_stock_in_the_source(shop, salt, main, godown, user):
    move(salt, main, "2", "1")
    with pytest.raises(InsufficientStock) as caught:
        transfer(shop, user, main, godown, (salt, "3"))
    assert "lines[0].quantity" in caught.value.fields
    assert not StockMovement.objects.filter(movement_type=MovementType.TRANSFER_OUT).exists()


def test_transfer_validation(shop, salt, main, user):
    inactive = make_product(shop, is_active=False)
    with pytest.raises(ValidationError) as caught:
        transfer(shop, user, main, main, (salt, "1"), (salt, "1"), (inactive, "1"))
    assert set(caught.value.message_dict) == {
        "to_warehouse",
        "lines[1].product",  # same product twice
        "lines[2].product",  # deactivated (A2.3)
    }


def test_transfer_negative_true_up_is_posted(shop, salt, main, godown, user):
    shop.allow_negative_stock = True
    shop.save()
    move(salt, godown, "-3", movement_type=MovementType.SALE)  # costed at purchase price 20
    move(salt, main, "10", "30")
    t = transfer(shop, user, main, godown, (salt, "5"))
    # Godown: -3 at 20 (-60), +5 at 30 (+150) → 2 left at 30 = 60: true-up -30.
    assert balance(salt, godown).value == D("60.00")
    assert t.journal_entry is not None
    assert inventory_balance(shop) == D("-30.00")  # only the true-up has been posted here


# --- Adjustments and stock counts (A2.3) -----------------------------------------------


def adjust(shop, user, warehouse, *lines, reason="damage", may_set_cost=True, **extra):
    return documents.create_adjustment(
        business=shop,
        user=user,
        data={"date": DAY, "warehouse": warehouse, "reason": reason, "lines": list(lines), **extra},
        may_set_cost=may_set_cost,
    )


def test_loss_creates_a_journal_entry(shop, salt, main, user):
    documents.set_opening_stock(
        product=salt, warehouse=main, quantity=D(10), unit_cost=D(20), user=user
    )
    a = adjust(shop, user, main, {"product": salt, "quantity": D(-2)})
    assert a.value == D("-40.00")
    lines = entry_lines(a.journal_entry)
    assert lines == {"stock_adjustment": (D("40.00"), D(0)), "inventory": (D(0), D("40.00"))}
    assert balance(salt, main).quantity == D(8)
    assert AuditLog.objects.filter(model="inventory.StockAdjustment", object_id=str(a.pk)).exists()
    healthy(shop)


def test_gain_is_valued_at_the_average_by_default(shop, salt, main, user):
    move(salt, main, "4", "25")
    a = adjust(shop, user, main, {"product": salt, "quantity": D(2)}, reason="found")
    line = a.lines.get()
    assert (line.unit_cost, line.value) == (D(25), D("50.00"))
    lines = entry_lines(a.journal_entry)
    assert lines == {"inventory": (D("50.00"), D(0)), "stock_adjustment": (D(0), D("50.00"))}


def test_gain_without_history_uses_the_purchase_price(shop, salt, main, user):
    a = adjust(shop, user, main, {"product": salt, "quantity": D(3)}, reason="found")
    assert a.lines.get().unit_cost == D(20)


def test_only_roles_that_see_cost_may_set_it(shop, salt, main, user):
    line = {"product": salt, "quantity": D(1), "unit_cost": D(5)}
    with pytest.raises(ValidationError) as caught:
        adjust(shop, user, main, line, reason="found", may_set_cost=False)
    assert "lines[0].unit_cost" in caught.value.message_dict
    assert adjust(shop, user, main, line, reason="found").lines.get().unit_cost == D(5)


def test_stock_count_works_out_the_change(shop, salt, main, user):
    sugar = make_product(shop, name="Sugar")
    move(salt, main, "10", "20")
    move(sugar, main, "5", "40")
    a = adjust(
        shop,
        user,
        main,
        {"product": salt, "counted_quantity": D(7)},
        {"product": sugar, "counted_quantity": D(5)},
        reason="count",
    )
    salt_line, sugar_line = a.lines.order_by("id")
    assert (salt_line.quantity, salt_line.value) == (D(-3), D("-60.00"))
    assert (sugar_line.quantity, sugar_line.value) == (D(0), D(0))  # count matched
    assert balance(salt, main).quantity == D(7)
    assert StockMovement.objects.filter(source_id=a.pk).count() == 1


def test_adjustment_needs_a_reason(shop, salt, main, user):
    with pytest.raises(ValidationError) as caught:
        adjust(shop, user, main, {"product": salt, "quantity": D(1)}, reason="other")
    assert "notes" in caught.value.message_dict
    adjust(shop, user, main, {"product": salt, "quantity": D(1)}, reason="other", notes="Gift")


@pytest.mark.parametrize(
    "line",
    [
        {"quantity": D(0)},
        {},
        {"quantity": D(1), "counted_quantity": D(1)},
    ],
)
def test_adjustment_line_needs_one_quantity(shop, salt, main, user, line):
    with pytest.raises(ValidationError) as caught:
        adjust(shop, user, main, {"product": salt, **line})
    assert any(key.startswith("lines[0]") for key in caught.value.message_dict)


def test_adjustment_beyond_stock_is_refused(shop, salt, main, user):
    move(salt, main, "1", "1")
    with pytest.raises(InsufficientStock) as caught:
        adjust(shop, user, main, {"product": salt, "quantity": D(-2)})
    assert "lines[0].quantity" in caught.value.fields
    assert not JournalEntry.objects.filter(business=shop).exists()


def test_deactivated_product_old_movements_still_display(shop, salt, main, user):
    """A2.3: a deactivated product cannot go on new documents; old ones still show it."""
    movement = make_stock(shop, product=salt, warehouse=main)
    salt.is_active = False
    salt.save()
    with pytest.raises(ValidationError):
        adjust(shop, user, main, {"product": salt, "quantity": D(-1)})
    assert StockMovement.objects.get(pk=movement.pk).product.name == "Tata Salt 1kg"


def test_used_product_cannot_be_deleted(shop, salt, main, user):
    from apps.core.services import delete_object

    make_stock(shop, product=salt, warehouse=main)
    with pytest.raises(ConflictError) as caught:
        delete_object(salt, user=user)
    assert caught.value.code == "in_use"


# --- The integrity check itself (for the nightly job) ---------------------------------


def test_check_stock_finds_a_tampered_balance(shop, salt, main, user):
    documents.set_opening_stock(
        product=salt, warehouse=main, quantity=D(10), unit_cost=D(5), user=user
    )
    assert check_stock(shop) == []
    StockBalance.objects.filter(product=salt).update(quantity=D(11))  # bypassing move_stock
    problems = check_stock(shop)
    assert any(p.startswith("I3") for p in problems)
    StockBalance.objects.filter(product=salt).update(quantity=D(10), value=D("60.00"))
    problems = check_stock(shop)
    assert any(p.startswith("I4: Inventory account 50.00 != stock value 60.00") for p in problems)
    assert any("is not within" in p for p in problems)  # 10 x 5.0000 is not 60.00
