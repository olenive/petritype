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
still or read a source moved by hand, and bodies wait on gates."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, DueFirstError, ExecutionMode, Failed, FiringCounts, FiringInfo, FunctionStillRunningError,
    HeldByBodyError, Landed, Launched, ManualTime, Net,
    NetOperations, NotEnabledError, NotReservedError, PassOn, Place, Results, RunContext, Runner, Switched,
    Timings, Transition, TransitionFailedError, TryFailed, TryLaunched,
)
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
    """``Charge``'s body: each call does what the script says next, ``"fail"`` raising
    ``Declined`` and anything else charging the order; past its end it charges. Notes
    what each call was handed."""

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
    body: Callable[..., Any], *, clock: Optional[Clock] = None, orders: tuple[int, ...] = (7,), inline: bool = True,
    net: Optional[dict[str, Any]] = None, others: tuple[Transition, ...] = (), **charge: Any,
) -> Net:
    """``Till``: ``Charge`` takes one order from ``Orders`` and puts it in ``Paid``,
    declaring ``charge``; the net declares ``net``; on a clock that stands still at
    nine unless given. Its events are kept."""
    return NetOperations.build([
        Place("Orders", int, list(orders)), Place("Paid", int), Place("Rest", int),
        Transition(
            "Charge", body, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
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
        assert not firing.outcome.landed and firing.outcome.kind == "body"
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
        assert (failed.firing, failed.try_number, failed.kind) == (firing.id, 1, "body")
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
        assert isinstance(last, Failed) and last.kind == "body" and "declined, call 3" in last.error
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
    """A body on a thread that, at its first call, moves the net's source of real time
    past its limit and waits until the test opens the gate; later calls return at once.
    Notes the real time each call had left."""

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
        source.move_on(2 * SECOND)  # both run past their limits, begun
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
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "body"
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
        assert summary.waiting is not None and "try again" in summary.waiting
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
        assert firing.outcome is not None and not firing.outcome.landed and firing.outcome.kind == "body"
        assert tokens(net, "Orders") == [7]

    asyncio.run(go())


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
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "body"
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


def test_a_wait_that_fails_fails_the_firing_as_its_body():
    def broken(start: datetime.datetime, number: int) -> Any:
        return "soon"

    net = till(Script("fail"), tries=3, wait_between_tries=Timings.wait_function(broken))

    async def go():
        firing = await NetOperations.fire(net, "Charge")
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "body"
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
        with pytest.raises(HeldByBodyError, match="between tries"):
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
