"""The wire tells who holds a net, and a net's stamp counts it (PROTOCOL.md §4,
§7.1, §7.2, §12.3, §12.7).

A net that a token carries directly is told who holds it on its own stream: ``held``,
``nested``-wrapped, at each moment a firing of the net around takes or reads the
token, launches the reservation that holds it, and lets it go, each raising that
net's stamp by one, with the ``coming`` of each of its places where the firing's
room changed. A reader that follows the net's stream alone, from a ``get_state``,
keeps its state as a fresh ``get_state`` gives it. A net deeper inside a held net
names no holder. A read at a port changes the port place for the net across it.
``enabled`` reaches every net whose transitions' entries changed: a net around one
that fired, and a net a firing holds. In a net inside, waiting for a thread is a
reading: the loaded net's ``threads`` tells what is in use, and the net's next
``enabled``, sent for another cause, carries its waiting as it stands then.
"""

import asyncio
import copy
import threading
from datetime import timedelta

import pytest

from petritype import (
    Arcs, ManualTime, NestedNets, Net, NetOperations, PassOn, Place, SubnetPlace, Transition, petri_net,
)
from petritype.core.events import Port
from petritype.core.waiting import Waits
from tests.test_runner_owner import NOW, Harness, methods, result
from tests.firing_helpers import HeldStarts, after_its_turn

pytestmark = pytest.mark.asyncio

THREADS = 4

# What ``enabled`` tells of a transition (§7.2), the keys a reader keeps from it.
TOLD = (
    "enabling_degree", "waiting_for_free_token", "firable", "waiting_for_thread", "outranked_by", "held_back",
    "enabling_failed", "priority_failed", "enabled_since", "due", "timing_failed",
)
# Members of a state that are readings of the whole tree, told by the loaded net (§4).
READINGS = ("clock", "threads", "running")


def inside(lines, nested_id):
    """The lines of the net ``nested_id`` among ``lines``: the events its ``nested``
    wrappers carry."""
    return [line["params"]["event"] for line in lines
            if line.get("method") == "nested" and line["params"]["nested_id"] == nested_id]


class Follower:
    """A reader that follows one inner net's stream alone, from its ``get_state``:
    it applies each of that net's lines, expects each state notification at one more
    than the stamp it holds, and keeps the net's path from the wrappers."""

    def __init__(self, state: dict):
        self.state = copy.deepcopy(state)
        self.nested_id = state["nested_id"]
        self.stamps = [state["marking_stamp"]]

    def follow(self, lines):
        for line in lines:
            if line.get("method") != "nested" or line["params"]["nested_id"] != self.nested_id:
                continue
            self.state["path"] = line["params"]["path"]
            event = line["params"]["event"]
            method, params = event["method"], event["params"]
            if method == "enabled":
                assert params["marking_stamp"] == self.state["marking_stamp"], "enabled moves no stamp"
                for name, entry in params["transitions"].items():
                    transition = self.state["transitions"][name]
                    for key in TOLD:
                        transition.pop(key, None)
                    transition.update(entry)
                continue
            assert params["marking_stamp"] == self.state["marking_stamp"] + 1, (
                f"{method} at {params['marking_stamp']}, after {self.state['marking_stamp']}"
            )
            self.state["marking_stamp"] = params["marking_stamp"]
            self.stamps.append(params["marking_stamp"])
            places = self.state["marking"]["places"]
            if method == "held":
                if params["held_by"]:
                    self.state["held_by"] = params["held_by"]
                else:
                    self.state.pop("held_by", None)
                for entry in params.get("places", []):
                    places[entry["place"]]["coming"] = entry["coming"]
            elif method == "added":
                places[params["place"]]["tokens"].append({"id": params["id"], "label": params["label"]})
                places[params["place"]]["count"] += 1
            else:
                raise AssertionError(f"a line this reader does not follow: {method}")

    @staticmethod
    def comparable(state: dict) -> dict:
        """A state less its readings, each transition by what ``enabled`` tells of it."""
        kept = {key: value for key, value in state.items() if key not in READINGS}
        kept["transitions"] = {
            name: {key: value for key, value in entry.items() if key in TOLD}
            for name, entry in state["transitions"].items()
        }
        return kept

    async def agrees(self, harness: Harness):
        fresh = result(await harness.send("get_state", {"nested_id": self.nested_id}))
        assert self.comparable(self.state) == self.comparable(fresh)


# --- a yard: a box carried by a token, held by the yard's firings --------------------------


def fill(s: str) -> PassOn[str]:
    return PassOn(s)


def box() -> Net:
    """``In``, a port with room for one, and ``Fill``, which puts the spare there:
    held back while a firing of the yard holds the room."""
    return NetOperations.build([
        Place("In", str, port=True, capacity=1),
        Place("Spare", str, ["s"]),
        Place("Deep", Net, [NetOperations.build([
            Place("Dot", str, ["x"]), Place("Dash", str),
            Transition("Tap", fill, inputs=[Arcs.take("s", "Dot")], outputs=[Arcs.output("s", "Dash", passes_on="s")]),
        ], exposed=True)], nested=True, autonomous=False),
        SubnetPlace("Sub", NetOperations.build([Place("Room", str, ["r"], port=True)], exposed=True)),
        Transition("Fill", fill, inputs=[Arcs.take("s", "Spare")], outputs=[Arcs.output("s", "In", passes_on="s")]),
    ], exposed=True)


def hold(b: Net) -> PassOn[Net]:
    return PassOn(b)


def deliver(order: str, b: Net) -> PassOn[Net]:
    NestedNets.put(b, "In", [PassOn(order)])
    return PassOn(b)


def look(b: Net) -> None:
    return None


@petri_net(name="yard")
def yard() -> Net:
    return NetOperations.build([
        Place("Orders", str, ["a"]),
        Place("Field", Net, [box()], nested=True, autonomous=False),
        Transition("Hold", hold, waits_for_launch=True,
                   inputs=[Arcs.take("b", "Field", reaches=(Arcs.reach("In", at_most=1),))],
                   outputs=[Arcs.output("b", "Field", passes_on="b")]),
        Transition("Deliver", deliver,
                   inputs=[Arcs.take("order", "Orders"),
                           Arcs.take("b", "Field", reaches=(Arcs.reach("In", passes_on="order"),))],
                   outputs=[Arcs.output("b", "Field", passes_on="b")]),
        Transition("Look", look, inputs=[Arcs.read("b", "Field")], auto_concurrency=2, inline=True),
    ], exposed=True)


async def loaded_yard():
    harness = Harness(yard)
    await harness.loaded("yard", threads=THREADS)
    [token] = result(await harness.send("get_state"))["marking"]["places"]["Field"]["tokens"]
    held = token["nets"][0]["nested_id"]
    state = result(await harness.send("get_state", {"nested_id": held}))
    return harness, token, held, state


def held_line(stamp, *holders, places=None):
    params = {"held_by": list(holders)}
    if places is not None:
        params["places"] = places
    return {"method": "held", "params": {**params, "marking_stamp": stamp, "running": False, "running_stamp": 0}}


async def test_a_held_nets_stream_alone_keeps_its_state_through_take_launch_and_landing(monkeypatch):
    harness, token, held, state = await loaded_yard()
    follower = Follower(state)
    assert "held_by" not in state and state["transitions"]["Fill"]["enabling_degree"] == 1

    reserved = await harness.send("fire", {"transition": "Hold"})
    follower.follow(reserved)
    await follower.agrees(harness)
    assert methods(reserved) == ["reserved", "nested", "enabled", "nested", "result"], (
        "the outer line, the held net's line, then each net's enabled, the net around first"
    )
    hold_entry = {"firing": 1, "transition": "Hold", "reserved": True}
    assert inside(reserved, held)[0] == held_line(1, hold_entry, places=[{"place": "In", "coming": 1}])
    assert reserved[1]["params"]["path"] == [{"place": "Field", "token": token["id"], "net": ""}], (
        "where the token was taken from"
    )
    fill_told = inside(reserved, held)[1]["params"]["transitions"]["Fill"]
    assert fill_told["enabling_degree"] == 0 and fill_told["held_back"]["limit"] == "room", (
        "the held net's own transition is held back by the room its holder reserved there"
    )

    starts = HeldStarts(monkeypatch)
    launched = await harness.send("launch", {"firing": 1}, land=False)
    follower.follow(launched)
    await follower.agrees(harness)
    assert methods(launched)[:2] == ["launched", "nested"]
    assert inside(launched, held) == [held_line(2, {"firing": 1, "transition": "Hold"})], (
        "a reservation launched: its holder is no longer reserved, and the room stays"
    )

    starts.open.set()
    landed = await harness.land()
    follower.follow(landed)
    await follower.agrees(harness)
    assert methods(landed)[:2] == ["landed", "nested"]
    assert inside(landed, held)[0] == held_line(3, places=[{"place": "In", "coming": 0}])
    assert inside(landed, held)[1]["params"]["transitions"]["Fill"]["enabling_degree"] == 1

    delivered = await harness.send("fire", {"transition": "Deliver", "wait": True})
    follower.follow(delivered)
    await follower.agrees(harness)
    assert [event["method"] for event in inside(delivered, held) if event["method"] != "enabled"] == [
        "held", "added", "held",
    ], "taken, the transition function's write landing with its firing, let go"
    assert follower.stamps == [0, 1, 2, 3, 4, 5, 6], "every stamp one more than the last"


async def test_readers_are_told_as_they_come_and_go_within_one_batch():
    """``Look`` is inline and may fire twice at once: a step launches both and lands
    both before its lines are written, and each moment is told as it stood."""
    harness, _token, held, state = await loaded_yard()
    for transition in ("Hold", "Deliver"):
        await harness.send("switch_off", {"transition": transition})
    lines = await harness.send("step")
    assert [event["params"]["held_by"] for event in inside(lines, held) if event["method"] == "held"] == [
        [{"firing": 1, "transition": "Look"}],
        [{"firing": 1, "transition": "Look"}, {"firing": 2, "transition": "Look"}],
        [{"firing": 2, "transition": "Look"}],
        [],
    ]
    follower = Follower(state)
    follower.follow(lines)
    await follower.agrees(harness)


async def test_a_net_deeper_inside_a_held_net_names_no_holder_and_is_told_nothing():
    harness, _token, held, state = await loaded_yard()
    deep = state["marking"]["places"]["Deep"]["tokens"][0]["nets"][0]["nested_id"]
    sub = state["marking"]["places"]["Sub"]["subnet"]["nested_id"]
    lines = await harness.send("fire", {"transition": "Hold"})
    assert {line["params"]["nested_id"] for line in lines if line.get("method") == "nested"} == {held}
    assert result(await harness.send("get_state", {"nested_id": held}))["held_by"] == [
        {"firing": 1, "transition": "Hold", "reserved": True},
    ]
    for nested_id in (deep, sub):
        inner = result(await harness.send("get_state", {"nested_id": nested_id}))
        assert "held_by" not in inner and inner["marking_stamp"] == 0, "held because the net around it is"
    [refused] = await harness.send("launch", {"nested_id": deep, "transition": "Tap"})
    assert refused["error"]["code"] == "held_by_firing", "and refused as before"


async def test_a_reservation_cancelled_lets_its_net_go():
    harness, _token, held, _state = await loaded_yard()
    await harness.send("fire", {"transition": "Hold"})
    lines = await harness.send("cancel", {"firing": 1})
    assert methods(lines)[:2] == ["failed", "nested"]
    assert inside(lines, held)[0] == held_line(2, places=[{"place": "In", "coming": 0}])


async def test_a_net_gone_with_its_token_is_told_nothing_at_the_landing():
    def eat(b: Net) -> None:
        return None

    @petri_net(name="eater")
    def eater() -> Net:
        return NetOperations.build([
            Place("Field", Net, [box()], nested=True, autonomous=False),
            Transition("Eat", eat, inputs=[Arcs.take("b", "Field")]),
        ], exposed=True)

    harness = Harness(eater)
    await harness.loaded("eater", threads=THREADS)
    [token] = result(await harness.send("get_state"))["marking"]["places"]["Field"]["tokens"]
    held = token["nets"][0]["nested_id"]
    lines = await harness.send("fire", {"wait": True})
    assert [event["method"] for event in inside(lines, held)] == ["held"], "told held at the launch, and no more"


# --- a function abandoned keeps what it holds until it returns ----------------------------

LIMIT = 0.03
GATE = threading.Event()
# Set as a transition function held by ``GATE`` begins. A transition function that has not
# begun when its firing runs out of time never runs, so a test moves real time past the
# limit only once one has begun.
BEGUN = threading.Event()


async def run_out_of_time(harness: Harness, method: str, params: dict) -> list[dict]:
    """``method`` that launches a firing held by ``GATE``; once its transition function
    has begun, real time is moved past its limit: what was told, from the launch to the
    failure."""
    BEGUN.clear()
    sent = await harness.send(method, params, land=False)
    assert await asyncio.to_thread(BEGUN.wait, 5), "the transition function began"
    harness.real_time.move_on(timedelta(seconds=1))
    return [*sent, *await harness.land()]


def stall(b: Net) -> PassOn[Net]:
    BEGUN.set()
    GATE.wait(5)
    return PassOn(b)


@petri_net(name="stalled-yard")
def stalled_yard() -> Net:
    return NetOperations.build([
        Place("Field", Net, [box()], nested=True, autonomous=False),
        Transition("Stall", stall, real_time_limit=LIMIT,
                   inputs=[Arcs.take("b", "Field", reaches=(Arcs.reach("In", at_most=1),))],
                   outputs=[Arcs.output("b", "Field", passes_on="b")]),
    ], exposed=True)


async def test_an_abandoned_function_gives_back_the_room_at_its_failure_and_the_net_at_its_return():
    GATE.clear()
    harness = Harness(stalled_yard, real_time=ManualTime(NOW))
    await harness.loaded("stalled-yard", threads=THREADS)
    [token] = result(await harness.send("get_state"))["marking"]["places"]["Field"]["tokens"]
    held = token["nets"][0]["nested_id"]
    lines = await run_out_of_time(harness, "fire", {"wait": True})
    failed = next(line for line in lines if line.get("method") == "failed")["params"]
    assert failed["kind"] == "timed_out" and failed["abandoned"] is True
    stall_entry = {"firing": 1, "transition": "Stall"}
    assert [event for event in inside(lines, held) if event["method"] == "held"] == [
        held_line(1, stall_entry, places=[{"place": "In", "coming": 1}]),
        held_line(2, stall_entry, places=[{"place": "In", "coming": 0}]),
    ], "the room comes back at the failure; the function keeps the net"
    assert result(await harness.send("get_state", {"nested_id": held}))["held_by"] == [stall_entry]
    GATE.set()
    lines = await harness.returned()
    assert methods(lines)[:2] == ["function_returned", "nested"]
    assert inside(lines, held)[0] == held_line(3), "let go at its return"
    assert "held_by" not in result(await harness.send("get_state", {"nested_id": held}))


# --- a read at a port --------------------------------------------------------------------------


def taste(bottle: str) -> None:
    return None


def slow_taste(bottle: str) -> None:
    BEGUN.set()
    GATE.wait(5)


def slow_take(glass: str) -> PassOn[str]:
    BEGUN.set()
    GATE.wait(5)
    return PassOn(glass)


def cellar() -> Net:
    return NetOperations.build([
        Place("Rack", str, ["Rioja"], port=True),
        Place("Glasses", str, ["glass"], port=True),
        Place("Notes", str),
        Transition("Peek", taste, inputs=[Arcs.read("bottle", "Rack")], waits_for_launch=True),
    ], exposed=True)


@petri_net(name="house")
def house() -> Net:
    return NetOperations.build([
        SubnetPlace("Cellar", cellar()),
        Place("Shelf", str),
        Transition("Inspect", taste, inputs=[Arcs.read("bottle", Port("Cellar", "Rack"))], waits_for_launch=True),
        Transition("Sip", slow_taste, inputs=[Arcs.read("bottle", Port("Cellar", "Rack"))], real_time_limit=LIMIT),
        Transition("Pour", slow_take, inputs=[Arcs.take("glass", Port("Cellar", "Glasses"))],
                   outputs=[Arcs.output("glass", "Shelf", passes_on="glass")], real_time_limit=LIMIT),
    ], exposed=True)


async def loaded_house(real_time=None):
    harness = Harness(house, real_time=real_time)
    await harness.loaded("house", threads=THREADS)
    outer = result(await harness.send("get_state"))
    cellar_id = outer["marking"]["places"]["Cellar"]["subnet"]["nested_id"]
    return harness, outer, cellar_id


async def cellar_stamp(harness, cellar_id):
    return result(await harness.send("get_state", {"nested_id": cellar_id}))["marking_stamp"]


async def test_a_read_at_a_port_from_outside_moves_the_subnet_at_each_moment():
    harness, outer, cellar_id = await loaded_house()
    start = await cellar_stamp(harness, cellar_id)
    reserved = await harness.send("fire", {"transition": "Inspect"})
    launched = await harness.send("launch", {"firing": 1}, land=False)
    landed = await harness.land()
    told = [next(line for line in lines if line.get("method") == method)["params"]
            for lines, method in ((reserved, "reserved"), (launched, "launched"), (landed, "landed"))]
    assert [line["subnet_marking_stamps"] for line in told] == [
        {"Cellar": start + 1}, {"Cellar": start + 2}, {"Cellar": start + 3},
    ], "who holds the bottle changed in the cellar's marking each time"
    assert [line["marking_stamp"] for line in told] == [
        outer["marking_stamp"] + 1, outer["marking_stamp"] + 2, outer["marking_stamp"] + 3,
    ]
    assert await cellar_stamp(harness, cellar_id) == start + 3


async def test_a_read_at_its_own_port_moves_the_net_around():
    harness, outer, cellar_id = await loaded_house()
    stamp = outer["marking_stamp"]
    after_its_turn(harness.owner._loaded.outer.net)
    reserved = await harness.send("fire")  # the cellar's turn, its Peek reading its own port
    launched = await harness.send("launch", {"nested_id": cellar_id, "firing": 1})
    for lines, method, moved in ((reserved, "reserved", stamp + 1), (launched, "launched", stamp + 2)):
        [wrapper] = [line["params"] for line in lines if line.get("method") == "nested"
                     and line["params"]["event"]["method"] == method]
        assert wrapper["event"]["params"]["outer_marking_stamp"] == moved, method
        assert wrapper["marking_stamp"] == moved, "the house's stamp moved, told on the wrapper"


async def test_an_abandoned_function_at_a_port_moves_the_subnet_at_its_return_not_at_its_failure():
    GATE.clear()
    harness, _outer, cellar_id = await loaded_house(ManualTime(NOW))
    lines = await run_out_of_time(harness, "fire", {"transition": "Sip", "wait": True})
    failed = next(line for line in lines if line.get("method") == "failed")["params"]
    assert failed["abandoned"] is True and "subnet_marking_stamps" not in failed, (
        "the function keeps the bottle: who holds it did not change"
    )
    before = await cellar_stamp(harness, cellar_id)
    GATE.set()
    lines = await harness.returned()
    returned = next(line for line in lines if line.get("method") == "function_returned")["params"]
    assert returned["subnet_marking_stamps"] == {"Cellar": before + 1}, "let go at its return"
    assert await cellar_stamp(harness, cellar_id) == before + 1


async def test_a_token_taken_at_a_port_and_kept_by_an_abandoned_function_moves_the_subnet_at_its_return():
    GATE.clear()
    harness, _outer, cellar_id = await loaded_house(ManualTime(NOW))
    lines = await run_out_of_time(harness, "fire", {"transition": "Pour", "wait": True})
    failed = next(line for line in lines if line.get("method") == "failed")["params"]
    assert failed["abandoned"] is True and "subnet_marking_stamps" in failed, "put back at the port"
    before = await cellar_stamp(harness, cellar_id)
    GATE.set()
    lines = await harness.returned()
    returned = next(line for line in lines if line.get("method") == "function_returned")["params"]
    assert returned["subnet_marking_stamps"] == {"Cellar": before + 1}, "the glass put back is let go at its return"


# --- enabled reaches every net whose entries changed -------------------------------------------


def step_on(s: str) -> str:
    return s


def use(c: Net) -> PassOn[Net]:
    return PassOn(c)


def c_net() -> Net:
    return NetOperations.build([
        Place("P", str, ["p"]), Place("Q", str),
        Transition("Step", step_on, inputs=[Arcs.take("s", "P")], outputs=[Arcs.output("s", "Q")]),
    ], exposed=True)


def b_net() -> Net:
    return NetOperations.build([
        Place("Cs", Net, [c_net()], nested=True),
        Place("Used", int),
        Transition("Use", lambda c: 1, inputs=[Arcs.take("c", "Cs")], outputs=[Arcs.output("n", "Used")]),
    ], exposed=True)


@petri_net(name="nest")
def nest() -> Net:
    return NetOperations.build([Place("Bs", Net, [after_its_turn(b_net())], nested=True)], exposed=True)


async def test_a_net_around_a_net_that_fired_is_told_its_entries():
    harness = Harness(nest)
    await harness.loaded("nest", threads=THREADS)
    state = result(await harness.send("get_state"))
    b = state["marking"]["places"]["Bs"]["tokens"][0]["nets"][0]["nested_id"]
    b_state = result(await harness.send("get_state", {"nested_id": b}))
    c = b_state["marking"]["places"]["Cs"]["tokens"][0]["nets"][0]["nested_id"]
    lines = await harness.send("fire", land=False)
    assert [event["method"] for event in inside(lines, c)] == ["launched", "enabled"]
    assert inside(lines, b) == [{"method": "enabled", "params": {
        "transitions": {"Use": {"enabling_degree": 0, "waiting_for_free_token": True, "firable": True,
                                "waiting_for_thread": False}},
        "marking_stamp": 0, "running": False, "running_stamp": 0,
    }}], "the middle net's Use waits for its token, whose net has a firing in flight"
    order = [line["params"]["nested_id"] for line in lines if line.get("method") == "nested"
             and line["params"]["event"]["method"] == "enabled"]
    assert order == [b, c], "the net around first"
    lines = await harness.land()
    assert [event["params"]["transitions"]["Use"]["waiting_for_free_token"] for event in inside(lines, b)] == [False]


def work(x: str) -> str:
    GATE.wait(5)
    return x


def tick(x: str) -> str:
    return x


@petri_net(name="workshop-and-clock")
def workshop_and_clock() -> Net:
    clock = NetOperations.build([
        Place("Ticks", str, ["t"]), Place("Tocks", str),
        Transition("Tick", tick, inputs=[Arcs.take("x", "Ticks")], outputs=[Arcs.output("x", "Tocks")]),
    ], exposed=True)
    return NetOperations.build([
        Place("Jobs", str, ["j"]), Place("Done", str),
        Place("Clocks", Net, [clock], nested=True, autonomous=False),
        Transition("Work", work, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("x", "Done")]),
    ], exposed=True)


async def test_a_change_of_the_threads_in_use_alone_sends_no_net_inside_an_enabled():
    GATE.clear()
    harness = Harness(workshop_and_clock)
    await harness.loaded("workshop-and-clock", threads=1)
    state = result(await harness.send("get_state"))
    clock = state["marking"]["places"]["Clocks"]["tokens"][0]["nets"][0]["nested_id"]

    def tick(degree, waiting):
        # A Tick fires one at a time (auto-concurrency 1): its degree stays 1 as tokens come.
        return {"Tick": {"enabling_degree": degree, "waiting_for_free_token": False, "firable": True,
                         "waiting_for_thread": waiting}}

    lines = await harness.send("fire", {"transition": "Work"}, land=False)
    assert inside(lines, clock) == [], "the clock's net is told nothing: only the threads in use moved"
    [told] = [line["params"] for line in lines if line.get("method") == "enabled"]
    assert told["threads"] == {"limit": 1, "in_use": [[1, 1]]}, "the loaded net tells what is in use"
    assert result(await harness.send("get_state", {"nested_id": clock}))["transitions"]["Tick"][
        "waiting_for_thread"
    ] is True, "the state reads it as it stands"
    lines = await harness.send("inject", {"nested_id": clock, "place": "Ticks", "token": "u"})
    assert [event["params"]["transitions"] for event in inside(lines, clock) if event["method"] == "enabled"] == [
        tick(1, True),
    ], "the next enabled, sent for another cause, carries its waiting as it stands"
    GATE.set()
    lines = await harness.land()
    assert inside(lines, clock) == [], "the thread back, the clock's net is told nothing again"
    lines = await harness.send("inject", {"nested_id": clock, "place": "Ticks", "token": "v"})
    assert [event["params"]["transitions"] for event in inside(lines, clock) if event["method"] == "enabled"] == [
        tick(1, False),
    ]


# --- a net inside a net whose token moved and was then taken -----------------------------------


def dock() -> Net:
    """A ship at ``Quay`` that ``Sail`` moves to ``Sea``, where ``Return`` takes it and waits for its
    launch. The ship has a cabin on a token of its own, which ``Clean`` moves once launched, and a hold."""
    cabin = NetOperations.build([
        Place("Bunk", str, ["Ann"]), Transition("Wake", lambda s: None, inputs=[Arcs.take("s", "Bunk")], inline=True),
    ], exposed=True)
    ship = NetOperations.build([
        Place("Cabin", Net, [cabin], nested=True), Place("Cleaned", Net, nested=True), Place("Bell", str),
        SubnetPlace("Hold", NetOperations.build([Place("Crates", str, ["c"])], exposed=True)),
        Transition(
            "Clean", lambda c, b: PassOn(c), inputs=[Arcs.take("c", "Cabin"), Arcs.take("b", "Bell")],
            outputs=[Arcs.output("c", "Cleaned", passes_on="c")], waits_for_launch=True, inline=True,
        ),
    ], exposed=True)
    return NetOperations.build([
        Place("Quay", Net, [ship], nested=True, autonomous=False), Place("Sea", Net, nested=True, autonomous=False),
        Transition(
            "Sail", hold_ship, inputs=[Arcs.take("ship", "Quay")],
            outputs=[Arcs.output("ship", "Sea", passes_on="ship")], inline=True,
        ),
        Transition(
            "Return", hold_ship, inputs=[Arcs.take("ship", "Sea")],
            outputs=[Arcs.output("ship", "Quay", passes_on="ship")], waits_for_launch=True, inline=True,
        ),
    ], exposed=True)


def hold_ship(ship: Net) -> PassOn[Net]:
    return PassOn(ship)


async def docked() -> tuple[Harness, Net, dict[str, Net]]:
    harness = Harness(petri_net(name="dock")(dock))
    result(await harness.send("load", {"net": "dock", "threads": THREADS}))
    loaded = harness.owner._loaded
    assert loaded is not None
    net = loaded.outer.net
    [ship] = net.place("Quay").tokens
    [cabin] = ship.place("Cabin").tokens
    return harness, net, {"ship": ship, "cabin": cabin, "hold": ship.subnet("Hold")}


def step(place: str, token: str | None = "1") -> dict:
    return {"place": place} if token is None else {"place": place, "token": token, "net": ""}


async def test_a_net_inside_one_whose_token_moved_and_was_taken_tells_where_it_was_taken_from():
    harness, net, nets = await docked()
    ids = {name: str(each.net_id) for name, each in nets.items()}
    result(await harness.send("fire", {"transition": "Sail"}))
    result(await harness.send("fire", {"transition": "Return"}))
    cabin = [step("Sea"), step("Cabin")]
    listed = result(await harness.send("get_place_tokens", {"place": "Cabin", "nested_id": ids["ship"]}))
    assert [each["path"] for token in listed["tokens"] for each in token["nets"]] == [cabin]
    [token] = listed["tokens"]
    alone = result(await harness.send("get_token", {"id": token["id"], "nested_id": ids["cabin"]}))
    assert alone["path"] == cabin
    paths = {"ship": [step("Sea")], "cabin": cabin, "hold": [step("Sea"), step("Hold", None)]}
    for name in ("hold", "cabin", "ship"):
        state = result(await harness.send("get_state", {"nested_id": ids[name]}))
        assert state["path"] == paths[name], name
        assert state.get("waiting", {}).get("path", paths[name]) == paths[name], name
    ship = result(await harness.send("get_state", {"nested_id": ids["ship"]}))
    assert ship["marking"]["places"]["Hold"]["subnet"]["path"] == paths["hold"]
    # The library's own way down is the same one.
    for name, inner in nets.items():
        way = [step(each.place, None if each.token is None else str(each.token)) for each in Waits.path(net, inner)]
        assert way == paths[name], name


async def test_a_held_line_tells_the_path_by_where_the_net_around_is_now():
    """``Clean`` is reserved in the ship at ``Quay``, which then sails: launched at ``Sea``, its lines
    about the cabin it took tell the way through ``Sea``."""
    harness, _net, nets = await docked()
    ship, cabin = nets["ship"], str(nets["cabin"].net_id)
    NestedNets.put(ship, "Bell", ["ding"])
    await NetOperations.fire(ship, "Clean")
    result(await harness.send("fire", {"transition": "Sail"}))
    assert result(await harness.send("get_state", {"nested_id": cabin}))["path"] == [step("Sea"), step("Cabin")]
    lines = await harness.send("launch", {"transition": "Clean", "nested_id": str(ship.net_id)})
    told = [
        line["params"]["path"] for line in lines
        if line.get("method") == "nested" and line["params"]["nested_id"] == cabin
        and line["params"]["event"]["method"] == "held"
    ]
    assert told == [[step("Sea"), step("Cabin")], [step("Sea"), step("Cleaned")]]


async def test_a_net_first_known_while_a_firing_has_its_token_tells_where_it_was_taken_from():
    """A net the program puts in and a firing takes before the runner has looked."""
    harness, net, nets = await docked()
    fresh = NestedNets.duplicate(nets["ship"])
    NestedNets.put(net, "Sea", [fresh])
    await NetOperations.fire(net, "Return")
    hold = fresh.subnet("Hold")
    state = result(await harness.send("get_state", {"nested_id": str(hold.net_id)}))
    token = state["path"][0]["token"]
    assert (state["net"], state["path"]) == ("Hold", [step("Sea", token), step("Hold", None)])


async def test_a_net_gone_with_its_token_keeps_the_last_path_it_was_found_at():
    harness, net, nets = await docked()
    record = harness.owner._net_by_id(nets["cabin"].net_id)
    assert record is not None
    NestedNets.take(net, "Quay")
    assert [each.place for each in harness.owner._path_of(record)] == ["Quay", "Cabin"]
