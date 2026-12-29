"""A binding function that picks at random among its candidates, held to a plain
reckoning of the limits (``binding_function_rules`` 3, 8, 11, 13, 17, 19, 26).

``T`` takes all from ``A`` along ``a``, at least ``least`` and perhaps at most ``most``,
either of which may be a net parameter, which its binding function decides, alone or cut to
the arc's limits; optionally one token along ``x``, which the engine picks, from
``A`` itself or from ``X``, through a filter; and optionally all from ``D`` along
``d``, left to the default. It passes ``a`` and ``d`` on into ``C``, which has a
capacity, and puts a new token there for ``x``. ``A`` and ``D`` may keep a minimum.
The function picks a subset of its candidates, in an order of its own, or says
nothing can move, by a seed and what it is handed alone, so the reckoning asks it
the same.

The reckoning tries the engine's choices for ``x`` oldest first; for each, it hands
the function the tokens of ``A`` its filter accepts that ``x`` did not take, with
the level of ``A`` as ``x`` leaves it, where they are ``least`` or more, and judges
the answer: below ``least`` is no binding, above ``most`` it is held back, or, cut to
limits, its first tokens up to ``most`` are taken; a take that would leave ``A`` below its
minimum or a firing with no room in ``C`` is held back, never cut; then ``d`` takes
the oldest tokens that fit beside the answer. The first choice that passes is the binding. The engine and the
reckoning must agree, firing after firing, on whether ``T`` is enabled, on what
holds it back, and on every place's tokens."""

import asyncio
import random
from typing import Any, Optional

import pytest
from hypothesis import given
from hypothesis import strategies as st

from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, HeldBack, Level, NetOperations, Parameter, PassOn, Place, Results, Transition,
    TransitionStatuses,
)

pytestmark = pytest.mark.property

INFINITE = 10**9


def pick(seed: int, candidates: list[int], level: Level) -> Optional[list[int]]:
    """A random subset of ``candidates``, in a random order, or ``None``: by ``seed``
    and what the function is handed alone."""
    chooser = random.Random(f"{seed}:{candidates}:{tuple(level.model_dump().values())}")
    if chooser.random() < 0.15:
        return None
    chosen = [token for token in candidates if chooser.random() < 0.6]
    chooser.shuffle(chosen)
    return chosen


def even(token: int) -> bool:
    return token % 2 == 0


def small(token: int) -> bool:
    return token % 3 != 0


@st.composite
def shapes(draw: Any) -> dict[str, Any]:
    x = draw(st.sampled_from([None, "A", "X"]))
    return {
        "a": list(range(10, 10 + draw(st.integers(0, 6)))),
        "x": x,
        "xs": list(range(30, 30 + draw(st.integers(0, 3)))) if x == "X" else [],
        "d": draw(st.booleans()),
        "ds": list(range(50, 50 + draw(st.integers(0, 4)))),
        "c": list(range(70, 70 + draw(st.integers(0, 3)))),
        "capacity": draw(st.integers(3, 8)),
        "a_minimum": draw(st.integers(0, 2)),
        "d_minimum": draw(st.integers(0, 1)),
        "least": (least := draw(st.integers(0, 2))),
        "most": draw(st.sampled_from([None, None, max(least, 1), max(least, 1) + 1, max(least, 1) + 2])),
        "d_most": draw(st.sampled_from([None, 1, 2])),
        "cut": draw(st.booleans()),
        "parameters": draw(st.booleans()),
        "filtered": draw(st.booleans()),
        "seed": draw(st.integers(0, 10**6)),
    }


def build(shape: dict[str, Any]):
    seed = shape["seed"]

    def chooses(a: Candidates[int]) -> Optional[dict[str, list[int]]]:
        assert (a.at_least, a.at_most) == (shape["least"], shape["most"])
        chosen = pick(seed, list(a), a.level)
        if chosen is None:
            return None
        handed = list(a)
        return {"a": [a[handed.index(token)] for token in chosen]}

    def function(a: list[int], x: Any = None, d: list[Any] = ()) -> Results:  # type: ignore[assignment]
        results: dict[str, Any] = {"from_a": [PassOn(token) for token in a]}
        if x is not None:
            results["for_x"] = 100 + x
        if isinstance(d, list):
            results["from_d"] = [PassOn(token) for token in d]
        return Results(**results)

    limits = {name: shape[name] for name in ("least", "most") if shape[name] is not None}
    declared = {name: Parameter(name) for name in limits} if shape["parameters"] else limits
    inputs = [Arcs.take("a", "A", list_of="all", at_least=declared["least"], at_most=declared.get("most"),
                        filter=Filters.function(even) if shape["filtered"] else None)]
    outputs = []
    if shape["x"] is not None:
        inputs.append(Arcs.take("x", shape["x"], filter=Filters.function(small)))
        outputs.append(Arcs.output("for_x", "C"))
    outputs.append(Arcs.output("from_a", "C", passes_on="a"))
    if shape["d"]:
        inputs.append(Arcs.take("d", "D", list_of="all", at_most=shape["d_most"]))
        outputs.append(Arcs.output("from_d", "C", passes_on="d"))
    return NetOperations.build([
        Place("A", int, shape["a"], minimum=shape["a_minimum"]), Place("X", int, shape["xs"]),
        Place("D", int, shape["ds"], minimum=shape["d_minimum"]), Place("C", int, shape["c"], capacity=shape["capacity"]),
        Transition("T", function, inline=True, inputs=inputs, outputs=outputs, binding_function=(
            BindingFunctions.cut_to_limits(chooses) if shape["cut"] else BindingFunctions.function(chooses)
        )),
    ], params=limits if shape["parameters"] else {}, exposed=True)


def reckoned(shape: dict[str, Any], marking: dict[str, list[int]]) -> tuple[Optional[dict[str, Any]], Optional[HeldBack]]:
    """The binding the rules give ``T`` at ``marking``, by arc, and, where there is
    none, what holds it back by a place's limit, if anything."""
    a_place, c_place = marking["A"], marking["C"]
    x_on = shape["x"]
    choices: list[Optional[int]] = [None]
    if x_on is not None:
        choices = [token for token in marking[x_on] if small(token)]
    room = shape["capacity"] - len(c_place)
    first_output = "for_x" if x_on is not None else "from_a"
    held: Optional[HeldBack] = None
    unlimited_seen = False
    for x in choices:
        left = [token for token in a_place if token != x] if x_on == "A" else list(a_place)
        candidates = [token for token in left if not shape["filtered"] or even(token)]
        amount = len(left)
        level = Level(amount=amount, out=0, coming=0, minimum=shape["a_minimum"], capacity=None,
                      available=max(amount - shape["a_minimum"], 0), room=None)
        if len(candidates) < shape["least"]:
            continue  # no answer could be enough: it is not asked
        answer = pick(shape["seed"], candidates, level)
        if answer is None or len(answer) < shape["least"]:
            continue
        most = shape["most"]
        if most is not None and shape["cut"]:
            answer = answer[:most]
        took_a = len(answer) + (1 if x_on == "A" else 0)
        fixed = len(answer) + (1 if x_on is not None else 0)
        why: Optional[HeldBack] = None
        if most is not None and len(answer) > most:
            why = HeldBack(limit="at_most", arc="a", place="A", asked=len(answer), had=most)
        elif took_a and len(a_place) - took_a < shape["a_minimum"]:
            why = HeldBack(
                limit="minimum", arc="a" if answer else "x", place="A", asked=took_a,
                had=max(len(a_place) - shape["a_minimum"], 0),
            )
        elif fixed > room:
            why = HeldBack(limit="room", arc=first_output, place="C", asked=fixed, had=room)
        if why is not None:
            if not unlimited_seen:
                held, unlimited_seen = why, True
            continue
        unlimited_seen = True
        binding: dict[str, Any] = {"a": sorted(answer, key=a_place.index)}
        if x is not None:
            binding["x"] = x
        if shape["d"]:
            bound = min(max(len(marking["D"]) - shape["d_minimum"], 0), room - fixed)
            binding["d"] = marking["D"][:bound if shape["d_most"] is None else min(bound, shape["d_most"])]
        return binding, None
    return None, held


@given(shape=shapes())
def test_a_binding_function_picking_at_random_meets_the_reckoning(shape: dict[str, Any]) -> None:
    net = build(shape)

    def marking() -> dict[str, list[int]]:
        return {place.name: list(place.tokens) for place in net.places}

    for _firing in range(6):
        before = marking()
        binding, held = reckoned(shape, before)
        told = TransitionStatuses.of_net(net)["T"]
        assert told.enabling.enabled == (binding is not None), (shape, before)
        assert not told.binding_failed
        if binding is None:
            assert told.held_back == held, (shape, before)
            return
        asyncio.run(NetOperations.fire(net, "T"))
        after = marking()
        moved = len(before["A"]) - len(after["A"]) - (1 if shape["x"] == "A" else 0)
        assert shape["least"] <= moved <= (INFINITE if shape["most"] is None else shape["most"])
        x = binding.get("x")
        for_x = [100 + x] if x is not None else []
        assert after["C"] == before["C"] + for_x + binding["a"] + binding.get("d", []), (shape, before)
        assert after["A"] == [token for token in before["A"] if token not in binding["a"] and token != (
            x if shape["x"] == "A" else None
        )]
        assert after["X"] == [token for token in before["X"] if token != x]
        assert after["D"] == [token for token in before["D"] if token not in binding.get("d", [])]
