"""At a place that one firing both takes from and puts into, its put is judged by what it adds beyond its
take, and one that puts back what it took leaves the number as it stood (by the room the take leaves:
``test_a_put_beside_a_take_also_fits_by_the_room_the_take_leaves.py``). A number is moved onto a limit
only by a firing that moved it towards that limit. An amount too small to change the number a place keeps
does not fit there, and is nothing there (``QuantityJudging``, ``QuantityNumbers``)."""

import asyncio
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, HeldBack, NestedNets, Net, NetOperations, Place, QuantitativePlace, Results, Transition, TransitionStatuses,
    WithinToleranceError,
)
from petritype.core.binding_functions import AmountArc
from petritype.core.quantities import (
    BatchAmounts, BatchAmountsAt, NamedAmountAt, NamedAmounts, QuantityHolds, QuantityJudging, QuantityLevels, QuantityLimits,
    QuantityNumbers, QuantityWrites,
)

of_firing = QuantityHolds.of_firing


def vat(number: float, take: Optional[float] = None, put: Optional[float] = None, **declared: Any) -> Net:
    """A place ``Vat`` and a transition ``Stir`` that takes ``take`` from it and puts ``put`` into it."""
    return NetOperations.build([
        QuantitativePlace("Vat", "real", number, **declared),
        Transition(
            "Stir", None, inputs=[] if take is None else [Arcs.take("out", "Vat", amount=take)],
            outputs=[] if put is None else [Arcs.output("back", "Vat", amount=put)],
        ),
    ], exposed=True)


def held(net: Net, transition: str = "Stir") -> Optional[HeldBack]:
    status = TransitionStatuses.of(net, transition)
    assert not status.enabling.enabled
    return status.held_back


async def fired(net: Net, times: int) -> tuple[int, float]:
    """How many of ``times`` firings of ``Stir`` were done, and what ``Vat`` then holds."""
    done = 0
    while done < times and TransitionStatuses.of(net, "Stir").enabling.enabled:
        await NetOperations.fire(net, "Stir")
        done += 1
    return done, NestedNets.level(net, "Vat").amount


# A put is judged by what it adds beyond its firing's take -----------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("take, put, beyond, declared", [
    (1.0, 1.25, 0.25, {"capacity": 10.0, "absolute_tolerance": 0.25}),
    (1.0, 1.0000005, 1.0000005 - 1.0, {"capacity": 1000.0}),
])
async def test_a_full_place_has_no_room_for_a_little_more_than_a_firing_takes(take, put, beyond, declared):
    net = vat(declared["capacity"], take, put, **declared)
    assert await fired(net, 1000) == (0, declared["capacity"])
    assert held(net) == HeldBack(limit="room", arc="back", place="Vat", asked=beyond, had=0.0)


@pytest.mark.asyncio
async def test_a_little_less_put_back_than_a_firing_takes_leaves_a_full_place_that_much_lower_each_time():
    net = vat(10.0, 1.25, 1.0, capacity=10.0, absolute_tolerance=0.25)
    assert await fired(net, 3) == (3, 9.25)
    done, left = await fired(vat(1000.0, 1.0000005, 1.0, capacity=1000.0), 1000)
    assert done == 1000 and left == pytest.approx(999.9995, abs=1e-9)


@pytest.mark.asyncio
@pytest.mark.parametrize("amount, number", [
    (0.0000001, 1000.0), (0.0000002, 1000.0), (0.1, 1000.0), (0.1, 0.4), (0.3, 0.7), (0.25, 10.0),
])
async def test_what_a_firing_takes_and_puts_back_fits_a_full_place_and_leaves_its_number(amount, number):
    assert await fired(vat(number, amount, amount, capacity=number), 200) == (200, number)


@pytest.mark.asyncio
async def test_what_a_firing_takes_and_puts_back_leaves_any_number_to_the_bit():
    number = 0.9
    assert (number - 0.2) + 0.2 != number
    assert await fired(vat(number, 0.2, 0.2, capacity=2.0), 5) == (5, number)
    assert QuantityNumbers.landed(QuantityLimits(kind="real"), number, of_firing("real", 0.2, 0.2), 0.2) == number


@pytest.mark.asyncio
async def test_a_fixed_take_and_put_and_given_ones_are_judged_alike():
    """1.25 put where 1.0 is taken, by a net's own numbers and by a binding function's."""
    def gives(out: AmountArc[float]) -> dict[str, float]:
        return {"extent": 1.0}

    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 10.0, capacity=10.0, absolute_tolerance=0.25),
        Transition(
            "Stir", None, inputs=[Arcs.take("out", "Vat", amount="extent")], outputs=[Arcs.output("back", "Vat", amount=1.25)],
            binding_function=BindingFunctions.function(gives),
        ),
    ])
    assert held(net) == held(vat(10.0, 1.0, 1.25, capacity=10.0, absolute_tolerance=0.25))


def test_a_put_beside_a_take_says_what_it_adds_and_why_that_does_not_fit():
    net = vat(10.0, 1.0, 1.25, capacity=10.0, absolute_tolerance=0.25)
    with pytest.raises(ValueError, match=(
        "place 'Vat' has a capacity of 10.0 and holds 10.0, so it has room for 0.0 and not for the 0.25 that output arc 'back' "
        "puts beyond the 1.0 the firing takes there"
    )):
        asyncio.run(NetOperations.fire(net, "Stir"))


def test_a_batch_is_judged_by_what_one_time_adds_beyond_its_take():
    full = QuantityLevels.standing(QuantityLimits(kind="real", capacity=10.0, absolute_tolerance=0.25), 10.0, ())
    assert BatchAmounts.most_times((BatchAmountsAt(standing=full, take=1.0, put=1.25),), 8) == 0
    assert BatchAmounts.most_times((BatchAmountsAt(standing=full, take=1.0, put=1.0),), 8) == 8
    nearly = QuantityLevels.standing(QuantityLimits(kind="real", capacity=10.0, absolute_tolerance=0.25), 9.0, ())
    assert BatchAmounts.most_times((BatchAmountsAt(standing=nearly, take=1.0, put=1.25),), 8) == 4, "helped, the fifth would fit"
    assert BatchAmounts.most_times((BatchAmountsAt(standing=nearly, take=1.0, put=1.4),), 8) == 3, "1.2 is within 0.25 of 1.0"


# As much as fits, and a room a function is told ----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("number, take", [(1000.0, 0.1), (1000.0, 0.3), (0.7, 0.2), (999.9999999, 0.1), (0.0, 0.0001)])
async def test_as_much_as_fits_beside_a_fixed_take_fills_the_place(number, take):
    """1000.0 less 0.1 leaves a room of 0.10000000000002274, a step more than was taken."""
    capacity = max(number, 1000.0 if number > 1 else 0.7)
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", max(number, take), capacity=capacity), QuantitativePlace("Well", "real", 5000.0),
        Transition(
            "Stir", None, inputs=[Arcs.take("out", "Vat", amount=take), Arcs.take("water", "Well", amount="much")],
            outputs=[Arcs.output("back", "Vat", amount="much")], binding_function=BindingFunctions.as_much_as_fits("much"),
        ),
    ])
    await NetOperations.fire(net, "Stir")
    assert NestedNets.level(net, "Vat").amount == capacity


def test_the_least_of_as_much_as_fits_is_judged_beside_the_fixed_take():
    there = QuantityLevels.standing(QuantityLimits(kind="real", capacity=0.5), 0.3, ())
    place = NamedAmountAt(standing=there, puts=True, fixed_take=0.1)
    assert NamedAmounts.as_much_as_fits((place,), 0.1 + 0.2) == 0.3 < 0.1 + 0.2, "a step more is the same amount"
    assert NamedAmounts.as_much_as_fits((place,), 0.301) is None


# A landing -----------------------------------------------------------------------------------


def test_a_number_goes_onto_a_limit_only_by_a_firing_that_moved_it_towards_that_limit():
    place = QuantityLimits(kind="real", minimum=1.0, capacity=3.0, absolute_tolerance=0.125)
    landed = QuantityNumbers.landed
    assert landed(place, 3.0, of_firing("real", 0.126), None) == 3.0 - 0.126, "away from the capacity"
    assert landed(place, 1.0, of_firing("real", None, 0.126), 0.126) == 1.126, "away from the minimum"
    assert landed(place, 2.5, of_firing("real", 1.0, 1.4), 1.4) == 3.0, "0.4 more, to within 0.1 of the capacity"
    assert landed(place, 2.9375, of_firing("real", 1.0, 1.03125), 1.03125) == 2.96875, "0.03125 more moves it nowhere else"
    assert landed(place, 1.5, of_firing("real", 1.4, 1.0), 1.0) == 1.0, "0.4 less, to within 0.1 of the minimum"
    assert landed(place, 1.0625, of_firing("real", 0.0625, 1.0), 1.0) == 2.0
    assert landed(place, 0.9375, of_firing("real", None, 0.5), 0.5) == 1.4375
    assert landed(place, 0.5, of_firing("real", None, 0.4375), 0.4375) == 1.0, "raised to it from below"


def test_a_number_that_has_passed_a_limit_becomes_that_limit_whatever_moved_it():
    place = QuantityLimits(kind="real", minimum=1.0, capacity=3.0, absolute_tolerance=0.125)
    assert QuantityNumbers.landed(place, 1.0625, of_firing("real", 0.5, 0.375), 0.375) == 1.0
    assert QuantityNumbers.landed(place, 2.9375, of_firing("real", 0.375, 0.5), 0.5) == 3.0


@pytest.mark.parametrize("amount", [0.0000010000000399900002, 0.0000010000000543])
def test_an_amount_just_above_what_is_allowed_leaves_a_full_place_that_much_lower(amount):
    tank, number = QuantityLimits(kind="real", capacity=1000.0), 1000.0
    for _ in range(100):
        before, number = number, QuantityWrites.removed(tank, number, (), amount).number
        assert number is not None and number < before
    assert number == pytest.approx(1000.0 - 100 * amount, abs=1e-10)
    assert QuantityNumbers.landed(tank, 1000.0, of_firing("real", amount)) == 1000.0 - amount


# An amount too small to change the number ----------------------------------------------------


HALF_A_STEP = 0.00000000000005


@pytest.mark.parametrize("number, amount, removes", [(1000.0, HALF_A_STEP, True), (500.0, 0.00000000000001, False)])
def test_an_amount_too_small_to_change_the_number_is_refused_from_outside_as_nothing_there(number, amount, removes):
    net = NetOperations.build([QuantitativePlace("Vat", "real", number, capacity=1000.0)], exposed=True)
    with pytest.raises(WithinToleranceError) as refused:
        (NestedNets.remove_amount if removes else NestedNets.add_amount)(net, "Vat", amount)
    assert (refused.value.amount, refused.value.absolute_tolerance, refused.value.also) == (amount, 0.0, ())
    assert str(refused.value).endswith(
        f"the amount {amount!r} is too small to change the number {number!r} of quantitative place 'Vat', and so is nothing there"
    )
    assert NestedNets.level(net, "Vat").amount == number


def test_an_amount_too_small_is_told_in_place_of_the_limits_and_judged_by_the_number_the_place_keeps():
    """100.0 is there with 900.0 out: 1000.0 less so little would be 1000.0 as the firing that took them fails."""
    tank, out = QuantityLimits(kind="real", capacity=1000.0), of_firing("real", 900.0)
    for write in (QuantityWrites.removed, QuantityWrites.added):
        [reason] = write(tank, 1000.0, (out,), HALF_A_STEP).refused
        assert (reason.reason, reason.asked, reason.had) == ("within_tolerance", HALF_A_STEP, 1000.0)
    assert QuantityWrites.removed(tank, 100.0, (), HALF_A_STEP).number == 100.0 - HALF_A_STEP
    [reason] = QuantityWrites.added(QuantityLimits(kind="real", absolute_tolerance=0.25), 1e30, (), 0.125).refused
    assert (reason.reason, reason.had) == ("within_tolerance", 0.25), "the absolute tolerance covers it whatever stands there"


@pytest.mark.parametrize("take, put, limit, arc, asked", [
    (HALF_A_STEP, None, "minimum", "out", HALF_A_STEP), (None, HALF_A_STEP, "room", "back", HALF_A_STEP),
    (HALF_A_STEP, 1.0, "minimum", "out", HALF_A_STEP), (1.0, 1.00000000000005, "room", "back", 1.00000000000005 - 1.0),
])
def test_an_amount_too_small_to_change_the_number_holds_its_transition_back(take, put, limit, arc, asked):
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 1000.0, capacity=1000.0), QuantitativePlace("Dish", "real"),
        Transition(
            "Stir", None, inputs=[] if take is None else [Arcs.take("out", "Vat", amount=take)],
            outputs=[Arcs.output("into", "Dish", amount=1.0), *([] if put is None else [Arcs.output("back", "Vat", amount=put)])],
        ),
    ], exposed=True)
    assert held(net) == HeldBack(limit=limit, arc=arc, place="Vat", asked=asked, had=1000.0)
    with pytest.raises(ValueError, match=(
        f"the {asked!r} (of input|of output|that output) arc '{arc}' .*"
        f"is too small to change the number 1000.0 of place 'Vat', and so is nothing there"
    )):
        asyncio.run(NetOperations.fire(net, "Stir"))
    NestedNets.set_amount(net, "Vat", 2.0)
    assert TransitionStatuses.of(net, "Stir").enabling.enabled, "while that is so"


def test_a_firing_that_moves_nothing_but_amounts_too_small_is_no_binding():
    """No limit is then said to hold its transition back."""
    assert held(vat(1000.0, HALF_A_STEP)) is None
    assert held(vat(1000.0, HALF_A_STEP, HALF_A_STEP)) is None


@pytest.mark.parametrize("more", [
    {"function": lambda: Results(back=0.0), "outputs": [Arcs.output("back", "Dish", at_most=1.0)]},
    {"function": lambda job: job, "inputs": [Arcs.take("job", "Jobs")], "outputs": [Arcs.output("done", "Jobs")]},
    {"function": None, "inputs": [Arcs.take("job", "Jobs")]},
])
def test_one_that_moves_something_else_too_is_held_back_by_an_amount_too_small(more):
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 1000.0), QuantitativePlace("Dish", "real"), Place("Jobs", int, [1]),
        Transition(
            "Stir", more["function"], inputs=[Arcs.take("out", "Vat", amount=HALF_A_STEP), *more.get("inputs", [])],
            outputs=more.get("outputs", []),
        ),
    ])
    assert held(net) == HeldBack(limit="minimum", arc="out", place="Vat", asked=HALF_A_STEP, had=1000.0)


@pytest.mark.parametrize("wells, limit", [(1000.0, None), (0.0, "minimum")])
def test_a_given_amount_too_small_is_judged_alike(wells, limit):
    def gives(out: AmountArc[float]) -> dict[str, float]:
        return {"extent": HALF_A_STEP}

    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 1000.0), QuantitativePlace("Well", "real", wells),
        Transition(
            "Stir", None, inputs=[Arcs.take("out", "Vat", amount="extent")], outputs=[Arcs.output("into", "Well", amount="extent")],
            binding_function=BindingFunctions.function(gives),
        ),
    ])
    found = held(net)
    assert (None if found is None else (found.limit, found.had)) == (None if limit is None else (limit, 1000.0))


def test_a_batch_of_an_amount_too_small_each_time_is_held_back_however_many_times():
    there = QuantityLevels.standing(QuantityLimits(kind="real", capacity=2000.0), 1000.0, ())
    full = QuantityLevels.standing(QuantityLimits(kind="real", capacity=1000.0), 1000.0, ())
    for place in (
        BatchAmountsAt(standing=there, take=HALF_A_STEP), BatchAmountsAt(standing=there, put=HALF_A_STEP),
        BatchAmountsAt(standing=full, take=1.0, put=1.00000000000005),
    ):
        assert BatchAmounts.most_times((place,), 10**6) == 0
    for arcs in ({"take": HALF_A_STEP}, {"put": HALF_A_STEP}):
        assert not BatchAmounts.fits(BatchAmountsAt(standing=there, **arcs), 1000), "though all of them would change it"


def test_an_amount_is_too_small_by_the_way_it_moves_the_number():
    """The step of a float below 1024.0 is half the one above it."""
    tank, amount = QuantityLimits(kind="real", capacity=2000.0), 0.0000000000001
    assert 1024.0 + amount == 1024.0 > 1024.0 - amount
    there = QuantityLevels.standing(tank, 1024.0, ())
    assert QuantityJudging.take(there, amount) == () and QuantityJudging.put(there, amount) != ()
    assert QuantityWrites.removed(tank, 1024.0, (), amount).number == 1024.0 - amount
    assert QuantityWrites.added(tank, 1024.0, (), amount).refused != ()


def test_an_arc_too_is_judged_by_the_number_the_place_keeps_and_not_by_what_is_present():
    there = QuantityLevels.standing(QuantityLimits(kind="real", capacity=1000.0), 1000.0, (of_firing("real", 999.0),))
    back = QuantityLevels.standing(QuantityLimits(kind="real", capacity=2000.0), 1000.0, (of_firing("real", 999.0),))
    for held_back in (QuantityJudging.take(there, HALF_A_STEP), QuantityJudging.put(back, HALF_A_STEP)):
        [reason] = held_back
        assert (reason.asked, reason.had) == (HALF_A_STEP, 1000.0)


@pytest.mark.asyncio
async def test_a_little_less_put_back_always_fits_though_the_difference_is_too_small_to_tell():
    assert await fired(vat(1000.0, 1.00000000000005, 1.0, capacity=1000.0), 5) == (5, 1000.0)


@pytest.mark.asyncio
async def test_a_transition_function_may_give_an_amount_too_small_as_it_may_give_none():
    def mix() -> Results:
        return Results(back=HALF_A_STEP)

    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 1000.0, capacity=2000.0), QuantitativePlace("Well", "real", 2.0),
        Transition(
            "Stir", mix, inputs=[Arcs.take("water", "Well", amount=1.0)], outputs=[Arcs.output("back", "Vat", at_most=1.0)],
            inline=True,
        ),
    ])
    await NetOperations.fire(net, "Stir")
    assert (NestedNets.level(net, "Vat").amount, NestedNets.level(net, "Well").amount) == (1000.0, 1.0)


def test_a_fixed_amount_too_small_beside_a_given_one_that_moves_is_told():
    def gives(well: AmountArc[float]) -> dict[str, float]:
        return {"extent": 1.0}

    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 1000.0), QuantitativePlace("Well", "real", 5.0),
        Transition(
            "Stir", None, inputs=[Arcs.take("out", "Vat", amount=HALF_A_STEP), Arcs.take("well", "Well", amount="extent")],
            outputs=[], binding_function=BindingFunctions.function(gives),
        ),
    ])
    assert held(net) == HeldBack(limit="minimum", arc="out", place="Vat", asked=HALF_A_STEP, had=1000.0)


# The cases of a place that is filled, emptied and stirred --------------------------------------


@pytest.mark.asyncio
async def test_a_place_is_filled_and_emptied_by_tenths():
    assert await fired(vat(0.0, None, 0.1, capacity=0.4), 9) == (4, 0.4)
    assert await fired(vat(0.7, 0.1), 9) == (7, 0.0)


@pytest.mark.asyncio
async def test_a_full_place_drips_and_takes_no_drop():
    done, left = await fired(vat(1000.0, 0.000001, capacity=1000.0), 3)
    assert done == 3 and left == pytest.approx(999.999997, abs=1e-12)
    assert held(vat(1000.0, None, 0.000001, capacity=1000.0)) == HeldBack(
        limit="room", arc="back", place="Vat", asked=0.000001, had=0.0,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("more, lands", [(0.0, True), (1e299, False)])
async def test_with_any_for_its_most_an_amount_is_judged_by_what_it_adds_beyond_the_take(more, lands):
    """The end of the range bounds the place, and a firing may put back all that it took of a full one."""
    huge = 1.7976931348623157e308

    def back(out: AmountArc[float]) -> Results:
        return Results(back=out.arc_amount + more)

    net = NetOperations.build([
        QuantitativePlace("Vat", "real", huge),
        Transition(
            "Stir", back, inputs=[Arcs.take("out", "Vat", amount=huge / 3)], outputs=[Arcs.output("back", "Vat", at_most="any")],
            inline=True, waits_for_launch=True,
        ),
    ])
    await NetOperations.fire(net, "Stir")
    firing = await NetOperations.launch(net, "Stir")
    assert firing.outcome is not None and firing.outcome.landed == lands
    assert NestedNets.level(net, "Vat").amount == huge
    if not lands:
        assert str(firing.outcome.error.__cause__).endswith(f"and has room for 0.0 beyond the {huge / 3!r} the firing took there")


def test_a_batch_held_back_at_its_least_tells_what_every_time_adds():
    """0.5 is within what is allowed of 0.3, which one time's 0.25 more is too small to be helped by."""
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 9.7, capacity=10.0, absolute_tolerance=0.25),
        Transition(
            "Stir", None, batch=True, batch_at_least=2, batch_at_most=2, inputs=[Arcs.take("out", "Vat", amount=1.0)],
            outputs=[Arcs.output("back", "Vat", amount=1.25)],
        ),
    ])
    assert held(net) == HeldBack(limit="room", arc="back", place="Vat", asked=0.5, had=10.0 - 9.7)
