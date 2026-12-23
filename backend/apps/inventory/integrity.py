"""Stock invariants (testing plan A3), used by tests now and the nightly job later.

I3: for every (product, warehouse), StockBalance.quantity = sum of its movements.
I4: the Inventory account balance = sum of stock values, exactly (every movement's
    value and true-up is posted). And for each balance, quantity x average cost is
    within Rs 1 of its value. The average is rounded to 4 places, so a balance can be
    off by up to quantity x Rs 0.00005; above 20,000 units that bound is used instead
    of Rs 1. (Summed over a whole business these roundings can exceed Rs 1 without
    anything being wrong, so the check is per balance.)
I9 (stock part): no movement or balance belongs to another business than its product
    and warehouse.
"""

from decimal import Decimal

from django.db.models import F, Q, Sum

from apps.ledger.models import JournalLine

from .models import StockBalance, StockMovement

TOLERANCE = Decimal("1.00")
AVG_ROUNDING = Decimal("0.00005")  # half of the 4th decimal place of avg_cost


def check_stock(business) -> list[str]:
    problems: list[str] = []
    sums = {
        (row["product_id"], row["warehouse_id"]): row["total"]
        for row in StockMovement.objects.for_business(business)
        .values("product_id", "warehouse_id")
        .annotate(total=Sum("quantity"))
    }
    balances = {
        (b.product_id, b.warehouse_id): b for b in StockBalance.objects.for_business(business)
    }
    for key in sums.keys() | balances.keys():
        moved = sums.get(key, Decimal(0))
        balance = balances.get(key)
        held = balance.quantity if balance else Decimal(0)
        if moved != held:
            problems.append(f"I3: product {key[0]} in {key[1]}: balance {held}, movements {moved}")

    stock_value = sum((b.value for b in balances.values()), Decimal(0))
    ledger = (
        JournalLine.objects.for_business(business)
        .filter(account__system_key="inventory")
        .aggregate(debit=Sum("debit", default=0), credit=Sum("credit", default=0))
    )
    inventory_account = ledger["debit"] - ledger["credit"]
    if inventory_account != stock_value:
        problems.append(f"I4: Inventory account {inventory_account} != stock value {stock_value}")
    for key, b in balances.items():
        allowed = max(TOLERANCE, abs(b.quantity) * AVG_ROUNDING)
        if abs(b.quantity * b.avg_cost - b.value) > allowed:
            problems.append(
                f"I4: product {key[0]} in {key[1]}: {b.quantity} x {b.avg_cost} "
                f"is not within {allowed} of its value {b.value}"
            )

    for model in (StockMovement, StockBalance):
        mismatched = model.objects.filter(
            Q(business=business)
            & (~Q(product__business=F("business")) | ~Q(warehouse__business=F("business")))
        )
        for row in mismatched:
            problems.append(f"I9: {model.__name__} {row.pk} does not match its product/warehouse")
    return problems
