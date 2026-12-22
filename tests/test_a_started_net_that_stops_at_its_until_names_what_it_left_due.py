"""A started net given ``until`` on a clock that moves stops there saying what was due by
then and not launched, in the fields a stop on a clock that stands still has
(PROTOCOL.md §6.3), as the library's run ends (rules/time.md 20, 21): what is due in a net
no run fires in, and a try or a timed transition a function abandoned in the tree holds
up. With a firing in flight, or nothing left due, it stops ``until_reached``. No test
sleeps or polls: the clock reads a source moved by hand, and transition functions wait at
gates."""

import asyncio
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, ExternalState, Guards, ManualTime, Net, NetOperations, Place, Timings, Transition, petri_net,
)
from tests.test_a_run_at_its_instant_says_what_it_waits_for_alike_on_either_clock import JUDGED
from tests.test_a_run_that_ends_at_its_instant_names_what_it_left_due import HELD_BY, Held, desk
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import MOVING, NINE, SECOND, tokens
from tests.test_runner_owner import Harness, result
from tests.test_the_wire_tells_the_clock import STILL, at
from tests.test_the_wire_tells_what_a_net_waits_for import lot_nodes, same, stopped

pytestmark = pytest.mark.asyncio


def factory(name: str, build: Any, mode: Optional[str] = None) -> Any:
    @petri_net(name=name, **({"mode": mode} if mode else {}))
    def made() -> Net:
        return build()

    return made


async def started(h: Harness, net: str, moving: bool, until: int, *, threads: int = 4, reserve: bool = False) -> dict:
    """``net`` loaded and started until ``until`` seconds past nine, the source moved
    there where its clock moves; ``Hold`` reserved first where ``reserve``. What its
    ``execution_stopped`` said."""
    clock = MOVING if moving else STILL
    assert "result" in (await h.send("load", {"net": net, "params": {}, "threads": threads, "clock": clock}))[-1]
    if reserve:
        await h.send("fire", {"transition": "Hold"})
    lines = await h.send("start", {"until": at(until)}, land=not moving)
    if moving:
        while h.pending and h.pending[0].coroutine.cr_code.co_name == "_turn":
            lines += await h.land(again=False)
        h.real_time.move_on(until * SECOND)
        lines += await h.land()
    assert not h.pending, "a run stopped sets no timer"
    return stopped(lines)


@pytest.mark.parametrize("mode", [None, "24/7"])
@pytest.mark.parametrize("reserved", [False, True], ids=["alone", "beside a reservation"])
async def test_a_started_net_stops_at_until_saying_what_it_left_due_on_either_clock(
    reserved: bool, mode: Optional[str],
):
    """``Ping``, due 4 seconds past nine in a passive place's net, where no run fires:
    on a clock that moves the net stopped ``until_reached``, naming nothing; it stops
    ``waiting``, as on one that stands still, with the same fields. A ``"24/7"`` net on
    a clock that moves stops at its instant too."""
    def build() -> Net:
        return NetOperations.build(lot_nodes(reserved)(), exposed=True)

    said = []
    for moving in [True] if mode else [False, True]:
        h = Harness(factory("lot", build, mode), real_time=ManualTime(NINE))
        found = await started(h, "lot", moving, 10, reserve=reserved)
        lot = result(await h.send("get_state"))["marking"]["places"]["Lot"]["tokens"][0]["nets"][0]
        ping = {
            "kind": "clock", "at": at(4), "what": "fire", "transition": "Ping", "switched_off": False,
            "path": lot["path"], "nested_id": lot["nested_id"],
            "words": f"waits for the clock: transition 'Ping' has been due to fire since {at(4)} (in the net of token "
                     f"{lot['path'][0]['token']} of place 'Lot')",
        }
        hold = {
            "kind": "launch", "words": "firing 1 of transition 'Hold' waits for a launch", "firing": 1,
            "transition": "Hold", "clock": ping,
        }
        assert found == {
            "reason": "waiting", "waiting": hold if reserved else ping, **({} if reserved else {"next_due": at(4)}),
            "marking_version": 1 if reserved else 0, "running": False,
        }
        said.append((found["reason"], found.get("next_due")))
    assert len(set(said)) == 1


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
async def test_a_started_net_whose_last_turn_fires_says_what_it_left_due_once_the_firing_has_landed(inline: bool):
    """``Tick``, due at the instant, is the last turn's firing; ``Ping`` stays due."""
    def build() -> Net:
        return NetOperations.build([
            *lot_nodes(False)(), Place("In", int, [1]), Place("Out", int),
            Transition("Tick", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=inline,
                       timing=Timings.after(10 * SECOND)),
        ], exposed=True)

    h = Harness(factory("lot", build), real_time=ManualTime(NINE))
    found = await started(h, "lot", True, 10)
    assert tokens(h.owner._loaded.outer.net, "Out") == [1]
    assert (found["reason"], found["waiting"]["transition"], found["next_due"]) == ("waiting", "Ping", at(4))


async def test_a_started_net_with_a_firing_in_flight_at_until_stops_at_once_until_reached():
    """``Work``, launched by a request, is in flight as the clock reads the instant:
    the net stops at once, and names nothing, since what lands may let what is due
    launch."""
    held = Held()

    def build() -> Net:
        return NetOperations.build([
            *lot_nodes(False)(), Place("Jobs", int, [1]), Place("Done", int),
            Transition("Work", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                       real_time_limit=600, waits_for_launch=True),
        ], exposed=True)

    h = Harness(factory("lot", build), real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "lot", "params": {}, "threads": 4, "clock": MOVING}))[-1]
    await h.send("fire", {"transition": "Work"})
    await h.send("start", {"until": at(10)}, land=False)
    lines = await h.send("launch", {"transition": "Work"}, land=False)
    try:
        assert "launched" in [line.get("method") for line in lines]
        h.real_time.move_on(10 * SECOND)
        lines = await h.land(again=False)
        assert stopped(lines)["reason"] == "until_reached" and "waiting" not in stopped(lines)
    finally:
        held.gate.set()
    await h.land()


@pytest.mark.parametrize("what", [*HELD_BY, None])
async def test_a_started_net_held_up_by_an_abandoned_function_stops_at_until_naming_what_is_due(what: Optional[str]):
    """As the library's run: the net stops at its instant though ``Work``'s abandoned
    function runs on, and names what it left due; with nothing due, ``until_reached``."""
    held = Held()
    h = Harness(factory("desk", lambda: desk(held, what)), real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "desk", "params": {}, "threads": 1, "clock": MOVING}))[-1]
    if what == "a try":
        await h.send("fire", {"transition": "Charge"}, land=False)
        await h.land(again=False)
    await h.send("fire", {"transition": "Work"}, land=False)
    assert await asyncio.to_thread(held.begun.wait, 5)
    h.real_time.move_on(6 * SECOND)
    lines = await h.land(again=False)
    assert "failed" in [line.get("method") for line in lines] and len(h.returning) == 1
    try:
        lines = await h.send("start", {"until": at(10)}, land=False)
        assert not [line for line in lines if line.get("method") == "execution_stopped"]
        h.real_time.move_on(4 * SECOND)
        while not (found := [line for line in lines if line.get("method") == "execution_stopped"]):
            lines += await h.land(again=False)
        params = found[0]["params"]
    finally:
        held.gate.set()
        await h.returned()
    if what is None:
        assert params["reason"] == "until_reached" and "waiting" not in params
        return
    assert (params["reason"], params["next_due"]) == ("waiting", at(10))
    assert params["waiting"] == {
        "kind": "clock", "at": at(10), "switched_off": False,
        **({"what": "try", "transition": "Charge", "firing": 1,
            "words": f"waits for the clock: the next try of firing 1 of transition 'Charge' has been due since {at(10)}"}
           if what == "a try" else
           {"what": "fire", "transition": "Ring",
            "words": f"waits for the clock: transition 'Ring' has been due to fire since {at(10)}"}),
    }


@pytest.mark.parametrize("what", list(JUDGED))
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
async def test_an_error_a_started_net_meets_at_until_stops_it_on_either_clock(moving: bool, what: str):
    """``Move``, due at the instant, is the last turn's firing, and enables ``Judge``,
    whose function raises: the net stops with that error, as the library's run raises
    it. On a clock that moves it stopped ``until_reached``."""
    def build() -> Net:
        judged = dict(JUDGED[what])
        return NetOperations.build([
            Place("In", int, [1]), Place("Moved", int), Place("Judged", int),
            Transition("Move", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("moved", "Moved")], inline=True,
                       timing=Timings.after(10 * SECOND)),
            Transition("Judge", lambda moved: moved,
                       inputs=[Arcs.take("moved", "Moved", filter=judged.pop("filter", None))],
                       outputs=[Arcs.output("judged", "Judged")], inline=True, **judged),
        ], exposed=True)

    h = Harness(factory("judge", build), real_time=ManualTime(NINE))
    found = await started(h, "judge", moving, 10)
    assert (found["reason"], found["error_type"]) == ("transition_failed", "Unreadable")


@pytest.mark.parametrize("ticks", [False, True], ids=["fires nothing", "fires"])
async def test_a_stop_at_until_asks_the_functions_its_last_turn_asked_nothing_again(ticks: bool):
    """``Look``'s guard reads the sky, which the net does not hold: the last turn asks
    it, twice where it fires ``Tick``, as it chooses and as what the landing changed is
    told, and what the stop says is read on that answer: no question more."""
    counts = []
    asked: list[int] = []

    def clear(x: int) -> bool:
        asked.append(x)
        return False

    for left in (False, True):
        def build(left: bool = left) -> Net:
            return NetOperations.build([
                *(lot_nodes(False)() if left else []), Place("Sky", int, [1]), Place("In", int, [1] if ticks else []),
                Place("Out", int),
                Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                           outputs=[Arcs.output("y", "Out")], inline=True,
                           reads_external_state=ExternalState(what="the sky")),
                Transition("Tick", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=True,
                           timing=Timings.after(10 * SECOND)),
            ], exposed=True)

        h = Harness(factory("sky", build), real_time=ManualTime(NINE))
        assert "result" in (await h.send("load", {"net": "sky", "params": {}, "threads": 4, "clock": MOVING}))[-1]
        await h.send("start", {"until": at(10)}, land=False)
        asked.clear()
        h.real_time.move_on(10 * SECOND)
        found = stopped(await h.land())
        assert found["reason"] == ("waiting" if left else "until_reached")
        counts.append(len(asked))
    assert counts == ([2, 2] if ticks else [1, 1])
