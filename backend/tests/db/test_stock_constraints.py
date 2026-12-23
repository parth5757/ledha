"""Database guarantees for stock (inventory/0002, 0003): they hold even when code
bypasses move_stock."""

from datetime import date
from decimal import Decimal as D

import pytest
from django.db import IntegrityError, connection, transaction

from apps.inventory.models import MovementType, StockBalance, StockMovement
from tests.factories import make_business, make_product, make_stock, make_warehouse

pytestmark = pytest.mark.django_db


def refused(action) -> IntegrityError:
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        action()
    return caught.value


def raw_movement(business, product, warehouse, quantity=D(1)):
    return StockMovement.objects.create(
        business=business,
        product=product,
        warehouse=warehouse,
        date=date(2026, 6, 1),
        movement_type=MovementType.ADJUSTMENT,
        quantity=quantity,
        unit_cost=D(1),
        value=quantity,
        quantity_after=quantity,
        avg_cost_after=D(1),
        source_type="test",
    )


def test_movements_cannot_be_updated_or_deleted():
    movement = make_stock(make_business())
    for action in (
        lambda: StockMovement.objects.filter(pk=movement.pk).update(quantity=D(99)),
        lambda: StockMovement.objects.filter(pk=movement.pk).delete(),
    ):
        assert "cannot be changed or deleted" in str(refused(action))

    def raw_sql():
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM inventory_stockmovement WHERE id = %s", [movement.pk])

    refused(raw_sql)
    assert StockMovement.objects.filter(pk=movement.pk, quantity=D(10)).exists()


def test_movement_must_match_its_product_and_warehouse_business():
    business, other = make_business(), make_business()
    product, warehouse = make_product(business), make_warehouse(business)
    for p, w in ((make_product(other), warehouse), (product, make_warehouse(other))):
        assert "does not match" in str(refused(lambda p=p, w=w: raw_movement(business, p, w)))


def test_balance_must_match_its_product_and_warehouse_business():
    business, other = make_business(), make_business()
    refused(
        lambda: StockBalance.objects.create(
            business=business, product=make_product(other), warehouse=make_warehouse(business)
        )
    )


def test_movement_quantity_cannot_be_zero():
    business = make_business()
    refused(lambda: raw_movement(business, make_product(business), make_warehouse(business), D(0)))


def test_empty_balance_has_no_value():
    business = make_business()
    refused(
        lambda: StockBalance.objects.create(
            business=business,
            product=make_product(business),
            warehouse=make_warehouse(business),
            quantity=D(0),
            value=D("1.00"),
        )
    )


def test_one_balance_per_product_and_warehouse():
    movement = make_stock(make_business())
    refused(
        lambda: StockBalance.objects.create(
            business=movement.business, product=movement.product, warehouse=movement.warehouse
        )
    )
