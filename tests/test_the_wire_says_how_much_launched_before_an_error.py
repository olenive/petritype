"""A ``fire``, a ``step`` or a press that meets an error of a designer's function or of
an observer is answered ``net_function_failed``, its words saying what is true of that
request: ``before any launch``, or ``after 1 launch``, ``after 2 launches``, a later
try's launch counted, and one in a net inside. What it launched is told before the
answer (PROTOCOL.md §3, §6.3)."""

import asyncio
import datetime

import pytest

from petritype import (
    Arcs, ControlSpec, Guards, Net, NetOperations, Place, SubnetPlace, Timings, Transition, petri_net,
)
from firing_helpers import after_its_turn
from tests.test_runner_owner import Harness

pytestmark = pytest.mark.asyncio


@petri_net(name="shipping")
def shipping(at_parcel: int = 1) -> Net:
    """``Ship``, inline, as many at once as there are parcels; its guard fails for the
    parcel ``at_parcel``, and its function for parcel 2."""
    def fits(parcel: int) -> bool:
        if parcel == at_parcel:
            raise RuntimeError("the guard fails")
        return True

    def ship(parcel: int) -> int:
        if parcel == 2:
            raise ValueError("parcel 2 broke")
        return parcel

    return NetOperations.build([
        Place("Parcels", int, [1, 2, 3]), Place("Shipped", int),
        Transition("Ship", ship, inline=True, auto_concurrency=3, guard=Guards.function(fits),
                   inputs=[Arcs.take("parcel", "Parcels")], outputs=[Arcs.output("shipped", "Shipped")]),
    ])


def told(lines: list) -> list[str]:
    """The method of each line before the answer that tells a firing."""
    methods = [
        line["params"]["event"]["method"] if line["method"] == "nested" else line["method"] for line in lines[:-1]
    ]
    return [method for method in methods if method != "enabled"]


@pytest.mark.parametrize(("at_parcel", "when", "events"), [
    (1, "before any launch", []),
    (2, "after 1 launch", ["launched", "landed"]),
    (3, "after 2 launches", ["launched", "launched", "landed", "failed"]),
])
async def test_a_step_says_how_many_firings_it_had_launched(at_parcel: int, when: str, events: list[str]):
    h = Harness(shipping)
    await h.loaded("shipping", {"at_parcel": at_parcel})
    lines = await h.send("step")
    assert lines[-1] == {"id": "2", "error": {
        "message": f"a step met an error {when}: RuntimeError: the guard fails", "code": "net_function_failed",
    }}
    assert told(lines) == events


def observed(net: Net, kind: str) -> Net:
    """``net`` with an observer, of the nets inside too, that raises as a ``kind`` is
    told, the call then going no further."""
    def seen(event, _path, _net) -> None:
        if type(event).__name__ == kind:
            raise KeyError(f"seen {kind}")

    NetOperations.observe(net, seen, inside=True, stop_on_failure=True)
    return net


def moving() -> list:
    return [
        Place("In", int, [1]), Place("Out", int),
        Transition("Move", lambda x: x, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ]


@petri_net(name="watched", controls={"move": ControlSpec.fire("Move", "Move")})
def watched() -> Net:
    return observed(NetOperations.build(moving()), "Landed")


@petri_net(name="watched-inside")
def watched_inside() -> Net:
    return observed(NetOperations.build([SubnetPlace("Hall", NetOperations.build(moving()))]), "Landed")


@pytest.mark.parametrize(("net", "method", "params", "act"), [
    (watched, "fire", {}, "a firing"),
    (watched, "fire", {"transition": "Move"}, "firing 'Move' by name"),
    (watched, "press", {"control": "move"}, "a press of 'move'"),
    (watched_inside, "fire", {}, "a firing"),
], ids=["fire", "named fire", "press", "fire in a net inside"])
async def test_a_fire_and_a_press_whose_firing_an_observer_met_say_it_launched(net, method: str, params: dict, act: str):
    h = Harness(net)
    await h.loaded("watched" if net is watched else "watched-inside")
    lines = await h.send(method, params)
    assert lines[-1]["error"] == {
        "message": f"{act} met an error after 1 launch: KeyError: 'seen Landed'", "code": "net_function_failed",
    }
    assert told(lines) == ["launched", "landed"]


@petri_net(name="trying")
def trying() -> Net:
    """``Charge``, inline, fails its first try, the next due a second after; ``Ship``'s
    guard fails once it may fire, which the parameter ``open`` says."""
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise ValueError("declined")
        return order

    def fits(parcel: int, open: bool) -> bool:
        if open:
            raise RuntimeError("the guard fails")
        return False

    return NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int), Place("Parcels", int, [1]),
        Transition("Charge", charge, inline=True, tries=2, inputs=[Arcs.take("order", "Orders")],
                   wait_between_tries=Timings.after(datetime.timedelta(seconds=1)),
                   outputs=[Arcs.output("paid", "Paid")]),
        Transition("Ship", lambda parcel: None, inline=True, guard=Guards.function(fits),
                   inputs=[Arcs.take("parcel", "Parcels")]),
    ], params={"open": False})


async def test_a_later_try_the_request_launched_is_a_launch():
    """The try is held up, due, while ``Charge`` is switched off, so that the ``step``
    launches it, which then meets the guard's error."""
    h = Harness(trying)
    await h.send("load", {"net": "trying", "clock": {"kind": "simulated", "start": "2026-12-22T00:00:00Z"}})
    assert "result" in (await h.send("step"))[-1], "Charge's first try fails"
    await h.send("switch_off", {"transition": "Charge"})
    advanced = (await h.send("advance", {"by": 1}))[-1]
    assert "result" in advanced, advanced
    await h.send("switch_on", {"transition": "Charge"})
    await h.send("set_param", {"param": "open", "value": True})
    lines = await h.send("step")
    assert lines[-1]["error"] == {
        "message": "a step met an error after 1 launch: RuntimeError: the guard fails", "code": "net_function_failed",
    }
    assert told(lines) == ["try_launched", "landed"]


@pytest.mark.parametrize("waits, done, events", [
    (False, "1 launch", ["launched", "landed"]), (True, "1 reservation", ["reserved"]),
], ids=["launched", "reserved"])
@pytest.mark.parametrize("method, act", [("step", "a step"), ("fire", "a firing"), ("start", "")])
async def test_a_step_whose_check_after_its_last_launch_fails_is_answered_as_any_failed_step(
    method: str, act: str, waits: bool, done: str, events: list[str],
):
    """``Crush`` waits for the car, in which ``Remove radio`` runs. ``Lunch`` takes the good
    operator, and the guard of ``Crush``, asked about the bad one to find whether the car is
    held still, fails (``rules/nets-inside-nets.md`` 21). A net that runs stops there."""
    gate = asyncio.Event()

    async def remove_radio(radio: int) -> int:
        await asyncio.wait_for(gate.wait(), 5)
        return radio

    def fits(operator: str) -> bool:
        if operator == "bad operator":
            raise RuntimeError("the guard fails")
        return True

    @petri_net(name="scrapyard")
    def scrapyard() -> Net:
        car = NetOperations.build([
            Place("Radio", int, [1]), Place("Parts", int),
            Transition("Remove radio", remove_radio, inputs=[Arcs.take("radio", "Radio")], outputs=[Arcs.output("part", "Parts")]),
        ])
        return after_its_turn(NetOperations.build([
            Place("Cars", Net, [car], nested=True),
            Place("Operators", str, ["good operator", "bad operator"]), Place("Away", str),
            Transition("Crush", lambda car, operator: None, inline=True, guard=Guards.function(fits),
                       inputs=[Arcs.take("car", "Cars"), Arcs.take("operator", "Operators")]),
            Transition("Lunch", lambda operator: operator, inline=True, waits_for_launch=waits,
                       inputs=[Arcs.take("operator", "Operators")], outputs=[Arcs.output("away", "Away")]),
        ]))

    h = Harness(scrapyard)
    await h.loaded("scrapyard")
    [fired, *_answered] = await h.send("fire", land=False)
    assert fired["params"]["event"]["method"] == "launched", "in the car"
    lines = await h.send(method, land=False)
    if method == "start":
        lines = [line for line in lines if "result" not in line]
        [*_told, stopped] = lines
        assert stopped["method"] == "execution_stopped", "in its first turn"
        assert (stopped["params"]["reason"], stopped["params"]["message"]) == ("transition_failed", "the guard fails")
    else:
        assert lines[-1]["error"] == {
            "message": f"{act} met an error after {done}: RuntimeError: the guard fails", "code": "net_function_failed",
        }
    assert told(lines) == events
    for launch in h.pending:
        launch.coroutine.close()
