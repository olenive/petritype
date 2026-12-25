"""The level the arithmetic hands is not checked as it is made, so this holds it to the check
a hand-made level meets (``Level``): whatever fitted at a place, over the whole range of its
kind, its figures agree; and what is available and the room, left out, are worked out as
the arithmetic does."""

from typing import Any

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from petritype.core.binding_functions import Level
from petritype.core.quantities import (
    QuantityHold, QuantityHolds, QuantityJudging, QuantityKinds, QuantityLevels, QuantityLimits, QuantityNumbers,
    QuantityStanding, QuantityWrites,
)

pytestmark = pytest.mark.property


def assert_accepted(standing: QuantityStanding) -> None:
    level = QuantityLevels.level(standing)
    made = Level[float] if standing.limits.kind == "real" else Level
    figures = level.model_dump()
    assert made(**figures) == level
    worked_out = made(**{name: figure for name, figure in figures.items() if name not in ("available", "room")})
    assert repr(worked_out.available) == repr(level.available)
    if QuantityKinds.highest("whole") not in (level.out, level.coming):  # the end of the range stands for more
        assert repr(worked_out) == repr(level)


def numbers(kind: Any) -> st.SearchStrategy[Any]:
    """Numbers of ``kind``: near 0, in tenths for a real, or anywhere in its range."""
    lowest, highest = QuantityKinds.lowest(kind), QuantityKinds.highest(kind)
    if kind == "whole":
        return st.integers(-30, 30) | st.integers(lowest, highest) | st.sampled_from([lowest, highest])
    tenths = st.integers(-30, 30).map(lambda n: n / 10)
    return (tenths | st.floats(lowest, highest) | st.sampled_from([lowest, highest])).map(lambda n: n + 0.0)


@example(None, "whole")
@given(st.data(), st.sampled_from(["whole", "real"]))
def test_the_level_of_a_place_whose_firings_fitted_is_one_a_level_accepts(data: Any, kind: Any):
    """Up to 12 acts at one place: firings launched, landed and failed, and sets. The level
    is looked at after each, and as the fixed amounts of a transition that asks leave it."""
    if data is None:  # two takes that come to more than the range holds
        low, high = QuantityKinds.lowest(kind), QuantityKinds.highest(kind)
        holds = [QuantityHolds.of_firing(kind, take=high), QuantityHolds.of_firing(kind, take=5)]
        assert_accepted(QuantityLevels.standing(QuantityLimits(kind=kind, minimum=low, capacity=high), high, holds))
        return
    minimum, number, capacity = sorted(data.draw(numbers(kind)) for _ in range(3))
    limits = QuantityLimits(kind=kind, minimum=minimum, capacity=data.draw(st.sampled_from([capacity, None])))
    firings: list[tuple[QuantityHold, Any]] = []

    def some_of(figure: Any) -> Any:
        quarters = data.draw(st.integers(0, 4))
        return (figure * quarters // 4 if kind == "whole" else figure * (quarters / 4)) or None

    for _ in range(data.draw(st.integers(1, 12))):
        held = [hold for hold, _ in firings]
        standing = QuantityLevels.standing(limits, number, held)
        act = data.draw(st.sampled_from(["launch", "launch", "launch", "land", "fail", "set"]))
        if act == "launch":
            read = some_of(QuantityLevels.available(standing))
            take = some_of(QuantityLevels.available(QuantityLevels.as_own_arcs_leave(standing, read=read)))
            left = QuantityLevels.as_own_arcs_leave(standing, take=take)
            put = some_of(QuantityLevels.room(left))
            if (take is None or not QuantityJudging.take(standing, take, read)) and (
                put is None or not QuantityJudging.put(left, put)
            ):
                assert_accepted(QuantityLevels.as_own_arcs_leave(standing, take, put, read))
                firings.append((QuantityHolds.of_firing(kind, take, put, read), put))
        elif act in ("land", "fail") and firings:
            hold, put = firings.pop(data.draw(st.integers(0, len(firings) - 1)))
            number = (
                QuantityNumbers.landed(limits, number, hold, put) if act == "land"
                else QuantityNumbers.failed(limits, number, hold)
            )
        elif act == "set":
            write = QuantityWrites.set_to(limits, number, held, data.draw(numbers(kind)))
            if write.number is not None:
                number = write.number
                firings = list(zip(QuantityHolds.as_a_set_leaves(held), [put for _, put in firings]))
        assert_accepted(QuantityLevels.standing(limits, number, [hold for hold, _ in firings]))
