"""A copy of a net is what a save and a restore would give, in a new net.

A deep copy, a shallow copy, ``model_copy``, a duplicate and a pickle give every
token the id a restore of a save of the original gives it, numbered from the
counter as the net's building left it, place by place, oldest first; they count each
transition's launched, and its reserved, as its landed plus failed; they hold what a
restore tells, not what the original had not drained, and no transition landed last;
and a firing reserved or in flight in the original was never made in them. The nets
inside, a subnet and a net a token carries, at any depth, follow the same rule.
"""

import asyncio
import copy
import dataclasses
import pickle
import threading

import pytest

from petritype import (
    Arcs, Filters, FiringCounts, Net, NestedNets, NetJson, NetOperations, Place, Port, SubnetPlace, Templates,
    Transition,
)
from petritype.core.events import Nested, Resynced


class Gate:
    """Transition functions on threads that wait until the test opens the gate; each
    entry is counted, so the test knows how many are in flight. The transition
    function is a plain function, which a copy of a net shares."""

    def __init__(self) -> None:
        self.entered = threading.Semaphore(0)
        self.open = threading.Event()
        entered, opened = self.entered, self.open

        def function(n: int) -> int:
            entered.release()
            assert opened.wait(5), "the test never opened the gate"
            return n * 2

        self.function = function

    def entries(self, count: int) -> None:
        for _ in range(count):
            assert self.entered.acquire(timeout=5), "a transition function never started"


def double(n: int) -> int:
    return n * 2


def upper(order: str) -> str:
    return order.upper()


def same(order: str) -> str:
    return order


def is_two(n: int) -> bool:
    return n == 2


@pytest.fixture
def templates():
    """Register templates for the test, each forgotten after it."""
    names: list[str] = []

    def register(name: str, factory) -> None:
        Templates.register(name, factory)
        names.append(name)

    yield register
    for name in names:
        Templates.forget(name)


def told(event):
    """``event`` with the id of the net inside it left out, which a copy and a restore
    mint each for itself."""
    if isinstance(event, Nested):
        return dataclasses.replace(event, nested_id=0, event=told(event.event))
    return event


def reading(net: Net) -> dict:
    """What the rule compares, at every depth: each place's token ids and the nets its
    tokens are, each subnet, the next id, each transition's counts, the switches, the
    transition that landed last and what the net has to drain."""
    places: dict = {}
    for place in net.places:
        if isinstance(place, SubnetPlace):
            places[place.name] = reading(place.subnet)
        else:
            places[place.name] = (place.token_ids, [reading(token) for token in place.tokens if isinstance(token, Net)])
    return {
        "places": places, "next id": net.next_token_id, "counts": FiringCounts.by_transition(net),
        "switched off": net.switched_off, "last landed": net.last_landed,
        "events": [told(event) for event in net.drain_events()],
    }


def register_world(templates, function) -> None:
    """``World``: a reservation, a transition function on ``Inbox``, a subnet ``Level``
    whose port the transition function ``Leave`` takes from, and carried crates, in
    ``World`` and in ``Level``. Each factory puts a token after building, as a factory
    may: a restore's numbering starts after it."""
    def crate() -> Net:
        return NetOperations.build([
            Place("Todo", int, [1, 2]), Place("Done", int),
            Transition("Work", function, inputs=[Arcs.take("n", "Todo")], outputs=[Arcs.output("out", "Done")]),
        ], template="Copied Crate", record_events=True)

    def level() -> Net:
        return NetOperations.build([
            Place("Lobby", int, [1, 2, 3], port=True), Place("Arena", int),
            Place("Boxes", Net, [Templates.build("Copied Crate")], nested=True, stepping="passive"),
        ], template="Copied Level", record_events=True)

    def world() -> Net:
        net = NetOperations.build([
            Place("Orders", str, ["a", "b", "c"]), Place("Approved", str), Place("Filed", str),
            Transition("Approve", upper, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                       waits_for_launch=True, inline=True),
            Transition("File", same, inputs=[Arcs.take("order", "Approved")], outputs=[Arcs.output("out", "Filed")]),
            Place("Inbox", int, [1, 2, 3, 4]), Place("Out", int),
            Transition("Double", function, inputs=[Arcs.take("n", "Inbox")], outputs=[Arcs.output("out", "Out")]),
            SubnetPlace("Level", Templates.build("Copied Level")), Place("Gone", int),
            Transition("Leave", function, inputs=[Arcs.take("n", Port("Level", "Lobby"), filter=Filters.function(is_two))],
                       outputs=[Arcs.output("out", "Gone")]),
            Place("Crates", Net, [Templates.build("Copied Crate")], nested=True, stepping="passive"),
        ], template="Copied World", exposed=True)
        NestedNets.put(net, "Inbox", [9])
        NestedNets.put(net, Port("Level", "Lobby"), [7])
        net.record_events = True  # what its building did is not in its log, nor in a restore's
        return net

    templates("Copied Crate", crate)
    templates("Copied Level", level)
    templates("Copied World", world)


async def cancel_a_reservation_and_reserve_again(net: Net) -> None:
    """A reservation cancelled before its launch, counted failed and never launched,
    and a reservation left in place."""
    await NetOperations.fire(net, "Approve")
    await NetOperations.cancel_in_flight(net)
    assert FiringCounts.of_transition(net, "Approve").model_dump() == {
        "reserved": 1, "launched": 0, "landed": 0, "failed": 1,
    }
    await NetOperations.fire(net, "Approve")


async def land(*nets: Net) -> None:
    for net in nets:
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)


def test_a_copy_equals_a_restore_of_a_save_in_marking_ids_counts_and_switches(templates):
    gate = Gate()
    register_world(templates, gate.function)
    world = Templates.build("Copied World")
    [crate] = world.place("Crates").tokens
    [boxed] = world.subnet("Level").place("Boxes").tokens

    async def go():
        gate.open.set()
        await NetOperations.fire(world, "Double", wait=True)
        await NetOperations.fire(boxed, "Work", wait=True)
        await cancel_a_reservation_and_reserve_again(world)
        NestedNets.put(world, "Inbox", [5])
        NetOperations.switch_off(world, "File")
        gate.open.clear()
        await NetOperations.fire(world, "Double")
        await NetOperations.fire(world, "Leave")
        await NetOperations.fire(crate, "Work")
        gate.entries(3)
        assert NetOperations.firings_reserved(world) and NetOperations.firings_in_flight(world)

        restored = NetJson.restore(NetJson.save(world))
        expected = reading(restored)
        assert expected["counts"]["Approve"].model_dump() == {"reserved": 1, "launched": 1, "landed": 0, "failed": 1}
        assert world.last_landed == "Double" and expected["last landed"] is None
        assert world._events and expected["events"][0] == Resynced("Orders"), "a restore tells its load, afresh"
        assert any(isinstance(event, Nested) for event in expected["events"]), "its subnet's load too"
        assert expected["places"]["Orders"][0] != world.place("Orders").token_ids, "a restore numbers afresh"
        for copied in (copy.deepcopy(world), copy.copy(world), world.model_copy(), NestedNets.duplicate(world)):
            assert copied.export_marking() == restored.export_marking()
            assert reading(copied) == expected
            assert NetOperations.firings_reserved(copied) == () and NetOperations.firings_in_flight(copied) == ()
        assert world.place("Orders").tokens == ["b", "c"] and world.place("Inbox").tokens == [3, 4, 9, 5]

        gate.open.set()
        await land(world, crate)

    asyncio.run(go())


@pytest.mark.parametrize("reserved", [False, True], ids=["nothing reserved", "a reservation left"])
def test_a_pickle_round_trip_equals_a_restore_of_a_save(templates, reserved):
    """The transition functions are module functions, which a pickle can name. With
    a reservation left, the pickle is of the net's copy; with none, of the net
    itself."""
    register_world(templates, double)
    world = Templates.build("Copied World")
    [boxed] = world.subnet("Level").place("Boxes").tokens

    async def go():
        await NetOperations.fire(world, "Double", wait=True)
        await NetOperations.fire(boxed, "Work", wait=True)
        await cancel_a_reservation_and_reserve_again(world)
        if not reserved:
            await NetOperations.launch(world, "Approve", wait=True)
        NestedNets.put(world, "Inbox", [5])
        NetOperations.switch_off(world, "File")

    asyncio.run(go())
    restored = NetJson.restore(NetJson.save(world))
    loaded = pickle.loads(pickle.dumps(world))
    assert loaded.export_marking() == restored.export_marking()
    assert reading(loaded) == reading(restored)
    assert NetOperations.firings_reserved(loaded) == ()
