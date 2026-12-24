"""``NetOperations.cancel_in_flight``: every firing in flight, in the net and in the nets
inside it at any depth, fails as ``cancelled``, its tokens back, ``Failed`` told to the
observers and the record, its ``Firing`` carrying that outcome; a function still
running is abandoned, and the net launches nothing until it returns. As every call
that lands, it first lands what has returned, well or failed.

Transition functions on threads wait on gates the test opens, so no assertion depends on
timing."""

import asyncio
import threading

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Counts, Failed, FiringCounts, FunctionReturned, FunctionStillRunningError, Landed, Launched, Nested, Net,
    NetOperations, PathStep, Place, SubnetPlace, Transition, TransitionFailedError,
)
from petritype.core.firings import Flights

pytestmark = pytest.mark.asyncio

construct = NetOperations.build


class Gate:
    """A transition function on a thread that says it has entered and returns once
    ``open`` is set, raising when ``fails``."""

    def __init__(self, fails: bool = False) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()
        self.fails = fails

    def function(self, x: int) -> int:
        self.entered.set()
        if not self.open.wait(5):
            raise TimeoutError("the test never opened the gate")
        if self.fails:
            raise ValueError("no")
        return x * 10

    async def is_entered(self) -> None:
        assert await asyncio.to_thread(self.entered.wait, 5), "the transition function never started"


def two_lanes(first: Gate, second: Gate, **settings) -> Net:
    """``First`` takes from ``A``, ``Second`` from ``B``, each through its gate."""
    return construct([
        Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
        Transition("First", first.function, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")]),
        Transition("Second", second.function, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
    ], **settings)


def kinds(net: Net) -> list[tuple[str, str]]:
    return [
        (type(event).__name__, event.transition if not isinstance(event, Failed) else f"{event.transition}:{event.kind}")
        for event in net.drain_events() if isinstance(event, (Launched, Landed, Failed))
    ]


async def test_a_firing_still_running_fails_as_cancelled_its_tokens_back_and_its_function_abandoned():
    gate = Gate()
    net = construct([
        Place("In", int, [1, 2]), Place("Out", int),
        Transition("Work", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], record_events=True)
    told: list = []
    NetOperations.observe(net, lambda event, path, at: told.append(type(event).__name__))
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await gate.is_entered()
    assert await NetOperations.cancel_in_flight(net) == [firing]
    outcome = firing.outcome
    assert outcome is not None and not outcome.landed and outcome.kind == "cancelled"
    assert isinstance(outcome.error, TransitionFailedError)
    assert net.place("In").tokens == [1, 2], "its token is back where it was"
    assert kinds(net) == [("Launched", "Work"), ("Failed", "Work:cancelled")]
    assert told == ["Launched", "Failed"]
    assert FiringCounts.of_transition(net, "Work") == Counts(reserved=1, launched=1, failed=1)
    assert [record.firing for record in AbandonedFunctions.of(net)] == [firing.id]
    with pytest.raises(FunctionStillRunningError):
        await NetOperations.fire(net)
    gate.open.set()
    await asyncio.wait_for(NetOperations.until_returned(net), 5)
    again = await NetOperations.fire(net, "Work", wait=True)
    assert again is not None and again.outcome is not None and again.outcome.landed


async def test_a_transition_function_that_has_returned_lands_and_the_rest_is_cancelled_both_handed_back():
    done, running = Gate(), Gate()
    net = two_lanes(done, running, record_events=True)
    first = await NetOperations.fire(net, "First")
    second = await NetOperations.fire(net, "Second")
    assert first is not None and second is not None
    await running.is_entered()
    done.open.set()
    await asyncio.wait_for(NetOperations.until_returned(net), 5)
    assert first.outcome is None, "returned, not landed"
    assert await NetOperations.cancel_in_flight(net) == [first, second], "what it landed first, then what it cancelled"
    assert first.outcome is not None and first.outcome.landed
    assert second.outcome is not None and second.outcome.kind == "cancelled"
    assert net.place("Out").tokens == [10] and net.place("B").tokens == [2]
    assert kinds(net) == [
        ("Launched", "First"), ("Launched", "Second"), ("Landed", "First"), ("Failed", "Second:cancelled"),
    ]
    running.open.set()


async def test_a_transition_function_that_has_failed_is_told_as_it_failed_and_the_rest_is_cancelled():
    failing, running = Gate(fails=True), Gate()
    net = two_lanes(failing, running)
    first = await NetOperations.fire(net, "First")
    second = await NetOperations.fire(net, "Second")
    assert first is not None and second is not None
    await running.is_entered()
    failing.open.set()
    await asyncio.wait_for(NetOperations.until_returned(net), 5)
    assert await NetOperations.cancel_in_flight(net) == [first, second]
    assert first.outcome is not None and first.outcome.kind == "transition_function"
    assert isinstance(first.outcome.error, TransitionFailedError) and isinstance(first.outcome.error.__cause__, ValueError)
    assert second.outcome is not None and second.outcome.kind == "cancelled"
    assert net.place("A").tokens == [1] and net.place("B").tokens == [2]
    running.open.set()


async def test_the_firings_of_the_nets_inside_are_cancelled_after_the_nets_own():
    outer_gate, inner_gate = Gate(), Gate()
    inner = construct([
        Place("Crates", int, [1]), Place("Stacked", int),
        Transition("Stack", inner_gate.function, inputs=[Arcs.take("x", "Crates")], outputs=[Arcs.output("y", "Stacked")]),
    ])
    outer = construct([
        SubnetPlace("Hold", inner), Place("Dock", int, [5]), Place("Gone", int),
        Transition("Ship", outer_gate.function, inputs=[Arcs.take("x", "Dock")], outputs=[Arcs.output("y", "Gone")]),
    ], record_events=True)
    stacking = await NetOperations.fire(inner, "Stack")
    shipping = await NetOperations.fire(outer, "Ship")
    assert stacking is not None and shipping is not None
    await inner_gate.is_entered()
    await outer_gate.is_entered()
    assert await NetOperations.cancel_in_flight(outer) == [shipping, stacking]
    assert stacking.outcome is not None and stacking.outcome.kind == "cancelled"
    assert inner.place("Crates").tokens == [1] and outer.place("Dock").tokens == [5]
    assert [record.firing for record in AbandonedFunctions.of(inner)] == [stacking.id]
    nested = [(event.path, type(event.event).__name__) for event in outer.drain_events() if isinstance(event, Nested)]
    assert nested[-1] == ((PathStep("Hold"),), "Failed")
    with pytest.raises(FunctionStillRunningError):
        await NetOperations.fire(outer)
    inner_gate.open.set()
    outer_gate.open.set()


async def test_what_has_returned_in_a_net_inside_lands_first_too():
    outer_gate, inner_gate = Gate(), Gate()
    inner = construct([
        Place("Crates", int, [1]), Place("Stacked", int),
        Transition("Stack", inner_gate.function, inputs=[Arcs.take("x", "Crates")], outputs=[Arcs.output("y", "Stacked")]),
    ])
    outer = construct([
        SubnetPlace("Hold", inner), Place("Dock", int, [5]), Place("Gone", int),
        Transition("Ship", outer_gate.function, inputs=[Arcs.take("x", "Dock")], outputs=[Arcs.output("y", "Gone")]),
    ])
    stacking = await NetOperations.fire(inner, "Stack")
    shipping = await NetOperations.fire(outer, "Ship")
    assert stacking is not None and shipping is not None
    await outer_gate.is_entered()
    inner_gate.open.set()
    await asyncio.wait_for(NetOperations.until_returned(outer), 5)
    assert await NetOperations.cancel_in_flight(outer) == [stacking, shipping], "landed inside, then cancelled"
    assert stacking.outcome is not None and stacking.outcome.landed
    assert inner.place("Stacked").tokens == [10]
    outer_gate.open.set()


async def test_what_the_cancel_landed_comes_net_by_net_before_everything_it_cancelled():
    """In both nets one firing whose function has returned, one that has raised and one
    still running: the first two of each net, from the outermost down, then the last of
    each, told apart by their outcomes."""
    running = Gate()
    names = ["Good", "Bad", "Busy"]
    good, bad = Gate(), Gate(fails=True)

    def lanes() -> list:
        gates = dict(zip(names, (good, bad, running)))
        return [
            *(Place(f"In {name}", int, [1]) for name in names), Place("Out", int),
            *(Transition(name, gate.function, inputs=[Arcs.take("x", f"In {name}")], outputs=[Arcs.output("y", "Out")])
              for name, gate in gates.items()),
        ]

    inner = construct(lanes())
    outer = construct([SubnetPlace("Hold", inner), *lanes()])
    fired = {(where, name): await NetOperations.fire(net, name) for where, net in (("in", inner), ("out", outer))
             for name in names}
    good.open.set()
    bad.open.set()
    for name in names[:2]:
        for where in ("in", "out"):
            await asyncio.wait_for(Flights.function_ended(fired[where, name]._flight), 5)  # returned, not landed
    ended = await NetOperations.cancel_in_flight(outer)
    assert ended == [fired[key] for key in (
        ("out", "Good"), ("out", "Bad"), ("in", "Good"), ("in", "Bad"), ("out", "Busy"), ("in", "Busy"),
    )]
    assert [firing.outcome.kind for firing in ended] == [
        None, "transition_function", None, "transition_function", "cancelled", "cancelled",
    ]
    running.open.set()


async def test_an_async_transition_function_is_cancelled_and_leaves_no_function_running():
    async def slow(x: int) -> int:
        await asyncio.sleep(60)
        return x

    net = construct([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    assert await NetOperations.cancel_in_flight(net) == [firing]
    assert firing.outcome is not None and firing.outcome.kind == "cancelled"
    assert net.place("In").tokens == [1] and AbandonedFunctions.of(net) == ()


async def test_an_async_transition_function_that_raises_as_it_is_cancelled_fails_as_cancelled():
    async def stubborn(x: int) -> int:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            raise ValueError("not now") from None
        return x

    net = construct([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", stubborn, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await asyncio.sleep(0)  # the task starts, and waits in its sleep
    assert await NetOperations.cancel_in_flight(net) == [firing]
    assert firing.outcome is not None and firing.outcome.kind == "cancelled"


async def test_with_nothing_in_flight_it_does_nothing():
    net = construct([Place("In", int, [1])], record_events=True)
    assert await NetOperations.cancel_in_flight(net) == []
    assert net.drain_events() == []


def desk(gate: Gate, template: str, *places: SubnetPlace) -> Net:
    """A net ``template`` with one lane, ``Work``, through ``gate``, that keeps its events."""
    return construct([
        Place("In", int, [1, 2]), Place("Out", int), *places,
        Transition("Work", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], template=template, exposed=True)


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("where, asked", [("the net", "the net"), ("inside", "the net"), ("the net", "inside")])
async def test_with_nothing_under_way_it_still_tells_the_return_of_an_abandoned_function(fails, where, asked):
    """The function is abandoned and returns before the cancel, which hands back nothing and
    launches nothing, and tells the return in whichever net of the tree it is, as every call
    that lands does (``rules/firing.md`` 2, 19)."""
    gate = Gate(fails)
    inside = desk(gate if where == "inside" else Gate(), "Inside")
    net = desk(gate if where == "the net" else Gate(), "The net", SubnetPlace("Desk", inside))
    nets = {"the net": net, "inside": inside}
    told: list = []
    NetOperations.observe(net, lambda event, path, at: told.append((at, event)))
    await NetOperations.fire(nets[where], "Work")
    await gate.is_entered()
    await NetOperations.cancel_in_flight(nets[where])
    [record] = AbandonedFunctions.of(nets[where])
    gate.open.set()
    await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
    told.clear()
    assert await NetOperations.cancel_in_flight(nets[asked]) == []
    [(at, event)] = told
    assert at is nets[where] and isinstance(event, FunctionReturned)
    assert (event.firing, event.transition, event.error) == (record.firing, "Work", "ValueError: no" if fails else None)
    assert AbandonedFunctions.of(nets[where]) == ()
    assert await NetOperations.cancel_in_flight(nets[asked]) == [] and len(told) == 1, "told once"


async def test_an_observer_that_raises_is_raised_once_every_firing_has_ended():
    first, second = Gate(), Gate()
    net = two_lanes(first, second)

    def refuse(event, path, at) -> None:
        if isinstance(event, Failed):
            raise RuntimeError("an observer that fails")

    NetOperations.observe(net, refuse, stop_on_failure=True)
    one = await NetOperations.fire(net, "First")
    two = await NetOperations.fire(net, "Second")
    assert one is not None and two is not None
    await first.is_entered()
    await second.is_entered()
    with pytest.raises(RuntimeError, match="an observer that fails"):
        await NetOperations.cancel_in_flight(net)
    assert one.outcome is not None and one.outcome.kind == "cancelled"
    assert two.outcome is not None and two.outcome.kind == "cancelled"
    assert net.place("A").tokens == [1] and net.place("B").tokens == [2]
    first.open.set()
    second.open.set()
