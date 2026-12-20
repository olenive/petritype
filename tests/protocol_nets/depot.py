"""The shared conformance net ``depot`` (PROTOCOL.md §11, §13): filters as
functions, a key with a fraction and a key that may be absent, so that a
transcript shows every filter's form on the wire and each change what is enabled.

Parcels arrive at ``Dock``. ``weigh_heavy`` sends one heavier than the net
parameter ``limit`` to ``Heavy``; ``weigh_light`` one at most ``limit`` that has
a courier to ``Light``; ``hold`` one at most ``limit`` without a courier to
``Held``. ``lift`` lifts the two heaviest of ``Heavy`` onto ``Crane``, a filter
over all; ``load_van`` loads every parcel of ``Light`` for the zone ``home``,
two at least, into ``Van``; ``load_truck`` loads one for another zone into
``Truck`` while no rush parcel, of zone 7 or 9, waits at ``Dock``; and
``claim`` sends a held parcel of an even zone to ``Claimed``. Every transition function
passes its parcels on (``PassOn``). ``Crane`` holds five parcels at most, so once it is
nearly full ``lift`` lifts no more than there is room for, leaving the rest, and
once it is full ``lift`` is held back. Where several stations could work, the one declared
last goes first (``tie_break="last_declared"``), so that a parcel goes as far as it
can before the next is weighed.

Its names, places, transitions, keys and parameters match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/23_filters_and_optional_keys.json``. ``Dock``, where the
transcript writes from outside, is the net's one port.
"""

from typing import Optional

from pydantic import BaseModel

from petritype import PassOn, petri_net
from petritype.core.filters import Filters, Parameter
from petritype.core.net_components import Arcs, Net, NetOperations, Place, Transition


class Parcel(BaseModel):
    """A parcel: its id, its weight, its zone and its courier, which it may lack."""

    id: str
    weight: float
    zone: int
    courier: Optional[str] = None


KEYS = ("weight", "zone", "courier")


def two_heaviest(parcels: list[Parcel]) -> list[Parcel]:
    """The two parcels of greatest weight, all of them if fewer, a tie going to
    the older parcel."""
    return sorted(parcels, key=lambda parcel: -parcel.weight)[:2]


def even_zone(parcel: Parcel) -> bool:
    """A parcel whose zone is an even number."""
    return parcel.zone % 2 == 0


def pass_on(parcel: Parcel) -> PassOn[Parcel]:
    """The parcel, passed on."""
    return PassOn(parcel)


def pass_on_each(parcels: list[Parcel]) -> list[PassOn[Parcel]]:
    """Each parcel, passed on."""
    return [PassOn(parcel) for parcel in parcels]


@petri_net(name="depot", description="Parcels are weighed, held, lifted and loaded by their keys")
def depot() -> Net:
    limit = Parameter("limit")
    return NetOperations.build([
        Place("Dock", Parcel, keys=KEYS, port=True),
        Place("Heavy", Parcel, keys=KEYS),
        Place("Light", Parcel, keys=KEYS),
        Place("Held", Parcel, keys=KEYS),
        Place("Crane", Parcel, capacity=5),
        Place("Van", Parcel),
        Place("Truck", Parcel),
        Place("Claimed", Parcel),
        Transition(
            "weigh_heavy", pass_on,
            inputs=[Arcs.take("parcel", "Dock", filter=Filters.greater_than("weight", limit))],
            outputs=[Arcs.output("heavy", "Heavy", passes_on="parcel")],
        ),
        Transition(
            "weigh_light", pass_on,
            inputs=[Arcs.take("parcel", "Dock", filter=Filters.all_of(
                Filters.at_most("weight", limit), Filters.present("courier"),
            ))],
            outputs=[Arcs.output("light", "Light", passes_on="parcel")],
        ),
        Transition(
            "hold", pass_on,
            inputs=[Arcs.take("parcel", "Dock", filter=Filters.all_of(
                Filters.at_most("weight", limit), Filters.absent("courier"),
            ))],
            outputs=[Arcs.output("held", "Held", passes_on="parcel")],
        ),
        Transition(
            "lift", pass_on_each,
            inputs=[Arcs.take("parcels", "Heavy", list_of="all", at_least=1, filter=Filters.over_all(two_heaviest))],
            outputs=[Arcs.output("lifted", "Crane", passes_on="parcels")],
        ),
        Transition(
            "load_van", pass_on_each,
            inputs=[Arcs.take("parcels", "Light", list_of="all", at_least=2,
                              filter=Filters.equal("zone", Parameter("home")))],
            outputs=[Arcs.output("loaded", "Van", passes_on="parcels")],
        ),
        Transition(
            "load_truck", pass_on,
            inputs=[
                Arcs.take("parcel", "Light", filter=Filters.not_equal("zone", Parameter("home"))),
                Arcs.inhibit("rush", "Dock", filter=Filters.one_of("zone", [7, 9])),
            ],
            outputs=[Arcs.output("loaded", "Truck", passes_on="parcel")],
        ),
        Transition(
            "claim", pass_on,
            inputs=[Arcs.take("parcel", "Held", filter=Filters.function(even_zone))],
            outputs=[Arcs.output("claimed", "Claimed", passes_on="parcel")],
        ),
    ], params={"limit": 20.0, "home": 1}, tie_break="last_declared")
