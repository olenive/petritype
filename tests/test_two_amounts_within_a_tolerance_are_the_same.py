"""At a real place two amounts that differ by no more than its tolerances allow are the same
amount, in every comparison made there; at a whole place a comparison is exact
(``QuantityComparing``, and the functions that judge an amount)."""

import math
import sys

import pytest

from petritype.core.quantities import (
    QuantityComparing, QuantityHolds, QuantityJudging, QuantityLevels, QuantityLimits, QuantityStanding,
    QuantityWrites,
)

LARGEST = sys.float_info.max
no_more, less, same = QuantityComparing.no_more, QuantityComparing.less, QuantityComparing.same
of_firing = QuantityHolds.of_firing


def at(number, *holds, minimum=0, capacity=None, **tolerances) -> QuantityStanding:
    limits = QuantityLimits(kind="real", minimum=minimum, capacity=capacity, **tolerances)
    return QuantityLevels.standing(limits, number, holds)


def reasons(held_back) -> list[tuple]:
    return [(each.by, each.asked, each.had) for each in held_back]


# Two numbers -------------------------------------------------------------------------


@pytest.mark.parametrize("first, second, absolute, relative, outcome", [
    # Exactly as far apart as is allowed, 0.25 and an eighth of 2, and a step of a float past it.
    (1.5, 2.0, 0.25, 0.125, "same"), (2.0, 1.5, 0.25, 0.125, "same"),
    (math.nextafter(1.5, 1), 2.0, 0.25, 0.125, "less"), (2.0, math.nextafter(1.5, 1), 0.25, 0.125, "more"),
    (1.5, 2.0, 0.2499999999999999, 0.125, "less"), (1.5, 2.0, 0.25, 0.1249999999999999, "less"),
    # Below 0, and across it: a number counts without its sign.
    (-2.0, -1.5, 0.25, 0.125, "same"), (-1.0, 1.0, 1.875, 0.125, "same"), (-1.0, 1.0, 1.75, 0.125, "less"),
    # The absolute one alone, about 0, and the relative one alone.
    (0.0, 5e-324, 5e-324, 1e-9, "same"), (0.0, 5e-324, 0.0, 0.25, "less"), (0.0, 0.0, 0.0, 1e-9, "same"),
    (0.1 + 0.2, 0.3, 0.0, 1e-9, "same"), (0.3, 0.3000001, 0.0, 1e-9, "less"),
    (1e-300, 1.0000000001e-300, 0.0, 1e-9, "same"), (1e-300, 2e-300, 0.0, 1e-9, "less"),
    (1e16, 1e16 + 1e6, 0.0, 1e-9, "same"), (1e16, 1e16 + 1e8, 0.0, 1e-9, "less"),
    # Their difference passes the range.
    (-LARGEST, LARGEST, LARGEST, 0.5, "less"), (LARGEST, -LARGEST, LARGEST, 0.5, "more"),
    (math.inf, LARGEST, LARGEST, 0.5, "more"),
])
def test_two_numbers_are_the_same_or_one_is_less(first, second, absolute, relative, outcome):
    limits = QuantityLimits(kind="real", absolute_tolerance=absolute, relative_tolerance=relative)
    used = (first, second)
    assert less(limits, first, second, used) == (outcome == "less")
    assert less(limits, second, first, used) == (outcome == "more")
    assert same(limits, first, second, used) == same(limits, second, first, used) == (outcome == "same")
    assert no_more(limits, first, second, used) == (outcome != "more")
    assert no_more(limits, second, first, used) == (outcome != "less")


def test_whole_numbers_are_compared_exactly():
    whole, used = QuantityLimits(kind="whole"), (2**53, 2**53 + 1)
    assert less(whole, 2**53, 2**53 + 1, used) and not same(whole, 2**53, 2**53 + 1, used)
    assert same(whole, 2**53, 2**53, used) and not no_more(whole, 2**53 + 1, 2**53, used)


def test_what_is_allowed_is_compared_with_the_difference_and_added_to_neither_number():
    """Added to 1.0, an allowed 0.3 is rounded up to 1.3, which is 0.30000000000000004 more."""
    assert 1.0 + 0.3 == 1.3 and 1.3 - 1.0 == 0.30000000000000004
    assert not no_more(QuantityLimits(kind="real", absolute_tolerance=0.3), 1.3, 1.0, (0.0,))


# What is judged at a place -------------------------------------------------------------


def test_a_take_within_the_tolerance_of_what_is_available_fits():
    short = 0.09999999999999992
    assert QuantityJudging.take(at(short), 0.1) == ()
    assert reasons(QuantityJudging.take(at(0.0999), 0.1)) == [("minimum", 0.1, 0.0999)]
    assert QuantityJudging.take(at(0.0999, absolute_tolerance=0.001), 0.1) == ()
    assert QuantityJudging.take(at(0.0999, relative_tolerance=0.01), 0.1) == ()
    assert QuantityJudging.take(at(0.25, absolute_tolerance=0.25), 0.5) == ()
    assert QuantityJudging.take(at(0.25, absolute_tolerance=0.25), 0.50001) != ()
    assert QuantityJudging.take(at(-2.0, minimum=-2.5, absolute_tolerance=0.25), 0.75) == ()


def test_a_take_is_judged_with_the_tolerance_against_its_own_read_and_others_too():
    others = of_firing("real", read=1.0)
    there = at(2.0, others, minimum=0.5, absolute_tolerance=0.25)
    assert QuantityJudging.take(there, 1.25, own_read=1.0) == ()
    held_back = QuantityJudging.take(there, 1.5, own_read=1.0)
    assert reasons(held_back) == [("own_read", 1.5, 1.0), ("read", 1.5, 1.0)]
    assert QuantityJudging.waits_for_a_read(QuantityJudging.take(there, 1.5))
    assert reasons(QuantityJudging.take(at(2.0, others, minimum=0.5), 1.25)) == [("read", 1.25, 1.0)]


def test_a_put_within_the_tolerance_of_the_room_fits():
    mix = {"capacity": 0.5}
    assert QuantityJudging.put(at(0.3, **mix), 0.1 + 0.2, named_take=0.1) == ()
    assert QuantityJudging.put(at(0.3, **mix), 0.301, named_take=0.1) != ()
    assert QuantityJudging.put(at(1.0, capacity=2.0, absolute_tolerance=0.25), 1.25) == ()
    past = 1.25001
    assert reasons(QuantityJudging.put(at(1.0, capacity=2.0, absolute_tolerance=0.25), past)) == [("room", past, 1.0)]


def test_eight_puts_of_a_tenth_are_enough_for_a_read_and_a_survey_of_0_8():
    eight = QuantityHolds.total("real", [0.1] * 8)
    assert eight == 0.7999999999999999
    for judged, by in ((QuantityJudging.read, "present"), (QuantityJudging.survey, "at_least")):
        assert judged(at(eight), 0.8) == ()
        assert reasons(judged(at(eight), 0.801)) == [(by, 0.801, eight)]
        assert judged(at(0.5, absolute_tolerance=0.25), 0.75) == ()
        assert judged(at(0.5, absolute_tolerance=0.25), 0.75001) != ()


def test_an_inhibitor_enables_only_below_its_amount_by_more_than_the_tolerance():
    eight = 0.7999999999999999
    assert QuantityJudging.inhibitor(at(eight), 0.801) == ()
    assert reasons(QuantityJudging.inhibitor(at(eight), 0.8)) == [("inhibitor", 0.8, eight)]
    assert QuantityJudging.inhibitor(at(0.5, absolute_tolerance=0.25), 0.75) != ()
    assert QuantityJudging.inhibitor(at(0.5, absolute_tolerance=0.25), 0.75001) == ()


@pytest.mark.parametrize("present, amount, tolerance", [
    (0.7999999999999999, 0.8, 1e-6), (1e16, 1e16 + 2, 1.5), (0.3, 0.1 + 0.2, None), (0.5, 0.6, 0.1), (0.6, 0.5, 0.1),
    (1.1, 1.2, 0.1), (0.7, 0.8, 0.1), (LARGEST, 1.0, 1e300),
])
def test_of_a_read_and_an_inhibitor_of_one_amount_exactly_one_enables(present, amount, tolerance):
    there = at(present, absolute_tolerance=tolerance)
    assert (QuantityJudging.read(there, amount) == ()) != (QuantityJudging.inhibitor(there, amount) == ())


def test_a_write_is_judged_with_the_tolerance():
    place = QuantityLimits(kind="real", minimum=1.0, capacity=2.0, absolute_tolerance=0.25)
    past = 0.75001
    for write in (QuantityWrites.added, QuantityWrites.removed):
        assert write(place, 1.5, (), 0.75).refused == ()
        [refused] = write(place, 1.5, (), past).refused
        assert (refused.asked, refused.had) == (past, 0.5)
    drain = of_firing("real", take=0.25)
    assert QuantityWrites.set_to(place, 1.5, [drain], 2.0).refused == (), "2.25 in all"
    [refused] = QuantityWrites.set_to(place, 1.5, [drain], 2.00001).refused
    assert (refused.reason, refused.had) == ("place_full", 2.0)
    assert QuantityWrites.set_to(place, 1.5, (), 0.75).refused == ()
    [refused] = QuantityWrites.set_to(place, 1.5, (), 0.74999).refused
    assert (refused.reason, refused.had) == ("below_minimum", 1.0)
    # It stands lower than that: 0.5 is less than before, which is compared exactly.
    [refused] = QuantityWrites.set_to(place, 0.625, (), 0.5).refused
    assert (refused.reason, refused.asked, refused.had) == ("below_minimum", 0.5, 1.0)


def test_a_sum_past_the_range_is_past_the_capacity_whatever_the_tolerances():
    place = QuantityLimits(kind="real", absolute_tolerance=1e308, relative_tolerance=0.99)
    drain = of_firing("real", take=LARGEST)
    [refused] = QuantityWrites.set_to(place, LARGEST, [drain], LARGEST).refused
    assert (refused.reason, refused.asked, refused.had) == ("place_full", LARGEST, LARGEST)


def test_a_whole_place_compares_exactly_also_numbers_no_float_tells_apart():
    balance = QuantityLimits(kind="whole", capacity=2**53)
    there = QuantityLevels.standing(balance, 2**53)
    assert float(2**53 + 1) == float(2**53)
    assert QuantityJudging.take(there, 2**53) == () and QuantityJudging.take(there, 2**53 + 1) != ()
    assert QuantityWrites.set_to(balance, 0, (), 2**53 + 1).refused != ()
