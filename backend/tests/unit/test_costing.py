"""Weighted average cost (testing plan A1.2) and the negative-stock rules."""

from decimal import Decimal as D

import pytest

from apps.inventory.costing import StockState, apply


def run(*steps, start=None, fallback=D(0)):
    """Apply (quantity, unit_cost or None) steps; return the effects."""
    state, effects = start or StockState(), []
    for quantity, unit_cost in steps:
        effect = apply(
            state, D(quantity), unit_cost=unit_cost and D(unit_cost), fallback_cost=fallback
        )
        effects.append(effect)
        state = effect.after
    return effects


def test_a1_2_weighted_average():
    """In 10 @ 100, in 10 @ 120 → avg 110; out 5 → cost 550, avg stays 110."""
    first, second, out = run(("10", "100"), ("10", "120"), ("-5", None))
    assert second.after == StockState(D(20), D("2200.00"), D("110.0000"))
    assert out.value == D("-550.00")
    assert out.unit_cost == D("110.0000")
    assert out.after == StockState(D(15), D("1650.00"), D("110.0000"))
    assert all(e.variance == 0 for e in (first, second, out))


def test_last_unit_takes_all_remaining_value():
    # 3 @ 10.01 = 30.03; outs of 1 at 10.01 each would leave a rounding crumb otherwise.
    _in, a, b, c = run(("3", "10.01"), ("-1", None), ("-1", None), ("-1", None))
    assert a.value + b.value + c.value == D("-30.03")
    assert c.after == StockState(D(0), D(0), D("10.0100"))


def test_proportional_rounding_keeps_value_consistent():
    _in, _in2, out = run(("3", "1"), ("1", "2"), ("-1", None))  # 4 units worth 5.00
    assert out.value == D("-1.25")
    assert out.after.value == D("3.75") and out.after.avg_cost == D("1.2500")


def test_fractional_quantities():
    _in, out = run(("2.500", "40"), ("-0.750", None))
    assert out.value == D("-30.00")
    assert out.after.quantity == D("1.750")


def test_value_override_moves_an_exact_amount():
    state = StockState(D(10), D("100.00"), D("10.0000"))
    inward = apply(state, D(4), value=D("50.00"))  # a transfer in at another warehouse's cost
    assert inward.after == StockState(D(14), D("150.00"), D("10.7143"))
    outward = apply(inward.after, D(-4), value=D("-50.00"))  # a reversal at the original cost
    assert outward.after.value == D("100.00") and outward.variance == 0


def test_zero_cost_stock():
    (inward,) = run(("5", "0"))
    assert inward.after == StockState(D(5), D(0), D(0))


# --- Negative stock (only when the business allows it) -------------------------------


def test_selling_below_zero_uses_the_last_average():
    _in, out = run(("2", "50"), ("-5", None))
    assert out.value == D("-250.00")  # 2 at 50 from stock, 3 more at 50
    assert out.after == StockState(D(-3), D("-150.00"), D("50.0000"))
    assert out.variance == 0


def test_with_no_history_the_fallback_cost_is_used():
    (out,) = run(("-2", None), fallback=D("30"))
    assert out.value == D("-60.00")
    assert out.after == StockState(D(-2), D("-60.00"), D("30.0000"))


def test_stock_back_above_zero_resets_at_the_incoming_cost():
    _in, _out, inward = run(("2", "50"), ("-5", None), ("10", "60"))
    # 3 short (valued at -150.00) + 10 in at 60 = 7 left, fresh at 60 = 420.00.
    assert inward.value == D("600.00")
    assert inward.after == StockState(D(7), D("420.00"), D("60.0000"))
    # The 3 sold short cost 60, not 50: 30.00 more cost.
    assert inward.variance == D("-30.00")
    assert inward.inventory_change == D("570.00")


def test_stock_back_to_exactly_zero_clears_the_value():
    _out, inward = run(("-3", None), ("3", "40"), fallback=D("50"))
    assert inward.after == StockState(D(0), D(0), D("50.0000"))
    assert inward.variance == D("30.00")  # the 3 were costed at 50 and arrived at 40


def test_inward_still_below_zero_stays_at_the_average():
    _out, inward = run(("-5", None), ("2", "80"), fallback=D("50"))
    assert inward.after == StockState(D(-3), D("-150.00"), D("50.0000"))
    assert inward.variance == D("-60.00")  # 2 arrived at 80 instead of 50


def test_inventory_change_always_equals_the_change_in_value():
    steps = [("5", "10"), ("-8", None), ("2", "12"), ("4", "9.5"), ("-3", None), ("-0.5", None)]
    state = StockState()
    for quantity, unit_cost in steps:
        effect = apply(state, D(quantity), unit_cost=unit_cost and D(unit_cost))
        assert effect.after.value - state.value == effect.inventory_change
        state = effect.after


@pytest.mark.parametrize(
    ("quantity", "kwargs"),
    [
        ("0", {"unit_cost": D(1)}),
        ("5", {}),  # inward without a cost
        ("5", {"unit_cost": D(-1)}),
        ("5", {"value": D("-1")}),  # sign does not match
    ],
)
def test_bad_input(quantity, kwargs):
    with pytest.raises(ValueError):
        apply(StockState(), D(quantity), **kwargs)
