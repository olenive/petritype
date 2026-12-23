"""A firing's real-time limit has passed once the real time since its launch, or since
its try's launch, reaches the limit, as its net-time deadline has once the net's clock
reads it: at the limit itself, and not an instant before. Everything that judges a
limit judges it so: a call that fails a firing whose function still runs, the
function's start, a write it asks, its return on a thread, as a task or inline, and
``FiringInfo.real_time_left`` and ``abandoned``. The instant a limit is reached is
exact: a later try launched a tenth of a second in, with a limit of two tenths, has
run out of it when the source reads three tenths.

Real time is a ``ManualTime`` moved by the test or by the function itself, the net's
clock moves with it for a deadline, a function that must still run waits at a gate the
test opens, and a return is awaited by the library's own signal at it. Nothing sleeps
or polls."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, DeadlinePassedError, Failed, Firing, FiringInfo, Landed, ManualTime, Net,
    NestedNets, NetOperations, PassOn, Place, ReadOnlyError, TimedOutError, Timings, Transition, TryFailed,
    TryLaunched,
)
from firing_helpers import HeldStarts

NINE = datetime.datetime(2026, 12, 20, 9, tzinfo=datetime.timezone.utc)
LIMIT = 5.0
MINUTE = datetime.timedelta(minutes=1)
# How far real time moves for each limit to be reached: the real-time limit, or the deadline a minute after the
# launch, short of a real-time limit of ten minutes.
TO = {"timed_out": datetime.timedelta(seconds=LIMIT), "deadline_passed": MINUTE}
# An instant on each limit's own scale: a microsecond of real time, a millisecond of the net's clock.
INSTANT = {"timed_out": datetime.timedelta(microseconds=1), "deadline_passed": datetime.timedelta(milliseconds=1)}
ERROR = {"timed_out": TimedOutError, "deadline_passed": DeadlinePassedError}
WHY = {"timed_out": "ran out of time", "deadline_passed": "passed its deadline"}
LIMITS = ["timed_out", "deadline_passed"]
REACHED = pytest.mark.parametrize("reached", [True, False], ids=["at the limit", "an instant before"])


class Broke(Exception):
    """A try's own failure."""


def by(limit: str, reached: bool) -> datetime.timedelta:
    """How far real time moves for ``limit`` to be reached, or to stop an instant short of it."""
    return TO[limit] if reached else TO[limit] - INSTANT[limit]


def declared(limit: str, source: ManualTime) -> tuple[Clock, dict[str, Any]]:
    """The clock a net goes by, real time read from ``source``, and the limits its
    transition declares: a real-time limit of five seconds, or a deadline a minute after
    the launch on a clock that moves with ``source`` and a real-time limit of ten
    minutes."""
    if limit == "timed_out":
        return Clock.real(source), {"real_time_limit": LIMIT}
    return Clock.simulated(NINE, rate=1, source=source), {
        "real_time_limit": 600, "net_time_deadline": Timings.after(MINUTE),
    }


def working(function, limit: str, source: ManualTime, **transition: Any) -> Net:
    """``In -(Work)-> Out``, one token, 7, in ``In``."""
    clock, limits = declared(limit, source)
    return NetOperations.build([
        Place("In", int, [7]), Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   **limits, **transition),
    ], clock=clock, record_events=True, exposed=True)


async def returned(firing: Firing) -> None:
    """Until the function of ``firing``'s try, on a thread or as a task, has returned,
    by the library's signal at its return; nothing landed and the net not looked at."""
    flight = firing._flight
    assert flight is not None
    running = flight.firing_ids.running
    assert running is not None, "its function has started"
    loop = asyncio.get_running_loop()
    done = loop.create_future()
    if running.wake_on(loop, done):
        await asyncio.wait_for(done, 5)


def failed_by(firing: Firing, limit: str) -> BaseException:
    """The error ``firing`` failed by, its limit's; its ``TransitionFailedError``'s cause."""
    outcome = firing.outcome
    assert outcome is not None and outcome.kind == limit and outcome.error is not None, outcome
    cause = outcome.error.__cause__
    assert isinstance(cause, ERROR[limit]), cause
    return cause


@REACHED
@pytest.mark.parametrize("runs", ["thread", "async", "inline"])
@pytest.mark.parametrize("limit", LIMITS)
def test_a_function_that_returns_as_its_limit_is_reached_ends_late(limit: str, runs: str, reached: bool):
    """The function moves real time on itself, to its limit or an instant short of it,
    and returns; no call looks until it has. At the limit it ended late: the firing
    fails by the limit, its result refused, nothing abandoned. An instant before, it
    lands."""
    source = ManualTime(NINE)

    def work(x: int) -> int:
        source.move_on(by(limit, reached))
        return x

    async def work_async(x: int) -> int:
        return work(x)

    net = working(work_async if runs == "async" else work, limit, source, inline=runs == "inline")

    async def go() -> Firing:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        if runs != "inline":
            await returned(firing)
            assert firing.outcome is None, "no call has looked"
            assert await NetOperations.catch_up(net) == [firing]
        return firing

    firing = asyncio.run(go())
    if reached:
        cause = failed_by(firing, limit)
        assert str(cause).endswith(": it ended late, and its result is refused") and not cause.abandoned
        assert net.place("In").tokens == [7] and net.place("Out").tokens == []
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == (limit, False)
    else:
        assert firing.outcome is not None and firing.outcome.landed, firing.outcome
        assert net.place("Out").tokens == [7]


@pytest.mark.parametrize("runs", ["thread", "async"])
@pytest.mark.parametrize("limit", LIMITS)
def test_a_call_fails_a_firing_whose_function_still_runs_once_its_limit_is_reached(limit: str, runs: str):
    """The function waits at a gate. An instant short of the limit, a call finds the
    firing in time, and the function reads that it is, with that instant of real time
    left for a real-time limit. Moved on that instant, to the limit, the function reads
    that it is abandoned, with no real time left, and the next call fails the firing by
    the limit: a function on a thread is abandoned, an async one stopped."""
    source = ManualTime(NINE)
    begun, gate = threading.Event(), threading.Event()
    seen: list[FiringInfo] = []

    def work(x: int, firing: FiringInfo) -> int:
        seen.append(firing)
        begun.set()
        assert gate.wait(5), "the test never opened the gate"
        return x

    async def work_async(x: int, firing: FiringInfo) -> int:
        seen.append(firing)
        begun.set()
        await asyncio.Event().wait()
        return x

    net = working(work_async if runs == "async" else work, limit, source)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        assert await asyncio.to_thread(begun.wait, 5), "the function never began"
        [info] = seen
        source.move_on(by(limit, False))
        assert await NetOperations.catch_up(net) == [] and firing.outcome is None, "in time"
        assert not info.abandoned
        if limit == "timed_out":
            assert info.real_time_left == pytest.approx(1e-6, abs=1e-9)
        source.move_on(INSTANT[limit])
        assert info.abandoned, "the function reads it on time"
        if limit == "timed_out":
            assert info.real_time_left == 0.0
        assert await NetOperations.catch_up(net) == [firing]
        cause = failed_by(firing, limit)
        if runs == "thread":
            assert cause.abandoned
            gate.set()
            [record] = AbandonedFunctions.of(net)
            await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
            await NetOperations.catch_up(net)
        else:
            assert not cause.abandoned and str(cause).endswith(": its async function was stopped, and nothing runs on")
        assert AbandonedFunctions.of(net) == () and net.place("In").tokens == [7]

    asyncio.run(go())


def gate_the_first_task(gate: asyncio.Event, held: list[asyncio.Task]):
    """A task factory for the running loop: the first task made, a transition
    function's, waits at ``gate`` before it begins and is kept in ``held``."""

    def factory(loop, coro, **kwargs):
        if held:
            return asyncio.Task(coro, loop=loop, **kwargs)

        async def after_the_gate():
            try:
                await gate.wait()
            except asyncio.CancelledError:
                coro.close()
                raise
            return await coro

        task = asyncio.Task(after_the_gate(), loop=loop, **kwargs)
        held.append(task)
        return task

    return factory


@REACHED
@pytest.mark.parametrize("runs", ["thread", "async"])
@pytest.mark.parametrize("limit", LIMITS)
def test_a_function_that_would_start_once_its_limit_is_reached_never_runs(
    monkeypatch: pytest.MonkeyPatch, limit: str, runs: str, reached: bool,
):
    """Its thread, or its task, is held before it calls the function while real time
    moves to the limit, or an instant short of it. Let go on at the limit, it never
    calls the function, and the next call fails the firing by the limit. An instant
    before, it calls it, and the firing lands."""
    source = ManualTime(NINE)
    called: list[int] = []

    def work(x: int) -> int:
        called.append(x)
        return x

    async def work_async(x: int) -> int:
        return work(x)

    net = working(work_async if runs == "async" else work, limit, source)
    held = HeldStarts(monkeypatch) if runs == "thread" else None

    async def go() -> Firing:
        gate, gated = asyncio.Event(), []
        loop = asyncio.get_running_loop()
        if held is None:
            loop.set_task_factory(gate_the_first_task(gate, gated))
        try:
            firing = await NetOperations.fire(net, "Work")
        finally:
            loop.set_task_factory(None)
        assert firing is not None
        if held is not None:
            await held.at_the_gate()
        source.move_on(by(limit, reached))
        if held is not None:
            await held.let_through(1)
        else:
            assert len(gated) == 1
            gate.set()
            await asyncio.wait(gated, timeout=5)
        await NetOperations.wait(net, [firing])
        return firing

    firing = asyncio.run(go())
    if reached:
        assert called == [], "never called"
        failed_by(firing, limit)
        assert net.place("In").tokens == [7]
    else:
        assert called == [7]
        assert firing.outcome is not None and firing.outcome.landed, firing.outcome


def garage() -> Net:
    """A garage whose port is ``Bay``."""
    return NetOperations.build([Place("Bay", str, port=True)], template="Garage", record_events=True)


@REACHED
@pytest.mark.parametrize("runs", ["thread", "async", "inline"])
@pytest.mark.parametrize("limit", LIMITS)
def test_a_write_asked_once_the_limit_is_reached_is_refused_at_once(limit: str, runs: str, reached: bool):
    """``Park`` takes a garage, reaching its ``Bay``, and passes it back; its function
    moves real time to its limit, or an instant short of it, and puts a car into the
    bay. At the limit the put is refused at once as an abandoned function's, saying why,
    and the firing fails by the limit, the bay empty. An instant before, the put is
    taken and lands with the firing."""
    source = ManualTime(NINE)
    answers: list[Optional[BaseException]] = []
    held = garage()

    def park(garage: Net) -> PassOn[Net]:
        source.move_on(by(limit, reached))
        try:
            NestedNets.put(garage, "Bay", ["car"])
        except ReadOnlyError as refusal:
            answers.append(refusal)
        else:
            answers.append(None)
        return PassOn(garage)

    async def park_async(garage: Net) -> PassOn[Net]:
        return park(garage)

    clock, limits = declared(limit, source)
    net = NetOperations.build([
        Place("Garages", Net, [held], nested=True),
        Transition(
            "Park", park_async if runs == "async" else park,
            inputs=[Arcs.take("garage", "Garages", reaches=["Bay"])],
            outputs=[Arcs.output("back", "Garages", passes_on="garage")], inline=runs == "inline", **limits,
        ),
    ], clock=clock, record_events=True)

    async def go() -> Firing:
        firing = await NetOperations.fire(net, "Park")
        assert firing is not None
        if runs != "inline":
            await returned(firing)
            await NetOperations.catch_up(net)
        return firing

    firing = asyncio.run(go())
    [answer] = answers
    [back] = net.place("Garages").tokens
    if reached:
        assert isinstance(answer, ReadOnlyError), answer
        assert f"the abandoned transition function of firing {firing.id} of transition 'Park' asked for it, and its " \
               f"firing {WHY[limit]}: " in str(answer), answer
        failed_by(firing, limit)
        assert back.place("Bay").tokens == []
    else:
        assert answer is None, answer
        assert firing.outcome is not None and firing.outcome.landed, firing.outcome
        assert back.place("Bay").tokens == ["car"]


@REACHED
@pytest.mark.parametrize("runs", ["thread", "async", "inline"])
def test_a_later_try_runs_out_of_its_limit_as_the_real_time_since_its_own_launch_reaches_it(runs: str, reached: bool):
    """``Work`` has two tries, no wait between them, and a real-time limit of two
    tenths of a second. Its first try fails of its own a tenth of a second in; its
    second, launched then, moves real time on by its whole limit, or an instant short
    of it, and returns. At the limit the second try ended late and the firing fails
    as timed out; an instant before, it lands. The source reads three tenths of a
    second at the limit, which a sum of a tenth and two tenths in floating point would
    not reach."""
    source = ManualTime(NINE)
    calls: list[int] = []

    def work(x: int) -> int:
        calls.append(x)
        if len(calls) == 1:
            source.move_on(datetime.timedelta(milliseconds=100))
            raise Broke("the first try broke")
        source.move_on(datetime.timedelta(milliseconds=200) - (datetime.timedelta(0) if reached else INSTANT["timed_out"]))
        return x

    async def work_async(x: int) -> int:
        return work(x)

    net = NetOperations.build([
        Place("In", int, [7]), Place("Out", int),
        Transition("Work", work_async if runs == "async" else work, inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("y", "Out")], inline=runs == "inline", real_time_limit=0.2, tries=2,
                   wait_between_tries=Timings.after(datetime.timedelta(0))),
    ], clock=Clock.real(source), record_events=True, exposed=True)

    async def go() -> Firing:
        firing = await NetOperations.fire(net, "Work", wait=runs == "inline")
        assert firing is not None
        if runs != "inline":
            await returned(firing)
            await NetOperations.catch_up(net)  # the first try lands failed, and the second, due, launches
            assert firing.try_number == 2
            await returned(firing)
            await NetOperations.catch_up(net)
        return firing

    firing = asyncio.run(go())
    assert len(calls) == 2 and firing.try_number == 2
    told = [event for event in net.drain_events() if isinstance(event, (TryFailed, TryLaunched, Failed, Landed))]
    assert [type(event).__name__ for event in told[:2]] == ["TryFailed", "TryLaunched"]
    first = told[0]
    assert isinstance(first, TryFailed) and (first.try_number, first.kind) == (1, "transition_function")
    if reached:
        cause = failed_by(firing, "timed_out")
        assert str(cause).endswith(": it ended late, and its result is refused")
        [last] = told[2:]
        assert isinstance(last, Failed) and last.kind == "timed_out"
        assert net.place("In").tokens == [7]
    else:
        assert firing.outcome is not None and firing.outcome.landed, firing.outcome
        assert [type(event).__name__ for event in told[2:]] == ["Landed"]
        assert net.place("Out").tokens == [7]
