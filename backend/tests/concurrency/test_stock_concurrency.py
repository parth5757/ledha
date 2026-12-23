"""Stock under concurrency (testing plan A4), against real PostgreSQL.

Each test commits for real (``transaction=True``) and runs many threads, each on its
own database connection, released together by a barrier so they truly overlap.
"""

import threading
from datetime import date
from decimal import Decimal as D

import pytest
from django.db import connection, transaction
from freezegun import freeze_time

from apps.inventory import documents
from apps.inventory.integrity import check_stock
from apps.inventory.models import MovementType, StockBalance, StockMovement
from apps.inventory.services import InsufficientStock, move_stock
from apps.ledger.integrity import check_ledger
from apps.tenancy.services import create_business
from tests.factories import make_product, make_user, make_warehouse

pytestmark = pytest.mark.django_db(transaction=True)

DAY = date(2026, 12, 1)
TIMEOUT = 60  # seconds; a deadlock would make a thread hang or fail


def shop():
    with freeze_time("2026-12-22 06:00:00"):
        return create_business(user=make_user(), name="Shop", state_code="24")


def run_parallel(jobs) -> tuple[list, list]:
    """Run every job in its own thread at the same moment. Returns (results, errors)."""
    barrier = threading.Barrier(len(jobs))
    results, errors = [], []

    def worker(job):
        try:
            barrier.wait()
            results.append(job())
        except Exception as exc:
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(job,)) for job in jobs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=TIMEOUT)
    assert not any(thread.is_alive() for thread in threads), "threads hung (deadlock?)"
    return results, errors


def stock_in(product, warehouse, quantity, unit_cost="10"):
    with transaction.atomic():
        return move_stock(
            product=product,
            warehouse=warehouse,
            quantity=D(quantity),
            unit_cost=D(unit_cost),
            movement_type=MovementType.PURCHASE,
            date=DAY,
            source_type="test",
        )


def stock_out(product, warehouse, quantity="1"):
    with transaction.atomic():
        return move_stock(
            product=product,
            warehouse=warehouse,
            quantity=-D(quantity),
            movement_type=MovementType.SALE,
            date=DAY,
            source_type="test",
        )


def stock_problems(business) -> list[str]:
    """I3 and I9 (these tests move stock without journal entries, so not I4)."""
    return [p for p in check_stock(business) if not p.startswith("I4")]


def test_parallel_sales_never_oversell():
    """A4: 20 parallel sales of one unit, stock 10, negative stock off → exactly 10."""
    business = shop()
    product, warehouse = make_product(business), make_warehouse(business)
    stock_in(product, warehouse, "10")

    results, errors = run_parallel([lambda: stock_out(product, warehouse)] * 20)

    assert len(results) == 10
    assert len(errors) == 10 and all(isinstance(e, InsufficientStock) for e in errors)
    stock = StockBalance.objects.get(product=product, warehouse=warehouse)
    assert (stock.quantity, stock.value) == (D(0), D(0))
    quantities_after = sorted(m.quantity_after for m in results)
    assert quantities_after == [D(n) for n in range(10)]  # never below zero, no gaps
    assert stock_problems(business) == []


def test_parallel_transfers_in_both_directions_do_not_deadlock():
    """A4: transfers A→B and B→A of the same products at once → no deadlock, totals kept.

    The two directions list the products in opposite orders, the classic deadlock
    pattern if rows were locked in line order."""
    business = shop()
    a, b = make_warehouse(business, name="A"), make_warehouse(business, name="B")
    products = [make_product(business) for _ in range(3)]
    for product in products:
        stock_in(product, a, "50", "10")
        stock_in(product, b, "50", "20")

    def transfer(source, target, ordered):
        with transaction.atomic():
            return documents.create_transfer(
                business=business,
                user=None,
                data={
                    "date": DAY,
                    "from_warehouse": source,
                    "to_warehouse": target,
                    "lines": [{"product": p, "quantity": D(1)} for p in ordered],
                },
            )

    jobs = [lambda: transfer(a, b, products)] * 10 + [lambda: transfer(b, a, products[::-1])] * 10
    results, errors = run_parallel(jobs)

    assert errors == []
    assert len(results) == 20
    for product in products:
        balances = StockBalance.objects.filter(product=product)
        assert sum(x.quantity for x in balances) == D(100)
        assert sum(x.value for x in balances) == D("1500.00")  # value moves, never appears
    assert stock_problems(business) == []


def test_parallel_first_movements_share_one_balance_row():
    business = shop()
    product, warehouse = make_product(business), make_warehouse(business)

    results, errors = run_parallel([lambda: stock_in(product, warehouse, "1", "7")] * 10)

    assert errors == [] and len(results) == 10
    stock = StockBalance.objects.get(product=product, warehouse=warehouse)  # exactly one row
    assert (stock.quantity, stock.value, stock.avg_cost) == (D(10), D("70.00"), D(7))
    assert stock_problems(business) == []


def test_parallel_adjustments_keep_stock_and_books_in_step():
    """Gains and losses at once: every invariant (I1, I2, I3, I4) still holds."""
    business = shop()
    warehouse = business.warehouse_set.get(is_default=True)
    product = make_product(business, purchase_price=D("12.50"))
    documents.set_opening_stock(
        product=product, warehouse=warehouse, quantity=D(20), unit_cost=D("12.50"), user=None
    )

    def adjust(quantity):
        with transaction.atomic():
            return documents.create_adjustment(
                business=business,
                user=None,
                data={
                    "date": DAY,
                    "warehouse": warehouse,
                    "reason": "count",
                    "lines": [{"product": product, "quantity": D(quantity)}],
                },
                may_set_cost=True,
            )

    jobs = [lambda: adjust("3")] * 8 + [lambda: adjust("-2")] * 8
    _done, errors = run_parallel(jobs)

    assert errors == []
    stock = StockBalance.objects.get(product=product, warehouse=warehouse)
    assert stock.quantity == D(20 + 8 * 3 - 8 * 2)
    assert StockMovement.objects.filter(product=product).count() == 17
    assert check_stock(business) == []
    assert check_ledger(business) == []
