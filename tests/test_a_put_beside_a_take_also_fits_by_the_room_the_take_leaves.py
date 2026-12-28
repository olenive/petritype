"""At a place that one firing both takes from and puts into, a put that is no more than the room its take
leaves, the room a binding function is told, fits too, compared exactly. What it adds beyond the take may
then be too small to change the number, which stays as it stood (``QuantityJudging.put``)."""

import math
from collections.abc import Callable
from typing import Any

import pytest

from petritype import (
    Arcs, BindingFunctions, HeldBack, NestedNets, Net, NetOperations, QuantitativePlace, Results, Transition, TransitionStatuses,
)
from petritype.core.binding_functions import AmountArc
from petritype.core.quantities import (
    BatchAmounts, BatchAmountsAt, NamedAmountAt, NamedAmounts, QuantityHolds, QuantityJudging, QuantityLevels, QuantityLimits, QuantityNumbers,
)

of_firing = QuantityHolds.of_firing


def stirred(number: float, take: float, gives: Callable[[AmountArc[float]], float], **declared: Any) -> Net:
    """A place ``Vat``, and a transition ``Stir`` that takes ``take`` from it and puts back what ``gives``
    answers for the output arc it is handed."""
    def amount(back: AmountArc[float]) -> dict[str, float]:
        return {"extent": gives(back)}

    return NetOperations.build([
        QuantitativePlace("Vat", "real", number, **declared),
        Transition(
            "Stir", None, inputs=[Arcs.take("out", "Vat", amount=take)], outputs=[Arcs.output("back", "Vat", amount="extent")],
            binding_function=BindingFunctions.function(amount),
        ),
    ])


def fixed(number: float, take: float, put: float, batch: int = 0, **declared: Any) -> Net:
    """The same with a put of its own number, a batch of up to ``batch`` times where that is not 0."""
    return NetOperations.build([
        QuantitativePlace("Vat", "real", number, **declared),
        Transition(
            "Stir", None, inputs=[Arcs.take("out", "Vat", amount=take)], outputs=[Arcs.output("back", "Vat", amount=put)],
            **({"batch": True, "batch_at_most": batch} if batch else {}),
        ),
    ], record_events=True)


def room_told(back: AmountArc[float]) -> float:
    assert back.level.room is not None
    return back.level.room


def room_worked_out(back: AmountArc[float]) -> float:
    level = back.level
    assert level.capacity is not None
    return level.capacity - level.amount - level.out - level.coming


def half_the_room(back: AmountArc[float]) -> float:
    return room_told(back) / 2


def enabled(net: Net) -> bool:
    return TransitionStatuses.of(net, "Stir").enabling.enabled


async def fired(net: Net, times: int) -> tuple[int, float]:
    """How many of ``times`` firings of ``Stir`` were done, and what ``Vat`` then holds."""
    done = 0
    while done < times and enabled(net):
        await NetOperations.fire(net, "Stir")
        done += 1
    return done, NestedNets.level(net, "Vat").amount


# A binding function that puts no more than the room it is told ---------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("number", [1000.0, 999.9999999])
@pytest.mark.parametrize("gives", [room_told, room_worked_out])
async def test_a_function_that_puts_the_room_it_is_told_is_never_held_back(number, gives):
    """1000.0 less 0.1 leaves a room of 0.10000000000002274, a sliver more than was taken."""
    takes = [tenths / 10 for tenths in range(1, 100)]
    nets = {take: stirred(number, take, gives, capacity=1000.0) for take in takes}
    assert [take for take, net in nets.items() if not enabled(net)] == []
    assert {take: await fired(net, 3) for take, net in nets.items()} == {take: (3, 1000.0) for take in takes}


@pytest.mark.asyncio
async def test_a_full_place_is_still_full_however_often_the_room_told_is_put():
    assert await fired(stirred(1000.0, 0.1, room_told, capacity=1000.0), 300) == (300, 1000.0)


@pytest.mark.parametrize("number", [1000.0, 999.9999999])
def test_a_function_that_puts_half_the_room_it_is_told_is_never_held_back(number):
    assert all(enabled(stirred(number, tenths / 10, half_the_room, capacity=1000.0)) for tenths in range(1, 100))


@pytest.mark.asyncio
async def test_a_step_more_than_the_room_told_is_held_back():
    def more(back: AmountArc[float]) -> float:
        return math.nextafter(room_told(back), math.inf)

    net, room = stirred(1000.0, 0.1, more, capacity=1000.0), 1000.0 - (1000.0 - 0.1)
    assert room == 0.10000000000002274
    beyond = math.nextafter(room, math.inf) - 0.1
    assert TransitionStatuses.of(net, "Stir").held_back == HeldBack(
        limit="room", arc="back", place="Vat", asked=beyond, had=1000.0,
    )


# A fixed put ---------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("declared", [{"capacity": 1000.0}, {}])
async def test_a_put_a_sliver_more_than_the_take_fits_where_there_is_room_and_changes_nothing(declared):
    """A place without a capacity has all the room its range leaves."""
    assert await fired(fixed(500.0, 1.0, 1.0000000000000002, **declared), 100) == (100, 500.0)


@pytest.mark.parametrize("number, take, put, asked, had, declared", [
    (10.0, 1.0, 1.25, 0.25, 0.0, {"capacity": 10.0, "absolute_tolerance": 0.25}),
    (1000.0, 1.0, 1.00000000000005, 1.00000000000005 - 1.0, 1000.0, {"capacity": 1000.0}),
])
def test_a_put_of_more_than_the_room_the_take_leaves_fits_by_the_difference_or_not_at_all(number, take, put, asked, had, declared):
    """No difference is allowed in the comparison with the room the take leaves: 1.25 is within 0.25 of 1.0."""
    assert TransitionStatuses.of(fixed(number, take, put, **declared), "Stir").held_back == HeldBack(
        limit="room", arc="back", place="Vat", asked=asked, had=had,
    )


def test_the_room_a_take_leaves_is_less_what_other_firings_hold():
    """900.0 is present, 60.0 is out and 40.0 is coming: a take of 0.1 leaves 0.10000000000002274."""
    limits, others = QuantityLimits(kind="real", capacity=1000.0), (of_firing("real", 60.0), of_firing("real", None, 40.0))
    there = QuantityLevels.standing(limits, 960.0, others)
    assert QuantityLevels.room(there) == 0.0
    left = QuantityLevels.room(QuantityLevels.as_own_arcs_leave(there, take=0.1))
    assert left == 0.10000000000002274
    assert QuantityJudging.put(there, left, 0.1) == ()
    assert QuantityJudging.put(there, math.nextafter(left, math.inf), 0.1) != ()


def test_a_put_beside_a_take_of_0_is_a_put_alone():
    """Too small to change the number, it does not fit, whatever the room."""
    there = QuantityLevels.standing(QuantityLimits(kind="real", capacity=1000.0), 500.0, ())
    assert QuantityJudging.put(there, 0.00000000000001, 0.0) == QuantityJudging.put(there, 0.00000000000001) != ()


# As much as fits -------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("out", [0.02, 0.05, 0.15])
async def test_as_much_as_fits_beside_a_fixed_take_is_not_held_back_while_another_firing_has_taken(out):
    """1.0 less 0.98 less 0.02 is a room of 1.734723475976807e-17, too small to change 1.0: beside a take
    of 0.1, 0.1 is what fits."""
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 1.0, capacity=1.0), QuantitativePlace("Well", "real", 5000.0),
        QuantitativePlace("Dish", "real"),
        Transition(
            "Sip", None, inputs=[Arcs.take("sip", "Vat", amount=out)], outputs=[Arcs.output("into", "Dish", amount=1.0)],
            waits_for_launch=True,
        ),
        Transition(
            "Stir", None, inputs=[Arcs.take("out", "Vat", amount=0.1), Arcs.take("water", "Well", amount="much")],
            outputs=[Arcs.output("back", "Vat", amount="much")], binding_function=BindingFunctions.as_much_as_fits("much"),
        ),
    ])
    await NetOperations.fire(net, "Sip")
    level = NestedNets.level(net, "Vat")
    assert level.room is not None and 0 < level.room < 1e-16
    assert enabled(net)
    await NetOperations.fire(net, "Stir")
    assert (NestedNets.level(net, "Vat").out, NestedNets.level(net, "Vat").amount) == (out, 1.0 - out)
    assert NestedNets.level(net, "Well").amount == 5000.0 - 0.1


@pytest.mark.asyncio
async def test_as_much_as_fits_is_not_held_back_where_another_place_bounds_it_a_sliver_above_the_take():
    """The well holds 0.10000000000000005, which adds too little to 0.9999999999999999 beyond a take of 0.1."""
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 0.9999999999999999, capacity=1.0), QuantitativePlace("Dish", "real"),
        QuantitativePlace("Well", "real", 0.10000000000000005),
        Transition(
            "Sip", None, inputs=[Arcs.take("sip", "Vat", amount=0.07)], outputs=[Arcs.output("into", "Dish", amount=1.0)],
            waits_for_launch=True,
        ),
        Transition(
            "Stir", None, inputs=[Arcs.take("out", "Vat", amount=0.1), Arcs.take("water", "Well", amount="much")],
            outputs=[Arcs.output("back", "Vat", amount="much")], binding_function=BindingFunctions.as_much_as_fits("much"),
        ),
    ])
    await NetOperations.fire(net, "Sip")
    assert enabled(net)
    await NetOperations.fire(net, "Stir")
    assert NestedNets.level(net, "Vat").amount == 0.9999999999999999 - 0.07
    assert NestedNets.level(net, "Well").amount == 0.0, "what is left is within the difference allowed of 0"


def beside(capacity: float, number: float, out: float, take: float) -> NamedAmountAt:
    """A place that the amount is put into beside a fixed take, with out taken by another firing."""
    there = QuantityLevels.standing(QuantityLimits(kind="real", capacity=capacity), number, (of_firing("real", out),))
    return NamedAmountAt(standing=there, puts=True, fixed_take=take)


def well(number: float) -> NamedAmountAt:
    return NamedAmountAt(standing=QuantityLevels.standing(QuantityLimits(kind="real"), number, ()), takes=True)


def held_back(place: NamedAmountAt, put: float) -> bool:
    return QuantityJudging.put(place.standing, put, place.fixed_take) != ()


@pytest.mark.parametrize("order", [1, -1])
def test_as_much_as_fits_beside_a_take_at_each_of_two_places_is_held_back_at_neither(order):
    """The well's 0.03000000000000004 is held back at the tank, and what the tank takes is then at the cup."""
    cup, tank = beside(0.5, 0.49999999999999994, 0.105, 0.03), beside(4.0, 3.9999999999999996, 0.28800000000000003, 0.030000000000000016)
    assert not held_back(cup, 0.03000000000000004) and held_back(tank, 0.03000000000000004)
    assert held_back(cup, 0.030000000000000016)
    assert NamedAmounts.as_much_as_fits((cup, tank, well(0.03000000000000004))[::order]) == 0.03


@pytest.mark.parametrize("order", [1, -1])
def test_as_much_as_fits_held_back_at_two_places_is_the_larger_take_where_that_fits_at_both(order):
    cup, tank = beside(1.0, 0.9999999999999999, 0.47, 0.05), beside(4.0, 3.9999999999999996, 0.28, 0.050000000000000044)
    assert held_back(cup, 0.05000000000000005) and held_back(tank, 0.05000000000000005)
    assert NamedAmounts.as_much_as_fits((cup, tank, well(0.05000000000000005))[::order]) == 0.050000000000000044


def test_the_least_of_as_much_as_fits_is_judged_where_a_take_bounds_it():
    """The well has the least, and the vat holds it back."""
    vat = beside(1.0, 0.9999999999999999, 0.07, 0.1)
    assert NamedAmounts.as_much_as_fits((vat, well(0.10000000000000005)), 0.1) == 0.1
    assert NamedAmounts.as_much_as_fits((vat, well(0.10000000000000005)), 0.10000000000000005) is None


# A batch -------------------------------------------------------------------------------------


def test_the_puts_of_a_batch_are_compared_whole_with_the_room_its_takes_leave():
    there = QuantityLevels.standing(QuantityLimits(kind="real", capacity=1000.0), 1000.0, ())
    place = BatchAmountsAt(standing=there, take=0.1, put=0.10000000000002274)
    assert 2 * 0.10000000000002274 == 1000.0 - (1000.0 - 2 * 0.1)
    assert 3 * 0.10000000000002274 > 1000.0 - (1000.0 - 3 * 0.1)
    assert [BatchAmounts.fits(place, times) for times in (1, 2, 3)] == [True, True, False]
    assert BatchAmounts.most_times((place,), 2) == 2


@pytest.mark.asyncio
async def test_a_batch_that_puts_a_sliver_more_than_it_takes_fires_every_time_there_is_room_for():
    net = fixed(500.0, 1.0, 1.0000000000000002, batch=5, capacity=1000.0)
    await NetOperations.fire(net, "Stir")
    assert net.drain_events()[0].times == 5
    assert NestedNets.level(net, "Vat").amount == 500.0


# A landing -----------------------------------------------------------------------------------


def test_a_landing_that_adds_too_little_to_change_the_number_leaves_it_to_the_bit():
    """Less the take and then plus the put, 0.9 would end a step higher."""
    limits, number, take = QuantityLimits(kind="real", capacity=2.0), 0.9, 0.21
    put = math.nextafter(take, math.inf)
    assert number + (put - take) == number != (number - take) + put
    assert QuantityJudging.put(QuantityLevels.standing(limits, number, ()), put, take) == ()
    assert QuantityNumbers.landed(limits, number, of_firing("real", take, put), put) == number


def test_a_landing_that_puts_back_a_sliver_less_is_less_the_take_and_then_plus_the_put():
    """It fits by what it adds, 0 or less, and not by the room the take leaves alone."""
    limits, number, put = QuantityLimits(kind="real", capacity=2.0), 0.9, 0.06
    take = math.nextafter(put, math.inf)
    assert number + (put - take) == number
    assert QuantityNumbers.landed(limits, number, of_firing("real", take, put), put) == (number - take) + put == 0.8999999999999999


@pytest.mark.asyncio
@pytest.mark.parametrize("steps, lands", [(0, True), (1, False)])
async def test_with_any_for_its_most_an_amount_may_be_all_the_room_the_take_leaves(steps, lands):
    """The end of the range bounds the place."""
    huge, take = 1.7976931348623157e308, 1e299
    left = huge - (huge - take)
    assert left > take
    gives = math.nextafter(left, math.inf) if steps else left

    def back() -> Results:
        return Results(back=gives)

    net = NetOperations.build([
        QuantitativePlace("Vat", "real", huge),
        Transition(
            "Stir", back, inputs=[Arcs.take("out", "Vat", amount=take)], outputs=[Arcs.output("back", "Vat", at_most="any")],
            inline=True, waits_for_launch=True,
        ),
    ])
    await NetOperations.fire(net, "Stir")
    firing = await NetOperations.launch(net, "Stir")
    assert firing.outcome is not None and firing.outcome.landed == lands
    assert NestedNets.level(net, "Vat").amount == huge
