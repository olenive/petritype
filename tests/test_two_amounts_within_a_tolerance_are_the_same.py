"""At a real place with a tolerance two amounts no more than it apart are the same amount,
in every comparison made there; without one, and at every whole place, a comparison is exact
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


def at(number, *holds, minimum=0, capacity=None, tolerance=None) -> QuantityStanding:
    limits = QuantityLimits(kind="real", minimum=minimum, capacity=capacity, tolerance=tolerance)
    return QuantityLevels.standing(limits, number, holds)


def reasons(held_back) -> list[tuple]:
    return [(each.by, each.asked, each.had) for each in held_back]


# Two numbers -------------------------------------------------------------------------


@pytest.mark.parametrize("first, second, tolerance, outcome", [
    # Exactly the tolerance apart, and a step of a float to each side of it.
    (1.0, 1.5, 0.5, "same"), (1.5, 1.0, 0.5, "same"),
    (1.0, math.nextafter(1.5, 2), 0.5, "less"), (1.0, math.nextafter(1.5, 1), 0.5, "same"),
    (1.0, 1.5, math.nextafter(0.5, 0), "less"), (1.0, 1.5, math.nextafter(0.5, 1), "same"),
    (math.nextafter(1.5, 2), 1.0, 0.5, "more"),
    # Below 0, and across it.
    (-1.5, -1.0, 0.5, "same"), (-1.5, -1.0, 0.25, "less"), (-0.25, 0.25, 0.5, "same"), (-0.25, 0.5, 0.5, "less"),
    # Tiny.
    (0.0, 5e-324, 5e-324, "same"), (0.0, 1e-323, 5e-324, "less"), (1e-300, 2e-300, 1e-300, "same"),
    # Huge: the tolerance is less than the numbers' own step, and only an equal one is within it.
    (1e16, 1e16, 1e-6, "same"), (1e16, 1e16 + 2, 1e-6, "less"), (1e16 + 2, 1e16, 1.5, "more"),
    (1e16, 1e16 + 2, 2.0, "same"),
    # Their difference passes the range.
    (-LARGEST, LARGEST, LARGEST, "less"), (LARGEST, -LARGEST, LARGEST, "more"), (math.inf, LARGEST, LARGEST, "more"),
    # None: exact.
    (0.1 + 0.2, 0.3, None, "more"), (0.3, 0.3, None, "same"), (2**53, 2**53 + 1, None, "less"),
])
def test_two_numbers_are_the_same_or_one_is_less(first, second, tolerance, outcome):
    assert less(tolerance, first, second) == (outcome == "less")
    assert less(tolerance, second, first) == (outcome == "more")
    assert same(tolerance, first, second) == same(tolerance, second, first) == (outcome == "same")
    assert no_more(tolerance, first, second) == (outcome != "more")
    assert no_more(tolerance, second, first) == (outcome != "less")


def test_a_tolerance_is_compared_with_the_difference_and_added_to_neither_number():
    """10000000000000002 is 2 more than 1e16. Added to 1e16, a tolerance of 1.5 is rounded up
    to that 2."""
    assert 1e16 + 1.5 == 1e16 + 2
    assert not no_more(1.5, 1e16 + 2, 1e16)
    assert QuantityJudging.take(at(1e16, tolerance=1.5), 1e16 + 2) != ()


# What is judged at a place -------------------------------------------------------------


def test_a_take_within_the_tolerance_of_what_is_available_fits():
    short = 0.09999999999999992
    assert reasons(QuantityJudging.take(at(short), 0.1)) == [("minimum", 0.1, short)]
    assert QuantityJudging.take(at(short, tolerance=1e-6), 0.1) == ()
    assert QuantityJudging.take(at(0.25, tolerance=0.25), 0.5) == ()
    assert QuantityJudging.take(at(0.25, tolerance=0.25), math.nextafter(0.5, 1)) != ()
    assert QuantityJudging.take(at(-2.0, minimum=-2.5, tolerance=0.25), 0.75) == ()


def test_a_take_is_judged_with_the_tolerance_against_its_own_read_and_others_too():
    others = of_firing("real", read=1.0)
    there = at(2.0, others, minimum=0.5, tolerance=0.25)
    assert QuantityJudging.take(there, 1.25, own_read=1.0) == ()
    held_back = QuantityJudging.take(there, 1.5, own_read=1.0)
    assert reasons(held_back) == [("own_read", 1.5, 1.0), ("read", 1.5, 1.0)]
    assert QuantityJudging.waits_for_a_read(QuantityJudging.take(there, 1.5))
    assert reasons(QuantityJudging.take(at(2.0, others, minimum=0.5), 1.25)) == [("read", 1.25, 1.0)]


def test_a_put_within_the_tolerance_of_the_room_fits():
    mix = {"capacity": 0.5}
    assert QuantityJudging.put(at(0.3, **mix), 0.1 + 0.2, named_take=0.1) != ()
    assert QuantityJudging.put(at(0.3, **mix, tolerance=1e-9), 0.1 + 0.2, named_take=0.1) == ()
    assert QuantityJudging.put(at(1.0, capacity=2.0, tolerance=0.25), 1.25) == ()
    past = math.nextafter(1.25, 2)
    assert reasons(QuantityJudging.put(at(1.0, capacity=2.0, tolerance=0.25), past)) == [("room", past, 1.0)]


def test_eight_puts_of_a_tenth_are_enough_for_a_read_and_a_survey_of_0_8():
    eight = QuantityHolds.total("real", [0.1] * 8)
    assert eight == 0.7999999999999999
    for judged, by in ((QuantityJudging.read, "present"), (QuantityJudging.survey, "at_least")):
        assert reasons(judged(at(eight), 0.8)) == [(by, 0.8, eight)]
        assert judged(at(eight, tolerance=1e-6), 0.8) == ()
        assert judged(at(0.5, tolerance=0.25), 0.75) == ()
        assert judged(at(0.5, tolerance=0.25), math.nextafter(0.75, 1)) != ()


def test_an_inhibitor_enables_only_below_its_amount_by_more_than_the_tolerance():
    eight = 0.7999999999999999
    assert QuantityJudging.inhibitor(at(eight), 0.8) == ()
    assert reasons(QuantityJudging.inhibitor(at(eight, tolerance=1e-6), 0.8)) == [("inhibitor", 0.8, eight)]
    assert QuantityJudging.inhibitor(at(0.5, tolerance=0.25), 0.75) != ()
    assert QuantityJudging.inhibitor(at(0.5, tolerance=0.25), math.nextafter(0.75, 1)) == ()


@pytest.mark.parametrize("present, amount, tolerance", [
    (0.7999999999999999, 0.8, 1e-6), (1e16, 1e16 + 2, 1.5), (0.3, 0.1 + 0.2, None), (0.5, 0.6, 0.1), (0.6, 0.5, 0.1),
    (1.1, 1.2, 0.1), (0.7, 0.8, 0.1), (LARGEST, 1.0, 1e300),
])
def test_of_a_read_and_an_inhibitor_of_one_amount_exactly_one_enables(present, amount, tolerance):
    there = at(present, tolerance=tolerance)
    assert (QuantityJudging.read(there, amount) == ()) != (QuantityJudging.inhibitor(there, amount) == ())


def test_a_write_is_judged_with_the_tolerance():
    place = QuantityLimits(kind="real", minimum=1.0, capacity=2.0, tolerance=0.25)
    past = math.nextafter(0.75, 1)
    for write in (QuantityWrites.added, QuantityWrites.removed):
        assert write(place, 1.5, (), 0.75).refused == ()
        [refused] = write(place, 1.5, (), past).refused
        assert (refused.asked, refused.had) == (past, 0.5)
    drain = of_firing("real", take=0.25)
    assert QuantityWrites.set_to(place, 1.5, [drain], 2.0).refused == (), "2.25 in all"
    [refused] = QuantityWrites.set_to(place, 1.5, [drain], math.nextafter(2.0, 3)).refused
    assert (refused.reason, refused.had) == ("place_full", 2.0)
    assert QuantityWrites.set_to(place, 1.5, (), 0.75).refused == ()
    [refused] = QuantityWrites.set_to(place, 1.5, (), math.nextafter(0.75, 0)).refused
    assert (refused.reason, refused.had) == ("below_minimum", 1.0)
    # It stands lower than that: 0.5 is less than before, which is compared exactly.
    [refused] = QuantityWrites.set_to(place, 0.625, (), 0.5).refused
    assert (refused.reason, refused.asked, refused.had) == ("below_minimum", 0.5, 1.0)


def test_a_sum_past_the_range_is_past_the_capacity_whatever_the_tolerance():
    place = QuantityLimits(kind="real", tolerance=1e300)
    drain = of_firing("real", take=LARGEST)
    [refused] = QuantityWrites.set_to(place, LARGEST, [drain], LARGEST).refused
    assert (refused.reason, refused.asked, refused.had) == ("place_full", LARGEST, LARGEST)


def test_a_whole_place_compares_exactly_also_numbers_no_float_tells_apart():
    balance = QuantityLimits(kind="whole", capacity=2**53)
    there = QuantityLevels.standing(balance, 2**53)
    assert float(2**53 + 1) == float(2**53)
    assert QuantityJudging.take(there, 2**53) == () and QuantityJudging.take(there, 2**53 + 1) != ()
    assert QuantityWrites.set_to(balance, 0, (), 2**53 + 1).refused != ()
