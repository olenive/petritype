"""The wire tells what a net waits for as the library answers it (PROTOCOL.md §4, §5,
§6.3, §7.2): a ``waiting`` object on ``execution_stopped``, whose reason is then
``"waiting"``, on ``idle``, and as a reading in a state, which moves no stamp. Its
fields are the library's, times as the wire writes instants, a token's id as a string,
and each ``path`` from the loaded net down with the ``nested_id`` beside it.
``no_enabled_transitions`` means quiescent at every depth and nothing else. A started
net stops saying what the library's run says. No test sleeps: clocks stand still, and
launches the owner hands out are held."""

import asyncio
from datetime import timedelta
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, ClockWaiting, LaunchWaiting, Net, NetOperations, Place, Port, RunContext, Runner, SubnetPlace,
    Timings, Transition, petri_net,
)
from tests.test_runner_owner import result
from tests.test_the_wire_tells_the_clock import NINE, STILL, at, loaded

pytestmark = pytest.mark.asyncio

SECOND = timedelta(seconds=1)


def same(x: int) -> int:
    return x


def notes(lines: list[dict], method: str) -> list[dict]:
    return [line["params"] for line in lines if line.get("method") == method]


def stopped(lines: list[dict]) -> dict:
    """What the one ``execution_stopped`` said, but why the run ended (``without_why``)."""
    [found] = notes(lines, "execution_stopped")
    return without_why(found)


# The reason of a stop, by the primary reason the run ended for (PROTOCOL.md §6.3).
REASONS = {"instant_reached": "until_reached", "waiting": "waiting", "at_rest": "no_enabled_transitions"}


def without_why(params: dict) -> dict:
    """What an ``execution_stopped`` said, but why the run ended (§6.3), which is seen here to
    agree with the rest: a failure gives no reason of these; else the reason is that of the
    primary one, what is waited for is named where waiting is a reason and only there, and the
    one thing ``waiting`` names is among them, but what is due only after an ``until`` reached.
    What the three say is held by ``test_the_wire_says_why_a_run_ended``."""
    rest = {name: value for name, value in params.items() if name not in ("ended_because", "reasons", "waits_for")}
    if params["reason"] in ("transition_failed", "key_failed"):
        assert rest == params
        return rest
    reasons, waits_for = params["reasons"], params.get("waits_for", [])
    assert params["ended_because"] == reasons[0] and params["reason"] == REASONS[reasons[0]]
    assert ("waiting" in reasons) == bool(waits_for) and not {"waiting", "at_rest"} <= set(reasons)
    one = params.get("waiting")
    if one is not None:
        assert (one["transition"], one.get("firing")) in [(each.get("transition"), each.get("firing")) for each in waits_for]
    return rest


def hold_nodes() -> list[Any]:
    return [
        Place("Door", int, [1]), Place("Held", int),
        Transition("Hold", same, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", "Held")],
                   waits_for_launch=True, inline=True),
    ]


def ring_nodes(every: int = 10) -> list[Any]:
    return [
        Place("Bells", int, [1]),
        Transition("Ring", same, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Bells")], inline=True,
                   timing=Timings.every(every * SECOND)),
    ]


def factory(name: str, nodes: Any, mode: str = "") -> Any:
    @petri_net(name=name, **({"mode": mode} if mode else {}))
    def build() -> Net:
        return NetOperations.build(nodes(), exposed=True)

    return build


LAUNCH = {"kind": "launch", "words": "firing 1 of transition 'Hold' waits for a launch", "firing": 1,
          "transition": "Hold"}
RING = {"kind": "clock", "words": f"waits for the clock: transition 'Ring' is due to fire at {at(10)}",
        "at": at(10), "what": "fire", "transition": "Ring", "switched_off": False}


# --- a stop -------------------------------------------------------------------------------------------


async def test_a_started_net_with_a_firing_reserved_stops_waiting_saying_so():
    h = await loaded(factory("hold", hold_nodes), clock=STILL, net="hold")
    lines = await h.send("start")
    assert stopped(lines) == {"reason": "waiting", "waiting": LAUNCH, "marking_stamp": 1, "running": False, "running_stamp": 2}


async def test_a_started_net_beside_a_reservation_stops_waiting_with_the_clock_beside_it():
    h = await loaded(factory("beside", lambda: [*hold_nodes(), *ring_nodes()]), clock=STILL, net="beside")
    lines = await h.send("start")
    assert stopped(lines) == {
        "reason": "waiting", "waiting": {**LAUNCH, "clock": RING}, "marking_stamp": 1, "running": False, "running_stamp": 2,
    }


async def test_a_started_net_that_waits_for_the_clock_stops_waiting_with_next_due():
    h = await loaded(factory("ring", ring_nodes), clock=STILL, net="ring")
    lines = await h.send("start")
    assert stopped(lines) == {
        "reason": "waiting", "waiting": RING, "next_due": at(10), "marking_stamp": 0, "running": False, "running_stamp": 2,
    }


class Declined(Exception):
    """The card was declined."""


def till_nodes() -> list[Any]:
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    return [
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   inline=True, tries=2, wait_between_tries=Timings.after(20 * SECOND)),
    ]


async def test_a_started_net_whose_try_waits_for_its_switch_stops_waiting_for_it_not_quiescent():
    """It stopped ``no_enabled_transitions``, though a firing waits between tries."""
    h = await loaded(factory("till", till_nodes), clock=STILL, net="till")
    await h.send("fire", {"transition": "Charge"})
    await h.send("switch_off", {"transition": "Charge"})
    lines = await h.send("start")
    assert stopped(lines) == {
        "reason": "waiting", "marking_stamp": 3, "running": False, "running_stamp": 2, "waiting": {
            "kind": "switch", "firing": 1, "transition": "Charge",
            "words": "firing 1 of transition 'Charge' waits between tries for its transition to be switched on",
        },
    }


def lot_nodes(reserved: bool) -> Any:
    """``Ping``, every 4 seconds, in the net of a passive place, which no run fires in;
    with ``reserved``, ``Hold`` beside it."""
    def nodes() -> list[Any]:
        inner = NetOperations.build([
            Place("Pings", int, [1]),
            Transition("Ping", same, inputs=[Arcs.take("x", "Pings")], outputs=[Arcs.output("y", "Pings")],
                       inline=True, timing=Timings.every(4 * SECOND)),
        ], exposed=True)
        return [Place("Lot", Net, [inner], nested=True, stepping="passive"), *(hold_nodes() if reserved else [])]

    return nodes


@pytest.mark.parametrize("reserved", [False, True], ids=["alone", "beside a reservation"])
async def test_a_run_until_an_instant_that_ends_at_something_late_stops_saying_it_as_the_librarys_run(reserved):
    """On a clock that stands still, ``Ping``, due in 4 seconds in a net no run fires in,
    holds the run there: it stopped ``no_enabled_transitions``, or ``waiting_for_launch``
    beside a reservation, as though nothing were due; the library's run says it waits for
    ``Ping``, the reservation first where there is one."""
    h = await loaded(factory("lot", lot_nodes(reserved)), clock=STILL, net="lot")
    lines = await h.send("start", {"until": at(10)})
    found = stopped(lines)
    lot = result(await h.send("get_state"))["marking"]["places"]["Lot"]["tokens"][0]["nets"][0]
    ping = {
        "kind": "clock", "at": at(4), "what": "fire", "transition": "Ping", "switched_off": False,
        "path": lot["path"], "nested_id": lot["nested_id"],
        "words": f"waits for the clock: transition 'Ping' has been due to fire since {at(4)} (in the net of token "
                 f"{lot['path'][0]['token']} of place 'Lot')",
    }
    if reserved:
        assert found["reason"] == "waiting" and found["waiting"] == {**LAUNCH, "clock": ping}
    else:
        assert (found["reason"], found["waiting"], found["next_due"]) == ("waiting", ping, at(4))
    net = lot_nodes(reserved)
    library = NetOperations.build(net(), exposed=True, clock=Clock.simulated(NINE))
    summary = await Runner.run(RunContext(library), until=NINE + 10 * SECOND)
    answer = summary.waiting.clock if isinstance(summary.waiting, LaunchWaiting) else summary.waiting
    assert isinstance(answer, ClockWaiting) and (answer.at, answer.transition) == (NINE + 4 * SECOND, "Ping")


async def test_a_started_net_stops_no_enabled_transitions_only_where_nothing_waits():
    h = await loaded(factory("quiet", lambda: [Place("In", int), Transition("T", same, inputs=[Arcs.take("x", "In")])]),
                     clock=STILL, net="quiet")
    assert stopped(await h.send("start")) == {"reason": "no_enabled_transitions", "marking_stamp": 0, "running": False, "running_stamp": 2}


# --- idle ---------------------------------------------------------------------------------------------


async def test_a_24_7_net_idles_saying_what_it_waits_for():
    h = await loaded(factory("beside", lambda: [*hold_nodes(), *ring_nodes()], mode="24/7"), clock=STILL, net="beside")
    lines = await h.send("start")
    [idle] = notes(lines, "idle")
    assert idle["waiting"] == {**LAUNCH, "clock": RING} and idle["next_due"] == at(10)


async def test_a_24_7_net_that_waits_for_nothing_idles_without_it():
    h = await loaded(factory("quiet", lambda: [Place("In", int), Transition("T", same, inputs=[Arcs.take("x", "In")])],
                             mode="24/7"), clock=STILL, net="quiet")
    [idle] = notes(await h.send("start"), "idle")
    assert "waiting" not in idle


# --- a state --------------------------------------------------------------------------------------------


async def test_a_state_reads_what_the_net_waits_for_which_moves_no_stamp():
    h = await loaded(factory("ring", ring_nodes), clock=STILL, net="ring")
    state = result(await h.send("get_state"))
    assert state["waiting"] == RING
    stamp = state["marking_stamp"]
    lines = await h.send("advance", {})
    assert [line.get("method") for line in lines if "method" in line] == ["clock", "enabled"]
    state = result(await h.send("get_state"))
    assert "waiting" not in state and state["marking_stamp"] == stamp, "Ring can launch: nothing waits"


def lot_with_a_till() -> list[Any]:
    """``Charge``, as in ``till_nodes``, in the net of a passive place, and ``Hold``."""
    return [
        Place("Lot", Net, [NetOperations.build(till_nodes(), exposed=True)], nested=True, stepping="passive"),
        *hold_nodes(),
    ]


async def test_a_state_carries_no_waiting_where_a_try_is_due_in_a_passive_net():
    """``Charge``'s next try is due in the net of a passive place, which a run launches
    though it fires nothing new there: the state carries no ``waiting``, ``Hold``
    reserved beside it, and a started net launches the try, then stops waiting for
    ``Hold``'s launch (``rules/time.md`` 20)."""
    h = await loaded(factory("lot", lot_with_a_till), clock=STILL, net="lot")
    await h.send("fire", {"transition": "Hold"})
    lot = h.owner._loaded.outer.net.place("Lot").tokens[0]
    firing = await NetOperations.fire(lot, "Charge")
    assert firing is not None and firing.between_tries
    await h.send("advance", {})
    assert result(await h.send("get_state"))["clock"]["now"] == at(20)
    assert "waiting" not in result(await h.send("get_state")), "the try is due"
    found = stopped(await h.send("start"))
    assert lot.place("Paid").tokens == [7]
    assert (found["reason"], found["waiting"]) == ("waiting", LAUNCH)


async def test_the_state_of_a_net_inside_says_where_from_the_loaded_net():
    h = await loaded(factory("desk", lambda: [SubnetPlace("Desk", NetOperations.build(hold_nodes(), exposed=True))]),
                     clock=STILL, net="desk")
    desk = result(await h.send("get_state"))["marking"]["places"]["Desk"]["subnet"]
    inner = h.owner._loaded.outer.net.subnet("Desk")
    assert inner is not None
    await NetOperations.fire(inner, "Hold")
    expected = {**LAUNCH, "path": [{"place": "Desk"}], "nested_id": desk["nested_id"],
                "words": "firing 1 of transition 'Hold' waits for a launch (in the net of the subnet place 'Desk')"}
    assert result(await h.send("get_state"))["waiting"] == expected
    inside = result(await h.send("get_state", {"path": [{"place": "Desk"}]}))
    assert inside["waiting"] == {**expected, "words": "firing 1 of transition 'Hold' waits for a launch"}, (
        "the net asked is the subnet; its words start there, its path from the loaded net"
    )


class Gate:
    """An async transition function that waits for ``open``."""

    def __init__(self) -> None:
        self.open = asyncio.Event()

    async def function(self, **handed: Any) -> int:
        await self.open.wait()
        return 1


def light(gate: Gate) -> list[Any]:
    return [
        Place("Light", int, [1]), Place("Looks", int, [1]), Place("Seen", int), Place("Changed", int),
        Transition("Change", same, inputs=[Arcs.take("x", "Light")], outputs=[Arcs.output("y", "Changed")]),
        Transition("Look", gate.function, inputs=[Arcs.take("look", "Looks"), Arcs.read("light", "Light")],
                   outputs=[Arcs.output("y", "Seen")]),
    ]


TAKER_WHY = (
    "a firing that takes a token needs it alone, and one being read is held, shared, until its firing lands. Fire "
    "it again once that firing has landed"
)


async def test_a_state_tells_a_token_in_use_by_its_id_as_a_string_and_its_holder():
    gate = Gate()
    h = await loaded(factory("light", lambda: light(gate)), clock=STILL, net="light")
    await h.send("fire", {"transition": "Look"}, land=False)
    state = result(await h.send("get_state"))
    light_id = state["marking"]["places"]["Light"]["tokens"][0]["id"]
    assert state["waiting"] == {
        "kind": "free_token", "transition": "Change", "use": "take",
        "token": {"place": "Light", "id": light_id},
        "holder": {"firing": 1, "transition": "Look", "state": "reads"},
        "words": f"transition 'Change' waits for a free token: firing 1 of transition 'Look' reads a token it would "
                 f"take, until it lands, and {TAKER_WHY}",
    }
    gate.open.set()
    await h.land()


def grab(letter: str) -> str:
    return letter


def desk_across(gate: Gate, reader: str) -> list[Any]:
    """The subnet ``Desk``'s port ``Inbox`` holds a letter: with ``reader`` ``"the net
    around"``, the subnet's ``Grab`` takes it and ``Peek``, of the net around, reads it;
    with ``"the subnet"``, the other way round."""
    peek: list[Any] = [Transition("Peek", gate.function, inputs=[Arcs.read("letter", "Inbox")],
                                  outputs=[Arcs.output("n", "Peeked")]), Place("Peeked", int)]
    take: list[Any] = [Transition("Grab", grab, inputs=[Arcs.take("letter", "Inbox")],
                                  outputs=[Arcs.output("y", "Grabbed")]), Place("Grabbed", str)]
    sub = NetOperations.build([Place("Inbox", str, ["x"], port=True), *(take if reader == "the net around" else peek)],
                              exposed=True)
    port = Port("Desk", "Inbox")
    around: list[Any] = [
        Transition("Peek", gate.function, inputs=[Arcs.read("letter", port)], outputs=[Arcs.output("n", "Peeked")]),
        Place("Peeked", int),
    ] if reader == "the net around" else [
        Transition("Grab", grab, inputs=[Arcs.take("letter", port)], outputs=[Arcs.output("y", "Grabbed")]),
        Place("Grabbed", str),
    ]
    return [SubnetPlace("Desk", sub), *around]


async def test_a_holder_in_the_net_around_the_net_asked_is_said_by_its_path_from_the_loaded_net():
    gate = Gate()
    h = await loaded(factory("across", lambda: desk_across(gate, "the net around")), clock=STILL, net="across")
    await h.send("fire", {"transition": "Peek"}, land=False)
    inside = result(await h.send("get_state", {"path": [{"place": "Desk"}]}))
    found = inside["waiting"]
    assert (found["kind"], found["path"], found["nested_id"]) == ("held", [{"place": "Desk"}], inside["nested_id"])
    assert "token" not in found, "the net asked is itself held, at its port"
    assert found["holder"] == {"firing": 1, "transition": "Peek", "state": "in_flight"}, "the loaded net's: no path"
    assert "waiting" not in result(await h.send("get_state")), "a subnet held at a port is not looked into"
    gate.open.set()
    await h.land()


async def test_a_holder_in_the_net_around_a_subnet_deeper_inside_is_said_by_its_path_from_the_loaded_net():
    gate = Gate()

    @petri_net(name="deeper")
    def build() -> Net:
        return NetOperations.build([SubnetPlace("Floor", NetOperations.build(desk_across(gate, "the net around"),
                                                                             exposed=True))], exposed=True)

    h = await loaded(build, clock=STILL, net="deeper")
    floor = result(await h.send("get_state"))["marking"]["places"]["Floor"]["subnet"]
    net = h.owner._loaded.outer.net.subnet("Floor")
    assert net is not None
    peeking = await NetOperations.fire(net, "Peek")
    assert peeking is not None
    inside = result(await h.send("get_state", {"path": [{"place": "Floor"}, {"place": "Desk"}]}))
    assert inside["waiting"]["path"] == [{"place": "Floor"}, {"place": "Desk"}]
    assert inside["waiting"]["holder"] == {
        "firing": peeking.id, "transition": "Peek", "path": [{"place": "Floor"}], "nested_id": floor["nested_id"],
        "state": "in_flight",
    }
    gate.open.set()
    await NetOperations.wait(net, [peeking])


async def test_a_state_tells_a_try_due_later_by_its_firing():
    h = await loaded(factory("till", till_nodes), clock=STILL, net="till")
    await h.send("fire", {"transition": "Charge"})
    assert result(await h.send("get_state"))["waiting"] == {
        "kind": "clock", "at": at(20), "what": "try", "transition": "Charge", "firing": 1, "switched_off": False,
        "words": f"waits for the clock: the next try of firing 1 of transition 'Charge' is due at {at(20)}",
    }


async def test_a_holder_in_a_subnet_across_a_port_is_said_by_its_path_and_nested_id():
    gate = Gate()
    h = await loaded(factory("across", lambda: desk_across(gate, "the subnet")), clock=STILL, net="across")
    sub = h.owner._loaded.outer.net.subnet("Desk")
    assert sub is not None
    peeking = await NetOperations.fire(sub, "Peek")
    assert peeking is not None
    for _ in range(10):
        await asyncio.sleep(0)
    state = result(await h.send("get_state"))
    desk = state["marking"]["places"]["Desk"]
    assert state["waiting"]["token"] == {"place": "Desk", "port": "Inbox", "id": desk["ports"]["Inbox"]["tokens"][0]["id"]}
    assert state["waiting"]["holder"] == {
        "firing": peeking.id, "transition": "Peek", "path": [{"place": "Desk"}], "nested_id": desk["subnet"]["nested_id"],
        "state": "reads",
    }
    gate.open.set()
    await NetOperations.wait(sub, [peeking])


def shelf(gate: Gate) -> list[Any]:
    ticking = NetOperations.build([
        Place("P", int, [1]), Place("Q", int),
        Transition("Tick", same, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Q")]),
    ], exposed=True)
    return [
        Place("Shelf", Net, [ticking], nested=True), Place("Go", int, [1]), Place("Spent", int),
        Transition("Read", gate.function, inputs=[Arcs.read("shelf", "Shelf"), Arcs.take("go", "Go")],
                   outputs=[Arcs.output("n", "Spent")]),
    ]


async def test_a_state_tells_a_net_held_still_with_something_enabled():
    gate = Gate()
    h = await loaded(factory("shelf", lambda: shelf(gate)), clock=STILL, net="shelf")
    await h.send("fire", {"transition": "Read"}, land=False)
    state = result(await h.send("get_state"))
    token = state["marking"]["places"]["Shelf"]["tokens"][0]["id"]
    assert state["waiting"] == {
        "kind": "held", "token": {"place": "Shelf", "id": token},
        "holder": {"firing": 1, "transition": "Read", "state": "reads"},
        "words": f"a net of token {token} of place 'Shelf' has something enabled and is held still: firing 1 of "
                 f"transition 'Read' reads the token that carries it, until it lands",
    }
    gate.open.set()
    await h.land()


async def test_a_state_of_a_quiescent_net_carries_no_waiting():
    h = await loaded(factory("quiet", lambda: [Place("In", int), Transition("T", same, inputs=[Arcs.take("x", "In")])]),
                     clock=STILL, net="quiet")
    assert "waiting" not in result(await h.send("get_state"))

