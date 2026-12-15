"""A body that has not begun when its firing ends never runs, and nothing is
abandoned. A launched firing's body begins on its thread, or as its task, a moment
after the launch. A firing that ends in that gap (cancelled, past its real-time
limit, past its deadline on the net's clock, or with its net's firings) fails as it
would otherwise, its tokens back in their places and free at once, while its body is
never called, no abandoned function is listed or told, and the net launches again at
once. A body that has begun runs on, abandoned, as before.

Bodies on threads are held back from beginning by a gate on their threads
(``HeldStarts``), and an async body by a gate on its task, so no assertion depends on
timing. An inline body runs within its launch, so there is no gap for it."""

import asyncio
import datetime
import threading
from typing import Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, BodyThreads, Clock, DeadlinePassedError, EnablingDegrees, ExecutionMode, Failed, Firing,
    FiringInfo, FunctionReturned, FunctionStillRunningError, ManualTime, Net, NetOperations, Place, RunContext, Runner,
    TimedOutError, Timings, Transition,
)
from firing_helpers import land_in_flight

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]


class HeldStarts:
    """A gate on the threads bodies run on: each thread handed a body waits until the
    test opens the gate before it goes on to the body, so that the body's firing can
    end before it begins. ``gone_on`` counts the threads that have gone on."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.open = threading.Event()
        self.gone_on = threading.Semaphore(0)
        hand = BodyThreads.hand

        def held(thread, run) -> None:
            def after_the_gate() -> None:
                try:
                    assert self.open.wait(5), "the test never opened the gate"
                    run()
                finally:
                    self.gone_on.release()

            hand(thread, after_the_gate)

        monkeypatch.setattr(BodyThreads, "hand", staticmethod(held))

    async def let_through(self, count: int) -> None:
        """Open the gate, and wait until ``count`` held threads have gone on."""
        self.open.set()
        for _ in range(count):
            assert await asyncio.to_thread(self.gone_on.acquire, True, 5), "a held thread never went on"


class Body:
    """A body that notes each firing it is called for and says it has begun, then
    returns, or, with ``hold``, waits until the test lets it go."""

    def __init__(self, hold: bool = False) -> None:
        self.called: list[int] = []
        self.begun = threading.Semaphore(0)
        self.hold = hold
        self.go = threading.Event()

    def work(self, x: int, tool: str, firing: FiringInfo) -> int:
        self.called.append(firing.id)
        self.begun.release()
        if self.hold:
            assert self.go.wait(5), "the test never let the body go"
        return x

    async def has_begun(self) -> None:
        assert await asyncio.to_thread(self.begun.acquire, True, 5), "the body never began"


def workshop(body, clock: Optional[Clock] = None, **work) -> Net:
    """``Work`` takes the job in ``Jobs`` and reads the tool in ``Tools``;
    ``Store`` takes the tool."""
    return NetOperations.build([
        Place("Jobs", int, [1]), Place("Tools", str, ["hammer"]), Place("Done", int), Place("Stored", str),
        Transition("Work", body, inputs=[Arcs.take("x", "Jobs"), Arcs.read("tool", "Tools")],
                   outputs=[Arcs.output("y", "Done")], **work),
        Transition("Store", lambda tool: tool, inputs=[Arcs.take("tool", "Tools")], outputs=[Arcs.output("t", "Stored")],
                   inline=True),
    ], clock=clock or Clock.real(), record_events=True)


def hold_the_first_task(gate: asyncio.Event, held: list[asyncio.Task], *, lets_a_cancel_through: bool = False):
    """A task factory for the running loop: the first task made, a body's, waits at
    ``gate`` before it begins and is kept in ``held``; any other is made as usual. A
    gate that ``lets_a_cancel_through`` goes on to the body when the task is cancelled
    there, rather than stop."""

    def factory(loop, coro, **kwargs):
        if held:
            return asyncio.Task(coro, loop=loop, **kwargs)

        async def after_the_gate():
            try:
                await gate.wait()
            except asyncio.CancelledError:
                if not lets_a_cancel_through:
                    coro.close()
                    raise
            return await coro

        task = asyncio.Task(after_the_gate(), loop=loop, **kwargs)
        held.append(task)
        return task

    return factory


async def in_flight(net: Net) -> None:
    """Turns of the loop until a firing of ``net`` is in flight."""
    for _ in range(1000):
        if NetOperations.firings_in_flight(net):
            return
        await asyncio.sleep(0)
    raise AssertionError("no firing launched")


def ended_and_abandoned_nothing(net: Net, firing: Firing, kind: str, body: Body) -> None:
    """``firing`` of ``Work`` failed as ``kind``, its body not called and nothing
    abandoned: its job back in its place, and the job and the tool it read free."""
    outcome = firing.outcome
    assert outcome is not None and not outcome.landed and outcome.kind == kind
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    assert (failed.firing, failed.kind, failed.abandoned) == (firing.id, kind, False)
    assert body.called == [], "the body was never called"
    assert AbandonedFunctions.of(net) == () and AbandonedFunctions.in_tree(net) == []
    assert net.place("Jobs").tokens == [1], "the job is back"
    degrees = EnablingDegrees.of_net(net)
    assert degrees["Work"].enabling_degree == 1 and not degrees["Work"].waiting_for_free_token, "the job is free"
    assert degrees["Store"].enabling_degree == 1 and not degrees["Store"].waiting_for_free_token, "the tool is free"


async def launches_at_once_and_the_first_never_runs(net: Net, held: HeldStarts, body: Body, first: Firing) -> None:
    """A launch works at once; once the gate opens, the body of the firing that ended
    is not called, and that of the new one lands. No function is told returned."""
    again = await NetOperations.fire(net, "Work")
    assert again is not None and again.id != first.id
    await held.let_through(2)
    [landed] = await land_in_flight(net)
    assert landed is again and again.outcome is not None and again.outcome.landed
    assert body.called == [again.id], "the first firing's body never ran"
    assert not [event for event in net.drain_events() if isinstance(event, FunctionReturned)]
    assert net.place("Done").tokens == [1]


def test_a_net_wide_cancel_before_the_body_began(monkeypatch: pytest.MonkeyPatch):
    held, body = HeldStarts(monkeypatch), Body()
    net = workshop(body.work)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        assert await NetOperations.cancel_in_flight(net) == [firing]
        ended_and_abandoned_nothing(net, firing, "cancelled", body)
        await launches_at_once_and_the_first_never_runs(net, held, body, firing)

    asyncio.run(go())


def test_the_real_time_limit_passed_before_the_body_began(monkeypatch: pytest.MonkeyPatch):
    held, body = HeldStarts(monkeypatch), Body()
    source = ManualTime(NINE)
    net = workshop(body.work, Clock.real(source), real_time_limit=30)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        source.move_on(31 * SECOND)
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.error is not None
        cause = firing.outcome.error.__cause__
        assert isinstance(cause, TimedOutError) and not cause.abandoned and not cause.begun
        assert str(cause) == (
            f"firing {firing.id} of transition 'Work' ran past its real_time_limit of 30 s: its body had not begun, "
            "and never runs"
        )
        ended_and_abandoned_nothing(net, firing, "timed_out", body)
        await launches_at_once_and_the_first_never_runs(net, held, body, firing)

    asyncio.run(go())


def test_the_deadline_on_the_net_clock_passed_before_the_body_began(monkeypatch: pytest.MonkeyPatch):
    held, body = HeldStarts(monkeypatch), Body()
    net = workshop(body.work, Clock.simulated(NINE), net_time_deadline=Timings.after(5 * SECOND))

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        NetOperations.advance(net, by=5 * SECOND)
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.error is not None
        cause = firing.outcome.error.__cause__
        assert isinstance(cause, DeadlinePassedError) and not cause.abandoned and not cause.begun
        assert str(cause) == (
            f"firing {firing.id} of transition 'Work' had not landed by its net-time deadline, 2026-12-12T09:00:05.000Z: "
            "its body had not begun, and never runs"
        )
        ended_and_abandoned_nothing(net, firing, "deadline_passed", body)
        await launches_at_once_and_the_first_never_runs(net, held, body, firing)

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_cancelled_before_the_body_began(monkeypatch: pytest.MonkeyPatch, mode: ExecutionMode):
    held, body = HeldStarts(monkeypatch), Body()
    net = workshop(body.work)

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        await in_flight(net)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert not NetOperations.firings_in_flight(net)
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("cancelled", False)
        assert body.called == [] and AbandonedFunctions.of(net) == ()
        assert net.place("Jobs").tokens == [1]
        degrees = EnablingDegrees.of_net(net)
        assert degrees["Work"].enabling_degree == 1 and degrees["Store"].enabling_degree == 1, "job and tool free"
        again = await NetOperations.fire(net, "Work")
        assert again is not None
        await held.let_through(2)
        await land_in_flight(net)
        assert body.called == [again.id], "the first firing's body never ran"
        assert not [event for event in net.drain_events() if isinstance(event, FunctionReturned)]

    asyncio.run(go())


@pytest.mark.parametrize("kind", ["timed_out", "deadline_passed"])
def test_a_body_whose_thread_goes_on_once_its_firing_is_out_of_time_never_runs(
    monkeypatch: pytest.MonkeyPatch, kind: str,
):
    """Its thread goes on to the body after the limit has passed but before the net
    has looked: the body could only be late, so it never runs, and nothing is
    abandoned when the net finds the firing out of time."""
    held, body = HeldStarts(monkeypatch), Body()
    source = ManualTime(NINE)
    if kind == "timed_out":
        net = workshop(body.work, Clock.real(source), real_time_limit=30)
    else:
        net = workshop(body.work, Clock.simulated(NINE), net_time_deadline=Timings.after(5 * SECOND))

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        if kind == "timed_out":
            source.move_on(31 * SECOND)
        else:
            NetOperations.advance(net, by=5 * SECOND)
        await held.let_through(1)
        assert body.called == [], "the body was never called"
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.error is not None
        cause = firing.outcome.error.__cause__
        assert isinstance(cause, (TimedOutError, DeadlinePassedError)) and not cause.abandoned and not cause.begun
        assert str(cause).endswith(": its body had not begun, and never runs")
        ended_and_abandoned_nothing(net, firing, kind, body)
        again = await NetOperations.fire(net, "Work")
        assert again is not None
        await held.let_through(1)
        await land_in_flight(net)
        assert body.called == [again.id]

    asyncio.run(go())


def test_an_async_body_whose_task_goes_on_once_its_firing_is_out_of_time_never_runs():
    called: list[int] = []

    async def work(x: int, tool: str, firing: FiringInfo) -> int:
        called.append(firing.id)
        return x

    source = ManualTime(NINE)
    net = workshop(work, Clock.real(source), real_time_limit=30)

    async def go() -> None:
        loop = asyncio.get_running_loop()
        gate, gated = asyncio.Event(), []
        loop.set_task_factory(hold_the_first_task(gate, gated))
        try:
            firing = await NetOperations.fire(net, "Work")
        finally:
            loop.set_task_factory(None)
        assert firing is not None and len(gated) == 1
        source.move_on(31 * SECOND)
        gate.set()
        await asyncio.wait(gated, timeout=5)
        assert called == [], "the body was never called"
        assert await NetOperations.catch_up(net) == [firing]
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "timed_out" and outcome.error is not None
        cause = outcome.error.__cause__
        assert isinstance(cause, TimedOutError) and not cause.abandoned and not cause.begun
        assert str(cause).endswith(": its body had not begun, and never runs")
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("timed_out", False)
        assert AbandonedFunctions.of(net) == () and net.place("Jobs").tokens == [1]
        again = await NetOperations.fire(net, "Work", wait=True)
        assert again is not None and again.outcome is not None and again.outcome.landed
        assert called == [again.id]

    asyncio.run(go())


def test_an_async_body_whose_task_is_cancelled_at_its_limit_before_it_began_says_it_had_not_begun():
    """The net finds the firing out of time while its task waits at a gate, and
    cancels the task there: the body was never called, so the error says so rather
    than that it was cancelled."""
    called: list[int] = []

    async def work(x: int, tool: str, firing: FiringInfo) -> int:
        called.append(firing.id)
        return x

    source = ManualTime(NINE)
    net = workshop(work, Clock.real(source), real_time_limit=30)

    async def go() -> None:
        loop = asyncio.get_running_loop()
        gated: list[asyncio.Task] = []
        loop.set_task_factory(hold_the_first_task(asyncio.Event(), gated))
        try:
            firing = await NetOperations.fire(net, "Work")
        finally:
            loop.set_task_factory(None)
        assert firing is not None and len(gated) == 1
        await asyncio.sleep(0)  # a turn, so the task waits at the gate
        source.move_on(31 * SECOND)
        assert await NetOperations.catch_up(net) == [firing]
        assert gated[0].cancelled() and called == [], "the body was never called"
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "timed_out" and outcome.error is not None
        cause = outcome.error.__cause__
        assert isinstance(cause, TimedOutError) and not cause.abandoned and not cause.begun
        assert str(cause).endswith(": its body had not begun, and never runs")
        assert AbandonedFunctions.of(net) == () and net.place("Jobs").tokens == [1]

    asyncio.run(go())


def test_a_body_that_had_begun_is_abandoned_as_before(monkeypatch: pytest.MonkeyPatch):
    held, body = HeldStarts(monkeypatch), Body(hold=True)
    net = workshop(body.work)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        held.open.set()
        await body.has_begun()
        assert await NetOperations.cancel_in_flight(net) == [firing]
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("cancelled", True)
        assert [(each.transition, each.firing) for each in AbandonedFunctions.of(net)] == [("Work", firing.id)]
        assert net.place("Jobs").tokens == [1], "the job is back"
        degrees = EnablingDegrees.of_net(net)
        assert degrees["Store"].waiting_for_free_token and degrees["Store"].enabling_degree == 0, "the tool in use"
        with pytest.raises(FunctionStillRunningError):
            await NetOperations.fire(net, "Work")
        body.go.set()
        await held.let_through(1)
        assert await NetOperations.catch_up(net) == []
        [told] = [event for event in net.drain_events() if isinstance(event, FunctionReturned)]
        assert told.firing == firing.id
        assert AbandonedFunctions.of(net) == () and EnablingDegrees.of_net(net)["Store"].enabling_degree == 1
        assert body.called == [firing.id], "it ran, abandoned"

    asyncio.run(go())


def test_an_async_body_whose_firing_ended_before_its_task_began_never_runs():
    """A step of the outer net waits for the firing it launched in the net inside; the
    step is cancelled while the body's task is held at a gate, which lets the cancel
    through to the body rather than stop there. The firing ended first, so the body
    still never runs."""
    called: list[int] = []

    async def work(x: int, tool: str, firing: FiringInfo) -> int:
        called.append(firing.id)
        return x

    inner = workshop(work)
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True)])

    async def go() -> None:
        loop = asyncio.get_running_loop()
        gated: list[asyncio.Task] = []
        stepping = asyncio.ensure_future(NetOperations.fire(outer))
        loop.set_task_factory(hold_the_first_task(asyncio.Event(), gated, lets_a_cancel_through=True))
        try:
            await in_flight(inner)
        finally:
            loop.set_task_factory(None)
        assert len(gated) == 1 and not gated[0].done()
        stepping.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stepping
        await asyncio.wait(gated, timeout=5)
        [failed] = [event for event in inner.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("cancelled", False)
        assert called == [], "the body was never called"
        assert AbandonedFunctions.in_tree(outer) == [] and inner.place("Jobs").tokens == [1]
        again = await NetOperations.fire(outer)
        assert again is not None and again.outcome is not None and again.outcome.landed
        assert len(called) == 1 and failed.firing not in called, "the first firing's body never ran"
        assert not [event for event in inner.drain_events() if isinstance(event, FunctionReturned)]

    asyncio.run(go())


def test_a_body_runs_abandoned_or_never_runs_whichever_comes_first():
    """No gate: a cancel races each body's start. Each firing goes one way, never
    both: its body called and abandoned, or never called and nothing abandoned."""
    called: list[int] = []
    go_on = threading.Event()

    def work(x: int, tool: str, firing: FiringInfo) -> int:
        called.append(firing.id)
        assert go_on.wait(5), "the test never let the body go"
        return x

    net = workshop(work)

    async def go() -> None:
        declined: list[int] = []
        for turn in range(200):
            firing = await NetOperations.fire(net, "Work")
            assert firing is not None
            await asyncio.sleep(0.0002 * (turn % 3))
            assert await NetOperations.cancel_in_flight(net) == [firing]
            [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
            assert failed.kind == "cancelled"
            if failed.abandoned:
                assert [record.firing for record in AbandonedFunctions.of(net)] == [firing.id]
                for _ in range(5000):
                    if firing.id in called:
                        break
                    await asyncio.sleep(0.001)
                assert firing.id in called, "an abandoned function was never called"
                go_on.set()
                for _ in range(5000):
                    if not AbandonedFunctions.in_tree(net):
                        break
                    await asyncio.sleep(0.001)
                assert AbandonedFunctions.in_tree(net) == []
                go_on.clear()
            else:
                declined.append(firing.id)
                assert AbandonedFunctions.of(net) == ()
            assert net.place("Jobs").tokens == [1]
        await asyncio.sleep(0.05)
        assert not set(declined) & set(called), "a body counted as never begun ran"

    asyncio.run(go())
