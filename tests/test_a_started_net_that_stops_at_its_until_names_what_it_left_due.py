"""A started net given ``until`` on a clock that moves stops there saying what was due by
then and not launched, in the fields a stop on a clock that stands still has
(PROTOCOL.md §6.3), as the library's run ends (rules/time.md 20, 21): what is due in a net
no run fires in, and a try or a timed transition a function abandoned in the tree holds
up. With a firing in flight it stops at once, ``until_reached``, naming in the same
fields what was due; with nothing left due, ``until_reached`` alone. No test
sleeps or polls: the clock reads a source moved by hand, and transition functions wait at
gates."""

import asyncio
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, ExternalState, Guards, ManualTime, Net, NetOperations, Place, Port, SubnetPlace, Timings, Transition, petri_net,
)
from tests.test_a_run_at_its_instant_says_what_it_waits_for_alike_on_either_clock import JUDGED
from tests.test_a_run_that_ends_at_its_instant_names_what_it_left_due import HELD_BY, Held, desk
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import MOVING, NINE, SECOND, Declined, tokens
from tests.test_runner_owner import Harness, result
from tests.test_the_wire_tells_the_clock import STILL, at
from tests.test_the_wire_tells_what_a_net_waits_for import hold_nodes, lot_nodes, ring_nodes, same, stopped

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
    ``waiting``, as on one that stands still, with the same fields. A ``"24/7"`` net
    stops there too, on either clock; on one that stands still it idled, running on."""
    def build() -> Net:
        return NetOperations.build(lot_nodes(reserved)(), exposed=True)

    said = []
    for moving in [False, True]:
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
            "marking_stamp": 1 if reserved else 0, "running": False, "running_stamp": 2,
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


def judge_nodes(what: str) -> list[Any]:
    """``Move``, inline, due 10 seconds past nine, whose token enables ``Judge``, one of
    whose functions, ``what``, raises."""
    judged = dict(JUDGED[what])
    return [
        Place("Raw", int, [1]), Place("Moved", int), Place("Judged", int),
        Transition("Move", same, inputs=[Arcs.take("x", "Raw")], outputs=[Arcs.output("moved", "Moved")], inline=True,
                   timing=Timings.after(10 * SECOND)),
        Transition("Judge", lambda moved: moved,
                   inputs=[Arcs.take("moved", "Moved", filter=judged.pop("filter", None))],
                   outputs=[Arcs.output("judged", "Judged")], inline=True, **judged),
    ]


def busy(held: Held, *more: Any) -> Any:
    """``Mix``, on a thread, at a gate; and ``more``."""
    return lambda: NetOperations.build([
        Place("Jobs", int, [1]), Place("Done", int),
        Transition("Mix", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   real_time_limit=600),
        *more,
    ], exposed=True)


async def stopped_in_flight(held: Held, build: Any, *, threads: int = 1, reserve: bool = False, until: int = 10) -> dict:
    """What the ``execution_stopped`` said of a net started until ``until`` seconds past
    nine with ``Mix``, launched by a request, in flight from nine on; ``Hold`` reserved
    first where ``reserve``. ``Mix`` lands after the stop."""
    h = Harness(factory("shop", build), real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "shop", "params": {}, "threads": threads, "clock": MOVING}))[-1]
    if reserve:
        await h.send("fire", {"transition": "Hold"})
    await h.send("fire", {"transition": "Mix"}, land=False)
    lines = await h.send("start", {"until": at(until)}, land=False)
    try:
        h.real_time.move_on(until * SECOND)
        while not (found := [line for line in lines if line.get("method") == "execution_stopped"]):
            lines += await asyncio.wait_for(h.land(again=False), 5)
        assert tokens(h.owner._loaded.outer.net, "Done") == [], "it waited for no landing"
    finally:
        held.gate.set()
    landed = [line.get("method") for line in await h.land()]
    assert landed[0] == "landed" and "launched" not in landed, "stopped, it launches nothing more"
    [stop] = found
    return stop["params"]


async def test_a_started_net_whose_own_firing_returns_as_the_clock_reads_until_takes_its_last_turn():
    """``Mix``, the run's own firing, returns while the clock reads the instant, which has
    not passed: the run's last turn follows, and launches ``Bake``, due since 5."""
    held = Held()
    h = Harness(factory("shop", busy(held, *bake())), real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "shop", "params": {}, "threads": 1, "clock": MOVING}))[-1]
    lines = await h.send("start", {"until": at(10)}, land=False)
    assert "launched" in [line.get("method") for line in lines]
    for _due in range(2):  # the wakes at 5 and at 10, which launch nothing and stop nothing
        h.real_time.move_on(5 * SECOND)
        assert await asyncio.wait_for(h.land(again=False), 5) == []
    held.gate.set()
    lines = await h.land()
    assert [line["params"]["transition"] for line in lines if line.get("method") == "launched"] == ["Bake"]
    assert stopped(lines) == {"reason": "until_reached", "marking_stamp": 4, "running": False, "running_stamp": 2}


def bake(**more: Any) -> list[Any]:
    """``Bake``, on a thread, due 5 seconds past nine."""
    return [
        Place("In", int, [1]), Place("Out", int),
        Transition("Bake", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   timing=Timings.after(5 * SECOND), **more),
    ]


BAKE_DUE = {
    "kind": "clock", "at": at(5), "what": "fire", "transition": "Bake", "switched_off": False,
    "words": f"waits for the clock: transition 'Bake' has been due to fire since {at(5)}",
}


@pytest.mark.parametrize("reserved", [False, True], ids=["alone", "beside a reservation"])
async def test_a_started_net_with_a_firing_in_flight_at_until_stops_at_once_naming_what_was_due(reserved: bool):
    """``Bake`` waits for the one thread, which ``Mix`` has: the net stops at once,
    ``until_reached``, since a turn more once ``Mix`` lands could launch ``Bake``, and
    names it in the fields a stop ``waiting`` has. It named nothing."""
    held = Held()
    found = await stopped_in_flight(held, busy(held, *bake(), *(hold_nodes() if reserved else [])), reserve=reserved)
    hold = {
        "kind": "launch", "words": "firing 1 of transition 'Hold' waits for a launch", "firing": 1,
        "transition": "Hold", "clock": BAKE_DUE,
    }
    assert found == {
        "reason": "until_reached", "waiting": hold if reserved else BAKE_DUE,
        **({} if reserved else {"next_due": at(5)}), "marking_stamp": 2 if reserved else 1, "running": False, "running_stamp": 2,
    }


@pytest.mark.parametrize("beside", ["nothing", "a reservation", "something due later", "a deadline of the firing's own"])
async def test_a_started_net_with_a_firing_in_flight_and_nothing_left_due_names_nothing_at_until(beside: str):
    """As before: ``until_reached`` and no more. ``Mix``'s own deadline, later than the
    instant, is no launch left due."""
    held = Held()
    build = {
        "nothing": busy(held), "a reservation": busy(held, *hold_nodes()), "something due later": busy(held, *bake()),
        "a deadline of the firing's own": lambda: NetOperations.build([
            Place("Jobs", int, [1]), Place("Done", int),
            Transition("Mix", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                       real_time_limit=600, net_time_deadline=Timings.after(11 * SECOND)),
        ], exposed=True),
    }[beside]
    until = 3 if beside == "something due later" else 10
    found = await stopped_in_flight(held, build, reserve=beside == "a reservation", until=until)
    assert found == {
        "reason": "until_reached", "marking_stamp": 2 if beside == "a reservation" else 1, "running": False, "running_stamp": 2,
    }


async def test_a_started_net_with_a_firing_in_flight_names_a_try_due_that_waits_for_its_thread():
    """``Charge``'s second try, due at 5, waits for the thread ``Mix`` has."""
    held, calls = Held(), []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    h = Harness(factory("shop", busy(
        held, Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   tries=2, wait_between_tries=Timings.after(5 * SECOND)),
    )), real_time=ManualTime(NINE))
    await h.send("load", {"net": "shop", "params": {}, "threads": 1, "clock": MOVING})
    await h.send("fire", {"transition": "Charge"}, land=False)
    await h.land(again=False)
    lines = await h.send("fire", {"transition": "Mix"}, land=False)
    lines += await h.send("start", {"until": at(10)}, land=False)
    try:
        h.real_time.move_on(10 * SECOND)
        while not [line for line in lines if line.get("method") == "execution_stopped"]:
            lines += await asyncio.wait_for(h.land(again=False), 5)
    finally:
        held.gate.set()
    await h.land()
    found = stopped(lines)
    assert (found["reason"], found["next_due"]) == ("until_reached", at(5))
    assert found["waiting"] == {
        "kind": "clock", "at": at(5), "what": "try", "transition": "Charge", "firing": 1, "switched_off": False,
        "words": f"waits for the clock: the next try of firing 1 of transition 'Charge' has been due since {at(5)}",
    }


async def test_a_started_net_with_a_firing_in_flight_names_what_a_net_no_run_fires_in_left_due():
    """``Ping``, in a passive place's net, which ``Mix``'s landing would not launch:
    the reason is ``until_reached`` still, since a firing is in flight."""
    held = Held()
    found = await stopped_in_flight(held, busy(held, *lot_nodes(False)()), threads=4)
    assert (found["reason"], found["next_due"]) == ("until_reached", at(4))
    assert (found["waiting"]["transition"], found["waiting"]["path"][0]["place"]) == ("Ping", "Lot")


@pytest.mark.parametrize("beside", [False, True], ids=["alone", "beside something else timed"])
@pytest.mark.parametrize("port", [False, True], ids=["from its own place", "from a port of a subnet"])
async def test_a_started_net_names_what_is_due_in_a_net_its_firing_in_flight_took(port: bool, beside: bool):
    """``Mix``, in flight at the instant, took the token whose net has ``Ping`` due: the
    stop says where that token was taken from, the net's nested id and who holds it, whether or not
    the net it was taken from has something timed of its own."""
    held, nested = Held(), []

    def mix(job: Net) -> Net:
        held.function(0)
        return job

    def build() -> Net:
        inner = NetOperations.build([
            Place("Pings", int, [1]),
            Transition("Ping", same, inputs=[Arcs.take("x", "Pings")], outputs=[Arcs.output("y", "Pings")],
                       inline=True, timing=Timings.every(4 * SECOND)),
        ], exposed=True)
        nested.append(str(inner.net_id))
        jobs = Place("Jobs", Net, [inner], nested=True, stepping="passive", port=port)
        ring = ring_nodes(60) if beside else []
        return NetOperations.build([
            *([SubnetPlace("Hall", NetOperations.build([jobs, *ring], exposed=True))] if port else [jobs, *ring]),
            Place("Done", Net, nested=True, stepping="passive"),
            Transition("Mix", mix, inputs=[Arcs.take("job", Port("Hall", "Jobs") if port else "Jobs")],
                       outputs=[Arcs.output("done", "Done")], real_time_limit=600),
        ], exposed=True)

    found = await stopped_in_flight(held, build)
    assert (found["reason"], found["next_due"]) == ("until_reached", at(4))
    hall = " (in the net of the subnet place 'Hall')" if port else ""
    assert found["waiting"] == {
        "kind": "clock", "at": at(4), "what": "fire", "transition": "Ping", "switched_off": False,
        "path": [*([{"place": "Hall"}] if port else []), {"place": "Jobs", "token": "1", "net": ""}],
        "nested_id": nested[-1],
        "holder": {"firing": 1, "transition": "Mix", "state": "in_flight"},
        "words": f"waits for the clock: transition 'Ping' has been due to fire since {at(4)}, its net held by firing 1 of "
                 f"transition 'Mix' of net 'shop', until it lands (in the net of token 1 of place 'Jobs'){hall}",
    }


async def test_a_deadline_that_passes_as_the_last_turn_looks_is_nothing_left_due():
    """``Look``'s guard, asked in the last turn, takes a second, in which ``Mix``'s own
    deadline passes: ``Mix`` was launched, and the stop names nothing."""
    held, slow = Held(), []

    def clear(x: int) -> bool:
        if slow:
            h.real_time.move_on(slow.pop() * SECOND)
        return False

    h = Harness(factory("shop", lambda: NetOperations.build([
        Place("Jobs", int, [1]), Place("Done", int), Place("Sky", int, [1]), Place("Seen", int),
        Transition("Mix", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   real_time_limit=600, net_time_deadline=Timings.after(11 * SECOND)),
        Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")], inline=True, reads_external_state=ExternalState(what="the sky")),
    ], exposed=True)), real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "shop", "params": {}, "threads": 1, "clock": MOVING}))[-1]
    await h.send("fire", {"transition": "Mix"}, land=False)
    await h.send("start", {"until": at(10)}, land=False)
    try:
        assert await h.land(again=False) == [], "the wait another took the place of"
        slow.append(1)
        h.real_time.move_on(10 * SECOND)
        found = stopped(await asyncio.wait_for(h.land(again=False), 5))
        assert not slow and found == {"reason": "until_reached", "marking_stamp": 1, "running": False, "running_stamp": 2}
    finally:
        held.gate.set()
        await h.land()
        if h.returning:
            await h.returned()


@pytest.mark.parametrize("left", [False, True], ids=["nothing left due", "something left due"])
async def test_a_stop_with_a_firing_in_flight_asks_the_functions_its_last_turn_asked_nothing_again(left: bool):
    """``Look``'s guard reads the sky, which the net does not hold: the last turn asks
    it once, and the stop, with ``Bake`` left due or not, nothing more."""
    held, asked = Held(), []

    def clear(x: int) -> bool:
        asked.append(x)
        return False

    h = Harness(factory("shop", busy(
        held, *(bake() if left else []), Place("Sky", int, [1]), Place("Seen", int),
        Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")], inline=True, reads_external_state=ExternalState(what="the sky")),
    )), real_time=ManualTime(NINE))
    assert "result" in (await h.send("load", {"net": "shop", "params": {}, "threads": 1, "clock": MOVING}))[-1]
    await h.send("fire", {"transition": "Mix"}, land=False)
    await h.send("start", {"until": at(10)}, land=False)
    try:
        assert await h.land(again=False) == [], "the wait another took the place of"
        if left:
            h.real_time.move_on(5 * SECOND)
            assert await asyncio.wait_for(h.land(again=False), 5) == []
        asked.clear()
        h.real_time.move_on((5 if left else 10) * SECOND)
        found = stopped(await asyncio.wait_for(h.land(again=False), 5))
        assert (found["reason"], "waiting" in found, len(asked)) == ("until_reached", left, 1)
    finally:
        held.gate.set()
    await h.land()


@pytest.mark.parametrize("what", list(JUDGED))
async def test_an_error_a_started_net_meets_at_until_with_a_firing_in_flight_stops_it(what: str):
    """``Move``, due at the instant, is the last turn's firing, and enables ``Judge``,
    whose function raises: the stop says it, a firing in flight or not. It said
    ``until_reached``."""
    held = Held()
    found = await stopped_in_flight(held, busy(held, *judge_nodes(what)))
    assert (found["reason"], found["error_type"]) == ("transition_failed", "Unreadable")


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
        return NetOperations.build(judge_nodes(what), exposed=True)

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
