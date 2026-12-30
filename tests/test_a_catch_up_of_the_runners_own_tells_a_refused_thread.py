"""Where the machine gives no thread for a try that comes due as the protocol runner
catches up on its own, at a wake no request made, and no call counts, a started net stops
``transition_failed`` with that error, as the library's run ends (rules/firing.md 27),
and a request that waits for the firing is answered ``thread_unavailable``, as the
library's wait raises (PROTOCOL.md §6.3); where neither tells it, a
``thread_unavailable`` notification does. It was only logged. No test sleeps or polls: the
clock reads a source moved by hand."""

import asyncio
import threading
from typing import Any

import pytest

from petritype import Arcs, Key, ManualTime, Net, NetOperations, Place, SubnetPlace, Timings, Transition, petri_net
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
    """The firing stayed between tries, its try due: the next call launches it. Lands all
    that is in flight, in whatever order the threads return, so that no wake the runner
    handed out is left never awaited."""
    [between] = result(await h.send("get_state"))["transitions"]["Charge"]["between_tries"]
    assert between["firing"] == 1
    lines = await h.send("step", land=False)
    assert methods(lines)[0] == "try_launched"
    while "landed" not in methods(lines) or h.pending:
        lines += await asyncio.wait_for(h.land(again=False), 5)


async def test_a_started_net_stops_on_a_try_refused_a_thread_at_a_wake(monkeypatch):
    h = await till()
    await h.send("start", land=False)
    assert "try_failed" in methods(await h.land(again=False))
    while h.pending[0].coroutine.cr_code.co_name == "_turn":
        await h.land(again=False)
    lines = await due_with_no_thread(h, monkeypatch)
    assert "thread_unavailable" not in methods(lines), "told once"
    found = stopped(lines)
    assert found == {
        "reason": "transition_failed", "error_type": "ThreadUnavailableError", "message": REFUSED,
        "marking_stamp": 2, "running": False, "running_stamp": 2,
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
    await h.send("fire", {"wait": True}, land=False)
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


def unavailable(stamp: int, message: str = REFUSED, running_stamp: int = 0, **net: Any) -> dict:
    """The ``thread_unavailable`` notification of ``Charge``'s first firing, in a net not running."""
    return {"method": "thread_unavailable", "params": {
        "error_type": "ThreadUnavailableError", "message": message, "firing": 1, "transition": "Charge", **net,
        "marking_stamp": stamp, "running": False, "running_stamp": running_stamp,
    }}


async def test_with_no_request_waiting_and_the_net_not_running_a_notification_tells_it(monkeypatch):
    """It was only logged."""
    h = await till()
    await h.send("fire", {"transition": "Charge"}, land=False)
    await h.land(again=False)
    lines = await due_with_no_thread(h, monkeypatch)
    assert lines == [unavailable(stamp=2)]
    assert list(lines[0]["params"]) == [
        "error_type", "message", "firing", "transition", "marking_stamp", "running", "running_stamp",
    ]
    await tries_again(h)


async def test_the_notification_names_the_net_inside_its_firing_is_in(monkeypatch):
    """``Charge`` in the subnet ``Till``, launched by a run since stopped."""
    h = await till(inside=True)
    await h.send("start", land=False)
    assert "try_failed" in str(await h.land(again=False))
    await h.send("stop", land=False)
    while h.pending[0].coroutine.cr_code.co_name == "_turn":
        await h.land(again=False)
    assert h.owner._loaded is not None
    [told] = await due_with_no_thread(h, monkeypatch)
    subnet = h.owner._loaded.outer.net.subnet("Till")
    assert subnet is not None
    assert told == unavailable(
        stamp=told["params"]["marking_stamp"],
        message=f"transition 'Charge' (in the net of the subnet place 'Till'){TRY_STAYS}",
        path=[{"place": "Till"}], nested_id=str(subnet.net_id), running_stamp=2,
    )


async def test_it_comes_after_what_the_catch_up_landed_and_before_the_answers_that_completes(monkeypatch):
    """The wake that finds ``Charge``'s try due lands ``Pour`` first, whose
    request waits."""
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
    assert h.owner._loaded is not None
    [pouring] = [each for each in h.owner._loaded.outer.net._live.values() if each.transition.name == "Pour"]
    go_on.set()
    assert pouring.task is not None
    await asyncio.wait([pouring.task])
    lines = await due_with_no_thread(h, monkeypatch)
    assert methods(lines) == ["landed", "thread_unavailable", "result"]
    assert lines[1] == unavailable(stamp=4)
    await tries_again(h)


async def refused_once_stopped(h: Harness, monkeypatch: pytest.MonkeyPatch, stamp: int) -> None:
    """The run stopped, the runner wakes at once for ``Charge``'s try, which gets no thread."""
    with monkeypatch.context() as refusing:
        refusing.setattr(threading.Thread, "start", cannot_start)
        assert await asyncio.wait_for(h.land(again=False), 5) == [unavailable(stamp=stamp, running_stamp=2)]


async def test_where_another_failure_stops_the_run_it_is_told_after_the_stop(monkeypatch):
    """``Pour`` fails as the wake lands it, which stops the net, launching nothing more:
    the stop names that failure, and the next wake's notification the thread."""
    go_on = asyncio.Event()

    async def pour(cup: int) -> int:
        await go_on.wait()
        raise ValueError("spilt")

    h = await till(
        Place("Cups", int, [1]), Place("Poured", int),
        Transition("Pour", pour, inputs=[Arcs.take("cup", "Cups")], outputs=[Arcs.output("poured", "Poured")]),
    )
    await h.send("fire", {"transition": "Charge"}, land=False)
    await h.land(again=False)
    await h.send("start", land=False)
    assert h.owner._loaded is not None
    [pouring] = [each for each in h.owner._loaded.outer.net._live.values() if each.transition.name == "Pour"]
    go_on.set()
    assert pouring.task is not None
    await asyncio.wait([pouring.task])
    lines = await due_with_no_thread(h, monkeypatch)
    assert methods(lines) == ["failed", "enabled", "execution_stopped"], lines
    assert (stopped(lines)["reason"], stopped(lines)["message"]) == ("transition_failed", "spilt")
    await refused_once_stopped(h, monkeypatch, 4)


async def test_where_a_key_that_fails_stops_the_run_it_is_told_after_the_stop(monkeypatch):
    """``Load`` lands in the bay ``Yards`` holds as the wake comes, and the bay's key
    fails, which stops the net, launching nothing more: the stop names the key, and the
    next wake's notification the thread."""
    go_on = asyncio.Event()

    async def load(crate: int) -> int:
        await go_on.wait()
        return crate

    def crates(bay: Net) -> int:
        if bay.place("Loaded").tokens:
            raise RuntimeError("the Yards key broke")
        return len(bay.place("Crates").tokens)

    bay = NetOperations.build([
        Place("Crates", int, [1]), Place("Loaded", int),
        Transition("Load", load, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Loaded")]),
    ], exposed=True)
    h = await till(Place("Yards", Net, [bay], nested=True, keys={"crates": Key(crates, kind=int)}))
    await h.send("fire", {"transition": "Charge"}, land=False)
    await h.land(again=False)
    await h.send("start", land=False)
    [loading] = bay._live.values()
    go_on.set()
    assert loading.task is not None
    await asyncio.wait([loading.task])
    lines = await due_with_no_thread(h, monkeypatch)
    assert "thread_unavailable" not in methods(lines), lines
    assert (stopped(lines)["reason"], "the Yards key broke" in stopped(lines)["message"]) == ("key_failed", True)
    await refused_once_stopped(h, monkeypatch, 2)


@pytest.mark.parametrize("eager", [False, True], ids=["its task to come", "its task ended"])
async def test_where_a_try_launched_before_it_fails_the_run_stops_on_the_thread(eager: bool, monkeypatch):
    """``Pour``'s last try, due first, launches in the wake that then gets no thread, and
    fails, with an eager task before the thread is asked for: it is still to land, so the
    thread alone stops the net, and ``Pour`` fails in the next call that lands, which
    launches ``Charge``'s try too."""
    async def pour(cup: int) -> None:
        raise ValueError("spilt")

    h = await till(
        Place("Cups", int, [1]),
        Transition("Pour", pour, inputs=[Arcs.take("cup", "Cups")], tries=2,
                   wait_between_tries=Timings.after(4 * SECOND)),
    )
    for name in ("Pour", "Charge"):
        await h.send("fire", {"transition": name}, land=False)
        assert "try_failed" in methods(await h.land(again=False))
    await h.send("start", land=False)
    with monkeypatch.context() as tasks:
        loop = asyncio.get_running_loop()
        tasks.setattr(loop, "create_task", lambda work, **more: asyncio.Task(work, loop=loop, eager_start=eager, **more))
        lines = await due_with_no_thread(h, monkeypatch)
    assert methods(lines) == ["try_launched", "execution_stopped"], lines
    assert lines[1]["params"]["error_type"] == "ThreadUnavailableError"
    lines = [line for line in await asyncio.wait_for(h.land(again=False), 5) if line["method"] != "enabled"]
    assert [(line["method"], line["params"]["transition"]) for line in lines] == [("failed", "Pour"), ("try_launched", "Charge")]
    while h.pending:
        await asyncio.wait_for(h.land(again=False), 5)


@pytest.mark.parametrize("method, params", [("step", {}), ("fire", {}), ("cancel", {"firing": 9})])
async def test_a_request_refused_a_thread_for_a_due_try_answers_the_one_that_waits_for_its_firing(
    method: str, params: dict, monkeypatch,
):
    """The try comes due as its transition is switched off, the runner's wake for it
    passed; switched on again, a request finds it due and gets no thread. The one that
    waited for the firing was left waiting until a later call landed."""
    h = await till()
    await h.send("fire", {"transition": "Charge", "wait": True}, land=False)
    await h.land(again=False)
    await h.send("switch_off", {"transition": "Charge"}, land=False)
    h.real_time.move_on(5 * SECOND)
    while h.pending:
        assert "try_launched" not in methods(await asyncio.wait_for(h.land(again=False), 5))
    assert methods(await h.send("switch_on", {"transition": "Charge"}, land=False)) == ["switched", "result"]
    with monkeypatch.context() as refusing:
        refusing.setattr(threading.Thread, "start", cannot_start)
        lines = await h.send(method, params, land=False)
    error = {"code": "thread_unavailable", "message": REFUSED}
    assert lines == [{"id": "5", "error": error}, {"id": "2", "error": error}]
    await tries_again(h)


async def test_a_request_refused_a_thread_for_a_due_try_stops_no_running_net_its_answer_tells(monkeypatch):
    """The call that would launch it ends with the error, not the run (rules/firing.md
    27), which has an async firing of its own in flight, and takes no turn meanwhile."""
    go_on = asyncio.Event()

    async def pour(cup: int) -> int:
        await go_on.wait()
        return cup

    h = await till(
        Place("Cups", int, [1]), Place("Poured", int),
        Transition("Pour", pour, inputs=[Arcs.take("cup", "Cups")], outputs=[Arcs.output("poured", "Poured")]),
    )
    await h.send("fire", {"transition": "Charge", "wait": True}, land=False)
    await h.land(again=False)
    await h.send("start", land=False)
    h.real_time.move_on(5 * SECOND)
    with monkeypatch.context() as refusing:
        refusing.setattr(threading.Thread, "start", cannot_start)
        lines = await h.send("step", land=False)
    error = {"code": "thread_unavailable", "message": REFUSED}
    assert lines == [{"id": "4", "error": error}, {"id": "2", "error": error}]
    assert h.owner.running
    go_on.set()
    await tries_again(h)
