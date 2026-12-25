"""At a real place with a tolerance, a landing, and every sum that ends at the place's
number, that ends within the tolerance of its minimum or its capacity, on either side,
lands at that limit. What ends anywhere else is not rounded, and the number at rest is
never past a limit (``QuantityNumbers.at_rest``)."""

import math

import pytest

from petritype.core.quantities import (
    QuantityHolds, QuantityLevels, QuantityLimits, QuantityNumbers, QuantityWrites,
)

of_firing = QuantityHolds.of_firing
landed = QuantityNumbers.landed


def place(minimum=0.0, capacity=None, tolerance=0.125) -> QuantityLimits:
    return QuantityLimits(kind="real", minimum=minimum, capacity=capacity, tolerance=tolerance)


VAT = place(minimum=1.0, capacity=3.0)


@pytest.mark.parametrize("ends, kept", [
    (1.125, 1.0), (math.nextafter(1.125, 2), math.nextafter(1.125, 2)), (1.0625, 1.0), (1.0, 1.0), (0.875, 1.0),
    (2.0, 2.0), (2.875, 3.0), (math.nextafter(2.875, 2), math.nextafter(2.875, 2)), (3.0, 3.0), (3.125, 3.0),
])
def test_a_landing_within_the_tolerance_of_a_limit_on_either_side_lands_at_it(ends, kept):
    if ends < 3.0:
        take = 3.0 - ends
        assert 3.0 - take == ends
        assert landed(VAT, 3.0, of_firing("real", take=take)) == kept
    put = ends - 0.75
    assert 0.75 + put == ends
    assert landed(VAT, 0.75, of_firing("real", put=put), put) == kept


def test_a_place_emptied_a_tenth_at_a_time_ends_empty():
    exactly, syrup, tenth = place(tolerance=None), place(tolerance=1e-6), of_firing("real", take=0.1)
    kept = {}
    for limits in (exactly, syrup):
        numbers = [0.7]
        for _ in range(7):
            numbers.append(landed(limits, numbers[-1], tenth))
        kept[limits.tolerance] = numbers
    assert kept[None][:7] == kept[1e-6][:7], "between the limits nothing is rounded"
    assert (kept[None][7], kept[1e-6][7]) == (2.7755575615628914e-17, 0.0)


def test_a_firing_may_be_handed_more_than_stood_there_by_the_tolerance():
    syrup, tenth = place(tolerance=1e-6), of_firing("real", take=0.1)
    number = landed(syrup, landed(syrup, 0.3, tenth), tenth)
    assert number == 0.09999999999999998
    out = QuantityLevels.level(QuantityLevels.standing(syrup, number, [tenth]))
    assert (out.amount, out.available) == (0.09999999999999998 - 0.1, 0.0) and out.amount < 0
    assert landed(syrup, number, tenth) == 0.0


def test_a_landing_short_of_the_capacity_lands_at_it():
    dissolved, fill = place(capacity=0.9, tolerance=1e-9), of_firing("real", put=0.7)
    assert landed(place(capacity=0.9, tolerance=None), 0.2, fill, 0.7) == 0.8999999999999999
    assert landed(dissolved, 0.2, fill, 0.7) == 0.9


def test_a_place_below_its_minimum_is_lifted_to_it_by_the_tolerance_alone():
    """Unless its firing took from it."""
    low = place(minimum=5.0)
    assert landed(low, 2.0, of_firing("real", put=1.0), 1.0) == 3.0
    assert landed(low, 2.0, of_firing("real", put=2.875), 2.875) == 5.0


def test_a_firing_that_moves_nothing_there_does_not_touch_the_number():
    """The number a place is built with may stand within the tolerance of a limit."""
    for held, put in ((of_firing("real", read=1.0), None), (of_firing("real", put=0.5), 0.0)):
        assert landed(VAT, 2.9375, held, put) == 2.9375
    assert QuantityNumbers.failed(VAT, 2.9375, of_firing("real", take=1.0)) == 2.9375


def test_an_amount_added_or_removed_lands_at_a_limit_too():
    assert QuantityWrites.added(VAT, 2.0, (), 1.125).number == 3.0
    assert QuantityWrites.added(VAT, 2.0, (), 0.875).number == 3.0
    assert QuantityWrites.added(VAT, 2.0, (), 0.75).number == 2.75
    assert QuantityWrites.removed(VAT, 2.0, (), 1.125).number == 1.0
    assert QuantityWrites.removed(VAT, 2.0, (), 0.875).number == 1.0
    assert QuantityWrites.removed(VAT, 2.0, (), 0.75).number == 1.25


def test_a_set_within_the_tolerance_of_a_limit_sets_the_limit():
    for value, kept in ((3.125, 3.0), (2.875, 3.0), (2.5, 2.5), (1.125, 1.0), (0.875, 1.0)):
        assert QuantityWrites.set_to(VAT, 2.0, (), value).number == kept
    assert QuantityWrites.set_to(place(minimum=5.0), 2.0, (), 3.0).number == 3.0, "still below, and more than before"


def test_what_comes_back_after_a_set_lands_at_a_limit_too_and_a_save_says_so():
    [taken] = QuantityHolds.as_a_set_leaves([of_firing("real", take=1.0)])
    for number, kept in ((1.9375, 3.0), (2.0625, 3.0), (1.5, 2.5)):
        assert QuantityNumbers.failed(VAT, number, taken) == QuantityNumbers.saved(VAT, number, [taken]) == kept
    assert QuantityNumbers.saved(VAT, 2.9375, [of_firing("real", take=1.0)]) == 2.9375, "no set: the exact number"


def test_no_number_is_within_the_tolerance_of_both_limits():
    """Not even with the largest tolerance the limits allow: the number half way between them
    stays as it is, and one a step from it lands at the limit on its side."""
    narrow = place(capacity=1.0, tolerance=math.nextafter(0.5, 0))
    below, above = math.nextafter(0.5, 0), math.nextafter(0.5, 1)
    assert [QuantityNumbers.at_rest(narrow, number) for number in (below, 0.5, above)] == [0.0, 0.5, 1.0]


def test_limits_below_0_and_huge_ones():
    account = place(minimum=-3.0, capacity=-1.0)
    take = of_firing("real", take=1.0)
    assert landed(account, -1.9375, take) == -3.0 and landed(account, -1.5, take) == -2.5
    assert landed(account, -2.0, of_firing("real", put=0.9375), 0.9375) == -1.0
    huge = place(minimum=-1.7e308, capacity=1.7e308, tolerance=1e-6)
    assert landed(huge, 0.0, of_firing("real", take=1.0)) == -1.0
    # The step here is 2: only the limit itself is within the tolerance of it.
    assert landed(place(capacity=1e16, tolerance=1.5), 1e16, of_firing("real", take=2.0)) == 1e16 - 2


def test_without_a_capacity_the_end_of_the_range_is_no_limit_to_land_at():
    largest = 1.7976931348623157e308
    assert landed(place(tolerance=1e300), 1.7e308, of_firing("real", put=1.0), 1.0) == 1.7e308
    assert landed(place(tolerance=1e300), largest, of_firing("real", put=1e299), 1e299) == largest


def test_a_firing_that_takes_and_puts_lands_at_the_capacity_and_not_a_step_past_it():
    """With no tolerance too: 0.4 less 0.3 plus the room that leaves comes to
    0.9000000000000001."""
    room = 0.9 - (0.4 - 0.3)
    assert (0.4 - 0.3) + room == 0.9000000000000001
    for tolerance in (None, 1e-9):
        firing = of_firing("real", take=0.3, put=room)
        assert landed(place(capacity=0.9, tolerance=tolerance), 0.4, firing, room) == 0.9
