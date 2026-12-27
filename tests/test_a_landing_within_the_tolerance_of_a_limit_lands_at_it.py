"""At a real place a landing, and every sum that ends at the place's number, that ends the
same amount as its minimum or its capacity, on either side, lands at that limit. What ends anywhere else is not rounded, and the number at rest is
never past a limit (``QuantityNumbers.at_rest``)."""


import pytest

from petritype.core.quantities import (
    QuantityHolds, QuantityLevels, QuantityLimits, QuantityNumbers, QuantityWrites,
)

of_firing = QuantityHolds.of_firing
landed = QuantityNumbers.landed


def place(minimum=0.0, capacity=None, absolute_tolerance=0.125) -> QuantityLimits:
    return QuantityLimits(kind="real", minimum=minimum, capacity=capacity, absolute_tolerance=absolute_tolerance)


VAT = place(minimum=1.0, capacity=3.0)


@pytest.mark.parametrize("ends, kept", [
    (1.125, 1.0), (1.12501, 1.12501), (1.0625, 1.0), (1.0, 1.0), (0.875, 1.0),
    (2.0, 2.0), (2.875, 3.0), (2.87499, 2.87499), (3.0, 3.0), (3.125, 3.0),
])
def test_a_landing_within_the_tolerance_of_a_limit_on_either_side_lands_at_it(ends, kept):
    if ends < 2.875:
        take = 3.0 - ends
        assert 3.0 - take == pytest.approx(ends, abs=1e-15)
        assert landed(VAT, 3.0, of_firing("real", take=take)) == pytest.approx(kept, abs=1e-15)
    put = ends + 0.25
    assert landed(VAT, -0.25, of_firing("real", put=put), put) == pytest.approx(kept, abs=1e-15)


def test_a_place_emptied_a_tenth_at_a_time_ends_empty_and_nothing_is_rounded_before():
    tenth, plain, number = of_firing("real", take=0.1), 0.7, 0.7
    for _ in range(6):
        plain, number = plain - 0.1, landed(place(absolute_tolerance=None), number, tenth)
        assert number == plain
    assert 0 < abs(plain - 0.1) < 1e-15 and landed(place(absolute_tolerance=None), number, tenth) == 0.0


def test_what_a_landing_is_allowed_goes_by_the_numbers_of_its_sum_and_the_limit():
    """Not by the other limit: a thousandth put into an empty tank of a million million stays."""
    tank = place(capacity=1e12, absolute_tolerance=None)
    assert landed(tank, 0.0, of_firing("real", put=0.001), 0.001) == 0.001
    assert landed(tank, 1e12, of_firing("real", take=1e12 - 500.0)) == 0.0, "500 is within 1000, a part of what was there"
    assert landed(tank, 1e12, of_firing("real", take=1e12 - 1500.0)) == 1500.0
    assert QuantityNumbers.at_rest(tank, 1500.0, (1500.0,)) == 1500.0


def test_a_firing_may_be_handed_more_than_stood_there_by_what_is_allowed():
    syrup, tenth = place(absolute_tolerance=None), of_firing("real", take=0.1)
    number = landed(syrup, landed(syrup, 0.3, tenth), tenth)
    assert number == 0.09999999999999998
    out = QuantityLevels.level(QuantityLevels.standing(syrup, number, [tenth]))
    assert (out.amount, out.available) == (0.09999999999999998 - 0.1, 0.0) and out.amount < 0
    assert landed(syrup, number, tenth) == 0.0


def test_a_landing_short_of_the_capacity_lands_at_it():
    dissolved, fill = place(capacity=0.9, absolute_tolerance=1e-9), of_firing("real", put=0.7)
    assert 0.2 + 0.7 == 0.8999999999999999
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
    narrow = place(capacity=1.0, absolute_tolerance=0.5 - 2e-9)
    below, above = 0.5 - 4e-9, 0.5 + 4e-9
    assert [QuantityNumbers.at_rest(narrow, number, (number,)) for number in (below, 0.5, above)] == [0.0, 0.5, 1.0]


def test_limits_below_0_and_huge_ones():
    account = place(minimum=-3.0, capacity=-1.0)
    take = of_firing("real", take=1.0)
    assert landed(account, -1.9375, take) == -3.0 and landed(account, -1.5, take) == -2.5
    assert landed(account, -2.0, of_firing("real", put=0.9375), 0.9375) == -1.0
    huge = place(minimum=-1.7e308, capacity=1.7e308, absolute_tolerance=1e-6)
    assert landed(huge, 0.0, of_firing("real", take=1.0)) == -1.0
    # One part in a thousand million of 1e16 is ten million.
    assert landed(place(capacity=1e16, absolute_tolerance=1.5), 1e16, of_firing("real", take=2e7)) == 1e16 - 2e7
    fill = of_firing("real", put=2e7)
    assert landed(place(capacity=1e16, absolute_tolerance=1.5), 1e16 - 2.5e7, fill, 2e7) == 1e16


def test_without_a_capacity_the_end_of_the_range_is_no_limit_to_land_at():
    largest = 1.7976931348623157e308
    assert landed(place(absolute_tolerance=1e300), 1.7e308, of_firing("real", put=1.0), 1.0) == 1.7e308
    assert landed(place(absolute_tolerance=1e300), largest, of_firing("real", put=1e299), 1e299) == largest


def test_a_firing_that_takes_and_puts_lands_at_the_capacity_and_not_a_step_past_it():
    """0.4 less 0.3 plus the room that leaves comes to
    0.9000000000000001."""
    room = 0.9 - (0.4 - 0.3)
    assert (0.4 - 0.3) + room == 0.9000000000000001
    for tolerance in (None, 1e-9):
        firing = of_firing("real", take=0.3, put=room)
        assert landed(place(capacity=0.9, absolute_tolerance=tolerance), 0.4, firing, room) == 0.9


def test_every_number_of_a_sum_says_how_near_its_limit_is_near_enough():
    """What was taken or came back counts, also where it is larger than all else: a limit is 1e12, and
    1500 is within one part in a thousand million of 2e12 alone."""
    deep = place(minimum=-1e12, capacity=1e12, absolute_tolerance=None)
    assert landed(deep, 1e12, of_firing("real", take=2e12 - 1500.0)) == -1e12
    assert landed(deep, -1e12, of_firing("real", put=2e12 - 1500.0), 2e12 - 1500.0) == 1e12
    debt = place(minimum=-1e12, capacity=0.0, absolute_tolerance=None)
    [taken] = QuantityHolds.as_a_set_leaves([of_firing("real", take=1e12 - 500.0)])
    assert QuantityNumbers.failed(debt, -1e12, taken) == QuantityNumbers.saved(debt, -1e12, [taken]) == 0.0
    assert QuantityWrites.set_to(debt, 0.0, (), -500.0).number == -500.0, "a set sums nothing"
