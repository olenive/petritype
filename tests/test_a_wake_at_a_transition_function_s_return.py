"""``NetOperations.until_returned``: a wake at a transition function's return. It ends
once a call on the net has something to land: a transition function of a firing in
flight in the net, or in a net inside it, has returned and is not landed, the earliest
real-time limit has passed, or a function the engine abandoned there has returned. It
lands nothing; the program then lands. A transition function started while it waits
counts too, so it needs no poll.

Transition functions on threads wait on gates the test opens, so no assertion depends
on timing: a wait is seen still waiting only while nothing that could end it has
happened."""

import asyncio
import copy
import datetime
import pickle
import threading
from typing import Any, Coroutine

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, FiringCounts, ManualTime, Net, NetOperations, Place, SubnetPlace, Transition,
)

pytestmark = pytest.mark.asyncio

construct = NetOperations.build


class Gate:
    """A transition function on a thread that says it has entered and returns once ``open`` is set."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def function(self, x: int) -> int:
        self.entered.set()
        if not self.open.wait(5):
            raise TimeoutError("the test never opened the gate")
        return x * 10

    async def is_entered(self) -> None:
        assert await asyncio.to_thread(self.entered.wait, 5), "the transition function never started"


def double(x: int) -> int:
    return x * 2


def lane(function, tokens=(1,), name: str = "Work", **settings) -> Net:
    return construct([
        Place("In", int, list(tokens)),
        Place("Out", int),
        Transition(name, function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], **settings)


async def still_waiting(waiting: asyncio.Future) -> None:
    """Let the loop turn a few times, and see the wait has not ended."""
    for _ in range(5):
        await asyncio.sleep(0)
    assert not waiting.done(), "the wait ended with nothing to land"


def at_once(coroutine: Coroutine[Any, Any, None]) -> None:
    """Run ``coroutine`` one step: it must end there, without waiting for anything."""
    try:
        coroutine.send(None)
    except StopIteration:
        return
    coroutine.close()
    raise AssertionError("it waited")


async def test_it_ends_when_a_transition_function_returns_and_lands_nothing():
    gate = Gate()
    net = lane(gate.function)
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await gate.is_entered()
    waiting = asyncio.ensure_future(NetOperations.until_returned(net))
    await still_waiting(waiting)
    gate.open.set()
    await asyncio.wait_for(waiting, 5)
    assert firing.outcome is None and net.place("Out").tokens == [], "it lands nothing"
    assert FiringCounts.in_flight(net, "Work") == 1
    at_once(NetOperations.until_returned(net))  # the result still waits with the net
    assert await NetOperations.catch_up(net) == [firing]
    assert net.place("Out").tokens == [10]


async def test_with_nothing_in_flight_it_waits_and_a_transition_function_started_meanwhile_ends_it():
    gate = Gate()
    net = lane(gate.function)
    waiting = asyncio.ensure_future(NetOperations.until_returned(net))
    await still_waiting(waiting)
    firing = await NetOperations.fire(net, "Work")
    await gate.is_entered()
    await still_waiting(waiting)
    gate.open.set()
    await asyncio.wait_for(waiting, 5)
    assert await NetOperations.catch_up(net) == [firing]


async def test_a_transition_function_in_flight_in_a_net_inside_ends_it():
    """The wait is on the net around. A catch-up of the net around lands the firing in
    the subnet, as every call that can launch lands across its tree, and hands back
    only the firings of its own net that ended."""
    gate = Gate()
    inner = lane(gate.function)
    outer = construct([SubnetPlace("Room", inner)])
    firing = await NetOperations.fire(inner, "Work")
    await gate.is_entered()
    waiting = asyncio.ensure_future(NetOperations.until_returned(outer))
    await still_waiting(waiting)
    gate.open.set()
    await asyncio.wait_for(waiting, 5)
    assert firing is not None and firing.outcome is None
    assert await NetOperations.catch_up(outer) == [], "the net around has nothing of its own"
    assert firing.outcome is not None and firing.outcome.landed, "landed by the catch-up around"
    assert await NetOperations.catch_up(inner) == []


async def test_a_transition_function_started_in_a_net_inside_while_it_waits_ends_it():
    gate = Gate()
    inner = lane(gate.function)
    outer = construct([SubnetPlace("Room", inner)])
    waiting = asyncio.ensure_future(NetOperations.until_returned(outer))
    await still_waiting(waiting)
    firing = await NetOperations.fire(inner, "Work")
    await gate.is_entered()
    await still_waiting(waiting)
    gate.open.set()
    await asyncio.wait_for(waiting, 5)
    assert await NetOperations.catch_up(inner) == [firing]


async def test_it_ends_at_the_earliest_real_time_limit_and_a_catch_up_then_fails_that_firing():
    """Real time is moved by hand, past the limit once both transition functions have
    begun: a transition function that has not begun by then never runs."""
    short, long = Gate(), Gate()
    source = ManualTime(datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc))
    net = construct([
        Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
        Transition("Short", short.function, real_time_limit=0.05, inputs=[Arcs.take("x", "A")],
                   outputs=[Arcs.output("y", "Out")]),
        Transition("Long", long.function, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.real(source))
    late = await NetOperations.fire(net, "Short")
    other = await NetOperations.fire(net, "Long")
    assert late is not None and other is not None
    await short.is_entered()
    await long.is_entered()
    waiting = asyncio.ensure_future(NetOperations.until_returned(net))
    for _ in range(20):
        await asyncio.sleep(0)
    assert not waiting.done(), "no transition function has returned and no limit has passed"
    source.move_on(datetime.timedelta(seconds=0.06))
    await asyncio.wait_for(waiting, 5)
    assert late.outcome is None and not short.open.is_set(), "no transition function returned: the limit passed"
    assert await NetOperations.catch_up(net) == [late]
    assert late.outcome is not None and late.outcome.kind == "timed_out"
    assert other.outcome is None
    short.open.set()
    long.open.set()
    await NetOperations.wait(net, [other])


async def test_it_ends_when_an_abandoned_function_returns():
    """A function abandoned at a cancellation keeps the net from launching; its return
    ends the wait, and the next call on the net tells it, the net launching again."""
    gate = Gate()
    net = lane(gate.function, tokens=(1, 2))
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await gate.is_entered()
    assert await NetOperations.cancel_in_flight(net) == [firing]
    assert [record.firing for record in AbandonedFunctions.of(net)] == [firing.id]
    waiting = asyncio.ensure_future(NetOperations.until_returned(net))
    await still_waiting(waiting)
    gate.open.set()
    await asyncio.wait_for(waiting, 5)
    assert [record.firing for record in AbandonedFunctions.of(net)] == [firing.id], "told by a call, not by itself"
    again = await NetOperations.fire(net, "Work", wait=True)
    assert AbandonedFunctions.of(net) == ()
    assert again is not None and again.outcome is not None and again.outcome.landed


class HeldReturn(threading.Event):
    """What an abandoned function's record sets as its function returns
    (``AbandonedFunction.returned``), held open: ``set`` says it has begun, then
    waits until the test lets it go on."""

    def __init__(self) -> None:
        super().__init__()
        self.setting = threading.Event()
        self.go_on = threading.Event()

    def set(self) -> None:
        self.setting.set()
        self.go_on.wait(5)
        super().set()


async def test_a_wait_begun_before_its_function_was_abandoned_ends_once_the_return_is_recorded():
    """The wait begins while the firing is in flight, and a cancellation then abandons
    its function. The function's return ends the wait only once it is recorded, held
    open here, so the next call on the net tells it and launches."""
    gate = Gate()
    net = lane(gate.function, tokens=(1, 2))
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await gate.is_entered()
    waiting = asyncio.ensure_future(NetOperations.until_returned(net))
    await still_waiting(waiting)
    assert await NetOperations.cancel_in_flight(net) == [firing]
    [record] = AbandonedFunctions.of(net)
    held = HeldReturn()
    record.returned = held
    await still_waiting(waiting)
    gate.open.set()
    try:
        assert await asyncio.to_thread(held.setting.wait, 5), "the function's return was never recorded"
        for _ in range(5):
            await asyncio.sleep(0)
        assert not waiting.done(), "the wait ended before the function's return was recorded"
    finally:
        held.go_on.set()
    await asyncio.wait_for(waiting, 5)
    again = await NetOperations.fire(net, "Work", wait=True)
    assert AbandonedFunctions.of(net) == ()
    assert again is not None and again.outcome is not None and again.outcome.landed


async def test_an_abandoned_functions_return_is_recorded_under_the_lock_it_is_marked_returned_under():
    """A wait under any loop arms on the function itself, under its lock, and one that
    finds it returned there leaves the next call to tell it: so its record is set, held
    open here, before the lock lets anyone see it returned."""
    gate = Gate()
    net = lane(gate.function, tokens=(1, 2))
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await gate.is_entered()
    assert await NetOperations.cancel_in_flight(net) == [firing]
    [record] = AbandonedFunctions.of(net)
    running = record._running
    assert running is not None
    held = HeldReturn()
    record.returned = held
    gate.open.set()
    try:
        assert await asyncio.to_thread(held.setting.wait, 5), "the function's return was never recorded"
        assert running.lock.locked(), "its record is set under the lock it is marked returned under"
    finally:
        held.go_on.set()
    assert await asyncio.to_thread(held.wait, 5), "recorded once let go on"
    again = await NetOperations.fire(net, "Work", wait=True)
    assert AbandonedFunctions.of(net) == ()
    assert again is not None and again.outcome is not None and again.outcome.landed


async def test_a_net_waited_on_is_copied_and_pickled_without_its_waits():
    net = lane(double)
    waiting = asyncio.ensure_future(NetOperations.until_returned(net))
    await still_waiting(waiting)
    copied = copy.deepcopy(net)
    unpickled = pickle.loads(pickle.dumps(net))
    assert copied._wakes == [] and unpickled._wakes == [] and len(net._wakes) == 1
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting


async def test_a_cancelled_wait_leaves_nothing_on_the_net_or_its_transition_functions():
    gate = Gate()
    net = lane(gate.function)
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await gate.is_entered()
    waiting = asyncio.ensure_future(NetOperations.until_returned(net))
    await still_waiting(waiting)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert net._wakes == []
    [flight] = net._live.values()
    assert flight.firing_ids.running.wakers == []
    gate.open.set()
    await NetOperations.wait(net, [firing])
