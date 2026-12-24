"""An async transition function runs as a task of the event loop running at its launch
(``rules/firing.md`` 14 to 18, ``rules/in-python.md`` 21 and 22): a coroutine function, or a
callable object whose ``__call__`` is one, wherever the library asks whether a transition
function is async. It takes no thread and none of the thread limit, is never inline,
declares no ``per_thread`` but 1, and its launch with no loop running is refused before
anything is taken; a reservation needs none until its launch. Each try is a task of its own,
handed its tokens afresh.

Past its real-time limit or its deadline it runs on until a call notices, which stops it:
its task is cancelled and given one turn. One that has stopped by then leaves nothing
abandoned; one that goes on is abandoned, its tokens in use and every launch refused until
its task ends or its loop closes, a try due meanwhile included. One that never awaits
cannot be stopped, and fails as timed out when it returns. A cancel of its task that the
library did not make fails its firing as cancelled, whatever tries remain, and ends a run.
An async generator function is no transition function, itself or through ``__call__``.

Each transition function here waits at a gate the test opens, or on a source of real time or
a clock the test moves, so nothing depends on how fast the machine is."""

import asyncio
import datetime
import functools
import gc
import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs,
    Clock,
    Counts,
    Enabling,
    ExecutionMode,
    Fire,
    FiringCounts,
    FunctionReturned,
    FunctionStillRunningError,
    Launch,
    ManualTime,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    Timings,
    TimedOutError,
    Transition,
    TransitionFailedError,
    TransitionStatuses,
    TryFailed,
    TryLaunched,
)
from petritype.core.async_functions import AsyncFunctions
from petritype.core.net_components import AbandonedFunctions
from firing_helpers import until

NINE = datetime.datetime(2026, 12, 18, 9, tzinfo=datetime.timezone.utc)
LIMIT = 0.05
PAST_THE_LIMIT = datetime.timedelta(seconds=1)
AT_ONCE = Timings.after(datetime.timedelta(0))
WAITING = Enabling(enabled=True, waiting_for_free_token=True)
ONE = Enabling(enabled=True, enabling_degree=1)


class Courier:
    """A callable object whose ``__call__`` is a coroutine function: it notes the thread
    and the task it runs in, waits at ``gate`` when given one, and adds one."""

    def __init__(self, gate: asyncio.Event | None = None) -> None:
        self.gate = gate
        self.seen: list[tuple[threading.Thread, asyncio.Task | None]] = []

    async def __call__(self, x: int) -> int:
        self.seen.append((threading.current_thread(), asyncio.current_task()))
        if self.gate is not None:
            await self.gate.wait()
        return x + 1


class Stubborn:
    """A callable object whose ``__call__`` is a coroutine function that waits for what
    never comes. Each call notes its task and the token it was handed, and each cancel it
    is given. Unless it ``stops``, it goes on after a cancel, awaiting ``release``, and
    so is abandoned; once released it returns its token."""

    def __init__(self, *, stops: bool = False) -> None:
        self.release = asyncio.Event()
        self.stops = stops
        self.calls: list[tuple[asyncio.Task | None, Any]] = []
        self.cancels = 0
        self.ended = 0

    async def __call__(self, x: Any) -> Any:
        self.calls.append((asyncio.current_task(), x))
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancels += 1
            if self.stops:
                raise
            await self.release.wait()
        finally:
            self.ended += 1
        return x


def coroutine_function(function: Callable[..., Any]) -> Callable[..., Any]:
    """``function``, a callable object, as a coroutine function."""

    async def work(x: Any) -> Any:
        return await function(x)

    return work


FORMS = {"a coroutine function": coroutine_function, "a callable object": lambda function: function}


class Pages:
    """A callable object whose ``__call__`` is an async generator function."""

    async def __call__(self, x: int):
        yield x


async def pages(x: int):
    yield x


class Adder:
    """A callable object whose ``__call__`` is a coroutine function taking a constant
    ``by`` beside its token: given within a ``functools.partial``."""

    def __init__(self) -> None:
        self.seen: list[tuple[threading.Thread, asyncio.Task | None]] = []

    async def __call__(self, x: int, by: int) -> int:
        self.seen.append((threading.current_thread(), asyncio.current_task()))
        await asyncio.sleep(0)
        return x + by


async def add(x: int, by: int) -> int:
    return x + by


def lane(function, *, tokens=(1,), clock: Clock | None = None, net: dict | None = None, **transition) -> Net:
    """``In -(Work)-> Out`` with ``tokens`` in ``In``; ``net`` holds the net's own settings."""
    return NetOperations.build([
        Place("In", int, list(tokens)),
        Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **transition),
    ], exposed=True, clock=clock, **(net or {}))


async def turns(n: int = 20) -> None:
    """``n`` turns of the event loop."""
    for _ in range(n):
        await asyncio.sleep(0)


def cause_of(firing) -> BaseException | None:
    """The cause of a failed firing's ``TransitionFailedError``."""
    error = firing.outcome.error if firing is not None and firing.outcome is not None else None
    return None if error is None else error.__cause__


WITHIN_PARTIALS = {
    "a partial of a coroutine function": functools.partial(add, by=1),
    "a partial of a callable object": functools.partial(Adder(), by=1),
    "partials within partials of a callable object": functools.partial(functools.partial(Adder(), by=1)),
}
GENERATORS_WITHIN_PARTIALS = {
    "a partial of an async generator function": functools.partial(pages),
    "a partial of an async generator object": functools.partial(Pages()),
    "partials within partials of an async generator object": functools.partial(functools.partial(Pages())),
}


class TestItsForm:
    def test_a_coroutine_function_or_a_callable_object_whose_call_is_one_is_async(self):
        class Plain:
            def __call__(self, x: int) -> int:
                return x

        assert AsyncFunctions.is_async(Courier()) and AsyncFunctions.is_async(coroutine_function(Courier()))
        assert not AsyncFunctions.is_async(Plain()) and not AsyncFunctions.is_async(lambda x: x)
        assert not AsyncFunctions.is_async_generator(Courier())

    @pytest.mark.parametrize("function", [pages, Pages()], ids=["itself", "through __call__"])
    def test_an_async_generator_function_is_refused_when_the_net_is_built_saying_why(self, function):
        with pytest.raises(ValueError) as raised:
            lane(function)
        message = str(raised.value)
        assert "transition 'Work' has the transition function " in message
        assert (
            "an async generator function, which gives a value at each step of its iteration; a transition function "
            "gives its one result as it returns. Write it as a coroutine function, async def without yield, that "
            "returns it"
        ) in message
        assert AsyncFunctions.is_async_generator(function) and not AsyncFunctions.is_async(function)

    @pytest.mark.parametrize("function", list(WITHIN_PARTIALS.values()), ids=list(WITHIN_PARTIALS))
    def test_one_within_partials_is_judged_as_what_it_wraps(self, function):
        assert AsyncFunctions.is_async(function) and not AsyncFunctions.is_async_generator(function)
        assert not AsyncFunctions.is_async(functools.partial(lambda x, by: x + by, by=1))

    @pytest.mark.parametrize("function", list(GENERATORS_WITHIN_PARTIALS.values()), ids=list(GENERATORS_WITHIN_PARTIALS))
    def test_an_async_generator_within_partials_is_refused_when_the_net_is_built(self, function):
        assert AsyncFunctions.is_async_generator(function) and not AsyncFunctions.is_async(function)
        with pytest.raises(ValueError, match="an async generator function, which gives a value at each step"):
            lane(function)

    def test_a_partial_of_a_callable_object_whose_call_is_a_coroutine_function_runs_as_a_task_and_lands(self):
        adder = Adder()
        net = lane(functools.partial(adder, by=2))

        async def go():
            firing = await NetOperations.fire(net, "Work", wait=True)
            return firing, threading.current_thread(), asyncio.current_task()

        firing, loop_thread, caller = asyncio.run(go())
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        [(thread, task)] = adder.seen
        assert thread is loop_thread and task is not None and task is not caller
        assert net.place("Out").tokens == [3]

    def test_a_partial_of_a_callable_object_whose_call_is_a_coroutine_function_takes_no_share_of_a_thread(self):
        with pytest.raises(ValueError, match="declares per_thread=2, but its transition function runs async, on the event loop"):
            lane(functools.partial(Adder(), by=2), per_thread=2)


@pytest.mark.parametrize("form", FORMS)
class TestItRunsAsATask:
    def test_each_launch_is_a_task_of_its_own_on_the_loop_running_at_it(self, form):
        courier = Courier()
        net = lane(FORMS[form](courier), tokens=(1, 2), auto_concurrency=2)

        async def go():
            firings = await NetOperations.step(net, wait=True)
            return firings, threading.current_thread(), asyncio.current_task()

        firings, loop_thread, caller = asyncio.run(go())
        assert len(firings) == 2 and all(f.outcome is not None and f.outcome.landed for f in firings)
        [(first_thread, first), (second_thread, second)] = courier.seen
        assert first_thread is loop_thread and second_thread is loop_thread, "never on a thread of the library's"
        assert first is not None and second is not None and len({id(first), id(second), id(caller)}) == 3
        assert sorted(net.place("Out").tokens) == [2, 3]

    @pytest.mark.asyncio
    async def test_it_takes_no_thread_so_a_step_with_one_launches_every_firing_auto_concurrency_allows(self, form):
        gate = asyncio.Event()
        courier = Courier(gate)
        net = lane(FORMS[form](courier), tokens=(1, 2, 3), auto_concurrency=3)
        firings = await NetOperations.step(net, threads=1)
        assert len(firings) == 3
        await until(lambda: len(courier.seen) == 3)
        assert all(firing.outcome is None for firing in firings), "all three in flight at once"
        gate.set()
        outcomes = await NetOperations.wait(net, firings)
        assert all(outcome is not None and outcome.landed for outcome in outcomes)
        assert sorted(net.place("Out").tokens) == [2, 3, 4]

    def test_declared_inline_it_is_refused_when_the_net_is_built(self, form):
        with pytest.raises(ValueError, match="'Work' declares its transition function inline, but the function is async"):
            lane(FORMS[form](Courier()), inline=True)

    def test_a_share_of_a_thread_declared_for_it_is_refused_when_the_net_is_built(self, form):
        with pytest.raises(ValueError, match="declares per_thread=2, but its transition function runs async, on the event loop"):
            lane(FORMS[form](Courier()), per_thread=2)

    def test_its_launch_with_no_loop_running_is_refused_before_anything_is_taken(self, form):
        net = lane(FORMS[form](Courier()))
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Fire("Work"))
        with pytest.raises(RuntimeError, match="none is running"):
            Runner.drain_inbox(ctx)
        assert net.place("In").tokens == [1] and FiringCounts.of_net(net) == Counts()

    def test_a_reservation_needs_no_loop_and_its_launch_does(self, form):
        net = lane(FORMS[form](Courier()), waits_for_launch=True)
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(Fire("Work"))
        assert Runner.drain_inbox(ctx) == 1
        reserved = Counts(reserved=1)
        assert FiringCounts.of_net(net) == reserved and net.place("In").tokens == []
        ctx.inbox.put_nowait(Launch("Work"))
        with pytest.raises(RuntimeError, match="none is running"):
            Runner.drain_inbox(ctx)
        assert FiringCounts.of_net(net) == reserved and len(NetOperations.firings_reserved(net)) == 1
        firing = asyncio.run(NetOperations.launch(net, "Work", wait=True))
        assert firing.outcome is not None and firing.outcome.landed and net.place("Out").tokens == [2]


class TestItIsStopped:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("form", FORMS)
    async def test_past_its_limit_it_runs_on_until_a_call_notices_and_cancels_it_leaving_nothing_abandoned(self, form):
        source = ManualTime(NINE)
        function = Stubborn(stops=True)
        net = lane(FORMS[form](function), clock=Clock.real(source), real_time_limit=LIMIT)
        firing = await NetOperations.fire(net, "Work")
        await until(lambda: bool(function.calls))
        source.move_on(PAST_THE_LIMIT)
        await turns()
        assert function.cancels == 0 and firing is not None and firing.outcome is None, "no timer of its own stops it"
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.kind == "timed_out"
        cause = cause_of(firing)
        assert isinstance(cause, TimedOutError) and not cause.abandoned and cause.begun
        assert str(cause).endswith(": its async function was stopped, and nothing runs on")
        assert (function.cancels, function.ended) == (1, 1), "stopped in the one turn it was given"
        assert AbandonedFunctions.of(net) == ()
        assert net.place("In").tokens == [1] and net.place("Out").tokens == []

    @pytest.mark.asyncio
    async def test_past_its_deadline_advance_alone_fails_nothing_and_the_next_call_stops_it(self):
        function = Stubborn(stops=True)
        net = lane(function, clock=Clock.simulated(NINE), net_time_deadline=Timings.after(datetime.timedelta(minutes=5)))
        firing = await NetOperations.fire(net, "Work")
        await until(lambda: bool(function.calls))
        NetOperations.advance(net)
        await turns()
        assert function.cancels == 0 and firing is not None and firing.outcome is None
        await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        assert "its async function was stopped, and nothing runs on" in str(cause_of(firing))
        assert (function.cancels, function.ended) == (1, 1) and AbandonedFunctions.of(net) == ()
        assert net.place("In").tokens == [1]

    @pytest.mark.asyncio
    async def test_one_that_goes_on_after_its_turn_is_abandoned_its_tokens_in_use_until_its_task_ends(self):
        source = ManualTime(NINE)
        function = Stubborn()
        net = NetOperations.build([
            Place("In", int, [1]), Place("Out", int), Place("Bin", int),
            Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=LIMIT),
            Transition("Wipe", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Bin")]),
        ], exposed=True, record_events=True, clock=Clock.real(source))
        wipe = net.transition_named("Wipe")
        assert wipe is not None
        firing = await NetOperations.fire(net, "Work")
        await until(lambda: bool(function.calls))
        source.move_on(PAST_THE_LIMIT)
        await NetOperations.catch_up(net)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "timed_out"
        cause = cause_of(firing)
        assert isinstance(cause, TimedOutError) and cause.abandoned
        assert [(found.transition, found.firing) for found in AbandonedFunctions.of(net)] == [("Work", 1)]
        assert net.place("In").tokens == [1], "back in its place"
        assert TransitionStatuses.of(net, wipe.name).enabling == WAITING, "and in use"
        with pytest.raises(FunctionStillRunningError):
            await NetOperations.fire(net, "Wipe")
        function.release.set()
        await until(lambda: function.ended == 1)
        await NetOperations.catch_up(net)  # the next call tells its return
        assert AbandonedFunctions.of(net) == () and TransitionStatuses.of(net, wipe.name).enabling == ONE
        assert [event for event in net.drain_events() if isinstance(event, FunctionReturned)] == [
            FunctionReturned(firing=1, transition="Work"),
        ]
        assert net.place("Out").tokens == [], "its late result went nowhere"

    def test_one_that_never_awaits_cannot_be_stopped_and_fails_as_timed_out_when_it_returns(self):
        source = ManualTime(NINE)

        async def holds_the_loop(x: int) -> int:
            source.move_on(PAST_THE_LIMIT)  # its limit passes while it holds the loop
            return x + 1

        net = lane(holds_the_loop, clock=Clock.real(source), real_time_limit=LIMIT)
        firing = asyncio.run(NetOperations.fire(net, "Work", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "timed_out"
        cause = cause_of(firing)
        assert isinstance(cause, TimedOutError) and not cause.abandoned
        assert str(cause).endswith(": it ended late, and its result is refused")
        assert net.place("Out").tokens == [] and net.place("In").tokens == [1]


class TestATaskCancelledFromOutsideTheLibrary:
    @pytest.mark.asyncio
    async def test_fails_its_firing_as_cancelled_whatever_tries_remain(self):
        function = Stubborn(stops=True)
        net = lane(function, tries=3, net={"record_events": True})
        firing = await NetOperations.fire(net, "Work")
        await until(lambda: bool(function.calls))
        [(task, _token)] = function.calls
        assert task is not None
        task.cancel()
        await until(task.done)
        await NetOperations.catch_up(net)
        assert firing is not None and firing.outcome is not None and firing.outcome.kind == "cancelled"
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, failed=1)
        assert not [event for event in net.drain_events() if isinstance(event, (TryFailed, TryLaunched))]
        assert len(function.calls) == 1 and net.place("In").tokens == [1] and AbandonedFunctions.of(net) == ()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("mode", list(ExecutionMode))
    async def test_ends_a_run_since_no_cancel_was_asked_for(self, mode):
        function = Stubborn(stops=True)
        net = lane(function)
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
        await until(lambda: bool(function.calls))
        [(task, _token)] = function.calls
        assert task is not None
        task.cancel()
        with pytest.raises(TransitionFailedError) as raised:
            await asyncio.wait_for(run, 5)
        assert isinstance(raised.value.__cause__, asyncio.CancelledError)
        assert net.place("In").tokens == [1]


class TestAnAbandonedOneWhoseLoopCloses:
    """An abandoned transition function's task still pending as its loop closes can
    never run again: it counts as returned, told by the next call on its net as a
    return is, and nothing waits for it for good."""

    @pytest.fixture
    def function(self):
        """A transition function that goes on after a cancel. Its task, left pending on
        a closed loop, is let go of and collected as the test ends, so that asyncio
        says it was destroyed pending within the test."""
        function = Stubborn()
        yield function
        function.calls.clear()
        gc.collect()

    @staticmethod
    def net(function: Stubborn, source: ManualTime) -> Net:
        """``In -(Work)-> Out``, ``Work`` limited and switched off when it fails, with
        ``Free``, a quick transition of its own, ``Spare -> Out``."""
        return NetOperations.build([
            Place("In", int, [1]), Place("Spare", int, [2]), Place("Out", int),
            Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=LIMIT, switched_off_when_failed=True),
            Transition("Free", lambda x: x, inputs=[Arcs.take("x", "Spare")], outputs=[Arcs.output("y", "Out")]),
        ], exposed=True, record_events=True, clock=Clock.real(source))

    @staticmethod
    def abandoned_then_closed(net: Net, function: Stubborn, source: ManualTime) -> None:
        """Fire ``Work`` on an event loop of its own and run it past its limit: the call
        that notices stops it, and it goes on, abandoned. Then close that loop, its task
        pending."""
        loop = asyncio.new_event_loop()
        try:
            async def abandon() -> None:
                await NetOperations.fire(net, "Work")
                await until(lambda: bool(function.calls))
                source.move_on(PAST_THE_LIMIT)
                await NetOperations.catch_up(net)

            loop.run_until_complete(abandon())
        finally:
            loop.close()
        [(task, _token)] = function.calls
        assert task is not None and not task.done() and function.cancels == 1, "pending on a loop that has closed"
        assert [(found.transition, found.firing) for found in AbandonedFunctions.of(net)] == [("Work", 1)]

    def test_the_next_call_tells_it_returned_and_a_fire_launches(self, function):
        source = ManualTime(NINE)
        net = lane(function, tokens=(1, 2), clock=Clock.real(source), real_time_limit=LIMIT, net={"record_events": True})
        self.abandoned_then_closed(net, function, source)
        assert len(AbandonedFunctions.of(net)) == 1, "nothing has looked yet"
        function.stops = True

        async def go():
            firing = await NetOperations.fire(net, "Work")
            assert firing is not None and firing.id == 2 and firing.outcome is None, "it launched"
            await NetOperations.cancel_in_flight(net)  # it stops at the cancel

        asyncio.run(go())
        assert AbandonedFunctions.of(net) == ()
        assert [event for event in net.drain_events() if isinstance(event, FunctionReturned)] == [
            FunctionReturned(firing=1, transition="Work"),
        ]

    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_a_run_that_would_wait_for_it_carries_on(self, function, mode):
        source = ManualTime(NINE)
        net = self.net(function, source)
        self.abandoned_then_closed(net, function, source)
        assert "Work" in net.switched_off

        async def go():
            return await asyncio.wait_for(Runner.run(RunContext(net=net, mode=mode)), 5)

        summary = asyncio.run(go())
        assert summary.quiesced and net.place("Out").tokens == [2] and AbandonedFunctions.of(net) == ()
        assert [event for event in net.drain_events() if isinstance(event, FunctionReturned)] == [
            FunctionReturned(firing=1, transition="Work"),
        ]

    def test_a_wake_at_a_transition_function_s_return_ends_at_once_and_tells_nothing(self, function):
        source = ManualTime(NINE)
        net = self.net(function, source)
        self.abandoned_then_closed(net, function, source)
        asyncio.run(asyncio.wait_for(NetOperations.until_returned(net), 5))
        assert len(AbandonedFunctions.of(net)) == 1, "told by a call, not by the wait"
        asyncio.run(NetOperations.catch_up(net))
        assert AbandonedFunctions.of(net) == ()

    def test_a_wait_for_its_return_under_the_loop_that_abandoned_it_ends_once_its_own_loop_has_closed(self, function):
        """Its task's loop is not the loop that abandoned it: a call under another loop
        noticed it past its limit while its own was idle, then its own closed."""
        source = ManualTime(NINE)
        net = self.net(function, source)
        own = asyncio.new_event_loop()

        async def launch() -> None:
            await NetOperations.fire(net, "Work")
            await until(lambda: bool(function.calls))

        async def go() -> None:
            source.move_on(PAST_THE_LIMIT)
            await NetOperations.catch_up(net)  # stops it under this loop: it goes on, abandoned
            [record] = AbandonedFunctions.of(net)
            assert record.loop is asyncio.get_running_loop()
            own.close()
            await asyncio.wait_for(AbandonedFunctions.returned(record), 5)

        try:
            own.run_until_complete(launch())
            asyncio.run(go())
        finally:
            own.close()
        assert len(AbandonedFunctions.of(net)) == 1, "told by a call, not by the wait"


class TestItsTries:
    @pytest.mark.asyncio
    async def test_each_try_is_a_new_task_handed_its_tokens_afresh_and_one_stopped_at_its_limit_is_tried_again(self):
        source = ManualTime(NINE)
        calls: list[tuple[asyncio.Task | None, list[int]]] = []

        async def coat(x: list[int]) -> list[int]:
            calls.append((asyncio.current_task(), list(x)))
            x.append(len(calls))  # changes the copy it was handed
            if len(calls) == 1:
                await asyncio.Event().wait()  # never returns: stopped at its limit
            return x

        net = NetOperations.build([
            Place("In", list[int], [[0]]), Place("Out", list[int]),
            Transition("Work", coat, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=LIMIT, tries=2, wait_between_tries=AT_ONCE),
        ], exposed=True, record_events=True, clock=Clock.real(source))
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        await until(lambda: len(calls) == 1)
        source.move_on(PAST_THE_LIMIT)
        await NetOperations.catch_up(net)  # stops the first try and launches the second, due at once
        await NetOperations.wait(net, [firing])
        assert firing.outcome is not None and firing.outcome.landed
        [(first, first_x), (second, second_x)] = calls
        assert first is not None and second is not None and first is not second, "a new task for each try"
        assert first.cancelled(), "the first try was stopped"
        assert first_x == second_x == [0], "each try handed its token afresh"
        assert net.place("Out").tokens == [[0, 2]]
        assert [(event.try_number, event.kind) for event in net.drain_events() if isinstance(event, TryFailed)] == [
            (1, "timed_out"),
        ]

    @pytest.mark.asyncio
    async def test_a_try_stopped_at_its_limit_that_goes_on_holds_its_next_try_until_its_task_lets_go(self):
        source = ManualTime(NINE)
        function = Stubborn()
        net = lane(function, clock=Clock.real(source), real_time_limit=LIMIT, tries=2, wait_between_tries=AT_ONCE,
                   net={"record_events": True})
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        await until(lambda: len(function.calls) == 1)
        source.move_on(PAST_THE_LIMIT)
        await NetOperations.catch_up(net)
        assert [(found.transition, found.firing) for found in AbandonedFunctions.of(net)] == [("Work", 1)]
        assert len(NetOperations.firings_between_tries(net)) == 1 and firing.outcome is None
        assert net.place("In").tokens == [], "its token held between tries"
        await NetOperations.catch_up(net)
        await turns()
        assert len(function.calls) == 1, "its next try, though due, waits while the stopped try's task runs"
        function.release.set()
        await until(lambda: function.ended == 1)
        function.stops = True
        await NetOperations.catch_up(net)  # tells the return and launches the next try
        assert AbandonedFunctions.of(net) == ()
        await until(lambda: len(function.calls) == 2)
        [(first, _), (second, handed)] = function.calls
        assert second is not None and second is not first and handed == 1
        assert [
            type(event).__name__ for event in net.drain_events()
            if isinstance(event, (TryFailed, FunctionReturned, TryLaunched))
        ] == ["TryFailed", "FunctionReturned", "TryLaunched"]
        second.cancel()  # from outside the library: the firing fails as cancelled
        await until(second.done)
        await NetOperations.catch_up(net)
        assert firing.outcome is not None and firing.outcome.kind == "cancelled"
        assert net.place("In").tokens == [1]


class TestInABatchAndInANetInside:
    def test_a_batch_firing_is_one_task_handed_a_list_along_each_arc(self):
        calls: list[tuple[asyncio.Task | None, list[int]]] = []

        async def pack(x: list[int]) -> list[int]:
            calls.append((asyncio.current_task(), list(x)))
            return [n * 10 for n in x]  # one along the arc for each time

        net = NetOperations.build([
            Place("In", int, [1, 2, 3]), Place("Out", int),
            Transition("Pack", pack, inputs=[Arcs.take("x", "In", list_of=1)], outputs=[Arcs.output("y", "Out")],
                       batch=True),
        ], exposed=True)
        firing = asyncio.run(NetOperations.fire(net, "Pack", wait=True))
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        [(task, handed)] = calls
        assert task is not None and handed == [1, 2, 3], "one call in one task, handed each time's token"
        assert net.place("Out").tokens == [10, 20, 30]

    def test_a_firing_in_a_net_inside_runs_as_a_task_of_the_loop_running_the_call_on_the_net_around(self):
        courier = Courier()
        inner = lane(courier)
        outer = NetOperations.build([Place("Rooms", Net, [inner], nested=True)])

        async def go():
            firing = await NetOperations.fire(outer, wait=True)
            return firing, threading.current_thread(), asyncio.current_task()

        firing, loop_thread, caller = asyncio.run(go())
        assert firing is not None and firing.path and firing.outcome is not None and firing.outcome.landed
        [(thread, task)] = courier.seen
        assert thread is loop_thread and task is not None and task is not caller
        [carried] = outer.place("Rooms").tokens
        assert carried.place("Out").tokens == [2]
