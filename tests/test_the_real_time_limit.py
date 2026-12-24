"""Every transition has a real-time limit on its firings: seconds
of real time from the launch, whatever the net's clock. A transition declares its
own, a net its default for its transitions, and the library's is five minutes. Zero,
a negative number, an infinity, not a number, a boolean and ``None`` are refused when
the transition or the net is built.

A firing that runs out of time fails, of kind ``"timed_out"``: its tokens go back with
their ids, ``Failed`` is recorded and counted, and the run stops as after any
failure, raising ``TransitionFailedError`` whose cause is ``TimedOutError``. An async
transition function is cancelled. A transition function on a thread cannot be stopped:
it is abandoned and runs on, its late result going nowhere and its writes refused with
``ReadOnlyError``. An inline transition function's limit is checked when it returns: a
late result is refused."""

import asyncio
import datetime
import math
import threading
import time

import pytest
from pydantic import PrivateAttr, ValidationError

from petritype import (
    Arcs,
    Clock,
    Counts,
    ExecutionMode,
    Failed,
    FiringCounts,
    Launched,
    ManualTime,
    Net,
    NestedNets,
    NetOperations,
    PassOn,
    Place,
    ReadOnlyError,
    RunContext,
    Runner,
    TimedOutError,
    Transition,
    TransitionFailedError,
)
from petritype.core.events import ArcToken
from petritype.core.net_components import AbandonedFunctions, DEFAULT_REAL_TIME_LIMIT, RealTimeLimits
from firing_helpers import fire_and_land

LIMIT = 0.03
NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
MICROSECOND = datetime.timedelta(microseconds=1)


class CountedTime(ManualTime):
    """A source of real time moved by hand that counts how often it is read."""

    _reads: int = PrivateAttr(default=0)

    @property
    def reads(self) -> int:
        return self._reads

    def elapsed(self) -> float:
        self._reads += 1
        return super().elapsed()


async def turns(n: int = 50) -> None:
    """``n`` turns of the event loop."""
    for _ in range(n):
        await asyncio.sleep(0)


def one_step(function, *, net_limit: float | None = None, clock: Clock | None = None, **transition) -> Net:
    """``In -(Work)-> Out`` with one token, 7, in ``In``."""
    settings = {} if net_limit is None else {"real_time_limit": net_limit}
    return NetOperations.build([
        Place("In", int, [7]),
        Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **transition),
    ], record_events=True, exposed=True, clock=clock, **settings)


async def until(condition, timeout: float = 5.0) -> None:
    async def wait():
        while not condition():
            await asyncio.sleep(0.002)
    await asyncio.wait_for(wait(), timeout)


class TestTheLimitDeclared:

    def test_the_library_gives_five_minutes_the_net_its_default_and_the_transition_its_own(self):
        assert DEFAULT_REAL_TIME_LIMIT == 300.0
        plain = one_step(lambda x: x)
        assert plain.real_time_limit == 300.0 and plain.transition_named("Work").real_time_limit is None
        assert RealTimeLimits.of(plain, plain.transition_named("Work")) == 300.0
        net = one_step(lambda x: x, net_limit=2)
        assert RealTimeLimits.of(net, net.transition_named("Work")) == 2.0
        own = one_step(lambda x: x, net_limit=2, real_time_limit=0.5)
        assert RealTimeLimits.of(own, own.transition_named("Work")) == 0.5

    @pytest.mark.parametrize("refused", [0, -1, -0.5, math.inf, -math.inf, math.nan, None, True, "1"])
    def test_a_transition_refuses_a_limit_that_is_not_above_zero_and_finite(self, refused):
        with pytest.raises(ValidationError, match="real_time_limit of transition 'Work'"):
            Transition("Work", lambda x: x, inputs=[Arcs.take("x", "In")], real_time_limit=refused)

    @pytest.mark.parametrize("refused", [0, -1, math.inf, math.nan, None, False])
    def test_a_net_refuses_a_limit_that_is_not_above_zero_and_finite(self, refused):
        with pytest.raises(ValidationError, match="real_time_limit of the net"):
            NetOperations.build([Place("In", int)], real_time_limit=refused)

    def test_a_firing_is_given_its_limit_and_its_deadline_at_its_launch(self):
        seen = []

        def function(x: int) -> int:
            seen.append(time.monotonic())
            return x

        net = one_step(function, real_time_limit=4)
        before = time.monotonic()
        asyncio.run(fire_and_land(net))
        assert len(seen) == 1 and before <= seen[0] < before + 4


class TestAFiringThatRunsOutOfTime:

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_a_transition_function_on_a_thread_fails_its_firing_and_is_abandoned_its_result_going_nowhere(self, mode):
        """Real time is moved by hand, past the limit only once the transition
        function has begun: a transition function that has not begun by then never
        runs."""
        begun, release, finished = threading.Event(), threading.Event(), threading.Event()
        source = ManualTime(NINE)

        def function(x: int) -> int:
            begun.set()
            release.wait(5)
            finished.set()
            return x + 1

        net = one_step(function, clock=Clock.real(source), real_time_limit=LIMIT)

        async def go():
            run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
            assert await asyncio.to_thread(begun.wait, 5), "the transition function began"
            source.move_on(datetime.timedelta(seconds=LIMIT / 2))
            for _ in range(20):
                await asyncio.sleep(0)
            assert not run.done(), "the run waits for the limit"
            source.move_on(datetime.timedelta(seconds=LIMIT))
            with pytest.raises(TransitionFailedError) as raised:
                await asyncio.wait_for(run, 5)
            cause = raised.value.__cause__
            assert isinstance(cause, TimedOutError)
            assert (cause.transition_name, cause.firing, cause.limit, cause.abandoned) == ("Work", 1, LIMIT, True)
            assert raised.value.consumed == {"x": 7}
            assert net.place("In").tokens == [7] and net.place("In").token_ids == (1,)
            [launched, failed] = net.drain_events()
            assert isinstance(launched, Launched) and isinstance(failed, Failed)
            assert (failed.firing, failed.kind, failed.put_back) == (1, "timed_out", (ArcToken("x", "In", 1),))
            assert failed.error.startswith("TimedOutError: firing 1 of transition 'Work' ran out of its real_time_limit")
            assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, failed=1)
            assert [found.firing for found in AbandonedFunctions.of(net)] == [1]
            release.set()
            await until(finished.is_set)
            [record] = AbandonedFunctions.of(net)
            await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
            await NetOperations.catch_up(net)  # the next call on the net tells its return
            assert AbandonedFunctions.of(net) == ()
            assert failed.abandoned, "its failure said its function ran on"
            assert net.place("Out").tokens == [], "the late result went nowhere"
            assert net.place("In").tokens == [7]

        asyncio.run(go())

    def test_an_async_transition_function_is_cancelled_and_not_abandoned(self):
        cancelled = []
        source = ManualTime(NINE)

        async def function(x: int) -> int:
            asyncio.get_running_loop().call_soon(source.move_on, datetime.timedelta(seconds=LIMIT))
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(x)
                raise
            return x

        net = one_step(function, clock=Clock.real(source), real_time_limit=LIMIT)
        with pytest.raises(TransitionFailedError) as raised:
            asyncio.run(fire_and_land(net))
        cause = raised.value.__cause__
        assert isinstance(cause, TimedOutError) and not cause.abandoned and cause.begun
        assert str(cause).endswith(": its async function was stopped, and nothing runs on")
        assert cancelled == [7]
        assert AbandonedFunctions.of(net) == ()
        assert [event.kind for event in net.drain_events() if isinstance(event, Failed)] == ["timed_out"]
        assert net.place("In").tokens == [7]

    def test_an_inline_transition_function_is_checked_when_it_returns_and_its_late_result_refused(self):
        def function(x: int) -> int:
            time.sleep(LIMIT * 2)
            return x + 1

        net = one_step(function, inline=True, real_time_limit=LIMIT)
        with pytest.raises(TransitionFailedError) as raised:
            asyncio.run(fire_and_land(net))
        cause = raised.value.__cause__
        assert isinstance(cause, TimedOutError) and not cause.abandoned and cause.begun
        assert str(cause).endswith(": it ended late, and its result is refused")
        assert net.place("Out").tokens == [] and net.place("In").tokens == [7]
        assert AbandonedFunctions.of(net) == ()
        assert [event.kind for event in net.drain_events() if isinstance(event, Failed)] == ["timed_out"]

    def test_an_inline_transition_function_that_raises_past_its_limit_fails_as_timed_out(self):
        def function(x: int) -> int:
            time.sleep(LIMIT * 2)
            raise ValueError("late and wrong")

        net = one_step(function, inline=True, real_time_limit=LIMIT)
        with pytest.raises(TransitionFailedError) as raised:
            asyncio.run(fire_and_land(net))
        assert isinstance(raised.value.__cause__, TimedOutError)
        assert isinstance(raised.value.__cause__.__cause__, ValueError)
        assert [event.kind for event in net.drain_events() if isinstance(event, Failed)] == ["timed_out"]

    def test_a_transition_function_within_its_limit_lands(self):
        net = one_step(lambda x: x + 1, clock=Clock.real(ManualTime(NINE)), real_time_limit=LIMIT)
        asyncio.run(fire_and_land(net))
        assert net.place("Out").tokens == [8]

    def test_a_write_an_abandoned_transition_function_tries_is_refused_with_the_read_only_error(self):
        begun, release, finished = threading.Event(), threading.Event(), threading.Event()
        source = ManualTime(NINE)
        refused: list = []
        box = NetOperations.build([Place("Port", int, port=True)])

        def function(box: Net) -> PassOn:
            begun.set()
            release.wait(5)
            try:
                NestedNets.put(box, "Port", [1])
            except Exception as error:
                refused.append(error)
            finished.set()
            return PassOn(box)

        net = NetOperations.build([
            Place("Boxes", Net, [box], nested=True),
            Place("Done", Net, nested=True),
            Transition("Work", function, inputs=[Arcs.take("box", "Boxes", reaches=["Port"])],
                       outputs=[Arcs.output("box", "Done", passes_on="box")], real_time_limit=LIMIT),
        ], exposed=True, clock=Clock.real(source))

        async def go():
            firing = await NetOperations.fire(net)
            assert firing is not None
            assert await asyncio.to_thread(begun.wait, 5), "the transition function began"
            source.move_on(datetime.timedelta(seconds=1))
            [outcome] = await NetOperations.wait(net, [firing])
            assert outcome is not None and outcome.kind == "timed_out"
            release.set()
            await until(finished.is_set)

        asyncio.run(go())
        assert len(refused) == 1 and isinstance(refused[0], ReadOnlyError)
        assert (
            "the abandoned transition function of firing 1 of transition 'Work' asked for it, and its firing ran out "
            "of time: " in str(refused[0])
        ), refused[0]
        assert box.place("Port").tokens == [] and net.place("Done").tokens == []
        assert net.place("Boxes").tokens == [box]

    @pytest.mark.parametrize("late", [False, True], ids=["returns before its limit", "its limit reached"])
    @pytest.mark.parametrize("waits", [
        "a sequential run", "a concurrent run", "the program's wait", "a wait at a return",
    ])
    def test_a_firing_whose_source_reads_a_moment_short_of_its_limit_is_waited_for_without_spinning(self, waits, late):
        """A firing is out of time once the real time since its launch reaches its
        limit, and not before: with the source of real time a microsecond short of the
        limit, a run, the program's wait, or a wait at a transition function's return,
        which the runner's wake is, waits for the transition function, reading the
        source no more, and the transition function that then returns lands. Moved on
        to the limit exactly, the wait wakes and the firing fails."""
        source = CountedTime(NINE)
        gate = asyncio.Event()

        async def function(x: int) -> int:
            await gate.wait()
            return x + 1

        net = one_step(function, clock=Clock.real(source), real_time_limit=2.0)

        async def go():
            if waits == "the program's wait":
                firing = await NetOperations.fire(net)
                assert firing is not None
                waiting = asyncio.ensure_future(NetOperations.wait(net, [firing]))
            elif waits == "a wait at a return":
                firing = await NetOperations.fire(net)
                assert firing is not None
                waiting = asyncio.ensure_future(NetOperations.until_returned(net))
            else:
                mode = ExecutionMode.SEQUENTIAL if waits == "a sequential run" else ExecutionMode.CONCURRENT
                waiting = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
            await turns()
            source.move_on(datetime.timedelta(seconds=2) - MICROSECOND)
            await turns()
            reads = source.reads
            await turns()
            assert source.reads == reads, "it waits, looking at nothing, until something changes"
            assert not waiting.done()
            if late:
                source.move_on(MICROSECOND)
                if waits == "the program's wait":
                    [outcome] = await asyncio.wait_for(waiting, 5)
                    assert outcome is not None and outcome.kind == "timed_out"
                elif waits == "a wait at a return":
                    await asyncio.wait_for(waiting, 5)
                    [ended] = await NetOperations.catch_up(net)
                    assert ended.outcome is not None and ended.outcome.kind == "timed_out"
                else:
                    with pytest.raises(TransitionFailedError) as raised:
                        await asyncio.wait_for(waiting, 5)
                    assert isinstance(raised.value.__cause__, TimedOutError)
                assert net.place("In").tokens == [7]
            else:
                gate.set()
                await asyncio.wait_for(waiting, 5)
                if waits == "a wait at a return":
                    await NetOperations.catch_up(net)
                assert net.place("Out").tokens == [8], "it returned before its limit"

        asyncio.run(go())

    def test_a_concurrent_run_lets_a_peer_land_and_raises_the_firing_that_ran_out(self):
        def slow(x: int) -> int:
            time.sleep(0.3)
            return x

        net = NetOperations.build([
            Place("A", int, [1]), Place("B", int, [2]), Place("Out", int),
            Transition("Slow", slow, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=LIMIT),
            Transition("Quick", lambda x: x, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Out")]),
        ], record_events=True)
        with pytest.raises(TransitionFailedError) as raised:
            asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=2)))
        assert raised.value.transition_name == "Slow" and isinstance(raised.value.__cause__, TimedOutError)
        assert net.place("Out").tokens == [2] and net.place("A").tokens == [1]
        assert FiringCounts.by_transition(net) == {
            "Slow": Counts(reserved=1, launched=1, failed=1), "Quick": Counts(reserved=1, launched=1, landed=1),
        }
