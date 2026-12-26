"""Any story of reservations, landings, failures and writes at a quantitative place, against a
plain reckoning in exact fractions: what may start starts and nothing else, the number is what
landed work and writes come to, and at rest it never passes a limit."""

import asyncio
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Optional

import pytest
from hypothesis import given, strategies as st

from petritype import (
    Arcs, BelowMinimumError, NestedNets, NetOperations, PlaceFullError, QuantitativePlace, Transition, TransitionStatuses,
)

pytestmark = pytest.mark.property

# Transition by transition, what it takes and what it puts, 0 for no such arc.
MOVES = st.lists(st.tuples(st.integers(0, 9), st.integers(0, 9)).filter(any), min_size=1, max_size=3)
ACTS = st.lists(
    st.tuples(st.sampled_from(["reserve", "reserve", "land", "cancel", "fail", "add", "remove", "set"]), st.integers(0, 20)),
    max_size=16,
)


@dataclass
class Plain:
    """The place as a reckoning keeps it: what is present, and what each firing under way took
    and what it puts, by its id."""

    present: int
    minimum: int
    capacity: Optional[int]
    under_way: dict[int, tuple[int, int, int]] = field(default_factory=dict)

    def kept(self) -> int:
        return self.present + sum(take + max(put - take, 0) for take, put, _at in self.under_way.values())

    def fits(self, take: int, put: int) -> bool:
        if take and self.present - take < self.minimum:
            return False
        return not put or self.capacity is None or self.kept() - take + put <= self.capacity


@given(st.sampled_from(["whole", "real"]), st.integers(-20, 5), st.none() | st.integers(9, 30), st.integers(-25, 20), MOVES, ACTS)
def test_any_story_is_that_of_a_plain_reckoning(kind, minimum, span, start, moves, acts):
    asyncio.run(story(kind, minimum, span, start, moves, acts))


async def story(kind: Any, minimum: int, span: Optional[int], start: int, moves: list, acts: list) -> None:
    def number(units: int) -> Any:
        return units if kind == "whole" else units / 8  # exact in a float

    capacity = None if span is None else minimum + span
    plain = Plain(start if capacity is None else min(start, capacity), minimum, capacity)
    fails: set[int] = set()

    def pump(firing: Any) -> None:
        if firing.id in fails:
            raise RuntimeError("the pump is blocked")

    net = NetOperations.build([
        QuantitativePlace("Vat", kind, number(plain.present), minimum=number(minimum),
                          capacity=None if capacity is None else number(capacity)),
        *(Transition(
            f"T{at}", pump, inline=True, waits_for_launch=True, auto_concurrency=4,
            inputs=[Arcs.take("take", "Vat", amount=number(take))] if take else [],
            outputs=[Arcs.output("put", "Vat", amount=number(put))] if put else [],
        ) for at, (take, put) in enumerate(moves)),
    ], exposed=True)
    writes = {"add": NestedNets.add_amount, "remove": NestedNets.remove_amount, "set": NestedNets.set_amount}
    for act, which in acts:
        if act == "reserve":
            at = which % len(moves)
            take, put = moves[at]
            running = sum(1 for each in plain.under_way.values() if each[2] == at)
            if plain.fits(take, put) and running < 4:
                firing = await NetOperations.fire(net, f"T{at}")
                plain.present -= take
                plain.under_way[firing.id] = take, put, at
            else:
                assert not TransitionStatuses.of(net, f"T{at}").enabling.enabled
        elif act in ("land", "cancel", "fail"):
            if not plain.under_way:
                continue
            firing_id = sorted(plain.under_way)[which % len(plain.under_way)]
            take, put, _at = plain.under_way.pop(firing_id)
            if act == "cancel":
                await NetOperations.cancel(net, firing=firing_id)
                plain.present += take
            else:
                if act == "fail":
                    fails.add(firing_id)
                await NetOperations.launch(net, firing=firing_id)
                plain.present += put if act == "land" else take
        else:
            value = which + 1 if act != "set" else which - 5
            before, held = plain.present, plain.kept() - plain.present
            after = {"add": before + value, "remove": before - value, "set": value}[act]
            full = act != "remove" and capacity is not None and after + held > capacity
            low = after < minimum and after < before
            if full or low:
                with pytest.raises((PlaceFullError, BelowMinimumError)) as met:
                    writes[act](net, "Vat", number(value))
                assert isinstance(met.value, PlaceFullError if full else BelowMinimumError)
            else:
                writes[act](net, "Vat", number(value))
                plain.present = after
        level = NestedNets.level(net, "Vat")
        out = sum(take for take, _put, _at in plain.under_way.values())
        coming = sum(max(put - take, 0) for take, put, _at in plain.under_way.values())
        assert (level.amount, level.out) == (number(plain.present), number(out))
        assert level.coming == (0 if capacity is None else number(coming))
        assert net.export_marking() == {"Vat": number(plain.present + out)}
        for at, (take, put) in enumerate(moves):
            degree, room = 0, 4 - sum(1 for each in plain.under_way.values() if each[2] == at)
            ahead = Plain(plain.present, minimum, capacity, dict(plain.under_way))
            while degree < room and ahead.fits(take, put):
                ahead.under_way[-1 - degree] = take, put, at
                ahead.present -= take
                degree += 1
            assert TransitionStatuses.of(net, f"T{at}").enabling.enabling_degree == degree


REALS = st.floats(0.01, 1.0)


@given(REALS, REALS, st.integers(1, 12), st.none() | st.floats(1e-9, 1e-3), st.randoms(use_true_random=False))
def test_a_real_at_rest_never_passes_a_limit_and_is_what_exact_sums_give_but_for_rounding(take, put, times, tolerance, random):
    asyncio.run(at_rest(take, put, times, tolerance, random))


async def at_rest(take: float, put: float, times: int, tolerance: Optional[float], random: Any) -> None:
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 2.0, minimum=0.1, capacity=2.3, tolerance=tolerance),
        *(Transition(name, lambda: None, inline=True, waits_for_launch=True, auto_concurrency=times, **arcs) for name, arcs in (
            ("Drain", {"inputs": [Arcs.take("take", "Vat", amount=take)]}),
            ("Fill", {"outputs": [Arcs.output("put", "Vat", amount=put)]}),
        )),
    ])
    exact, waiting = Fraction(2.0), []
    for _ in range(times):
        for name in ("Drain", "Fill"):
            if TransitionStatuses.of(net, name).enabling.enabled:
                waiting.append((await NetOperations.fire(net, name)).id)
                exact += Fraction(put) if name == "Fill" else -Fraction(take)
    random.shuffle(waiting)
    for firing in waiting:
        await NetOperations.launch(net, firing=firing)
    level = NestedNets.level(net, "Vat")
    assert (level.out, level.coming) == (0.0, 0.0)
    assert 0.1 <= level.amount <= 2.3
    assert abs(Fraction(level.amount) - exact) <= (Fraction(tolerance or 0) + Fraction(1e-12)) * (len(waiting) + 1)
