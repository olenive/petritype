"""A copy of a net keeps the keys a restore of its save gives (rules/from-outside.md 15):
where a firing under way in a net a token carries, at any depth, was never made in the
copy, its token is back there, and the token's keys, which read the nets it carries, are
those of that state (rules/nets-and-tokens.md 9).

The functions are module functions, which a pickle can name."""

import asyncio
import copy
import pickle

import pytest

from petritype import (
    Arcs, Filters, Key, Net, NestedNets, NetJson, NetOperations, Place, Port, SubnetPlace, Templates, Transition,
)
from petritype.core.keys import Query


def seat(person: int) -> int:
    return person


def sail(boat: Net) -> Net:
    return boat


def at_the_cabins_door(cabin: Net) -> int:
    return len(cabin.place("Door").tokens)


def at_the_ferrys_door(ferry: Net) -> int:
    return at_the_cabins_door(ferry.place("Deck").tokens[0])


def at_the_trams_door(tram: Net) -> int:
    return at_the_cabins_door(tram.subnet("Car"))


def boarding(place: str, door) -> Transition:
    return Transition(
        "Sit", seat, inputs=[Arcs.take("person", door)], outputs=[Arcs.output("person", place)], waits_for_launch=True,
        inline=True,
    )


def cabin() -> Net:
    """One person at the door, whom ``Sit`` takes as it is reserved."""
    return NetOperations.build([
        Place("Door", int, [1], port=True), Place("Seats", int), boarding("Seats", "Door"),
    ], template="Keyed Cabin")


def ferry() -> Net:
    return NetOperations.build([
        Place("Deck", Net, [Templates.build("Keyed Cabin")], nested=True),
    ], template="Keyed Ferry")


def tram() -> Net:
    return NetOperations.build([
        SubnetPlace("Car", Templates.build("Keyed Cabin")), Place("Aisle", int), boarding("Aisle", Port("Car", "Door")),
    ], template="Keyed Tram")


CARRIED = {
    "in the net carried": ("Keyed Cabin", at_the_cabins_door, lambda cabin: cabin),
    "in a net the net carried carries": ("Keyed Ferry", at_the_ferrys_door, lambda ferry: ferry.place("Deck").tokens[0]),
    "in a subnet of the net carried": ("Keyed Tram", at_the_trams_door, lambda tram: tram.subnet("Car")),
    "at a port, in the net carried": ("Keyed Tram", at_the_trams_door, lambda tram: tram),
}
COPIES = {
    "a deep copy": copy.deepcopy, "a shallow copy": copy.copy, "model_copy": lambda net: net.model_copy(),
    "a duplicate": NestedNets.duplicate, "a pickle": lambda net: pickle.loads(pickle.dumps(net)),
}


@pytest.fixture
def harbour():
    """Builds a harbour where one net of a template lies at the berth, keyed by who waits at
    its door."""
    for name, factory in (("Keyed Cabin", cabin), ("Keyed Ferry", ferry), ("Keyed Tram", tram)):
        Templates.register(name, factory)

    def build(template: str, at_the_door) -> Net:
        def factory() -> Net:
            return NetOperations.build([
                Place("Berth", Net, [Templates.build(template)], nested=True, stepping="passive",
                      keys={"waiting": Key(at_the_door, kind=int)}),
                Place("Sea", Net, nested=True, stepping="passive"),
                Transition("Sail", sail, inputs=[Arcs.take("boat", "Berth", filter=Filters.equal("waiting", 1))],
                           outputs=[Arcs.output("boat", "Sea")], waits_for_launch=True, inline=True),
            ], template="Keyed Harbour")

        Templates.register("Keyed Harbour", factory)
        return Templates.build("Keyed Harbour")

    yield build
    for name in ("Keyed Cabin", "Keyed Ferry", "Keyed Tram", "Keyed Harbour"):
        Templates.forget(name)


@pytest.mark.parametrize("how", COPIES)
@pytest.mark.parametrize("where", CARRIED)
def test_a_key_reads_the_net_as_the_copy_has_it(harbour, where: str, how: str):
    template, at_the_door, busy = CARRIED[where]
    net = harbour(template, at_the_door)

    async def go() -> None:
        await NetOperations.fire(busy(net.place("Berth").tokens[0]), "Sit")
        assert Query.distinct(net, "waiting") == [0], "the firing reserved has taken the one at the door"
        restored = NetJson.restore(NetJson.save(net))
        copied = COPIES[how](net)
        assert Query.distinct(restored, "waiting") == [1]
        assert Query.distinct(copied, "waiting") == [1]
        assert copied.export_marking() == restored.export_marking()
        assert await NetOperations.fire(copied, "Sail") is not None, "its filter reads the key"
        assert Query.distinct(net, "waiting") == [0]

    asyncio.run(go())
