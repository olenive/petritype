"""Whether an amount fits what stands at its place, and what holds it back where it does
not: a take by the minimum and by what is being read, a put by the room, a read by what is
present, a survey's ``at_least`` and an inhibitor arc. An amount of exactly the figure
handed fits. "As much as fits" answers the largest that fits at every arc naming it
(``QuantityJudging``, ``NamedAmounts``)."""

import math
import sys

import pytest

from petritype.core.quantities import (
    NamedAmountAt, NamedAmounts, QuantityHeldBack, QuantityHolds, QuantityJudging, QuantityLevels, QuantityLimits,
    QuantityStanding,
)

TOP = 2**63 - 1

of_firing = QuantityHolds.of_firing


def at(kind, number, *holds, minimum=0, capacity=None) -> QuantityStanding:
    return QuantityLevels.standing(QuantityLimits(kind=kind, minimum=minimum, capacity=capacity), number, holds)


def back(by, asked, had) -> QuantityHeldBack:
    return QuantityHeldBack(by=by, asked=asked, had=had)


def wine(number, *tastes) -> QuantityStanding:
    return at("whole", number, *tastes, minimum=1)


TASTE = of_firing("whole", take=2, read=5)


# A take ------------------------------------------------------------------------


def test_a_take_of_exactly_what_is_available_fits_and_one_more_is_held_back_by_the_minimum():
    assert QuantityJudging.take(wine(10), 9) == ()
    assert QuantityJudging.take(wine(10), 10) == (back("minimum", 10, 9),)


def test_a_take_and_a_read_of_one_firing_add_up_and_the_larger_of_the_read_and_the_minimum_is_left():
    assert QuantityJudging.take(wine(7), 2, own_read=5) == ()
    short = QuantityJudging.take(wine(6), 2, own_read=5)
    assert short == (back("own_read", 2, 1),)
    assert not QuantityJudging.waits_for_a_read(short), "no other firing's end would let it fit"
    assert QuantityJudging.take(at("whole", 7, minimum=6), 2, own_read=5) == (back("minimum", 2, 1),)


def test_a_take_that_fits_but_for_what_others_read_is_told_apart():
    one_out, two_out = wine(10, TASTE), wine(10, TASTE, TASTE)
    pour = QuantityJudging.take(one_out, 3)
    assert pour == () and not QuantityJudging.waits_for_a_read(pour)
    waiting = QuantityJudging.take(two_out, 3)
    assert waiting == (back("read", 3, 1),) and QuantityJudging.waits_for_a_read(waiting)


def test_a_take_past_the_minimum_too_waits_for_no_read():
    both = QuantityJudging.take(wine(10, TASTE, TASTE), 6)
    assert both == (back("minimum", 6, 5), back("read", 6, 1))
    assert not QuantityJudging.waits_for_a_read(both)
    every = QuantityJudging.take(wine(10, TASTE, TASTE), 6, own_read=2)
    assert every == (back("minimum", 6, 5), back("own_read", 6, 4), back("read", 6, 1))


def test_the_smallest_figure_told_is_what_is_available():
    standing = wine(10, TASTE, TASTE)
    held_back = QuantityJudging.take(standing, 6)
    assert min(reason.had for reason in held_back) == QuantityLevels.available(standing) == 1


def test_a_take_from_a_place_below_its_minimum_is_held_back_and_0_fits():
    assert QuantityJudging.take(wine(0), 1) == (back("minimum", 1, 0),)
    assert QuantityJudging.take(wine(0), 0) == ()


def test_a_balance_may_be_taken_below_0_to_its_minimum():
    balance = at("whole", 100, minimum=-500)
    assert QuantityJudging.take(balance, 600) == ()
    assert QuantityJudging.take(balance, 601) == (back("minimum", 601, 600),)


def test_an_order_larger_than_the_stock_is_told_with_both_figures():
    """``Sell`` takes 3 of 5; the next order is for 8."""
    assert QuantityJudging.take(at("whole", 5), 3) == ()
    assert QuantityJudging.take(at("whole", 2), 8) == (back("minimum", 8, 2),)


# A put -------------------------------------------------------------------------


def test_a_put_of_exactly_the_room_fits_and_one_more_is_held_back_by_it():
    crates = at("whole", 4, of_firing("whole", put=1), capacity=9)
    assert QuantityJudging.put(crates, 4) == ()
    assert QuantityJudging.put(crates, 5) == (back("room", 5, 4),)


def test_a_put_beside_a_fixed_take_is_compared_with_the_room_that_take_leaves():
    standing = at("whole", 9, capacity=9)
    left = QuantityLevels.as_own_arcs_leave(standing, take=2)
    assert QuantityJudging.put(left, 2) == ()
    assert QuantityJudging.put(left, 3) == (back("room", 3, 2),)


def test_a_put_beside_a_named_take_is_compared_less_that_take():
    standing = at("whole", 9, capacity=9)
    assert QuantityJudging.put(standing, 2, named_take=2) == ()
    assert QuantityJudging.put(standing, 1, named_take=2) == ()
    assert QuantityJudging.put(standing, 3, named_take=2) == (back("room", 1, 0),)


def test_the_range_holds_a_put_where_no_capacity_is_declared():
    """Two firings put 500 each: each alone fits, both together do not."""
    nearly = 9_223_372_036_854_775_000
    assert QuantityJudging.put(at("whole", nearly), 500) == ()
    assert QuantityJudging.put(at("whole", nearly, of_firing("whole", put=500)), 500) == (back("room", 500, 307),)
    largest = sys.float_info.max
    assert QuantityJudging.put(at("real", 0.0), largest) == ()
    assert QuantityJudging.put(at("real", 0.0, of_firing("real", put=largest)), 1e300) == (back("room", 1e300, 0.0),)


# A read, a survey and an inhibitor ------------------------------------------------


def test_a_read_needs_its_amount_present_whatever_the_minimum():
    assert QuantityJudging.read(at("whole", 5, minimum=8), 5) == ()
    assert QuantityJudging.read(at("whole", 7, of_firing("whole", take=3)), 5) == (back("present", 5, 4),)
    assert QuantityJudging.read(wine(10, TASTE), 8) == (), "reads are shared"


def test_a_survey_hands_what_its_firing_s_own_take_and_read_leave():
    assert QuantityJudging.surveyed(wine(10), take=2, read=5) == 3
    assert QuantityJudging.surveyed(wine(10, TASTE), take=2, read=5) == 1
    assert QuantityJudging.surveyed(wine(10, TASTE)) == 8, "what others read is present"
    assert QuantityJudging.survey(wine(10, TASTE), 1, take=2, read=5) == ()
    assert QuantityJudging.survey(wine(10, TASTE), 2, take=2, read=5) == (back("at_least", 2, 1),)


def test_a_survey_takes_off_the_take_and_then_the_read():
    assert QuantityJudging.surveyed(at("real", 1.0), take=0.7, read=0.1) == (1.0 - 0.7) - 0.1 == 0.20000000000000004
    assert (1.0 - 0.1) - 0.7 == 0.20000000000000007


def test_a_survey_with_no_at_least_never_holds_back_a_number_below_0_included():
    balance = at("whole", 100, minimum=-500)
    assert QuantityJudging.surveyed(balance, take=600) == -500
    assert QuantityJudging.survey(balance, None, take=600) == ()
    assert QuantityJudging.survey(balance, 0, take=600) == (back("at_least", 0, -500),)


def test_an_inhibitor_counts_what_is_present_and_not_what_is_out():
    assert QuantityJudging.inhibitor(at("real", 2.4, of_firing("real", take=1.0)), 1.5) == ()
    assert QuantityJudging.inhibitor(at("real", 1.5), 1.5) == (back("inhibitor", 1.5, 1.5),)
    assert QuantityJudging.inhibitor(wine(3, of_firing("whole", read=3)), 4) == ()
    assert QuantityJudging.inhibitor(wine(6), 4) == (back("inhibitor", 4, 6),)


# As much as fits ------------------------------------------------------------------


def takes(standing):
    return NamedAmountAt(standing=standing, takes=True)


def puts(standing):
    return NamedAmountAt(standing=standing, puts=True)


def test_as_much_as_fits_is_the_smallest_of_what_each_arc_allows_and_its_most():
    tank, trough = takes(wine(10)), puts(at("whole", 3, capacity=9))
    fits = NamedAmounts.as_much_as_fits
    assert fits((tank,)) == 9
    assert fits((tank, trough)) == 6
    assert fits((tank, trough), most=4) == 4
    assert fits((tank, trough), least=6) == 6
    assert fits((tank, trough), least=7) is None
    assert fits((tank, puts(at("whole", 0)))) == 9, "a place without a capacity bounds nothing"
    assert fits((puts(at("whole", TOP - 5)),), most=9) == 5, "but for the range"


def test_an_amount_put_back_where_it_is_taken_from_is_bounded_by_the_take_alone():
    full = at("whole", 9, capacity=9)
    assert NamedAmounts.as_much_as_fits((NamedAmountAt(standing=full, takes=True, puts=True),)) == 9


def test_as_much_as_fits_counts_the_transition_s_own_read():
    own = QuantityLevels.as_own_arcs_leave(wine(10), read=5)
    assert QuantityLevels.level(own).available == NamedAmounts.as_much_as_fits((takes(own),)) == 5
    assert QuantityJudging.take(wine(10), 5, own_read=5) == ()


def test_as_much_as_fits_answers_0_where_its_least_allows():
    """Whether a firing that moves nothing is a binding is for whoever asks."""
    assert NamedAmounts.as_much_as_fits((takes(wine(1)),)) == 0
    assert NamedAmounts.as_much_as_fits((takes(wine(1)),), least=1) is None


def test_as_much_as_fits_with_a_least_and_a_most_over_an_enabling_degree():
    """``x``, least 3, of 10 present."""
    def fits(most, *earlier):
        return NamedAmounts.as_much_as_fits((takes(at("whole", 10, *earlier)),), least=3, most=most)

    four, ten = of_firing("whole", take=4), of_firing("whole", take=10)
    assert [fits(4), fits(4, four), fits(4, four, four)] == [4, 4, None]
    assert [fits(10), fits(10, ten)] == [10, None]


def test_an_amount_is_of_its_places_kind_whatever_its_most_is_written_as():
    amount = NamedAmounts.as_much_as_fits((takes(at("real", 5.0)),), most=1)
    assert amount == 1.0 and type(amount) is float


@pytest.mark.parametrize("places, least, most, words", [
    ((), 0, None, "as much as fits is given no arc that names its amount"),
    ((NamedAmountAt(standing=at("whole", 1)),), 0, 5, "as much as fits is given no arc that names its amount"),
    ((takes(at("whole", 1)), puts(at("real", 1.0))), 0, None,
     "as much as fits is given a whole place and a real one for one amount"),
    ((takes(at("whole", 1)),), -1, None, "the least of as much as fits is -1: it is 0 or more"),
    ((takes(at("whole", 1)),), 0, 0, "the most of as much as fits is 0: it is above 0"),
    ((takes(at("whole", 1)),), 5, 4, "the least of as much as fits, 5, is above its most, 4"),
    ((takes(at("whole", 1)),), 0.5, None,
     "the least of as much as fits is 0.5, a float, not a whole number, which is an int"),
    ((takes(at("real", 1.0)),), 0, math.inf, "the most of as much as fits is inf: a real number is finite"),
    ((puts(at("real", 1.0)),), 0, None, "as much as fits is given no most, and no place bounds its amount"),
])
def test_what_contradicts_itself_is_refused_in_words(places, least, most, words):
    assert NamedAmounts.contradiction(places, least, most) == words
    with pytest.raises(ValueError) as refused:
        NamedAmounts.as_much_as_fits(places, least, most)
    assert str(refused.value) == words


def test_no_most_is_needed_where_a_place_bounds_the_amount():
    for place in (takes(at("real", 1.0)), puts(at("real", 1.0, capacity=2.0))):
        assert NamedAmounts.contradiction((place, puts(at("real", 1.0)))) is None
