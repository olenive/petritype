"""At a real place an amount no more than the absolute tolerance, above 0, is nothing: it is refused where
it is added or removed from outside and where an arc declares it, and a firing that moves
only such amounts moves nothing (``QuantityComparing.nothing``, ``QuantityWrites``,
``ArcAmounts``)."""

import math
import sys

import pytest

from petritype.core.quantities import (
    ArcAmounts, QuantityComparing, QuantityHolds, QuantityLimits, QuantityRefusal, QuantityWrites,
)

LARGEST = sys.float_info.max
of_firing = QuantityHolds.of_firing


def place(absolute_tolerance=0.25, minimum=0.0, capacity=None) -> QuantityLimits:
    return QuantityLimits(kind="real", minimum=minimum, capacity=capacity, absolute_tolerance=absolute_tolerance)


WHOLE = QuantityLimits(kind="whole")


def a_step_more(number: float) -> float:
    return math.nextafter(number, math.inf)


@pytest.mark.parametrize("tolerance", [0.25, 0.1, 1e-6, 5e-324, 1e300])
@pytest.mark.parametrize("relative", [1e-9, 0.5])
def test_it_is_nothing_up_to_exactly_the_absolute_tolerance_whatever_the_relative_one(tolerance, relative):
    limits = QuantityLimits(kind="real", absolute_tolerance=tolerance, relative_tolerance=relative)
    for amount in (tolerance, math.nextafter(tolerance, 0), 0):
        assert QuantityComparing.nothing(limits, amount)
    assert not QuantityComparing.nothing(limits, a_step_more(tolerance))


def test_with_an_absolute_tolerance_of_0_or_none_0_alone_is_nothing():
    assert QuantityComparing.nothing(WHOLE, 0) and QuantityComparing.nothing(place(None), 0.0)
    assert not QuantityComparing.nothing(place(None), 5e-324) and not QuantityComparing.nothing(WHOLE, 1)


# From outside --------------------------------------------------------------------------


@pytest.mark.parametrize("write", [QuantityWrites.added, QuantityWrites.removed])
@pytest.mark.parametrize("limits, number, holds", [
    (place(capacity=4.0), 2.0, ()),
    (place(capacity=4.0), 0.0, ()),
    (place(capacity=4.0), 4.0, ()),
    (place(minimum=5.0), 2.0, ()),
    (place(), 2.0, (of_firing("real", read=2.0),)),
    (place(capacity=4.0), 2.0, (of_firing("real", take=1.0, put=3.0),)),
    (place(minimum=-3.0, capacity=-1.0), -2.0, ()),
], ids=["between", "empty", "full", "below its minimum", "being read", "held", "below 0"])
def test_an_amount_added_or_removed_that_is_nothing_is_refused_for_that_alone(write, limits, number, holds):
    for amount in (0.25, math.nextafter(0.25, 0), 5e-324):
        refused = write(limits, number, holds, amount)
        assert refused.number is None
        assert refused.refused == (QuantityRefusal(reason="within_tolerance", asked=amount, had=0.25),)
    told = [refusal.reason for refusal in write(limits, number, holds, a_step_more(0.25)).refused]
    assert "within_tolerance" not in told


def test_one_step_more_than_the_tolerance_is_added_and_removed():
    more = a_step_more(0.25)
    assert QuantityWrites.added(place(capacity=4.0), 2.0, (), more).number == 2.0 + more > 2.0
    assert QuantityWrites.removed(place(capacity=4.0), 2.0, (), more).number == 2.0 - more < 2.0


def test_an_empty_place_gives_nothing_away_a_little_at_a_time():
    """It would fit each time, and the place would land at 0 again."""
    assert QuantityComparing.no_more(place(0.1), 0.05, 0.0, (0.05, 0.0))
    assert QuantityWrites.removed(place(0.1), 0.0, (), 0.05).number is None
    assert QuantityWrites.removed(place(0.1, minimum=5.0), 2.0, (), 0.05).number is None


def test_with_an_absolute_tolerance_of_0_any_amount_above_0_moves():
    assert QuantityWrites.added(place(None), 0.0, (), 5e-324).number == 5e-324
    assert QuantityWrites.removed(place(None), 5e-324, (), 5e-324).number == 0.0
    assert QuantityWrites.added(WHOLE, 0, (), 1).number == 1 and QuantityWrites.removed(WHOLE, 1, (), 1).number == 0


def test_a_set_to_about_what_is_present_is_done():
    """It says what is there, and is no amount moved."""
    limits = place(0.1, capacity=4.0)
    for value in (2.0, 2.05, 1.95, 2.1):
        assert QuantityWrites.set_to(limits, 2.0, (), value).number == value


def test_its_words_name_the_place_the_amount_and_the_tolerance():
    assert QuantityComparing.nothing_words("Syrup", 0.05, 0.1) == (
        "the amount 0.05 is no more than the absolute tolerance 0.1 of quantitative place 'Syrup', and so is nothing there"
    )


# On an arc, and in a firing --------------------------------------------------------------


def test_a_fixed_amount_that_is_nothing_is_refused_on_an_arc():
    for amount in (0.25, math.nextafter(0.25, 0)):
        assert ArcAmounts.contradiction("Syrup", place(), amount) == (
            f"the amount {amount!r} is no more than the absolute tolerance 0.25 of quantitative place 'Syrup', and so is nothing "
            f"there"
        )
    assert ArcAmounts.contradiction("Syrup", place(), a_step_more(0.25)) is None
    assert ArcAmounts.contradiction("Syrup", place(None), 5e-324) is None
    assert ArcAmounts.contradiction("Bottles", WHOLE, 1) is None


def test_a_firing_moves_nothing_where_each_amount_is_nothing_at_its_own_place():
    fine, coarse, exact = place(0.01), place(0.25), place(None)
    moves_nothing = ArcAmounts.move_nothing
    assert moves_nothing([(coarse, 0.25)]) and not moves_nothing([(coarse, a_step_more(0.25))])
    assert moves_nothing([(coarse, 0.25), (fine, 0.01)])
    # A transfer of one amount: it is nothing where it is taken, and something where it is put.
    assert not moves_nothing([(coarse, 0.05), (fine, 0.05)])
    assert not moves_nothing([(fine, 0.05), (coarse, 0.05)])
    assert moves_nothing([(exact, 0.0), (coarse, 0.25), (WHOLE, 0)])
    assert not moves_nothing([(exact, 5e-324), (coarse, 0.25)]) and not moves_nothing([(coarse, 0.25), (WHOLE, 1)])
    assert moves_nothing(iter(())), "it has no amount at all"
