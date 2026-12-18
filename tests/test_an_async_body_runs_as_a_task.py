"""An async body runs as a task of the event loop running at its launch (``rules/firing.md``
14 to 18, ``rules/in-python.md`` 21 and 22): a coroutine function, or a callable object
whose ``__call__`` is one, wherever the library asks whether a body is async. It takes no
thread and none of the capacity in threads, is never inline, declares no ``per_thread`` but
1, and its launch with no loop running is refused before anything is taken. Past its
limit the call that notices cancels its task and gives it one turn. An async generator
function is no body, itself or through ``__call__``.

Each body here waits at a gate the test opens, or on a source of real time the test
moves, so nothing depends on how fast the machine is."""

import asyncio
import datetime
import threading

import pytest

from petritype import (
    Arcs,
    Clock,
    ControlSpec,
    Counts,
    FiringCounts,
    ManualTime,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    TimedOutError,
    Transition,
    apply_control,
)
from petritype.core.net_components import AbandonedFunctions, AsyncBodies
from firing_helpers import until

NINE = datetime.datetime(2026, 12, 18, 9, tzinfo=datetime.timezone.utc)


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


class Pages:
    """A callable object whose ``__call__`` is an async generator function."""

    async def __call__(self, x: int):
        yield x


async def pages(x: int):
    yield x


def lane(body, *, tokens=(1,), clock: Clock | None = None, **transition) -> Net:
    """``In -(Work)-> Out`` with ``tokens`` in ``In``."""
    return NetOperations.build([
        Place("In", int, list(tokens)),
        Place("Out", int),
        Transition("Work", body, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **transition),
    ], exposed=True, clock=clock)


class TestACallableObjectWhoseCallIsACoroutineFunction:
    def test_is_async_and_a_plain_callable_object_is_not(self):
        class Plain:
            def __call__(self, x: int) -> int:
                return x

        assert AsyncBodies.is_async(Courier()) and not AsyncBodies.is_async(Plain())
        assert not AsyncBodies.is_async_generator(Courier())

    def test_runs_as_a_task_of_its_own_on_the_loop_running_at_its_launch(self):
        courier = Courier()
        net = lane(courier)

        async def go():
            firing = await NetOperations.fire(net, "Work", wait=True)
            return firing, threading.current_thread(), asyncio.current_task()

        firing, loop_thread, caller = asyncio.run(go())
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        [(thread, task)] = courier.seen
        assert thread is loop_thread
        assert task is not None and task is not caller, "a task of its own"
        assert net.place("Out").tokens == [2]

    @pytest.mark.asyncio
    async def test_takes_no_thread_so_a_step_with_one_launches_every_firing_auto_concurrency_allows(self):
        gate = asyncio.Event()
        courier = Courier(gate)
        net = lane(courier, tokens=(1, 2, 3), auto_concurrency=3)
        firings = await NetOperations.step(net, threads=1)
        assert len(firings) == 3
        await until(lambda: len(courier.seen) == 3)
        assert all(firing.outcome is None for firing in firings), "all three in flight at once"
        gate.set()
        outcomes = await NetOperations.wait(net, firings)
        assert all(outcome is not None and outcome.landed for outcome in outcomes)
        assert sorted(net.place("Out").tokens) == [2, 3, 4]

    def test_declared_inline_is_refused_when_the_net_is_built(self):
        with pytest.raises(ValueError, match="'Work' declares its body inline, but the body is async"):
            lane(Courier(), inline=True)

    def test_declaring_a_share_of_a_thread_is_refused_when_the_net_is_built(self):
        with pytest.raises(ValueError, match="declares per_thread=2, but its body runs async, on the event loop"):
            lane(Courier(), per_thread=2)

    def test_its_launch_with_no_loop_running_is_refused_before_anything_is_taken(self):
        net = lane(Courier())
        ctx = RunContext(net=net, inbox=asyncio.Queue())
        ctx.inbox.put_nowait(apply_control(ctx, ControlSpec.fire("Work", "Work"), None))
        with pytest.raises(RuntimeError, match="none is running"):
            Runner.drain_inbox(ctx)
        assert net.place("In").tokens == [1] and FiringCounts.of_net(net) == Counts()

    @pytest.mark.asyncio
    async def test_past_its_limit_its_task_is_cancelled_and_nothing_is_abandoned(self):
        source = ManualTime(NINE)
        gate = asyncio.Event()
        courier = Courier(gate)
        net = lane(courier, clock=Clock.real(source), real_time_limit=0.05)
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        await until(lambda: bool(courier.seen))
        source.move_on(datetime.timedelta(seconds=1))
        [ended] = await NetOperations.catch_up(net)
        assert ended is firing and firing.outcome is not None and firing.outcome.kind == "timed_out"
        cause = firing.outcome.error.__cause__ if firing.outcome.error is not None else None
        assert isinstance(cause, TimedOutError) and not cause.abandoned
        assert str(cause).endswith(": its body was cancelled")
        assert AbandonedFunctions.of(net) == ()
        assert net.place("In").tokens == [1] and net.place("Out").tokens == []


class TestAnAsyncGeneratorFunctionIsNoBody:
    @pytest.mark.parametrize("body", [pages, Pages()], ids=["itself", "through __call__"])
    def test_refused_when_the_net_is_built_saying_why(self, body):
        with pytest.raises(ValueError) as raised:
            lane(body)
        message = str(raised.value)
        assert "transition 'Work' has the body " in message
        assert (
            "an async generator function, which gives a value at each step of its iteration; a body gives its one "
            "result as it returns. Write it as a coroutine function, async def without yield, that returns it"
        ) in message
        assert AsyncBodies.is_async_generator(body) and not AsyncBodies.is_async(body)
