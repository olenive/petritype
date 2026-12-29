"""A binding function that picks the tokens of an arc of a number at random among its
candidates, held to a plain reckoning (``binding_function_rules`` 6, 8, 9, 13, 16,
17, 19).

``T`` takes ``k`` tokens from ``A`` along ``p``, which its binding function picks;
optionally one token along ``x``, which the engine picks, from ``A`` itself or from
``X``, through a filter; and optionally all from ``D`` along ``d``, left to the
default. A guard may refuse some of ``p``'s picks. It puts a new token into ``C``,
which has a capacity, for ``x``, then passes ``p`` and ``d`` on there. ``A`` and ``D``
may keep a minimum. The function picks exactly ``k`` of its candidates, in an order
of its own, or says nothing can move, by a seed and what it is handed alone, so the
reckoning asks it the same.

The reckoning tries the engine's choices for ``x`` oldest first; for each, it hands
the function the tokens of ``A`` its filter accepts that ``x`` did not take, with the
level of ``A`` as ``x`` leaves it, unless they are fewer than ``k``; then the guard,
the minimum of ``A`` and the room in ``C`` judge the answer, never cutting it; then
``d`` takes the oldest tokens that fit beside it. The first choice that passes is
the binding. The engine and the reckoning must agree, firing after firing, on
whether ``T`` is enabled, on what holds it back, and on every place's tokens."""

import asyncio
import random
from typing import Any, Optional

import pytest
from hypothesis import given
from hypothesis import strategies as st

from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Guards, HeldBack, Level, NetOperations, PassOn, Place, Results,
    Transition, TransitionStatuses,
)

pytestmark = pytest.mark.property


def pick(seed: int, candidates: list[int], level: Level, k: int) -> Optional[list[int]]:
    """``k`` of ``candidates`` at random, in a random order, or ``None``: by ``seed``
    and what the function is handed alone."""
    chooser = random.Random(f"{seed}:{candidates}:{tuple(level.model_dump().values())}")
    if chooser.random() < 0.15:
        return None
    return chooser.sample(candidates, k)


def even(token: int) -> bool:
    return token % 2 == 0


def small(token: int) -> bool:
    return token % 3 != 0


def lucky(p: list[int]) -> bool:
    return sum(p) % 3 != 0


@st.composite
def shapes(draw: Any) -> dict[str, Any]:
    x = draw(st.sampled_from([None, "A", "X"]))
    return {
        "a": list(range(10, 10 + draw(st.integers(0, 7)))),
        "k": draw(st.integers(1, 3)),
        "x": x,
        "xs": list(range(30, 30 + draw(st.integers(0, 3)))) if x == "X" else [],
        "d": draw(st.booleans()),
        "ds": list(range(50, 50 + draw(st.integers(0, 4)))),
        "c": list(range(70, 70 + draw(st.integers(0, 3)))),
        "capacity": draw(st.integers(4, 9)),
        "a_minimum": draw(st.integers(0, 2)),
        "d_minimum": draw(st.integers(0, 1)),
        "filtered": draw(st.booleans()),
        "guarded": draw(st.booleans()),
        "seed": draw(st.integers(0, 10**6)),
    }


def build(shape: dict[str, Any]):
    seed, k = shape["seed"], shape["k"]

    def chooses(p: Candidates[int]) -> Optional[dict[str, list[int]]]:
        chosen = pick(seed, list(p), p.level, k)
        if chosen is None:
            return None
        handed = list(p)
        return {"p": [p[handed.index(token)] for token in chosen]}

    def function(p: list[int], x: Any = None, d: list[Any] = ()) -> Results:  # type: ignore[assignment]
        results: dict[str, Any] = {"from_p": [PassOn(token) for token in p]}
        if x is not None:
            results["for_x"] = 100 + x
        if isinstance(d, list):
            results["from_d"] = [PassOn(token) for token in d]
        return Results(**results)

    inputs = [Arcs.take("p", "A", list_of=k, filter=Filters.function(even) if shape["filtered"] else None)]
    outputs = []
    if shape["x"] is not None:
        inputs.append(Arcs.take("x", shape["x"], filter=Filters.function(small)))
        outputs.append(Arcs.output("for_x", "C"))
    outputs.append(Arcs.output("from_p", "C", passes_on="p"))
    if shape["d"]:
        inputs.append(Arcs.take("d", "D", list_of="all"))
        outputs.append(Arcs.output("from_d", "C", passes_on="d"))
    return NetOperations.build([
        Place("A", int, shape["a"], minimum=shape["a_minimum"]), Place("X", int, shape["xs"]),
        Place("D", int, shape["ds"], minimum=shape["d_minimum"]), Place("C", int, shape["c"], capacity=shape["capacity"]),
        Transition("T", function, inline=True, binding_function=BindingFunctions.function(chooses),
                   guard=Guards.function(lucky) if shape["guarded"] else None, inputs=inputs, outputs=outputs),
    ], exposed=True)


def reckoned(shape: dict[str, Any], marking: dict[str, list[int]]) -> tuple[Optional[dict[str, Any]], Optional[HeldBack]]:
    """The binding the rules give ``T`` at ``marking``, by arc, and, where there is
    none, what holds it back by a place's limit, if anything."""
    a_place, c_place, k = marking["A"], marking["C"], shape["k"]
    x_on = shape["x"]
    choices: list[Optional[int]] = [None]
    if x_on is not None:
        choices = [token for token in marking[x_on] if small(token)]
    room = shape["capacity"] - len(c_place)
    first_output = "for_x" if x_on is not None else "from_p"
    held: Optional[HeldBack] = None
    unlimited_seen = False
    for x in choices:
        left = [token for token in a_place if token != x] if x_on == "A" else list(a_place)
        candidates = [token for token in left if not shape["filtered"] or even(token)]
        if len(candidates) < k:
            continue
        amount = len(left)
        level = Level(amount=amount, out=0, coming=0, minimum=shape["a_minimum"], capacity=None,
                      available=max(amount - shape["a_minimum"], 0), room=None)
        answer = pick(shape["seed"], candidates, level, k)
        if answer is None:
            continue
        p = sorted(answer, key=a_place.index)
        if shape["guarded"] and not lucky(p):
            continue
        took_a = k + (1 if x_on == "A" else 0)
        fixed = k + (1 if x_on is not None else 0)
        why: Optional[HeldBack] = None
        if len(a_place) - took_a < shape["a_minimum"]:
            why = HeldBack(limit="minimum", arc="p", place="A", asked=took_a, had=max(len(a_place) - shape["a_minimum"], 0))
        elif fixed > room:
            why = HeldBack(limit="room", arc=first_output, place="C", asked=fixed, had=room)
        if why is not None:
            if not unlimited_seen:
                held, unlimited_seen = why, True
            continue
        unlimited_seen = True
        binding: dict[str, Any] = {"p": p}
        if x is not None:
            binding["x"] = x
        if shape["d"]:
            bound = min(max(len(marking["D"]) - shape["d_minimum"], 0), room - fixed)
            binding["d"] = marking["D"][:bound]
        return binding, None
    return None, held


@given(shape=shapes())
def test_a_binding_function_picking_an_arc_of_a_number_at_random_meets_the_reckoning(shape: dict[str, Any]) -> None:
    net = build(shape)

    def marking() -> dict[str, list[int]]:
        return {place.name: list(place.tokens) for place in net.places}

    for _firing in range(6):
        before = marking()
        binding, held = reckoned(shape, before)
        told = TransitionStatuses.of_net(net)["T"]
        assert told.enabling.enabled == (binding is not None), (shape, before)
        assert not told.binding_failed and not told.enabling.waiting_for_free_token
        if binding is None:
            assert told.held_back == held, (shape, before)
            return
        asyncio.run(NetOperations.fire(net, "T"))
        after = marking()
        x = binding.get("x")
        for_x = [100 + x] if x is not None else []
        assert after["C"] == before["C"] + for_x + binding["p"] + binding.get("d", []), (shape, before)
        assert after["A"] == [token for token in before["A"] if token not in binding["p"] and token != (
            x if shape["x"] == "A" else None
        )]
        assert after["X"] == [token for token in before["X"] if token != x]
        assert after["D"] == [token for token in before["D"] if token not in binding.get("d", [])]
