"""Where the machine gives no thread for a try that comes due as the protocol runner
catches up on its own, at a wake no request made, and no call counts, a started net stops
``transition_failed`` with that error, as the library's run ends (rules/firing.md 27),
and a request that waits for the firing is answered ``thread_unavailable``, as the
library's wait raises (PROTOCOL.md §6.3). It was only logged. No test sleeps or polls: the
clock reads a source moved by hand."""

import asyncio
import threading
from typing import Any

import pytest

from petritype import Arcs, ManualTime, Net, NetOperations, Place, SubnetPlace, Timings, Transition, petri_net
from tests.test_a_launch_with_no_thread_is_refused import TRY_STAYS, cannot_start
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import MOVING, NINE, SECOND, Declined
from tests.test_runner_owner import Harness, methods, result
from tests.test_the_wire_tells_what_a_net_waits_for import stopped

pytestmark = pytest.mark.asyncio

REFUSED = f"transition 'Charge'{TRY_STAYS}"


async def till(*more: Any, inside: bool = False) -> Harness:
    """A net loaded on a clock that moves: ``Charge``, on a thread, whose first try is
    declined, its second due 5 seconds later; and ``more``. With ``inside``, all of it in
    the subnet ``Till``."""
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    @petri_net(name="till")
    def build() -> Net:
        own = NetOperations.build([
            Place("Orders", int, [7]), Place("Paid", int),
            Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                       tries=2, wait_between_tries=Timings.after(5 * SECOND)),
            *more,
        ], exposed=True)
        return NetOperations.build([SubnetPlace("Till", own)], exposed=True) if inside else own

    h = Harness(build, real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "till", "params": {}, "threads": 4, "clock": MOVING}))[-1]
    return h


async def due_with_no_thread(h: Harness, monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """What the runner tells as ``Charge``'s try comes due and is refused a thread."""
    h.real_time.move_on(5 * SECOND)
    with monkeypatch.context() as refusing:
        refusing.setattr(threading.Thread, "start", cannot_start)
        return await asyncio.wait_for(h.land(again=False), 5)


async def tries_again(h: Harness) -> None:
    """The firing stayed between tries, its try due: the next call launches it."""
    [between] = result(await h.send("get_state"))["transitions"]["Charge"]["between_tries"]
    assert between["firing"] == 1
    lines = await h.send("step", land=False)
    assert methods(lines)[0] == "try_launched"
    while "landed" not in methods(lines):
        lines += await asyncio.wait_for(h.land(again=False), 5)


async def test_a_started_net_stops_on_a_try_refused_a_thread_at_a_wake(monkeypatch):
    h = await till()
    await h.send("start", land=False)
    assert "try_failed" in methods(await h.land(again=False))
    while h.pending[0].coroutine.cr_code.co_name == "_turn":
        await h.land(again=False)
    found = stopped(await due_with_no_thread(h, monkeypatch))
    assert found == {
        "reason": "transition_failed", "error_type": "ThreadUnavailableError", "message": REFUSED,
        "marking_version": 2, "running": False,
    }
    await tries_again(h)


async def test_a_started_net_with_an_async_firing_of_its_own_in_flight_stops_on_a_try_refused_a_thread(monkeypatch):
    """``Pour``, the run's own firing, runs on no thread, so nothing gives one back and
    no turn comes while it runs: the net ran on, telling nothing."""
    go_on = asyncio.Event()

    async def pour(cup: int) -> int:
        await go_on.wait()
        return cup

    h = await till(
        Place("Cups", int, [1]), Place("Poured", int),
        Transition("Pour", pour, inputs=[Arcs.take("cup", "Cups")], outputs=[Arcs.output("poured", "Poured")]),
    )
    await h.send("fire", {"transition": "Charge"}, land=False)
    await h.land(again=False)
    lines = await h.send("start", land=False)
    assert [line["params"]["transition"] for line in lines if line.get("method") == "launched"] == ["Pour"]
    found = stopped(await due_with_no_thread(h, monkeypatch))
    assert (found["reason"], found["message"]) == ("transition_failed", REFUSED)
    go_on.set()
    await tries_again(h)


@pytest.mark.parametrize("running", [False, True], ids=["not running", "running"])
async def test_a_request_that_waits_for_the_firing_is_answered_thread_unavailable(running: bool, monkeypatch):
    """The answer waited on, the try due and nothing to launch it. A running net stops
    after that answer, as after that of a request whose firing failed."""
    h = await till()
    lines = await h.send("fire", {"transition": "Charge", "wait": True}, land=False)
    assert "result" not in methods(lines)
    lines = await h.land(again=False)
    assert "try_failed" in methods(lines) and "result" not in methods(lines)
    if running:
        await h.send("start", land=False)
    lines = await due_with_no_thread(h, monkeypatch)
    assert lines[0] == {"id": "2", "error": {"code": "thread_unavailable", "message": REFUSED}}
    assert methods(lines) == ["error", *(["execution_stopped"] if running else [])]
    await tries_again(h)


async def test_a_request_that_waits_for_a_firing_in_a_net_inside_is_answered_thread_unavailable(monkeypatch):
    h = await till(inside=True)
    await h.send("fire", land=False)
    assert "try_failed" in [line["params"]["event"]["method"] for line in await h.land(again=False)
                            if line.get("method") == "nested"]
    lines = await due_with_no_thread(h, monkeypatch)
    where = "transition 'Charge' (in the net of the subnet place 'Till')"
    assert lines == [{"id": "2", "error": {"code": "thread_unavailable", "message": f"{where}{TRY_STAYS}"}}]


async def test_a_turn_refused_a_thread_answers_the_request_that_waits_before_the_net_stops(monkeypatch):
    """The try comes due unseen, and the first turn of a ``start`` finds it."""
    h = await till()
    await h.send("fire", {"transition": "Charge", "wait": True}, land=False)
    await h.land(again=False)
    h.real_time.move_on(5 * SECOND)
    with monkeypatch.context() as refusing:
        refusing.setattr(threading.Thread, "start", cannot_start)
        lines = await h.send("start", land=False)
    assert methods(lines) == ["result", "error", "execution_stopped"]
    assert lines[1] == {"id": "2", "error": {"code": "thread_unavailable", "message": REFUSED}}
    assert (stopped(lines)["reason"], stopped(lines)["message"]) == ("transition_failed", REFUSED)
    await tries_again(h)


async def test_a_request_that_waits_for_another_firing_waits_on(monkeypatch):
    """``Pour``'s request waits for ``Pour`` alone, which goes on."""
    go_on = asyncio.Event()

    async def pour(cup: int) -> int:
        await go_on.wait()
        return cup

    h = await till(
        Place("Cups", int, [1]), Place("Poured", int),
        Transition("Pour", pour, inputs=[Arcs.take("cup", "Cups")], outputs=[Arcs.output("poured", "Poured")]),
    )
    await h.send("fire", {"transition": "Charge"}, land=False)
    await h.land(again=False)
    await h.send("fire", {"transition": "Pour", "wait": True}, land=False)
    assert "error" not in methods(await due_with_no_thread(h, monkeypatch))
    go_on.set()
    lines = await h.land()
    assert [line["result"]["firings"][0]["status"] for line in lines if "result" in line] == ["landed"]
