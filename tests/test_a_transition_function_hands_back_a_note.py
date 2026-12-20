"""A transition function hands back a note beside its tokens: what the firing meant,
such as ``"a casualty at hub 2"``. It calls ``firing.note(text)`` on the ``FiringInfo``
it asked for, on a thread, inline or async alike; a later call replaces the text and the
empty text clears it. The note is told only if the firing lands: on its ``Landed`` and
on the outcome of the handle ``fire``, ``step`` and ``launch`` hand back, and on the
wire on ``landed``, on a landed firing's entry in an answer and on its log entry
(PROTOCOL.md §6.3, §7.1, §8). It is data: nothing in a net or the engine reads it, it is
no part of the marking, and a save, a copy and a duplicate hold none."""

import asyncio
import copy
import json
import threading

import pytest

from petritype import (
    Arcs, ControlSpec, Failed, FiringInfo, FunctionReturned, Guards, Landed, Net, NetJson, NetOperations,
    Place, Transition, petri_net,
)
from petritype.core.net_components import AbandonedFunctions, NestedNets
from tests.test_runner_owner import Harness, methods, result

CASUALTY = "a casualty at hub 2"


def one_step(function, tokens=(1,), **transition) -> Net:
    return NetOperations.build([
        Place("In", int, list(tokens)),
        Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **transition),
    ], record_events=True)


def noting(text):
    def function(x: int, firing: FiringInfo) -> int:
        firing.note(text)
        return x
    return function


def noting_async(text):
    async def function(x: int, firing: FiringInfo) -> int:
        firing.note(text)
        return x
    return function


FUNCTIONS = {
    "on a thread": (noting, {}),
    "inline": (noting, {"inline": True}),
    "async": (noting_async, {}),
}


def landings(net: Net) -> list[Landed]:
    return [event for event in net.drain_events() if isinstance(event, Landed)]


class Gate:
    """A transition function on a thread that notes, then waits until the test opens the gate."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def function(self, x: int, firing: FiringInfo) -> int:
        firing.note("set before it ended")
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return x


# --- a transition function sets its note; the landing tells it ----------------------------------


@pytest.mark.parametrize("kind", FUNCTIONS)
def test_a_transition_function_of_any_kind_hands_back_a_note_told_on_its_landing_and_its_outcome(kind):
    make, settings = FUNCTIONS[kind]
    net = one_step(make(CASUALTY), **settings)
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    assert firing.outcome.note == CASUALTY
    [landed] = landings(net)
    assert (landed.firing, landed.note) == (firing.id, CASUALTY), "tied to the firing's id"


def test_a_firing_whose_transition_function_sets_no_note_tells_none():
    net = one_step(lambda x: x)
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert firing is not None and firing.outcome is not None and firing.outcome.note is None
    [landed] = landings(net)
    assert landed.note is None


def test_step_and_launch_hand_back_the_note_on_the_firing_once_it_has_landed():
    gate = Gate()

    def approve(x: int, firing: FiringInfo) -> int:
        firing.note(f"approved for the {firing.launch_value}")
        return x

    net = NetOperations.build([
        Place("In", int, [1, 2]), Place("Out", int), Place("Approved", int),
        Transition("Work", noting("worked"), inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   auto_concurrency=2),
        Transition("Approve", approve, inputs=[Arcs.take("x", "Out")], outputs=[Arcs.output("y", "Approved")],
                   waits_for_launch=True),
    ])
    held = one_step(gate.function)

    async def go():
        stepped = await NetOperations.step(net, wait=True)
        assert [each.outcome.note for each in stepped if each.outcome is not None] == ["worked", "worked"]
        reserved = await NetOperations.fire(net, "Approve")
        assert reserved is not None and reserved.outcome is None
        launched = await NetOperations.launch(net, "Approve", value="audit", wait=True)
        assert launched.outcome is not None and launched.outcome.note == "approved for the audit"
        in_flight = await NetOperations.fire(held, "Work")
        assert in_flight is not None and in_flight.outcome is None, "no outcome, so no note, before it lands"
        assert gate.entered.wait(5)
        gate.open.set()
        [outcome] = await NetOperations.wait(held, [in_flight])
        assert outcome is not None and outcome.note == "set before it ended"

    asyncio.run(go())


def test_a_later_note_replaces_the_earlier_and_the_empty_text_clears_it():
    def twice(x: int, firing: FiringInfo) -> int:
        firing.note("first")
        firing.note("second" if x == 1 else "")
        return x

    net = one_step(twice, tokens=(1, 2))
    first = asyncio.run(NetOperations.fire(net, wait=True))
    second = asyncio.run(NetOperations.fire(net, wait=True))
    assert first is not None and first.outcome is not None and first.outcome.note == "second"
    assert second is not None and second.outcome is not None and second.outcome.note is None
    assert [landed.note for landed in landings(net)] == ["second", None]


@pytest.mark.parametrize("kind", FUNCTIONS)
def test_a_note_is_a_text_and_anything_else_is_refused_with_a_type_error(kind):
    refused: list = []
    others = (None, 3, 2.5, True, b"bytes", ["a", "list"], {"a": "dict"})

    def function(x: int, firing: FiringInfo) -> int:
        firing.note("kept")
        for other in others:
            try:
                firing.note(other)  # type: ignore[arg-type]
            except TypeError as error:
                refused.append(str(error))
        return x

    async def async_function(x: int, firing: FiringInfo) -> int:
        return function(x, firing)

    settings = FUNCTIONS[kind][1]
    net = one_step(async_function if kind == "async" else function, **settings)
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    assert len(refused) == len(others), "each refused"
    assert refused[0] == "a firing's note is a text, not None"
    assert firing is not None and firing.outcome is not None and firing.outcome.note == "kept", (
        "a refused call changes nothing"
    )


# --- a firing that does not land tells no note ----------------------------------------------


def test_a_firing_that_fails_tells_no_note_and_drops_what_its_transition_function_set():
    def raises(x: int, firing: FiringInfo) -> int:
        firing.note(CASUALTY)
        raise RuntimeError("no ambulance")

    def wrong(x: int, firing: FiringInfo) -> int:
        firing.note(CASUALTY)
        return "not a number"  # type: ignore[return-value]  (its result cannot be placed)

    def late(x: int, firing: FiringInfo) -> int:
        firing.note(CASUALTY)
        while not firing.abandoned:  # its limit passes as it runs
            pass
        return x

    for function, settings, kind in (
        (raises, {}, "transition_function"), (wrong, {}, "result"), (late, {"inline": True, "real_time_limit": 0.001}, "timed_out"),
    ):
        net = one_step(function, **settings)
        firing = asyncio.run(NetOperations.fire(net, wait=True))
        assert firing is not None and firing.outcome is not None
        assert (firing.outcome.landed, firing.outcome.kind, firing.outcome.note) == (False, kind, None)
        events = net.drain_events()
        assert not [event for event in events if isinstance(event, Landed)]
        [failed] = [event for event in events if isinstance(event, Failed)]
        assert CASUALTY not in repr(failed), "a failure tells no note"


def test_a_cancelled_firing_tells_no_note_and_a_note_set_once_it_has_ended_is_dropped_with_no_error():
    gate = Gate()
    afterwards: list = []

    def function(x: int, firing: FiringInfo) -> int:
        gate.function(x, firing)
        try:
            firing.note("set after it ended")
        except Exception as error:  # what the test says no call raises
            afterwards.append(error)
        else:
            afterwards.append(None)
        return x

    net = one_step(function)

    async def go():
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None and gate.entered.wait(5)
        [ended] = await NetOperations.cancel_in_flight(net)
        assert ended is firing and firing.outcome is not None
        assert (firing.outcome.kind, firing.outcome.note) == ("cancelled", None)
        [record] = AbandonedFunctions.of(net)
        gate.open.set()
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(net)

    asyncio.run(go())
    assert afterwards == [None], "no error"
    events = net.drain_events()
    assert [type(event) for event in events if isinstance(event, (Landed, Failed, FunctionReturned))] == [
        Failed, FunctionReturned,
    ], "nothing lands, and no note is told"
    assert "set after it ended" not in repr(events) and "set before it ended" not in repr(events)


# --- nothing reads it, and it is no part of the marking -------------------------------------


def ward(noted: bool, handed: list) -> Net:
    """``Triage`` notes each call when ``noted``; ``Admit``'s guard and transition
    function record what they are handed."""

    def triage(call: str, firing: FiringInfo) -> str:
        if noted:
            firing.note(f"a casualty at {call}")
        return call

    def bed_free(patient: str) -> bool:
        handed.append(("guard", patient))
        return True

    def admit(patient: str, **rest) -> str:
        handed.append(("function", patient, sorted(rest)))
        return patient

    return NetOperations.build([
        Place("Calls", str, ["hub 2", "hub 3"]), Place("Waiting", str), Place("Beds", str),
        Transition("Triage", triage, inputs=[Arcs.take("call", "Calls")], outputs=[Arcs.output("out", "Waiting")]),
        Transition("Admit", admit, guard=Guards.function(bed_free), inputs=[Arcs.take("patient", "Waiting")],
                   outputs=[Arcs.output("out", "Beds")]),
    ], template="ward")


def test_a_note_is_read_by_nothing_and_a_save_a_copy_and_a_duplicate_hold_none():
    plain_handed: list = []
    noted_handed: list = []
    plain, noted = ward(False, plain_handed), ward(True, noted_handed)

    async def to_the_end(net: Net) -> list:
        notes = []
        while (firing := await NetOperations.fire(net, wait=True)) is not None:
            assert firing.outcome is not None and firing.outcome.landed
            notes.append(firing.outcome.note)
        return notes

    assert asyncio.run(to_the_end(plain)) == [None] * 4
    assert asyncio.run(to_the_end(noted)) == ["a casualty at hub 2", "a casualty at hub 3", None, None]
    assert noted_handed == plain_handed, "no guard or transition function is handed a note"
    saved = NetJson.save(noted)
    assert saved == NetJson.save(plain), "no part of the marking"
    assert "casualty" not in json.dumps(saved)
    for other in (copy.deepcopy(noted), NestedNets.duplicate(noted)):
        assert NetJson.save(other) == saved
        assert [list(place.tokens) for place in other.places] == [list(place.tokens) for place in plain.places]


# --- the wire ------------------------------------------------------------------------------------


def triage(call: str, firing: FiringInfo) -> str:
    if call != "quiet":
        firing.note(f"a casualty at {call}")
    return call


def admit(patient: str, firing: FiringInfo) -> str:
    firing.note(f"admitted for the {firing.launch_value}")
    return patient


def clinic_net(calls=("hub 2", "quiet"), **settings) -> Net:
    """``Triage`` notes a call unless it is quiet; ``Admit`` waits for its launch and notes
    the value it was launched with. Both transition functions run inline."""
    return NetOperations.build([
        Place("Calls", str, list(calls), port=True),
        Transition("Triage", triage, inputs=[Arcs.take("call", "Calls")], outputs=[Arcs.output("out", "Ward")],
                   inline=True),
        Place("Ward", str),
        Transition("Admit", admit, inputs=[Arcs.take("patient", "Ward")], outputs=[Arcs.output("out", "Beds")],
                   inline=True, waits_for_launch=True),
        Place("Beds", str),
    ], **settings)


@petri_net(name="clinic", controls={"triage": ControlSpec.fire("Triage", "Triage")})
def clinic():
    return clinic_net()


@petri_net(name="town")
def town():
    """A clinic a token carries: a deep step fires inside it."""
    return NetOperations.build([Place("Clinics", Net, [clinic_net(template="Clinic")], nested=True)])


def told(lines, method):
    return [line["params"] for line in lines if line.get("method") == method]


@pytest.mark.asyncio
async def test_landed_and_the_answer_of_fire_carry_the_note_and_leave_the_key_out_when_there_is_none():
    h = Harness(clinic)
    await h.loaded("clinic")
    lines = await h.send("fire", {"transition": "Triage", "wait": True})
    [landed] = told(lines, "landed")
    assert landed["note"] == CASUALTY
    [entry] = result(lines)["firings"]
    assert (entry["status"], entry["note"]) == ("landed", CASUALTY)
    assert entry["produced"] == landed["produced"]
    quiet = await h.send("fire", {"transition": "Triage"})
    [landed] = told(quiet, "landed")
    [entry] = result(quiet)["firings"]
    assert entry["status"] == "landed" and "note" not in landed and "note" not in entry


@pytest.mark.asyncio
async def test_the_answers_of_step_launch_and_press_carry_the_note_of_a_landed_firing():
    h = Harness(clinic)
    await h.loaded("clinic")
    [stepped] = result(await h.send("step", {"wait": True}))["firings"]
    assert (stepped["transition"], stepped["note"]) == ("Triage", CASUALTY)
    [reserved] = result(await h.send("fire", {"transition": "Admit"}))["reserved"]
    assert reserved["transition"] == "Admit"
    lines = await h.send("launch", {"transition": "Admit", "value": "fracture"})
    [launched] = result(lines)["firings"]
    assert (launched["status"], launched["note"]) == ("landed", "admitted for the fracture")
    assert told(lines, "landed")[0]["note"] == "admitted for the fracture"
    pressed = result(await h.send("press", {"control": "triage"}))
    assert pressed["status"] == "pressed"
    [entry] = pressed["firings"]
    assert entry["status"] == "landed" and "note" not in entry, "the quiet call is noted with nothing"


@pytest.mark.asyncio
async def test_a_log_entry_of_a_landed_firing_carries_its_note():
    h = Harness(clinic)
    await h.loaded("clinic")
    await h.send("fire", {"transition": "Triage"})
    await h.send("fire", {"transition": "Triage"})
    entries = result(await h.send("get_log"))["entries"]
    assert [(entry["outcome"], entry.get("note")) for entry in entries] == [("landed", CASUALTY), ("landed", None)]
    assert "note" not in entries[1], "the key is absent when there is none"


@pytest.mark.asyncio
async def test_a_landing_in_a_net_inside_carries_its_note_in_its_nested_line_its_entry_and_its_log_entry():
    h = Harness(town)
    await h.loaded("town")
    lines = await h.send("fire", {"wait": True})
    assert methods(lines)[-1] == "result"
    [landed] = [line["params"]["event"]["params"] for line in lines
                if line.get("method") == "nested" and line["params"]["event"]["method"] == "landed"]
    assert landed["note"] == CASUALTY
    [entry] = result(lines)["firings"]
    assert entry["path"] and entry["nested_id"] and (entry["status"], entry["note"]) == ("landed", CASUALTY)
    [logged] = result(await h.send("get_log"))["entries"]
    assert logged["nested_id"] == entry["nested_id"] and logged["note"] == CASUALTY

