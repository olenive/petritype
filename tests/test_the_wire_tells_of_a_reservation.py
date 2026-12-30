"""The wire of a firing reserved, then launched on request (PROTOCOL.md §5.1, §5.2,
§6.3, §6.6, §7.1, §7.2, §12.3).

A transition that waits for its launch says so in the topology
(``waits_for_launch``, on every transition). A firing chosen for it is told
``reserved``, listed in its transition's state under ``reserved``, directly before
``in_flight``, and counted in the fourth count, ``reserved``, first of the four. The
request ``launch`` launches it, by its transition or its id, with a value, answered as
a named ``fire`` is; its ``launched`` carries no tokens and the value when there is
one, a whole number without a fraction. Addressed to a net inside by ``path`` or
``nested_id``, it launches there and is answered as a firing there is (§12.3). A
``fire`` or ``step`` lists what it reserved under ``reserved``; a ``press`` of a
``launch`` control launches; the heartbeat counts the reserved; and a started net left
with only reservations stops ``waiting`` for a launch.
"""

import json
import threading

import pytest

from petritype import (
    Arcs, ControlSpec, FiringInfo, Launch, Net, NetOperations, PassOn, Place, SubnetPlace, Transition, petri_net,
)
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from tests.test_runner_owner import Harness, methods, result
from firing_helpers import after_its_turn

pytestmark = pytest.mark.asyncio


def approve(order: str, rate: str, firing: FiringInfo) -> str:
    return f"{order}:{firing.launch_value!r}"


def ship(crate: int) -> int:
    return crate


def build_desk(orders=("a", "b"), **settings):
    """``Approve`` waits for its launch: it takes an order and reads the rate. ``Ship``
    beside it launches as it is chosen. Both transition functions run inline."""
    return NetOperations.build([
        Place("Orders", str, list(orders), port=True),
        Place("Rates", str, ["r"]),
        Transition("Approve", approve, inputs=[Arcs.take("order", "Orders"), Arcs.read("rate", "Rates")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True, inline=True,
                   auto_concurrency=2, **settings),
        Place("Approved", str),
        Place("Crates", int, [1]),
        Transition("Ship", ship, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Shipped")],
                   inline=True),
        Place("Shipped", int),
    ])


@petri_net(name="desk", controls={
    "go": ControlSpec.launch("Approve", "Go"),
    "rush": ControlSpec.launch("Approve", "Rush", kind="slider", config={"start": 0, "stop": 5}),
    "pick": ControlSpec.fire("Approve", "Pick"),
    "raw": ControlSpec("Approve", "button", "Raw", lambda value: Launch("Approve", value), action="launch"),
})
def desk():
    return build_desk()


@petri_net(name="lone")
def lone():
    return build_desk(orders=("a",))


async def loaded(net="desk", threads=4):
    h = Harness(desk, lone, queue, hall)
    await h.loaded(net, threads=threads)
    return h


def told(lines, method):
    return [line["params"] for line in lines if line.get("method") == method]


async def test_the_topology_says_which_transitions_wait_for_their_launch_after_inline():
    h = await loaded()
    topology = result(await h.send("get_state"))["topology"]
    approve_entry, ship_entry = topology["transitions"]
    assert (approve_entry["waits_for_launch"], ship_entry["waits_for_launch"]) == (True, False)
    keys = list(approve_entry)
    assert keys.index("waits_for_launch") == keys.index("runs") + 1
    assert [control["action"] for control in topology["controls"]] == ["launch", "launch", "fire", "launch"]


async def test_a_fire_tells_reserved_and_answers_under_reserved_at_once_even_with_wait():
    h = await loaded()
    lines = await h.send("fire", {"transition": "Approve", "wait": True})
    assert methods(lines)[:1] == ["reserved"] and methods(lines)[-1] == "result"
    [reserved] = told(lines, "reserved")
    assert list(reserved)[:4] == ["firing", "transition", "reserved_at", "tokens"]
    assert reserved["firing"] == 1 and reserved["transition"] == "Approve"
    assert [(token["arc"], token["does"]) for token in reserved["tokens"]] == [("order", "take"), ("rate", "read")]
    assert result(lines) == {
        "firings": [], "reserved": [{"firing": 1, "transition": "Approve"}], "marking_stamp": 1, "running": False, "running_stamp": 0,
    }
    shipped = result(await h.send("fire", {"transition": "Ship"}))
    assert "reserved" not in shipped, "absent when nothing was reserved"


async def test_a_step_lists_the_launched_under_firings_and_the_reserved_under_reserved():
    h = await loaded()
    answer = result(await h.send("step", {"wait": True}))
    assert answer["reserved"] == [{"firing": 1, "transition": "Approve"}, {"firing": 2, "transition": "Approve"}]
    assert [(entry["transition"], entry["status"]) for entry in answer["firings"]] == [("Ship", "landed")]


async def test_the_state_lists_each_reservation_before_the_firings_in_flight_with_what_it_holds():
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    state = result(await h.send("get_state"))
    entry = state["transitions"]["Approve"]
    keys = list(entry)
    assert keys.index("reserved") + 1 == keys.index("in_flight")
    [reservation] = entry["reserved"]
    assert list(reservation) == ["firing", "reserved_at", "tokens"] and entry["in_flight"] == []
    taken, read = reservation["tokens"]
    assert (taken["arc"], taken["does"], taken["label"]) == ("order", "take", "'a'")
    assert read["held_by"] == [{"firing": 1, "transition": "Approve", "reserved": True}], (
        "a reserved firing holds what it reads, and says it is reserved"
    )
    assert entry["counts"] == {"reserved": 1, "launched": 0, "landed": 0, "failed": 0}
    assert list(entry["counts"]) == ["reserved", "launched", "landed", "failed"]
    assert state["progress"]["counts"] == {"reserved": 1, "launched": 0, "landed": 0, "failed": 0}
    rates = state["marking"]["places"]["Rates"]["tokens"][0]
    assert rates["held_by"] == [{"firing": 1, "transition": "Approve", "reserved": True}]


def moved(crate: Net) -> Net:
    return crate


@petri_net(name="dock")
def dock():
    """``Move`` waits for its launch and takes a token carrying a desk."""
    return NetOperations.build([
        Place("Here", Net, [counter_net("Desk")], nested=True), Place("There", Net, nested=True),
        Transition("Move", moved, inputs=[Arcs.take("crate", "Here")], outputs=[Arcs.output("out", "There")],
                   waits_for_launch=True, inline=True),
    ], exposed=True)


async def test_a_holder_says_it_is_reserved_while_its_firing_is_and_the_key_is_absent_once_launched():
    gate = threading.Event()

    def peek(rate: str) -> str:
        assert gate.wait(5)
        return rate

    @petri_net(name="peek")
    def peek_net():
        return NetOperations.build([
            Place("Rates", str, ["r"]), Place("Seen", str),
            Transition("Peek", peek, inputs=[Arcs.read("rate", "Rates")], outputs=[Arcs.output("out", "Seen")],
                       waits_for_launch=True),
        ])

    h = Harness(peek_net)
    await h.loaded("peek", threads=4)
    await h.send("fire", {"transition": "Peek"})

    async def holders() -> list:
        return result(await h.send("get_state"))["marking"]["places"]["Rates"]["tokens"][0]["held_by"]

    assert await holders() == [{"firing": 1, "transition": "Peek", "reserved": True}]
    await h.send("launch", {"transition": "Peek"}, land=False)
    assert await holders() == [{"firing": 1, "transition": "Peek"}], "launched, not reserved"
    gate.set()
    await h.land()


async def test_a_net_a_reservation_took_is_read_by_its_nested_id_says_its_holder_is_reserved_and_refuses_an_inject():
    h = Harness(dock)
    await h.loaded("dock", threads=4)
    state = result(await h.send("get_state"))
    nested_id = state["marking"]["places"]["Here"]["tokens"][0]["nets"][0]["nested_id"]
    await h.send("fire", {"transition": "Move"})
    held = result(await h.send("get_state", {"nested_id": nested_id}))
    assert held["held_by"] == [{"firing": 1, "transition": "Move", "reserved": True}]
    inject = {"place": "Orders", "nested_id": nested_id, "token": "b"}
    [line] = await h.send("inject", inject)
    assert line["error"]["code"] == "held_by_firing"
    await h.send("launch", {"transition": "Move"})
    assert result(await h.send("inject", inject))["status"] == "injected", "the net lands its inject once let go"


async def test_a_log_entry_says_landed_and_lists_the_tokens_its_reservation_took_as_objects():
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    landed = told(await h.send("launch", {"transition": "Approve"}), "landed")[0]
    [entry] = result(await h.send("get_log"))["entries"]
    state = result(await h.send("get_state"))
    assert entry["outcome"] == "landed"
    assert entry["consumed"] == [{"arc": "order", "place": "Orders", "id": "1"}], "taken at the reservation"
    [produced] = landed["produced"]
    assert entry["produced"] == [{key: produced[key] for key in ("arc", "place", "id")}]
    assert [token["id"] for token in state["marking"]["places"]["Approved"]["tokens"]] == [produced["id"]]


async def test_a_launch_tells_launched_without_tokens_and_with_its_value_and_answers_as_a_named_fire():
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    await h.send("fire", {"transition": "Approve"})
    lines = await h.send("launch", {"firing": 2, "value": 3})
    [launched] = told(lines, "launched")
    assert "tokens" not in launched and launched["launch_value"] == 3 and launched["firing"] == 2
    assert result(lines)["firings"] == [{
        "firing": 2, "transition": "Approve", "status": "landed", "produced": result(lines)["firings"][0]["produced"],
    }]
    assert "reserved" not in result(lines)
    lines = await h.send("launch", {"transition": "Approve"})
    [launched] = told(lines, "launched")
    assert launched["firing"] == 1 and "launch_value" not in launched, "no value: the key is absent"
    state = result(await h.send("get_state"))
    assert [token["label"] for token in state["marking"]["places"]["Approved"]["tokens"]] == ["'b:3'", "'a:None'"]
    assert state["transitions"]["Approve"]["counts"] == {"reserved": 2, "launched": 2, "landed": 2, "failed": 0}


@pytest.mark.parametrize("params, said", [
    ({}, 'launch names a "transition" or a "firing"'),
    ({"transition": "Approve", "firing": 1}, 'launch names a "transition" or a "firing"'),
    ({"firing": "1"}, '"firing" is a firing\'s id'),
    ({"firing": True}, '"firing" is a firing\'s id'),
    ({"transition": "Approve", "value": [1]}, "a launch hands its firing nothing, true or false, a finite number or a text, not [1]"),
    ({"transition": "Approve", "value": {"a": 1}}, "a launch hands its firing nothing, true or false"),
    ({"transition": "Approve", "path": [], "nested_id": "2"}, "give a path or a nested_id, not both"),
    ({"transition": "Approve", "path": "Orders"}, "path"),
])
async def test_a_launch_is_invalid_params_for_both_or_neither_a_bad_value_or_a_bad_address(params, said):
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    [line] = await h.send("launch", params)
    assert line["error"]["code"] == "invalid_params" and said in line["error"]["message"]
    reserved = result(await h.send("get_state"))["transitions"]["Approve"]["reserved"]
    assert len(reserved) == 1, "the reservation stands"


@pytest.mark.parametrize("method", ["launch", "cancel"])
@pytest.mark.parametrize("number", [0, -1, -(10**30)])
async def test_a_firing_numbered_below_1_is_invalid_params_and_the_reservation_stands(method, number):
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    [line] = await h.send(method, {"firing": number})
    assert line["error"] == {
        "code": "invalid_params", "message": f"\"firing\" is a firing's id, a whole number of 1 or more, not {number}",
    }
    assert len(result(await h.send("get_state"))["transitions"]["Approve"]["reserved"]) == 1


async def test_a_launch_is_refused_with_not_reserved_naming_the_net_and_the_reservation_stands():
    h = await loaded()
    [line] = await h.send("launch", {"transition": "Approve"})
    assert line["error"] == {
        "code": "not_reserved",
        "message": "launching 'Approve' is refused: transition 'Approve' of net 'desk' has no firing reserved; a "
                   "launch launches a firing that waits for it",
    }
    [line] = await h.send("launch", {"transition": "Ship"})
    assert line["error"]["code"] == "not_reserved" and "does not wait for its launch" in line["error"]["message"]
    [line] = await h.send("launch", {"firing": 9})
    assert line["error"]["code"] == "not_reserved" and "firing 9 of net 'desk' is not reserved" in line["error"]["message"]
    [line] = await h.send("launch", {"transition": "Nowhere"})
    assert line["error"]["code"] == "unknown_transition"


async def test_not_reserved_says_its_three_sentences_naming_the_net_as_the_wire_does():
    h = await loaded()
    said = {}
    for params in ({"transition": "Approve"}, {"transition": "Ship"}, {"firing": 7}):
        [line] = await h.send("launch", params)
        assert line["error"]["code"] == "not_reserved"
        said[next(iter(params.values()))] = line["error"]["message"]
    assert said == {
        "Approve": "launching 'Approve' is refused: transition 'Approve' of net 'desk' has no firing reserved; a "
                   "launch launches a firing that waits for it",
        "Ship": "launching 'Ship' is refused: transition 'Ship' of net 'desk' does not wait for its launch; its "
                "firings launch as they are chosen",
        7: "launching firing 7 is refused: firing 7 of net 'desk' is not reserved; a launch launches a firing that "
           "waits for it",
    }


@petri_net(name="queue")
def queue():
    return build_desk(orders=tuple("abcdefghi"))


async def test_a_launch_value_is_written_as_json_writes_it_a_whole_number_without_a_fraction():
    h = await loaded("queue")
    written = {}
    for value in (3, 3.0, -2.0, 2.5, True, False, 0, ""):
        await h.send("fire", {"transition": "Approve"})
        [launched] = told(await h.send("launch", {"transition": "Approve", "value": value}), "launched")
        written[repr(value)] = json.dumps(launched["launch_value"])
    assert written == {
        "3": "3", "3.0": "3", "-2.0": "-2", "2.5": "2.5", "True": "true", "False": "false", "0": "0", "''": '""',
    }
    await h.send("fire", {"transition": "Approve"})
    [launched] = told(await h.send("launch", {"transition": "Approve"}), "launched")
    assert "launch_value" not in launched, "absent when the launch carried none"


async def test_a_launch_with_no_thread_is_refused_as_a_fire_is_and_the_reservation_stands():
    gate = threading.Event()

    def slow(crate: int) -> int:
        assert gate.wait(5)
        return crate

    @petri_net(name="busy")
    def busy():
        return NetOperations.build([
            Place("Orders", str, ["a"]), Place("Crates", int, [1]), Place("Out", int), Place("Done", str),
            Transition("Work", slow, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Out")]),
            Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("out", "Done")], waits_for_launch=True),
        ])

    h = Harness(busy)
    await h.loaded("busy", threads=1)
    await h.send("fire", {"transition": "Work"}, land=False)
    answer = result(await h.send("fire", {"transition": "Approve"}, land=False))
    assert answer["reserved"] == [{"firing": 2, "transition": "Approve"}], "a reservation needs no thread"
    [line] = await h.send("launch", {"transition": "Approve"}, land=False)
    assert line["error"]["code"] == "waiting_for_thread"
    gate.set()
    await h.land()
    lines = await h.send("launch", {"transition": "Approve", "wait": True})
    assert [entry["status"] for entry in result(lines)["firings"]] == ["landed"]


async def test_a_reset_cancels_a_reservation_as_any_cancelled_firing():
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    lines = await h.send("reset")
    [failed] = told(lines, "failed")
    assert (failed["firing"], failed["kind"]) == (1, "cancelled") and "abandoned" not in failed
    assert [token["arc"] for token in failed["put_back"]] == ["order"]


async def test_a_load_cancels_a_reservation_as_a_reset_does():
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    lines = await h.send("load", {"net": "desk", "threads": 4})
    [failed] = told(lines, "failed")
    assert (failed["firing"], failed["kind"]) == (1, "cancelled") and result(lines)["status"] == "loaded"
    assert result(await h.send("get_state"))["transitions"]["Approve"]["reserved"] == []


async def test_a_press_of_a_launch_button_hands_no_value_and_a_slider_its_number():
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    await h.send("fire", {"transition": "Approve"})
    lines = await h.send("press", {"control": "go"})
    [launched] = told(lines, "launched")
    assert launched["firing"] == 1 and "launch_value" not in launched
    assert [entry["firing"] for entry in result(lines)["firings"]] == [1]
    lines = await h.send("press", {"control": "rush", "value": 4})
    [launched] = told(lines, "launched")
    assert (launched["firing"], launched["launch_value"]) == (2, 4)
    [line] = await h.send("press", {"control": "go"})
    assert line["error"]["code"] == "not_reserved"
    assert line["error"]["message"].startswith("a press of 'go' is refused: transition 'Approve' of net 'desk'")
    [line] = await h.send("press", {"control": "go", "value": True})
    assert line["error"]["code"] == "invalid_params", "a button takes no value"


async def test_a_launch_buttons_press_hands_its_command_no_value():
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    lines = await h.send("press", {"control": "raw"})
    [launched] = told(lines, "launched")
    assert "launch_value" not in launched, "the press handed the control None"


async def test_a_fire_control_on_a_transition_that_waits_reserves():
    h = await loaded()
    lines = await h.send("press", {"control": "pick"})
    assert result(lines)["firings"] == [] and result(lines)["reserved"] == [{"firing": 1, "transition": "Approve"}]


async def test_a_launch_control_whose_node_does_not_wait_for_its_launch_fails_the_load():
    @petri_net(name="wrong", controls={"go": ControlSpec.launch("Ship", "Go")})
    def wrong():
        return build_desk()

    owner = Owner(Registry.from_factories([wrong]))
    out = await owner.handle({"id": "1", "method": "load", "params": {"net": "wrong"}})
    error = out.lines[-1]["error"]
    assert error["code"] == "load_failed" and "no transition of the net that waits for its launch" in error["message"]


async def test_the_heartbeat_counts_the_reserved():
    h = await loaded()
    await h.send("fire", {"transition": "Approve"})
    beat = h.owner.beat
    assert beat is not None and (beat.reserved, beat.in_flight, beat.longest) == (1, 0, None)


async def test_a_started_net_left_with_only_reservations_stops_waiting_for_a_launch():
    h = await loaded("lone")
    lines = await h.send("start")
    stopped = told(lines, "execution_stopped")
    assert stopped and (stopped[-1]["reason"], stopped[-1]["waiting"]["kind"]) == ("waiting", "launch")
    state = result(await h.send("get_state"))
    assert state["transitions"]["Ship"]["counts"]["landed"] == 1, "what does not wait ran"
    assert len(state["transitions"]["Approve"]["reserved"]) == 1


# --- a launch in a net inside (§12.3) ------------------------------------------------------------


def counter(order: str, firing: FiringInfo) -> str:
    return f"{order}:{firing.launch_value!r}"


def counter_net(template: str, **settings):
    """A desk inside: ``Approve`` waits for its launch, its transition function inline."""
    return NetOperations.build([
        Place("Orders", str, ["a"], port=True), Place("Approved", str),
        Transition("Approve", counter, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                   waits_for_launch=True, inline=True),
    ], template=template, **settings)


@petri_net(name="hall")
def hall():
    """A desk a token carries, encapsulated, and a desk in a subnet place, exposed: a deep step
    reserves in the first, then in the second."""
    return NetOperations.build([
        Place("Desks", Net, [counter_net("Desk")], nested=True), SubnetPlace("Office", counter_net("Office", exposed=True)),
    ])


async def test_a_launch_addressed_to_a_net_inside_launches_there_and_is_answered_as_a_firing_there():
    h = await loaded("hall")
    first = result(await h.send("fire"))["reserved"][0]
    second = result(await h.send("fire"))["reserved"][0]
    desk_id, office_id = first["nested_id"], second["nested_id"]
    desk_path = first["path"]
    assert second["path"] == [{"place": "Office"}]

    lines = await h.send("launch", {"transition": "Approve", "nested_id": desk_id, "value": "go"})
    assert methods(lines)[:2] == ["nested", "nested"] and methods(lines)[-1] == "result"
    launched, landed = (line["params"] for line in lines[:2])
    assert (launched["path"], launched["nested_id"], launched["event"]["method"]) == (desk_path, desk_id, "launched")
    assert "tokens" not in launched["event"]["params"] and launched["event"]["params"]["launch_value"] == "go"
    assert landed["event"]["method"] == "landed"
    stamp = landed["event"]["params"]["marking_stamp"]
    answer = result(lines)
    assert answer == {
        "firings": [{
            "firing": 1, "transition": "Approve", "path": desk_path, "nested_id": desk_id,
            "status": "landed", "produced": landed["event"]["params"]["produced"],
        }],
        "marking_stamp": stamp, "running": False, "running_stamp": 0, "path": desk_path, "nested_id": desk_id,
    }, "answered as a firing inside is, naming the net as inject's answer does, with its stamp"
    assert stamp == result(await h.send("get_state", {"nested_id": desk_id}))["marking_stamp"]

    answer = result(await h.send("launch", {"firing": second["firing"], "path": [{"place": "Office"}], "value": 2}))
    assert [entry["status"] for entry in answer["firings"]] == ["landed"]
    assert (answer["path"], answer["nested_id"]) == ([{"place": "Office"}], office_id)
    office = result(await h.send("get_state", {"path": [{"place": "Office"}]}))
    assert [token["label"] for token in office["marking"]["places"]["Approved"]["tokens"]] == ["'a:2'"]
    outer = result(await h.send("get_state"))
    assert outer["progress"]["counts"]["launched"] == 0, "counted by the net it fired in"


async def test_a_launch_addressed_to_no_live_net_is_unknown_net_and_by_the_empty_path_to_the_loaded_net():
    h = await loaded("hall")
    for params in ({"nested_id": "99"}, {"path": [{"place": "Nowhere"}]}):
        [line] = await h.send("launch", {"transition": "Approve", **params})
        assert line["error"]["code"] == "unknown_net", params
    [line] = await h.send("launch", {"transition": "Approve", "path": []})
    assert line["error"]["code"] == "unknown_transition", "the empty path names the loaded net, which has no Approve"
    [line] = await h.send("launch", {"transition": "Approve", "path": [{"place": "Office"}]})
    assert line["error"] == {
        "code": "not_reserved",
        "message": f"launching 'Approve' is refused: transition 'Approve' of net 'Office' (nested_id "
                   f"{result(await h.send('get_state', {'path': [{'place': 'Office'}]}))['nested_id']}) has no firing "
                   f"reserved; a launch launches a firing that waits for it",
    }


async def test_a_launch_in_a_net_a_firing_holds_is_refused_held_by_firing_and_the_reservation_stands():
    gate = threading.Event()

    def move(crate: Net) -> PassOn:
        assert gate.wait(5)
        return PassOn(crate)

    @petri_net(name="carrier")
    def carrier():
        return after_its_turn(NetOperations.build([
            Place("Here", Net, [counter_net("Desk")], nested=True), Place("There", Net, nested=True),
            Transition("Move", move, inputs=[Arcs.take("crate", "Here")],
                       outputs=[Arcs.output("out", "There", passes_on="crate")]),
        ]))

    h = Harness(carrier)
    await h.loaded("carrier", threads=4)
    reserved = result(await h.send("fire"))["reserved"][0]
    await h.send("fire", {"transition": "Move"}, land=False)
    [line] = await h.send("launch", {"transition": "Approve", "nested_id": reserved["nested_id"]}, land=False)
    assert line["error"]["code"] == "held_by_firing"
    assert line["error"]["message"].startswith(
        f"launching 'Approve' on net 'Desk' (nested_id {reserved['nested_id']}) is refused: firing 1 of transition "
        f"'Move' of net 'carrier' has the token that carries the net, until it lands"
    )
    gate.set()
    await h.land()
    answer = result(await h.send("launch", {"transition": "Approve", "nested_id": reserved["nested_id"]}))
    assert [entry["status"] for entry in answer["firings"]] == ["landed"], "the reservation stood"
    assert answer["path"][0]["place"] == "There"


async def test_a_launch_in_a_net_held_still_is_net_held_naming_the_net_around_as_the_wire_does():
    gate = threading.Event()

    def work(job: str) -> str:
        assert gate.wait(5)
        return job

    @petri_net(name="stall")
    def stall():
        inside = NetOperations.build([
            Place("Orders", str, ["a"]), Place("Approved", str), Place("Jobs", str, ["j"]), Place("Done", str),
            Transition("Approve", counter, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                       waits_for_launch=True, inline=True),
            Transition("Work", work, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("out", "Done")]),
        ], template="Desk")
        return NetOperations.build([
            Place("Here", Net, [inside], nested=True, autonomous=False), Place("There", Net, nested=True),
            Transition("Move", lambda crate: crate, inputs=[Arcs.take("crate", "Here")],
                       outputs=[Arcs.output("out", "There")]),
        ])

    h = Harness(stall)
    await h.loaded("stall", threads=4)
    outer = h.owner._loaded.outer.net
    [inside] = outer.place("Here").tokens
    # The program drives the net inside, which no wire request steps: a driven place.
    await NetOperations.fire(inside, "Approve")
    await NetOperations.fire(inside, "Work")
    assert await NetOperations.fire(outer) is None, "Move waits for the token, holding the net inside still"
    lines = await h.send("launch", {"transition": "Approve", "nested_id": str(inside.net_id)}, land=False)
    assert lines[-1]["error"] == {
        "code": "net_held",
        "message": "launching 'Approve' is refused: the net is held still, since transition 'Move' of net 'stall' is "
                   "firable and waits; it launches nothing until that transition has its turn in its net, is no longer "
                   "firable or waits only for firings reserved or between tries",
    }
    gate.set()
    await h.land()
    assert NetOperations.firings_in_flight(inside) == () and inside.place("Done").tokens == ["j"]


async def test_a_launch_in_a_net_inside_is_judged_by_the_thread_limit_of_the_loaded_nets_tree():
    gate = threading.Event()

    def work(job: str) -> str:
        assert gate.wait(5)
        return job

    @petri_net(name="crowd")
    def crowd():
        inside = NetOperations.build([
            Place("Orders", str, ["a"]), Place("Approved", str),
            Transition("Approve", counter, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                       waits_for_launch=True),
        ], template="Desk")
        return after_its_turn(NetOperations.build([
            Place("Desks", Net, [inside], nested=True), Place("Jobs", str, ["j"]), Place("Done", str),
            Transition("Work", work, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("out", "Done")]),
        ]))

    h = Harness(crowd)
    await h.loaded("crowd", threads=1)
    reserved = result(await h.send("fire"))["reserved"][0]
    await h.send("fire", {"transition": "Work"}, land=False)
    [line] = await h.send("launch", {"transition": "Approve", "nested_id": reserved["nested_id"]}, land=False)
    assert line["error"]["code"] == "waiting_for_thread", "the loaded net's one thread is held by Work's function"
    gate.set()
    await h.land()
    answer = result(await h.send("launch", {"transition": "Approve", "nested_id": reserved["nested_id"], "wait": True}))
    assert [entry["status"] for entry in answer["firings"]] == ["landed"], "the reservation stood"


async def test_a_launch_in_a_net_inside_counts_a_transition_function_running_in_a_net_beside_it():
    """The transition functions counted are those anywhere in the loaded net's tree,
    not only in the net addressed and the nets inside it."""
    gate = threading.Event()

    def work(job: str) -> str:
        assert gate.wait(5)
        return job

    @petri_net(name="pair")
    def pair():
        desk = NetOperations.build([
            Place("Orders", str, ["a"]), Place("Approved", str),
            Transition("Approve", counter, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                       waits_for_launch=True),
        ], template="Desk")
        bench = NetOperations.build([
            Place("Jobs", str, ["j"]), Place("Done", str),
            Transition("Work", work, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("out", "Done")]),
        ], template="Bench")
        return NetOperations.build([Place("Rooms", Net, [desk, bench], nested=True)])

    h = Harness(pair)
    await h.loaded("pair", threads=1)
    reserved = result(await h.send("fire"))["reserved"][0]
    working = [
        line["params"]["event"]["params"] for line in await h.send("fire", land=False)
        if line.get("method") == "nested" and line["params"]["event"]["method"] == "launched"
    ]
    assert [each["transition"] for each in working] == ["Work"], "in the bench beside the desk, its transition function held"
    [line] = await h.send("launch", {"transition": "Approve", "nested_id": reserved["nested_id"]}, land=False)
    assert line["error"]["code"] == "waiting_for_thread", "the loaded net's one thread is held by Work's function"
    gate.set()
    await h.land()
    answer = result(await h.send("launch", {"transition": "Approve", "nested_id": reserved["nested_id"], "wait": True}))
    assert [entry["status"] for entry in answer["firings"]] == ["landed"], "the reservation stood"
