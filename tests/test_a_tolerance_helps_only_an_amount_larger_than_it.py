"""At a real place the difference a comparison allows helps only an amount larger than it. An
amount no more than that difference is compared exactly, and moves what it says: a small one is
not taken without end from a full place, nor put into one, while the number stands still
(``QuantityComparing``, ``QuantityNumbers.at_rest``)."""

import math
from typing import Any

import pytest

from petritype import (
    AmountBeingReadError, Arcs, NestedNets, Net, NetOperations, PlaceFullError, QuantitativePlace, Transition,
    TransitionStatuses,
)
from petritype.core.quantities import (
    ArcAmounts, BatchAmounts, BatchAmountsAt, NamedAmountAt, NamedAmounts, QuantityHolds, QuantityJudging,
    QuantityLevels, QuantityLimits, QuantityNumbers, QuantityStanding, QuantityWrites,
)

of_firing = QuantityHolds.of_firing
SMALL = 0.000001  # one microlitre of a cubic metre in litres, and all that 1000.0 allows


def real(minimum=0.0, capacity=None, **tolerances) -> QuantityLimits:
    return QuantityLimits(kind="real", minimum=minimum, capacity=capacity, **tolerances)


def at(number, *holds, minimum=0.0, capacity=None, **tolerances) -> QuantityStanding:
    return QuantityLevels.standing(real(minimum, capacity, **tolerances), number, holds)


TANK = real(capacity=1000.0)


# A small amount moves what it says ------------------------------------------------------


def test_a_full_place_that_gives_out_a_small_amount_goes_down_each_time():
    number = 1000.0
    for _ in range(1000):
        before, number = number, QuantityWrites.removed(TANK, number, (), SMALL).number
        assert number is not None and number < before
    assert number == pytest.approx(999.999, abs=1e-9)
    taken = QuantityNumbers.landed(TANK, 1000.0, of_firing("real", take=SMALL))
    assert taken == 1000.0 - SMALL


def test_a_full_place_takes_in_no_small_amount():
    [refused] = QuantityWrites.added(TANK, 1000.0, (), SMALL).refused
    assert (refused.reason, refused.asked, refused.had) == ("place_full", SMALL, 0.0)
    assert QuantityWrites.added(TANK, 999.0, (), SMALL).number == 999.0 + SMALL


def test_a_place_at_a_minimum_far_from_0_gives_out_no_small_amount_and_is_raised_by_one():
    vat = real(minimum=1000.0)
    [refused] = QuantityWrites.removed(vat, 1000.0, (), SMALL).refused
    assert (refused.reason, refused.had) == ("below_minimum", 0.0)
    assert QuantityWrites.added(vat, 1000.0, (), SMALL).number == 1000.0 + SMALL
    assert QuantityNumbers.landed(vat, 1000.0, of_firing("real", put=SMALL), SMALL) == 1000.0 + SMALL


def test_no_small_amount_is_removed_of_what_a_firing_reads():
    gauge = of_firing("real", read=1000.0)
    [refused] = QuantityWrites.removed(TANK, 1000.0, [gauge], SMALL).refused
    assert (refused.reason, refused.asked, refused.had) == ("amount_being_read", SMALL, 0.0)


def test_room_that_a_firing_keeps_is_not_used_up_by_small_amounts():
    fill = of_firing("real", put=1000.0)
    [refused] = QuantityWrites.added(TANK, 0.0, [fill], SMALL).refused
    assert (refused.reason, refused.had) == ("place_full", 0.0)


def test_an_amount_just_above_the_absolute_tolerance_is_compared_exactly_too():
    """0.25 and a part in a thousand million of 0.25000000001 is more than 0.25000000001."""
    vat, amount = real(capacity=10.0, absolute_tolerance=0.25), 0.25000000001
    assert QuantityWrites.added(vat, 0.0, (), amount).number == amount
    [refused] = QuantityWrites.removed(vat, 0.0, (), amount).refused
    assert (refused.reason, refused.asked, refused.had) == ("below_minimum", amount, 0.0)


@pytest.mark.parametrize("present, asked, fits", [
    # 0.25 is allowed at 1.0 but for a part in a thousand million: an amount it helps, and one it does not.
    (1.0, 1.25, True), (1.0, 1.2501, False), (0.1, 0.25, False), (0.1, 0.35, True), (0.2, 0.25, False), (0.25, 0.25, True),
])
def test_what_is_present_helps_by_the_size_of_what_is_asked(present, asked, fits):
    declared: Any = {"absolute_tolerance": 0.25}
    assert (not QuantityJudging.take(at(present, **declared), asked)) == fits
    assert (not QuantityJudging.read(at(present, **declared), asked)) == fits
    assert (not QuantityJudging.survey(at(present, **declared), asked)) == fits
    assert bool(QuantityJudging.inhibitor(at(present, **declared), asked)) == fits
    assert (not QuantityJudging.put(at(9.0 - present, capacity=9.0, **declared), asked)) == fits


def test_an_inhibitor_of_a_small_amount_enables_at_an_empty_place():
    """However much is out: what that allows is more than the amount itself."""
    emptied = at(1000.0, of_firing("real", take=1000.0))
    assert not QuantityJudging.inhibitor(emptied, SMALL)
    assert QuantityJudging.inhibitor(at(SMALL), SMALL)


def test_a_put_less_a_named_take_is_the_amount_that_is_compared():
    """1.0 given and 1.25 put leaves 0.25 more, which a full place has no room for."""
    full = at(10.0, capacity=10.0, absolute_tolerance=0.25)
    [reason] = QuantityJudging.put(full, 1.25, own_take=1.0)
    assert (reason.by, reason.asked, reason.had) == ("room", 0.25, 0.0)
    assert not QuantityJudging.put(full, 1.0, own_take=1.0)
    assert not QuantityJudging.put(at(9.75, capacity=10.0, absolute_tolerance=0.25), 1.5, own_take=1.0)


def test_an_amount_a_function_gives_is_judged_by_its_own_size():
    limits = real(absolute_tolerance=0.25, relative_tolerance=0.125)
    assert ArcAmounts.outside(limits, 0.25, 0.26, None) == "at_least"
    assert ArcAmounts.outside(limits, 0.28, 0.3, None) == "at_least", "0.2875 is allowed, more than 0.28"
    assert ArcAmounts.outside(limits, 0.3, 0.31, None) is None, "0.28875 is allowed, less than 0.3"
    assert ArcAmounts.outside(limits, 0.26, 0.0, 0.255) == "at_most"
    assert ArcAmounts.outside(limits, 0.5, 0.0, 0.255) is None


def test_as_much_as_fits_judges_a_small_least_exactly():
    vat = NamedAmountAt(standing=at(2000.0, of_firing("real", take=2000.0 - SMALL / 2)), takes=True)
    left = QuantityLevels.available(vat.standing)
    assert 0 < left < SMALL
    assert NamedAmounts.as_much_as_fits((vat,), SMALL) is None
    assert NamedAmounts.as_much_as_fits((vat,), left) == left


# A landing --------------------------------------------------------------------------------


def test_a_landing_goes_to_a_limit_only_where_what_moved_the_number_is_larger_than_what_is_allowed():
    vat = real(minimum=1.0, capacity=3.0, absolute_tolerance=0.125)
    assert QuantityNumbers.landed(vat, 2.0, of_firing("real", take=0.9)) == 1.0
    assert QuantityNumbers.landed(vat, 1.2, of_firing("real", take=0.125)) == 1.2 - 0.125
    assert QuantityNumbers.landed(vat, 2.8, of_firing("real", put=0.125), 0.125) == 2.8 + 0.125
    both = of_firing("real", take=0.9, put=0.01)
    assert QuantityNumbers.landed(vat, 2.0, both, 0.01) == QuantityNumbers.landed(vat, 2.0, both, 0.0) == 1.0
    assert QuantityNumbers.landed(vat, 1.1, of_firing("real", take=0.9, put=0.8), 0.8) == 1.1 - 0.9 + 0.8, "0.1 less"


def test_what_a_firing_took_before_a_set_comes_back_as_an_amount_it_moves():
    vat = real(minimum=1.0, capacity=3.0, absolute_tolerance=0.125)
    small, large = (QuantityHolds.as_a_set_leaves([of_firing("real", take=take)])[0] for take in (0.0625, 0.5))
    assert QuantityNumbers.failed(vat, 2.875, small) == 2.9375
    assert QuantityNumbers.failed(vat, 2.4375, large) == 3.0
    assert QuantityNumbers.saved(vat, 2.75, [small] * 3) == 2.9375, "each firing's take, not their total"
    assert QuantityNumbers.saved(vat, 2.4375, [large]) == 3.0
    [reads] = QuantityHolds.as_a_set_leaves([of_firing("real", read=1.0)])
    assert QuantityNumbers.failed(vat, 2.9375, reads) == QuantityNumbers.saved(vat, 2.9375, [reads]) == 2.9375


def test_a_sum_that_is_the_same_amount_as_both_limits_lands_only_at_one_it_has_passed():
    """At 10000000000.0 below, a difference of 10 is allowed, more than lies between the limits."""
    vat, low = real(capacity=1.0), -10000000000.0
    assert QuantityWrites.added(vat, low, (), 10000000000.75).number == 0.75
    assert QuantityWrites.added(vat, low, (), 10000000000.0).number == 0.0
    assert QuantityWrites.added(vat, low, (), 10000000009.0).number == 1.0
    assert QuantityWrites.added(vat, low, (), 9999999995.0).number == 0.0
    assert QuantityNumbers.landed(vat, low, of_firing("real", put=10000000000.75), 10000000000.75) == 0.75


def test_a_set_moves_no_amount_and_is_helped_whatever_its_size():
    vat = real(capacity=10.0, absolute_tolerance=0.25)
    assert QuantityWrites.set_to(vat, 5.0, (), 0.125).number == 0.0
    out = [of_firing("real", take=0.1), of_firing("real", take=0.2)]
    assert QuantityHolds.total("real", [0.1, 0.2]) > 0.3
    assert QuantityWrites.set_to(real(capacity=0.3), 0.3, out, 0.0).number == 0.0


# A batch ----------------------------------------------------------------------------------


@pytest.mark.parametrize("present, each, times", [(1e9, 1.0, 10**9), (1e9, 0.001, 10**12), (2e9, 1.0, 2 * 10**9)])
def test_a_batch_does_no_time_more_than_there_is(present, each, times):
    vat = BatchAmountsAt(standing=at(present), take=each)
    assert BatchAmounts.most_times((vat,), 2**63 - 1) == times
    assert BatchAmounts.fits(vat, times) and not BatchAmounts.fits(vat, times + 1)


def test_a_batch_puts_no_time_more_than_there_is_room_for():
    tank = BatchAmountsAt(standing=at(0.0, capacity=1e9), put=1.0)
    assert BatchAmounts.most_times((tank,), 2**63 - 1) == 10**9


def test_a_batch_is_helped_where_one_time_is_larger_than_what_is_allowed():
    """Ten times 0.1 are a step past what ten tenths added up leave."""
    present = QuantityHolds.total("real", [0.1] * 8)
    assert present < 0.8
    assert BatchAmounts.most_times((BatchAmountsAt(standing=at(present), take=0.1),), 100) == 8


def coarse(least: int, puts: bool, there: float) -> Net:
    """``there`` present, or that much room, of which about 1.0 more is allowed, no less than one time."""
    arcs: Any = {
        "inputs": [Arcs.take("order", "Orders", amount=1)], "outputs": [Arcs.output("syrup", "Syrup", amount=1.0)],
    } if puts else {"inputs": [Arcs.take("syrup", "Syrup", amount=1.0)], "outputs": []}
    return NetOperations.build([
        QuantitativePlace("Syrup", "real", 10.0 - there if puts else there, capacity=10.0, relative_tolerance=0.1),
        QuantitativePlace("Orders", "whole", 20), Transition("Bottle", None, batch=True, batch_at_least=least, **arcs),
    ])


@pytest.mark.asyncio
@pytest.mark.parametrize("puts, limit, ends", [(False, "minimum", 0.0), (True, "room", 10.0)])
async def test_a_batch_whose_least_is_a_time_more_than_there_is_is_held_back_and_says_why(puts, limit, ends):
    held = TransitionStatuses.of(coarse(10, puts, 9.5), "Bottle")
    assert not held.enabling.enabled and held.held_back is not None
    assert (held.held_back.limit, held.held_back.asked, held.held_back.had) == (limit, 10.0, 9.5)
    net = coarse(10, puts, 10.0)
    await NetOperations.fire(net, "Bottle")
    assert NestedNets.level(net, "Syrup").amount == ends


# In a net ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_firing_that_takes_a_small_amount_from_a_full_place_leaves_that_much_less():
    net = NetOperations.build([
        QuantitativePlace("Tank", "real", 1000.0, capacity=1000.0), QuantitativePlace("Dish", "real"),
        Transition(
            "Drip", None, inputs=[Arcs.take("drop", "Tank", amount=SMALL)], outputs=[Arcs.output("into", "Dish", amount=SMALL)],
        ),
    ])
    for _ in range(100):
        await NetOperations.fire(net, "Drip")
    assert NestedNets.level(net, "Tank").amount == pytest.approx(1000.0 - 100 * SMALL, abs=1e-10)
    assert NestedNets.level(net, "Dish").amount == pytest.approx(100 * SMALL, abs=1e-15)


def test_a_small_amount_is_refused_from_outside_by_its_limit():
    net = NetOperations.build([QuantitativePlace("Tank", "real", 1000.0, capacity=1000.0)], exposed=True)
    with pytest.raises(PlaceFullError):
        NestedNets.add_amount(net, "Tank", SMALL)
    NestedNets.remove_amount(net, "Tank", SMALL)
    assert NestedNets.level(net, "Tank").amount == 1000.0 - SMALL


@pytest.mark.asyncio
async def test_a_firing_that_reads_all_there_is_keeps_it_from_a_small_removal():
    net = NetOperations.build([
        QuantitativePlace("Tank", "real", 1000.0),
        Transition(
            "Look", lambda: None, inputs=[Arcs.read("level", "Tank", amount=1000.0)], outputs=[], inline=True,
            waits_for_launch=True,
        ),
    ], exposed=True)
    await NetOperations.fire(net, "Look")
    with pytest.raises(AmountBeingReadError):
        NestedNets.remove_amount(net, "Tank", SMALL)
    assert NestedNets.level(net, "Tank").amount == 1000.0


# A declaration ------------------------------------------------------------------------------


def test_a_range_too_narrow_for_its_tolerances_is_told_to_count_from_another_origin():
    with pytest.raises(ValueError, match="so that one number could be the same amount as both: count from another origin"):
        QuantitativePlace("Vat", "real", 1e9, minimum=1e9, capacity=1e9 + 2.0)
    assert math.isclose(QuantitativePlace("Vat", "real", minimum=0.0, capacity=2.0).relative_tolerance or 0.0, 1e-9)
