"""Stock invariants, property-based (testing plan A3: I3 and I4, with I1 and I2).

Hypothesis generates random sequences of opening stock, adjustments, stock counts and
transfers over 3 products and 3 warehouses, switching negative stock on and off. A
shadow model predicts every quantity and whether each operation must succeed. After
every operation:
- I3: each balance's quantity = the sum of its movements (and = the shadow model);
- I4: the Inventory account = the sum of stock values exactly, and = the sum of
  quantity x average cost within Rs 1;
- I1/I2: every journal entry and the whole ledger balance (also at COMMIT);
- a refused operation changes nothing.

Later tasks add purchases, sales and returns here.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from functools import partial

from freezegun import freeze_time
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from hypothesis.extra.django import TestCase

from apps.core.exceptions import ConflictError
from apps.inventory import documents
from apps.inventory.integrity import check_stock
from apps.inventory.models import StockBalance, StockMovement
from apps.inventory.services import InsufficientStock
from apps.ledger.integrity import check_ledger
from apps.ledger.models import JournalEntry
from apps.tenancy.services import create_business
from tests.conftest import run_commit_checks
from tests.factories import make_product, make_user, make_warehouse

N = 3
quantities = st.decimals(min_value=Decimal("0.001"), max_value=Decimal("500"), places=3)
costs = st.decimals(min_value=Decimal("0"), max_value=Decimal("5000"), places=2)
days = st.dates(min_value=date(2026, 4, 1), max_value=date(2027, 3, 31))
index = st.integers(0, N - 1)
signed = st.tuples(st.booleans(), quantities).map(lambda t: t[1] if t[0] else -t[1])


def lines_of(quantity_strategy):
    return st.lists(
        st.tuples(index, quantity_strategy), min_size=1, max_size=N, unique_by=lambda t: t[0]
    )


operations = st.lists(
    st.one_of(
        st.tuples(st.just("opening"), index, index, quantities, costs),
        st.tuples(st.just("adjust"), index, lines_of(signed), days),
        st.tuples(
            st.just("count"),
            index,
            lines_of(st.decimals(min_value=Decimal("0"), max_value=Decimal("500"), places=3)),
            days,
        ),
        st.tuples(st.just("transfer"), index, index, lines_of(quantities), days),
        st.tuples(st.just("negative"), st.booleans()),
    ),
    min_size=1,
    max_size=15,
)

SETTINGS = settings(
    max_examples=50,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.too_slow],
)


class StockInvariantTests(TestCase):
    def counts(self):
        return (
            StockMovement.objects.count(),
            JournalEntry.objects.count(),
            StockBalance.objects.exclude(quantity=0).count(),
        )

    def assert_healthy(self, business, products, warehouses, shadow):
        run_commit_checks()
        self.assertEqual(check_stock(business), [])
        self.assertEqual(check_ledger(business), [])
        held = {
            (b.product_id, b.warehouse_id): b.quantity
            for b in StockBalance.objects.filter(business=business)
        }
        for p in products:
            for w in warehouses:
                self.assertEqual(held.get((p.pk, w.pk), Decimal(0)), shadow[(p.pk, w.pk)])

    @SETTINGS
    @given(ops=operations, allow_negative=st.booleans())
    # Always run: a warehouse sold short (at the purchase price, 12.50) gets stock back
    # by a transfer at another cost (50): the transfer must post the true-up.
    @example(
        ops=[
            ("opening", 1, 0, Decimal("10"), Decimal("50")),
            ("adjust", 1, [(1, Decimal("-3"))], date(2026, 6, 1)),
            ("transfer", 0, 1, [(1, Decimal("5"))], date(2026, 6, 2)),
        ],
        allow_negative=True,
    )
    # Found by hypothesis: stock still negative after the setting is switched off may
    # be topped up.
    @example(
        ops=[
            ("adjust", 1, [(0, Decimal("-0.002"))], date(2026, 4, 1)),
            ("negative", False),
            ("adjust", 1, [(0, Decimal("0.001"))], date(2026, 4, 1)),
        ],
        allow_negative=True,
    )
    def test_stock_invariants_hold(self, ops, allow_negative):
        # Everything is built inside the example: each example's database changes are
        # rolled back, so no state may carry over from one example to the next.
        with freeze_time("2026-12-22 06:00:00"):
            business = create_business(
                user=make_user(),
                name="Shop",
                state_code="24",
                allow_negative_stock=allow_negative,
            )
        products = [
            make_product(business, purchase_price=Decimal(price)) for price in ("0", "12.50", "99")
        ]
        warehouses = [business.warehouse_set.get(is_default=True)] + [
            make_warehouse(business) for _ in range(N - 1)
        ]
        shadow = defaultdict(Decimal)
        moved = set()

        def short(pairs):
            """Would any outward change among these (key, change) leave stock below
            zero? Stock coming in is never refused, even into stock that is still
            negative (after negative stock was switched off)."""
            return not business.allow_negative_stock and any(
                change < 0 and shadow[key] + change < 0 for key, change in pairs
            )

        for op in ops:
            before = self.counts()
            kind = op[0]
            if kind == "negative":
                business.allow_negative_stock = op[1]
                business.save(update_fields=["allow_negative_stock"])
                continue

            if kind == "opening":
                _, p, w, quantity, unit_cost = op
                key = (products[p].pk, warehouses[w].pk)
                call = partial(
                    documents.set_opening_stock,
                    product=products[p],
                    warehouse=warehouses[w],
                    quantity=quantity,
                    unit_cost=unit_cost,
                    user=None,
                )
                expected_error = ConflictError if key in moved else None
                changes = [(key, quantity)]

            elif kind in ("adjust", "count"):
                _, w, lines, day = op
                field = "quantity" if kind == "adjust" else "counted_quantity"
                changes = [
                    (
                        (products[p].pk, warehouses[w].pk),
                        q if kind == "adjust" else q - shadow[(products[p].pk, warehouses[w].pk)],
                    )
                    for p, q in lines
                ]
                call = partial(
                    documents.create_adjustment,
                    business=business,
                    user=None,
                    may_set_cost=True,
                    data={
                        "date": day,
                        "warehouse": warehouses[w],
                        "reason": "count" if kind == "count" else "damage",
                        "lines": [{"product": products[p], field: q} for p, q in lines],
                    },
                )
                expected_error = InsufficientStock if short(changes) else None
                changes = [c for c in changes if c[1] != 0]

            else:  # transfer
                _, source, target, lines, day = op
                if source == target:
                    continue
                changes = []
                for p, q in lines:
                    changes += [
                        ((products[p].pk, warehouses[source].pk), -q),
                        ((products[p].pk, warehouses[target].pk), q),
                    ]
                outs = [c for c in changes if c[1] < 0]
                call = partial(
                    documents.create_transfer,
                    business=business,
                    user=None,
                    data={
                        "date": day,
                        "from_warehouse": warehouses[source],
                        "to_warehouse": warehouses[target],
                        "lines": [{"product": products[p], "quantity": q} for p, q in lines],
                    },
                )
                expected_error = InsufficientStock if short(outs) else None

            if expected_error:
                with self.assertRaises(expected_error):
                    call()
                self.assertEqual(self.counts(), before)  # nothing written
            else:
                call()
                for key, change in changes:
                    shadow[key] += change
                    moved.add(key)
            self.assert_healthy(business, products, warehouses, shadow)
