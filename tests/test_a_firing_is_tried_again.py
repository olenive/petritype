"""A transition may declare how many times a firing's function may be started
(``tries``), the wait between tries and whether a failure switches it off; each its
own, else its net's, else 1, doubling from one second, and false. A retry is the same
firing trying again: it keeps its id, its tokens and its room, waits between tries as
a firing reserved waits, and its next try launches when a call that lands finds it due.
A firing fails once, after its last try or at once for a failure that is not tried
again; one whose transition is switched off when it fails switches it off and ends no
run.

The examples are those of the shared rules, under the same names in both libraries: a
net ``Till`` with ``Orders``, ``Charge`` taking one order and ``Paid``, on a clock that
stands still unless said, so every instant is exact. No test sleeps: clocks stand
still or read a source moved by hand, and transition functions wait on gates."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    AbandonedFunctions, Added, Arcs, Clock, DeadlinePassedError, DueFirstError, ExecutionMode, Extend, Failed,
    FiringCounts, FiringInfo,
    FunctionStillRunningError, HeldByFiringError, Landed, LaterFailure, Launched, ManualTime, Net,
    NetOperations, NotEnabledError, NotReservedError, PassOn, Place, Placement, Results, RunContext, Runner, Switched,
    Timings, Transition, TransitionFailedError, TryFailed, TryLaunched,
)
from petritype import runtime
from petritype.core.net_components import NestedNets, NetParams, Retries
from petritype.runtime import Cancel

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MILLISECOND = datetime.timedelta(milliseconds=1)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]


class Declined(Exception):
    """The card was declined."""


class Script:
    """``Charge``'s function: each call does what the script says next, ``"fail"``
    raising ``Declined`` and anything else charging the order; past its end it
    charges. Notes what each call was handed."""

    def __init__(self, *steps: str) -> None:
        self.steps = list(steps)
        self.handed: list[Any] = []

    def __call__(self, order: int) -> int:
        self.handed.append(order)
        step = self.steps.pop(0) if self.steps else "charge"
        if step == "fail":
            raise Declined(f"declined, call {len(self.handed)}")
        return order


def till(
    function: Callable[..., Any], *, clock: Optional[Clock] = None, orders: tuple[int, ...] = (7,), inline: bool = True,
    net: Optional[dict[str, Any]] = None, others: tuple[Transition, ...] = (), **charge: Any,
) -> Net:
    """``Till``: ``Charge`` takes one order from ``Orders`` and puts it in ``Paid``,
    declaring ``charge``; the net declares ``net``; on a clock that stands still at
    nine unless given. Its events are kept."""
    return NetOperations.build([
        Place("Orders", int, list(orders)), Place("Paid", int), Place("Rest", int),
        Transition(
            "Charge", function, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
            inline=inline, **charge,
        ),
        *others,
    ], clock=clock or Clock.simulated(NINE), record_events=True, exposed=True, **(net or {}))


def kinds(net: Net) -> list[str]:
    """The events of a firing drained from ``net``, by their kind, with a ``Switched``'s state."""
    found = []
    for event in net.drain_events():
        if isinstance(event, (Launched, TryFailed, TryLaunched, Landed, Failed)):
            found.append(type(event).__name__)
        elif isinstance(event, Switched):
            found.append(f"Switched {'on' if event.switched_on else 'off'}")
    return found


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


# --- the examples --------------------------------------------------------------------------------------------


def test_a_firing_with_one_try_fails_as_before():
    net = till(Script("fail"))

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.outcome is not None
        assert not firing.outcome.landed and firing.outcome.kind == "transition_function"
        assert kinds(net) == ["Launched", "Failed"]
        assert tokens(net, "Orders") == [7]
        failing = till(Script("fail"))
        with pytest.raises(TransitionFailedError):
            await Runner.run(RunContext(failing))

    asyncio.run(go())


def test_a_retry_is_the_same_firing_and_lands():
    net = till(Script("fail", "fail"), tries=3)

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries and firing.try_number == 1
        first = net.drain_events()
        assert [type(event).__name__ for event in first] == ["Launched", "TryFailed"]
        failed = first[1]
        assert isinstance(failed, TryFailed)
        assert (failed.firing, failed.try_number, failed.kind) == (firing.id, 1, "transition_function")
        assert failed.next_try_at == NINE + SECOND and failed.error.startswith("Declined")
        assert tokens(net, "Orders") == []
        NetOperations.advance(net)
        await NetOperations.catch_up(net)
        second = net.drain_events()
        assert [type(event).__name__ for event in second] == ["TryLaunched", "TryFailed"]
        launched, failed = second
        assert isinstance(launched, TryLaunched) and isinstance(failed, TryFailed)
        assert (launched.firing, launched.try_number, launched.launched_at) == (firing.id, 2, NINE + SECOND)
        assert failed.try_number == 2 and failed.next_try_at == NINE + 3 * SECOND
        assert tokens(net, "Orders") == []
        NetOperations.advance(net)
        await NetOperations.catch_up(net)
        assert kinds(net) == ["TryLaunched", "Landed"]
        assert firing.outcome is not None and firing.outcome.landed and firing.try_number == 3
        found = FiringCounts.of_transition(net, "Charge")
        assert (found.reserved, found.launched, found.landed, found.failed) == (1, 1, 1, 0)
        assert tokens(net, "Orders") == [] and tokens(net, "Paid") == [7]

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_the_last_try_fails_the_firing_and_ends_a_run(mode: ExecutionMode):
    net = till(Script("fail", "fail", "fail"), tries=3)

    async def go():
        with pytest.raises(TransitionFailedError) as raised:
            await Runner.run(RunContext(net, mode=mode), until=NINE + 10 * SECOND)
        assert "declined, call 3" in str(raised.value.__cause__)
        events = [event for event in net.drain_events() if isinstance(event, (TryFailed, Failed))]
        assert [type(event).__name__ for event in events] == ["TryFailed", "TryFailed", "Failed"]
        last = events[-1]
        assert isinstance(last, Failed) and last.kind == "transition_function" and "declined, call 3" in last.error
        assert tokens(net, "Orders") == [7]

    asyncio.run(go())


def test_a_wait_of_nothing_tries_again_in_the_same_call():
    net = till(Script("fail"), tries=3, wait_between_tries=Timings.after(datetime.timedelta(0)))
    on_a_thread = till(Script("fail"), tries=3, wait_between_tries=Timings.after(datetime.timedelta(0)), inline=False)

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert kinds(net) == ["Launched", "TryFailed", "TryLaunched", "Landed"]
        firing = await NetOperations.fire(on_a_thread, "Charge", wait=True)
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert kinds(on_a_thread) == ["Launched", "TryFailed", "TryLaunched", "Landed"]
        # The same round of a run finds the failure and launches the next try.
        ran = till(Script("fail"), tries=3, wait_between_tries=Timings.after(datetime.timedelta(0)))
        summary = await Runner.run(RunContext(ran))
        assert summary.quiesced and tokens(ran, "Paid") == [7]

    asyncio.run(go())


class Gate:
    """A transition function on a thread that, at its first call, moves the net's
    source of real time past its limit and waits until the test opens the gate; later
    calls return at once. Notes the real time each call had left."""

    def __init__(self, source: ManualTime, past: datetime.timedelta) -> None:
        self.source = source
        self.past = past
        self.open = threading.Event()
        self.entered = threading.Semaphore(0)
        self.left: list[float] = []

    def __call__(self, order: int, firing: FiringInfo) -> int:
        self.left.append(firing.real_time_left)
        if len(self.left) == 1:
            self.source.move_on(self.past)
            self.entered.release()
            assert self.open.wait(5), "the test never opened the gate"
        return order


def told(net: Net, kind: type) -> asyncio.Event:
    """An event set once ``net`` tells an event of ``kind``, on the thread that tells it,
    the loop's."""
    seen = asyncio.Event()

    def observer(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, kind):
            seen.set()

    NetOperations.observe(net, observer)
    return seen


def hanging_till(
    *, switched_off: bool = False, refund: bool = False, past: datetime.timedelta = 2 * SECOND,
) -> tuple[Net, Gate]:
    """``Till`` whose ``Charge``, on a thread with a real-time limit of one second and
    two tries, at its first call moves real time on by ``past``, past its limit unless
    said, and hangs on a gate; with ``refund``, one try and a ``Refund`` of lower
    priority with an order of its own."""
    source = ManualTime(NINE)
    gate = Gate(source, past)
    others = (
        Transition("Refund", lambda order: None, priority=-1.0, inputs=[Arcs.take("order", "Rest")], outputs=[]),
    ) if refund else ()
    net = till(
        gate, clock=Clock.simulated(NINE, source=source), inline=False, real_time_limit=1.0, others=others,
        **({} if refund else {"tries": 2}), **({"switched_off_when_failed": True} if switched_off else {}),
    )
    if refund:
        NestedNets.put(net, "Rest", [9])
    return net, gate


@pytest.mark.parametrize("mode", MODES)
def test_a_try_past_its_real_time_limit_is_tried_again_after_its_function_returns(mode: ExecutionMode):
    net, gate = hanging_till()

    async def go():
        with pytest.raises(FunctionStillRunningError):
            await Runner.run(RunContext(net, mode=mode), until=NINE + 10 * SECOND)
        failed = [event for event in net.drain_events() if isinstance(event, TryFailed)]
        assert len(failed) == 1 and failed[0].kind == "timed_out" and failed[0].abandoned
        between = NetOperations.firings_between_tries(net)
        assert len(between) == 1 and between[0].try_number == 1
        record = AbandonedFunctions.of(net)[0]
        gate.open.set()
        await AbandonedFunctions.returned(record)
        await Runner.run(RunContext(net, mode=mode), until=NINE + 10 * SECOND)
        events = [type(event).__name__ for event in net.drain_events()]
        assert "TryLaunched" in events and events[-1] == "Landed"
        assert tokens(net, "Paid") == [7]
        assert gate.left == [1.0, 1.0], "each try has the whole limit, counted from its own launch"

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_waits_for_a_function_whose_transition_is_switched_off_when_failed(mode: ExecutionMode):
    net, gate = hanging_till(switched_off=True)

    async def go():
        failed = told(net, TryFailed)
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), until=NINE + 10 * SECOND))
        await asyncio.wait_for(failed.wait(), 5)
        for _ in range(100):
            await asyncio.sleep(0)
        assert not run.done(), "the run waits for the function's return"
        gate.open.set()
        summary = await asyncio.wait_for(run, 5)
        assert summary.counts.landed == 1 and tokens(net, "Paid") == [7]
        assert gate.left == [1.0, 1.0]

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_waits_for_a_failed_firings_function_then_fires_what_is_enabled(mode: ExecutionMode):
    net, gate = hanging_till(switched_off=True, refund=True)

    async def go():
        failed = told(net, Failed)
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        await asyncio.wait_for(failed.wait(), 5)
        for _ in range(100):
            await asyncio.sleep(0)
        assert not run.done() and tokens(net, "Rest") == [9], "nothing fires beside the abandoned function"
        gate.open.set()
        summary = await asyncio.wait_for(run, 5)
        kinds_told = [type(event).__name__ for event in net.drain_events()]
        assert kinds_told.index("Failed") < kinds_told.index("Switched") < kinds_told.index("FunctionReturned")
        assert summary.counts.failed == 1 and tokens(net, "Rest") == []
        assert "Charge" in net.switched_off

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_whose_function_returned_as_its_wait_began_still_takes_the_next_command(mode: ExecutionMode, monkeypatch):
    """The function the run waits for returns as its wait begins: the wait ends at once
    and leaves nothing behind that takes the next command from the inbox."""
    net, gate = hanging_till(switched_off=True, refund=True)
    wait = runtime._wait_for_a_change

    async def returning_first(ctx: RunContext, held: list, **keywords: Any) -> None:
        for record in keywords.get("returns", ()):
            gate.open.set()
            assert record.returned.wait(5), "the function returns"
        await wait(ctx, held, **keywords)

    monkeypatch.setattr(runtime, "_wait_for_a_change", returning_first)

    async def go():
        refunded = told(net, Landed)
        ctx = RunContext(net, mode=mode, inbox=asyncio.Queue(), stop=asyncio.Event())
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
        await asyncio.wait_for(refunded.wait(), 5)
        for _ in range(100):
            await asyncio.sleep(0)
        assert not run.done() and tokens(net, "Rest") == [] and "Charge" in net.switched_off
        added = told(net, Added)
        assert ctx.inbox is not None and ctx.stop is not None
        ctx.inbox.put_nowait(Extend("Rest", [5]))
        await asyncio.wait_for(added.wait(), 5)
        ctx.stop.set()
        await asyncio.wait_for(run, 5)
        assert tokens(net, "Rest") == [] and ctx.inbox.empty()

    asyncio.run(go())


def abandoned_under_a_loop_of_its_own(net: Net, gate: Gate):
    """Fire ``Charge`` and have a call fail its first try, past its limit, under an
    event loop of its own, which then closes: its function, still running on its
    thread, was abandoned under a loop that has gone. Hands back the firing."""

    async def abandon():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None
        assert await asyncio.to_thread(gate.entered.acquire, True, 5)
        await NetOperations.catch_up(net)
        assert [record.transition for record in AbandonedFunctions.of(net)] == ["Charge"]
        return firing

    return asyncio.run(abandon())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_waits_for_a_function_abandoned_under_another_loop_and_carries_on_once_it_returns(mode: ExecutionMode):
    net, gate = hanging_till(switched_off=True, refund=True)
    firing = abandoned_under_a_loop_of_its_own(net, gate)
    assert firing.outcome is not None and firing.outcome.kind == "timed_out" and "Charge" in net.switched_off

    async def go():
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        for _ in range(100):
            await asyncio.sleep(0)
        assert not run.done() and net._wakes, "the run waits for the function's return"
        assert tokens(net, "Rest") == [9]
        gate.open.set()
        summary = await asyncio.wait_for(run, 5)
        assert summary.quiesced and tokens(net, "Rest") == [] and AbandonedFunctions.of(net) == ()

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_cancelled_as_it_waits_for_a_function_abandoned_under_another_loop_leaves_nothing_on_it(
    mode: ExecutionMode,
):
    net, gate = hanging_till(switched_off=True, refund=True)
    abandoned_under_a_loop_of_its_own(net, gate)
    [record] = AbandonedFunctions.of(net)
    running = record._running
    assert running is not None

    async def go():
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        for _ in range(100):
            await asyncio.sleep(0)
        assert not run.done() and len(running.wakers) == 1, "the run waits on the function itself"
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        for _ in range(5):
            await asyncio.sleep(0)
        assert running.wakers == [] and net._wakes == []

    try:
        asyncio.run(go())
    finally:
        gate.open.set()


def test_a_wait_for_a_try_held_by_a_function_abandoned_under_another_loop_waits_for_its_return():
    net, gate = hanging_till(switched_off=True)
    firing = abandoned_under_a_loop_of_its_own(net, gate)
    assert firing.between_tries
    NetOperations.advance(net)  # its next try is due, held by the function

    async def go():
        waiting = asyncio.ensure_future(NetOperations.wait(net, [firing]))
        for _ in range(100):
            await asyncio.sleep(0)
        assert not waiting.done() and firing.between_tries, "the wait waits for the function's return"
        gate.open.set()
        [outcome] = await asyncio.wait_for(waiting, 5)
        assert outcome is not None and outcome.landed and tokens(net, "Paid") == [7]
        assert AbandonedFunctions.of(net) == () and gate.left == [1.0, 1.0]

    asyncio.run(go())


def test_a_wait_refused_for_a_try_held_by_an_abandoned_function_leaves_nothing_waiting_on_the_clock():
    """On a clock that moves, the firing between tries has a deadline ahead, which the
    wait would wake for; it is refused first, and starts nothing."""
    source = ManualTime(NINE)
    gate = Gate(source, 2 * SECOND)
    net = till(
        gate, clock=Clock.simulated(NINE, rate=1, source=source), inline=False, real_time_limit=1.0, tries=2,
        net_time_deadline=Timings.after(60 * SECOND),
    )

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None
        assert await asyncio.to_thread(gate.entered.acquire, True, 5)
        await NetOperations.catch_up(net)
        assert firing.between_tries and AbandonedFunctions.of(net)
        source.move_on(5 * SECOND)  # its next try is due, held by the function
        with pytest.raises(FunctionStillRunningError):
            await NetOperations.wait(net, [firing])
        for _ in range(10):
            await asyncio.sleep(0)
        assert net._clock.wakes == []
        gate.open.set()

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_ends_beside_a_cancelled_firings_function_as_before(mode: ExecutionMode):
    net, gate = hanging_till(refund=True, past=datetime.timedelta(0))

    async def go():
        launched = told(net, Launched)
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        await asyncio.wait_for(launched.wait(), 5)
        assert await asyncio.to_thread(gate.entered.acquire, True, 5)
        await NetOperations.cancel_in_flight(net)
        with pytest.raises(FunctionStillRunningError):
            await asyncio.wait_for(run, 5)
        assert tokens(net, "Rest") == [9]
        gate.open.set()

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_names_only_the_functions_it_does_not_wait_for(mode: ExecutionMode):
    source = ManualTime(NINE)
    charge, audit = Gate(source, datetime.timedelta(0)), Gate(source, datetime.timedelta(0))
    net = NetOperations.build([
        Place("Orders", int, [7]), Place("Books", int, [1]), Place("Paid", int), Place("Rest", int, [9]),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   real_time_limit=1.0, switched_off_when_failed=True),
        Transition("Audit", audit, inputs=[Arcs.take("order", "Books")], outputs=[], real_time_limit=1.0),
        Transition("Refund", lambda order: None, inputs=[Arcs.take("order", "Rest")], outputs=[]),
    ], clock=Clock.simulated(NINE, source=source), exposed=True)

    async def go():
        firings = await NetOperations.step(net)
        assert {firing.transition for firing in firings} >= {"Charge", "Audit"}
        assert await asyncio.to_thread(charge.entered.acquire, True, 5)
        assert await asyncio.to_thread(audit.entered.acquire, True, 5)
        source.move_on(2 * SECOND)  # both run out of their limits, begun
        await NetOperations.wait(net, [firing for firing in firings if firing.transition != "Refund"])
        assert len(AbandonedFunctions.of(net)) == 2
        with pytest.raises(FunctionStillRunningError) as raised:
            await Runner.run(RunContext(net, mode=mode))
        assert [name for name, _firing in raised.value.firings] == ["Audit"]
        charge.open.set()
        audit.open.set()

    asyncio.run(go())


def test_a_deadline_before_the_next_try_fails_the_firing():
    net = till(Script("fail"), tries=3, net_time_deadline=Timings.after(500 * MILLISECOND))

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries
        with pytest.raises(DueFirstError):
            NetOperations.advance(net, by=2 * SECOND)
        assert NetOperations.advance(net) == NINE + 500 * MILLISECOND
        await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        assert kinds(net) == ["Launched", "TryFailed", "Failed"]
        assert tokens(net, "Orders") == [7]

    asyncio.run(go())


def test_a_result_that_cannot_be_placed_is_not_tried_again():
    net = till(lambda order: Results(vase=order), tries=3)

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "result"
        assert kinds(net) == ["Launched", "Failed"]

    asyncio.run(go())


async def until(condition: Callable[[], bool]) -> None:
    """Hand the loop round until ``condition`` holds: a run in the same loop goes on
    meanwhile, and no time passes."""
    for _ in range(10_000):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("the condition never held")


def test_a_firing_between_tries_is_cancelled_by_its_id():
    net = till(Script("fail", "fail", "fail"), tries=3, switched_off_when_failed=True)

    async def go():
        ctx = RunContext(net, inbox=asyncio.Queue(), stop=asyncio.Event())
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
        await until(lambda: bool(NetOperations.firings_between_tries(net)))
        firing = NetOperations.firings_between_tries(net)[0].firing
        await ctx.inbox.put(Cancel(firing=firing))
        # The run goes on: the order back, it fires Charge again.
        await until(lambda: FiringCounts.of_transition(net, "Charge").launched == 2)
        assert ctx.stop is not None
        ctx.stop.set()
        await run  # nothing raised
        events = net.drain_events()
        assert [type(event).__name__ for event in events[:3]] == ["Launched", "TryFailed", "Failed"]
        cancelled = events[2]
        assert isinstance(cancelled, Failed) and cancelled.kind == "cancelled" and cancelled.firing == firing
        assert [token.arc for token in cancelled.put_back] == ["order"]
        assert "Charge" not in net.switched_off, "a cancelled firing switches nothing off"

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_the_last_failure_switches_the_transition_off_and_the_run_goes_on(mode: ExecutionMode):
    net = till(Script("fail", "fail"), tries=2, switched_off_when_failed=True)

    async def go():
        summary = await Runner.run(RunContext(net, mode=mode), until=NINE + 10 * SECOND)
        assert summary.counts.failed == 1
        assert kinds(net) == ["Launched", "TryFailed", "TryLaunched", "Failed", "Switched off"]
        assert "Charge" in net.switched_off and tokens(net, "Orders") == [7]
        NetOperations.switch_on(net, "Charge")
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.outcome is not None and firing.outcome.landed

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_switched_off_when_failed_alone_switches_off_at_the_first_failure(mode: ExecutionMode):
    net = till(Script("fail"), switched_off_when_failed=True)

    async def go():
        summary = await Runner.run(RunContext(net, mode=mode))
        assert summary.counts.failed == 1
        assert kinds(net) == ["Launched", "Failed", "Switched off"]

    asyncio.run(go())


def test_a_transitions_own_tries_win_over_its_nets():
    other = Transition("Refund", lambda order: None, inputs=[Arcs.take("order", "Rest")], outputs=[])
    net = till(Script("fail"), tries=1, net={"tries": 3}, others=(other,))

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "transition_function"
        assert kinds(net) == ["Launched", "Failed"]
        assert Retries.tries_of(net, net.transitions[1]) == 3

    asyncio.run(go())


def test_a_firing_between_tries_holds_its_tokens_and_its_place():
    net = till(Script("fail"), tries=3)

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries
        taken = NetOperations.firings_between_tries(net)[0].tokens[0].id
        NestedNets.put(net, "Orders", [8])
        with pytest.raises(NotEnabledError, match="auto-concurrency"):
            await NetOperations.fire(net, "Charge")
        with pytest.raises(KeyError):
            NestedNets.remove(net, "Orders", taken)
        reserving = NetOperations.build([
            Place("Orders", int, [7]), Place("Paid", int),
            Transition("Charge", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("paid", "Paid")], waits_for_launch=True),
        ], exposed=True)
        reserved = await NetOperations.fire(reserving, "Charge")
        assert reserved is not None and reserved.reserved
        with pytest.raises(KeyError):
            NestedNets.remove(reserving, "Orders", 1)
        with pytest.raises(NotReservedError, match="between tries"):
            await NetOperations.launch(net, firing=firing.id)
        with pytest.raises(NotReservedError):
            await NetOperations.cancel(net, "Charge")

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_on_a_clock_that_stands_still_rests_between_tries(mode: ExecutionMode):
    net = till(Script("fail"), tries=3)

    async def go():
        summary = await Runner.run(RunContext(net, mode=mode))
        assert summary.waiting is not None and summary.waiting.words == (
            "waits for the clock: the next try of firing 1 of transition 'Charge' is due at 2026-12-14T09:00:01.000Z"
        )
        between = NetOperations.firings_between_tries(net)
        assert len(between) == 1 and between[0].next_try_at == NINE + SECOND
        assert NetOperations.next_due(net) == NINE + SECOND
        with pytest.raises(DueFirstError):
            NetOperations.advance(net, to=NINE + 2 * SECOND)
        await Runner.run(RunContext(net, mode=mode), until=NINE + 10 * SECOND)
        launched = [event for event in net.drain_events() if isinstance(event, TryLaunched)]
        assert [event.launched_at for event in launched] == [NINE + SECOND]
        assert tokens(net, "Paid") == [7]

    asyncio.run(go())


def test_a_wait_on_a_clock_that_moves_sleeps_to_the_next_try():
    source = ManualTime(NINE)
    net = till(Script("fail"), tries=3, clock=Clock.real(source))

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries
        waiting = asyncio.ensure_future(NetOperations.wait(net, [firing]))
        for _ in range(100):
            await asyncio.sleep(0)
        assert not waiting.done() and firing.between_tries, "the wait sleeps until the try is due"
        source.move_on(SECOND)
        outcomes = await asyncio.wait_for(waiting, 5)
        assert outcomes[0] is not None and outcomes[0].landed
        assert kinds(net) == ["Launched", "TryFailed", "TryLaunched", "Landed"]

    asyncio.run(go())


def test_a_try_waits_while_its_transition_is_switched_off():
    net = till(Script("fail"), tries=3)

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries
        NetOperations.switch_off(net, "Charge")
        assert NetOperations.next_due(net) is None, "a try held by its switch is due nowhere"
        NetOperations.advance(net, by=2 * SECOND)
        await NetOperations.catch_up(net)
        assert firing.between_tries
        NetOperations.switch_on(net, "Charge")
        await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.landed
        assert kinds(net) == ["Launched", "TryFailed", "Switched off", "Switched on", "TryLaunched", "Landed"]

    asyncio.run(go())


def test_an_inline_try_runs_inside_the_call_that_finds_it_due():
    net = till(Script("fail"), tries=3)

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries and firing.outcome is None
        NetOperations.advance(net)
        ended = await NetOperations.catch_up(net)
        assert ended == [firing]
        assert firing.outcome is not None and firing.outcome.landed, "landed before the call answered"

    asyncio.run(go())


def test_catch_up_hands_back_a_firing_between_tries_that_passes_its_deadline():
    net = till(
        Script("fail", "fail"),
        tries=3,
        wait_between_tries=Timings.after(100 * MILLISECOND),
        net_time_deadline=Timings.after(MILLISECOND),
    )

    async def go():
        firing = await NetOperations.fire(net, "Charge", wait=True)
        assert firing is not None and firing.between_tries
        NetOperations.advance(net, to=NINE + MILLISECOND)
        ended = await NetOperations.catch_up(net)
        assert ended == [firing]
        assert firing.outcome is not None and not firing.outcome.landed and firing.outcome.kind == "deadline_passed"
        assert tokens(net, "Orders") == [7]

    asyncio.run(go())


BETWEEN_TRIES_PAST_ITS_DEADLINE = (
    "firing 1 of transition 'Charge' had not landed by its net-time deadline, 2026-12-14T09:00:00.001Z: it was "
    "between tries, and its next try never runs"
)


def test_a_firing_between_tries_past_its_deadline_says_no_try_runs_again():
    """Nothing runs between tries, so the words say that, not that a function ended late."""
    net = till(
        Script("fail", "fail"),
        tries=3,
        wait_between_tries=Timings.after(100 * MILLISECOND),
        net_time_deadline=Timings.after(MILLISECOND),
    )

    async def go():
        firing = await NetOperations.fire(net, "Charge", wait=True)
        assert firing is not None and firing.between_tries
        NetOperations.advance(net, to=NINE + MILLISECOND)
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.error is not None
        cause = firing.outcome.error.__cause__
        assert isinstance(cause, DeadlinePassedError) and not cause.abandoned
        assert str(cause) == BETWEEN_TRIES_PAST_ITS_DEADLINE

    asyncio.run(go())


def test_a_try_that_failed_before_its_deadline_and_lands_past_it_says_no_try_runs_again():
    """A try on a thread fails before the deadline and is landed after it: the
    firing ends between tries, its next try never run."""
    net = till(
        Script("fail", "fail"),
        inline=False,
        tries=3,
        wait_between_tries=Timings.after(100 * MILLISECOND),
        net_time_deadline=Timings.after(MILLISECOND),
    )

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.outcome is None and not firing.between_tries
        await NetOperations.until_returned(net)
        NetOperations.advance(net, to=NINE + MILLISECOND)
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(cause, DeadlinePassedError) and not cause.abandoned
        assert str(cause) == BETWEEN_TRIES_PAST_ITS_DEADLINE
        assert kinds(net) == ["Launched", "TryFailed", "Failed"]

    asyncio.run(go())


def test_catch_up_hands_back_a_firing_between_tries_whose_wait_failed():
    from petritype import Parameter

    net = till(
        Script("fail"),
        tries=3,
        wait_between_tries=Timings.after(Parameter("wait")),
        net={"params": {"wait": SECOND}},
    )

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries
        NestedNets.set_param(net, "wait", -SECOND)
        ended = await NetOperations.catch_up(net)
        assert ended == [firing]
        assert firing.outcome is not None and not firing.outcome.landed and firing.outcome.kind == "net_function"
        cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(cause, ValueError) and "the wait between tries" in str(cause), "the wait's own error"
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert failed.kind == "net_function" and failed.error.startswith("ValueError: the length of the wait")
        assert "; its try had failed: " not in failed.error and firing.outcome.error is not None
        assert firing.outcome.error.later is None, "its try was told by its TryFailed as it failed"
        assert tokens(net, "Orders") == [7]

    asyncio.run(go())


def no_wait(start: datetime.datetime, number: int) -> Any:
    raise ValueError("no wait for you")


def answers_no_instant(start: datetime.datetime, number: int) -> Any:
    return "soon"


def answers_past_every_clock(start: datetime.datetime, number: int) -> Any:
    return datetime.datetime.max.replace(tzinfo=UTC)


@pytest.mark.parametrize("wait", [no_wait, answers_no_instant, answers_past_every_clock])
def test_a_wait_that_fails_leads_and_the_try_it_followed_is_told_after_it(wait: Callable[..., Any]):
    """A wait that raises, or answers no instant the clock keeps, as its try fails:
    the firing fails with the wait's error, ``"net_function"``, and the try goes on
    after it as its ``TryFailed``, which is not told, would have said, its failure the
    error's ``later``."""
    net = till(Script("fail"), tries=3, wait_between_tries=Timings.wait_function(wait))

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "net_function"
        return firing

    firing = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.error is not None
    cause, later = firing.outcome.error.__cause__, firing.outcome.error.later
    assert isinstance(cause, ValueError), "the wait's own error leads"
    assert later == LaterFailure("transition_function", later.error) and isinstance(later.error, Declined)
    assert later.later is None, "nothing failed after it in its try"
    told = [event for event in net.drain_events() if isinstance(event, (Launched, TryFailed, Failed))]
    assert [type(event).__name__ for event in told] == ["Launched", "Failed"], "no TryFailed"
    assert told[1].error == f"ValueError: {cause}; its try had failed: Declined: declined, call 1"
    assert tokens(net, "Orders") == [7]


def lands_late(source: ManualTime) -> Callable[[int], int]:
    def charge(order: int) -> int:
        source.move_on(SECOND)
        return order
    return charge


def no_tray(paid: int) -> Placement:
    raise Declined(f"no tray for {paid}")


@pytest.mark.parametrize("kind", ["transition_function", "placement_function", "timed_out"])
def test_the_try_a_failing_wait_followed_is_told_by_the_kind_its_try_failed_would_have_had(kind: str):
    source = ManualTime(NINE)
    settings: dict[str, Any] = {
        "transition_function": {"function": Script("fail")},
        "placement_function": {"function": lambda order: order, "placement_function": no_tray},
        "timed_out": {"function": lands_late(source), "real_time_limit": 0.03},
    }[kind]
    net = till(
        settings.pop("function"), clock=Clock.real(source), tries=2, wait_between_tries=Timings.wait_function(no_wait), **settings,
    )
    firing = asyncio.run(NetOperations.fire(net, "Charge"))
    assert firing is not None and firing.outcome is not None and firing.outcome.error is not None
    later = firing.outcome.error.later
    assert later is not None and later.kind == kind
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    alone = f"{type(later.error).__name__}: {later.error}"
    assert (failed.kind, failed.error) == ("net_function", f"ValueError: no wait for you; its try had failed: {alone}")
    if kind == "timed_out":
        assert alone.endswith("ran out of its real_time_limit of 0.03 s: it ended late, and its result is refused")


def told_tries(net: Net) -> tuple[TryFailed, Failed]:
    """The ``TryFailed`` and the ``Failed`` drained from ``net``, nothing else of the two."""
    told = [event for event in net.drain_events() if isinstance(event, (TryFailed, Failed))]
    assert [type(event).__name__ for event in told] == ["TryFailed", "Failed"]
    tried, failed = told
    assert isinstance(tried, TryFailed) and isinstance(failed, Failed)
    return tried, failed


@pytest.mark.parametrize("lands", ["between_tries", "past_it"])
def test_a_deadline_between_tries_leads_and_the_try_it_ended_is_told_after_it(lands: str):
    """The deadline passes while the firing waits between tries, found between them or
    as its failed try on a thread lands: the deadline leads, ``"deadline_passed"``, and
    the try goes on after it as its ``TryFailed`` told it, the outcome's ``later``, as
    after a failing wait. It was told by the deadline alone."""
    net = till(
        Script("fail", "fail"), inline=lands == "between_tries", tries=3,
        wait_between_tries=Timings.after(100 * MILLISECOND), net_time_deadline=Timings.after(MILLISECOND),
    )

    async def go() -> Any:
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None
        if lands == "past_it":
            await NetOperations.until_returned(net)
        assert firing.between_tries == (lands == "between_tries")
        NetOperations.advance(net, to=NINE + MILLISECOND)
        assert await NetOperations.catch_up(net) == [firing]
        return firing

    firing = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
    assert firing.outcome.error is not None
    cause, later = firing.outcome.error.__cause__, firing.outcome.error.later
    assert isinstance(cause, DeadlinePassedError) and str(cause) == BETWEEN_TRIES_PAST_ITS_DEADLINE, "the deadline leads"
    assert later == LaterFailure("transition_function", later.error) and isinstance(later.error, Declined)
    assert later.later is None, "nothing failed after it in its try"
    tried, failed = told_tries(net)
    assert tried.error == "Declined: declined, call 1"
    assert (failed.kind, failed.error) == (
        "deadline_passed", f"DeadlinePassedError: {BETWEEN_TRIES_PAST_ITS_DEADLINE}; its try had failed: {tried.error}",
    )
    assert tokens(net, "Orders") == [7]


@pytest.mark.parametrize("how", ["by_its_id", "in_flight"])
@pytest.mark.parametrize("kind", ["transition_function", "placement_function", "timed_out"])
def test_a_cancel_between_tries_leads_and_the_try_it_ended_is_told_after_it(kind: str, how: str):
    """A cancel by the firing's id, or of what is in flight, ends the firing between
    tries: the cancel leads, ``"cancelled"``, and the try goes on after it as its
    ``TryFailed`` told it, of its kind, the outcome's ``later``, as after a failing
    wait. It was told by the cancel alone."""
    source = ManualTime(NINE)
    settings: dict[str, Any] = {
        "transition_function": {"function": Script("fail")},
        "placement_function": {"function": lambda order: order, "placement_function": no_tray},
        "timed_out": {"function": lands_late(source), "real_time_limit": 0.03},
    }[kind]
    net = till(settings.pop("function"), clock=Clock.real(source), tries=2, **settings)

    async def go() -> Any:
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries
        if how == "by_its_id":
            assert await NetOperations.cancel(net, firing=firing.id) is firing
        else:
            assert await NetOperations.cancel_in_flight(net) == [firing]
        return firing

    firing = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.kind == "cancelled" and firing.outcome.error is not None
    later = firing.outcome.error.later
    assert later is not None and later.kind == kind and later.later is None
    tried, failed = told_tries(net)
    assert tried.kind == kind and tried.error == f"{type(later.error).__name__}: {later.error}"
    assert (failed.kind, failed.error) == (
        "cancelled", f"CancelledError: the firing was cancelled before it landed; its try had failed: {tried.error}",
    )
    assert tokens(net, "Orders") == [7]


def test_a_try_that_failed_twice_is_told_whole_after_the_cancel_between_tries():
    """The try a cancel between tries ends failed twice, a write refused and then its
    function: both follow the cancel, as its ``TryFailed`` told them, the second the
    ``later`` of the first."""
    unit = NetOperations.build([Place("Orders In", str, ["Order"], port=True), Place("Notes", str)], template="Unit")

    def charge(order: int, field: Net) -> int:
        try:
            NestedNets.put(field, "Notes", ["Forged"])
        except HeldByFiringError:
            pass  # refused, since its firing only reads the field: it goes on
        raise Declined(f"declined, order {order}")

    net = NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int), Place("Field", Net, [unit], nested=True),
        Transition(
            "Charge", charge, inputs=[Arcs.take("order", "Orders"), Arcs.read("field", "Field")],
            outputs=[Arcs.output("paid", "Paid")], inline=True, tries=2,
        ),
    ], clock=Clock.simulated(NINE), record_events=True, exposed=True)

    async def go() -> Any:
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries
        assert await NetOperations.cancel(net, firing=firing.id) is firing
        return firing

    firing = asyncio.run(go())
    assert firing.outcome is not None and firing.outcome.error is not None
    later = firing.outcome.error.later
    assert later is not None and isinstance(later.error, HeldByFiringError), "the refused write first"
    assert later.later is not None and isinstance(later.later.error, Declined), "then the function's own failure"
    tried, failed = told_tries(net)
    assert tried.error.startswith("HeldByFiringError: ")
    assert tried.error.endswith("; then its transition function failed: Declined: declined, order 7")
    assert failed.error == f"CancelledError: the firing was cancelled before it landed; its try had failed: {tried.error}"


def test_a_net_inside_takes_no_tries_from_the_net_around():
    inner = till(Script("fail"))
    around = NetOperations.build([
        Place("Tills", Net, [inner], nested=True),
        Place("Rest", int),
        Transition("Refund", lambda order: None, inputs=[Arcs.take("order", "Rest")], outputs=[]),
    ], tries=5, exposed=True)

    async def go():
        held = tokens(around, "Tills")[0]
        assert Retries.tries_of(held, held.transitions[0]) == 1
        firing = await NetOperations.fire(around)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "transition_function"
        assert kinds(held) == ["Launched", "Failed"]

    asyncio.run(go())


def test_declarations_that_cannot_hold_are_refused_at_build():
    with pytest.raises(ValueError, match="tries come to 1"):
        till(Script(), wait_between_tries=Timings.after(SECOND))
    with pytest.raises(ValueError, match="tries come to 1"):
        till(Script(), tries=1, wait_between_tries=Timings.after(SECOND), net={"tries": 3})
    with pytest.raises(ValueError, match="none of its transitions"):
        till(Script(), net={"wait_between_tries": Timings.after(SECOND)})
    with pytest.raises(ValueError, match="whole number, 1 or more"):
        till(Script(), tries=0)
    with pytest.raises(ValueError, match="whole number, 1 or more"):
        till(Script(), net={"tries": 0})
    with pytest.raises(ValueError, match="only a wait between tries"):
        till(Script(), timing=Timings.doubling(SECOND))
    with pytest.raises(ValueError, match="only a wait between tries"):
        till(Script(), net_time_deadline=Timings.doubling(SECOND))
    with pytest.raises(ValueError, match="only a wait between tries"):
        till(Script(), timing=Timings.wait_function(lambda start, number: start, name="later"))
    with pytest.raises(ValueError, match="handed one instant"):
        till(Script(), tries=2, wait_between_tries=Timings.function(lambda start: start, name="later"))
    with pytest.raises(TypeError, match="bare function"):
        till(Script(), tries=2, wait_between_tries=lambda start, number: start)


def test_a_retry_is_handed_the_carried_net_as_the_first_try_was():
    seen: list[list[int]] = []

    def garage() -> Net:
        return NetOperations.build([Place("Bays", int, [1], port=True)], template="Garage", exposed=True)

    def park(garage: Net) -> PassOn:
        seen.append(list(garage.place("Bays").tokens))
        NestedNets.put(garage, "Bays", [len(seen) + 1])
        if len(seen) == 1:
            raise Declined("the first try fails after its write")
        return PassOn(garage)

    depot = NetOperations.build([
        Place("Garages", Net, [garage()], nested=True, stepping="passive"),
        Transition("Park", park, inline=True, tries=2, wait_between_tries=Timings.after(datetime.timedelta(0)),
                   inputs=[Arcs.take("garage", "Garages", reaches=("Bays",))],
                   outputs=[Arcs.output("garage", "Garages", passes_on="garage")]),
    ], exposed=True, clock=Clock.simulated(NINE))

    async def go():
        firing = await NetOperations.fire(depot, "Park")
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert seen == [[1], [1]], "the second try is handed the net as the first was"
        assert tokens(tokens(depot, "Garages")[0], "Bays") == [1, 3]

    asyncio.run(go())


# --- beyond the examples -------------------------------------------------------------------------------------


def test_doubling_waits_twice_as_long_after_each_try():
    net = till(Script("fail", "fail", "fail"), tries=4, wait_between_tries=Timings.doubling(2 * SECOND))

    async def go():
        await NetOperations.fire(net, "Charge")
        for _ in range(3):
            NetOperations.advance(net)
            await NetOperations.catch_up(net)
        waits = [event.next_try_at for event in net.drain_events() if isinstance(event, TryFailed)]
        assert waits == [NINE + 2 * SECOND, NINE + 6 * SECOND, NINE + 14 * SECOND]

    asyncio.run(go())


def test_a_designers_wait_is_handed_the_start_the_number_and_its_parameters():
    asked: list[tuple[datetime.datetime, int, int]] = []

    def backing_off(start: datetime.datetime, number: int, pause: int) -> datetime.datetime:
        asked.append((start, number, pause))
        return start + number * pause * SECOND

    net = till(
        Script("fail", "fail"), tries=3, wait_between_tries=Timings.wait_function(backing_off),
        net={"params": {"pause": 5}},
    )

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.next_try_at == NINE + 5 * SECOND
        NetParams.set(net, "pause", 2)
        assert firing.next_try_at == NINE + 2 * SECOND, "worked out again from the same start"
        NetOperations.advance(net)
        await NetOperations.catch_up(net)
        assert asked == [(NINE, 1, 5), (NINE, 1, 2), (NINE + 2 * SECOND, 2, 2)]

    asyncio.run(go())


def test_a_wait_that_fails_fails_the_firing_as_its_transition_function():
    def broken(start: datetime.datetime, number: int) -> Any:
        return "soon"

    net = till(Script("fail"), tries=3, wait_between_tries=Timings.wait_function(broken))

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "net_function"
        assert "next try is due" in str(firing.outcome.error.__cause__ if firing.outcome.error else "")
        assert kinds(net) == ["Launched", "Failed"]
        assert tokens(net, "Orders") == [7]

    asyncio.run(go())


def test_the_settings_are_resolved_each_on_its_own():
    net = till(Script(), tries=2, net={"tries": 3, "switched_off_when_failed": True,
                                       "wait_between_tries": Timings.after(SECOND)})
    charge = net.transitions[0]
    assert Retries.tries_of(net, charge) == 2
    assert Retries.wait_of(net, charge).words() == "after 1s"
    assert Retries.switched_off_when_failed(net, charge)
    plain = till(Script())
    assert Retries.wait_of(plain, plain.transitions[0]) == Timings.doubling(SECOND)
    assert not Retries.switched_off_when_failed(plain, plain.transitions[0])


def test_a_clock_is_not_changed_while_a_firing_is_between_tries():
    net = till(Script("fail"), tries=3)

    async def go():
        await NetOperations.fire(net, "Charge")
        with pytest.raises(HeldByFiringError, match="between tries"):
            NetOperations.set_clock(net, Clock.simulated(NINE))

    asyncio.run(go())


def test_a_firing_between_tries_is_cancelled_with_its_nets_firings():
    net = till(Script("fail"), tries=3)

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.between_tries
        cancelled = await NetOperations.cancel_in_flight(net)
        assert cancelled == [firing] and firing.outcome is not None and firing.outcome.kind == "cancelled"
        assert tokens(net, "Orders") == [7]

    asyncio.run(go())


def test_the_wait_between_tries_is_drawn():
    assert Timings.after(datetime.timedelta(0)).wait_words() == "at once"
    assert Timings.after(30 * SECOND).wait_words() == "waits 30s"
    assert Timings.doubling(SECOND).wait_words() == "waits 1s doubling"
    assert Timings.every(datetime.timedelta(minutes=5)).wait_words() == "waits until every 5min"
    assert Timings.daily_at("08:00", "+01:00").wait_words() == "waits until daily at 08:00 +01:00"
    assert Timings.wait_function(lambda start, number: start, name="backing_off").wait_words() == "waits backing_off"


def test_a_net_parameter_of_the_wait_between_tries_is_drawn_in_angle_brackets():
    from petritype import Parameter

    assert Timings.after(Parameter("pause")).wait_words() == "waits <pause>"
    assert Timings.doubling(Parameter("pause")).wait_words() == "waits <pause> doubling"
    assert Timings.every(Parameter("cadence")).wait_words() == "waits until every <cadence>"
    assert Timings.daily_at(Parameter("time"), "+01:00").wait_words() == "waits until daily at <time> +01:00"
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel

    net = till(Script(), tries=3, wait_between_tries=Timings.after(Parameter("pause")), net={"params": {"pause": SECOND}})
    *rows, function = [row for row, _what in NodeLabel.transition_rows(net.transitions[0])]
    assert rows == ["Charge", "tries 3, waits <pause>"] and function.startswith("(")


def test_the_transitions_box_draws_its_tries_and_its_switch_as_its_net_resolves_them():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    other = Transition("Refund", lambda order: None, inputs=[Arcs.take("order", "Rest")], outputs=[],
                       tries=1, switched_off_when_failed=True)
    net = till(Script(), net={"tries": 3}, others=(other,), wait_between_tries=Timings.after(30 * SECOND))
    graph = RustworkxGraph.from_net(net)
    failing = graph.attrs["failing"]
    labels = {
        node.name: SimpleGraphvizVisualization.flow_node_attr_fn(node, failing=failing)["label"]
        for node in graph.nodes() if isinstance(node, Transition)
    }
    assert "tries 3, waits 30s" in labels["Charge"] and "switched off when failed" not in labels["Charge"]
    assert "tries 1" not in labels["Refund"] and "\nswitched off when failed\n" in labels["Refund"]
    plain = till(Script(), tries=2)
    graph = RustworkxGraph.from_net(plain)
    label = SimpleGraphvizVisualization.flow_node_attr_fn(plain.transitions[0], failing=graph.attrs["failing"])["label"]
    assert "tries 2, waits 1s doubling" in label


def test_a_due_try_does_not_launch_inside_a_port_held_subnet():
    from petritype import Port, SubnetHeldError, SubnetPlace

    script = Script("fail", "charge")
    inner = NetOperations.build(
        [
            Place("In", int, [7], port=True),
            Place("Out", int, port=True),
            Transition(
                "Work",
                script,
                inputs=[Arcs.take("order", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
                tries=2,
                wait_between_tries=Timings.after(SECOND),
            ),
        ],
        exposed=True,
    )
    outer = NetOperations.build(
        [
            Place("Gate", int, [1]),
            SubnetPlace("Sub", inner),
            Transition(
                "Hold",
                lambda x: x,
                inputs=[Arcs.take("x", "Gate")],
                outputs=[Arcs.output("y", Port("Sub", "In"))],
                inline=True,
                waits_for_launch=True,
            ),
        ],
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )

    async def go():
        inner_firing = await NetOperations.fire(inner, "Work")
        assert inner_firing is not None and inner_firing.between_tries
        hold = await NetOperations.fire(outer, "Hold")
        assert hold is not None and hold.reserved

        summary = await Runner.run(RunContext(outer, strict=True), until=NINE + 2 * SECOND)
        assert not summary.quiesced
        assert inner_firing.between_tries and len(script.handed) == 1
        assert NetOperations.now(outer) == NINE + SECOND

        # A catch-up of the net around does not launch it either, and one of the held subnet is refused.
        assert await NetOperations.catch_up(outer) == []
        with pytest.raises(SubnetHeldError):
            await NetOperations.catch_up(inner)
        assert inner_firing.between_tries and len(script.handed) == 1

        # The launch looked for tries due before its own firing let go of the port; the next call finds it.
        await NetOperations.launch(outer, firing=hold.id)
        assert inner_firing.between_tries and len(script.handed) == 1
        assert await NetOperations.catch_up(inner) == [inner_firing]
        assert inner_firing.outcome is not None and inner_firing.outcome.landed
        assert len(script.handed) == 2

    asyncio.run(go())


def test_a_due_try_does_not_launch_inside_a_carried_net_read_by_a_firing():
    script = Script("fail", "charge")
    inner = NetOperations.build(
        [
            Place("In", int, [7]),
            Place("Out", int),
            Transition(
                "Work",
                script,
                inputs=[Arcs.take("order", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
                tries=2,
                wait_between_tries=Timings.after(SECOND),
            ),
        ],
        exposed=True,
    )
    outer = NetOperations.build(
        [
            Place("Carriers", Net, [inner], nested=True),
            Place("Done", int),
            Transition(
                "Peek",
                lambda c: 1,
                inputs=[Arcs.read("c", "Carriers")],
                outputs=[Arcs.output("out", "Done")],
                inline=True,
                waits_for_launch=True,
            ),
        ],
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )

    async def go():
        inner_firing = await NetOperations.fire(inner, "Work")
        assert inner_firing is not None and inner_firing.between_tries
        peek = await NetOperations.fire(outer, "Peek")
        assert peek is not None and peek.reserved

        summary = await Runner.run(RunContext(outer, strict=True), until=NINE + 2 * SECOND)
        assert not summary.quiesced
        assert inner_firing.between_tries and len(script.handed) == 1
        assert NetOperations.now(outer) == NINE + SECOND

        # The launch looked for tries due before its own firing stopped reading the net; the next call finds it.
        await NetOperations.launch(outer, firing=peek.id)
        assert inner_firing.between_tries and len(script.handed) == 1
        assert await NetOperations.catch_up(inner) == [inner_firing]
        assert inner_firing.outcome is not None and inner_firing.outcome.landed
        assert len(script.handed) == 2

    asyncio.run(go())


def test_a_run_launches_a_due_try_inside_a_passive_subnet_and_fails_one_past_its_deadline():
    from petritype import SubnetPlace

    script = Script("fail", "charge")
    inner = NetOperations.build(
        [
            Place("In", int, [7]),
            Place("Out", int),
            Transition(
                "Work",
                script,
                inputs=[Arcs.take("order", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
                tries=2,
                wait_between_tries=Timings.after(SECOND),
            ),
        ],
        exposed=True,
    )
    outer = NetOperations.build(
        [SubnetPlace("Sub", inner, stepping="passive")],
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )

    async def go():
        inner_firing = await NetOperations.fire(inner, "Work")
        assert inner_firing is not None and inner_firing.between_tries

        # The run fires nothing in the passive subnet, but its try is the firing carrying on.
        summary = await Runner.run(RunContext(outer, strict=True), until=NINE + 2 * SECOND)
        assert summary.quiesced and summary.counts.landed == 1
        assert inner_firing.outcome is not None and inner_firing.outcome.landed and len(script.handed) == 2
        assert NetOperations.now(outer) == NINE + 2 * SECOND

    asyncio.run(go())

    # A passed deadline inside a passive subnet still fails during a run on the outer net.
    deadline_inner = NetOperations.build(
        [
            Place("In", int, [7]),
            Place("Out", int),
            Transition(
                "Work",
                Script("fail", "charge"),
                inputs=[Arcs.take("order", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
                tries=2,
                wait_between_tries=Timings.after(2 * SECOND),
                net_time_deadline=Timings.after(SECOND),
            ),
        ],
        exposed=True,
    )
    deadline_outer = NetOperations.build(
        [SubnetPlace("Sub", deadline_inner, stepping="passive")],
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )

    async def go_deadline():
        inner_firing = await NetOperations.fire(deadline_inner, "Work")
        assert inner_firing is not None and inner_firing.between_tries
        with pytest.raises(TransitionFailedError):
            await Runner.run(RunContext(deadline_outer, strict=True), until=NINE + 2 * SECOND)
        assert inner_firing.outcome is not None and inner_firing.outcome.kind == "deadline_passed"

    asyncio.run(go_deadline())


def test_a_try_past_both_real_time_limit_and_net_time_deadline_fails_as_deadline_passed():
    # Top-level catch_up when both limits have passed on a threaded try.
    source = ManualTime(NINE)
    gate = Gate(source, 2 * SECOND)
    net = till(
        gate,
        clock=Clock.simulated(NINE, rate=0, source=source),
        inline=False,
        tries=3,
        wait_between_tries=Timings.after(500 * MILLISECOND),
        real_time_limit=1.0,
        net_time_deadline=Timings.after(3 * SECOND),
    )

    async def go_catch_up():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None
        assert gate.entered.acquire(timeout=5)
        NetOperations.advance(net, to=NINE + 3 * SECOND)
        ended = await NetOperations.catch_up(net)
        assert ended == [firing]
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        events = net.drain_events()
        assert [type(e).__name__ for e in events if isinstance(e, (Launched, TryFailed, TryLaunched, Landed, Failed))] == [
            "Launched", "TryFailed", "Failed",
        ]
        try_failed = next(e for e in events if isinstance(e, TryFailed))
        assert try_failed.kind == "timed_out"
        gate.open.set()
        await NetOperations.until_returned(net)

    asyncio.run(go_catch_up())


def test_cancel_in_flight_fails_a_try_past_both_limits_as_deadline_passed():
    source = ManualTime(NINE)
    gate = Gate(source, 2 * SECOND)
    net = till(
        gate,
        clock=Clock.simulated(NINE, rate=0, source=source),
        inline=False,
        tries=3,
        wait_between_tries=Timings.after(500 * MILLISECOND),
        real_time_limit=1.0,
        net_time_deadline=Timings.after(3 * SECOND),
    )

    async def go_cancel():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None
        assert gate.entered.acquire(timeout=5)
        NetOperations.advance(net, to=NINE + 3 * SECOND)
        assert await NetOperations.cancel_in_flight(net) == [firing], "failed as the cancel looked"
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        assert kinds(net) == ["Launched", "TryFailed", "Failed"]
        gate.open.set()
        await NetOperations.until_returned(net)

    asyncio.run(go_cancel())


def test_unnamed_fire_on_outer_net_does_not_strand_nested_firing_between_tries():
    from petritype import SubnetPlace

    source = ManualTime(NINE)

    def slow_inner(order: int) -> int:
        source.move_on(3 * SECOND)
        return order

    inner = NetOperations.build(
        [
            Place("In", int, [7]),
            Place("Out", int),
            Transition(
                "Work",
                slow_inner,
                inputs=[Arcs.take("order", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
                tries=3,
                wait_between_tries=Timings.after(500 * MILLISECOND),
                real_time_limit=1.0,
                net_time_deadline=Timings.after(3 * SECOND),
            ),
        ],
        exposed=True,
    )
    outer = NetOperations.build(
        [SubnetPlace("Sub", inner)],
        clock=Clock.simulated(NINE, rate=1, source=source),
        exposed=True,
    )

    async def go_nested():
        firing = await NetOperations.fire(outer)
        assert firing is not None
        assert not firing.between_tries
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        assert tokens(inner, "In") == [7]

    asyncio.run(go_nested())

    # Unnamed fire(outer) on an inline inner transition with wait after(0) tries again in the same call.
    retry_inner = NetOperations.build(
        [
            Place("In", int, [7]),
            Place("Out", int),
            Transition(
                "Work",
                Script("fail", "charge"),
                inputs=[Arcs.take("order", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
                tries=2,
                wait_between_tries=Timings.after(datetime.timedelta(0)),
            ),
        ],
        exposed=True,
    )
    retry_outer = NetOperations.build(
        [SubnetPlace("Sub", retry_inner)],
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )

    async def go_retry_nested():
        firing = await NetOperations.fire(retry_outer)
        assert firing is not None
        assert not firing.between_tries
        assert firing.outcome is not None and firing.outcome.landed
        assert tokens(retry_inner, "Out") == [7]

    asyncio.run(go_retry_nested())


def test_cancelling_between_tries_while_abandoned_try_runs_keeps_timed_out_reason_and_holds_token():
    source = ManualTime(NINE)
    gate = Gate(source, 2 * SECOND)
    net = till(
        gate,
        orders=(7, 8),
        clock=Clock.simulated(NINE, rate=0, source=source),
        inline=False,
        tries=3,
        wait_between_tries=Timings.after(5 * SECOND),
        real_time_limit=1.0,
        auto_concurrency=2,
    )

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None
        assert gate.entered.acquire(timeout=5)
        assert await NetOperations.catch_up(net) == []
        assert firing.between_tries

        # Cancel from between_tries while try 1 is still running: token 7 returns, stays held, and
        # the refusal explains it was abandoned when its firing ran out of time (not when cancelled).
        cancelled = await NetOperations.cancel_in_flight(net)
        assert cancelled == [firing]
        assert tokens(net, "Orders") == [7, 8]
        tid = net.place("Orders")._token_ids[0]
        assert len(NetOperations.token_held_by(net, "Orders", tid)) == 1
        with pytest.raises(HeldByFiringError, match="abandoned when its firing ran out of time"):
            NestedNets.remove(net, "Orders", tid)

        # Once try 1 returns, token 7 is free again and cached answers stay consistent.
        gate.open.set()
        await NetOperations.until_returned(net)
        await NetOperations.catch_up(net)
        assert NetOperations.token_held_by(net, "Orders", tid) == ()
        assert NestedNets.remove(net, "Orders", tid) == 7

    asyncio.run(go())


def test_a_taken_carried_net_stays_held_while_between_tries_after_an_abandoned_try():
    source = ManualTime(NINE)
    gate = Gate(source, 2 * SECOND)
    carrier = NetOperations.build([Place("Box", int, [1])], exposed=True)

    def handle_carrier(box: Net, firing: FiringInfo) -> PassOn:
        gate(1, firing)
        return PassOn(box)

    outer = NetOperations.build(
        [
            Place("Bay", Net, [carrier], nested=True),
            Place("Done", Net, nested=True),
            Transition(
                "Ship",
                handle_carrier,
                inputs=[Arcs.take("box", "Bay")],
                outputs=[Arcs.output("box", "Done", passes_on="box")],
                inline=False,
                tries=3,
                wait_between_tries=Timings.after(5 * SECOND),
                real_time_limit=1.0,
            ),
        ],
        clock=Clock.simulated(NINE, rate=0, source=source),
        exposed=True,
    )

    async def go():
        firing = await NetOperations.fire(outer, "Ship")
        assert firing is not None
        assert gate.entered.acquire(timeout=5)
        assert await NetOperations.catch_up(outer) == []
        assert firing.between_tries

        # While try 1 is still abandoned and the firing sits between tries, carrier is still held.
        holders = NetOperations.net_held_by(carrier)
        assert len(holders) == 1 and holders[0].firing == firing.id and holders[0].between_tries
        with pytest.raises(HeldByFiringError):
            NestedNets.put(carrier, "Box", [2])

        # Once try 1 returns (still between tries), carrier remains held until the firing ends.
        gate.open.set()
        await NetOperations.until_returned(outer)
        await NetOperations.catch_up(outer)
        assert firing.between_tries
        holders = NetOperations.net_held_by(carrier)
        assert len(holders) == 1 and holders[0].firing == firing.id and holders[0].between_tries
        with pytest.raises(HeldByFiringError):
            NestedNets.put(carrier, "Box", [2])

        await NetOperations.cancel_in_flight(outer)
        assert NetOperations.net_held_by(carrier) == ()

    asyncio.run(go())


def test_cancel_in_flight_descends_into_subnet_and_carried_net_with_only_between_tries():
    from petritype import SubnetPlace

    sub = NetOperations.build(
        [
            Place("In", int, [1]),
            Place("Out", int),
            Transition(
                "Work",
                Script("fail"),
                inputs=[Arcs.take("order", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
                tries=2,
                wait_between_tries=Timings.after(SECOND),
            ),
        ],
        exposed=True,
    )
    carried = NetOperations.build(
        [
            Place("In", int, [2]),
            Place("Out", int),
            Transition(
                "Work",
                Script("fail"),
                inputs=[Arcs.take("order", "In")],
                outputs=[Arcs.output("out", "Out")],
                inline=True,
                tries=2,
                wait_between_tries=Timings.after(SECOND),
            ),
        ],
        exposed=True,
    )
    outer = NetOperations.build(
        [
            SubnetPlace("Sub", sub),
            Place("Bag", Net, [carried], nested=True),
        ],
        clock=Clock.simulated(NINE, rate=0),
        exposed=True,
    )

    async def go():
        f_sub = await NetOperations.fire(sub, "Work")
        f_carried = await NetOperations.fire(carried, "Work")
        assert f_sub is not None and f_sub.between_tries
        assert f_carried is not None and f_carried.between_tries
        cancelled = await NetOperations.cancel_in_flight(outer)
        assert len(cancelled) == 2
        assert f_sub.outcome is not None and f_sub.outcome.kind == "cancelled"
        assert f_carried.outcome is not None and f_carried.outcome.kind == "cancelled"
        assert tokens(sub, "In") == [1] and tokens(carried, "In") == [2]

    asyncio.run(go())


CALLS = ["catch up", "sequential run", "concurrent run"]


async def lands_due_tries(net: Net, call: str) -> None:
    """A call on ``net`` that launches the tries due: a catch-up, or a run in either mode."""
    if call == "catch up":
        await NetOperations.catch_up(net)
        return
    mode = ExecutionMode.SEQUENTIAL if call == "sequential run" else ExecutionMode.CONCURRENT
    await Runner.run(RunContext(net, mode=mode), until=NINE + 5 * SECOND)


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
def test_an_observer_that_stops_at_a_try_launched_raises_once_the_launch_is_whole(inline: bool, call: str):
    """As at a first launch: an observer attached with ``stop_on_failure`` that raises
    as it is told ``TryLaunched`` stops nothing. The try starts, an inline one lands,
    and the error goes on out of the call; one on a thread lands at a later call."""
    script = Script("fail")
    called_again = threading.Event()

    def charge(order: int) -> int:
        try:
            return script(order)
        finally:
            if len(script.handed) == 2:
                called_again.set()

    net = till(charge, tries=2, inline=inline)

    def fail_at_try(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, TryLaunched):
            raise KeyError("seen")

    async def go():
        firing = await NetOperations.fire(net, "Charge", wait=not inline)
        assert firing is not None and firing.between_tries
        NetOperations.observe(net, fail_at_try, stop_on_failure=True)
        NetOperations.advance(net)
        with pytest.raises(KeyError, match="seen"):
            await lands_due_tries(net, call)
        assert not firing.between_tries and firing.try_number == 2
        assert await asyncio.to_thread(called_again.wait, 5), "the try started"
        await NetOperations.wait(net, [firing])
        assert firing.outcome is not None and firing.outcome.landed
        assert script.handed == [7, 7] and tokens(net, "Paid") == [7] and net.observer_failures == 1

    asyncio.run(go())


class CopiedOnce:
    """An order whose copy raises from the second on: the first try is handed one,
    the next try cannot be."""

    def __init__(self, number: int) -> None:
        self.number = number
        self.copies = 0

    def __deepcopy__(self, memo: dict) -> "CopiedOnce":
        self.copies += 1
        if self.copies > 1:
            raise RuntimeError("this order cannot be copied again")
        return CopiedOnce(self.number)


def fragile_till(script: Script, inline: bool) -> Net:
    """``Till`` whose orders, 7 and 8, are copied once only; ``Refund`` takes 9 from
    ``Rest``, inline."""
    return NetOperations.build([
        Place("Orders", CopiedOnce, [CopiedOnce(7), CopiedOnce(8)]), Place("Paid", int), Place("Rest", int, [9]),
        Transition(
            "Charge", lambda order: script(order.number), inputs=[Arcs.take("order", "Orders")],
            outputs=[Arcs.output("paid", "Paid")], inline=inline, tries=2,
        ),
        Transition("Refund", lambda order: None, inputs=[Arcs.take("order", "Rest")], outputs=[], inline=True),
    ], clock=Clock.simulated(NINE), record_events=True, exposed=True)


def failed_at_the_copy(net: Net, firing: Any, orders: list, ids: list) -> None:
    """The firing failed as its second try launched, of kind ``token_copy``, with the
    copy's error, told as any failure is, then the try it last failed, as its
    ``TryFailed`` told it, as after a deadline or a cancel between tries; its order is
    back where it stood."""
    assert firing.outcome is not None and not firing.outcome.landed and firing.outcome.kind == "token_copy"
    assert firing.try_number == 1, "the second try never launched"
    cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
    assert isinstance(cause, RuntimeError) and str(cause) == "this order cannot be copied again"
    later = firing.outcome.error.later if firing.outcome.error is not None else None
    assert later is not None and later.kind == "transition_function" and later.later is None
    assert isinstance(later.error, Declined) and str(later.error) == "declined, call 1", "the try it last failed"
    assert cause.__notes__ == [
        f"Try 2 of firing {firing.id} of transition 'Charge' did not launch: copying the token {ids[0]} of place "
        f"'Orders', which its arc 'order' takes, raised this, so the firing failed and every token it took went back."
    ]
    assert tokens(net, "Orders") == orders and net.place("Orders").token_ids == ids, "back where it stood"
    told = [
        event for event in net.drain_events()
        if isinstance(event, (Launched, TryFailed, TryLaunched, Landed, Failed)) and event.transition == "Charge"
    ]
    assert [type(event).__name__ for event in told] == ["Launched", "TryFailed", "Failed"]
    tried, failed = told[1:]
    assert isinstance(tried, TryFailed) and tried.error == "Declined: declined, call 1"
    assert isinstance(failed, Failed) and failed.kind == "token_copy"
    assert failed.error == f"RuntimeError: this order cannot be copied again; its try had failed: {tried.error}"
    counts = FiringCounts.of_transition(net, "Charge")
    assert (counts.launched, counts.landed, counts.failed) == (1, 0, 1)


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
def test_a_copy_that_raises_at_a_tries_launch_fails_the_firing_at_a_fire_that_finds_it_due(inline: bool):
    script = Script("fail")
    net = fragile_till(script, inline)
    orders, ids = tokens(net, "Orders"), net.place("Orders").token_ids

    async def go():
        firing = await NetOperations.fire(net, "Charge", wait=not inline)
        assert firing is not None and firing.between_tries
        NetOperations.advance(net)
        refund = await NetOperations.fire(net, "Refund")
        assert refund is not None and refund.outcome is not None and refund.outcome.landed, "the fire goes on"
        failed_at_the_copy(net, firing, orders, ids)
        assert script.handed == [7] and tokens(net, "Paid") == []

    asyncio.run(go())


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
@pytest.mark.parametrize("mode", MODES)
def test_a_copy_that_raises_at_a_tries_launch_fails_the_firing_and_ends_a_run(mode: ExecutionMode, inline: bool):
    script = Script("fail")
    net = fragile_till(script, inline)
    orders, ids = tokens(net, "Orders"), net.place("Orders").token_ids

    async def go():
        firing = await NetOperations.fire(net, "Charge", wait=not inline)
        assert firing is not None and firing.between_tries
        with pytest.raises(TransitionFailedError) as raised:
            await Runner.run(RunContext(net, mode=mode), until=NINE + 5 * SECOND)
        assert isinstance(raised.value.__cause__, RuntimeError), "the run ends with the firing's failure"
        failed_at_the_copy(net, firing, orders, ids)
        assert script.handed == [7] and tokens(net, "Paid") == []

    asyncio.run(go())
