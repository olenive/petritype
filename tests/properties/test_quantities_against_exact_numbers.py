"""The arithmetic of a quantitative place held to exact numbers.

Whole numbers are held to Python's exact integers, and real ones to ``fractions.Fraction``:
one operation on two floats is the exact outcome rounded once. A story of random acts at one
place, firings launched, landed and failed, and writes from outside, then checks that
whatever is judged to fit ends within the place's limits, with no limit moving a number by
more than rounding explains."""

import math
from fractions import Fraction
from typing import Any

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from petritype.core.quantities import (
    NamedAmountAt, NamedAmounts, QuantityComparing, QuantityHold, QuantityHolds, QuantityJudging, QuantityKinds, QuantityLevels,
    QuantityLimits, QuantityNumbers, QuantityWrites,
)

pytestmark = pytest.mark.property

KINDS = st.sampled_from(["whole", "real"])


def numbers(kind: str, lowest: float = -(10**6), highest: float = 10**6) -> st.SearchStrategy[Any]:
    """Numbers of ``kind`` from ``lowest`` to ``highest``: for a real, tenths, where rounding
    shows most, beside any float."""
    whole = st.integers(int(lowest), int(highest))
    if kind == "whole":
        return st.one_of(st.integers(max(int(lowest), -30), min(int(highest), 30)), whole)
    tenths = st.integers(int(lowest), int(highest)).map(lambda n: n / 10)
    few = st.integers(max(int(lowest), -30), min(int(highest), 30)).map(lambda n: n / 10)
    return st.one_of(few, few, tenths, st.floats(lowest, highest, allow_subnormal=False)).map(lambda n: n + 0.0)


def _range_of(kind: Any) -> tuple[Any, Any]:
    return QuantityKinds.lowest(kind), QuantityKinds.highest(kind)


def amounts(kind: str, highest: float = 10**6) -> st.SearchStrategy[Any]:
    return numbers(kind, 0, highest)


def rounded(exact: Fraction) -> float:
    """``exact`` as the nearest float, which one operation in 64-bit floats gives."""
    return exact.numerator / exact.denominator + 0.0


def step_at(*figures: Any) -> float:
    """One rounding step at the largest of ``figures``."""
    return math.ulp(max(abs(float(figure)) for figure in figures))


@st.composite
def places(draw: Any, wide: bool = False) -> tuple[QuantityLimits, Any]:
    """A place's limits, and a number it may keep, at or above its minimum: over the whole
    range of its kind where ``wide``."""
    kind = draw(KINDS)
    any_number = numbers(kind, *_range_of(kind)) if wide else numbers(kind)
    minimum, number, capacity = sorted(draw(any_number) for _ in range(3))
    capacity = draw(st.sampled_from([capacity, None]))
    return QuantityLimits(kind=kind, minimum=minimum, capacity=capacity), number


@st.composite
def held_places(draw: Any) -> tuple[QuantityLimits, Any, list[QuantityHold]]:
    """A place as ``places`` draws it, and any holds, whether or not they would have fitted."""
    limits, number = draw(places())
    some = st.none() | amounts(limits.kind)
    holds = [
        QuantityHolds.of_firing(limits.kind, draw(some), draw(some), draw(some)) for _ in range(draw(st.integers(0, 4)))
    ]
    return limits, number, [hold.model_copy(update={"before_set": draw(st.booleans())}) for hold in holds]


@given(st.data(), KINDS)
def test_a_total_rounds_the_exact_sum_once_at_each_addition(data, kind):
    terms = data.draw(st.lists(amounts(kind), max_size=8))
    total = QuantityHolds.total(kind, terms)
    if kind == "whole":
        assert total == sum(terms)
        return
    so_far = 0.0
    for term in terms:
        so_far = rounded(Fraction(so_far) + Fraction(term))
    assert total == so_far
    exact = sum(map(Fraction, terms), Fraction(0))
    assert abs(Fraction(total) - exact) <= len(terms) * Fraction(step_at(total))


@example((QuantityLimits(kind="real", capacity=0.5), 0.2, [
    QuantityHolds.of_firing("real", take=0.1), QuantityHolds.of_firing("real", put=0.1),
]))
@given(held_places())
def test_each_figure_of_a_level_is_the_exact_one_rounded_at_each_operation(held):
    limits, number, holds = held
    level = QuantityLevels.level(QuantityLevels.standing(limits, number, holds))

    def less(first: Any, second: Any) -> Any:
        return first - second if limits.kind == "whole" else rounded(Fraction(first) - Fraction(second))

    in_the_number = QuantityHolds.total(limits.kind, [hold.take for hold in holds if not hold.before_set])
    assert level.amount == less(number, in_the_number)
    reads = [hold.read for hold in holds if hold.read is not None]
    assert level.reading == (max(reads) if reads else None)
    floor = max([limits.minimum, *reads])
    assert level.available == max(less(level.amount, floor), 0)
    coming = QuantityHolds.total(limits.kind, [hold.coming for hold in holds])
    if limits.capacity is None:
        assert (level.coming, level.room) == (0, None)
    else:
        assert level.coming == coming
        assert level.room == max(less(less(less(limits.capacity, level.amount), level.out), coming), 0)


@given(st.data(), held_places())
def test_the_level_an_own_arc_leaves_is_the_one_its_launch_gives_but_for_its_take_counted_out(data, held):
    limits, number, holds = held
    kind, some = limits.kind, st.none() | amounts(limits.kind)
    take, put, read = data.draw(some), data.draw(some), data.draw(some)
    before = QuantityLevels.standing(limits, number, holds)
    left = QuantityLevels.as_own_arcs_leave(before, take, put, read)
    launched = QuantityLevels.standing(limits, number, [*holds, QuantityHolds.of_firing(kind, take, put, read)])
    assert (left.coming, left.reading, left.out) == (launched.coming, launched.reading, before.out)
    if kind == "whole":
        assert left.amount == launched.amount and launched.out == left.out + (take or 0)
    else:
        moved = [take or 0.0, *(hold.take for hold in holds)]
        assert abs(left.amount - launched.amount) <= (len(moved) + 2) * step_at(number, launched.amount, sum(moved))


@given(st.data(), KINDS)
def test_no_figure_but_what_is_present_and_the_limits_is_below_0_and_none_passes_the_range(data, kind):
    """Over the whole range, where a sum may pass it on the way."""
    lowest, highest = _range_of(kind)
    any_number = numbers(kind, lowest, highest) | st.sampled_from([lowest, highest])
    any_amount = any_number.map(lambda n: min(abs(n), highest))
    minimum, capacity = sorted((data.draw(any_number), data.draw(any_number)))
    limits = QuantityLimits(kind=kind, minimum=minimum, capacity=data.draw(st.sampled_from([None, capacity])))
    holds = [
        QuantityHolds.of_firing(kind, *(data.draw(st.none() | any_amount) for _ in range(3)))
        for _ in range(data.draw(st.integers(0, 4)))
    ]
    number = min(data.draw(any_number), QuantityLevels.top(limits))
    level = QuantityLevels.level(QuantityLevels.standing(limits, number, holds))
    for name, figure in level:
        if figure is not None:
            assert lowest <= figure <= highest, (name, figure)
            assert figure >= 0 or name in ("amount", "minimum", "capacity"), (name, figure)
            assert QuantityKinds.contradiction(kind, figure) is None and type(figure) is type(level.amount)


def more_than_allowed(limits: QuantityLimits, *numbers: float) -> float:
    """An amount well above the difference allowed in a comparison of ``numbers`` at a real place."""
    return 1e-8 * (1 + sum(map(abs, numbers)) + abs(limits.minimum) + abs(limits.capacity or 0.0))


@example((QuantityLimits(kind="real", minimum=0.1), 0.7))
@given(places())
def test_a_take_of_exactly_what_is_available_fits_and_lands_at_the_minimum(place):
    """To the last bit for a whole number. A real lands at the minimum too."""
    limits, number = place
    standing = QuantityLevels.standing(limits, number)
    available = QuantityLevels.available(standing)
    assert QuantityJudging.take(standing, available) == ()
    landed = QuantityNumbers.landed(limits, number, QuantityHolds.of_firing(limits.kind, take=available))
    assert QuantityWrites.removed(limits, number, (), available).number == landed
    if limits.kind == "whole":
        assert landed == limits.minimum
        assert QuantityJudging.take(standing, available + 1)
    else:
        assert landed == limits.minimum
        assert QuantityJudging.take(standing, available + more_than_allowed(limits, number))


@example((QuantityLimits(kind="real", capacity=0.9), 0.3))
@example((QuantityLimits(kind="real", capacity=0.9), 0.2))
@given(places().filter(lambda place: place[0].capacity is not None))
def test_a_put_of_exactly_the_room_fits_and_lands_at_the_capacity(place):
    """To the last bit for a whole number. A real lands at the capacity too."""
    limits, number = place
    capacity: Any = limits.capacity
    standing = QuantityLevels.standing(limits, number)
    room = QuantityLevels.room(standing)
    assert QuantityJudging.put(standing, room) == ()
    landed = QuantityNumbers.landed(limits, number, QuantityHolds.of_firing(limits.kind, put=room), room)
    assert QuantityWrites.added(limits, number, (), room).number == landed
    if limits.kind == "whole":
        assert landed == capacity
        assert QuantityJudging.put(standing, room + 1)
    else:
        assert landed == capacity
        assert QuantityJudging.put(standing, room + more_than_allowed(limits, number))


@given(st.data(), held_places(), held_places())
def test_as_much_as_fits_is_the_largest_amount_that_fits_at_every_arc(data, source, target):
    first, second = QuantityLevels.standing(*source), QuantityLevels.standing(*target)
    if first.limits.kind != second.limits.kind:
        second = first
    kind = first.limits.kind
    most = data.draw(st.none() | amounts(kind).filter(lambda n: n > 0))
    places = (NamedAmountAt(standing=first, takes=True), NamedAmountAt(standing=second, puts=True))
    fits = NamedAmounts.as_much_as_fits(places, most=most)
    assert fits is not None
    judged = [QuantityJudging.take(first, fits), QuantityJudging.put(second, fits)]
    if QuantityComparing.too_small(first.number, -fits) or QuantityComparing.too_small(second.number, fits):
        # What one place has to give is too small to change the number of the other: nothing fits there.
        told = [reason.had for held_back in judged for reason in held_back]
        assert told and set(told) <= {first.number, second.number}
        return
    assert judged == [(), ()]
    more = fits + 1 if kind == "whole" else fits + max(
        more_than_allowed(limits, number, *(hold.take + hold.coming for hold in holds))
        for limits, number, holds in (source, target)
    )
    assert fits == most or QuantityJudging.take(first, more) or QuantityJudging.put(second, more)
    assert NamedAmounts.as_much_as_fits(places, least=fits, most=max(most, fits) if most else None) == fits
    assert NamedAmounts.as_much_as_fits(places, least=more) in (None, NamedAmounts.as_much_as_fits(places))


@given(st.data(), places() | places(wide=True))
def test_whatever_is_judged_to_fit_ends_within_the_limits_and_near_the_exact_number(data, place):
    """A story of up to 18 acts at one place. ``exact`` is the number no rounding would touch,
    and ``steps`` the most sums whose rounding, and whose landing at a limit, may have moved
    the kept one from it. ``lowest`` is the
    minimum, or a number a step below it that a set took from what was present: while a
    firing is out what is present may show a step past a limit, and a set to no less than
    is present is not refused."""
    limits, number = place
    kind = limits.kind
    far = min(max(abs(number), abs(limits.minimum), abs(limits.capacity or 0), 10**6), QuantityKinds.highest(kind))
    holds: list[tuple[QuantityHold, Any]] = []
    lowest = limits.minimum
    exact, steps, scale = Fraction(number), 0, [number, limits.minimum, limits.capacity or 0]

    def close(kept: Any) -> None:
        assert lowest <= kept <= QuantityLevels.top(limits)
        if kind == "whole":
            assert kept == exact
            return
        allowed = Fraction(1e-9) * Fraction(max(map(abs, scale)))
        assert abs(Fraction(kept) - exact) <= steps * (Fraction(step_at(*scale)) + allowed)

    def part_of(figure: Any) -> Any:
        """None, a quarter to all, or now and then any amount, which may well not fit."""
        quarters = data.draw(st.integers(0, 6))
        if quarters > 4:
            return data.draw(amounts(kind, far))
        part = figure * quarters // 4 if kind == "whole" else figure * (quarters / 4)
        return part or None

    for _ in range(data.draw(st.integers(1, 18))):
        held = [hold for hold, _ in holds]
        standing = QuantityLevels.standing(limits, number, held)
        act = data.draw(st.sampled_from(["launch", "launch", "land", "land", "fail", "add", "remove", "set"]))
        if act == "launch":
            take = part_of(QuantityLevels.available(standing))
            left = QuantityLevels.as_own_arcs_leave(standing, take=take)
            put = part_of(min(QuantityLevels.room(left), far))
            read = part_of(QuantityLevels.level(left).available) if data.draw(st.integers(0, 3)) == 3 else None
            fits = (
                (take is None or not QuantityJudging.take(standing, take, read))
                and (put is None or not QuantityJudging.put(standing, put, take))
                and (read is None or not QuantityJudging.read(standing, read))
            )
            if fits:
                holds.append((QuantityHolds.of_firing(kind, take, put, read), put))
                scale += [take or 0, put or 0]
        elif act in ("land", "fail") and holds:
            hold, put = holds.pop(data.draw(st.integers(0, len(holds) - 1)))
            steps += 3 + len(holds)
            if act == "land":
                number = QuantityNumbers.landed(limits, number, hold, put)
                exact += Fraction(put or 0) - (0 if hold.before_set else Fraction(hold.take))
            else:
                kept, number = number, QuantityNumbers.failed(limits, number, hold)
                exact += Fraction(hold.take) if hold.before_set else 0
                assert hold.before_set or number == kept
        elif act in ("add", "remove"):
            bound = QuantityLevels.room(standing) if act == "add" else QuantityLevels.available(standing)
            amount = part_of(min(bound, far)) or 1 + QuantityKinds.zero(kind)
            write = (QuantityWrites.added if act == "add" else QuantityWrites.removed)(limits, number, held, amount)
            assert (write.number is None) == bool(write.refused)
            if write.number is not None:
                number, steps = write.number, steps + 3 + len(holds)
                exact += Fraction(amount if act == "add" else -amount)
                scale.append(amount)
        elif act == "set":
            above = part_of(min(QuantityLevels.above(standing, limits.minimum), far)) or QuantityKinds.zero(kind)
            value = data.draw(st.sampled_from([standing.amount, QuantityKinds.within(kind, limits.minimum + above)]))
            write = QuantityWrites.set_to(limits, number, held, value)
            assert (write.number is None) == bool(write.refused)
            if write.number is not None:
                number = write.number
                exact = Fraction(number)
                assert number == value or kind == "real" and number in (limits.minimum, limits.capacity)
                lowest = min(limits.minimum, number)
                assert limits.minimum - lowest <= (len(held) + 3) * step_at(*scale)
                scale.append(value)
                holds = list(zip(QuantityHolds.as_a_set_leaves(held), [put for _, put in holds]))
                assert QuantityLevels.standing(limits, number, [hold for hold, _ in holds]).amount == number
        close(number)


@given(st.data(), held_places())
def test_a_set_is_refused_for_exactly_the_reasons_a_plain_reckoning_gives(data, held):
    limits, number, holds = held
    kind = limits.kind
    value = data.draw(numbers(kind))
    present = QuantityLevels.standing(limits, number, holds).amount
    whole = value
    for amount in (QuantityHolds.total(kind, [hold.take for hold in holds]),
                   QuantityHolds.total(kind, [hold.coming for hold in holds])):
        whole = whole + amount if kind == "whole" else rounded(Fraction(whole) + Fraction(amount))
    expected = [
        reason for reason, holds_true in (
            ("place_full", limits.capacity is not None and whole > limits.capacity),
            ("below_minimum", value < min(present, limits.minimum)),
            ("amount_being_read", any(hold.read is not None for hold in holds)),
        ) if holds_true
    ]
    write = QuantityWrites.set_to(limits, number, holds, value)
    assert [refusal.reason for refusal in write.refused] == expected
    assert write.number == (None if expected else value)


@given(held_places())
def test_a_save_writes_what_every_firing_failing_would_leave(held):
    limits, number, holds = held
    saved = QuantityNumbers.saved(limits, number, holds)
    left = number
    for hold in holds:
        left = QuantityNumbers.failed(limits, left, hold)
    if limits.kind == "whole":
        assert saved == left
    else:
        assert abs(saved - left) <= 2 * len(holds) * step_at(saved, left, number)
    if not any(hold.before_set for hold in holds):
        assert saved == number


@example((QuantityLimits(kind="real", capacity=1000.0), 1000.0), 0.0001)
@example((QuantityLimits(kind="real", capacity=0.5), 0.3), 1 / 3)
@given(places().filter(lambda place: place[0].capacity is not None and place[1] > place[0].minimum), st.floats(0.0001, 1))
def test_as_much_as_fits_beside_a_fixed_take_fits_and_fills_the_place(place, part):
    limits, number = place
    capacity: Any = limits.capacity
    there = QuantityLevels.standing(limits, number)
    available: Any = QuantityLevels.available(there)
    take = max(int(available * part), 1) if limits.kind == "whole" else available * part
    if QuantityJudging.take(there, take):
        return
    fits = NamedAmounts.as_much_as_fits((NamedAmountAt(standing=there, puts=True, fixed_take=take),))
    assert fits is not None
    judged = QuantityJudging.put(there, fits, take)
    if judged:  # the room left is too small to change the number
        assert limits.kind == "real" and judged[0].had == number
        return
    landed = QuantityNumbers.landed(limits, number, QuantityHolds.of_firing(limits.kind, take, fits), fits)
    apart = abs(Fraction(capacity) - Fraction(landed))
    assert apart <= (0 if limits.kind == "whole" else 8 * Fraction(math.ulp(max(abs(capacity), abs(number), fits, take))))
