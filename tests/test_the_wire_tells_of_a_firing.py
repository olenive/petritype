"""What the protocol runner tells of a firing, so that a reader joining at any moment
draws every firing in flight, every token a firing holds and why a transition waits
from one read of the state, working none of it out itself (PROTOCOL.md §5.2, §5.3,
§6.3, §7.1, §7.2, §12.3). Each is the library's reading passed on, and a token a
firing placed is told as it was when it landed, though the same call takes it again.

Every transition function that matters to an order waits on a gate the test opens, so
no assertion depends on timing.
"""

import asyncio
import re
import threading
from datetime import timedelta

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, Key, ManualTime, NestedNets, Net, NetOperations, PassOn, Place, Port, Priorities, SubnetPlace, Transition,
    petri_net,
)
from petritype.runner.owner import Beat
from tests.protocol_nets.workshop import workshop
from tests.test_runner_owner import ISO_NOW, NOW, Harness, methods, result
from firing_helpers import after_its_turn

pytestmark = pytest.mark.asyncio

ISO = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")


class Gate:
    """A transition function that waits on its thread until the test opens the gate."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def wait(self) -> None:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"

    async def is_entered(self) -> None:
        assert await asyncio.to_thread(self.entered.wait, 5), "the transition function never started"


def post(gate: Gate, failing: bool = False):
    """``Sort`` (priority 1) takes a parcel and reads the rates, twice at once;
    ``Stamp`` (priority 0) takes a letter; ``Odd``'s priority function fails."""

    def sort(parcel: int, rate: str) -> int:
        gate.wait()
        return parcel

    def odd_priority(x: int) -> float:
        raise ValueError("no priority today")

    @petri_net(name="post")
    def factory() -> Net:
        return NetOperations.build([
            Place("Parcels", int, [1, 2]), Place("Rates", str, ["r"]), Place("Letters", int, [9]),
            Place("Odd", int, [1] if failing else []), Place("Out", int),
            Transition("Sort", sort, inputs=[Arcs.take("parcel", "Parcels"), Arcs.read("rate", "Rates")],
                       outputs=[Arcs.output("y", "Out")], auto_concurrency=2, priority=1),
            Transition("Stamp", lambda x: x, inputs=[Arcs.take("x", "Letters")], outputs=[Arcs.output("y", "Out")]),
            Transition("Weigh", lambda x: x, inputs=[Arcs.take("x", "Odd")], outputs=[Arcs.output("y", "Out")],
                       priority=Priorities.function(odd_priority)),
        ])

    return factory


async def test_a_reader_that_joins_mid_flight_has_every_firing_every_held_token_and_what_outranks():
    gate = Gate()
    h = Harness(post(gate), real_time=ManualTime(NOW))
    await h.loaded("post")
    before = result(await h.send("get_state"))
    assert before["transitions"]["Sort"]["in_flight"] == [], "a list, empty when none flies"
    assert before["transitions"]["Stamp"]["outranked_by"] == {"transition": "Sort", "priority": 1.0}
    rates = before["marking"]["places"]["Rates"]["tokens"][0]["id"]
    parcels = [token["id"] for token in before["marking"]["places"]["Parcels"]["tokens"]]
    lines = await h.send("step", land=False)
    launches = [line["params"]["launched_at"] for line in lines if line.get("method") == "launched"]
    assert launches == [ISO_NOW, ISO_NOW], "both launched at the reading of the net's clock"
    [enabled] = [line for line in lines if line.get("method") == "enabled"]
    assert enabled["params"]["transitions"]["Stamp"]["outranked_by"] == {
        "transition": "Sort", "priority": 1.0, "firing": 1,
    }, "an enabled entry names what outranks once it changes"
    state = result(await h.send("get_state"))  # one read: all a reader joining now needs
    sort = state["transitions"]["Sort"]
    assert [entry["firing"] for entry in sort["in_flight"]] == [1, 2], "oldest first"
    assert [entry["launched_at"] for entry in sort["in_flight"]] == launches, "the time each launched line told"
    readers = [{"firing": 1, "transition": "Sort"}, {"firing": 2, "transition": "Sort"}]
    for entry, parcel in zip(sort["in_flight"], parcels):
        assert ISO.fullmatch(entry["launched_at"])
        assert entry["tokens"] == [
            {"arc": "parcel", "place": "Parcels", "does": "take", "id": parcel, "label": entry["tokens"][0]["label"]},
            {"arc": "rate", "place": "Rates", "does": "read", "id": rates, "label": "'r'", "held_by": readers},
        ]
    assert [entry["tokens"][0]["label"] for entry in sort["in_flight"]] == ["1", "2"], "a token taken, drawn"
    assert state["marking"]["places"]["Rates"]["tokens"] == [{"id": rates, "label": "'r'", "held_by": readers}]
    assert state["transitions"]["Stamp"]["outranked_by"] == {"transition": "Sort", "priority": 1.0, "firing": 1}
    assert "outranked_by" not in sort
    page = result(await h.send("get_place_tokens", {"place": "Rates"}))
    assert page["tokens"] == [{"id": rates, "label": "'r'", "held_by": readers}]
    token = result(await h.send("get_token", {"id": rates}))
    assert token["held_by"] == readers
    [match] = result(await h.send("query", {"places": ["Rates"]}))["matches"]
    assert match["token"]["held_by"] == readers
    gate.open.set()
    await h.land()
    after = result(await h.send("get_state"))
    assert after["transitions"]["Sort"]["in_flight"] == []
    assert after["marking"]["places"]["Rates"]["tokens"] == [{"id": rates, "label": "'r'"}], "free once landed"
    assert "outranked_by" not in after["transitions"]["Stamp"], "firable"


async def test_a_transition_whose_priority_function_failed_says_so():
    h = Harness(post(Gate(), failing=True))
    await h.loaded("post")
    weigh = result(await h.send("get_state"))["transitions"]["Weigh"]
    assert weigh["priority_failed"] is True and "outranked_by" not in weigh and "priority" not in weigh
    assert "priority_failed" not in result(await h.send("get_state"))["transitions"]["Stamp"]


async def test_an_enabled_line_tells_a_priority_function_that_starts_failing():
    @petri_net(name="moody")
    def moody(mood: str = "fine") -> Net:
        def by_mood(x: int, mood: str) -> float:
            if mood == "bad":
                raise ValueError("a bad mood")
            return 0.0

        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Act", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       priority=Priorities.function(by_mood)),
        ], params={"mood": mood})

    h = Harness(moody)
    await h.loaded("moody")
    lines = await h.send("set_param", {"param": "mood", "value": "bad"})
    [enabled] = [line for line in lines if line.get("method") == "enabled"]
    assert enabled["params"]["transitions"]["Act"] == {
        "enabling_degree": 1, "waiting_for_free_token": False, "firable": False, "waiting_for_thread": False,
        "priority_failed": True,
    }


# --- a net a firing holds ------------------------------------------------------------------


def depot(gate: Gate):
    """``Load`` takes a crate whose net carries a net of its own; ``Inspect`` reads a
    crate on the shelf."""

    def cargo() -> Net:
        return NetOperations.build([Place("Hold", int, [7])])

    def load(x: Net) -> Net:
        gate.wait()
        return x

    def inspect(x: Net) -> int:
        gate.wait()
        return 1

    @petri_net(name="depot")
    def factory() -> Net:
        crate = NetOperations.build([Place("Inside", Net, [cargo()], nested=True)])
        return NetOperations.build([
            Place("Crates", Net, [crate], nested=True), Place("Shelf", Net, [cargo()], nested=True),
            Place("Loaded", Net, nested=True), Place("Seen", int),
            Transition("Load", load, inputs=[Arcs.take("x", "Crates")], outputs=[Arcs.output("y", "Loaded")]),
            Transition("Inspect", inspect, inputs=[Arcs.read("x", "Shelf")], outputs=[Arcs.output("y", "Seen")]),
        ])

    return factory


async def test_a_read_into_a_net_a_firing_holds_is_answered_at_once_and_says_who_holds_it():
    gate = Gate()
    h = Harness(depot(gate))
    await h.loaded("depot")
    places = result(await h.send("get_state"))["marking"]["places"]
    [crate] = places["Crates"]["tokens"]
    [crate_net] = crate["nets"]
    inside = result(await h.send("get_state", {"nested_id": crate_net["nested_id"]}))
    [deep] = inside["marking"]["places"]["Inside"]["tokens"][0]["nets"]
    [shelf] = places["Shelf"]["tokens"]
    [shelf_net] = shelf["nets"]
    assert "held_by" not in inside, "absent when nothing holds it"
    await h.send("step", land=False)
    await gate.is_entered()
    held = await h.send("get_state", {"nested_id": crate_net["nested_id"]})
    assert methods(held) == ["result"], "answered at once, the firing in flight"
    assert result(held)["held_by"] == [{"firing": 1, "transition": "Load"}]
    assert result(held)["marking"]["places"]["Inside"]["count"] == 1, "as it stood at the launch"
    deeper = result(await h.send("get_state", {"nested_id": deep["nested_id"]}))
    assert "held_by" not in deeper, "a net deeper inside names no holder: it is held as the net around it is"
    [refused] = await h.send("launch", {"nested_id": deep["nested_id"], "transition": "Stow"})
    assert refused["error"]["code"] == "held_by_firing", "and is refused as before"
    [refused] = await h.send("get_state", {"path": crate_net["path"]})
    assert refused["error"]["code"] == "unknown_net", "a path through a token taken names no net"
    [refused] = await h.send("get_place_tokens", {"path": crate_net["path"], "place": "Inside"})
    assert refused["error"]["code"] == "unknown_net"
    read = result(await h.send("get_state", {"path": shelf_net["path"]}))
    assert read["held_by"] == [{"firing": 2, "transition": "Inspect"}], "a path through a token read resolves"
    [unknown] = await h.send("get_state", {"nested_id": "999"})
    assert unknown["error"]["code"] == "unknown_net", "at once, whatever is in flight"
    gate.open.set()
    await h.land()
    landed = result(await h.send("get_state", {"nested_id": crate_net["nested_id"]}))
    assert "held_by" not in landed


async def test_a_held_net_takes_a_filter_by_its_nested_id_and_a_path_through_a_token_taken_names_no_net():
    gate = Gate()
    h = Harness(depot(gate))
    await h.loaded("depot")
    [crate] = result(await h.send("get_state"))["marking"]["places"]["Crates"]["tokens"]
    [crate_net] = crate["nets"]
    await h.send("step", land=False)
    await gate.is_entered()
    held = {"nested_id": crate_net["nested_id"]}
    assert "result" in (await h.send("set_filter", {**held, "places": ["Inside"]}))[0], "only the view changes"
    filtered = result(await h.send("get_state", held))
    assert filtered["held_by"] == [{"firing": 1, "transition": "Load"}]
    assert filtered["marking"]["places"]["Inside"]["matching"] == 1, "projected as any net is"
    assert filtered["path"] == crate_net["path"], "where the token was taken from"
    through = {"path": crate_net["path"]}
    for method, params in [
        ("get_state", {}), ("get_place_tokens", {"place": "Inside"}), ("get_token", {"id": "1"}),
        ("query", {}), ("distinct", {"key": "k"}), ("get_log", {}), ("set_filter", {}),
        ("inject", {"place": "Inside", "token": 1}),
    ]:
        [refused] = await h.send(method, {**through, **params})
        assert refused["error"]["code"] == "unknown_net", method
    gate.open.set()
    await h.land()
    landed = result(await h.send("get_state", held))
    assert landed["path"][0]["place"] == "Loaded", "its path resolves again once the token is in a place"
    assert result(await h.send("get_state", {"path": landed["path"]}))["nested_id"] == crate_net["nested_id"]


def open_depot(gate: Gate, exposed: bool = True):
    """``Load`` takes a crate whose net carries a net of its own; ``Inspect`` reads a
    crate on the shelf, and runs out of time when given ``limit``. Every net is
    exposed unless told not to be, so that an inject reaches a held net."""

    def cargo() -> Net:
        return NetOperations.build([Place("Hold", int, [7])], exposed=exposed)

    def load(x: Net) -> Net:
        gate.wait()
        return x

    def inspect(x: Net) -> int:
        gate.wait()
        return 1

    def factory(limit: float = 0.0) -> Net:
        crate = NetOperations.build([Place("Inside", Net, [cargo()], nested=True), Place("Note", int)], exposed=exposed)
        return NetOperations.build([
            Place("Crates", Net, [crate], nested=True), Place("Shelf", Net, [cargo()], nested=True),
            Place("Loaded", Net, nested=True), Place("Seen", int),
            Transition("Load", load, inputs=[Arcs.take("x", "Crates")], outputs=[Arcs.output("y", "Loaded")]),
            Transition("Inspect", inspect, inputs=[Arcs.read("x", "Shelf")], outputs=[Arcs.output("y", "Seen")],
                       **({"real_time_limit": limit} if limit else {})),
        ], exposed=exposed)

    return petri_net(name="open_depot")(factory)


async def nets_of(h: Harness) -> dict:
    """The nested ids of the crate's net, of the net inside it and of the shelf's net."""
    places = result(await h.send("get_state"))["marking"]["places"]
    [crate] = places["Crates"]["tokens"][0]["nets"]
    inside = result(await h.send("get_state", {"nested_id": crate["nested_id"]}))
    [deep] = inside["marking"]["places"]["Inside"]["tokens"][0]["nets"]
    [shelf] = places["Shelf"]["tokens"][0]["nets"]
    return {"crate": crate["nested_id"], "deep": deep["nested_id"], "shelf": shelf["nested_id"]}


HELD_WHY_END = "Make the change once that firing has landed."


async def test_an_inject_into_a_net_a_firing_holds_is_refused_held_by_firing_naming_the_firing():
    gate = Gate()
    h = Harness(open_depot(gate))
    await h.loaded("open_depot")
    nets = await nets_of(h)
    await h.send("step", land=False)
    await gate.is_entered()
    cases = [
        ("crate", "Note", "firing 1 of transition 'Load' of net 'open_depot' has the token that carries the net"),
        ("deep", "Hold", "firing 1 of transition 'Load' of net 'open_depot' has the token that carries a net it is "
                         "inside"),
        ("shelf", "Hold", "firing 2 of transition 'Inspect' of net 'open_depot' reads the token that carries the net"),
    ]
    for net, place, who in cases:
        before = result(await h.send("get_state", {"nested_id": nets[net]}))
        [refused] = await h.send("inject", {"nested_id": nets[net], "place": place, "token": 8})
        assert refused["error"]["code"] == "held_by_firing", net
        message = refused["error"]["message"]
        assert message.startswith(
            f"an inject at place '{place}' on the net with nested_id {nets[net]} is refused: {who}, until it lands, "
        ), message
        assert message.endswith(HELD_WHY_END)
        after = result(await h.send("get_state", {"nested_id": nets[net]}))
        assert (after["marking"], after["marking_stamp"]) == (before["marking"], before["marking_stamp"]), (
            "nothing changes"
        )
    shelf = result(await h.send("get_state", {"nested_id": nets["shelf"]}))["path"]
    [by_path] = await h.send("inject", {"path": shelf, "place": "Hold", "token": 8})
    assert by_path["error"]["code"] == "held_by_firing", "a path through a token read reaches the net"
    [unknown] = await h.send("inject", {"nested_id": nets["shelf"], "place": "Nowhere", "token": 8})
    assert unknown["error"]["code"] == "unknown_place", "the runner's own checks come first"
    [undecoded] = await h.send("inject", {"nested_id": nets["shelf"], "place": "Hold", "token": "eight"})
    assert undecoded["error"]["code"] == "invalid_token"
    gate.open.set()
    await h.land()
    [added, *_rest] = await h.send("inject", {"nested_id": nets["crate"], "place": "Note", "token": 8})
    assert added["method"] == "nested", "once the firing has landed"


async def test_an_inject_into_a_net_an_abandoned_function_holds_waits_for_its_return():
    gate = Gate()
    h = Harness(open_depot(gate), real_time=ManualTime(NOW))
    await h.loaded("open_depot", {"limit": 0.02})
    nets = await nets_of(h)
    await h.send("fire", {"transition": "Inspect", "wait": True}, land=False)
    await gate.is_entered()
    h.real_time.move_on(timedelta(seconds=1))
    lines = await h.land()
    [failed] = [line for line in lines if line.get("method") == "failed"]
    assert failed["params"]["kind"] == "timed_out" and failed["params"]["abandoned"] is True
    [refused] = await h.send("inject", {"nested_id": nets["shelf"], "place": "Hold", "token": 8})
    assert refused["error"]["code"] == "held_by_firing"
    message = refused["error"]["message"]
    assert (
        "the function of firing 1 of transition 'Inspect' of net 'open_depot', abandoned when its firing ran out of time, "
        "was handed the token that carries the net, until it returns"
    ) in message
    assert message.endswith("Make the change once the function has returned.")
    gate.open.set()
    await h.returned()
    [added, *_rest] = await h.send("inject", {"nested_id": nets["shelf"], "place": "Hold", "token": 8})
    assert added["method"] == "nested", "once it has returned"


async def test_an_inject_into_a_held_net_inside_an_encapsulated_net_is_refused_encapsulated_net_first():
    gate = Gate()
    h = Harness(open_depot(gate, exposed=False))
    await h.loaded("open_depot")
    nets = await nets_of(h)
    await h.send("step", land=False)
    await gate.is_entered()
    for net, place in [("crate", "Note"), ("shelf", "Hold")]:
        [refused] = await h.send("inject", {"nested_id": nets[net], "place": place, "token": 8})
        assert refused["error"]["code"] == "encapsulated_net", net
    gate.open.set()
    await h.land()


# --- a token at a port ---------------------------------------------------------------------


def lobby(inner: Gate, outer: Gate):
    """``Peek``, of the subnet ``Level``, and ``Look``, of the net around it, each read
    the key at the port ``Lobby``."""

    def peek(x: str) -> int:
        inner.wait()
        return 1

    def look(x: str) -> int:
        outer.wait()
        return 2

    @petri_net(name="lobby")
    def factory() -> Net:
        level = NetOperations.build([
            Place("Lobby", str, ["key"], port=True), Place("Seen", int),
            Transition("Peek", peek, inputs=[Arcs.read("x", "Lobby")], outputs=[Arcs.output("y", "Seen")]),
        ])
        return after_its_turn(NetOperations.build([
            SubnetPlace("Level", level), Place("Out", int),
            Transition("Look", look, inputs=[Arcs.read("x", Port("Level", "Lobby"))],
                       outputs=[Arcs.output("y", "Out")]),
        ]))

    return factory


async def test_a_port_token_names_the_firings_of_both_nets_that_hold_it_wherever_it_is_listed():
    inner, outer = Gate(), Gate()
    source = ManualTime(NOW)
    h = Harness(lobby(inner, outer), real_time=source)
    await h.loaded("lobby")
    level = result(await h.send("get_state"))["marking"]["places"]["Level"]["subnet"]["nested_id"]
    await h.send("fire", land=False)  # the subnet's turn
    await inner.is_entered()
    source.move_on(timedelta(milliseconds=1))  # launched a millisecond later on the net's clock
    await h.send("fire", {"transition": "Look"}, land=False)
    await outer.is_entered()
    both = [{"firing": 1, "transition": "Peek", "nested_id": level}, {"firing": 1, "transition": "Look"}]
    around = result(await h.send("get_state"))
    [key] = around["marking"]["places"]["Level"]["ports"]["Lobby"]["tokens"]
    assert key["held_by"] == both, "oldest first, a firing of a net inside named with its net"
    assert around["transitions"]["Look"]["in_flight"][0]["tokens"][0]["held_by"] == both, "in a firing's entry"
    inside = result(await h.send("get_state", {"nested_id": level}))
    assert inside["marking"]["places"]["Lobby"]["tokens"][0]["held_by"] == both, "whichever net lists it"
    assert inside["transitions"]["Peek"]["in_flight"][0]["tokens"][0]["held_by"] == both
    assert result(await h.send("get_token", {"nested_id": level, "id": key["id"]}))["held_by"] == both
    page = result(await h.send("get_place_tokens", {"place": "Level", "port": "Lobby"}))
    assert page["tokens"][0]["held_by"] == both
    inner.open.set()
    outer.open.set()
    await h.land()
    after = result(await h.send("get_state", {"nested_id": level}))
    assert "held_by" not in after["marking"]["places"]["Lobby"]["tokens"][0], "free once both landed"


# --- the connection's filter ---------------------------------------------------------------


async def test_a_token_the_connections_filter_hides_is_hidden_in_a_firings_entry_too():
    gate = Gate()
    h = Harness(post(gate))
    await h.loaded("post")
    await h.send("step", land=False)
    await gate.is_entered()
    await h.send("set_filter", {"places": ["Parcels"]})
    sort = result(await h.send("get_state"))["transitions"]["Sort"]
    assert [[token["arc"] for token in entry["tokens"]] for entry in sort["in_flight"]] == [["parcel"], ["parcel"]], (
        "the rate, in a place the filter does not cover, is not told"
    )
    gate.open.set()
    await h.land()


async def test_every_token_put_back_that_the_filter_shows_is_told_after_another_firing_landed():
    """Two firings in flight under the connection's filter: the first lands, then the
    second fails, and its ``failed`` tells every token it put back that the filter
    shows, and none it hides."""
    gates = {1: Gate(), 2: Gate()}

    def sort(parcel: int, stamp: int) -> int:
        gates[parcel].wait()
        if parcel == 2:
            raise ValueError("torn")
        return parcel

    @petri_net(name="sorting")
    def factory() -> Net:
        return NetOperations.build([
            Place("Parcels", int, [1, 2]), Place("Stamps", int, [5, 6]), Place("Out", int),
            Transition("Sort", sort, inputs=[Arcs.take("parcel", "Parcels"), Arcs.take("stamp", "Stamps")],
                       outputs=[Arcs.output("y", "Out")], auto_concurrency=2),
        ])

    h = Harness(factory)
    await h.loaded("sorting")
    await h.send("set_filter", {"places": ["Parcels"]})
    [first, second] = result(await h.send("get_state"))["marking"]["places"]["Parcels"]["tokens"]
    lines = await h.send("step", land=False)
    assert [line["params"]["firing"] for line in lines if line.get("method") == "launched"] == [1, 2]
    gates[1].open.set()
    landed = await h.land(again=False)
    assert [line["params"]["firing"] for line in landed if line.get("method") == "landed"] == [1]
    gates[2].open.set()
    [failed] = [line for line in await h.land() if line.get("method") == "failed"]
    assert failed["params"]["firing"] == 2
    assert failed["params"]["put_back"] == [{"arc": "parcel", "place": "Parcels", "id": second["id"]}], (
        "the parcel is told back, and the stamp, in a place the filter does not cover, is not"
    )
    tokens = result(await h.send("get_state"))["marking"]["places"]["Parcels"]["tokens"]
    assert [token["id"] for token in tokens] == [second["id"]] and first["id"] != second["id"]


async def test_a_nested_firings_holder_is_named_with_its_net():
    """A firing of a net inside holds a net its token carries: the holder names the
    net it is a firing of by its nested id."""
    gate = Gate()

    def lift(x: Net) -> Net:
        gate.wait()
        return x

    @petri_net(name="lift")
    def factory() -> Net:
        cabin = NetOperations.build([
            Place("Floor", Net, [NetOperations.build([Place("Bag", int, [1])])], nested=True),
            Place("Up", Net, nested=True),
            Transition("Lift", lift, inputs=[Arcs.take("x", "Floor")], outputs=[Arcs.output("y", "Up")]),
        ])
        return NetOperations.build([Place("Shaft", Net, [cabin], nested=True)])

    h = Harness(factory)
    await h.loaded("lift")
    [cabin] = result(await h.send("get_state"))["marking"]["places"]["Shaft"]["tokens"][0]["nets"]
    [bag] = result(await h.send("get_state", {"nested_id": cabin["nested_id"]}))["marking"]["places"]["Floor"][
        "tokens"][0]["nets"]
    await h.send("fire", land=False)
    await gate.is_entered()
    held = result(await h.send("get_state", {"nested_id": bag["nested_id"]}))
    assert held["held_by"] == [{"firing": 1, "transition": "Lift", "nested_id": cabin["nested_id"]}]
    gate.open.set()
    await h.land()


# --- an abandoned function -----------------------------------------------------------------


def lane(gate: Gate, name: str = "lane", transition: str = "Slow"):
    """``Slow`` takes from ``In`` and reads ``Ref``, and waits on ``gate``."""

    def slow(x: int, ref: int) -> int:
        gate.wait()
        return x

    @petri_net(name=name)
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, [1], port=True), Place("Ref", int, [5]), Place("Out", int),
            Transition(transition, slow, inputs=[Arcs.take("x", "In"), Arcs.read("ref", "Ref")],
                       outputs=[Arcs.output("y", "Out")]),
        ])

    return factory


async def test_an_abandoned_function_is_told_and_listed_with_why_and_since_when_and_holds_its_tokens():
    gate = Gate()
    source = ManualTime(NOW)
    h = Harness(lane(gate), real_time=source)
    await h.loaded("lane")
    await h.send("fire", land=False)
    await gate.is_entered()
    source.move_on(timedelta(seconds=5))
    flying = result(await h.send("get_state"))["transitions"]["Slow"]["in_flight"]
    assert flying[0]["launched_at"] == ISO_NOW, "the instant of its launch, not of the reading"
    lines = await h.send("reset", land=False)
    [failed] = [line for line in lines if line.get("method") == "failed"]
    assert failed["params"]["kind"] == "cancelled" and failed["params"]["abandoned"] is True
    await h.land()
    state = result(await h.send("get_state"))
    assert state["abandoned"] == [{
        "firing": 1, "transition": "Slow", "kind": "cancelled", "launched_at": flying[0]["launched_at"],
        "generation": 1,
    }]
    gate.open.set()
    assert methods(await h.returned())[0] == "function_returned"
    assert result(await h.send("get_state"))["abandoned"] == []


async def test_a_put_back_and_a_read_token_carry_the_abandoned_functions_id_until_it_returns():
    gate = Gate()

    @petri_net(name="limited")
    def factory() -> Net:
        def slow(x: int, ref: int) -> int:
            gate.wait()
            return x

        return NetOperations.build([
            Place("In", int, [1]), Place("Ref", int, [5]), Place("Out", int),
            Transition("Slow", slow, inputs=[Arcs.take("x", "In"), Arcs.read("ref", "Ref")],
                       outputs=[Arcs.output("y", "Out")], real_time_limit=0.02),
        ])

    h = Harness(factory, real_time=ManualTime(NOW))
    await h.loaded("limited")
    await h.send("fire", {"wait": True}, land=False)
    assert await asyncio.to_thread(gate.entered.wait, 5), "the transition function began"
    h.real_time.move_on(timedelta(seconds=1))
    lines = await h.land()
    [failed] = [line for line in lines if line.get("method") == "failed"]
    assert failed["params"]["kind"] == "timed_out" and failed["params"]["abandoned"] is True
    places = result(await h.send("get_state"))["marking"]["places"]
    assert places["In"]["tokens"][0]["held_by"] == [{"firing": 1, "transition": "Slow"}], "put back and kept"
    assert places["Ref"]["tokens"][0]["held_by"] == [{"firing": 1, "transition": "Slow"}]
    [entry] = result(await h.send("get_state"))["abandoned"]
    assert entry["kind"] == "timed_out" and ISO.fullmatch(entry["launched_at"])
    gate.open.set()
    lines = await h.returned()
    assert methods(lines)[0] == "function_returned"
    places = result(await h.send("get_state"))["marking"]["places"]
    assert "held_by" not in places["In"]["tokens"][0] and "held_by" not in places["Ref"]["tokens"][0]


async def test_a_function_still_running_after_a_load_of_a_different_net_is_listed_and_told_by_its_old_name():
    gate = Gate()
    other = Gate()
    h = Harness(lane(gate), lane(other, name="other", transition="Different"))
    await h.loaded("lane")
    await h.send("fire", land=False)
    await gate.is_entered()
    await h.send("load", {"net": "other", "threads": 4}, land=False)
    await h.land()
    state = result(await h.send("get_state"))
    assert [(entry["firing"], entry["transition"], entry["generation"]) for entry in state["abandoned"]] == [
        (1, "Slow", 1),
    ], "under the old transition's name, which the new net lacks"
    [refused] = await h.send("fire")
    assert refused["error"]["code"] == "function_still_running"
    gate.open.set()
    returned = (await h.returned())[0]
    assert (returned["method"], returned["params"]["firing"], returned["params"]["transition"],
            returned["params"]["generation"]) == ("function_returned", 1, "Slow", 1)


async def test_a_function_of_a_net_inside_the_old_tree_is_not_listed_after_a_reset_and_holds_the_net():
    gate = Gate()

    def board(x: int) -> int:
        gate.wait()
        return x

    @petri_net(name="bus")
    def factory() -> Net:
        cabin = NetOperations.build([
            Place("Door", int, [1]), Place("Seats", int),
            Transition("Board", board, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", "Seats")]),
        ])
        return NetOperations.build([Place("Depot", Net, [cabin], nested=True)])

    h = Harness(factory)
    await h.loaded("bus")
    lines = await h.send("fire", land=False)
    assert [line["params"]["event"]["method"] for line in lines if line.get("method") == "nested"][:1] == ["launched"]
    await gate.is_entered()
    await h.send("reset", land=False)
    await h.land()
    assert result(await h.send("get_state"))["abandoned"] == [], "not the new outer net's"
    beat = h.owner.beat
    assert beat is not None and (beat.in_flight, beat.abandoned) == (0, 1), "the heartbeat counts it, listed or not"
    [refused] = await h.send("fire")
    assert refused["error"]["code"] == "function_still_running", "it holds the net built next"
    gate.open.set()
    lines = await h.returned()
    assert "function_returned" not in methods(lines), "told by no net, being of none that lives"
    assert h.owner.beat == Beat(0, 0)
    assert result(await h.send("fire", {"wait": True}))["firings"][0]["status"] == "landed"


# --- a transition function's write into a net its token carries ----------------------------


async def test_a_transition_function_s_write_into_a_net_its_token_carries_is_told_with_its_firing():
    def unload(x: Net) -> Net:
        NestedNets.take(x, "Hold", 1)
        NestedNets.put(x, "Hold", [8])
        return x

    @petri_net(name="unloading")
    def factory() -> Net:
        return NetOperations.build([
            Place("Crates", Net, [NetOperations.build([Place("Hold", int, [7], port=True)])], nested=True),
            Place("Done", Net, nested=True),
            Transition("Unload", unload, inputs=[Arcs.take("x", "Crates", reaches=(
                Arcs.reach("Hold", at_most="any", removes_at_most="any"),
            ))],
                       outputs=[Arcs.output("y", "Done")]),
        ])

    h = Harness(factory)
    await h.loaded("unloading")
    lines = await h.send("fire", {"wait": True})
    writes = [line["params"]["event"] for line in lines if line.get("method") == "nested"
              and line["params"]["event"]["method"] in ("added", "removed")]
    assert [(event["method"], event["params"]["firing"]) for event in writes] == [("removed", 1), ("added", 1)]
    landed = methods(lines).index("landed")
    inner = [(index < landed, line["params"]["event"]["method"]) for index, line in enumerate(lines)
             if line.get("method") == "nested"]
    assert inner == [(True, "held"), (True, "removed"), (True, "added"), (False, "held")], (
        "the writes before its landing, between the crate's net taken and let go"
    )
    assert lines[landed + 1]["method"] == "nested", "let go right after the landing"
    h2 = Harness(lane(Gate()))
    await h2.loaded("lane")
    [added, *_rest] = await h2.send("inject", {"place": "In", "token": 3})
    assert added["method"] == "added" and "firing" not in added["params"], "an inject names no firing"


# --- a token placed and taken again within one call ------------------------------------------


async def test_landed_tells_the_label_of_a_token_the_same_call_takes_again():
    """The workshop's ``Polish`` lands a pot on the shelf at its second try, and the step
    that lands it reserves ``Pack`` on that pot, so the pot is on no shelf by the time
    the step's lines are written: its ``landed`` tells it with the label its ``added`` told."""
    h = Harness(workshop)
    await h.send("load", {"net": "workshop", "clock": {"kind": "simulated", "start": "2026-12-14T08:00:00.000Z"}})
    [added, *_rest] = await h.send("inject", {"place": "Rough", "token": "Bowl"})
    assert added["params"]["label"] == "'Bowl'"
    await h.send("fire", {"transition": "Polish"})
    await h.send("advance")
    lines = await h.send("step")
    assert methods(lines) == ["try_launched", "landed", "reserved", "result"]
    assert lines[1]["params"]["produced"] == [
        {"arc": "pot", "place": "Shelf", "id": added["params"]["id"], "label": "'Bowl'"},
    ]
    assert lines[2]["params"]["tokens"][0]["id"] == added["params"]["id"], "Pack took the pot in the same step"


class Pot(BaseModel):
    name: str
    fill: str = "#0000ff"


def glazing(waits: bool = True):
    """``Rough`` to ``Shelf`` by ``Polish``, inline, of 2 tries, failing the first coat of
    every pot, and on to ``Crate`` by ``Pack``, inline and waiting for its launch, as the
    workshop's are, or, without ``waits``, launched as it is chosen; a pot is filled blue,
    and ``Shelf`` keys it by its name."""
    coated: set[str] = set()

    def polish(pot: Pot) -> PassOn[Pot]:
        if pot.name not in coated:
            coated.add(pot.name)
            raise ValueError(f"{pot.name} needs another coat")
        return PassOn(pot)

    @petri_net(name="glazing")
    def factory() -> Net:
        return NetOperations.build([
            Place("Rough", Pot), Place("Shelf", Pot, keys={"name": Key(lambda pot: pot.name, str)}), Place("Crate", Pot),
            Transition("Pack", lambda pot: PassOn(pot), inputs=[Arcs.take("pot", "Shelf")],
                       outputs=[Arcs.output("pot", "Crate", passes_on="pot")], inline=True, waits_for_launch=waits),
            Transition("Polish", polish, inputs=[Arcs.take("pot", "Rough")],
                       outputs=[Arcs.output("pot", "Shelf", passes_on="pot")], inline=True, tries=2),
        ], exposed=True)

    return factory


async def test_landed_tells_the_fill_and_keys_of_a_token_the_same_call_takes_again():
    """As the workshop's pot, a pot whose place keys it and which has a fill: its
    ``landed`` tells both as they were when it landed, though ``Pack`` took it in the
    same step."""
    h = Harness(glazing())
    await h.send("load", {"net": "glazing", "clock": {"kind": "simulated", "start": "2026-12-14T08:00:00.000Z"}})
    [added, *_rest] = await h.send("inject", {"place": "Rough", "token": {"name": "Bowl"}})
    await h.send("fire", {"transition": "Polish"})
    await h.send("advance")
    lines = await h.send("step")
    assert methods(lines) == ["try_launched", "landed", "reserved", "result"]
    [produced] = lines[1]["params"]["produced"]
    assert (produced["id"], produced["fill"], produced["keys"]) == (added["params"]["id"], "#0000ff", {"name": "Bowl"})
    assert produced["label"] == added["params"]["label"]


class Slipped(Exception):
    """The first load slips."""


def loading():
    """``Crates`` holds a crate, a net whose port ``Hold`` holds numbers. ``Load`` takes the
    crate, inline, of 2 tries, its first slipping, puts 8 into its hold through its reach
    and passes it on to ``Dock``; ``Ship`` takes it from there, waiting for its launch."""
    slipped: list[bool] = []

    def load(crate: Net) -> PassOn[Net]:
        if not slipped:
            slipped.append(True)
            raise Slipped("the first load slips")
        NestedNets.put(crate, "Hold", [8])
        return PassOn(crate)

    @petri_net(name="loading")
    def factory() -> Net:
        return NetOperations.build([
            Place("Crates", Net, [NetOperations.build([Place("Hold", int, port=True)])], nested=True),
            Place("Dock", Net, nested=True),
            Transition("Load", load, inputs=[Arcs.take("crate", "Crates", reaches=("Hold",))],
                       outputs=[Arcs.output("crate", "Dock", passes_on="crate")], inline=True, tries=2),
            Transition("Ship", lambda crate: None, inputs=[Arcs.take("crate", "Dock")], outputs=[],
                       waits_for_launch=True),
        ], exposed=True)

    return factory


async def test_a_write_into_a_carried_net_tells_its_label_though_the_same_call_takes_the_carrier():
    """A transition function's write into the net its token carries is told with the label
    of the token it put, and its ``landed`` with the label the carrier had as it landed,
    though the step that lands ``Load`` reserves ``Ship`` on the crate at once, which holds
    the crate and its net from then on."""
    h = Harness(loading())
    await h.send("load", {"net": "loading", "clock": {"kind": "simulated", "start": "2026-12-14T08:00:00.000Z"}})
    await h.send("fire", {"transition": "Load"})
    await h.send("advance")
    lines = await h.send("step")
    added = [line["params"]["event"]["params"] for line in lines
             if line.get("method") == "nested" and line["params"]["event"]["method"] == "added"]
    assert [(each["place"], each["label"]) for each in added] == [("Hold", "8")]
    assert [method for method in methods(lines) if method != "nested"] == [
        "try_launched", "landed", "reserved", "result",
    ]
    [landed] = [line for line in lines if line.get("method") == "landed"]
    assert "Hold" in landed["params"]["produced"][0]["label"], "the crate as it landed"


async def test_a_filter_judges_a_token_the_same_call_takes_again_as_it_was_at_its_event():
    """The connection's filter judges a token as it was at its event, not as the net
    stands when the line is written: the pot ``Polish`` lands on the shelf, which the same
    step takes again, reserved by ``Pack`` or launched and landed by it, is in the
    ``landed`` and in ``Pack``'s first line under a filter that keeps every pot, and in
    neither under one that keeps no bowl."""
    keep_all = {"places": ["Rough", "Shelf", "Crate"]}
    keep_jugs = {"filter": {"function": "equal", "key": "name", "value": "Jug"}, "places": ["Shelf"]}
    for waits, taking in ((True, "reserved"), (False, "launched")):
        for filter_, shown in ((keep_all, True), (keep_jugs, False)):
            h = Harness(glazing(waits))
            await h.send("load", {"net": "glazing", "clock": {"kind": "simulated", "start": "2026-12-14T08:00:00.000Z"}})
            assert "result" in (await h.send("set_filter", filter_))[-1]
            bowl = result(await h.send("inject", {"place": "Rough", "token": {"name": "Bowl"}}))["id"]
            await h.send("fire", {"transition": "Polish"})
            await h.send("advance")
            lines = await h.send("step")
            [polished] = [line["params"] for line in lines
                          if line.get("method") == "landed" and line["params"]["transition"] == "Polish"]
            [took] = [line["params"] for line in lines
                      if line.get("method") == taking and line["params"]["transition"] == "Pack"]
            expected = [bowl] if shown else []
            assert ([token["id"] for token in polished["produced"]], [token["id"] for token in took["tokens"]]) == (
                expected, expected,
            ), (waits, filter_, lines)


def crate_id(state: dict) -> str:
    """The nested id of the net the crate in ``Crates`` carries."""
    return state["marking"]["places"]["Crates"]["tokens"][0]["nets"][0]["nested_id"]


async def test_a_filter_judges_a_write_into_a_carried_net_as_it_was_though_the_same_call_takes_the_carrier():
    """A filter on the crate's own net judges what a transition function wrote into it as
    it was at the write: the 8 ``Load`` puts into the hold is told ``added``, not hidden,
    though the step that lands ``Load`` reserves ``Ship`` on the crate, which holds the
    crate and its net from then on."""
    h = Harness(loading())
    await h.send("load", {"net": "loading", "clock": {"kind": "simulated", "start": "2026-12-14T08:00:00.000Z"}})
    crate = crate_id(result(await h.send("get_state")))
    assert "result" in (await h.send("set_filter", {"places": ["Hold"], "nested_id": crate}))[-1]
    await h.send("fire", {"transition": "Load"})
    await h.send("advance")
    lines = await h.send("step")
    inside = [(line["params"]["event"]["method"], line["params"]["event"]["params"].get("label")) for line in lines
              if line.get("method") == "nested" and line["params"]["nested_id"] == crate
              and line["params"]["event"]["method"] != "held"]
    assert inside == [("added", "8")], lines


async def test_a_net_let_go_by_a_landing_is_told_unheld_though_the_same_call_takes_its_carrier():
    """A landing that passes a carrier on lets go of the net it carries, and says so where
    the carrier then stood, ``held_by`` empty, before the ``reserved`` of ``Ship``, which
    the same step makes on the carrier: in the order the Rust runner tells it too."""
    h = Harness(loading())
    await h.send("load", {"net": "loading", "clock": {"kind": "simulated", "start": "2026-12-14T08:00:00.000Z"}})
    crate = crate_id(result(await h.send("get_state")))
    await h.send("fire", {"transition": "Load"})
    await h.send("advance")
    lines = await h.send("step")

    def told(line: dict) -> tuple:
        if line.get("method") != "nested":
            return (line.get("method", "result"), None, None)
        assert line["params"]["nested_id"] == crate
        event = line["params"]["event"]
        return (f"nested {event['method']}", line["params"]["path"][0]["place"], event["params"].get("held_by"))

    assert [told(line) for line in lines] == [
        ("try_launched", None, None),
        ("nested held", "Crates", [{"firing": 1, "transition": "Load"}]),
        ("nested added", "Dock", None),
        ("landed", None, None),
        ("nested held", "Dock", []),
        ("reserved", None, None),
        ("nested held", "Dock", [{"firing": 2, "transition": "Ship", "reserved": True}]),
        ("result", None, None),
    ], lines
