"""Weighted average costing (development plan 3.4.3). Pure functions, no database.

A stock balance is (quantity, value, avg_cost). ``value`` is kept in rupees and paise
and is the source of truth for cost; ``avg_cost`` is ``value / quantity`` to 4 places.
Keeping the value (not just the average) means the Inventory account always equals the
sum of balance values exactly (invariant I4), whatever the rounding.

Inward:  value += qty * unit_cost   ⇔  new_avg = (old_qty*old_avg + in_qty*in_cost)
                                                 / (old_qty + in_qty)
Outward: the movement takes value * out_qty / old_qty (all of it when stock reaches 0),
         so the average stays the same. That amount is the cost of goods sold.

Negative stock (only when the business allows it):
- Outward below zero is costed at the last known average (or ``fallback_cost`` when
  there is none), and the balance value becomes quantity * that cost.
- When stock comes back above zero, the balance is reset to quantity * incoming cost.
  The difference between that and what the movements added is the movement's
  ``variance``: the caller posts it (Inventory against Stock Adjustment, or COGS).

A movement's effect on the Inventory account is ``value + variance``.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal("0")
CENT = Decimal("0.01")
COST_PLACES = Decimal("0.0001")
QUANTITY_PLACES = Decimal("0.001")


def money(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def cost(amount: Decimal) -> Decimal:
    return amount.quantize(COST_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class StockState:
    quantity: Decimal = ZERO
    value: Decimal = ZERO
    avg_cost: Decimal = ZERO  # last known average; kept when the quantity is 0 or below


@dataclass(frozen=True)
class Effect:
    after: StockState
    value: Decimal  # value the movement adds to stock (negative for outward)
    unit_cost: Decimal  # cost per unit of this movement, ≥ 0
    variance: Decimal  # extra change in stock value (negative-stock true-up)

    @property
    def inventory_change(self) -> Decimal:
        return self.value + self.variance


def apply(
    state: StockState,
    quantity: Decimal,
    *,
    unit_cost: Decimal | None = None,
    value: Decimal | None = None,
    fallback_cost: Decimal = ZERO,
) -> Effect:
    """The effect of moving ``quantity`` (+ in, - out) on a balance.

    Inward needs ``unit_cost`` or ``value``. Outward uses the average unless ``value``
    (negative) is given, e.g. a transfer or a reversal at the original cost.
    """
    if quantity == 0:
        raise ValueError("A stock movement needs a non-zero quantity.")
    if value is not None and (value > 0) != (quantity > 0) and value != 0:
        raise ValueError("value must have the same sign as quantity.")
    old_qty, old_value = state.quantity, state.value
    new_qty = old_qty + quantity
    basis = state.avg_cost if state.avg_cost > 0 else fallback_cost

    if value is not None:
        moved = money(value)
    elif quantity > 0:
        if unit_cost is None or unit_cost < 0:
            raise ValueError("Inward stock needs a unit cost of 0 or more.")
        moved = money(quantity * unit_cost)
    elif new_qty == 0:
        moved = -old_value
    elif new_qty > 0:
        moved = -money(old_value * -quantity / old_qty)
    else:
        moved = money(new_qty * basis) - old_value

    raw = old_value + moved
    incoming_cost = cost(moved / quantity) if quantity > 0 else None
    if new_qty == 0:
        target = ZERO
    elif new_qty > 0 and old_qty < 0:
        target = money(new_qty * incoming_cost)  # back above zero: fresh at incoming cost
    elif new_qty > 0:
        target = max(raw, ZERO)
    else:
        target = money(new_qty * basis)
    variance = target - raw

    if new_qty > 0:
        avg = cost(target / new_qty)
    elif quantity > 0 and old_qty <= 0 and basis == 0:
        avg = incoming_cost  # first cost ever known
    else:
        avg = basis
    unit = unit_cost if (unit_cost is not None and value is None) else cost(abs(moved / quantity))
    return Effect(
        after=StockState(quantity=new_qty, value=target, avg_cost=avg),
        value=moved,
        unit_cost=cost(unit),
        variance=variance,
    )
