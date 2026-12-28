"""Where rounding leaves a sliver of room, or of what may be taken, too small to change the number of its
place, nothing fits there, and "as much as fits" gives 0, as where nothing at all is left."""

import math
from typing import Any

import pytest

from petritype import (
    Arcs, BindingFunctions, HeldBack, NestedNets, Net, NetOperations, Place, QuantitativePlace, Transition, TransitionStatuses,
)
from petritype.core.quantities import NamedAmountAt, NamedAmounts, QuantityHolds, QuantityJudging, QuantityLevels, QuantityLimits

of_firing = QuantityHolds.of_firing
FITS = BindingFunctions.as_much_as_fits("much")

# What a tank of 1.0 holds, what another firing keeps room for, and the room that is worked out.
ROOMS = [(0.9, 0.1, 0.0), (0.98, 0.02, 1.734723475976807e-17), (0.7, 0.3, 5.551115123125783e-17)]
# What another firing takes from a well of 1.0, the well's minimum, and what is worked out as available.
AVAILABLE = [(0.5, 0.5, 0.0), (0.98, 0.02, 1.734723475976807e-17), (0.7, 0.3, 5.551115123125783e-17)]


def tank(holds: float, kept: float) -> NamedAmountAt:
    limits = QuantityLimits(kind="real", capacity=1.0)
    return NamedAmountAt(standing=QuantityLevels.standing(limits, holds, (of_firing("real", None, kept),)), puts=True)


def well(taken: float, minimum: float) -> NamedAmountAt:
    limits = QuantityLimits(kind="real", minimum=minimum)
    return NamedAmountAt(standing=QuantityLevels.standing(limits, 1.0, (of_firing("real", taken),)), takes=True)


# The arithmetic --------------------------------------------------------------------------------


@pytest.mark.parametrize("holds, kept, room", ROOMS)
def test_a_put_into_room_that_is_too_small_is_0(holds, kept, room):
    place = tank(holds, kept)
    assert QuantityLevels.room(place.standing) == room
    assert bool(QuantityJudging.put(place.standing, room)) == (room > 0)
    assert NamedAmounts.as_much_as_fits((place,)) == 0.0


@pytest.mark.parametrize("taken, minimum, available", AVAILABLE)
def test_a_take_of_what_is_too_small_is_0(taken, minimum, available):
    place = well(taken, minimum)
    assert QuantityLevels.available(place.standing) == available
    assert bool(QuantityJudging.take(place.standing, available)) == (available > 0)
    assert NamedAmounts.as_much_as_fits((place,)) == 0.0


def test_it_is_0_beside_places_that_leave_more_and_beside_a_fixed_take():
    roomy = NamedAmountAt(standing=QuantityLevels.standing(QuantityLimits(kind="real"), 5.0), takes=True)
    full = QuantityLevels.standing(QuantityLimits(kind="real", capacity=1.0), 1.0)
    beside = NamedAmountAt(standing=full, puts=True, fixed_take=0.1)
    for places in ((roomy, tank(0.98, 0.02)), (tank(0.98, 0.02), roomy), (beside, tank(0.98, 0.02)), (beside, well(0.98, 0.02))):
        assert NamedAmounts.as_much_as_fits(places) == 0.0


def held(capacity: float, number: float, out: float) -> NamedAmountAt:
    limits = QuantityLimits(kind="real", capacity=capacity)
    return NamedAmountAt(standing=QuantityLevels.standing(limits, number, (of_firing("real", out),)), puts=True)


@pytest.mark.parametrize("order", [1, -1])
def test_it_is_0_where_a_place_that_does_not_bound_it_finds_it_too_small(order):
    """The well gives all it holds, which changes its own number and not that of the tank."""
    well_, half_full = NamedAmountAt(standing=QuantityLevels.standing(QuantityLimits(kind="real"), 0.1 + 0.2 - 0.3), takes=True), tank(0.5, 0.1)
    assert NamedAmounts.as_much_as_fits((well_,)) == 0.1 + 0.2 - 0.3
    assert NamedAmounts.as_much_as_fits((well_, half_full)[::order]) == 0.0
    assert NamedAmounts.as_much_as_fits((well_, half_full)[::order], 1e-17) is None


@pytest.mark.parametrize("order", [1, -1])
def test_it_is_0_where_two_places_bound_it_alike_and_one_finds_it_too_small(order):
    cup, bowl = held(0.5, 0.49999999999999994, 0.156), held(0.5, 0.5, 0.15)
    assert QuantityLevels.room(cup.standing) == QuantityLevels.room(bowl.standing) == 2.7755575615628914e-17
    assert NamedAmounts.as_much_as_fits((cup, bowl)[::order]) == 0.0


def test_it_is_0_where_its_most_is_too_small():
    assert NamedAmounts.as_much_as_fits((tank(0.5, 0.1),), 0.0, 1e-17) == 0.0
    assert NamedAmounts.as_much_as_fits((well(0.5, 0.1),), 0.0, 1e-17) == 0.0


@pytest.mark.parametrize("order", [1, -1])
def test_it_is_0_where_a_fixed_take_it_comes_down_to_is_too_small_elsewhere(order):
    """The spring gives a sliver more than the take of the vat, which holds that back; and that take, 0.125, is
    too small to change the sea, where what the spring gives is not."""
    vat = held(1.0, 0.9999999999999999, 0.875).model_copy(update={"fixed_take": 0.125})
    spring = NamedAmountAt(standing=QuantityLevels.standing(QuantityLimits(kind="real"), 0.12500000000000003), takes=True)
    sea = NamedAmountAt(standing=QuantityLevels.standing(QuantityLimits(kind="real"), 2.0**50), puts=True)
    assert NamedAmounts.as_much_as_fits((vat, spring)) == 0.125
    assert QuantityJudging.put(sea.standing, 0.125) and not QuantityJudging.put(sea.standing, 0.12500000000000003)
    assert NamedAmounts.as_much_as_fits((vat, spring, sea)[::order]) == 0.0


def test_an_amount_that_changes_the_number_is_given_however_small():
    nearly = NamedAmountAt(standing=QuantityLevels.standing(QuantityLimits(kind="real", capacity=1.0), 1.0 - 2**-53), puts=True)
    assert NamedAmounts.as_much_as_fits((nearly,)) == 2**-53
    unnamed = held(2.0, 1.0, 0.1).model_copy(update={"puts": False})
    assert NamedAmounts.as_much_as_fits((nearly, unnamed)) == 2**-53, "no arc moves it at the other place"
    assert NamedAmounts.as_much_as_fits((well(0.98, 0.0),)) == 1.0 - 0.98


def test_what_a_take_changes_and_a_put_does_not_is_given_by_the_take_alone():
    """A float has a smaller step below 1.0 than above it: 1.0 less 2**-53 is another number, 1.0 plus it is 1.0."""
    source = QuantityLevels.standing(QuantityLimits(kind="real", minimum=1.0 - 2**-53), 1.0)
    target = QuantityLevels.standing(QuantityLimits(kind="real", capacity=1.0 + 2**-52), 1.0, (of_firing("real", None, 2**-53),))
    assert QuantityLevels.available(source) == QuantityLevels.room(target) == 2**-53
    assert NamedAmounts.as_much_as_fits((NamedAmountAt(standing=source, takes=True),)) == 2**-53
    assert NamedAmounts.as_much_as_fits((NamedAmountAt(standing=target, puts=True),)) == 0.0


def test_beside_a_fixed_take_it_is_still_that_take():
    """1.0 is too small to change 1e17, and so is the take itself, which holds its transition back."""
    full = QuantityLevels.standing(QuantityLimits(kind="real", capacity=1e17), 1e17)
    assert NamedAmounts.as_much_as_fits((NamedAmountAt(standing=full, puts=True, fixed_take=1.0),)) == 1.0


@pytest.mark.parametrize("place", [tank(0.98, 0.02), well(0.98, 0.02)])
@pytest.mark.parametrize("least", [1e-17, math.nextafter(1e-9, 1.0), 0.1])
def test_with_a_least_above_0_nothing_can_move(place, least):
    """1e-9 is the difference allowed there: a step more is the same amount as the sliver, and still not 0."""
    assert NamedAmounts.as_much_as_fits((place,), least) is None


# A net -----------------------------------------------------------------------------------------


def slips() -> Place:
    return Place("Slips", str, ["a"])


def topping_up(holds: float, kept: float, **declared: Any) -> Net:
    """``Top`` takes a slip and fills ``Tank``, for which ``Pour`` keeps room once it is fired."""
    def top(slip: str) -> None:
        return None

    return NetOperations.build([
        QuantitativePlace("Tank", "real", holds, capacity=1.0), QuantitativePlace("Jug", "real", 1.0), slips(),
        Transition(
            "Pour", None, inputs=[Arcs.take("jug", "Jug", amount=1.0)], outputs=[Arcs.output("into", "Tank", amount=kept)],
            waits_for_launch=True,
        ),
        Transition(
            "Top", top, inputs=[Arcs.take("slip", "Slips")], outputs=[Arcs.output("up", "Tank", amount="much", **declared)],
            binding_function=FITS, inline=True,
        ),
    ])


def drawing_off(taken: float, minimum: float, **declared: Any) -> Net:
    """``Draw`` takes a slip and all it may from ``Well``, from which ``Sip`` takes once it is fired."""
    def draw(slip: str) -> None:
        return None

    return NetOperations.build([
        QuantitativePlace("Well", "real", 1.0, minimum=minimum), QuantitativePlace("Dish", "real"), slips(),
        Transition(
            "Sip", None, inputs=[Arcs.take("sip", "Well", amount=taken)], outputs=[Arcs.output("into", "Dish", amount=1.0)],
            waits_for_launch=True,
        ),
        Transition(
            "Draw", draw, inputs=[Arcs.take("slip", "Slips"), Arcs.take("off", "Well", amount="much", **declared)],
            binding_function=FITS, inline=True,
        ),
    ])


@pytest.mark.asyncio
@pytest.mark.parametrize("holds, kept", [row[:2] for row in ROOMS])
async def test_a_transition_that_fills_a_place_is_enabled_and_puts_0_where_all_the_room_is_kept(holds, kept):
    net = topping_up(holds, kept)
    await NetOperations.fire(net, "Pour")
    assert TransitionStatuses.of(net, "Top").enabling.enabled
    await NetOperations.fire(net, "Top", wait=True)
    assert (NestedNets.level(net, "Tank").amount, NestedNets.level(net, "Tank").coming) == (holds, kept)


@pytest.mark.asyncio
@pytest.mark.parametrize("taken, minimum", [row[:2] for row in AVAILABLE])
async def test_a_transition_that_empties_a_place_is_enabled_and_takes_0_where_nothing_is_left(taken, minimum):
    net = drawing_off(taken, minimum)
    await NetOperations.fire(net, "Sip")
    assert TransitionStatuses.of(net, "Draw").enabling.enabled
    await NetOperations.fire(net, "Draw", wait=True)
    assert (NestedNets.level(net, "Well").amount, NestedNets.level(net, "Well").out) == (1.0 - taken, taken)


def pouring(holds: float, **declared: Any) -> Net:
    """``Top`` takes a slip and moves as much as fits from ``Well``, which ``holds`` that, into a half-full ``Tank``."""
    def top(slip: str) -> None:
        return None

    return NetOperations.build([
        QuantitativePlace("Well", "real", holds), QuantitativePlace("Tank", "real", 0.5, capacity=1.0), slips(),
        Transition(
            "Top", top, inputs=[Arcs.take("slip", "Slips"), Arcs.take("off", "Well", amount="much", **declared)],
            outputs=[Arcs.output("up", "Tank", amount="much")], binding_function=FITS, inline=True,
        ),
    ])


@pytest.mark.asyncio
@pytest.mark.parametrize("holds, declared", [
    (0.0, {}), (1.734723475976807e-17, {}), (0.1 + 0.2 - 0.3, {}), (1.0, {"at_most": 1e-17}),
])
async def test_a_transition_that_has_a_sliver_to_move_is_enabled_and_moves_0(holds, declared):
    net = pouring(holds, **declared)
    assert TransitionStatuses.of(net, "Top").enabling.enabled
    await NetOperations.fire(net, "Top", wait=True)
    assert (NestedNets.level(net, "Well").amount, NestedNets.level(net, "Tank").amount) == (holds, 0.5)


@pytest.mark.asyncio
async def test_with_a_least_what_holds_it_back_is_told_with_the_sliver_there_is():
    filling, emptying = topping_up(0.98, 0.02, at_least=0.1), drawing_off(0.98, 0.02, at_least=0.1)
    await NetOperations.fire(filling, "Pour")
    await NetOperations.fire(emptying, "Sip")
    assert TransitionStatuses.of(filling, "Top").held_back == HeldBack(
        limit="room", arc="up", place="Tank", asked=0.1, had=1.734723475976807e-17,
    )
    assert TransitionStatuses.of(emptying, "Draw").held_back == HeldBack(
        limit="minimum", arc="off", place="Well", asked=0.1, had=1.734723475976807e-17,
    )
