"""The number a quantitative place keeps, after a landing, a failure, a set and a write from
outside, and what a save writes.

A landing changes the number once, less the take and then plus the put; a failure leaves it.
A sum that rounding alone parts from a limit, on either side, ends at the limit. What was taken before a
set comes back, added, if its firing fails. A write is refused whole, every reason told
(``QuantityNumbers``, ``QuantityWrites``)."""

import math
import sys

import pytest

from petritype.core.quantities import (
    NamedAmountAt, NamedAmounts, QuantityHolds, QuantityJudging, QuantityLevels, QuantityLimits, QuantityNumbers,
    QuantityRefusal, QuantityWrite, QuantityWrites,
)

TOP = 2**63 - 1

of_firing = QuantityHolds.of_firing
standing = QuantityLevels.standing


def limits(kind, minimum=0, capacity=None) -> QuantityLimits:
    return QuantityLimits(kind=kind, minimum=minimum, capacity=capacity)


def level(*given):
    return QuantityLevels.level(standing(*given))


def refused(*reasons) -> QuantityWrite:
    return QuantityWrite(
        number=None, refused=tuple(QuantityRefusal(reason=why, asked=asked, had=had) for why, asked, had in reasons),
    )


def done(number) -> QuantityWrite:
    return QuantityWrite(number=number)


def as_much_as_fits(place, number, **which):
    return NamedAmounts.as_much_as_fits((NamedAmountAt(standing=standing(place, number), **which),))


# A landing and a failure -------------------------------------------------------------


def test_a_landing_takes_and_then_puts():
    assert QuantityNumbers.landed(limits("whole", 0, 9), 7, of_firing("whole", 3, 5), 5) == 9
    # The put first would land at 0.30000000000000004.
    assert QuantityNumbers.landed(limits("real"), 0.3, of_firing("real", 0.1, 0.1), 0.1) == 0.3
    assert (0.3 - 0.1) + 0.1 == 0.3 and (0.3 + 0.1) - 0.1 == 0.30000000000000004


def test_what_is_left_to_the_transition_function_reserves_its_most_and_frees_what_it_does_not_use():
    place = limits("real", 0, 3)
    up_to_2 = of_firing("real", put=2.0)
    assert level(place, 0.0, [up_to_2]).room == 1.0
    assert level(place, QuantityNumbers.landed(place, 0.0, up_to_2, 0.5)).room == 2.5


def test_filling_a_place_that_rounding_would_carry_past_its_capacity_lands_at_it():
    dissolved = limits("real", 0, 0.9)
    room = as_much_as_fits(dissolved, 0.3, puts=True)
    assert room == level(dissolved, 0.3).room == 0.6000000000000001
    assert 0.3 + room == 0.9000000000000001
    assert QuantityNumbers.landed(dissolved, 0.3, of_firing("real", put=room), room) == 0.9
    assert QuantityWrites.added(dissolved, 0.3, (), room) == done(0.9)


def test_emptying_a_place_that_rounding_would_carry_below_its_minimum_lands_at_it():
    vat = limits("real", 0.1)
    available = as_much_as_fits(vat, 0.7, takes=True)
    assert available == level(vat, 0.7).available == 0.6
    out = of_firing("real", take=available)
    assert level(vat, 0.7, [out]).amount == 0.09999999999999998
    assert QuantityNumbers.landed(vat, 0.7, out) == 0.1
    assert QuantityWrites.removed(vat, 0.7, (), available) == done(0.1)


def test_ten_takes_of_a_tenth_in_flight_at_once():
    place, tenth = limits("real"), of_firing("real", take=0.1)
    for already in range(10):
        assert QuantityJudging.take(standing(place, 1.0, [tenth] * already), 0.1) == ()
    handed = level(place, 1.0, [tenth] * 10)
    assert (handed.out, handed.amount) == (0.9999999999999999, 1.1102230246251565e-16)
    number = 1.0
    for _ in range(10):
        number = QuantityNumbers.landed(place, number, tenth)
    assert number == 0.0, "1.3877787807814457e-16 is what rounding left of nothing"


def test_a_put_beside_a_fixed_take_lands_at_the_capacity():
    mix = limits("real", 0, 0.5)
    there = standing(mix, 0.3)
    handed = QuantityLevels.level(QuantityLevels.as_own_arcs_leave(there, take=0.1))
    assert (handed.amount, handed.room) == (0.19999999999999998, 0.30000000000000004)
    room = NamedAmounts.as_much_as_fits((NamedAmountAt(standing=there, puts=True, fixed_take=0.1),))
    assert room == 0.3, "less the take, no more than the room of 0.2 before it"
    assert QuantityJudging.put(there, room, 0.1) == QuantityJudging.put(there, handed.room, 0.1) == ()
    assert QuantityNumbers.landed(mix, 0.3, of_firing("real", 0.1, room), room) == 0.5


def test_a_put_beside_a_named_take_that_its_function_made_by_adding_fits_though_it_is_a_step_more():
    mix = standing(limits("real", 0, 0.5), 0.3)
    handed = QuantityLevels.level(mix)
    assert (handed.available, handed.room) == (0.3, 0.2)
    assert QuantityJudging.take(mix, 0.1) == ()
    assert (0.1 + 0.2) - 0.1 == 0.20000000000000004
    assert QuantityJudging.put(mix, 0.1 + 0.2, own_take=0.1) == ()
    (held_back,) = QuantityJudging.put(mix, 0.301, own_take=0.1)
    assert (held_back.by, held_back.asked, held_back.had) == ("room", 0.301 - 0.1, 0.2)


def test_the_order_firings_land_in_can_change_a_real_number_by_a_step_and_not_what_fits():
    vessel, puts = limits("real", 0, 1), [0.3, 0.2, 0.1]
    holds = [of_firing("real", put=put) for put in puts]
    assert (level(vessel, 0.0, holds).coming, level(vessel, 0.0, holds).room) == (0.6, 0.4)

    def landed_in(order):
        number = 0.0
        for put in order:
            number = QuantityNumbers.landed(vessel, number, of_firing("real", put=put), put)
        return number, level(vessel, number).room, QuantityJudging.put(standing(vessel, number), 0.4) == ()

    assert landed_in(puts) == (0.6, 0.4, True)
    assert landed_in(puts[::-1]) == (0.6000000000000001, 0.3999999999999999, True)


def test_a_landing_that_rounding_leaves_a_step_short_of_the_capacity_lands_at_it():
    place = limits("real", 0, 0.9)
    room = level(place, 0.2).room
    assert room == 0.7
    assert 0.2 + room == 0.8999999999999999
    assert QuantityNumbers.landed(place, 0.2, of_firing("real", put=room), room) == 0.9


def test_a_landing_lifts_to_the_minimum_only_a_place_it_took_from():
    low = limits("whole", 5)
    assert QuantityNumbers.landed(low, 2, of_firing("whole", put=1), 1) == 3
    assert QuantityNumbers.landed(low, 2, of_firing("whole", take=0, put=1), 1) == 3, "a take of 0 took nothing"
    assert QuantityWrites.added(low, 2, (), 1) == done(3)


def test_a_failure_does_not_touch_the_number():
    assert QuantityNumbers.failed(limits("real"), 0.3, of_firing("real", take=0.1)) == 0.3
    # A take put back by adding would not return to where it was.
    assert (0.9 - 0.2) + 0.2 == 0.8999999999999999
    assert QuantityNumbers.failed(limits("real"), 0.9, of_firing("real", take=0.2)) == 0.9


def test_a_landing_ends_at_the_range_where_no_capacity_is_declared():
    largest = sys.float_info.max
    assert QuantityNumbers.landed(limits("real"), largest, of_firing("real", put=1e292), 1e292) == largest
    assert QuantityNumbers.landed(limits("whole"), TOP - 5, of_firing("whole", put=5), 5) == TOP


# A set while firings are out ----------------------------------------------------------


TANK = limits("real", 1, 10)
DRAIN, FILL = of_firing("real", take=2.5), of_firing("real", put=3.0)


def test_a_set_makes_what_is_present_the_number_set():
    before = level(TANK, 6.0, [DRAIN, FILL])
    assert (before.amount, before.out, before.coming, before.room) == (3.5, 2.5, 3.0, 1.0)
    assert QuantityWrites.set_to(TANK, 6.0, [DRAIN, FILL], 4.0) == done(4.0)
    drain, fill = QuantityHolds.as_a_set_leaves([DRAIN, FILL])
    after = level(TANK, 4.0, [drain, fill])
    assert (after.amount, after.out, after.coming, after.room) == (4.0, 2.5, 3.0, 0.5)
    assert QuantityNumbers.saved(TANK, 4.0, [drain, fill]) == 6.5
    cancelled, landed = QuantityNumbers.failed(TANK, 4.0, drain), QuantityNumbers.landed(TANK, 4.0, drain)
    assert (cancelled, landed) == (6.5, 4.0)
    assert QuantityNumbers.landed(TANK, cancelled, fill, 3.0) == 9.5
    assert QuantityNumbers.landed(TANK, landed, fill, 3.0) == 7.0


def test_a_set_is_refused_past_the_capacity_below_the_minimum_or_while_the_place_is_read():
    def set_to(value, *more):
        return QuantityWrites.set_to(TANK, 6.0, [DRAIN, FILL, *more], value)

    assert set_to(4.5) == done(4.5), "exactly the capacity in all"
    assert set_to(1.0) == done(1.0), "less than before, and still the minimum"
    assert set_to(5.0) == refused(("place_full", 10.5, 10.0))
    assert set_to(0.5) == refused(("below_minimum", 0.5, 1.0))
    gauge = of_firing("real", read=1.0)
    assert set_to(4.0, gauge) == refused(("amount_being_read", 4.0, 1.0))
    assert set_to(5.0, gauge) == refused(("place_full", 10.5, 10.0), ("amount_being_read", 5.0, 1.0))
    assert set_to(0.5, gauge) == refused(("below_minimum", 0.5, 1.0), ("amount_being_read", 0.5, 1.0))


def test_a_set_adds_what_is_out_and_then_what_is_coming_to_the_number_set():
    place = limits("real", 0, 0.6)
    holds = [of_firing("real", take=0.2), of_firing("real", put=0.3)]
    assert (0.1 + 0.2) + 0.3 == 0.6000000000000001 and 0.1 + (0.2 + 0.3) == 0.6
    assert QuantityWrites.set_to(place, 0.2, holds, 0.1) == done(0.1), "the same amount as the capacity"
    assert QuantityWrites.set_to(place, 0.2, holds, 0.2) == refused(("place_full", (0.2 + 0.2) + 0.3, 0.6))


def test_a_set_past_the_range_is_refused_where_no_capacity_is_declared():
    took = [of_firing("whole", take=10)]
    assert QuantityWrites.set_to(limits("whole"), 10, took, TOP - 10) == done(TOP - 10)
    assert QuantityWrites.set_to(limits("whole"), 10, took, TOP - 9) == refused(("place_full", TOP, TOP))
    largest = sys.float_info.max
    whole_out = [of_firing("real", take=largest)]
    assert QuantityWrites.set_to(limits("real"), largest, whole_out, largest) == refused(("place_full", largest, largest))


def test_a_set_below_the_minimum_may_raise_a_place_that_stands_lower():
    assert QuantityWrites.set_to(limits("whole", 5), 2, (), 3) == done(3)
    assert QuantityWrites.set_to(limits("whole", 5), 2, (), 2) == done(2)
    assert QuantityWrites.set_to(limits("whole", 5), 2, (), 1) == refused(("below_minimum", 1, 5))


def test_a_set_to_what_is_present_is_done_though_that_shows_a_step_below_the_minimum():
    """What is present may show a step past a limit while a firing is out, and a set to it is
    not less than before. It is the same amount as the minimum, and so sets that."""
    place, out = limits("real", -0.1, 1), of_firing("real", take=0.30000000000000004)
    assert QuantityJudging.take(standing(place, 0.2), 0.30000000000000004) == ()
    assert level(place, 0.2, [out]).amount == -0.10000000000000003
    assert QuantityWrites.set_to(place, 0.2, [out], -0.10000000000000003) == done(-0.1)
    assert QuantityNumbers.landed(place, 0.2, out) == -0.1


def test_what_comes_back_after_a_set_ends_at_the_capacity():
    place = limits("real", 0, 0.9)
    taken = QuantityHolds.as_a_set_leaves([of_firing("real", take=0.6000000000000001)])
    assert QuantityWrites.set_to(place, 0.8, [of_firing("real", take=0.6)], 0.3) == done(0.3)
    assert QuantityNumbers.failed(place, 0.3, taken[0]) == 0.9
    assert QuantityNumbers.saved(place, 0.3, taken) == 0.9


def test_a_save_writes_the_exact_number_where_there_was_no_set_and_adds_a_total_where_there_was():
    place = limits("real")
    holds = [of_firing("real", take=take) for take in (0.2, 0.3)]
    assert QuantityNumbers.saved(place, 0.7, holds) == 0.7
    assert QuantityNumbers.saved(place, 0.1, QuantityHolds.as_a_set_leaves(holds)) == 0.1 + (0.2 + 0.3) == 0.6
    assert (0.1 + 0.2) + 0.3 == 0.6000000000000001


# Adding and removing --------------------------------------------------------------------


def test_an_amount_past_the_room_is_not_added():
    place = limits("whole", 0, 10)
    holds = [of_firing("whole", put=3)]
    assert QuantityWrites.added(place, 5, holds, 2) == done(7)
    assert QuantityWrites.added(place, 5, holds, 3) == refused(("place_full", 3, 2))
    assert QuantityWrites.added(limits("whole"), TOP - 1, (), 2) == refused(("place_full", 2, 1))


def test_an_amount_that_a_read_or_the_minimum_keeps_is_not_removed():
    wine, taste = limits("whole", 1), of_firing("whole", take=2, read=5)
    assert QuantityWrites.removed(wine, 10, [taste], 3) == done(7)
    assert QuantityWrites.removed(wine, 10, [taste], 4) == refused(("amount_being_read", 4, 3))
    assert QuantityWrites.removed(wine, 10, [taste], 8) == refused(("below_minimum", 8, 7), ("amount_being_read", 8, 3))
    assert QuantityWrites.removed(limits("whole", 5), 3, (), 1) == refused(("below_minimum", 1, 0))
    assert QuantityWrites.set_to(wine, 10, [taste], 9) == refused(("amount_being_read", 9, 5))


@pytest.mark.parametrize("kind, amount, words", [
    ("whole", 1, None),
    ("real", 0.1, None),
    ("real", 2, None),
    ("whole", 0, "the amount is 0: an amount added or removed is above 0"),
    ("real", -0.5, "the amount is -0.5: an amount added or removed is above 0"),
    ("whole", 2.0, "the amount is 2.0, a float, not a whole number, which is an int"),
    ("real", math.nan, "the amount is nan: a real number is finite"),
])
def test_an_amount_added_or_removed_is_above_0(kind, amount, words):
    assert QuantityWrites.contradiction(kind, amount) == words


# The story of one place -------------------------------------------------------------------


def test_wine_tasted_poured_and_restocked():
    """``Taste`` takes 2, reads 5 and surveys what is left; ``Pour`` takes 3; ``Restock``,
    inhibited at 4, puts 7."""
    wine, taste, pour = limits("whole", 1), of_firing("whole", take=2, read=5), of_firing("whole", take=3)

    def tasting(*earlier):
        there = standing(wine, 10, earlier)
        return (
            QuantityJudging.take(there, 2, own_read=5) + QuantityJudging.survey(there, 1, take=2, read=5) == (),
            QuantityLevels.as_own_arcs_leave(there, take=2).amount, QuantityJudging.surveyed(there, take=2, read=5),
        )

    assert [tasting(), tasting(taste)] == [(True, 8, 3), (True, 6, 1)]
    assert tasting(taste, taste)[:2] == (False, 4)

    one_out = level(wine, 10, [taste])
    assert (one_out.amount, one_out.out, one_out.available, one_out.room) == (8, 2, 3, None)
    two_out = level(wine, 10, [taste, taste])
    assert (two_out.amount, two_out.reading, two_out.available) == (6, 5, 1)

    number = 10
    for _ in range(2):
        number = QuantityNumbers.landed(wine, number, taste)
    assert number == 6
    assert QuantityJudging.inhibitor(standing(wine, number), 4) != ()
    number = QuantityNumbers.landed(wine, number, pour)
    assert number == 3
    assert QuantityJudging.inhibitor(standing(wine, number), 4) == ()
    assert QuantityNumbers.landed(wine, number, of_firing("whole", put=7), 7) == 10


def test_the_reaction_s_figures():
    """Up to 1.0 of acid reacts at each firing; its gas dissolves in proportion to the room
    left in the water, and the rest escapes."""
    acid, dissolved, escaped = 3.0, 0.0, 0.0
    anywhere, water = limits("real"), limits("real", 0, 2)
    moved = []
    while (extent := min(level(anywhere, acid).available, 1.0)) > 0:
        room = level(water, dissolved).room
        into_water = min(extent * room / water.capacity, room)
        into_air = extent - into_water
        moved.append((into_water, into_air))
        acid = QuantityNumbers.landed(anywhere, acid, of_firing("real", take=extent))
        dissolved = QuantityNumbers.landed(water, dissolved, of_firing("real", put=into_water), into_water)
        escaped = QuantityNumbers.landed(anywhere, escaped, of_firing("real", put=into_air), into_air)
    assert moved == [(1.0, 0.0), (0.5, 0.5), (0.25, 0.75)]
    assert (acid, dissolved, escaped) == (0.0, 1.75, 1.25)
