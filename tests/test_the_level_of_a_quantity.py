"""The level of a quantitative place: what is present, out, coming and available, and the
room, from the place's number and what each firing holds there.

What firings hold is added up from 0, one after another in the order given, so that
real numbers come out to the same bit in every library. Every figure here is asserted
exactly (``QuantityHolds``, ``QuantityLevels``)."""

import itertools
import math
import sys
from typing import Union

import pytest

from petritype.core.binding_functions import Level
from petritype.core.quantities import QuantityHold, QuantityHolds, QuantityLevels, QuantityLimits, QuantityStanding

TOP, BOTTOM = 2**63 - 1, -(2**63)
LARGEST = sys.float_info.max

of_firing = QuantityHolds.of_firing


def limits(kind, minimum=0, capacity=None) -> QuantityLimits:
    return QuantityLimits(kind=kind, minimum=minimum, capacity=capacity)


def level(place: QuantityLimits, number, holds=(), **own) -> Union[Level[int], Level[float]]:
    standing = QuantityLevels.standing(place, number, holds)
    return QuantityLevels.level(QuantityLevels.as_own_arcs_leave(standing, **own) if own else standing)


def test_amounts_are_added_from_0_in_the_order_given_and_never_compensated():
    tenths = [0.1] * 10
    assert QuantityHolds.total("real", tenths) == 0.9999999999999999
    assert sum(tenths) == math.fsum(tenths) == 1.0, "Python's own sums give another answer"
    assert QuantityHolds.total("real", [0.3, 0.2, 0.1]) == 0.6
    assert QuantityHolds.total("real", [0.1, 0.2, 0.3]) == 0.6000000000000001
    assert QuantityHolds.total("whole", [TOP, TOP]) == 2 * TOP
    for kind, kept in (("whole", int), ("real", float)):
        assert QuantityHolds.total(kind, ()) == 0 and type(QuantityHolds.total(kind, ())) is kept


@pytest.mark.parametrize("take, put, read, held", [
    (2, None, None, QuantityHold(take=2, coming=0)),
    (None, 3, None, QuantityHold(take=0, coming=3)),
    (2, 3, None, QuantityHold(take=2, coming=1)),
    (3, 2, None, QuantityHold(take=3, coming=0)),
    (2, None, 5, QuantityHold(take=2, coming=0, read=5)),
    (None, None, 5, QuantityHold(take=0, coming=0, read=5)),
])
def test_a_firing_holds_its_take_the_room_its_put_needs_beyond_that_and_its_read(take, put, read, held):
    assert of_firing("whole", take=take, put=put, read=read) == held


def test_a_real_place_s_holds_are_floats_also_where_they_are_0():
    held = of_firing("real", read=1.0)
    assert [type(figure) for figure in (held.take, held.coming)] == [float, float]
    assert of_firing("real", take=0.1, put=0.1 + 0.2).coming == 0.20000000000000004


def test_a_level_has_every_figure_of_the_place():
    assert level(limits("whole", 1, 20), 10, [of_firing("whole", 2, 5, 4), of_firing("whole", 1)]) == Level(
        amount=7, out=3, coming=3, minimum=1, capacity=20, available=3, room=7, reading=4,
    )


def test_a_place_without_a_capacity_has_no_room_told_and_nothing_coming():
    assert level(limits("real", 0.5), 2.0, [of_firing("real", put=1.0)]) == Level[float](
        amount=2.0, out=0.0, coming=0.0, minimum=0.5, capacity=None, available=1.5, room=None, reading=None,
    )


def test_several_reads_hold_the_largest_and_not_the_sum():
    reads = [of_firing("whole", read=amount) for amount in (3, 5, 4)]
    read = level(limits("whole", 1), 10, reads)
    assert (read.available, read.reading) == (5, 5)


def test_available_and_room_are_0_where_they_would_be_below_0():
    below_its_minimum = level(limits("whole", 5, 10), 3, [of_firing("whole", put=8)])
    assert (below_its_minimum.available, below_its_minimum.room) == (0, 0)
    read_past_its_minimum = level(limits("whole", 1), 3, [of_firing("whole", read=4)])
    assert read_past_its_minimum.available == 0


def test_a_minimum_below_0_counts_alone_where_nothing_is_read():
    balance = level(limits("whole", -500), 100)
    assert (balance.available, balance.reading) == (600, None)
    assert level(limits("whole", -500), 100, [of_firing("whole", read=30)]).available == 70


def test_the_room_is_reckoned_in_its_stated_order():
    room = level(limits("real", 0, 0.5), 0.2, [of_firing("real", take=0.1), of_firing("real", put=0.1)])
    assert (room.amount, room.out, room.coming) == (0.1, 0.1, 0.1)
    assert room.room == ((0.5 - 0.1) - 0.1) - 0.1 == 0.20000000000000004
    assert 0.5 - 0.1 - (0.1 + 0.1) == 0.2
    assert 0.5 - (0.1 + 0.1 + 0.1) == 0.19999999999999996


def test_a_capacity_of_0_is_a_capacity():
    overdraft = level(limits("whole", -10, 0), -4)
    assert (overdraft.capacity, overdraft.available, overdraft.room) == (0, 6, 4)


def test_a_transition_s_own_fixed_amounts_are_handed_as_gone():
    place = limits("whole", 1, 10)
    assert level(place, 6, take=2, put=3, read=1) == Level(
        amount=4, out=0, coming=1, minimum=1, capacity=10, available=3, room=5, reading=1,
    )
    assert level(place, 6, [of_firing("whole", read=4)], read=3).available == 2, "the larger read holds"


def test_an_own_take_leaves_what_is_present_less_it_and_not_the_number_less_a_new_total():
    first = [of_firing("real", take=0.7)]
    handed = level(limits("real"), 1.0, first, take=0.1)
    assert handed.amount == (1.0 - 0.7) - 0.1 == 0.20000000000000004
    assert level(limits("real"), 1.0, first + [of_firing("real", take=0.1)]).amount == 0.20000000000000007


def test_what_was_taken_before_a_set_is_out_and_no_longer_in_the_number():
    holds = QuantityHolds.as_a_set_leaves([of_firing("real", 2.5), of_firing("real", put=3.0)])
    assert [hold.before_set for hold in holds] == [True, True]
    after = level(limits("real", 1, 10), 4.0, holds)
    assert (after.amount, after.out, after.coming, after.room) == (4.0, 2.5, 3.0, 0.5)
    later = level(limits("real", 1, 10), 4.0, [*holds, of_firing("real", 1.0)])
    assert (later.amount, later.out) == (3.0, 3.5), "a take made since the set is in the number"


def test_a_whole_figure_past_the_range_is_handed_as_its_end_and_judged_by_what_it_is():
    place = limits("whole", BOTTOM)
    low = level(place, TOP, [of_firing("whole", TOP), of_firing("whole", TOP)])
    assert (low.amount, low.out, low.available) == (-TOP, TOP, 1)
    assert level(place, TOP).available == TOP
    wide = QuantityLevels.standing(limits("whole", BOTTOM, TOP), BOTTOM, [of_firing("whole", put=TOP)] * 2)
    assert QuantityLevels.level(wide).coming == TOP
    assert QuantityLevels.room(wide) == 1


def test_a_place_without_a_capacity_has_the_range_for_its_room():
    standing = QuantityLevels.standing(limits("whole"), TOP - 807, [of_firing("whole", put=500)])
    assert QuantityLevels.room(standing) == 307
    assert QuantityLevels.level(standing).room is None


def test_a_real_step_past_the_range_ends_at_it_and_never_gives_more_than_there_is():
    halves = [of_firing("real", LARGEST), of_firing("real", LARGEST)]
    emptied = QuantityLevels.standing(limits("real", -LARGEST), LARGEST, halves)
    assert emptied.out == math.inf
    handed = QuantityLevels.level(emptied)
    assert (handed.amount, handed.out, handed.available) == (-LARGEST, LARGEST, 0.0)
    assert QuantityLevels.room(emptied) == 0.0
    coming = QuantityLevels.standing(limits("real"), 0.0, [of_firing("real", put=LARGEST)] * 2)
    assert QuantityLevels.room(coming) == 0.0


def test_every_figure_is_of_the_places_kind():
    for kind, kept in (("whole", int), ("real", float)):
        settled = QuantityLimits(kind=kind, capacity=4)
        number = kept(3)
        for figures in itertools.chain(
            level(settled, number, [of_firing(kind, read=kept(1))]), level(settled, number, take=kept(1)),
        ):
            assert type(figures[1]) in (kept, type(None)), figures


def test_the_values_are_frozen():
    standing = QuantityLevels.standing(limits("whole"), 3)
    for value in (of_firing("whole", 1), standing, QuantityLevels.level(standing)):
        assert isinstance(value, (QuantityHold, QuantityStanding, Level))
        assert hash(value) == hash(value.model_copy())
        with pytest.raises(ValueError):
            setattr(value, next(iter(type(value).model_fields)), 5)
