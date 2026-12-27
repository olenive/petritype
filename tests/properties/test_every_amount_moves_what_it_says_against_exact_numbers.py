"""At real places of odd sizes, whatever fixed amounts are added, removed, taken and put back, held to
exact numbers (``fractions.Fraction``): the number stays within the place's limits; it changes by what
moved, to within the difference allowed for each firing; no amount is moved one way while the number
stands still, or while more goes than there was; and a firing that puts back what it took leaves the
number where it stood, to the bit."""

import math
from fractions import Fraction
from typing import Any, NamedTuple, Optional

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from petritype.core.quantities import (
    BatchAmounts, BatchAmountsAt, QuantityHold, QuantityHolds, QuantityJudging, QuantityLevels, QuantityLimits, QuantityNumbers,
    QuantityWrites,
)

pytestmark = pytest.mark.property


class Tank(NamedTuple):
    """A real place, the number it keeps and what other firings hold there."""

    limits: QuantityLimits
    number: float
    held: tuple[QuantityHold, ...] = ()


def tank(
    capacity: float, number: float, *held: QuantityHold, minimum: float = 0.0, absolute: float = 0.0, relative: float = 1e-9,
) -> Tank:
    limits = QuantityLimits(
        kind="real", minimum=minimum, capacity=capacity, absolute_tolerance=absolute, relative_tolerance=relative,
    )
    return Tank(limits, number, held)


@st.composite
def tanks(draw: Any) -> Tank:
    """A place of an odd size, a millionth of a millionth to a million million, full, at its minimum or
    between them, with nothing held there, room kept, or an amount being read."""
    capacity = draw(st.floats(1e-12, 1e12))
    minimum = draw(st.sampled_from([0.0, 0.0, 0.5, 0.99, -1.0])) * capacity
    span = capacity - minimum
    number = draw(st.sampled_from([capacity, minimum]) | st.floats(0, 1).map(lambda part: min(minimum + part * span, capacity)))
    some = draw(st.floats(0, 1))
    held = draw(st.sampled_from([
        (), (), (QuantityHolds.of_firing("real", put=some * (capacity - number)),),
        (QuantityHolds.of_firing("real", read=max(some * number, 0.0)),),
    ]))
    return tank(
        capacity, number, *held, minimum=minimum, absolute=draw(st.sampled_from([0.0, 0.0, 1e-6, 0.01, 0.25])) * span,
        relative=draw(st.sampled_from([1e-9, 1e-9, 1e-6])),
    )


def allowed(place: Tank, *asked: float) -> Fraction:
    """The most that any comparison there, of these amounts, allows: by the largest number of all."""
    limits, number, held = place
    numbers = [number, limits.minimum, limits.capacity, *asked, *(hold.coming for hold in held)]
    return Fraction(limits.absolute_tolerance or 0) + Fraction(limits.relative_tolerance or 0) * max(
        abs(Fraction(each or 0)) for each in numbers
    )


def step(place: Tank, *asked: float) -> Fraction:
    """More than every rounding of one act there."""
    return 8 * Fraction(math.ulp(max(map(abs, (place.number, place.limits.minimum, place.limits.capacity or 0.0, *asked)))))


@st.composite
def amounts(draw: Any, place: Tank) -> float:
    """An amount from a part in ten million million of the place's size to all of it, as often one about
    as large as the difference allowed, or as one step of a float there; above the absolute tolerance."""
    amount = draw(sizes(place))
    least = place.limits.absolute_tolerance or 0.0
    return amount if amount > least else math.nextafter(least + amount, math.inf)


def sizes(place: Tank) -> st.SearchStrategy[float]:
    """The sizes of ``amounts``, whatever the absolute tolerance."""
    size = max(abs(place.limits.minimum), abs(place.limits.capacity or 0.0))
    return (
        st.floats(-13, 0).map(lambda power: 10**power * size)
        | st.sampled_from([0.5, 0.999, 1.0, 1.00000004, 1.0000001, 1.001, 1.5, 2.0]).map(lambda part: part * float(allowed(place)))
        | st.sampled_from([0.25, 0.5, 0.75, 1.0, 3.0]).map(lambda part: part * math.ulp(size))
    )


def moved(place: Tank, take: Optional[float], put: Optional[float]) -> Optional[float]:
    """The number once a firing that takes ``take`` and puts ``put`` has landed; ``None`` where it does not fit."""
    limits, number, held = place
    there = QuantityLevels.standing(limits, number, held)
    if take is not None and QuantityJudging.take(there, take):
        return None
    if put is not None and QuantityJudging.put(there, put, take):
        return None
    return QuantityNumbers.landed(limits, number, QuantityHolds.of_firing("real", take, put), put)


FULL = tank(1000.0, 1000.0)


def again_and_again(place: Tank, amount: float, adds: bool) -> None:
    """Moves ``amount`` one way until it no longer fits, or 12 times, by a firing and from outside alike:
    each time the number changes."""
    limits, first, held = place
    there = QuantityLevels.standing(limits, first, held)
    bound = QuantityLevels.room(there) if adds else QuantityLevels.available(there)
    for done in range(1, 13):
        write = (QuantityWrites.added if adds else QuantityWrites.removed)(limits, place.number, held, amount)
        number = moved(place, None, amount) if adds else moved(place, amount, None)
        assert write.number == number
        if number is None:
            return
        change = (Fraction(number) - Fraction(place.number)) * (1 if adds else -1)
        assert abs(change - Fraction(amount)) <= allowed(place, amount) + step(place, amount)
        assert change > 0 and limits.minimum <= number <= QuantityLevels.top(limits)
        assert done * Fraction(amount) <= Fraction(bound) + allowed(place, amount) + done * step(place, amount)
        place = place._replace(number=number)


@pytest.mark.parametrize("place, amount, adds", [
    (FULL, 0.000001, False), (FULL, 0.000001, True), (tank(2000.0, 1000.0, minimum=1000.0), 0.000001, True),
    (tank(2000.0, 1000.0, minimum=1000.0), 0.000001, False),
    (tank(1000.0, 1000.0, QuantityHolds.of_firing("real", read=1000.0)), 0.000001, False),
    (tank(1000.0, 0.0, QuantityHolds.of_firing("real", put=1000.0)), 0.000001, True),
    (tank(10.0, 0.0, absolute=0.25), 0.25000000001, True), (tank(10.0, 0.0, absolute=0.25), 0.25000000001, False),
    (FULL, 0.0000010000000399900002, False), (FULL, 0.0000010000000543, False), (FULL, 0.00000000000005, False),
    (tank(1000.0, 500.0), 0.00000000000001, True),
])
def test_the_amounts_that_once_moved_without_end_do_not(place, amount, adds):
    again_and_again(place, amount, adds)


@settings(max_examples=max(400, settings().max_examples))
@given(st.data(), tanks(), st.booleans())
def test_an_amount_moved_one_way_moves_the_number_each_time_and_no_more_goes_than_there_was(data, place, adds):
    again_and_again(place, data.draw(amounts(place)), adds)


def stirred(place: Tank, take: float, put: float) -> int:
    """Fires what takes ``take`` and puts ``put`` until it no longer fits, or 12 times, which is answered."""
    limits, first, _ = place
    for done in range(12):
        number = moved(place, take, put)
        if number is None:
            return done
        assert limits.minimum <= number <= QuantityLevels.top(limits)
        change, meant = Fraction(number) - Fraction(place.number), Fraction(put) - Fraction(take)
        assert abs(change - meant) <= allowed(place, take, put) + step(place, take, put)
        # However often it fires: the number is moved onto the limit it nears once, and that is all.
        gone = Fraction(number) - Fraction(first) - (done + 1) * meant
        assert abs(gone) <= 2 * allowed(place, take, put) + (done + 1) * step(place, take, put)
        assert take != put or number == first
        place = place._replace(number=number)
    return 12


@pytest.mark.parametrize("place, take, put, done", [
    (tank(10.0, 10.0, absolute=0.25), 1.0, 1.25, 0), (tank(10.0, 10.0, absolute=0.25), 1.25, 1.0, 12),
    (FULL, 1.0, 1.0000005, 0), (FULL, 1.0000005, 1.0, 12), (FULL, 0.0000001, 0.0000001, 12), (tank(0.4, 0.4), 0.1, 0.1, 12),
])
def test_a_full_place_is_no_source_and_no_drain_for_a_firing_that_takes_and_puts(place, take, put, done):
    assert stirred(place, take, put) == done


@settings(max_examples=max(400, settings().max_examples))
@given(st.data(), tanks())
def test_what_a_firing_takes_and_puts_back_changes_the_number_by_the_difference(data, place):
    """And by nothing where the two are equal."""
    parts = st.sampled_from([0.1, 0.25, 1 / 3, 0.5]).map(lambda part: part * (place.number - place.limits.minimum))
    take = data.draw(amounts(place) | parts.filter(lambda part: part > (place.limits.absolute_tolerance or 0.0)))
    apart = data.draw(sizes(place)) * data.draw(st.sampled_from([-1, 0, 1, 1]))
    stirred(place, take, max(take + apart, take / 2))


@given(st.data(), tanks(), st.booleans())
def test_a_batch_moves_no_more_times_than_there_is_for_but_for_what_is_allowed(data, place, adds):
    one = data.draw(amounts(place))
    there = QuantityLevels.standing(*place)
    bound = QuantityLevels.room(there) if adds else QuantityLevels.available(there)
    times = BatchAmounts.most_times((BatchAmountsAt(standing=there, **{"put" if adds else "take": one}),), 10**15)
    whole = BatchAmounts.of_times(times, one)
    over = Fraction(whole) - Fraction(bound)
    assert over <= allowed(place, whole) + step(place, whole)
    least = Fraction(place.limits.absolute_tolerance or 0) + Fraction(place.limits.relative_tolerance or 0) * abs(
        Fraction(place.number)
    )
    assert over <= step(place) or Fraction(one) > least, "a small amount fits exactly or not at all"
    assert over < Fraction(one), "and never a whole time more"
