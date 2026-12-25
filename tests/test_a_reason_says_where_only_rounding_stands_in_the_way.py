"""Where a real place declares no tolerance and an amount misses the figure it is compared
with by no more than rounding leaves, the reason says so, in a field and in words, so that
its designer knows to declare one; the outcome is the same
(``QuantityComparing.fails_by_rounding``)."""

import math
import sys

import pytest

from petritype.core.quantities import (
    QuantityComparing, QuantityHolds, QuantityJudging, QuantityLevels, QuantityLimits, QuantityWrites,
)

of_firing = QuantityHolds.of_firing


def at(number, *holds, minimum=0, capacity=None, kind="real"):
    return QuantityLevels.standing(QuantityLimits(kind=kind, minimum=minimum, capacity=capacity), number, holds)


def told(reasons) -> list[tuple]:
    return [(getattr(each, "by", None) or each.reason, each.rounding) for each in reasons]


@pytest.mark.parametrize("asked, had, close", [
    (0.1, 0.09999999999999992, True), (0.8, 0.7999999999999999, True), (0.6, 0.6000000000000001, True),
    (1.0000000009, 1.0, True), (1.0000000011, 1.0, False), (0.1, 0.0999, False), (-1.0, -1.0000000009, True),
    # Close to 0 is close to no other number: a part of a number is what counts.
    (1e-17, 0.0, False), (math.inf, sys.float_info.max, False),
])
def test_two_figures_are_as_close_as_rounding_leaves_them_by_the_standard_library_s_own_test(asked, had, close):
    assert QuantityComparing.fails_by_rounding(QuantityLimits(kind="real"), asked, had) == close
    assert not QuantityComparing.fails_by_rounding(QuantityLimits(kind="real", tolerance=1e-300), asked, had)


def test_every_reason_of_an_amount_that_misses_by_rounding_says_so():
    short = 0.09999999999999992
    assert told(QuantityJudging.take(at(short), 0.1)) == [("minimum", True)]
    assert told(QuantityJudging.take(at(short), 0.2)) == [("minimum", False)]
    reads = of_firing("real", read=0.2)
    there = QuantityJudging.take(at(0.3, reads, minimum=0.25), 0.1, own_read=0.2)
    assert told(there) == [("minimum", False), ("own_read", True), ("read", True)], "each for its own two figures"
    assert told(QuantityJudging.put(at(0.3, capacity=0.5), 0.1 + 0.2, named_take=0.1)) == [("room", True)]
    assert told(QuantityJudging.put(at(0.3, capacity=0.5), 0.3)) == [("room", False)]
    assert told(QuantityJudging.read(at(0.7999999999999999), 0.8)) == [("present", True)]
    assert told(QuantityJudging.survey(at(0.7999999999999999), 0.8)) == [("at_least", True)]


def test_an_inhibitor_never_says_so():
    """Two figures that are the same amount hold it back, so rounding explains nothing."""
    for present in (0.8, 0.8000000000000002, 0.9):
        assert told(QuantityJudging.inhibitor(at(present), 0.8)) == [("inhibitor", False)]


def test_a_refused_write_says_so():
    limits = QuantityLimits(kind="real", minimum=0.1, capacity=0.6)
    assert told(QuantityWrites.added(limits, 0.4, (), 0.2).refused) == [("place_full", True)]
    assert told(QuantityWrites.added(limits, 0.4, (), 0.3).refused) == [("place_full", False)]
    assert told(QuantityWrites.removed(limits, 0.3, (), 0.2).refused) == [("below_minimum", True)]
    holds = [of_firing("real", take=0.2), of_firing("real", put=0.3)]
    assert told(QuantityWrites.set_to(limits, 0.4, holds, 0.1).refused) == [("place_full", True)]
    assert told(QuantityWrites.set_to(limits, 0.4, holds, 0.2).refused) == [("place_full", False)]
    assert told(QuantityWrites.set_to(limits, 0.4, (), math.nextafter(0.1, 0)).refused) == [("below_minimum", True)]
    reads = [of_firing("real", read=0.3)]
    assert told(QuantityWrites.set_to(limits, 0.4, reads, 0.3).refused) == [("amount_being_read", False)]


def test_a_sum_past_the_range_does_not_miss_by_rounding():
    largest = sys.float_info.max
    refused = QuantityWrites.set_to(QuantityLimits(kind="real"), largest, [of_firing("real", take=largest)], largest)
    [reason] = refused.refused
    assert (reason.asked, reason.had, reason.rounding) == (largest, largest, False)


def test_whole_numbers_are_not_rounded():
    assert told(QuantityJudging.take(at(10**12, kind="whole"), 10**12 + 1)) == [("minimum", False)]


def test_its_words_name_both_figures_and_what_to_do():
    assert QuantityComparing.rounding_words(0.1, 0.09999999999999992) == (
        "0.1 and 0.09999999999999992 are as close as rounding leaves them, and this place compares them exactly: a "
        "tolerance declared on it would take them as the same amount"
    )
