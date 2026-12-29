"""A run that fires one firing at a time launches every try that has come due before it
chooses a new firing, one that came due while an inline function ran included
(``rules/firing.md`` 27): the library's sequential run, and the runner's started net.

Four firings, each of an inline transition of its own, wait for their second try, due
after 10, 20, 30 and 40 seconds. Each second try moves the clock's source of real time
(``ManualTime``) on by ten seconds, so that the next comes due as it runs. Beside them
``Sweep`` can fire twice. No test waits by time.

A try on a thread launched so is in flight, and a run that fires one firing at a time
waits for it to end before it chooses (``rules/firing.md`` 4), the started net too."""

import datetime
import threading

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, ManualTime, NetOperations, Place, RunContext, Runner, Timings, Transition, petri_net,
)
from tests.test_the_wire_tells_the_clock import AT_NINE, NINE, loaded

pytestmark = pytest.mark.asyncio

TEN = datetime.timedelta(seconds=10)
ORDERS = [f"Charge {number}" for number in (1, 2, 3, 4)]


class Declined(Exception):
    """The card was declined."""


def shop(source: ManualTime, ran: list[str], charges=ORDERS, clock=None, on_threads=(), gate=None):
    """``ran`` gathers each transition as its function runs, a first try aside. The second
    try of each of ``on_threads`` waits at ``gate`` first."""
    tried: set[str] = set()

    def charge(name: str):
        def function(order: int) -> int:
            if name not in tried:
                tried.add(name)
                raise Declined("declined")
            if name in on_threads:
                assert gate.wait(30)
            ran.append(name)
            source.move_on(TEN)
            return order
        return function

    def sweep(crumb: int) -> None:
        ran.append("Sweep")

    nodes = [Place("Crumbs", int, [1, 2]), Transition("Sweep", sweep, inputs=[Arcs.take("crumb", "Crumbs")], inline=True)]
    for at, name in enumerate(charges, start=1):
        nodes += [
            Place(f"Order {at}", int, [at]), Place(f"Paid {at}", int),
            Transition(name, charge(name), inputs=[Arcs.take("order", f"Order {at}")],
                       outputs=[Arcs.output("paid", f"Paid {at}")], inline=name not in on_threads, tries=2,
                       wait_between_tries=Timings.after(at * TEN)),
        ]
    return NetOperations.build(nodes, **({} if clock is None else {"clock": clock}))


async def declined_once(net) -> None:
    for name in ORDERS:
        firing = await NetOperations.fire(net, name)
        assert firing.between_tries


@pytest.mark.parametrize("limit", [None, 1, 2])
async def test_a_sequential_run_launches_each_try_that_comes_due_as_another_runs(limit):
    source, ran = ManualTime(NINE), []
    net = shop(source, ran, clock=Clock.simulated(NINE, 1, source))
    await declined_once(net)
    source.move_on(TEN)
    ctx = RunContext(net=net, mode=ExecutionMode.SEQUENTIAL)
    await Runner.run(ctx, stop_after_n_firings=limit)
    assert ran == [*ORDERS, *["Sweep"] * (2 if limit is None else limit)]


async def test_a_started_net_does_so_too():
    source, ran = ManualTime(NINE), []

    @petri_net(name="shop")
    def built():
        return shop(source, ran)

    harness = await loaded(built, net="shop", clock={"kind": "simulated", "start": AT_NINE, "rate": 1}, real_time=source)
    for name in ORDERS:
        assert "result" in (await harness.send("fire", {"transition": name}, land=False))[-1]
    source.move_on(TEN)
    await harness.send("start")
    for wake in harness.pending:  # handed out for the tries before the start, which launched them
        wake.coroutine.close()
    assert ran == [*ORDERS, "Sweep", "Sweep"]


@pytest.mark.parametrize("due_as_it_starts", [False, True], ids=["due as another runs", "due as the turn begins"])
async def test_a_started_net_waits_for_a_try_on_a_thread_before_it_chooses(due_as_it_starts):
    source, ran, gate = ManualTime(NINE), [], threading.Event()

    @petri_net(name="shop")
    def built():
        return shop(source, ran, ORDERS[:2], on_threads=["Charge 2"], gate=gate)

    harness = await loaded(built, net="shop", clock={"kind": "simulated", "start": AT_NINE, "rate": 1}, real_time=source)
    for name in ORDERS[:2]:
        await harness.send("fire", {"transition": name, "wait": False}, land=False)
        if name == "Charge 2":
            await harness.land(again=False)
    source.move_on(TEN * (2 if due_as_it_starts else 1))
    try:
        told = await harness.send("start", land=False)
        launched = [line["params"]["transition"] for line in told if line.get("method") in ("launched", "try_launched")]
        assert launched == ["Charge 1", "Charge 2"] and ran == ["Charge 1"]
    finally:
        gate.set()
    while harness.owner.running:
        await harness.land(again=False)
    assert ran == ["Charge 1", "Charge 2", "Sweep", "Sweep"]


async def test_a_started_net_does_not_wait_for_a_firing_between_two_later_tries():
    source, ran = ManualTime(NINE), []

    def declined(order: int) -> None:
        ran.append("Charge")
        raise Declined("declined")

    @petri_net(name="shop")
    def built():
        return NetOperations.build([
            Place("Order", int, [1]), Place("Crumbs", int, [1]),
            Transition("Charge", declined, inputs=[Arcs.take("order", "Order")], inline=True, tries=3,
                       wait_between_tries=Timings.after(TEN)),
            Transition("Sweep", lambda crumb: ran.append("Sweep"), inputs=[Arcs.take("crumb", "Crumbs")], inline=True),
        ])

    harness = await loaded(built, net="shop", clock={"kind": "simulated", "start": AT_NINE, "rate": 1}, real_time=source)
    await harness.send("fire", {"transition": "Charge"}, land=False)
    source.move_on(TEN)
    await harness.send("start", land=False)
    for wake in harness.pending:
        wake.coroutine.close()
    assert ran == ["Charge", "Charge", "Sweep"], "its third try is not due"


@pytest.mark.parametrize("limit", [None, 1])
async def test_a_sequential_run_waits_for_a_try_on_a_thread_before_it_chooses(limit):
    source, ran, gate = ManualTime(NINE), [], threading.Event()
    gate.set()
    net = shop(source, ran, ORDERS[:2], clock=Clock.simulated(NINE, 1, source), on_threads=["Charge 2"], gate=gate)
    for name in ORDERS[:2]:
        firing = await NetOperations.fire(net, name)
        if not firing.between_tries:  # on its thread
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)
        assert firing.between_tries
    source.move_on(TEN)
    ctx = RunContext(net=net, mode=ExecutionMode.SEQUENTIAL)
    await Runner.run(ctx, stop_after_n_firings=limit)
    assert ran == ["Charge 1", "Charge 2", *["Sweep"] * (2 if limit is None else limit)]


async def test_a_run_past_its_instant_launches_none_that_comes_due_after_it():
    source, ran = ManualTime(NINE), []
    net = shop(source, ran, clock=Clock.simulated(NINE, 1, source))
    await declined_once(net)
    source.move_on(TEN)
    await Runner.run(RunContext(net=net, mode=ExecutionMode.SEQUENTIAL), until=NINE + 2.5 * TEN)
    assert ran == ["Charge 1", "Charge 2"], "Charge 2 ran past the instant, so nothing more launches"


async def test_a_fire_looks_once_for_tries_due_as_before():
    source, ran = ManualTime(NINE), []
    net = shop(source, ran, clock=Clock.simulated(NINE, 1, source))
    await declined_once(net)
    source.move_on(TEN)
    await NetOperations.fire(net)
    assert ran == ["Charge 1", "Sweep"]
