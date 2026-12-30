"""A firing whose cancel was asked ends as cancelled, never by its deadline (rules/firing.md
23). So that deadline is due nowhere, as its next try is: not in ``next_due``, in what holds
back ``advance``, in what a net waits for, as an instant a run or the runner wakes at, nor in
the clock's readings on the wire (rules/time.md 17, 24). ``deadline_at`` still tells it.

No test waits by time: the clocks stand still or read a source moved by hand, and a function
waits at a gate."""

import asyncio
import threading
from typing import Any

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ClockWaiting, DueFirstError, ExecutionMode, ManualTime, Net, NetOperations, Place, Timings,
    Transition, petri_net,
)
from petritype.core.clock import ClockStates
from tests.test_a_cancel_waits_for_the_net_an_abandoned_function_keeps import MINUTE, NINE, fired, how
from tests.test_a_firing_says_whether_its_cancel_was_asked import cancelled_with_a_turn, parked, until_cancelled
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import BY_ITS_TOKEN, MODES, jobs, looks, running
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import City as Held
from tests.test_a_wait_that_failed_at_a_parameter_ends_its_firing_whatever_call_comes_next import close
from tests.test_runner_owner import result
from tests.test_the_wire_tells_the_clock import STILL, loaded

DECLARED: dict[str, Any] = {
    "inline": True, "tries": 2, "wait_between_tries": Timings.after(9 * MINUTE), "net_time_deadline": Timings.after(MINUTE),
}


def declined(x: int) -> None:
    raise ValueError("declined")


def charging() -> list[Any]:
    return [Place("Orders", int, [7]), Transition("Charge", declined, inputs=[Arcs.take("x", "Orders")], **DECLARED)]


class Kept:
    """``Charge``, between tries in ``depot`` with a deadline in a minute, and ``Move``, whose
    function, at a gate, keeps the token that carries it, once it has ``begun``: a function
    whose firing is cancelled before that never runs, and keeps nothing."""

    def __init__(self) -> None:
        self.gate, self.begun = threading.Event(), threading.Event()
        self.depot = NetOperations.build(charging(), exposed=True)

        def move(depot: Net, move: int) -> None:
            self.begun.set()
            self.gate.wait()

        self.net = NetOperations.build([
            Place("Depots", Net, [self.depot], nested=True, stepping="passive"), Place("Moves", int, [1]),
            Transition("Move", move,
                       inputs=[Arcs.read("depot", "Depots"), Arcs.take("move", "Moves")]),
        ], exposed=True)


async def returned(net: Net) -> None:
    [record] = AbandonedFunctions.of(net)
    await asyncio.wait_for(AbandonedFunctions.returned(record), 5)


@pytest.mark.parametrize("switched_off", [False, True], ids=["switched on", "switched off"])
def test_one_between_tries_holds_no_clock_back_and_is_waited_for_by_none(switched_off: bool):
    async def go() -> None:
        kept = Kept()
        NetOperations.set_clock(kept.net, Clock.simulated(NINE))
        try:
            charge = await fired(kept.depot, "Charge")
            if switched_off:
                NetOperations.switch_off(kept.depot, "Charge")
            await fired(kept.net, "Move")
            await asyncio.to_thread(kept.begun.wait)
            NetOperations.switch_off(kept.net, "Move")
            assert NetOperations.next_due(kept.net) == NetOperations.next_due(kept.depot) == NINE + MINUTE
            with pytest.raises(DueFirstError):
                NetOperations.advance(kept.net, by=2 * MINUTE)
            await NetOperations.cancel_in_flight(kept.net)
            for _look in range(2):  # before the deadline and after
                assert charge.between_tries and charge.cancel_asked and charge.deadline_at == NINE + MINUTE
                for net in (kept.net, kept.depot):
                    assert NetOperations.next_due(net) is None
                    assert not isinstance(NetOperations.waiting(net), ClockWaiting)
                NetOperations.advance(kept.net, by=2 * MINUTE)
        finally:
            kept.gate.set()
        await returned(kept.net)
        await NetOperations.catch_up(kept.net)
        assert how(charge) == "cancelled", "not by its deadline, which has passed"

    asyncio.run(go())


def test_one_in_flight_holds_no_clock_back_either():
    async def go() -> None:
        net = NetOperations.build([
            Place("Cars", int, [1]), Transition("Park", until_cancelled, inputs=[Arcs.take("x", "Cars")],
                                                net_time_deadline=Timings.after(MINUTE)),
        ], exposed=True, clock=Clock.simulated(NINE))
        park = await fired(net, "Park")
        assert NetOperations.next_due(net) == NINE + MINUTE

        async def meanwhile() -> Any:
            assert park.cancel_asked and park.outcome is None
            due = NetOperations.next_due(net)
            return due, NetOperations.advance(net, by=2 * MINUTE)

        assert await cancelled_with_a_turn(net, meanwhile) == (None, NINE + 2 * MINUTE)
        assert how(park) == "cancelled"

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("where", ["in the run's net", "around it"])
def test_a_run_sleeps_for_it_no_more(where: str, mode: ExecutionMode, monkeypatch: pytest.MonkeyPatch):
    """``Charge`` waits so in the run's net, which ``Move`` holds; or ``Move`` itself does, in
    the net around, and holds the run's net between tries, its own net held by ``Keep``."""
    async def go() -> None:
        inside = where == "in the run's net"
        waits = {name: value for name, value in DECLARED.items() if name != "inline"}
        city = Held(BY_ITS_TOKEN[0], *jobs(), *(charging() if inside else []), rate=1, inline=not inside,
                    declines=not inside, switched_off_when_failed=True, **({} if inside else waits))
        gate, begun = threading.Event(), threading.Event()

        def keep(city: Net, keep: int) -> None:
            begun.set()
            gate.wait()

        top = city.net if inside else NetOperations.build([
            Place("Cities", Net, [city.net], nested=True, stepping="passive"), Place("Keeps", int, [1]),
            Transition("Keep", keep, switched_off_when_failed=True,
                       inputs=[Arcs.read("city", "Cities"), Arcs.take("keep", "Keeps")]),
        ], exposed=True, clock=Clock.simulated(NINE, rate=1, source=city.source))
        firing = None
        if inside:
            firing = await fired(city.ran, "Charge")
            NetOperations.switch_off(city.ran, "Charge")  # so that the run fires it no more
        slept, until = [], ClockStates.until_reading

        async def noted(clock: Any, at: int, **named: bool) -> None:
            slept.append(ClockStates.instant(at))
            await until(clock, at, **named)

        monkeypatch.setattr(ClockStates, "until_reading", staticmethod(noted))
        run = running(city.ran, mode)
        try:
            [move] = await city.held(run)
            if not inside:
                firing = move
                await fired(top, "Keep")
                await asyncio.to_thread(begun.wait)
            assert firing is not None and firing.between_tries
            await looks()
            assert NINE + MINUTE in slept, "its deadline is still to come"
            slept.clear()
            await NetOperations.cancel_in_flight(top)  # which the run looks again at
            await looks()
            assert not run.done() and firing.cancel_asked and how(firing) is None
            assert slept == [], "nothing there is due"
        finally:
            city.gate.set()
            gate.set()
        await returned(top)
        await NetOperations.catch_up(top)
        await asyncio.wait_for(run, 5)
        assert how(firing) == "cancelled"

    asyncio.run(go())


@pytest.mark.asyncio
async def test_the_runner_sets_no_timer_for_it():
    """On a clock that moves."""
    kepts = []

    @petri_net(name="city")
    def factory() -> Net:
        kepts.append(Kept())
        return kepts[-1].net

    h = await loaded(factory, clock=STILL, net="city")
    kept = kepts[0]
    try:
        charge = await fired(kept.depot, "Charge")
        await h.send("fire", {"transition": "Move"}, land=False)
        await asyncio.to_thread(kept.begun.wait)
        await h.send("set_clock_rate", {"rate": 0.001}, land=False)
        assert ClockStates.instant(h.owner._tries_timer()) == charge.deadline_at
        await NetOperations.cancel_in_flight(kept.net)
        assert h.owner._tries_timer() is None and charge.between_tries
    finally:
        kept.gate.set()
    await returned(kept.net)
    while h.returning:
        await h.returned()
    close(h)


def test_a_wait_for_it_sleeps_for_it_no_more():
    """On a clock that moves a wait for a firing between tries sleeps till its next try or its
    deadline; one called in the turn a cancel gives finds neither to come, and answers."""
    async def go() -> None:
        net = NetOperations.build(
            [*parked(), *charging()], exposed=True, clock=Clock.simulated(NINE, rate=1, source=ManualTime(NINE)),
        )
        charge = await fired(net, "Charge")
        await fired(net, "Park")
        waiting = asyncio.ensure_future(NetOperations.wait(net, [charge]))
        await looks()
        assert not waiting.done(), "its next try and its deadline are to come"
        waiting.cancel()

        async def meanwhile() -> bool:
            await asyncio.wait_for(NetOperations.wait(net, [charge]), 5)
            return charge.between_tries

        assert await cancelled_with_a_turn(net, meanwhile), "the cancel ends it, not the wait"
        assert how(charge) == "cancelled"

    asyncio.run(go())


@pytest.mark.asyncio
async def test_the_wire_s_clock_and_waiting_leave_it_out():
    kepts = []

    @petri_net(name="city")
    def factory() -> Net:
        kepts.append(Kept())
        return kepts[-1].net

    h = await loaded(factory, clock=STILL, net="city")
    kept = kepts[0]
    try:
        await fired(kept.depot, "Charge")
        await h.send("fire", {"transition": "Move"}, land=False)
        await asyncio.to_thread(kept.begun.wait)
        assert result(await h.send("get_state", land=False))["clock"]["next_due"]
        await NetOperations.cancel_in_flight(kept.net)
        state = result(await h.send("get_state", land=False))
        assert "next_due" not in state["clock"] and state["waiting"]["kind"] == "free_token", "the depot, for Move"
        inner = result(await h.send("get_state", {"nested_id": str(kept.depot.net_id)}, land=False))
        [charge] = inner["transitions"]["Charge"]["between_tries"]
        assert charge["cancel_asked"] and charge["deadline_at"]
        advanced = await h.send("advance", {"by": 3600}, land=False)
        [clock] = [line["params"] for line in advanced if line.get("method") == "clock"]
        assert "result" in advanced[-1] and "next_due" not in clock
    finally:
        kept.gate.set()
    await returned(kept.net)
    while h.returning:
        await h.returned()
    close(h)
