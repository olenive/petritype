"""An abandoned function's share of the thread limit counts until its return is
told, and the call that tells it judges what it launches next by a count read after
it: a run's round, by its input and by its choice or step, whenever the function
returned, before the run or while it waited; and a ``fire``, a ``step`` and a
``launch``, where the function returns between the call's first look and its own
telling of the return. So a run never ends at rest, and no call is refused or
launches nothing, while a transition is firable and the told return left a thread
free.

``Slow``, on a thread, switched off when it fails, runs out of its real-time limit and
is abandoned, holding the one thread; ``Own``, on a thread, is firable. Real time is a
``ManualTime`` moved by the test; ``Slow`` waits at a gate the test opens, and its
return is awaited by the library's own signal. Nothing sleeps or polls."""

import asyncio
import datetime
import threading
from typing import Any

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ExecutionMode, Fire, ManualTime, Net, NetOperations, Place, RunContext, Runner,
    Transition,
)
from petritype.core.net_components import AbandonedFunction

NINE = datetime.datetime(2026, 12, 20, 9, tzinfo=datetime.timezone.utc)
LIMIT = 5.0
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]


async def turns(n: int = 50) -> None:
    """``n`` turns of the event loop."""
    for _ in range(n):
        await asyncio.sleep(0)


class Kiln:
    """``A -(Slow)-> Done`` and ``B -(Own)-> Done``, one token in each of ``A`` and ``B``,
    real time read from ``source``. ``Slow`` waits at ``gate``, its limit five seconds,
    switched off when it fails; ``Own`` returns at once, and waits for its launch when
    ``reserved``."""

    def __init__(self, reserved: bool = False) -> None:
        self.source = ManualTime(NINE)
        self.begun, self.gate = threading.Event(), threading.Event()
        self.net: Net = NetOperations.build([
            Place("A", int, [1]), Place("B", int, [2]), Place("Done", int),
            Transition("Slow", self.slow, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Done")],
                       real_time_limit=LIMIT, switched_off_when_failed=True),
            Transition("Own", lambda x: x, inputs=[Arcs.take("x", "B")], outputs=[Arcs.output("y", "Done")],
                       waits_for_launch=reserved),
        ], clock=Clock.real(self.source), record_events=True)

    def slow(self, x: int) -> int:
        self.begun.set()
        assert self.gate.wait(5), "the test never opened the gate"
        return x

    async def abandon(self) -> AbandonedFunction:
        """Fire ``Slow`` on the one thread and, once it has begun, move real time to its
        limit: a call fails it and abandons its function, which holds the thread until
        its return is told, and switches it off. Its record."""
        firing = await NetOperations.fire(self.net, "Slow", threads=1)
        assert firing is not None
        assert await asyncio.to_thread(self.begun.wait, 5), "Slow never began"
        self.source.move_on(datetime.timedelta(seconds=LIMIT))
        assert await NetOperations.catch_up(self.net) == [firing]
        assert firing.outcome is not None and firing.outcome.kind == "timed_out"
        assert "Slow" in self.net.switched_off
        [record] = AbandonedFunctions.of(self.net)
        return record

    async def returned(self, record: AbandonedFunction) -> None:
        """Open the gate and wait, by the library's signal, until ``Slow`` has returned;
        nothing tells it."""
        self.gate.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        assert AbandonedFunctions.of(self.net) == (record,), "not yet told"

    def own_landed(self) -> None:
        assert self.net.place("B").tokens == [] and self.net.place("Done").tokens == [2], "Own launched and landed"
        assert AbandonedFunctions.of(self.net) == ()


@pytest.mark.parametrize("mode", MODES)
def test_a_run_launches_on_the_thread_a_return_it_told_gave_back(mode: ExecutionMode):
    """The run waits for ``Slow``, switched off when it failed, and ``Slow`` returns.
    The round that tells its return launches ``Own`` on the thread it gave back, which
    lands, and only then is the run at rest."""
    kiln = Kiln()

    async def go() -> Any:
        record = await kiln.abandon()
        run = asyncio.ensure_future(Runner.run(RunContext(kiln.net, mode=mode, threads=1)))
        await turns()
        assert not run.done(), "the run waits for Slow"
        await kiln.returned(record)
        return await asyncio.wait_for(run, 5)

    summary = asyncio.run(go())
    kiln.own_landed()
    assert summary.quiesced and summary.counts.landed == 1


def returns_first(monkeypatch: pytest.MonkeyPatch, kiln: "Kiln", record: AbandonedFunction) -> None:
    """Have ``Slow`` return as the next refusal of a launch while an abandoned function
    runs is asked (``AbandonedFunctions.ensure_none``), before that refusal tells its
    return: after the call has read its threads in use."""
    tell = AbandonedFunctions.ensure_none
    held = [record]

    def first(net: Net, act: str) -> None:
        if held:
            kiln.gate.set()
            assert held.pop().returned.wait(5), "Slow never returned"
        tell(net, act)

    monkeypatch.setattr(AbandonedFunctions, "ensure_none", staticmethod(first))


@pytest.mark.parametrize("mode", MODES)
def test_a_run_s_input_launches_on_the_thread_a_return_it_told_gave_back(
    monkeypatch: pytest.MonkeyPatch, mode: ExecutionMode,
):
    """The run waits for ``Slow`` and a ``Fire`` of ``Own`` arrives, strict; ``Slow``
    returns once the round has read its threads in use, before the fire tells its return.
    The fire launches ``Own`` on the thread the return gave back, rather than refuse
    it for want of one."""
    kiln = Kiln()

    async def go() -> Any:
        record = await kiln.abandon()
        inbox: asyncio.Queue = asyncio.Queue()
        run = asyncio.ensure_future(
            Runner.run(RunContext(kiln.net, mode=mode, threads=1, inbox=inbox, strict=True)),
        )
        await turns()
        assert not run.done(), "the run waits for Slow"
        returns_first(monkeypatch, kiln, record)
        inbox.put_nowait(Fire("Own"))
        return await asyncio.wait_for(run, 5)

    summary = asyncio.run(go())
    kiln.own_landed()
    assert summary.counts.landed == 1


@pytest.mark.parametrize("how", ["fire by name", "fire", "step", "launch"])
def test_a_call_launches_on_the_thread_a_return_gave_back_after_its_first_look(
    monkeypatch: pytest.MonkeyPatch, how: str,
):
    """``Slow`` returns after the call has looked at the net and read its threads in use, and
    before the call refuses a launch while an abandoned function runs, which tells the
    return: the call launches ``Own`` on the thread it gave back, a reservation of it
    for a ``launch``."""
    kiln = Kiln(reserved=how == "launch")

    async def go() -> None:
        if how == "launch":
            reserved = await NetOperations.fire(kiln.net, "Own")
            assert reserved is not None and reserved.reserved
        record = await kiln.abandon()
        returns_first(monkeypatch, kiln, record)
        if how == "fire by name":
            launched = [await NetOperations.fire(kiln.net, "Own", wait=True, threads=1)]
        elif how == "fire":
            launched = [await NetOperations.fire(kiln.net, wait=True, threads=1)]
        elif how == "step":
            launched = await NetOperations.step(kiln.net, wait=True, threads=1)
        else:
            launched = [await NetOperations.launch(kiln.net, "Own", wait=True, threads=1)]
        assert record.told, "Slow returned within the call, which told it"
        [firing] = launched
        assert firing is not None and firing.transition == "Own"
        assert firing.outcome is not None and firing.outcome.landed

    asyncio.run(go())
    kiln.own_landed()
