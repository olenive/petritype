"""A fire that names a transition asks its own transition and those whose priority
could be above its own, no others (``rules/enabling.md`` 13, ``rules/firing.md`` 3):
a transition whose guard, binding function or priority function fails is asked, and
its error ends the fire, only where it could outrank the one named; one that cannot,
at an equal or a lower declared priority, is never asked, and the transition named
fires. A launch of a firing reserved asks nothing of the net's functions. Each
designer's function records its call, and every transition function is inline."""

from datetime import datetime, timedelta, timezone
from typing import Optional, Union

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Clock, Counts, ExternalState, FiringCounts, Guards, Net, NetOperations,
    NestedNets, OutrankedError, Place, Priorities, Timings, Transition,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.counts_calls]


def move(parcel: int) -> int:
    return parcel


def move_with_crates(x: int, crates: list[int]) -> int:
    return x


def depot(
    calls: list[str], fails: Optional[str], t_priority: Union[float, str], *, b: Optional[list[int]] = None,
    u_waits: bool = False,
) -> Net:
    """``U``, of priority 0, takes a parcel from ``A``, holding 1, where its guard
    ``u_guard`` lets it. ``T`` takes ``x`` from ``B``, holding 10 unless ``b`` says,
    where its guard ``t_guard`` lets it, and every crate of ``C``, holding 20 and 30,
    which its binding function ``t_bind`` decides, the oldest. ``fails`` names what of
    ``T`` raises: its ``guard``, its ``binding`` function, its ``priority`` function, or
    nothing. ``T``'s priority is ``t_priority``, a number, or ``"function"``, its
    priority function ``t_rank``, which answers 9. No place is shared."""

    def u_guard(parcel: int) -> bool:
        calls.append(f"u_guard({parcel})")
        return True

    def t_guard(x: int) -> bool:
        calls.append(f"t_guard({x})")
        if fails == "guard":
            raise RuntimeError("T's guard fails")
        return True

    def t_bind(x: int, crates: Candidates[int]) -> Optional[dict[str, list[int]]]:
        calls.append(f"t_bind({x}, {list(crates)})")
        if fails == "binding":
            raise RuntimeError("T's binding function fails")
        return {"crates": list(crates)[:1]}

    def t_rank(x: int) -> float:
        calls.append(f"t_rank({x})")
        if fails == "priority":
            raise RuntimeError("T's priority function fails")
        return 9.0

    return NetOperations.build([
        Place("A", int, [1]), Place("B", int, [10] if b is None else b), Place("C", int, [20, 30]),
        Place("Out", int),
        Transition("U", move, inline=True, guard=Guards.function(u_guard), waits_for_launch=u_waits,
                   inputs=[Arcs.take("parcel", "A")], outputs=[Arcs.output("y", "Out")]),
        Transition(
            "T", move_with_crates, inline=True, guard=Guards.function(t_guard),
            binding_function=BindingFunctions.function(t_bind),
            priority=Priorities.function(t_rank) if t_priority == "function" else t_priority,
            inputs=[Arcs.take("x", "B"), Arcs.take("crates", "C", list_of="all")], outputs=[Arcs.output("y", "Out")],
        ),
    ], exposed=True)


# What asking ``T`` calls, by what fails, until it fails: its guard, then its binding
# function, then its priority function where it is one.
ASKED_OF_T = {
    "guard": ["t_guard(10)"],
    "binding": ["t_guard(10)", "t_bind(10, [20, 30])"],
    "priority": ["t_guard(10)", "t_bind(10, [20, 30])", "t_rank(10)"],
}
WORDS = {
    "guard": "T's guard fails", "binding": "T's binding function fails", "priority": "T's priority function fails",
}


@pytest.mark.parametrize("t_priority", [0, -1], ids=["equal", "lower"])
@pytest.mark.parametrize("fails", ["guard", "binding"])
async def test_a_named_fire_fires_its_transition_asking_nothing_of_one_that_cannot_outrank_it(
    fails: str, t_priority: float,
):
    calls: list[str] = []
    net = depot(calls, fails, t_priority)
    fired = await NetOperations.fire(net, "U")
    assert fired is not None and fired.transition == "U"
    assert calls == ["u_guard(1)"], "T's functions are not called at all"
    assert list(net.place("Out").tokens) == [1]
    assert FiringCounts.by_transition(net)["T"] == Counts()


@pytest.mark.parametrize("t_priority", [5, "function"], ids=["above", "function"])
@pytest.mark.parametrize("fails", ["guard", "binding"])
async def test_a_named_fire_meets_the_failure_of_a_transition_that_could_outrank_it(
    fails: str, t_priority: Union[float, str],
):
    """``T``, declared above ``U`` or ranked by a function, which could answer above
    it, must be asked whether it holds ``U`` back: its error ends the fire, and nothing
    fires."""
    calls: list[str] = []
    net = depot(calls, fails, t_priority)
    with pytest.raises(RuntimeError) as raised:
        await NetOperations.fire(net, "U")
    assert str(raised.value) == WORDS[fails]
    assert calls == ["u_guard(1)", *ASKED_OF_T[fails]]
    assert FiringCounts.by_transition(net) == {"U": Counts(), "T": Counts()}


async def test_a_named_fire_meets_a_priority_function_that_fails():
    calls: list[str] = []
    net = depot(calls, "priority", "function")
    with pytest.raises(RuntimeError) as raised:
        await NetOperations.fire(net, "U")
    assert str(raised.value) == WORDS["priority"]
    assert calls == ["u_guard(1)", *ASKED_OF_T["priority"]]


@pytest.mark.parametrize("t_priority", [5, "function"], ids=["above", "function"])
async def test_a_named_fire_is_refused_as_outranked_by_a_transition_that_answers_above_it(t_priority: Union[float, str]):
    calls: list[str] = []
    net = depot(calls, None, t_priority)
    with pytest.raises(OutrankedError) as refused:
        await NetOperations.fire(net, "U")
    priority = "9" if t_priority == "function" else "5"
    assert f"since transition 'T', of priority {priority}, is firable" in str(refused.value)
    assert calls == ["u_guard(1)", *ASKED_OF_T["priority"][: 3 if t_priority == "function" else 2]]


@pytest.mark.parametrize("t_priority", [0, 5], ids=["equal", "above"])
async def test_a_named_fire_of_the_transition_whose_function_fails_meets_its_own_failure(t_priority: float):
    calls: list[str] = []
    net = depot(calls, "guard", t_priority)
    with pytest.raises(RuntimeError, match="T's guard fails"):
        await NetOperations.fire(net, "T")
    assert calls == ["t_guard(10)"], "U, of no higher priority, is not asked"


async def test_a_launch_of_a_firing_reserved_asks_nothing_of_a_transition_that_fails():
    """``U``'s firing is reserved while ``T``, above it, has no token, so its guard is
    never asked; once ``T`` has one, its guard would fail, and the launch of ``U``'s
    reservation asks nothing."""
    calls: list[str] = []
    net = depot(calls, "guard", 5, b=[], u_waits=True)
    reserved = await NetOperations.fire(net, "U")
    assert reserved is not None and calls == ["u_guard(1)"]
    NestedNets.put(net, "B", [10])
    calls.clear()
    launched = await NetOperations.launch(net, "U")
    assert launched.transition == "U" and calls == []
    assert list(net.place("Out").tokens) == [1]


async def test_a_named_fire_notes_again_no_timed_transition_that_cannot_outrank_it():
    """``U`` and ``T`` are timed and due at once, of priority 0, and ``T`` reads
    external state, so a choice notes it again, asking its guard: a fire that names
    ``U`` does not, ``T`` being unable to outrank it."""
    calls: list[str] = []

    def u_guard(parcel: int) -> bool:
        calls.append(f"u_guard({parcel})")
        return True

    def t_guard(parcel: int) -> bool:
        calls.append(f"t_guard({parcel})")
        return True

    now = Timings.after(timedelta(0))
    net = NetOperations.build([
        Place("A", int, [1]), Place("B", int, [10]), Place("Out", int),
        Transition("U", move, inline=True, guard=Guards.function(u_guard), timing=now,
                   inputs=[Arcs.take("parcel", "A")], outputs=[Arcs.output("y", "Out")]),
        Transition("T", move, inline=True, guard=Guards.function(t_guard), timing=now,
                   reads_external_state=ExternalState(), inputs=[Arcs.take("parcel", "B")],
                   outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.simulated(datetime(2026, 12, 22, 9, 0, tzinfo=timezone.utc)))
    assert calls == ["u_guard(1)", "t_guard(10)"], "both noted as the net is built"
    calls.clear()
    fired = await NetOperations.fire(net, "U")
    assert fired is not None and fired.transition == "U" and calls == []
