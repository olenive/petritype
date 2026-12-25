"""A real place's tolerance held to exact numbers (``fractions.Fraction``): with none, every
answer is the exact comparison's; with one, only what is asked within it of a figure is
judged otherwise, and the number at rest is never past a limit nor strays from the exact
one by more than the tolerance for each act and what rounding explains."""

import math
from fractions import Fraction
from typing import Any, Optional

import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from petritype.core.quantities import (
    ArcAmounts, BatchAmounts, BatchAmountsAt, QuantityComparing, QuantityHold, QuantityHolds, QuantityJudging,
    QuantityLevels, QuantityLimits, QuantityNumbers, QuantityPlaces, QuantityWrites,
)

pytestmark = pytest.mark.property

LARGEST = 1.7976931348623157e308
ANY = st.floats(-LARGEST, LARGEST)
TENTHS = st.integers(-300, 300).map(lambda n: n / 10 + 0.0)
NUMBERS = TENTHS | st.floats(-1e6, 1e6, allow_subnormal=False).map(lambda n: n + 0.0)
TOLERANCES = st.sampled_from([1e-9, 1e-6, 0.001, 0.01, 0.25])


def rounded(exact: Fraction) -> float:
    """``exact`` as the nearest float, an infinity past the range."""
    try:
        return exact.numerator / exact.denominator
    except OverflowError:
        return math.inf if exact > 0 else -math.inf


@st.composite
def pairs(draw: Any) -> tuple[float, float, float]:
    """Two numbers and a tolerance: any, or the second within a few steps of the tolerance
    from the first."""
    first, tolerance = draw(ANY | NUMBERS), draw(TOLERANCES | st.floats(5e-324, LARGEST))
    if draw(st.booleans()):
        return first, draw(ANY | NUMBERS), tolerance
    second = first + draw(st.sampled_from([-1, 1])) * tolerance
    for _ in range(draw(st.integers(0, 3))):
        second = math.nextafter(second, draw(st.sampled_from([-math.inf, math.inf])))
    return first, min(max(second, -LARGEST), LARGEST), tolerance


@example((1e16, 1e16 + 2, 1.5))
@example((-LARGEST, LARGEST, LARGEST))
@given(pairs())
def test_a_comparison_differs_from_the_exact_one_only_within_the_tolerance(pair):
    first, second, tolerance = pair
    apart = Fraction(first) - Fraction(second)
    no_more, less, same = (
        ask(tolerance, first, second)
        for ask in (QuantityComparing.no_more, QuantityComparing.less, QuantityComparing.same)
    )
    if abs(apart) <= Fraction(tolerance):
        assert same and no_more and not less
    if rounded(abs(apart)) > tolerance:
        assert (no_more, less, same) == (first <= second, first < second, first == second)
    assert same == QuantityComparing.same(tolerance, second, first)
    assert [less, same, QuantityComparing.less(tolerance, second, first)].count(True) == 1
    assert no_more == (less or same)


@given(ANY | NUMBERS, ANY | NUMBERS)
def test_with_none_a_comparison_is_the_exact_one(first, second):
    assert QuantityComparing.no_more(None, first, second) == (first <= second)
    assert QuantityComparing.less(None, first, second) == (first < second)
    assert QuantityComparing.same(None, first, second) == (first == second)


@st.composite
def places(draw: Any, tolerance: Optional[float] = None) -> tuple[QuantityLimits, float]:
    """A real place with room for its tolerance many times over, and a number it may keep."""
    minimum = draw(NUMBERS)
    capacity = minimum + draw(st.integers(20, 300).map(lambda n: n / 10) | st.floats(2.0, 1e6))
    number = min(max(minimum + (capacity - minimum) * draw(st.floats(0, 1)), minimum), capacity)
    limits = QuantityLimits(
        kind="real", minimum=minimum, capacity=draw(st.sampled_from([capacity, None])),
        tolerance=draw(TOLERANCES) if tolerance is None else tolerance,
    )
    return limits, number


@given(st.data(), places())
def test_an_amount_is_judged_otherwise_only_within_the_tolerance_of_its_figure(data, place):
    limits, number = place
    exactly = limits.model_copy(update={"tolerance": None})
    some = st.none() | st.integers(1, 20).map(lambda n: n / 10)
    holds = [
        QuantityHolds.of_firing("real", data.draw(some), data.draw(some), data.draw(some))
        for _ in range(data.draw(st.integers(0, 2)))
    ]
    there, plain = (QuantityLevels.standing(each, number, holds) for each in (limits, exactly))
    tolerance = limits.tolerance or 0.0
    figures = [there.amount, QuantityLevels.available(there), QuantityLevels.room(there)]
    near = st.sampled_from(figures).map(lambda figure: figure + data.draw(st.sampled_from([-1, 1])) * tolerance)
    asked = abs(data.draw(near | NUMBERS))
    assume(asked <= 1e300)
    own_read = data.draw(some)

    for judge in (
        lambda standing: QuantityJudging.take(standing, asked, own_read),
        lambda standing: QuantityJudging.put(standing, asked), lambda standing: QuantityJudging.read(standing, asked),
        lambda standing: QuantityJudging.survey(standing, asked, None, own_read),
    ):
        lenient, exact = judge(there), judge(plain)
        assert {reason.by for reason in lenient} <= {reason.by for reason in exact}
        kept = {reason.by for reason in lenient}
        for reason in exact:
            assert (reason.by in kept) == (reason.asked - reason.had > tolerance)
            assert reason.rounding == math.isclose(reason.asked, reason.had)
        assert not any(reason.rounding for reason in lenient)
    inhibits = bool(QuantityJudging.inhibitor(there, asked))
    assert inhibits == (asked - there.amount <= tolerance) != (QuantityJudging.read(there, asked) != ())


@given(st.data(), NUMBERS | ANY, st.floats(5e-324, 1e7) | st.floats(5e-324, LARGEST))
def test_no_number_is_within_a_tolerance_of_both_limits(data, minimum, span):
    """Of the largest tolerances the limits allow, and the numbers about half way between them."""
    capacity = min(minimum + span, LARGEST)
    tolerance = min((capacity - minimum) / 2, LARGEST)
    middle = minimum / 2 + capacity / 2
    for _ in range(data.draw(st.integers(0, 3))):
        tolerance = math.nextafter(tolerance, 0)
    for _ in range(data.draw(st.integers(0, 3))):
        middle = math.nextafter(middle, data.draw(st.sampled_from([-LARGEST, LARGEST])))
    fits = QuantityPlaces.limits_contradiction("real", minimum, capacity, tolerance) is None
    if capacity - minimum <= LARGEST:
        assert fits == (tolerance > 0 and 2 * Fraction(tolerance) < Fraction(capacity - minimum))
    if fits:
        near = [QuantityComparing.same(tolerance, middle, limit) for limit in (minimum, capacity)]
        assert near != [True, True]


@given(st.data(), places())
def test_an_amount_added_or_removed_is_refused_as_nothing_up_to_the_tolerance_and_never_above_it(data, place):
    """And then for that alone, whatever stands at the place; so is a fixed amount of an arc."""
    limits, number = place
    tolerance: Any = limits.tolerance
    amount = data.draw(st.sampled_from([0.5, 1.0, 1.0, 2.0])) * tolerance
    for _ in range(data.draw(st.integers(0, 3))):
        amount = math.nextafter(amount, data.draw(st.sampled_from([0.0, math.inf])))
    some = st.none() | st.integers(1, 20).map(lambda n: n / 10)
    holds = [QuantityHolds.of_firing("real", data.draw(some), data.draw(some), data.draw(some))]
    nothing = Fraction(amount) <= Fraction(tolerance)
    for write in (QuantityWrites.added, QuantityWrites.removed):
        told = [refusal.reason for refusal in write(limits, number, holds, amount).refused]
        assert (told == ["within_tolerance"]) == ("within_tolerance" in told) == nothing
        plain = write(limits.model_copy(update={"tolerance": None}), number, holds, amount)
        assert "within_tolerance" not in [refusal.reason for refusal in plain.refused]
    assert (ArcAmounts.contradiction("Syrup", limits, amount) is not None) == nothing
    assert ArcAmounts.move_nothing([(limits, amount), (limits, 0.0)]) == nothing


@given(st.data(), places())
def test_the_number_at_rest_is_never_past_a_limit_nor_just_short_of_one(data, place):
    """A story of up to 16 acts at one place, each amount more than the tolerance. A set may
    leave less than the minimum where no less than that was present, and is not made here."""
    limits, number = place
    tolerance: Any = limits.tolerance
    top = QuantityLevels.top(limits)
    firings: list[tuple[QuantityHold, Optional[float]]] = []
    exact, moves, scale = Fraction(number), 0, [abs(number), abs(limits.minimum), abs(limits.capacity or 0.0)]

    def amount_near(figure: float) -> float:
        """A part of ``figure``, all of it, or up to the tolerance more, or less."""
        part = figure * data.draw(st.sampled_from([0.25, 0.5, 1.0, 1.0]))
        moved = part + tolerance * data.draw(st.sampled_from([-0.5, 0.0, 0.5, 1.0]))
        return max(min(moved, 1e7), 2 * tolerance)

    for _ in range(data.draw(st.integers(1, 16))):
        held = [hold for hold, _ in firings]
        there = QuantityLevels.standing(limits, number, held)
        act = data.draw(st.sampled_from(["take", "put", "both", "land", "land", "fail", "add", "remove"]))
        before = number
        if act in ("take", "put", "both"):
            take = None if act == "put" else amount_near(QuantityLevels.available(there))
            left = QuantityLevels.as_own_arcs_leave(there, take=take)
            put = None if act == "take" else amount_near(QuantityLevels.room(left))
            if (take is None or not QuantityJudging.take(there, take)) and (
                put is None or not QuantityJudging.put(left, put)
            ):
                firings.append((QuantityHolds.of_firing("real", take, put), put))
        elif act in ("land", "fail") and firings:
            hold, put = firings.pop(data.draw(st.integers(0, len(firings) - 1)))
            if act == "land":
                number = QuantityNumbers.landed(limits, number, hold, put)
                exact += Fraction(put or 0.0) - Fraction(hold.take)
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
                scale.append(amount)
        assert limits.minimum <= number <= top
        if number != before:
            for limit in (limits.minimum, limits.capacity):
                assert limit is None or number == limit or not QuantityComparing.same(tolerance, number, limit)
        step = Fraction(math.ulp(max(scale)))
        assert abs(Fraction(number) - exact) <= moves * (Fraction(tolerance) + (8 + 2 * len(firings)) * step)


@given(st.data(), places())
def test_the_times_of_a_batch_are_the_most_that_fit_by_exact_numbers(data, place):
    """But where a time more or less ends within rounding of the tolerance."""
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
    tolerance = limits.tolerance or 0.0
    steps = 2 * Fraction(math.ulp(bound + tolerance + one))
    assert times * Fraction(one) <= Fraction(bound) + Fraction(tolerance) + steps
    assert (times + 1) * Fraction(one) > Fraction(bound) + Fraction(tolerance) - steps
    assert BatchAmounts.most_times((batch,), min(times, 3)) == min(times, 3)
