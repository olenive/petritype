"""The ``execution_stopped`` of a run that did not fail says why it ended, as the summary of
the library's run does (PROTOCOL.md §6.3, §7.2, rules/firing.md 36): ``ended_because``, the
primary reason, ``reasons``, every one that holds, and ``waits_for``, everything the run waits
for with what holds it back, each path from the loaded net down. ``reason`` goes by the
primary reason: ``"until_reached"`` wherever the clock reads the run's ``until``.

No test waits by time: the clock stands still, or its source of real time is moved by hand."""

import asyncio
import datetime
from typing import Any

import pytest

from petritype import Arcs, ManualTime, Net, NetOperations, Place, SubnetPlace, Timings, Transition
from petritype.runner import protocol as wire
from tests.test_the_wire_tells_the_clock import STILL, loaded
from tests.test_the_wire_tells_what_a_net_waits_for import at, factory, hold_nodes, notes, ring_nodes, same, stopped

pytestmark = pytest.mark.asyncio

SECOND = datetime.timedelta(seconds=1)
NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
MOVING = {"kind": "simulated", "start": "2026-12-12T09:00:00.000Z", "rate": 1}
HOLD = {"kind": "launch", "words": "firing 1 of transition 'Hold' waits for a launch", "transition": "Hold", "firing": 1}


def why(lines: list[dict]) -> tuple[str, str, list[str], Any]:
    """The reason, the primary reason, every reason and what is waited for, as the wire's own
    type reads them."""
    stopped(lines)
    [params] = notes(lines, "execution_stopped")
    wire.ExecutionStopped(**params)
    return params["reason"], params["ended_because"], params["reasons"], params.get("waits_for")


async def test_a_run_with_nothing_left_is_at_rest():
    h = await loaded(factory("empty", lambda: [Place("In", int)]), clock=STILL, net="empty")
    assert why(await h.send("start")) == ("no_enabled_transitions", "at_rest", ["at_rest"], None)


async def test_a_run_that_waits_names_everything_what_has_an_instant_first():
    h = await loaded(factory("beside", lambda: [*hold_nodes(), *ring_nodes()]), clock=STILL, net="beside")
    assert why(await h.send("start")) == ("waiting", "waiting", ["waiting"], [
        {"kind": "clock", "words": f"waits for the clock: transition 'Ring' is due to fire at {at(10)}", "transition": "Ring",
         "at": at(10), "what": "fire"}, HOLD,
    ])


@pytest.mark.parametrize("reserved", [False, True])
async def test_a_run_that_reached_its_until_with_nothing_due_says_what_else_it_waits_for(reserved: bool):
    nodes = hold_nodes if reserved else lambda: [Place("In", int)]
    h = await loaded(factory("net", nodes), clock=STILL, net="net")
    lines = await h.send("start", {"until": at(5)})
    assert why(lines) == (
        ("until_reached", "instant_reached", ["instant_reached", "waiting"], [HOLD]) if reserved
        else ("until_reached", "instant_reached", ["instant_reached", "at_rest"], None)
    )
    assert "waiting" not in stopped(lines), "nothing was due by then"


async def test_a_run_that_reached_its_until_does_not_name_what_is_due_later():
    h = await loaded(factory("ring", ring_nodes), clock=STILL, net="ring")
    assert why(await h.send("start", {"until": at(5)})) == ("until_reached", "instant_reached", ["instant_reached"], None)


def lot() -> list[Any]:
    """``Ping``, due after 4 seconds, in the net of a passive place."""
    inner = NetOperations.build([
        Place("Pings", int, [1]),
        Transition("Ping", same, inputs=[Arcs.take("x", "Pings")], outputs=[Arcs.output("y", "Pings")], inline=True,
                   timing=Timings.after(4 * SECOND)),
    ], exposed=True)
    return [Place("Lot", Net, [inner], nested=True, stepping="passive")]


@pytest.mark.parametrize("until", [4, 9])
@pytest.mark.parametrize("moving", [False, True])
async def test_something_due_that_the_run_does_not_fire_is_named_with_why(until: int, moving: bool):
    """At its ``until`` the reason is the instant, on either clock, where it was ``"waiting"``."""
    source = ManualTime(NINE)
    h = await loaded(factory("lot", lot), clock=MOVING if moving else STILL, net="lot", real_time=source)
    lines = await h.send("start", {"until": at(until)}, land=not moving)
    if moving:
        source.move_on(until * SECOND)
        while not [line for line in lines if line.get("method") == "execution_stopped"]:
            lines += await asyncio.wait_for(h.land(again=False), 5)
    reached = moving or until == 4
    reason, ended_because, reasons, [ping] = why(lines)
    assert (reason, ended_because, reasons) == (
        ("until_reached", "instant_reached", ["instant_reached", "waiting"]) if reached else ("waiting", "waiting", ["waiting"])
    )
    [step] = ping["path"]
    assert step["place"] == "Lot" and ping["nested_id"]
    assert (ping["kind"], ping["what"], ping["transition"], ping["at"]) == ("clock", "fire", "Ping", at(4))
    assert ping["held_back_by"] == [{"kind": "not_fired_here", "why": "passive"}]
    assert stopped(lines)["waiting"]["transition"] == "Ping" and "next_due" in stopped(lines)


async def test_what_holds_a_thing_back_names_its_holder_from_the_loaded_net_down():
    """In a subnet, ``Look``, reserved, reads the tool that ``Grind`` would take. ``Hold``,
    reserved in the loaded net, is switched off."""
    def nodes() -> list[Any]:
        return [SubnetPlace("Shed", NetOperations.build([
            Place("Tools", int, [1]), Place("Looks", int, [1]),
            Transition("Look", lambda tool, look: None, waits_for_launch=True,
                       inputs=[Arcs.read("tool", "Tools"), Arcs.take("look", "Looks")]),
            Transition("Grind", lambda tool: None, inputs=[Arcs.take("tool", "Tools")], inline=True, priority=-1),
        ], exposed=True)), *hold_nodes()]

    h = await loaded(factory("shed", nodes), clock=STILL, net="shed")
    path = [{"place": "Shed"}]
    await h.send("start")
    await h.send("switch_off", {"transition": "Hold"})
    reason, _primary, _reasons, [hold, look, grind] = why(await h.send("start"))
    assert reason == "waiting" and hold == {**HOLD, "held_back_by": [{"kind": "switched_off"}]}
    assert (look["kind"], look["path"], "held_back_by" in look) == ("launch", path, False)
    [by] = grind["held_back_by"]
    assert (grind["kind"], grind["path"], by["kind"], by["use"], by["token"]["place"]) == (
        "free_token", path, "token", "take", "Tools",
    )
    assert by["holder"] == {
        "firing": 1, "transition": "Look", "path": path, "nested_id": grind["nested_id"], "state": "reads",
    }


async def test_a_run_that_fails_gives_its_error_and_no_reason_of_these():
    def fails(x: int) -> None:
        raise ValueError("broken")

    h = await loaded(factory("bad", lambda: [
        Place("In", int, [1]), Transition("Work", fails, inputs=[Arcs.take("x", "In")], inline=True),
    ]), clock=STILL, net="bad")
    [params] = notes(await h.send("start"), "execution_stopped")
    assert params["reason"] == "transition_failed" and not {"ended_because", "reasons", "waits_for"} & set(params)
