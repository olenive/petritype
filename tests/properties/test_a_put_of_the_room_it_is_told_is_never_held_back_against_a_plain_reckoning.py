"""At real places of odd sizes, at and near full, a transition that takes a fixed amount and whose binding
function gives what it puts back there: one that puts the room it is told, or a part of it, is never held
back where its take fits, and one that puts more fits only by what it adds beyond the take, held to a
plain reckoning of that rule."""

import asyncio
import math
from collections.abc import Callable
from typing import Any, NamedTuple, Optional

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from petritype import Arcs, BindingFunctions, NestedNets, Net, NetOperations, QuantitativePlace, Transition, TransitionStatuses
from petritype.core.binding_functions import AmountArc
from petritype.core.quantities import NamedAmountAt, NamedAmounts, QuantityHolds, QuantityJudging, QuantityLevels, QuantityLimits

pytestmark = pytest.mark.property


class Vat(NamedTuple):
    """A real place of no minimum, the number it holds and what is taken from it."""

    capacity: float
    absolute: float
    number: float
    take: float


@st.composite
def vats(draw: Any) -> Vat:
    """A place full, a step or a sliver below full, or anywhere, and a take of a size that leaves rounding."""
    capacity = draw(st.sampled_from([0.4, 1.0, 1000.0, 1024.0]) | st.floats(1e-9, 1e9))
    absolute = draw(st.sampled_from([0.0, 0.0, 1e-6, 0.01])) * capacity
    below = draw(
        st.sampled_from([0.0, 0.0, math.ulp(capacity), 1e-10 * capacity, 1e-7 * capacity, 0.5 * capacity])
        | st.floats(0, 1).map(lambda part: part * capacity)
    )
    number = max(capacity - below, 0.0)
    share = draw(st.integers(1, 99).map(lambda tenths: tenths / 10000) | st.floats(-13, 0).map(lambda power: 10**power))
    take = min(share * capacity, number)
    assume(take > absolute)
    return Vat(capacity, absolute, number, take)


def stirred(vat: Vat, gives: Callable[[float], float], told: Optional[list[float]] = None) -> Net:
    """``vat`` as a net whose transition puts back what ``gives`` answers for the room it is told, each
    noted in ``told``."""
    def amount(back: AmountArc[float]) -> dict[str, float]:
        room = back.level.room
        assert room is not None
        if told is not None:
            told.append(room)
        return {"extent": gives(room)}

    return NetOperations.build([
        QuantitativePlace("Vat", "real", vat.number, capacity=vat.capacity, absolute_tolerance=vat.absolute),
        Transition(
            "Stir", None, inputs=[Arcs.take("out", "Vat", amount=vat.take)],
            outputs=[Arcs.output("back", "Vat", amount="extent")], binding_function=BindingFunctions.function(amount),
        ),
    ])


def enabled(net: Net) -> bool:
    return TransitionStatuses.of(net, "Stir").enabling.enabled


def fits_by_the_difference(vat: Vat, put: float) -> bool:
    """The first way, written out: what is put beyond the take is 0 or less, or changes the number and is
    no more than the room before the take, by the difference allowed where that is smaller than it."""
    beyond, room = put - vat.take, vat.capacity - vat.number
    allowed = vat.absolute + 1e-9 * max(put, vat.capacity)
    if beyond <= 0:
        return True
    return vat.number + beyond != vat.number and (beyond <= room or (beyond > allowed and beyond - room <= allowed))


@settings(max_examples=max(200, settings().max_examples))
@given(vats(), st.sampled_from([1.0, 1.0, 0.999, 0.5, 0.1]))
def test_a_function_that_puts_the_room_it_is_told_or_a_part_of_it_is_never_held_back(vat, part):
    assume(enabled(stirred(vat, lambda room: 0.0)))
    net = stirred(vat, lambda room: room * part)
    number = vat.number
    for _ in range(3):
        if vat.take > number or number - vat.take == number:
            break  # what is left no longer covers the take
        assert enabled(net)
        asyncio.run(NetOperations.fire(net, "Stir"))
        number = NestedNets.level(net, "Vat").amount
        assert 0.0 <= number <= vat.capacity


@settings(max_examples=max(200, settings().max_examples))
@given(st.data(), vats())
def test_a_put_of_more_than_the_room_told_fits_by_the_difference_alone(data, vat):
    told: list[float] = []
    assume(enabled(stirred(vat, lambda room: 0.0, told)))
    room = told[0]
    allowed = vat.absolute + 1e-9 * vat.capacity
    put = data.draw(
        st.just(math.nextafter(room, math.inf))
        | st.sampled_from([0.25, 0.5, 1.0, 2.0]).map(lambda steps: room + steps * math.ulp(vat.capacity))
        | st.sampled_from([0.1, 0.5, 0.999, 1.001, 2.0]).map(lambda part: room + part * allowed)
    )
    assume(put > room)
    assert enabled(stirred(vat, lambda _: put)) == fits_by_the_difference(vat, put)


@settings(max_examples=max(400, settings().max_examples))
@given(vats(), st.floats(0, 0.5) | st.integers(0, 50).map(lambda part: part / 100), st.booleans(), st.integers(0, 12))
def test_the_room_told_and_as_much_as_fits_fit_while_other_firings_hold_something(vat, part, takes, steps):
    limits = QuantityLimits(kind="real", capacity=vat.capacity, absolute_tolerance=vat.absolute)
    held = QuantityHolds.of_firing("real", part * vat.number, None if takes else vat.capacity - vat.number + part * vat.number)
    there = QuantityLevels.standing(limits, vat.number, (held,))
    assume(not QuantityJudging.take(there, vat.take))
    told = QuantityLevels.level(QuantityLevels.as_own_arcs_leave(there, take=vat.take)).room
    assert told is not None and QuantityJudging.put(there, told, vat.take) == ()
    beside = NamedAmountAt(standing=there, puts=True, fixed_take=vat.take)
    well = QuantityLevels.standing(QuantityLimits(kind="real"), vat.take + steps * math.ulp(vat.take), ())
    for places in ((beside,), (beside, NamedAmountAt(standing=well, takes=True))):
        much = NamedAmounts.as_much_as_fits(places)
        assert much is not None and much >= min(vat.take, well.amount) and QuantityJudging.put(there, much, vat.take) == ()
    held_too = QuantityLimits(kind="real", minimum=vat.capacity - held.take, absolute_tolerance=vat.absolute)
    drained = QuantityLevels.standing(held_too, vat.capacity, (held,))
    put, take = (NamedAmounts.as_much_as_fits((place,)) for place in (
        NamedAmountAt(standing=there, puts=True), NamedAmountAt(standing=drained, takes=True),
    ))
    assert put is not None and QuantityJudging.put(there, put) == ()
    assert take is not None and QuantityJudging.take(drained, take) == ()
