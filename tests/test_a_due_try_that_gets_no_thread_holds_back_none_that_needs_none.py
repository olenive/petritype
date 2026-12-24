"""Where the machine gives no thread for a due try while a call counts, that try waits, and
so does every other whose function needs a thread; a try due after it whose function needs
none, inline or async, launches in the same call (rules/firing.md 15, 27). It was held back
until the next call. With no call counting, the call or the run ends with the refusal, and
every try due after the one refused waits behind it, one that needs no thread included, as
a call that fails launches nothing more (rules/firing.md 2). The clock reads a source moved by hand, and the function that
counts is gated on an event."""

import asyncio
import datetime
import threading

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, ManualTime, Net, NetOperations, Place, RunContext, Runner, ThreadLimits, Timings,
    ThreadUnavailableError, Transition, petri_net,
)
from petritype.core.firings import Flights
from tests.test_a_launch_with_no_thread_is_refused import cannot_start
from tests.test_runner_owner import Harness, methods

NINE = datetime.datetime(2026, 12, 22, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)


class Desk:
    """``Slow``, on a thread, gated; and, each failing its first try and passing its
    second, due a second apart in this order: ``Charge`` on a thread, ``Ring``, inline
    or async, and ``Print`` on a thread; and, given
    ``booking``, ``Book``, inline, which waits for its launch."""

    def __init__(self, ring: str, booking: bool = False) -> None:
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
            Place("Bookings", int, [1] if booking else []),
            Transition("Book", lambda booking: None, inputs=[Arcs.take("booking", "Bookings")], inline=True,
                       waits_for_launch=True),
        ], clock=Clock.simulated(NINE, rate=1, source=self.source), exposed=True)

    def once(self, name: str, x: int) -> int:
        self.tried.append(name)
        if self.tried.count(name) == 1:
            raise ValueError(f"{name} failed at first")
        return x

    async def all_due_beside_slow(self) -> None:
        """Every try failed once, each next one due; ``Slow`` in flight."""
        await self.all_due(slow=True)

    async def all_due(self, slow: bool = False) -> None:
        """Every try failed once, each next one due; with ``slow``, ``Slow`` in flight, and
        else no call of a function on a thread counting."""
        for name in ("Charge", "Ring", "Print"):
            firing = await NetOperations.fire(self.net, name)
            assert firing is not None
            if not firing.between_tries:
                await NetOperations.until_returned(self.net)
                await NetOperations.catch_up(self.net)
            assert firing.between_tries
        self.rang.clear()
        if slow:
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


# --- with no call counting ------------------------------------------------------------------------------


CALLS = {
    "catch_up": lambda net, charge: NetOperations.catch_up(net),
    "a step": lambda net, charge: NetOperations.step(net),
    "a fire": lambda net, charge: NetOperations.fire(net),
    "a fire by name": lambda net, charge: NetOperations.fire(net, "Slow"),
    "a launch": lambda net, charge: NetOperations.launch(net, "Book"),
    "a cancel": lambda net, charge: NetOperations.cancel(net, "Book"),
    "a wait": lambda net, charge: NetOperations.wait(net, [charge]),
    "a sequential run": lambda net, charge: Runner.run(RunContext(net=net)),
    "a concurrent run": lambda net, charge: Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)),
}


@pytest.mark.parametrize("ring", ["inline", "async"])
@pytest.mark.parametrize("call", list(CALLS))
def test_with_no_call_counting_the_tries_due_after_one_refused_a_thread_wait_behind_it(
    ring: str, call: str, monkeypatch: pytest.MonkeyPatch,
):
    """Each call ends with the refusal, as often as it is made, and nothing launches; once a
    thread can be had, the next launches them all, the earliest due first."""
    async def go() -> None:
        desk = Desk(ring, booking=True)
        booked = await NetOperations.fire(desk.net, "Book")
        assert booked is not None and booked.reserved
        await desk.all_due()
        charge = Flights.between_tries(desk.net)[0].handle
        with monkeypatch.context() as refusing:
            refusing.setattr(threading.Thread, "start", cannot_start)
            for _again in range(2):
                with pytest.raises(ThreadUnavailableError, match="'Charge' did not launch") as refused:
                    await CALLS[call](desk.net, charge)
                assert "its firing 2 stays between tries, its next try due" in str(refused.value)
                assert desk.waiting() == ["Charge", "Ring", "Print"] and booked.reserved
                assert desk.tried == ["Charge", "Ring", "Print"] and desk.net.place("Slow in").tokens == [1]
        order = []
        NetOperations.observe(desk.net, lambda event, _path, _net: order.append(event.transition)
                              if type(event).__name__ == "TryLaunched" else None)
        await NetOperations.catch_up(desk.net)
        assert order == ["Charge", "Ring", "Print"]
        await NetOperations.cancel_in_flight(desk.net)

    asyncio.run(go())


@pytest.mark.asyncio
@pytest.mark.parametrize("running", [False, True], ids=["not running", "running"])
async def test_a_wake_of_the_runner_launches_no_try_due_after_one_refused_a_thread(
    running: bool, monkeypatch: pytest.MonkeyPatch,
):
    """The wake tells the refusal, or a started net stops on it, and ``Ring``, inline, due
    by then too, does not launch."""
    calls: list[str] = []

    def once(name: str):
        def work(x: int) -> None:
            calls.append(name)
            if calls.count(name) == 1:
                raise ValueError("not yet")
        return work

    @petri_net(name="desk")
    def shop() -> Net:
        return NetOperations.build([
            node for name, after, inline in (("Charge", 1, False), ("Ring", 2, True)) for node in (
                Place(f"{name} in", int, [1]),
                Transition(name, once(name), inputs=[Arcs.take("x", f"{name} in")], inline=inline, tries=2,
                           wait_between_tries=Timings.after(after * SECOND)),
            )
        ], exposed=True)

    h = Harness(shop, real_time=ManualTime(NINE))
    clock = {"kind": "simulated", "start": "2026-12-22T09:00:00.000Z", "rate": 1}
    assert "result" in (await h.send("load", {"net": "desk", "params": {}, "threads": 4, "clock": clock}))[-1]
    for name in ("Charge", "Ring"):
        await h.send("fire", {"transition": name}, land=False)
    while len(h.owner._loaded.between) < 2:
        await h.land(again=False)
    if running:
        await h.send("start", {}, land=False)
    h.real_time.move_on(5 * SECOND)
    with monkeypatch.context() as refusing:
        refusing.setattr(threading.Thread, "start", cannot_start)
        lines: list[dict] = []
        while h.pending and not {"thread_unavailable", "execution_stopped"} & set(methods(lines)):
            lines += await h.land(again=False)
    told = methods(lines)
    assert ("execution_stopped" if running else "thread_unavailable") in told and "try_launched" not in told
    assert sorted(calls) == ["Charge", "Ring"]
