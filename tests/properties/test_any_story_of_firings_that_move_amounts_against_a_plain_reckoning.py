"""Any story of reservations, landings, failures and writes at a quantitative place, against a
plain reckoning in exact fractions: what may start starts and nothing else, no take and no write
leaves less than a firing reads, the number is what landed work and writes come to, and at rest it
never passes a limit; also where a transition has no transition function, and where its function
gives the amount it puts, which may be wrong."""

import asyncio
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Optional

import pytest
from hypothesis import given, strategies as st

from petritype import (
    AmountBeingReadError, Arcs, BelowMinimumError, NestedNets, NetOperations, PlaceFullError, QuantitativePlace, Results,
    Transition, TransitionStatuses,
)

pytestmark = pytest.mark.property

# Transition by transition, what it takes, puts and reads, 0 for no such arc, the least of its
# survey and the amount of its inhibitor arc, None for no such arc; then whether it has a transition
# function, none, or one that gives what it puts, at most the number here.
MOVES = st.lists(st.tuples(
    st.integers(0, 9), st.integers(0, 9), st.integers(0, 9), st.none() | st.integers(-9, 9), st.none() | st.integers(1, 20),
    st.sampled_from(["function", "none", "gives"]),
).filter(lambda move: any(move[:5])), min_size=1, max_size=3)
ACTS = st.lists(
    st.tuples(st.sampled_from(["reserve", "reserve", "land", "cancel", "fail", "add", "remove", "set"]), st.integers(0, 20)),
    max_size=16,
)


@dataclass
class Plain:
    """The place as a reckoning keeps it: what is present, and what each firing under way took,
    what it puts and what it reads, by its id."""

    present: int
    minimum: int
    capacity: Optional[int]
    under_way: dict[int, tuple[int, int, int, int]] = field(default_factory=dict)

    def kept(self) -> int:
        return self.present + sum(take + max(put - take, 0) for take, put, _read, _at in self.under_way.values())

    def reading(self) -> int:
        """The most a firing under way reads, 0 for none: no arc reads 0."""
        return max((read for _take, _put, read, _at in self.under_way.values()), default=0)

    def met(self, take: int, read: int, at_least: Optional[int], full: Optional[int]) -> bool:
        """Whether the arcs that take and put nothing are met, and the take leaves the read."""
        if read and self.present - take < read:
            return False
        if at_least is not None and self.present - take - read < at_least:
            return False
        return full is None or self.present < full

    def fits(self, take: int, put: int) -> bool:
        if take and self.present - take < self.minimum:
            return False
        return not put or self.capacity is None or self.kept() - take + put <= self.capacity

    def leaves_what_is_read(self, take: int) -> bool:
        return not take or not self.reading() or self.present - take >= self.reading()


@given(st.sampled_from(["whole", "real"]), st.integers(-20, 5), st.none() | st.integers(9, 30), st.integers(-25, 20), MOVES, ACTS)
def test_any_story_is_that_of_a_plain_reckoning(kind, minimum, span, start, moves, acts):
    asyncio.run(story(kind, minimum, span, start, moves, acts))


# The same of transitions that put an amount with no transition function, or give it, most of which launch and land.
PUTS = st.lists(st.tuples(
    st.integers(0, 3), st.integers(1, 6), st.integers(0, 2), st.none(), st.none(), st.sampled_from(["none", "gives", "gives"]),
), min_size=2, max_size=3)
LAUNCHES = st.lists(st.tuples(
    st.sampled_from(["reserve", "reserve", "reserve", "land", "land", "land", "fail", "remove"]), st.integers(0, 20),
), min_size=6, max_size=20)


@given(st.sampled_from(["whole", "real"]), st.none() | st.integers(9, 30), st.integers(3, 9), PUTS, LAUNCHES)
def test_any_story_of_amounts_that_no_function_or_a_function_gives_is_that_of_a_plain_reckoning(kind, span, start, moves, acts):
    asyncio.run(story(kind, 0, span, start, moves, [("reserve", 0), ("reserve", 1), *acts]))


async def story(kind: Any, minimum: int, span: Optional[int], start: int, moves: list, acts: list) -> None:
    def number(units: int) -> Any:
        return units if kind == "whole" else units / 8  # exact in a float

    capacity = None if span is None else minimum + span
    if capacity is not None:  # what no firing could do is refused as the net is built
        moves = [move for move in moves if move[2] <= capacity and move[0] + move[2] + max(move[3] or 0, 0) <= capacity]
    # One that moves nothing has a function, and one that puts nothing has nothing to give.
    ways = ["function" if (way == "none" and not take + put) or (way == "gives" and not put) else way
            for take, put, *_rest, way in moves]
    moves = [move[:5] for move in moves]
    plain = Plain(start if capacity is None else min(start, capacity), minimum, capacity)
    fails: set[int] = set()
    given: dict[int, int] = {}

    def pump(firing: Any) -> None:
        if firing.id in fails:
            raise RuntimeError("the pump is blocked")

    def gives(firing: Any) -> Results:
        pump(firing)
        return Results(put=number(given[firing.id]))

    net = NetOperations.build([
        QuantitativePlace("Vat", kind, number(plain.present), minimum=number(minimum),
                          capacity=None if capacity is None else number(capacity)),
        *(Transition(
            f"T{at}", {"function": pump, "none": None, "gives": gives}[ways[at]], inline=ways[at] != "none",
            waits_for_launch=True, auto_concurrency=4,
            inputs=[
                *([Arcs.take("take", "Vat", amount=number(take))] if take else []),
                *([Arcs.read("read", "Vat", amount=number(read))] if read else []),
                *([Arcs.read("rest", "Vat", amount="all", at_least=number(at_least))] if at_least is not None else []),
                *([Arcs.inhibit("full", "Vat", amount=number(full))] if full is not None else []),
            ],
            outputs=[] if not put else [
                Arcs.output("put", "Vat", at_most=number(put)) if ways[at] == "gives" else
                Arcs.output("put", "Vat", amount=number(put))
            ],
        ) for at, (take, put, read, at_least, full) in enumerate(moves)),
    ], exposed=True)
    writes = {"add": NestedNets.add_amount, "remove": NestedNets.remove_amount, "set": NestedNets.set_amount}
    for act, which in acts:
        if act == "reserve":
            if not moves:
                continue
            at = which % len(moves)
            take, put, read, at_least, full = moves[at]
            running = sum(1 for each in plain.under_way.values() if each[3] == at)
            if not (plain.met(take, read, at_least, full) and plain.fits(take, put) and running < 4):
                assert not TransitionStatuses.of(net, f"T{at}").enabling.enabled
            elif not plain.leaves_what_is_read(take):
                enabling = TransitionStatuses.of(net, f"T{at}").enabling
                assert enabling.enabled and enabling.waiting_for_free_token and enabling.enabling_degree == 0
                with pytest.raises(AmountBeingReadError) as waits:
                    await NetOperations.fire(net, f"T{at}")
                assert waits.value.firing == min(
                    key for key, each in plain.under_way.items() if each[2] == plain.reading()
                )
            else:
                firing = await NetOperations.fire(net, f"T{at}")
                plain.present -= take
                assert not plain.reading() or plain.present >= plain.reading()
                plain.under_way[firing.id] = take, put, read, at
        elif act in ("land", "cancel", "fail"):
            if not plain.under_way:
                continue
            firing_id = sorted(plain.under_way)[which % len(plain.under_way)]
            take, put, _read, at = plain.under_way.pop(firing_id)
            if act == "cancel":
                await NetOperations.cancel(net, firing=firing_id)
                plain.present += take
            else:
                if act == "fail":
                    fails.add(firing_id)
                lands = act == "land" or ways[at] == "none"
                if ways[at] == "gives":
                    given[firing_id] = which % (put + 3) - 1  # from one too few to one too many
                    lands = lands and 0 <= given[firing_id] <= put
                    put = given[firing_id]
                launched = await NetOperations.launch(net, firing=firing_id)
                assert launched.outcome is not None and launched.outcome.landed == lands
                plain.present += put if lands else take
        else:
            value = which + 1 if act != "set" else which - 5
            before, held = plain.present, plain.kept() - plain.present
            after = {"add": before + value, "remove": before - value, "set": value}[act]
            full = act != "remove" and capacity is not None and after + held > capacity
            low = after < minimum and after < before
            read = bool(plain.reading()) and (act == "set" or (act == "remove" and after < plain.reading()))
            if full or low or read:
                with pytest.raises((PlaceFullError, BelowMinimumError, AmountBeingReadError)) as met:
                    writes[act](net, "Vat", number(value))
                assert [type(each) for each in (met.value, *met.value.also)] == [
                    error for error, holds in ((PlaceFullError, full), (BelowMinimumError, low), (AmountBeingReadError, read))
                    if holds
                ]
            else:
                writes[act](net, "Vat", number(value))
                plain.present = after
        level = NestedNets.level(net, "Vat")
        out = sum(take for take, _put, _read, _at in plain.under_way.values())
        coming = sum(max(put - take, 0) for take, put, _read, _at in plain.under_way.values())
        assert (level.amount, level.out) == (number(plain.present), number(out))
        assert level.reading == (number(plain.reading()) if plain.reading() else None)
        assert level.coming == (0 if capacity is None else number(coming))
        assert net.export_marking() == {"Vat": number(plain.present + out)}
        for at, (take, put, read, at_least, full) in enumerate(moves):
            degree, room = 0, 4 - sum(1 for each in plain.under_way.values() if each[3] == at)
            ahead = Plain(plain.present, minimum, capacity, dict(plain.under_way))
            while degree < room and ahead.met(take, read, at_least, full) and ahead.fits(take, put) \
                    and ahead.leaves_what_is_read(take):
                ahead.under_way[-1 - degree] = take, put, read, at
                ahead.present -= take
                degree += 1
            assert TransitionStatuses.of(net, f"T{at}").enabling.enabling_degree == degree


REALS = st.floats(0.01, 1.0)


@given(REALS, REALS, st.integers(1, 12), st.none() | st.floats(1e-9, 1e-3), st.randoms(use_true_random=False))
def test_a_real_at_rest_never_passes_a_limit_and_is_what_exact_sums_give_but_for_rounding(take, put, times, tolerance, random):
    asyncio.run(at_rest(take, put, times, tolerance, random))


async def at_rest(take: float, put: float, times: int, tolerance: Optional[float], random: Any) -> None:
    net = NetOperations.build([
        QuantitativePlace("Vat", "real", 2.0, minimum=0.1, capacity=2.3, absolute_tolerance=tolerance),
        *(Transition(name, function, waits_for_launch=True, auto_concurrency=times, **arcs) for name, function, arcs in (
            ("Drain", lambda: None, {"inline": True, "inputs": [Arcs.take("take", "Vat", amount=take)]}),
            ("Fill", None, {"outputs": [Arcs.output("put", "Vat", amount=put)]}),
            ("Share", lambda firing: Results(put=shares[firing.id]),
             {"inline": True, "outputs": [Arcs.output("put", "Vat", at_most=put)]}),
        )),
    ])
    exact, waiting, shares = Fraction(2.0), [], {}
    for _ in range(times):
        for name in ("Drain", "Share", "Fill"):
            if TransitionStatuses.of(net, name).enabling.enabled:
                firing = (await NetOperations.fire(net, name)).id
                waiting.append(firing)
                shares[firing] = put * random.random()
                exact += {"Fill": Fraction(put), "Share": Fraction(shares[firing]), "Drain": -Fraction(take)}[name]
    random.shuffle(waiting)
    for firing in waiting:
        assert (await NetOperations.launch(net, firing=firing)).outcome.landed
    level = NestedNets.level(net, "Vat")
    assert (level.out, level.coming) == (0.0, 0.0)
    assert 0.1 <= level.amount <= 2.3
    assert abs(Fraction(level.amount) - exact) <= (Fraction(tolerance or 0) + Fraction(1e-12)) * (len(waiting) + 1)
