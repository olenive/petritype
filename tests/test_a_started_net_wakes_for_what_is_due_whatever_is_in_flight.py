"""A running net on a clock that moves is woken at the next instant something comes due
and at its ``until`` (PROTOCOL.md §6.3), whatever wait was handed out before: a firing
in flight as ``start`` arrives, a landing before that instant, a ``stop`` and another
``start``, or a change that brings something due sooner. No test sleeps or polls: the
clock reads a source moved by hand, and transition functions wait at gates."""

import asyncio
from typing import Any

import pytest

from petritype import Arcs, ManualTime, Net, NetOperations, Place, Timings, Transition, petri_net
from petritype.core.clock import ClockStates
from tests.test_a_run_that_ends_at_its_instant_names_what_it_left_due import Held
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import MOVING, NINE, SECOND, Declined, tokens
from tests.test_runner_owner import Harness, methods, result
from tests.test_the_wire_tells_the_clock import at
from tests.test_the_wire_tells_what_a_net_waits_for import same, stopped

pytestmark = pytest.mark.asyncio


def timed(name: str, seconds: int, *tokens_at_rest: int) -> list[Any]:
    """The transition ``name``, inline, due ``seconds`` after its place holds a token."""
    return [
        Place(f"{name} in", int, list(tokens_at_rest)), Place(f"{name} out", int),
        Transition(name, same, inputs=[Arcs.take("x", f"{name} in")], outputs=[Arcs.output("y", f"{name} out")],
                   inline=True, timing=Timings.after(seconds * SECOND)),
    ]


async def shop(held: Held, *more: Any, threads: int = 4) -> Harness:
    """A net loaded on a clock that moves from nine: ``Mix``, on a thread, at a gate,
    and ``more``."""
    @petri_net(name="shop")
    def build() -> Net:
        return NetOperations.build([
            Place("Jobs", int, [1]), Place("Done", int),
            Transition("Mix", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                       real_time_limit=600),
            *more,
        ], exposed=True)

    h = Harness(build, real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "shop", "params": {}, "threads": threads, "clock": MOVING}))[-1]
    return h


async def until_told(h: Harness, method: str) -> list[dict]:
    """Every wait handed out handed back as it ends, oldest first, until ``method`` is
    told: what was told."""
    lines: list[dict] = []
    while method not in methods(lines):
        assert h.pending, f"no wait is out, and no {method} was told"
        lines += await asyncio.wait_for(h.land(again=False), 5)
    return lines


async def test_a_net_started_with_a_firing_in_flight_stops_at_its_until():
    """``Mix``, launched by a request, is in flight as ``start`` arrives: the net stops
    as its clock reads the instant, where it stopped only once ``Mix`` landed."""
    held = Held()
    h = await shop(held)
    await h.send("fire", {"transition": "Mix"}, land=False)
    lines = await h.send("start", {"until": at(10)}, land=False)
    try:
        assert methods(lines) == ["result"]
        h.real_time.move_on(10 * SECOND)
        assert stopped(await until_told(h, "execution_stopped"))["reason"] == "until_reached"
    finally:
        held.gate.set()
    assert methods(await h.land())[0] == "landed"
    assert not h.pending


async def test_a_net_started_with_a_firing_in_flight_fires_what_comes_due_meanwhile():
    held = Held()
    h = await shop(held, *timed("Bake", 5, 1))
    await h.send("fire", {"transition": "Mix"}, land=False)
    await h.send("start", {"until": at(10)}, land=False)
    try:
        h.real_time.move_on(5 * SECOND)
        assert "launched" in methods(await until_told(h, "landed"))
        assert tokens(h.owner._loaded.outer.net, "Bake out") == [1]
        h.real_time.move_on(5 * SECOND)
        assert stopped(await until_told(h, "execution_stopped"))["reason"] == "until_reached"
    finally:
        held.gate.set()
    await h.land()


async def test_a_net_wakes_once_for_what_is_due_and_held_up():
    """``Bake``, due at 5, waits for the one thread, which ``Mix`` has: the wait after
    its instant is for ``until``, not one for its instant again, which would end at once."""
    held = Held()
    h = await shop(
        held, Place("In", int, [1]), Place("Out", int),
        Transition("Bake", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   timing=Timings.after(5 * SECOND)),
        threads=1,
    )
    await h.send("fire", {"transition": "Mix"}, land=False)
    await h.send("start", {"until": at(10)}, land=False)
    try:
        assert await h.land(again=False) == [], "the wait another took the place of"
        h.real_time.move_on(5 * SECOND)
        assert methods(await asyncio.wait_for(h.land(again=False), 5)) == [], "due, and no thread for it"
        assert ClockStates.instant(h.owner._loaded.wake_at) == NINE + 10 * SECOND
        h.real_time.move_on(5 * SECOND)
        assert methods(await asyncio.wait_for(h.land(again=False), 5)) == ["execution_stopped"]
    finally:
        held.gate.set()
    await h.land()


async def test_a_net_whose_firing_lands_before_its_until_stops_there_still():
    """The wait handed out for ``until`` ends early, as ``Mix`` lands: another is handed
    out for it, where the net ran on for ever."""
    held = Held()
    h = await shop(held)
    await h.send("start", {"until": at(10)}, land=False)
    h.real_time.move_on(4 * SECOND)
    held.gate.set()
    assert "execution_stopped" not in methods(await until_told(h, "landed"))
    h.real_time.move_on(6 * SECOND)
    assert stopped(await until_told(h, "execution_stopped"))["reason"] == "until_reached"
    assert not h.pending


async def test_a_net_stopped_and_started_again_until_the_same_instant_stops_there():
    held = Held()
    h = await shop(held)
    held.gate.set()
    await h.send("start", {"until": at(10)}, land=False)
    await until_told(h, "landed")
    assert result(await h.send("stop", land=False))["status"] == "stopped"
    await h.send("start", {"until": at(10)}, land=False)
    h.real_time.move_on(10 * SECOND)
    assert stopped(await until_told(h, "execution_stopped"))["reason"] == "until_reached"
    assert not h.pending


async def test_a_running_net_wakes_for_what_a_request_brings_due_sooner():
    """``Bake``, due at 9, is waited for; an ``inject`` enables ``Ring``, due at 3."""
    held = Held()
    held.gate.set()
    h = await shop(held, *timed("Bake", 9, 1), *timed("Ring", 3))
    await h.send("start", {"until": at(10)}, land=False)
    await until_told(h, "landed")
    while h.pending[0].coroutine.cr_code.co_name == "_turn":
        await h.land(again=False)
    await h.send("inject", {"place": "Ring in", "token": 7}, land=False)
    h.real_time.move_on(3 * SECOND)
    [launched] = [line for line in await until_told(h, "landed") if line.get("method") == "launched"]
    assert launched["params"]["transition"] == "Ring"
    h.real_time.move_on(7 * SECOND)
    lines = await until_told(h, "execution_stopped")
    assert [line["params"]["transition"] for line in lines if line.get("method") == "launched"] == ["Bake"]


async def test_a_net_not_running_wakes_for_a_try_though_a_firing_was_in_flight_first():
    """``Charge``, launched beside ``Mix`` in flight, fails its first try; its next is
    due in 5 seconds, and launches then."""
    held, calls = Held(), []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    h = await shop(
        held, Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   inline=True, tries=2, wait_between_tries=Timings.after(5 * SECOND)),
    )
    await h.send("fire", {"transition": "Mix"}, land=False)
    lines = await h.send("fire", {"transition": "Charge"}, land=False)
    try:
        assert "try_failed" in methods(lines)
        h.real_time.move_on(5 * SECOND)
        assert "try_launched" in methods(await until_told(h, "landed"))
        assert tokens(h.owner._loaded.outer.net, "Paid") == [7]
    finally:
        held.gate.set()
    await h.land()


async def test_a_wait_another_took_the_place_of_changes_nothing_as_it_ends():
    held = Held()
    h = await shop(held)
    await h.send("fire", {"transition": "Mix"}, land=False)
    await h.send("start", {"until": at(10)}, land=False)
    try:
        assert len(h.pending) == 2
        assert await asyncio.wait_for(h.land(again=False), 5) == []
        assert len(h.pending) == 1, "one wait is out"
        await h.send("get_state", land=False)
        assert len(h.pending) == 1, "and a call with nothing due sooner hands out no other"
    finally:
        held.gate.set()
    await h.send("stop", land=False)
    await h.land()
