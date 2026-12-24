"""A clock reads real time from a source handed in with it: the machine's
(``RealTime()``) unless said, or one a test moves by hand (``ManualTime``). Every
reading of real time the engine makes for a net goes through that source: the
real-time limit and the time left of it, a transition function's measured duration,
the pace of a run. A wait for a time on a source moved by hand wakes when the
source is moved and sleeps no real time of its own, so none of these tests
sleeps."""

import asyncio
import datetime
import threading
import time

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, FiringInfo, Landed, ManualTime, Net, NetOperations, Place, RealTime,
    RunContext, Runner, TimedOutError, Transition, TransitionFailedError,
)

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)


async def turns(n: int = 50) -> None:
    """``n`` turns of the event loop: what a wait does in them needs no timer."""
    for _ in range(n):
        await asyncio.sleep(0)


class Gate:
    """A transition function on a thread that notes the real time left at its start,
    then waits until the test opens the gate, and notes it again, ``noted`` set."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()
        self.noted = threading.Event()
        self.left: list[float] = []

    def function(self, x: int, firing: FiringInfo) -> int:
        self.left.append(firing.real_time_left)
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        self.left.append(firing.real_time_left)
        self.noted.set()
        return x


def one_step(function, clock: Clock, **transition) -> Net:
    return NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **transition),
    ], clock=clock, record_events=True)


# --- A1, A2: the two sources ------------------------------------------------------------------


def test_the_machine_source_tells_the_time_of_day_and_real_time_passed_which_never_goes_back():
    source = RealTime()
    before, wall, after = datetime.datetime.now(UTC), source.time_of_day(), datetime.datetime.now(UTC)
    assert before <= wall <= after and wall.utcoffset() == datetime.timedelta(0)
    first, second = source.elapsed(), source.elapsed()
    assert second >= first
    assert time.monotonic() >= second
    built = NetOperations.build([Place("P", int)], clock=Clock.real())
    assert built._clock.source == RealTime(), "the machine's, and nobody has to name it"


def test_a_manual_source_starts_where_it_is_made_and_moves_only_by_hand():
    source = ManualTime(NINE)
    assert (source.time_of_day(), source.elapsed()) == (NINE, 0.0)
    assert (source.time_of_day(), source.elapsed()) == (NINE, 0.0), "it never moves by itself"
    source.move_on(25 * SECOND)
    assert (source.time_of_day(), source.elapsed()) == (NINE + 25 * SECOND, 25.0)
    source.move_on(datetime.timedelta(0))
    assert source.elapsed() == 25.0


def test_a_manual_source_refuses_a_negative_length_and_a_start_that_is_no_instant():
    source = ManualTime(NINE)
    with pytest.raises(ValueError, match="not negative"):
        source.move_on(-SECOND)
    with pytest.raises(TypeError):
        source.move_on(1)  # type: ignore[arg-type]
    assert source.elapsed() == 0.0
    with pytest.raises(ValueError, match="names no time zone"):
        ManualTime(datetime.datetime(2026, 12, 12, 9))


# --- A3: every reading of real time for a net goes through its source ------------------------------


@pytest.mark.parametrize("clock_of", [Clock.real, lambda source: Clock.simulated(NINE, source=source)],
                         ids=["real", "still"])
def test_the_real_time_limit_and_the_time_left_of_it_are_read_from_the_source(clock_of):
    """The limit counts real time on the clock's source, also when the clock itself
    stands still."""
    source = ManualTime(NINE)
    gate = Gate()
    net = one_step(gate.function, clock_of(source), real_time_limit=10)

    async def go():
        firing = await NetOperations.fire(net)
        assert firing is not None
        assert await asyncio.to_thread(gate.entered.wait, 5)
        source.move_on(4 * SECOND)
        assert await NetOperations.catch_up(net) == [], "6 seconds are left"
        source.move_on(7 * SECOND)
        [ended] = await NetOperations.catch_up(net)
        gate.open.set()
        assert await asyncio.to_thread(gate.noted.wait, 5), "the abandoned function never went on"
        return ended

    ended = asyncio.run(go())
    assert ended.outcome is not None and ended.outcome.kind == "timed_out"
    assert gate.left == [10.0, 0.0]
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    assert failed.kind == "timed_out"


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
def test_a_transition_function_s_duration_is_measured_on_the_source(inline):
    source = ManualTime(NINE)

    def work(x: int) -> int:
        source.move_on(datetime.timedelta(milliseconds=1500))
        return x

    net = one_step(work, Clock.real(source), inline=inline)
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    [landed] = [event for event in net.drain_events() if isinstance(event, Landed)]
    assert landed.duration_ms == 1500.0


def test_an_async_transition_function_s_duration_is_measured_on_the_source():
    source = ManualTime(NINE)

    async def work(x: int) -> int:
        source.move_on(datetime.timedelta(milliseconds=250))
        return x

    net = one_step(work, Clock.simulated(NINE, source=source))
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    [landed] = [event for event in net.drain_events() if isinstance(event, Landed)]
    assert landed.duration_ms == 250.0


# --- A4: a wait on a manual source wakes when it is moved ----------------------------------------


def test_a_wait_at_a_transition_function_s_return_wakes_at_the_limit_when_the_source_is_moved_past_it():
    source = ManualTime(NINE)
    gate = Gate()
    net = one_step(gate.function, Clock.real(source), real_time_limit=30)

    async def go():
        await NetOperations.fire(net)
        assert await asyncio.to_thread(gate.entered.wait, 5)
        waiting = asyncio.ensure_future(NetOperations.until_returned(net))
        await turns()
        assert not waiting.done(), "it sleeps no real time of its own and wakes for nothing else"
        source.move_on(29 * SECOND)
        await turns()
        assert not waiting.done(), "a move short of the limit wakes it to look, and it waits on"
        source.move_on(2 * SECOND)
        await asyncio.wait_for(waiting, 5)
        [ended] = await NetOperations.catch_up(net)
        gate.open.set()
        return ended

    ended = asyncio.run(go())
    assert ended.outcome is not None and ended.outcome.kind == "timed_out"


def test_a_run_waits_at_its_limit_for_the_source_to_be_moved():
    """A run with a transition function in flight wakes at the firing's
    real-time limit, on the source: a move of the source past it fails the
    firing as timed out."""
    source = ManualTime(NINE)
    gate = Gate()
    net = one_step(gate.function, Clock.real(source), real_time_limit=5)
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())

    async def go():
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
        assert await asyncio.to_thread(gate.entered.wait, 5)
        await turns()
        assert not run.done() and not any(isinstance(event, Failed) for event in net.drain_events())
        source.move_on(6 * SECOND)
        try:
            with pytest.raises(TransitionFailedError) as failed:
                await asyncio.wait_for(run, 5)
        finally:
            gate.open.set()
        assert isinstance(failed.value.__cause__, TimedOutError), "the run stops on its own firing's failure"

    asyncio.run(go())
    assert net.place("In").tokens == [1], "timed out, its token put back"


def counter(clock: Clock) -> Net:
    return NetOperations.build([
        Place("Count", int, [0]),
        Transition("Tick", lambda n: n + 1, inline=True, inputs=[Arcs.take("n", "Count")],
                   outputs=[Arcs.output("m", "Count")]),
    ], clock=clock)


def test_the_pace_of_a_run_is_kept_on_the_source():
    source = ManualTime(NINE)
    net = counter(Clock.real(source))
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())

    async def go():
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx, pace=10))
        await turns()
        assert net.place("Count").tokens == [1], "the first round, then the pace is waited out"
        source.move_on(9 * SECOND)
        await turns()
        assert net.place("Count").tokens == [1]
        source.move_on(SECOND)
        await turns()
        assert net.place("Count").tokens == [2]
        source.move_on(25 * SECOND)
        await turns()
        assert net.place("Count").tokens == [3], "a pace is the least time between rounds"
        assert ctx.stop is not None
        ctx.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


# --- A5: a source is a value handed in --------------------------------------------------------------


def test_two_sources_are_two_values_each_moving_its_own_clocks():
    first, second = ManualTime(NINE), ManualTime(NINE)
    a = counter(Clock.simulated(NINE, rate=1, source=first))
    b = counter(Clock.simulated(NINE, rate=1, source=second))
    c = counter(Clock.real(first))
    first.move_on(SECOND)
    assert NetOperations.now(a) == NetOperations.now(c) == NINE + SECOND
    assert NetOperations.now(b) == NINE
