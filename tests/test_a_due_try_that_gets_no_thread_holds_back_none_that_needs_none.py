"""Where the machine gives no thread for a due try while a call counts, that try waits, and
so does every other whose function needs a thread; a try due after it whose function needs
none, inline or async, launches in the same call (rules/firing.md 15, 27). It was held back
until the next call. The clock reads a source moved by hand, and the function that
counts is gated on an event."""

import asyncio
import datetime
import threading

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, ManualTime, Net, NetOperations, Place, RunContext, Runner, ThreadLimits, Timings,
    Transition,
)
from petritype.core.firings import Flights
from tests.test_a_launch_with_no_thread_is_refused import cannot_start

NINE = datetime.datetime(2026, 12, 22, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)


class Desk:
    """``Slow``, on a thread, gated; and, each failing its first try and passing its
    second, due a second apart in this order: ``Charge`` on a thread, ``Ring``, inline
    or async, and ``Print`` on a thread."""

    def __init__(self, ring: str) -> None:
        self.tried: list[str] = []
        self.gate, self.source = threading.Event(), ManualTime(NINE)
        self.rang = asyncio.Event()

        def slow(slow: int) -> int:
            assert self.gate.wait(5), "the test never opened the gate"
            return slow

        async def rings(x: int) -> int:
            try:
                return self.once("Ring", x)
            finally:
                self.rang.set()

        def ring_now(x: int) -> int:
            try:
                return self.once("Ring", x)
            finally:
                self.rang.set()

        def tries(name: str, after: int, function, **how) -> list:
            return [
                Place(f"{name} in", int, [1]), Place(f"{name} out", int),
                Transition(name, function, inputs=[Arcs.take("x", f"{name} in")],
                           outputs=[Arcs.output("x", f"{name} out")], tries=2,
                           wait_between_tries=Timings.after(after * SECOND), **how),
            ]

        self.net: Net = NetOperations.build([
            Place("Slow in", int, [1]), Place("Slow out", int),
            Transition("Slow", slow, inputs=[Arcs.take("slow", "Slow in")], outputs=[Arcs.output("slow", "Slow out")]),
            *tries("Charge", 1, lambda x: self.once("Charge", x)),
            *(tries("Ring", 2, rings) if ring == "async" else tries("Ring", 2, ring_now, inline=True)),
            *tries("Print", 3, lambda x: self.once("Print", x)),
        ], clock=Clock.simulated(NINE, rate=1, source=self.source), exposed=True)

    def once(self, name: str, x: int) -> int:
        self.tried.append(name)
        if self.tried.count(name) == 1:
            raise ValueError(f"{name} failed at first")
        return x

    async def all_due_beside_slow(self) -> None:
        """Every try failed once, each next one due; ``Slow`` in flight."""
        for name in ("Charge", "Ring", "Print"):
            firing = await NetOperations.fire(self.net, name)
            assert firing is not None
            if not firing.between_tries:
                await NetOperations.until_returned(self.net)
                await NetOperations.catch_up(self.net)
            assert firing.between_tries
        self.rang.clear()
        await NetOperations.fire(self.net, "Slow")
        self.source.move_on(5 * SECOND)
        assert self.tried == ["Charge", "Ring", "Print"]

    def waiting(self) -> list[str]:
        """The transitions with a firing between tries."""
        return [each.transition.name for each in Flights.between_tries(self.net)]


@pytest.mark.parametrize("ring", ["inline", "async"])
@pytest.mark.parametrize("call", ["catch_up", "step", "fire"])
def test_a_call_launches_a_due_try_that_needs_no_thread_after_one_refused_a_thread(
    ring: str, call: str, monkeypatch: pytest.MonkeyPatch,
):
    async def go() -> None:
        desk = Desk(ring)
        try:
            await desk.all_due_beside_slow()
            with monkeypatch.context() as refusing:
                refusing.setattr(threading.Thread, "start", cannot_start)
                await getattr(NetOperations, call)(desk.net)
            assert desk.waiting() == ["Charge", "Print"], "each waits for a thread, and Ring needs none"
            assert ThreadLimits.of_net(desk.net).refused
            if ring == "async":
                await desk.rang.wait()
                await NetOperations.catch_up(desk.net)
            assert desk.tried == ["Charge", "Ring", "Print", "Ring"]
            assert desk.net.place("Ring out").tokens == [1]
        finally:
            desk.gate.set()
        await NetOperations.until_returned(desk.net)
        await NetOperations.cancel_in_flight(desk.net)

    asyncio.run(go())


@pytest.mark.parametrize("ring", ["inline", "async"])
@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_a_run_launches_a_due_try_that_needs_no_thread_after_one_refused_a_thread(
    ring: str, mode: ExecutionMode, monkeypatch: pytest.MonkeyPatch,
):
    """``Slow`` goes on until ``Ring`` has rung again, so the run would wait for ever if
    the try refused a thread held ``Ring``'s back."""
    async def go() -> None:
        desk = Desk(ring)
        try:
            await desk.all_due_beside_slow()
            with monkeypatch.context() as refusing:
                refusing.setattr(threading.Thread, "start", cannot_start)
                run = asyncio.ensure_future(Runner.run(RunContext(net=desk.net, mode=mode)))
                await asyncio.wait_for(desk.rang.wait(), 5)
                assert desk.waiting() == ["Charge", "Print"]
        finally:
            desk.gate.set()
        assert (await run).quiesced
        assert [desk.net.place(f"{name} out").tokens for name in ("Slow", "Charge", "Ring", "Print")] == [[1]] * 4

    asyncio.run(go())
