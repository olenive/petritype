"""A run asleep looks again as anything changes in its tree, whoever changes it, where it could
choose something then: at rest, to a due instant, and beside a firing in flight while it may
launch another (``rules/time.md`` 21). One that could choose nothing, its limit on launches
spent or, one firing at a time, with a firing of its own net in flight, sleeps on. A change that
gives a run nothing costs it one round, and two runs of a tree never wake one another in turn.

A bakery: ``Bake`` bakes dough, by its timing or at once; ``Proof`` is a room inside it, where
``Rise`` raises dough. No test waits by time: the clock is moved by hand, and a run asleep is known
by the wait it begins. A bound of 5 seconds is reached only by a run that never wakes."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Guards, ManualTime, NestedNets, Net, NetOperations, Place, RunContext, Runner,
    SubnetPlace, ThreadLimits, Timings, Transition,
)
from petritype.core.firings import Flights
from petritype.core.net_components import NetParams

NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> "asyncio.Queue[None]":
    """Has an entry each time a run falls asleep."""
    entries: asyncio.Queue[None] = asyncio.Queue()
    waited = Flights.until_any_returns_or_starts

    async def noted(*args: Any, **named: Any) -> None:
        entries.put_nowait(None)
        await waited(*args, **named)

    monkeypatch.setattr(Flights, "until_any_returns_or_starts", staticmethod(noted))
    return entries


async def asleep(waits: "asyncio.Queue[None]", run: "asyncio.Future[Any]") -> None:
    """Until the run falls asleep, or falls asleep again."""
    await asyncio.wait_for(waits.get(), 5)
    assert not run.done()


async def settled() -> None:
    """Everything that can go on without the clock or the test has."""
    for _turn in range(50):
        await asyncio.sleep(0)


class Bakery:
    """``Bake`` as ``baking`` declares it; ``Knead`` waits for ``kneaded``; a room ``Proof``."""

    def __init__(self, *more: Any, params: Optional[dict[str, Any]] = None, **baking: Any) -> None:
        self.source, self.kneaded, self.stop = ManualTime(NINE), asyncio.Event(), asyncio.Event()

        async def knead(flour: int) -> int:
            await self.kneaded.wait()
            return flour

        self.proof = NetOperations.build([
            Place("Cold", int), Place("Risen", int),
            Transition("Rise", lambda dough: dough, inline=True, inputs=[Arcs.take("dough", "Cold")],
                       outputs=[Arcs.output("risen", "Risen")]),
        ], exposed=True)
        self.net = NetOperations.build([
            Place("Dough", int), Place("Bread", int), Place("Flour", int), Place("Kneaded", int),
            SubnetPlace("Proof", self.proof), *more,
            Transition("Bake", lambda dough: dough, inline=True, inputs=[Arcs.take("dough", "Dough")],
                       outputs=[Arcs.output("bread", "Bread")], **baking),
            Transition("Knead", knead, inputs=[Arcs.take("flour", "Flour")], outputs=[Arcs.output("out", "Kneaded")]),
        ], params=params or {}, exposed=True, clock=Clock.simulated(NINE, rate=1, source=self.source))

    def goes_on(self, mode: ExecutionMode, net: Optional[Net] = None, **given: Any) -> "asyncio.Future[Any]":
        """A run of ``net`` that ends once told to."""
        ctx = RunContext(net=net or self.net, mode=mode, stop=self.stop, **given)
        return asyncio.ensure_future(Runner.run_indefinitely(ctx))

    async def ends(self, *runs: "asyncio.Future[Any]") -> None:
        self.stop.set()
        self.kneaded.set()
        for run in runs:
            await asyncio.wait_for(run, 5)


def held(net: Net, place: str) -> list[int]:
    return list(net.place(place).tokens)


# --- at rest ------------------------------------------------------------------------------------


def smoky() -> Net:
    """``Bake`` waits for the ``Smoke`` to go."""
    return NetOperations.build([
        Place("Dough", int, [1]), Place("Bread", int), Place("Smoke", int, [1]),
        Transition("Bake", lambda dough: dough, inline=True, outputs=[Arcs.output("bread", "Bread")],
                   inputs=[Arcs.take("dough", "Dough"), Arcs.inhibit("smoke", "Smoke")]),
    ], exposed=True)


def switched_off() -> Net:
    net = Bakery().net
    NestedNets.put(net, "Dough", [1])
    NetOperations.switch_off(net, "Bake")
    return net


def unlit() -> Net:
    """``Bake`` waits for the oven to be ``lit``."""
    net = Bakery(params={"lit": False}, guard=Guards.function(lambda lit: lit, name="is lit")).net
    NestedNets.put(net, "Dough", [1])
    return net


CHANGES: dict[str, tuple[Callable[[], Net], Callable[[Net], Any]]] = {
    "a put": (lambda: Bakery().net, lambda net: NestedNets.put(net, "Dough", [1])),
    "a take": (smoky, lambda net: NestedNets.take(net, "Smoke", 1)),
    "a parameter set": (unlit, lambda net: NetParams.set(net, "lit", True)),
    "a switch": (switched_off, lambda net: NetOperations.switch_on(net, "Bake")),
}


@MODES
@pytest.mark.parametrize("build, change", CHANGES.values(), ids=CHANGES)
def test_a_run_at_rest_looks_again(build: Callable[[], Net], change: Callable[[Net], Any], mode: ExecutionMode, waits):
    async def go() -> None:
        net, stop = build(), asyncio.Event()
        run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=net, mode=mode, stop=stop)))
        await asleep(waits, run)
        assert held(net, "Bread") == []
        change(net)
        await asleep(waits, run)
        assert held(net, "Bread") == [1]
        stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


@MODES
def test_a_stepping_rule_assigned_wakes_it(mode: ExecutionMode, waits):
    async def go() -> None:
        bakery = Bakery()
        bakery.net.place_named("Proof").stepping = "passive"
        NestedNets.put(bakery.proof, "Cold", [1])
        run = bakery.goes_on(mode)
        await asleep(waits, run)
        assert held(bakery.proof, "Cold") == [1]
        bakery.net.place_named("Proof").stepping = "inner_first"
        await asleep(waits, run)
        assert held(bakery.proof, "Risen") == [1]
        await bakery.ends(run)

    asyncio.run(go())


@MODES
def test_a_change_at_any_depth_wakes_it_and_one_around_it_too(mode: ExecutionMode, waits):
    """A run of the bakery wakes for its room; a run of the room, for the bakery, and sleeps again
    after one round that finds nothing."""
    async def go() -> None:
        bakery = Bakery()
        run = bakery.goes_on(mode)
        await asleep(waits, run)
        NestedNets.put(bakery.proof, "Cold", [1])
        await asleep(waits, run)
        assert held(bakery.proof, "Risen") == [1]
        await bakery.ends(run)

        bakery = Bakery()
        run = bakery.goes_on(mode, bakery.proof)
        await asleep(waits, run)
        while waits.qsize():
            waits.get_nowait()
        NestedNets.put(bakery.net, "Dough", [1])
        await asleep(waits, run)
        await settled()
        assert waits.empty(), "one round, and no more"
        await bakery.ends(run)

    asyncio.run(go())


@MODES
def test_two_runs_of_a_tree_do_not_wake_one_another_without_end(mode: ExecutionMode, waits):
    async def go() -> None:
        bakery = Bakery(timing=Timings.after(10 * MINUTE))
        runs = [bakery.goes_on(mode), bakery.goes_on(mode, bakery.proof)]
        await settled()
        while waits.qsize():
            waits.get_nowait()
        NestedNets.put(bakery.net, "Dough", [1])
        await settled()
        assert waits.qsize() == 2, "each looked once"
        NestedNets.put(bakery.proof, "Cold", [1])
        await settled()
        assert held(bakery.proof, "Risen") == [1]
        seen = waits.qsize()
        await settled()
        assert waits.qsize() == seen
        await bakery.ends(*runs)

    asyncio.run(go())


# --- asleep to an instant, and beside a firing in flight -------------------------------------------


@MODES
def test_what_a_put_makes_due_fires_at_its_instant(mode: ExecutionMode, waits):
    """``Bake`` is due 10 minutes after dough comes: dough put at nine is baked at ten past."""
    async def go() -> None:
        bakery = Bakery(timing=Timings.after(10 * MINUTE))
        run = bakery.goes_on(mode)
        await asleep(waits, run)
        NestedNets.put(bakery.net, "Dough", [1])
        await asleep(waits, run)
        bakery.source.move_on(9 * MINUTE)
        await settled()
        assert held(bakery.net, "Bread") == []
        bakery.source.move_on(MINUTE)
        await asleep(waits, run)
        assert held(bakery.net, "Bread") == [1]
        await bakery.ends(run)

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("until", [None, NINE + 60 * MINUTE], ids=["to a due instant", "to its own instant"])
def test_a_run_asleep_to_an_instant_looks_again(until: Optional[datetime.datetime], mode: ExecutionMode, waits):
    async def go() -> None:
        ringing = [Place("Bells", int, [1]), Transition("Ring", lambda bell: None, inputs=[Arcs.take("bell", "Bells")],
                                                        inline=True, timing=Timings.after(30 * MINUTE))]
        bakery = Bakery(*ringing)
        run = asyncio.ensure_future(Runner.run(RunContext(net=bakery.net, mode=mode), until=until))
        await asleep(waits, run)
        NestedNets.put(bakery.net, "Dough", [1])
        await asleep(waits, run)
        assert held(bakery.net, "Bread") == [1] and held(bakery.net, "Bells") == [1]
        bakery.source.move_on(60 * MINUTE)
        await asyncio.wait_for(run, 5)
        assert held(bakery.net, "Bells") == []

    asyncio.run(go())


@MODES
def test_a_run_whose_last_wait_a_change_ends_is_at_rest_at_once(mode: ExecutionMode, waits):
    async def go() -> None:
        bakery = Bakery(timing=Timings.after(10 * MINUTE))
        NestedNets.put(bakery.net, "Dough", [1])
        run = asyncio.ensure_future(Runner.run(RunContext(net=bakery.net, mode=mode)))
        await asleep(waits, run)
        NestedNets.take(bakery.net, "Dough", 1)
        assert (await asyncio.wait_for(run, 5)).quiesced

    asyncio.run(go())


def test_a_concurrent_run_beside_a_firing_in_flight_launches_what_a_put_enables(waits):
    async def go() -> None:
        bakery = Bakery()
        NestedNets.put(bakery.net, "Flour", [1])
        run = asyncio.ensure_future(Runner.run(RunContext(net=bakery.net, mode=ExecutionMode.CONCURRENT)))
        await asleep(waits, run)
        NestedNets.put(bakery.net, "Dough", [1])
        await asleep(waits, run)
        assert held(bakery.net, "Bread") == [1] and held(bakery.net, "Kneaded") == []
        bakery.kneaded.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


@MODES
def test_one_that_could_choose_nothing_sleeps_on(mode: ExecutionMode, waits):
    """One firing at a time, or its limit on launches spent."""
    async def go() -> None:
        limit = None if mode is ExecutionMode.SEQUENTIAL else 1
        bakery = Bakery()
        NestedNets.put(bakery.net, "Flour", [1])
        run = asyncio.ensure_future(Runner.run(RunContext(net=bakery.net, mode=mode), stop_after_n_firings=limit))
        await asleep(waits, run)
        await settled()
        while waits.qsize():
            waits.get_nowait()
        NestedNets.put(bakery.net, "Dough", [1])
        await settled()
        assert waits.empty() and held(bakery.net, "Bread") == []
        bakery.kneaded.set()
        await asyncio.wait_for(run, 5)
        assert held(bakery.net, "Bread") == ([1] if limit is None else [])

    asyncio.run(go())


def test_a_higher_thread_limit_stated_beside_a_firing_in_flight_wakes_it(waits):
    async def go() -> None:
        gate, started = threading.Event(), asyncio.Queue()
        loop = asyncio.get_running_loop()

        def works(name: str) -> Callable[[int], None]:
            def work(sack: int) -> None:
                loop.call_soon_threadsafe(started.put_nowait, name)
                gate.wait(5)
            return work

        net = NetOperations.build([
            Place("Sacks", int, [1, 2]),
            *(Transition(name, works(name), inputs=[Arcs.take("sack", "Sacks")]) for name in ("Mill", "Sift")),
        ], exposed=True)
        ThreadLimits.set(net, 1)
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        await asleep(waits, run)
        assert await asyncio.wait_for(started.get(), 5) == "Mill" and started.empty()
        ThreadLimits.set(net, 2)
        try:
            assert await asyncio.wait_for(started.get(), 5) == "Sift"
        finally:
            gate.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())
