"""A real place's tolerances held to exact numbers (``fractions.Fraction``): two numbers are
the same amount where their exact difference is no more than the exact difference allowed, but
for a rounding of either; only what is asked within that of a figure, and is larger than it, is
judged otherwise than exactly; and the number at rest is never past a limit nor strays from the exact one by more
than that for each act and what rounding explains."""

import math
from fractions import Fraction
from typing import Any, Optional

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from petritype.core.quantities import (
    ArcAmounts, BatchAmounts, BatchAmountsAt, QuantityComparing, QuantityHeldBack, QuantityHold, QuantityHolds,
    QuantityJudging, QuantityLevels, QuantityLimits, QuantityNumbers, QuantityPlaces, QuantityWrites,
)

pytestmark = pytest.mark.property

LARGEST = 1.7976931348623157e308
ANY = st.floats(-LARGEST, LARGEST)
TENTHS = st.integers(-300, 300).map(lambda n: n / 10 + 0.0)
NUMBERS = TENTHS | st.floats(-1e6, 1e6, allow_subnormal=False).map(lambda n: n + 0.0)
TOLERANCES = st.sampled_from([0.0, 1e-9, 1e-6, 0.001, 0.01, 0.25])
RELATIVE = st.sampled_from([1e-9, 1e-9, 1e-6, 0.001])


def rounded(exact: Fraction) -> float:
    """``exact`` as the nearest float, an infinity past the range."""
    try:
        return exact.numerator / exact.denominator
    except OverflowError:
        return math.inf if exact > 0 else -math.inf


def allowed(limits: QuantityLimits, *numbers: float) -> Fraction:
    """The exact difference that ``numbers`` allow at a place of ``limits``."""
    largest = max(abs(Fraction(number)) for number in numbers)
    return Fraction(limits.absolute_tolerance or 0) + Fraction(limits.relative_tolerance or 0) * largest


# More than every rounding of a difference allowed, and of a difference, together, as a part of either.
ROUNDING = Fraction(1, 2**50)


@st.composite
def pairs(draw: Any) -> tuple[float, float, QuantityLimits]:
    """Two numbers and a place: any, or the second within a few steps of what is allowed from the first."""
    limits = QuantityLimits(
        kind="real", absolute_tolerance=draw(TOLERANCES | st.floats(0, LARGEST)),
        relative_tolerance=draw(RELATIVE | st.floats(1e-9, 1, exclude_max=True)),
    )
    first = draw(ANY | NUMBERS)
    if draw(st.booleans()):
        return first, draw(ANY | NUMBERS), limits
    second = first + draw(st.sampled_from([-1, 1])) * rounded(allowed(limits, first))
    for _ in range(draw(st.integers(0, 3))):
        second = math.nextafter(second, draw(st.sampled_from([-math.inf, math.inf])))
    return first, min(max(second, -LARGEST), LARGEST), limits


@example((1e16, 1e16 + 1e7, QuantityLimits(kind="real")))
@example((-LARGEST, LARGEST, QuantityLimits(kind="real", absolute_tolerance=LARGEST, relative_tolerance=0.5)))
@given(pairs())
def test_a_comparison_is_that_of_exact_numbers_but_for_rounding(pair):
    first, second, limits = pair
    apart, numbers = Fraction(first) - Fraction(second), (first, second)
    within = min(allowed(limits, *numbers), Fraction(LARGEST))
    no_more, less, same = (
        ask(limits, first, second, numbers)
        for ask in (QuantityComparing.no_more, QuantityComparing.less, QuantityComparing.same)
    )
    slack = (within + abs(apart)) * ROUNDING + 3 * Fraction(5e-324)
    if abs(apart) <= within - slack:
        assert same and no_more and not less
    if abs(apart) > within + slack:
        assert (no_more, less, same) == (first <= second, first < second, first == second)
    assert same == QuantityComparing.same(limits, second, first, numbers)
    assert [less, same, QuantityComparing.less(limits, second, first, numbers)].count(True) == 1
    assert no_more == (less or same)


@given(st.integers(-(2**63), 2**63 - 1), st.integers(-3, 3))
def test_whole_numbers_are_compared_exactly(first, more):
    whole, second = QuantityLimits(kind="whole"), first + more
    assert QuantityComparing.no_more(whole, first, second, (first, second)) == (first <= second)
    assert QuantityComparing.less(whole, first, second, (first, second)) == (first < second)
    assert QuantityComparing.same(whole, first, second, (first, second)) == (first == second)


@st.composite
def places(draw: Any) -> tuple[QuantityLimits, float]:
    """A real place with room for what it allows many times over, and a number it may keep."""
    minimum = draw(NUMBERS)
    capacity = minimum + draw(st.integers(20, 300).map(lambda n: n / 10) | st.floats(2.0, 1e6))
    relative = draw(RELATIVE)
    if relative * max(abs(minimum), abs(capacity)) > (capacity - minimum) / 16:
        relative = 1e-9
    number = min(max(minimum + (capacity - minimum) * draw(st.floats(0, 1)), minimum), capacity)
    limits = QuantityLimits(
        kind="real", minimum=minimum, capacity=draw(st.sampled_from([capacity, None])),
        absolute_tolerance=draw(TOLERANCES), relative_tolerance=relative,
    )
    return limits, number


@given(st.data(), places())
def test_an_amount_is_judged_otherwise_only_within_what_is_allowed_of_its_figure(data, place):
    limits, number = place
    some = st.none() | st.integers(1, 20).map(lambda n: n / 10)
    holds = [
        QuantityHolds.of_firing("real", data.draw(some), data.draw(some), data.draw(some))
        for _ in range(data.draw(st.integers(0, 2)))
    ]
    there = QuantityLevels.standing(limits, number, holds)
    amount, out, coming, reading = there.amount, there.out, there.coming, there.reading
    figures = [amount, QuantityLevels.available(there), QuantityLevels.room(there)]
    figure = data.draw(st.sampled_from(figures))
    near = figure + data.draw(st.sampled_from([-2, -1, 0, 1, 2])) * float(allowed(limits, amount, figure))
    asked = min(abs(data.draw(st.just(near) | NUMBERS)), LARGEST)
    own_read = data.draw(some)
    top = 0.0 if limits.capacity is None else limits.capacity
    floors = {"minimum": limits.minimum, "own_read": own_read, "read": reading}
    left = QuantityJudging.surveyed(there, None, own_read)

    def judged(held_back, expected):
        """``held_back`` has the reason of each of ``expected``, a figure and the numbers used, that the
        amount passes by more than is allowed, a rounding apart, and no other."""
        told = {reason.by for reason in held_back}
        assert told <= set(expected)
        for by, (had, numbers) in expected.items():
            over, within = Fraction(asked) - Fraction(had), allowed(limits, asked, *numbers)
            if abs(asked - within) <= (asked + within) * ROUNDING:
                continue
            if asked < within:
                assert (by in told) == (over > 0), f"{by}: the amount is compared exactly"
            elif abs(over - within) > (abs(over) + within) * ROUNDING:
                assert (by in told) == (over > within), by

    if asked and number - asked == number:  # too small to change it, which is told alone
        assert QuantityJudging.take(there, asked, own_read) == (QuantityHeldBack(by="minimum", asked=asked, had=number),)
    else:
        judged(QuantityJudging.take(there, asked, own_read), {
            by: (QuantityLevels.above(there, floor), (amount, out, floor)) for by, floor in floors.items() if floor is not None
        })
    if asked and number + asked == number:
        assert QuantityJudging.put(there, asked) == (QuantityHeldBack(by="room", asked=asked, had=number),)
    elif limits.capacity is not None:
        judged(QuantityJudging.put(there, asked), {"room": (QuantityLevels.room(there), (amount, out, coming, top))})
    judged(QuantityJudging.read(there, asked), {"present": (amount, (amount, out))})
    judged(QuantityJudging.survey(there, asked, None, own_read), {"at_least": (left, (amount, out, own_read or 0.0))})
    assert bool(QuantityJudging.inhibitor(there, asked)) != bool(QuantityJudging.read(there, asked))


@given(st.data(), NUMBERS | ANY, st.floats(5e-324, 1e7) | st.floats(5e-324, LARGEST), RELATIVE)
def test_no_number_is_the_same_amount_as_both_limits(data, minimum, span, relative):
    """Of the largest tolerances the limits allow, and the numbers about half way between them."""
    capacity = min(minimum + span, LARGEST)
    absolute = max(min((capacity - minimum) / 2, LARGEST) - relative * max(abs(minimum), abs(capacity)), 0.0)
    middle = minimum / 2 + capacity / 2
    for _ in range(data.draw(st.integers(0, 3))):
        absolute = math.nextafter(absolute, 0)
    for _ in range(data.draw(st.integers(0, 3))):
        middle = math.nextafter(middle, data.draw(st.sampled_from([-LARGEST, LARGEST])))
    fits = QuantityPlaces.limits_contradiction("real", minimum, capacity, absolute, relative) is None
    if capacity == minimum:
        assert fits
        return
    limits = QuantityLimits(kind="real", absolute_tolerance=absolute, relative_tolerance=relative)
    twice, apart = 2 * allowed(limits, minimum, capacity), Fraction(capacity) - Fraction(minimum)
    if apart <= LARGEST and abs(twice - apart) > (twice + apart) * ROUNDING + 4 * Fraction(5e-324):
        assert fits == (twice < apart)
    if fits:
        near = [QuantityComparing.same(limits, middle, limit, (middle, limit)) for limit in (minimum, capacity)]
        assert near != [True, True]


ODD = st.floats(1e-12, 1e12)


@example(0.4, 0.25)
@given(ODD, st.floats(0.001, 1))
def test_a_firing_that_takes_from_a_full_place_and_puts_as_much_back_always_fits_and_ends_exactly_full(capacity, part):
    limits, amount = QuantityLimits(kind="real", capacity=capacity), part * capacity
    number = capacity
    for _ in range(20):
        there = QuantityLevels.standing(limits, number)
        assert not QuantityJudging.take(there, amount)
        assert not QuantityJudging.put(there, amount, amount)
        number = QuantityNumbers.landed(limits, number, QuantityHolds.of_firing("real", amount, amount), amount)
        assert number == capacity


@example(2.1, 0.1, 21)
@given(ODD, st.floats(0.001, 1), st.integers(1, 50))
def test_a_batch_that_puts_back_what_it_takes_at_a_full_place_does_every_time_it_may_take(capacity, part, limit):
    limits, each = QuantityLimits(kind="real", capacity=capacity), part * capacity
    place = BatchAmountsAt(standing=QuantityLevels.standing(limits, capacity), take=each, put=each)
    taking = place.model_copy(update={"put": None})
    assert BatchAmounts.most_times((place,), limit) == BatchAmounts.most_times((taking,), limit)


@given(st.data(), places())
def test_an_amount_added_or_removed_is_refused_as_nothing_up_to_the_tolerance_or_where_it_changes_nothing(data, place):
    """And then for that alone, whatever stands at the place; so is a fixed amount of an arc."""
    limits, number = place
    tolerance: Any = limits.absolute_tolerance
    amount = data.draw(st.sampled_from([0.5, 1.0, 1.0, 2.0])) * tolerance or 5e-324
    for _ in range(data.draw(st.integers(0, 3))):
        amount = math.nextafter(amount, data.draw(st.sampled_from([0.0, math.inf]))) or 5e-324
    some = st.none() | st.integers(1, 20).map(lambda n: n / 10)
    holds = [QuantityHolds.of_firing("real", data.draw(some), data.draw(some), data.draw(some))]
    nothing = Fraction(amount) <= Fraction(tolerance)
    for write, after in ((QuantityWrites.added, number + amount), (QuantityWrites.removed, number - amount)):
        told = [refusal.reason for refusal in write(limits, number, holds, amount).refused]
        assert (told == ["within_tolerance"]) == ("within_tolerance" in told) == (nothing or after == number)
        plain = write(limits.model_copy(update={"absolute_tolerance": 0.0}), number, holds, amount)
        assert ("within_tolerance" in [refusal.reason for refusal in plain.refused]) == (after == number)
    assert (ArcAmounts.contradiction("Syrup", limits, amount) is not None) == nothing
    assert ArcAmounts.move_nothing([(limits, amount), (limits, 0.0)]) == nothing


@given(st.data(), places())
def test_the_number_at_rest_is_never_past_a_limit_nor_left_just_short_of_one_by_larger_amounts(data, place):
    """A story of up to 16 acts at one place, each amount more than the absolute tolerance. An act whose
    amounts are no larger than the difference allowed at a limit may end just short of it. A set may
    leave less than the minimum where no less than that was present, and is not made here."""
    limits, number = place
    tolerance: Any = limits.absolute_tolerance
    top = QuantityLevels.top(limits)
    firings: list[tuple[QuantityHold, Optional[float]]] = []
    exact, moves, scale = Fraction(number), 0, [abs(number), abs(limits.minimum), abs(limits.capacity or 0.0)]

    def amount_near(figure: float) -> float:
        """A part of ``figure``, all of it, or up to the tolerance more, or less."""
        part = figure * data.draw(st.sampled_from([0.25, 0.5, 1.0, 1.0]))
        moved = part + tolerance * data.draw(st.sampled_from([-0.5, 0.0, 0.5, 1.0]))
        return max(min(moved, 1e7), 2 * tolerance, 1e-6)

    for _ in range(data.draw(st.integers(1, 16))):
        held = [hold for hold, _ in firings]
        there = QuantityLevels.standing(limits, number, held)
        act = data.draw(st.sampled_from(["take", "put", "both", "land", "land", "fail", "add", "remove"]))
        before, acted = number, []
        if act in ("take", "put", "both"):
            take = None if act == "put" else amount_near(QuantityLevels.available(there))
            left = QuantityLevels.as_own_arcs_leave(there, take=take)
            put = None if act == "take" else amount_near(QuantityLevels.room(left))
            if (take is None or not QuantityJudging.take(there, take)) and (
                put is None or not QuantityJudging.put(there, put, take)
            ):
                firings.append((QuantityHolds.of_firing("real", take, put), put))
        elif act in ("land", "fail") and firings:
            hold, put = firings.pop(data.draw(st.integers(0, len(firings) - 1)))
            if act == "land":
                number = QuantityNumbers.landed(limits, number, hold, put)
                exact += Fraction(put or 0.0) - Fraction(hold.take)
                acted = [abs((put or 0.0) - hold.take)]
                scale += [hold.take, put or 0.0]
                moves += 1
            else:
                assert QuantityNumbers.failed(limits, number, hold) == number
        elif act in ("add", "remove"):
            adds = act == "add"
            amount = amount_near(QuantityLevels.room(there) if adds else QuantityLevels.available(there))
            write = (QuantityWrites.added if adds else QuantityWrites.removed)(limits, number, held, amount)
            assert (write.number is None) == bool(write.refused)
            if write.number is not None:
                number, moves = write.number, moves + 1
                exact += Fraction(amount if adds else -amount)
                acted = [amount]
                scale += acted
        assert limits.minimum <= number <= top
        if number != before:
            for limit in (limits.minimum, limits.capacity):
                if limit is None or min(acted) <= QuantityComparing.allowed(limits, (before, *acted, limit)):
                    continue
                assert number == limit or not QuantityComparing.same(limits, number, limit, (number, limit))
        step, most = Fraction(math.ulp(max(scale))), 2 * allowed(limits, *scale)
        assert abs(Fraction(number) - exact) <= moves * (most + (8 + 2 * len(firings)) * step)


@given(st.data(), places())
def test_the_times_of_a_batch_are_the_most_that_fit_by_exact_numbers(data, place):
    """But where a time more or less ends within rounding of what is allowed."""
    limits, number = place
    one = data.draw(st.integers(1, 50).map(lambda n: n / 10) | st.floats(0.01, 100))
    takes = data.draw(st.booleans())
    if limits.capacity is None and not takes:
        return
    there = QuantityLevels.standing(limits, number)
    bound = QuantityLevels.available(there) if takes else QuantityLevels.room(there)
    arcs = {"take": one} if takes else {"put": one}
    batch = BatchAmountsAt(standing=there, **arcs)
    times = BatchAmounts.most_times((batch,), 10**12)
    assert BatchAmounts.fits(batch, times) and not BatchAmounts.fits(batch, times + 1)
    limit = limits.minimum if takes else limits.capacity or 0.0

    def past(times: int) -> Fraction:
        """How far ``times`` times is past what they may be, below 0 where they fit."""
        whole = times * Fraction(one)
        within = allowed(limits, rounded(whole), number, limit)
        return whole - Fraction(bound) - (within if one > within else 0)

    steps = 4 * Fraction(math.ulp(bound + abs(number) + abs(limit) + one))
    assert past(times) <= steps and past(times + 1) > -steps
    assert BatchAmounts.most_times((batch,), min(times, 3)) == min(times, 3)
