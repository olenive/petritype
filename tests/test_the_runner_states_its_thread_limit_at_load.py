"""The runner states ``load``'s ``threads`` as the thread limit of the loaded net's
tree as it builds the net (``ThreadLimits.set``), and again at a ``reset``: the limit
is in force before anything launches, and every request and wake that can launch is
judged by it, stating none itself (PROTOCOL.md §6.3, ``rules/firing.md`` 15).

Loaded with one thread, each way of launching is shown the same way: while one
transition function runs on the thread, a state tells ``threads`` as 1 with 1 in use,
and a second function does not start until the first has landed. The ways: ``fire``
naming a transition and naming none, ``step``, ``launch``, a press of a fire control
and of a launch control, a run's turn, and the tries due that a wake, a ``cancel``
and a told return launch. ``advance`` launches nothing.

Transition functions wait at gates the test opens; the clock stands still or reads a
source of real time moved by hand. No test waits by time."""

import asyncio
import datetime
from typing import Optional

import pytest

from petritype import Arcs, ControlSpec, ManualTime, Net, NetOperations, Place, ThreadLimits, Timings, Transition, petri_net
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import Gates
from tests.test_runner_owner import Harness, methods, result
from tests.test_the_runner_catches_up_as_a_return_is_told import NINE, Slow
from tests.test_the_runner_waits_for_a_due_try_that_waits_for_a_thread import declined_first
from tests.test_the_wire_tells_the_clock import STILL

pytestmark = pytest.mark.asyncio

ONE_IN_USE = {"limit": 1, "in_use": [[1, 1]]}
SECOND = datetime.timedelta(seconds=1)


def works(gates: Gates):
    """``Work``, on a thread at ``gates``, up to three at once as far as its
    auto-concurrency goes, and ``Booked``, on a thread at ``gates`` too, which waits
    for its launch; a control fires the one and a control launches the other."""

    @petri_net(name="works", controls={
        "work": ControlSpec.fire("Work", "Work"), "go": ControlSpec.launch("Booked", "Go"),
    })
    def build(booked: bool = False) -> Net:
        return NetOperations.build([
            Place("In", int, [] if booked else [1, 2, 3]), Place("Bookings", int, [1, 2, 3] if booked else []),
            Place("Out", int),
            Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       auto_concurrency=3),
            Transition("Booked", gates.function, inputs=[Arcs.take("x", "Bookings")], outputs=[Arcs.output("y", "Out")],
                       auto_concurrency=3, waits_for_launch=True),
        ], exposed=True)

    return build


async def load(h: Harness, net: str, threads: Optional[int] = 1, **more) -> None:
    params = {"net": net, **more}
    if threads is not None:
        params["threads"] = threads
    assert "result" in (await h.send("load", params))[-1]


def limit_in_force(h: Harness) -> int:
    """The thread limit in force in the loaded net's tree, as the library reads it."""
    return ThreadLimits.of_net(h.owner._loaded.outer.net).limit


async def state(h: Harness) -> dict:
    return result(await h.send("get_state", land=False))


def launched(lines: list[dict]) -> list[int]:
    """The firings ``lines`` tell launched, a try's launch included."""
    return [line["params"]["firing"] for line in lines if line.get("method") in ("launched", "try_launched")]


@pytest.mark.parametrize("threads", [1, 3, None])
async def test_the_limit_is_in_force_from_the_load_and_again_from_a_reset(threads):
    """Before any request launches, the tree's limit is the one ``load`` stated, 16
    where it stated none, and a state tells it; a ``reset`` states it on the net it
    builds."""
    h = Harness(works(Gates()))
    await load(h, "works", threads)
    first = h.owner._loaded.outer.net
    assert limit_in_force(h) == (threads or 16)
    assert (await state(h))["threads"] == {"limit": threads or 16, "in_use": []}
    assert "result" in (await h.send("reset"))[-1]
    assert h.owner._loaded.outer.net is not first and limit_in_force(h) == (threads or 16)
    assert (await state(h))["threads"] == {"limit": threads or 16, "in_use": []}


# Each way a request launches: the request, its parameters, and whether the net is loaded with
# ``Booked``'s tokens, each reserved first.
WAYS = {
    "a fire naming a transition": ("fire", {"transition": "Work"}, False),
    "a fire naming none": ("fire", None, False),
    "a step": ("step", None, False),
    "a press of a fire control": ("press", {"control": "work"}, False),
    "a launch": ("launch", {"transition": "Booked"}, True),
    "a press of a launch control": ("press", {"control": "go"}, True),
}


@pytest.mark.parametrize("way", list(WAYS))
async def test_a_request_that_launches_is_judged_by_the_one_thread(way):
    """The request launches one firing, whose function runs on the one thread, though
    three could launch but for the limit; asked again, it launches nothing; and once
    the first has landed it launches the next."""
    method, params, booked = WAYS[way]
    gates = Gates(1, 2, 3)
    h = Harness(works(gates))
    await load(h, "works", params={"booked": booked})
    if booked:
        for _each in range(3):
            assert "result" in (await h.send("fire", {"transition": "Booked"}))[-1]
        assert (await state(h))["threads"] == {"limit": 1, "in_use": []}, "a reservation takes no thread"
    lines = await h.send(method, params, land=False)
    assert launched(lines) == [1] and "result" in lines[-1]
    assert (await state(h))["threads"] == ONE_IN_USE
    lines = await h.send(method, params, land=False)
    assert launched(lines) == [], "a second function cannot start while the first runs"
    if "error" in lines[-1]:
        assert lines[-1]["error"]["code"] == "waiting_for_thread"
        assert "1 of the thread limit of 1 is in use" in lines[-1]["error"]["message"]
    else:
        assert result(lines)["firings"] == []
    found = await state(h)
    assert found["threads"] == ONE_IN_USE
    assert len(found["transitions"]["Booked" if booked else "Work"]["in_flight"]) == 1
    gates.open[1].set()
    assert "landed" in methods(await h.land(again=False))
    assert (await state(h))["threads"] == {"limit": 1, "in_use": []}
    lines = await h.send(method, params, land=False)
    assert launched(lines) == [2], "the thread is free"
    assert (await state(h))["threads"] == ONE_IN_USE
    for gate in gates.open.values():
        gate.set()
    await h.land()


async def test_a_run_s_turn_is_judged_by_the_one_thread():
    """``Work`` holds the one thread, fired by name; the net is then started. The run's
    turn launches nothing while that function runs, and its next turn, once it has
    landed, launches one."""
    gates = Gates(1, 2, 3)
    h = Harness(works(gates))
    await load(h, "works")
    assert launched(await h.send("fire", {"transition": "Work"}, land=False)) == [1]
    lines = await h.send("start", land=False)
    assert "result" in lines[-1] and launched(lines) == [], "the turn launched nothing"
    found = await state(h)
    assert (found["running"], found["threads"]) == (True, ONE_IN_USE)
    assert found["transitions"]["Work"]["waiting_for_thread"] and len(found["transitions"]["Work"]["in_flight"]) == 1
    gates.open[1].set()
    lines = await h.land(again=False)
    assert "landed" in methods(lines) and launched(lines) == [2], "the next turn has the thread"
    assert (await state(h))["threads"] == ONE_IN_USE
    assert "result" in (await h.send("stop", land=False))[-1]
    for gate in gates.open.values():
        gate.set()
    await h.land()


def tills(gates: Gates, ping: asyncio.Event):
    """``Work``, on a thread at ``gates``; ``Charge``, on a thread, whose first call is
    declined and whose next try is due ten seconds after; and ``Ping``, async, which
    takes no thread and waits for ``ping``."""

    async def wait_for_ping(x: int) -> int:
        await ping.wait()
        return x

    @petri_net(name="tills")
    def build() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Orders", int, [9]), Place("Bell", int, [0]), Place("Out", int),
            Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
            Transition("Charge", declined_first(), inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("y", "Out")], tries=2, wait_between_tries=Timings.after(10 * SECOND)),
            Transition("Ping", wait_for_ping, inputs=[Arcs.take("x", "Bell")], outputs=[Arcs.output("y", "Out")]),
        ], exposed=True)

    return build


async def test_the_tries_a_wake_launches_are_judged_by_the_one_thread_and_an_advance_launches_none():
    """``Charge`` is between tries and ``Work`` holds the one thread. An ``advance`` to
    the try's instant launches nothing. ``Ping`` then returns, which wakes the runner:
    it lands ``Ping`` and launches no try, for want of the thread; the try launches at
    the wake that lands ``Work``."""
    gates, ping = Gates(1), asyncio.Event()
    h = Harness(tills(gates, ping))
    await load(h, "tills", clock=STILL)
    assert "try_failed" in methods(await h.send("fire", {"transition": "Charge"}))
    assert launched(await h.send("fire", {"transition": "Work"}, land=False)) == [2]
    assert launched(await h.send("fire", {"transition": "Ping"}, land=False)) == [3]
    lines = await h.send("advance", {"by": 10}, land=False)
    assert "result" in lines[-1] and launched(lines) == [], "an advance launches nothing"
    ping.set()
    lines = await h.land(again=False)
    assert [line["params"]["firing"] for line in lines if line.get("method") == "landed"] == [3]
    assert launched(lines) == [], "the try due waits for the thread"
    found = await state(h)
    assert found["threads"] == ONE_IN_USE and len(found["transitions"]["Charge"]["between_tries"]) == 1
    gates.open[1].set()
    lines = await h.land()
    assert launched(lines) == [1], "the try launches once the thread is given back"
    assert [line["params"]["firing"] for line in lines if line.get("method") == "landed"] == [2, 1]


def kiln(gates: Gates, slow: Slow):
    """``Work`` and ``Slow``, each on half a thread, ``Work`` at ``gates`` and ``Slow``
    with a real-time limit of five seconds; ``Charge``, on a whole thread, whose first
    call is declined and whose next try is due a second after; and ``Booked``, which
    waits for its launch."""

    @petri_net(name="kiln")
    def build() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Jobs", int, [5]), Place("Orders", int, [9]), Place("Bookings", int, [7]),
            Place("Out", int),
            Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       per_thread=2),
            Transition("Slow", slow.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Out")],
                       per_thread=2, real_time_limit=5),
            Transition("Charge", declined_first(), inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("y", "Out")], tries=2, wait_between_tries=Timings.after(SECOND)),
            Transition("Booked", gates.function, inputs=[Arcs.take("x", "Bookings")], outputs=[Arcs.output("y", "Out")],
                       waits_for_launch=True),
        ], exposed=True)

    return build


async def test_the_tries_a_told_return_and_a_cancel_launch_are_judged_by_the_one_thread():
    """``Charge`` is between tries, ``Booked`` reserved, and ``Work`` and ``Slow`` have
    half the one thread each. Five seconds on, ``Slow`` is out of time, its function
    abandoned, and the try is due. The told return of ``Slow``'s function gives half a
    thread back, which the try, needing a whole one, does not fit: it launches neither
    then nor at the ``cancel`` of ``Booked``, and does at the wake that lands ``Work``."""
    source = ManualTime(NINE)
    gates, slow = Gates(1), Slow()
    h = Harness(kiln(gates, slow), real_time=source)
    await load(h, "kiln")
    assert launched(await h.send("fire", {"transition": "Charge"}, land=False)) == [1]
    lines = await h._follow(await h.owner.completed(await h.pending.pop(0).coroutine), False)
    assert "try_failed" in methods(lines), "its first call was declined"
    timer = h.pending.pop(0)  # woken as the try comes due
    assert "result" in (await h.send("fire", {"transition": "Booked"}, land=False))[-1]
    assert launched(await h.send("fire", {"transition": "Work"}, land=False)) == [3]
    assert launched(await h.send("fire", {"transition": "Slow"}, land=False)) == [4]
    assert (await state(h))["threads"] == {"limit": 1, "in_use": [[2, 2]]}
    assert await asyncio.to_thread(slow.begun.wait, 5), "Slow never began"

    source.move_on(5 * SECOND)
    lines = await h._follow(await h.owner.completed(await timer.coroutine), False)
    assert [line["params"]["kind"] for line in lines if line.get("method") == "failed"] == ["timed_out"]
    assert launched(lines) == [] and len(h.returning) == 1, "the try waits while Slow's function runs"

    slow.gate.set()
    lines = await h._follow(await h.owner.function_returned(await h.returning.pop(0)), False)
    assert "function_returned" in methods(lines)
    assert launched(lines) == [], "half a thread is free, and the try needs a whole one"
    assert (await state(h))["threads"] == {"limit": 1, "in_use": [[2, 1]]}

    lines = await h.send("cancel", {"transition": "Booked"}, land=False)
    assert "result" in lines[-1] and launched(lines) == [], "nor does a cancel launch it"
    assert (await state(h))["threads"] == {"limit": 1, "in_use": [[2, 1]]}

    gates.open[1].set()
    lines = await h._follow(await h.owner.completed(await h.pending.pop(0).coroutine), True)
    assert launched(lines) == [1], "the try launches once Work has landed"
    assert [line["params"]["firing"] for line in lines if line.get("method") == "landed"] == [3, 1]
