"""Any story of firings whose amounts a binding function gives, a designer's, one cut to the arcs' limits or
"as much as fits", between two quantitative places, against
a plain reckoning: what may start starts and nothing else, what holds a transition back is told, no
firing ever moves an amount outside a limit of its arcs, and the number at rest never passes a place's."""

import asyncio
from dataclasses import dataclass, field
from typing import Any, Optional

import pytest
from hypothesis import given, strategies as st

from petritype import (
    AmountArc, Arcs, BindingFunctions, Launched, NestedNets, NetOperations, QuantitativePlace, Reserved, Transition,
    TransitionStatuses,
)
from petritype.core.net_components import NetParams

pytestmark = pytest.mark.property

LIMITS = st.tuples(st.integers(0, 4), st.none() | st.integers(4, 9))
# Transition by transition, the limits of the arc that takes the amount from Vat, of the one that puts it
# into Tank, and of one that puts another amount back into Vat, None for no such arc; what it reads in
# Vat, 0 for no such arc; and who gives the amounts.
MOVES = st.lists(st.tuples(LIMITS, LIMITS, st.none() | LIMITS, st.integers(0, 6), st.sampled_from(["designer", "cut", "fits"])), min_size=1, max_size=3)
ACTS = st.lists(st.tuples(st.sampled_from(["fire", "fire", "fire", "land", "land", "fail", "want", "back"]), st.integers(0, 12)), min_size=6, max_size=18)


@dataclass
class Plain:
    """The two places as a reckoning keeps them, and each firing under way by its id: what it took from
    ``Vat``, put into ``Tank`` and back, and read, and which transition it is of."""

    vat: int
    tank: int
    minimum: int
    capacities: tuple[Optional[int], Optional[int]]
    under_way: dict[int, tuple[int, int, int, int]] = field(default_factory=dict)

    def room(self) -> tuple[Optional[int], Optional[int]]:
        """The room in each place, None for no capacity."""
        firings = self.under_way.values()
        in_vat = self.vat + sum(take + max(back - take, 0) for take, back, _read, _at in firings)
        in_tank = self.tank + sum(take for take, _back, _read, _at in firings)
        return tuple(None if capacity is None else max(capacity - held, 0)
                     for capacity, held in zip(self.capacities, (in_vat, in_tank)))  # type: ignore[return-value]

    def available(self, read: int) -> int:
        """What may be taken from ``Vat``, ``read`` being the taker's own read there."""
        return max(self.vat - max(self.minimum, read or -99, self.reading()), 0)

    def reading(self) -> int:
        """The most a firing under way reads, less than any minimum where none does."""
        return max((read for _take, _back, read, _at in self.under_way.values() if read), default=-99)

    def judged(self, move: tuple, want: int, back: int) -> tuple[Optional[tuple[int, int]], Optional[str]]:
        """What a firing of ``move`` started now would move, ``want`` and ``back`` being asked, or None;
        and the limit that holds it back, or None."""
        takes, puts, backs, read, gives = move
        most = min(99 if limit is None else limit for limit in (takes[1], puts[1]))
        if gives == "cut":
            want, back = min(want, most), back if backs is None or backs[1] is None else min(back, backs[1])
        if gives == "fits":
            tank = self.room()[1]
            want, least = min(self.available(read), most, 99 if tank is None else tank), max(takes[0], puts[0])
            if want < least:  # what the least lacks holds it back
                return None, self.judged((takes, puts, backs, read, "designer"), least, back)[1]
        arcs = [(want, *takes), (want, *puts), *([] if backs is None else [(back, *backs)])]
        back = 0 if backs is None else back
        if (read and self.vat < read) or any(amount < least for amount, least, _most in arcs) or not want + back:
            return None, None
        if any(most is not None and amount > most for amount, _least, most in arcs):
            return None, "at_most"
        if want > max(self.vat - self.minimum, 0):
            return None, "minimum"
        if read and want > max(self.vat - read, 0):
            return None, None
        if want > self.available(read):
            return None, "read"
        vat, tank = self.room()
        if (tank is not None and want > tank) or (vat is not None and back - want > vat):
            return None, "room"
        return (want, back), None


@given(
    st.sampled_from(["whole", "real"]), st.integers(-3, 3), st.integers(0, 20), st.none() | st.integers(12, 24),
    st.none() | st.integers(9, 24), MOVES, ACTS,
)
def test_any_story_is_that_of_a_plain_reckoning(kind, minimum, start, vat, tank, moves, acts):
    asyncio.run(story(kind, minimum, start, (vat, tank), moves, acts))


async def story(kind: Any, minimum: int, start: int, capacities: tuple, moves: list, acts: list) -> None:
    def number(units: Any) -> Any:
        return units if units is None or kind == "whole" else units / 8  # exact in a float

    start = start if capacities[0] is None else min(start, capacities[0])
    if capacities[0] is not None:  # a read above the capacity is refused as the net is built
        moves = [move for move in moves if move[3] <= capacities[0]]
    # The limits of the arcs that share the amount cannot all be met: refused as the net is built.
    moves = [move for move in moves if max(move[0][0], move[1][0]) <= min(move[0][1] or 99, move[1][1] or 99)]
    if capacities[0] is not None:  # and so is a most above what the place could ever hold
        moves = [move for move in moves if max(move[0][1] or 0, (move[2] or (0, 0))[1] or 0) <= capacities[0] - minimum]
    # "As much as fits" gives one amount alone.
    moves = [(takes, puts, None if gives == "fits" else backs, read, gives) for takes, puts, backs, read, gives in moves]
    plain = Plain(start, 0, minimum, capacities)
    fails: set[int] = set()
    kinds: Any = AmountArc[float] if kind == "real" else AmountArc

    def pump(firing: Any) -> None:
        if firing.id in fails:
            raise RuntimeError("the pump is blocked")

    def function(at: int, backs: Any, gives: str) -> Any:
        if gives == "fits":
            return BindingFunctions.as_much_as_fits("x")

        def both(vat: Any, want: Any, returns: Any) -> dict:
            return {"x": want, "y": returns}

        def one(vat: Any, want: Any) -> dict:
            return {"x": want}

        asked = one if backs is None else both
        asked.__name__ = f"gives_{at}"
        asked.__annotations__ = {"vat": kinds, "want": Any, "returns": Any}
        return (BindingFunctions.cut_to_limits if gives == "cut" else BindingFunctions.function)(asked)

    def limits(pair: tuple) -> dict:
        return {"at_least": number(pair[0]), "at_most": number(pair[1])}

    net = NetOperations.build([
        QuantitativePlace("Vat", kind, number(start), minimum=number(minimum), capacity=number(capacities[0])),
        QuantitativePlace("Tank", kind, capacity=number(capacities[1])),
        *(Transition(
            f"T{at}", pump, inline=True, waits_for_launch=True, auto_concurrency=3, binding_function=function(at, backs, gives),
            inputs=[Arcs.take("vat", "Vat", amount="x", **limits(takes)),
                    *([Arcs.read("read", "Vat", amount=number(read))] if read else [])],
            outputs=[Arcs.output("tank", "Tank", amount="x", **limits(puts)),
                     *([] if backs is None else [Arcs.output("back", "Vat", amount="y", **limits(backs))])],
        ) for at, (takes, puts, backs, read, gives) in enumerate(moves)),
    ], params={"want": number(1), "returns": number(0)}, record_events=True)
    want, back = 1, 0
    for act, which in acts:
        if act in ("want", "back"):
            NetParams.set(net, "want" if act == "want" else "returns", number(which))
            want, back = (which, back) if act == "want" else (want, which)
        elif act == "fire":
            if not moves:
                continue
            at = which % len(moves)
            found, _limit = plain.judged(moves[at], want, back)
            if found is None or sum(1 for each in plain.under_way.values() if each[3] == at) == 3:
                assert not TransitionStatuses.of(net, f"T{at}").enabling.enabled
                continue
            firing = await NetOperations.fire(net, f"T{at}")
            plain.under_way[firing.id] = (*found, moves[at][3], at)
            plain.vat -= found[0]
        elif plain.under_way:
            firing_id = sorted(plain.under_way)[which % len(plain.under_way)]
            took, put_back, _read, _at = plain.under_way.pop(firing_id)
            if act == "fail":
                fails.add(firing_id)
            launched = await NetOperations.launch(net, firing=firing_id)
            assert launched.outcome is not None and launched.outcome.landed == (act == "land")
            plain.vat += took if act == "fail" else put_back
            plain.tank += took if act == "land" else 0
        level, tank = NestedNets.level(net, "Vat"), NestedNets.level(net, "Tank")
        firings = plain.under_way.values()
        assert (level.amount, level.out) == (number(plain.vat), number(sum(each[0] for each in firings)))
        assert (tank.amount, tank.out) == (number(plain.tank), 0)
        for number_at_rest, capacity in ((plain.vat + sum(each[0] for each in firings), capacities[0]), (plain.tank, capacities[1])):
            assert capacity is None or number_at_rest <= capacity
        assert plain.vat >= min(minimum, start)
        for at, move in enumerate(moves):
            running = sum(1 for each in firings if each[3] == at)
            ahead = Plain(plain.vat, plain.tank, minimum, capacities, dict(plain.under_way))
            degree, (found, limit) = 0, ahead.judged(move, want, back)
            first = limit if running < 3 else None
            while found is not None and running + degree < 3:
                ahead.under_way[1000 + degree] = (*found, move[3], at)
                ahead.vat -= found[0]
                degree += 1
                found, limit = ahead.judged(move, want, back)
            status = TransitionStatuses.of(net, f"T{at}")
            assert status.enabling.enabling_degree == degree and status.enabling.enabled == bool(degree)
            assert (None if status.held_back is None else status.held_back.limit) == first
    for event in net.drain_events():
        if isinstance(event, (Reserved, Launched)):
            [transition] = [each for each in net.transitions if each.name == event.transition]
            arcs = {arc.name: arc for arc in (*transition.inputs, *transition.outputs)}
            for moved in event.amounts:
                arc = arcs[moved.arc]
                if arc.amount in ("x", "y"):
                    assert arc.at_least <= moved.amount and (arc.at_most is None or moved.amount <= arc.at_most)
