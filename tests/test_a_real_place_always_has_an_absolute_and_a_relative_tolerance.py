"""A real place always has two tolerances. A comparison there allows the absolute one plus the
relative one times the largest number the comparison uses, so nothing there is compared
exactly, and what rounding leaves of an amount is that amount
(``QuantityComparing.allowed``). The absolute one alone says what is nothing."""

import math
from typing import Any

import pytest

from petritype import (
    Arcs, NestedNets, Net, NetOperations, Place, PlaceFullError, QuantitativePlace, Transition,
)
from petritype.core.quantities import (
    ArcAmounts, BatchAmounts, BatchAmountsAt, NamedAmountAt, NamedAmounts, QuantityComparing, QuantityHolds,
    QuantityJudging, QuantityLevels, QuantityLimits, QuantityNumbers, QuantityStanding, QuantityWrites,
)

of_firing = QuantityHolds.of_firing


def real(minimum=0.0, capacity=None, **tolerances) -> QuantityLimits:
    return QuantityLimits(kind="real", minimum=minimum, capacity=capacity, **tolerances)


def at(number, *holds, minimum=0.0, capacity=None, **tolerances) -> QuantityStanding:
    return QuantityLevels.standing(real(minimum, capacity, **tolerances), number, holds)


# What a place has ----------------------------------------------------------------------


def test_a_real_place_has_both_where_it_declares_neither_and_a_whole_one_has_neither():
    for place in (QuantitativePlace("Vat", "real"), QuantitativePlace("Vat", "real", absolute_tolerance=None)):
        assert (place.absolute_tolerance, place.relative_tolerance) == (0.0, 1e-9)
        assert type(place.absolute_tolerance) is float
        assert (place._limits.absolute_tolerance, place._limits.relative_tolerance) == (0.0, 1e-9)
    till = QuantitativePlace("Till", "whole", 3)
    assert (till.absolute_tolerance, till.relative_tolerance) == (None, None)
    net = NetOperations.build([QuantitativePlace("Vat", "real"), till])
    vat, coins = NestedNets.level(net, "Vat"), NestedNets.level(net, "Till")
    assert (vat.absolute_tolerance, vat.relative_tolerance) == (0.0, 1e-9)
    assert (coins.absolute_tolerance, coins.relative_tolerance) == (None, None)


def test_the_old_name_is_gone():
    old: Any = {"tolerance": 0.1}
    with pytest.raises(TypeError, match="tolerance"):
        QuantitativePlace("Vat", "real", **old)
    assert not hasattr(QuantitativePlace("Vat", "real"), "tolerance")


# The difference allowed ----------------------------------------------------------------


@pytest.mark.parametrize("tolerances, numbers, difference", [
    ({}, (0.4, 0.1), 0.4 * 1e-9), ({}, (0.0, 0.0), 0.0), ({}, (-3.0, 2.0), 3.0 * 1e-9),
    ({"absolute_tolerance": 0.25, "relative_tolerance": 0.5}, (1.0, -3.0), 1.75),
    # A sum past the range is taken as its end, so an infinity is never the same amount as a number.
    ({"absolute_tolerance": 1.7e308, "relative_tolerance": 0.5}, (math.inf, 1.0), 1.7976931348623157e308),
])
def test_it_is_the_absolute_plus_the_relative_times_the_largest_without_its_sign(tolerances, numbers, difference):
    assert QuantityComparing.allowed(real(**tolerances), numbers) == difference


def test_whole_numbers_are_allowed_no_difference():
    assert QuantityComparing.allowed(QuantityLimits(kind="whole"), (10**18, 3)) == 0


@pytest.mark.parametrize("judged", [
    # Each asks 500 more than there is, which one part in a thousand million of the number named
    # allows, and of the others would not.
    lambda: QuantityJudging.take(at(-1e12 + 4500.0, minimum=-1e12), 5000.0),  # what is present, and the minimum
    lambda: QuantityJudging.take(at(1e12 + 4500.0, of_firing("real", take=1e12)), 5000.0),  # what firings took
    lambda: QuantityJudging.put(at(1e12 - 4500.0, capacity=1e12), 5000.0),  # the capacity, and what is present
    lambda: QuantityJudging.put(at(0.0, of_firing("real", put=1e12 - 4500.0), capacity=1e12), 5000.0),  # coming, and the capacity
    lambda: QuantityJudging.put(at(-4500.0, capacity=0.0), 1e12 + 5000.0, named_take=1e12),  # the amount asked
    lambda: QuantityJudging.read(at(1e12), 1e12 + 500.0),
    lambda: QuantityJudging.survey(at(1e12), 5000.0, take=1e12 - 4500.0),
])
def test_the_numbers_a_comparison_uses_are_what_it_allows_by(judged):
    assert not judged()


@pytest.mark.parametrize("judged", [
    lambda: QuantityJudging.take(at(4505.0, minimum=5.0, capacity=1e12), 5000.0),  # the capacity is not used
    lambda: QuantityJudging.take(at(4505.0, of_firing("real", put=1e12), minimum=5.0), 5000.0),  # nor what is coming
    lambda: QuantityJudging.put(at(-4496.0, capacity=4.0, minimum=-1e12), 5000.0),  # nor the minimum
    lambda: QuantityJudging.read(at(5.0, minimum=-1e12, capacity=1e12), 5.001),
    lambda: QuantityJudging.survey(at(5.0, minimum=-1e12, capacity=1e12), 5.001),
])
def test_a_number_the_comparison_does_not_use_allows_nothing(judged):
    assert judged()


def test_what_is_coming_counts_where_it_is_the_largest():
    """1500 more than fits is within one part in a thousand million of 2e12, and not of the capacity."""
    limits, coming = real(minimum=-1e12, capacity=1e12), of_firing("real", put=2e12)
    filling = QuantityLevels.standing(limits, -1e12, [of_firing("real", put=2e12 - 4000.0)])
    assert not QuantityJudging.put(filling, 5500.0)
    assert QuantityJudging.put(filling, 6500.0)
    assert QuantityWrites.set_to(limits, 0.0, [coming], -1e12 + 1500.0).number == -1e12 + 1500.0
    assert QuantityWrites.set_to(limits, 0.0, [coming], -1e12 + 2500.0).number is None


def test_each_floor_of_a_take_is_judged_by_its_own_numbers():
    """What an account far below 0 allows says nothing of what another firing reads."""
    account = at(10.0, of_firing("real", read=5.0), minimum=-1e12)
    assert [reason.by for reason in QuantityJudging.take(account, 5.001)] == ["read"]


def test_an_inhibitor_enables_only_below_its_amount_by_more_than_that():
    eight = QuantityHolds.total("real", [0.1] * 8)
    assert eight < 0.8
    assert QuantityJudging.inhibitor(at(eight), 0.8) and not QuantityJudging.read(at(eight), 0.8)
    assert not QuantityJudging.inhibitor(at(0.7999), 0.8)


def test_the_limits_of_an_arc_allow_by_the_amount_and_the_limit_alone():
    limits = real(capacity=1e12)
    assert ArcAmounts.outside(limits, 0.1 + 0.2, 0.0, 0.3) is None
    assert ArcAmounts.outside(limits, 5.0, 5.0000000001, None) is None
    assert ArcAmounts.outside(limits, 5.001, 0.0, 5.0) == "at_most"


def test_as_much_as_fits_judges_its_least_by_the_place_that_bounds_it():
    left = 0.3 - 0.2
    vat = NamedAmountAt(standing=at(left), takes=True)
    assert left < 0.1
    assert NamedAmounts.as_much_as_fits((vat,), 0.1) == left
    assert NamedAmounts.as_much_as_fits((vat,), 0.1001) is None


# Nothing, by the absolute tolerance alone ------------------------------------------------


def test_the_relative_tolerance_makes_nothing_of_no_amount():
    tank = real(capacity=1e12)
    assert not QuantityComparing.nothing(tank, 5e-324) and QuantityComparing.nothing(tank, 0.0)
    assert ArcAmounts.contradiction("Tank", tank, 5e-324) is None
    assert not ArcAmounts.move_nothing([(tank, 5e-324)]) and ArcAmounts.move_nothing([(tank, 0.0)])
    assert QuantityWrites.added(tank, 0.0, (), 0.001).number == 0.001


# Places of odd sizes -------------------------------------------------------------------


def test_a_tank_of_a_million_million_takes_a_thousandth():
    """Its room is worked out from a million million, and so is off by more than rounding a
    thousandth would be. The empty tank keeps it: its capacity is no part of that comparison."""
    tank = real(capacity=1e12)
    number = QuantityWrites.added(tank, 1e12 - 5000.0, (), 0.001).number
    assert number == 1e12 - 5000.0 + 0.001 > 1e12 - 5000.0
    number = 0.0
    for _ in range(3):
        number = QuantityWrites.added(tank, number, (), 0.001).number
    assert number == 0.003


def test_a_place_whose_amounts_are_near_one_in_ten_thousand_million():
    """The relative tolerance is a share, so such small amounts are told apart as large ones are."""
    dose = {"capacity": 4e-10}
    assert not QuantityJudging.take(at(3e-10, **dose), 1e-10) and QuantityJudging.take(at(3e-10, **dose), 3.001e-10)
    assert QuantityJudging.put(at(4e-10, **dose), 1e-10) and QuantityJudging.take(at(0.0, **dose), 1e-10)
    limits, number = real(**dose), 0.0
    for _ in range(4):
        number = QuantityWrites.added(limits, number, (), 1e-10).number
    assert number == 4e-10
    for _ in range(4):
        number = QuantityWrites.removed(limits, number, (), 1e-10).number
    assert number == 0.0


def test_a_place_whose_every_figure_is_0():
    limits = real(capacity=0.0)
    assert QuantityJudging.take(at(0.0, capacity=0.0), 5e-324) and QuantityJudging.put(at(0.0, capacity=0.0), 5e-324)
    assert QuantityNumbers.at_rest(limits, 0.0, (0.0,)) == 0.0
    assert not QuantityJudging.take(at(0.0, capacity=0.0), 0.0)


def test_an_amount_of_0_given_is_compared_exactly():
    limits = real()
    assert ArcAmounts.outside(limits, 0.0, 0.0, None) is None
    assert ArcAmounts.outside(limits, 0.0, 5e-324, None) == "at_least"


def test_a_place_emptied_a_tenth_at_a_time_ends_empty_and_one_filled_ends_full():
    """What a landing is judged by is every number of its sum: 0.1 less 0.1 is allowed what 0.1 is."""
    vat, number = real(capacity=0.7), 0.7
    for _ in range(7):
        assert not QuantityJudging.take(QuantityLevels.standing(vat, number), 0.1)
        number = QuantityNumbers.landed(vat, number, of_firing("real", take=0.1))
    assert number == 0.0
    for _ in range(7):
        number = QuantityNumbers.landed(vat, number, of_firing("real", put=0.1), 0.1)
    assert number == 0.7


# In a net --------------------------------------------------------------------------------


def stirred(orders: int = 0, **declared: Any) -> Net:
    """A vat full at 0.4, from which Stir takes 0.1 and puts 0.1 back, a batch by the order."""
    arcs: Any = {"inputs": [Arcs.take("out", "Vat", amount=0.1)], "outputs": [Arcs.output("back", "Vat", amount=0.1)]}
    places: list[Any] = [QuantitativePlace("Vat", "real", 0.4, capacity=0.4)]
    if orders:
        places.append(Place("Orders", int, list(range(orders))))
        arcs["inputs"].append(Arcs.take("order", "Orders", list_of=1))
        declared["batch"] = True

    def of_orders(order: list[int]) -> None:
        return None

    does = of_orders if orders else (lambda: None)
    return NetOperations.build([*places, Transition("Stir", does, inline=True, **arcs, **declared)])


@pytest.mark.asyncio
async def test_a_full_vat_is_stirred_again_and_again_and_stays_exactly_full():
    net = stirred()
    for _ in range(300):
        await NetOperations.fire(net, "Stir")
        assert NestedNets.level(net, "Vat").amount == 0.4


@pytest.mark.asyncio
@pytest.mark.parametrize("orders", [1, 2, 3, 4])
async def test_a_batch_that_takes_and_puts_back_at_a_full_vat_does_every_order(orders):
    net = stirred(orders)
    await NetOperations.fire(net, "Stir")
    assert net.place("Orders").tokens == () and NestedNets.level(net, "Vat").amount == 0.4


def test_each_number_of_times_fits_a_full_vat():
    vat = BatchAmountsAt(standing=at(0.4, capacity=0.4), take=0.1, put=0.1)
    assert [BatchAmounts.fits(vat, times) for times in range(1, 6)] == [True, True, True, True, False]
    assert [BatchAmounts.most_times((vat,), limit) for limit in range(1, 6)] == [1, 2, 3, 4, 4]


@pytest.mark.asyncio
async def test_a_vat_with_no_room_refuses_what_is_more_than_rounding():
    net = NetOperations.build([QuantitativePlace("Vat", "real", 0.4, capacity=0.4)], exposed=True)
    with pytest.raises(PlaceFullError) as refused:
        NestedNets.add_amount(net, "Vat", 0.1)
    assert not hasattr(refused.value, "rounding") and "rounding" not in str(refused.value)
