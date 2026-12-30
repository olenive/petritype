"""On the wire, a switched-off transition launches nothing and one reservation is
cancelled (PROTOCOL.md §3, §4, §5.1, §6.3, §6.6, §12.3).

A ``launch`` of a reservation whose transition is switched off, by its transition or by
its firing id, and a press of a ``launch`` control, are refused ``not_enabled``, the
reservation standing. The request ``cancel {transition | firing, path?, nested_id?}``
fails one reservation as cancelled, told ``failed`` as any cancelled reservation is,
and is answered in ``launch``'s shape with the firing and its end; addressed to a net
inside, it cancels there. It is refused as a ``launch`` is in the like case. A control's
``action`` may be ``"cancel"``: its press cancels the oldest reservation of its node.
"""

import threading

import pytest

from petritype import Arcs, ControlSpec, Net, NetOperations, PassOn, Place, SubnetPlace, Transition, petri_net
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from tests.test_runner_owner import AT_REST, Harness, methods, result
from firing_helpers import after_its_turn

pytestmark = pytest.mark.asyncio


def load(pots: list[str]) -> list[PassOn[str]]:
    return [PassOn(pot) for pot in pots]


def build_kiln(template: str = "kiln", **settings) -> Net:
    """``Load`` takes two pots into the ``Kiln``, which holds three at most, and waits for
    its launch, two firings at most at a time; ``Sell`` launches as it is chosen."""
    return NetOperations.build([
        Place("Greenware", str, ["g1", "g2", "g3", "g4"], port=True), Place("Kiln", str, capacity=3),
        Place("Shelf", str, ["s1"]), Place("Sold", str),
        Transition("Load", load, inputs=[Arcs.take("pots", "Greenware", list_of=2)],
                   outputs=[Arcs.output("loaded", "Kiln", passes_on="pots")], waits_for_launch=True,
                   auto_concurrency=2, inline=True),
        Transition("Sell", lambda pot: pot, inputs=[Arcs.take("pot", "Shelf")], outputs=[Arcs.output("out", "Sold")],
                   inline=True),
    ], template=template, **settings)


@petri_net(name="kiln", controls={
    "load_switch": ControlSpec.switch("Load", "Load On"),
    "launch_load": ControlSpec.launch("Load", "Launch Load"),
    "cancel_load": ControlSpec.cancel("Load", "Cancel Load"),
    "cancel_slider": ControlSpec.cancel("Load", "Cancel By Slider", kind="slider", config={"start": 0, "stop": 5}),
})
def kiln():
    return build_kiln()


@petri_net(name="yard")
def yard():
    """A kiln a token carries, encapsulated, and a kiln in a subnet place, exposed: a deep
    step reserves in the first, then in the second."""
    return NetOperations.build([
        Place("Kilns", Net, [build_kiln("Carried")], nested=True),
        SubnetPlace("Works", build_kiln("Works", exposed=True)),
    ])


async def loaded(net: str = "kiln") -> Harness:
    h = Harness(kiln, yard)
    await h.loaded(net, threads=4)
    return h


def told(lines, method):
    return [line["params"] for line in lines if line.get("method") == method]


async def reserved_in_the_yard(h: Harness) -> tuple[dict, dict]:
    """The reservations a deep step makes in the carried kiln and in the subnet's."""
    found = []
    while len(found) < 2:
        answer = result(await h.send("fire"))
        found.extend(entry for entry in answer.get("reserved", []) if entry["transition"] == "Load")
    return found[0], found[1]


# --- a switched-off transition launches nothing ------------------------------------------------------


async def test_a_launch_of_a_reservation_switched_off_is_not_enabled_by_every_path_and_it_stands():
    h = await loaded()
    await h.send("fire", {"transition": "Load"})
    await h.send("press", {"control": "load_switch", "value": False})
    stamp = result(await h.send("get_state"))["marking_stamp"]
    words = "transition 'Load' is not enabled: switched off; its firing 1 stays reserved"
    for params, act in (
        ({"transition": "Load"}, "launching 'Load'"), ({"firing": 1, "value": 2}, "launching firing 1"),
    ):
        [line] = await h.send("launch", params)
        assert line["error"] == {"code": "not_enabled", "message": f"{act} is refused: {words}"}
    [line] = await h.send("press", {"control": "launch_load"})
    assert line["error"] == {"code": "not_enabled", "message": f"a press of 'launch_load' is refused: {words}"}
    state = result(await h.send("get_state"))
    assert state["marking_stamp"] == stamp, "nothing changed"
    entry = state["transitions"]["Load"]
    assert entry["switched_on"] is False and [each["firing"] for each in entry["reserved"]] == [1]
    assert entry["reserved"][0]["room_reserved"] == [{"place": "Kiln", "room": 2}]
    assert state["marking"]["places"]["Kiln"]["coming"] == 2
    await h.send("switch_on", {"transition": "Load"})
    answer = result(await h.send("launch", {"transition": "Load"}))
    assert [(entry["firing"], entry["status"]) for entry in answer["firings"]] == [(1, "landed")]


async def test_a_launch_switched_off_with_nothing_reserved_is_not_reserved():
    h = await loaded()
    await h.send("switch_off", {"transition": "Load"})
    [line] = await h.send("launch", {"transition": "Load"})
    assert line["error"]["code"] == "not_reserved", "nothing reserved is told before the switch"


async def test_a_launch_in_a_net_inside_switched_off_is_not_enabled():
    h = await loaded("yard")
    carried, works = await reserved_in_the_yard(h)
    outer = h.owner._loaded.outer.net
    [token_net] = outer.place("Kilns").tokens
    NetOperations.switch_off(token_net, "Load")
    NetOperations.switch_off(outer.subnet("Works"), "Load")
    lines = await h.send("launch", {"transition": "Load", "nested_id": carried["nested_id"]})
    line = lines[-1]  # after what the program's switches told
    assert line["error"]["code"] == "not_enabled" and "switched off" in line["error"]["message"]
    [line] = await h.send("launch", {"firing": works["firing"], "path": [{"place": "Works"}]})
    assert line["error"]["code"] == "not_enabled"


# --- the request ``cancel`` ----------------------------------------------------------------------------


async def test_a_cancel_tells_failed_and_answers_as_a_launch_does_with_the_firing_and_its_end():
    h = await loaded()
    await h.send("fire", {"transition": "Load"})
    await h.send("switch_off", {"transition": "Load"})
    before = result(await h.send("get_state"))["marking_stamp"]
    lines = await h.send("cancel", {"firing": 1})
    assert methods(lines) == ["failed", "result"]
    [failed] = told(lines, "failed")
    assert (failed["firing"], failed["transition"], failed["kind"]) == (1, "Load", "cancelled")
    assert "abandoned" not in failed and [token["arc"] for token in failed["put_back"]] == ["pots", "pots"]
    assert failed["marking_stamp"] == before + 1, "a cancel moves the stamp by one, its failed"
    assert result(lines) == {
        "firings": [{
            "firing": 1, "transition": "Load", "status": "failed", "kind": "cancelled", "error": failed["error"],
        }],
        "marking_stamp": before + 1, "running": False, "running_stamp": 0,
    }
    state = result(await h.send("get_state"))
    places = state["marking"]["places"]
    assert [token["label"] for token in places["Greenware"]["tokens"]] == ["'g1'", "'g2'", "'g3'", "'g4'"]
    assert (places["Greenware"].get("out", 0), places["Kiln"].get("coming", 0)) == (0, 0)
    assert state["transitions"]["Load"]["counts"] == {"reserved": 1, "launched": 0, "landed": 0, "failed": 1}


async def test_a_cancel_by_transition_fails_the_oldest_reservation_and_tells_enabled():
    h = await loaded()
    await h.send("fire", {"transition": "Load"})
    lines = await h.send("cancel", {"transition": "Load"})
    assert methods(lines) == ["failed", "enabled", "result"]
    assert told(lines, "enabled")[0]["transitions"]["Load"]["firable"] is True
    assert [entry["firing"] for entry in result(lines)["firings"]] == [1]


async def test_a_cancel_addressed_to_a_net_inside_cancels_there_and_names_that_net():
    h = await loaded("yard")
    carried, works = await reserved_in_the_yard(h)
    lines = await h.send("cancel", {"transition": "Load", "nested_id": carried["nested_id"]})
    [nested] = [
        line["params"] for line in lines
        if line.get("method") == "nested" and line["params"]["event"]["method"] == "failed"
    ]
    assert (nested["nested_id"], nested["event"]["method"]) == (carried["nested_id"], "failed")
    stamp = nested["event"]["params"]["marking_stamp"]
    answer = result(lines)
    assert answer == {
        "firings": [{
            "firing": carried["firing"], "transition": "Load", "path": carried["path"],
            "nested_id": carried["nested_id"], "status": "failed", "kind": "cancelled",
            "error": nested["event"]["params"]["error"],
        }],
        "marking_stamp": stamp, "running": False, "running_stamp": 0, "path": carried["path"], "nested_id": carried["nested_id"],
    }, "answered as a launch there is, naming the net, with its stamp"
    answer = result(await h.send("cancel", {"firing": works["firing"], "path": [{"place": "Works"}]}))
    assert [entry["kind"] for entry in answer["firings"]] == ["cancelled"]
    assert (answer["path"], answer["nested_id"]) == ([{"place": "Works"}], works["nested_id"])


@pytest.mark.parametrize("params, said", [
    ({}, 'cancel names a "transition" or a "firing"'),
    ({"transition": "Load", "firing": 1}, 'cancel names a "transition" or a "firing"'),
    ({"firing": "1"}, '"firing" is a firing\'s id'),
    ({"firing": True}, '"firing" is a firing\'s id'),
    ({"transition": "Load", "path": "Kilns"}, ""),
])
async def test_a_cancel_is_invalid_params_for_both_or_neither_and_a_bad_address(params, said):
    h = await loaded()
    [line] = await h.send("cancel", params)
    assert line["error"]["code"] == "invalid_params" and said in line["error"]["message"]


async def test_a_cancel_is_refused_as_a_launch_is_naming_the_net_and_nothing_changes():
    h = await loaded("yard")
    for params in ({"nested_id": "99"}, {"path": [{"place": "Nowhere"}]}):
        [line] = await h.send("cancel", {"transition": "Load", **params})
        assert line["error"]["code"] == "unknown_net", params
    [line] = await h.send("cancel", {"transition": "Load"})
    assert line["error"]["code"] == "unknown_transition", "the loaded net has no Load"
    works = result(await h.send("get_state", {"path": [{"place": "Works"}]}))["nested_id"]
    [line] = await h.send("cancel", {"transition": "Load", "path": [{"place": "Works"}]})
    assert line["error"] == {
        "code": "not_reserved",
        "message": f"cancelling 'Load' is refused: transition 'Load' of net 'Works' (nested_id {works}) has no "
                   f"firing reserved; a cancel cancels a firing that waits for its launch",
    }
    [line] = await h.send("cancel", {"transition": "Sell", "path": [{"place": "Works"}]})
    assert line["error"]["code"] == "not_reserved" and "does not wait for its launch" in line["error"]["message"]
    [line] = await h.send("cancel", {"firing": 5, "path": [{"place": "Works"}]})
    assert line["error"]["code"] == "not_reserved" and "firing 5 of net 'Works'" in line["error"]["message"]


async def test_a_cancel_of_a_firing_in_flight_or_ended_is_not_reserved():
    h = await loaded()
    await h.send("fire", {"transition": "Load"})
    await h.send("launch", {"transition": "Load"})
    [line] = await h.send("cancel", {"firing": 1})
    assert line["error"]["code"] == "not_reserved", "landed"
    sold = result(await h.send("fire", {"transition": "Sell"}))["firings"][0]["firing"]
    [line] = await h.send("cancel", {"firing": sold})
    assert line["error"]["code"] == "not_reserved"


async def test_a_cancel_in_a_net_a_firing_holds_is_held_by_firing_and_the_reservation_stands():
    gate = threading.Event()

    def move(crate: Net) -> PassOn:
        assert gate.wait(5)
        return PassOn(crate)

    @petri_net(name="cart")
    def cart():
        return after_its_turn(NetOperations.build([
            Place("Here", Net, [build_kiln("Carried")], nested=True), Place("There", Net, nested=True),
            Transition("Move", move, inputs=[Arcs.take("crate", "Here")],
                       outputs=[Arcs.output("out", "There", passes_on="crate")]),
        ]))

    h = Harness(cart)
    await h.loaded("cart", threads=4)
    reserved = None
    while reserved is None:
        answer = result(await h.send("fire"))
        reserved = next((entry for entry in answer.get("reserved", []) if entry["transition"] == "Load"), None)
    await h.send("fire", {"transition": "Move"}, land=False)
    [line] = await h.send("cancel", {"transition": "Load", "nested_id": reserved["nested_id"]}, land=False)
    assert line["error"]["code"] == "held_by_firing"
    assert line["error"]["message"].startswith(
        f"cancelling 'Load' on net 'Carried' (nested_id {reserved['nested_id']}) is refused: firing"
    )
    gate.set()
    await h.land()
    answer = result(await h.send("cancel", {"transition": "Load", "nested_id": reserved["nested_id"]}))
    assert [entry["kind"] for entry in answer["firings"]] == ["cancelled"], "the reservation stood"


# --- a cancel control ----------------------------------------------------------------------------------


async def test_the_topology_shows_a_cancel_control_and_its_press_cancels_the_oldest_reservation():
    h = await loaded()
    controls = result(await h.send("get_state"))["topology"]["controls"]
    assert controls[2] == {"name": "cancel_load", "label": "Cancel Load", "kind": "button", "node": "Load",
                           "action": "cancel"}
    await h.send("fire", {"transition": "Load"})
    [line] = await h.send("press", {"control": "cancel_load", "value": 1})
    assert line["error"]["code"] == "invalid_params", "a button takes no value"
    lines = await h.send("press", {"control": "cancel_load"})
    [failed] = told(lines, "failed")
    assert failed["firing"] == 1
    assert result(lines) == {
        "status": "pressed", "marking_stamp": failed["marking_stamp"], **AT_REST,
        "firings": [{"firing": 1, "transition": "Load", "status": "failed", "kind": "cancelled",
                     "error": failed["error"]}],
    }
    await h.send("fire", {"transition": "Load"})
    await h.send("switch_off", {"transition": "Load"})
    answer = result(await h.send("press", {"control": "cancel_slider", "value": 3}))
    assert [entry["firing"] for entry in answer["firings"]] == [2], "switched off, and of any kind"
    [line] = await h.send("press", {"control": "cancel_load"})
    assert line["error"] == {
        "code": "not_reserved",
        "message": "a press of 'cancel_load' is refused: transition 'Load' of net 'kiln' has no firing reserved; a "
                   "cancel cancels a firing that waits for its launch",
    }


async def test_a_cancel_control_whose_node_does_not_wait_for_its_launch_fails_the_load():
    @petri_net(name="wrong", controls={"stop": ControlSpec.cancel("Sell", "Stop")})
    def wrong():
        return build_kiln()

    owner = Owner(Registry.from_factories([wrong]))
    out = await owner.handle({"id": "1", "method": "load", "params": {"net": "wrong"}})
    error = out.lines[-1]["error"]
    assert error["code"] == "load_failed"
    assert "control 'stop' cancels 'Sell', which is no transition of the net that waits for its launch; a cancel " \
           "control's node is a transition declared waits_for_launch" in error["message"]
