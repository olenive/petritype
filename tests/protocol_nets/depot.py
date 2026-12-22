"""The shared conformance net ``depot`` (PROTOCOL.md §11, §13): filters as
functions, a key with a fraction and a key that may be absent, and binding
functions, so that the transcripts show every filter's form on the wire, each
change what is enabled, and what a binding function chooses.

Parcels arrive at ``Dock``. ``weigh_heavy`` sends one heavier than the net
parameter ``limit`` to ``Heavy``; ``weigh_light`` one at most ``limit`` that has
a courier to ``Light``; ``hold`` one at most ``limit`` without a courier to
``Held``. ``lift`` lifts the two heaviest of ``Heavy`` onto ``Crane``, a filter
over all; ``load_van`` loads every parcel of ``Light`` for the zone ``home``,
two at least, into ``Van``; ``load_truck`` loads one for another zone into
``Truck`` while no rush parcel, of zone 7 or 9, waits at ``Dock``; and
``claim`` sends a held parcel of an even zone to ``Claimed``. Each of these
passes its parcels on (``PassOn``). ``Crane`` holds five parcels at most, so once it is
nearly full ``lift`` lifts no more than there is room for, leaving the rest, and
once it is full ``lift`` is held back. Where several stations could work, the one declared
last goes first (``tie_break="last_declared"``), so that a parcel goes as far as it
can before the next is weighed.

The transitions declared after them show binding functions, and functions that
fail, each on places empty at load. ``pick`` takes a pallet from ``Pallets``,
which the engine picks, and the two parcels of ``Shelf`` that its binding
function ``heaviest_pair`` picks for it, the heaviest two of the pallet's zone,
and passes them on to ``Picked``. Its guard ``light_enough`` turns down a pair
heavier than the pallet carries, and the search goes on to the next pallet, for
which the function is asked again. ``scan`` reads a parcel of ``Shelf``, waits
for its launch and puts nothing anywhere; meanwhile that parcel is no candidate
for ``pick``. ``consolidate`` takes a booking from ``Bookings`` and passes the
parcels of ``North Bay`` and ``South Bay`` on to ``Trailer``, which holds four,
sharing its room evenly between the two bays (``BindingFunctions.even_shares``).
``send_back`` passes a parcel from ``Returns`` back to ``Dock`` once its guard
``labelled`` has read its label. Zone 0 marks a label never read:
``heaviest_pair`` and ``labelled`` raise for such a parcel.

Its names, places, transitions, keys and parameters match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/23_filters_and_optional_keys.json`` and
``32_a_binding_function.json``. Each place the transcripts write into from outside is a port.
"""

from typing import Optional

from pydantic import BaseModel

from petritype import BindingFunctions, Candidates, Guards, PassOn, Results, petri_net
from petritype.core.filters import Filters, Parameter
from petritype.core.net_components import Arcs, Net, NetOperations, Place, Transition


class Parcel(BaseModel):
    """A parcel: its id, its weight, its zone and its courier, which it may lack."""

    id: str
    weight: float
    zone: int
    courier: Optional[str] = None


class Pallet(BaseModel):
    """A pallet: its id, the zone it goes to and the most weight it carries."""

    id: str
    zone: int
    carries: float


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


def zone_of(parcel: Parcel) -> int:
    """The zone on the parcel's label; zone 0 marks a label never read, and asking
    for it raises."""
    if parcel.zone == 0:
        raise ValueError(f"the label of parcel {parcel.id} was never read")
    return parcel.zone


def heaviest_pair(parcels: Candidates[Parcel], pallet: Pallet) -> Optional[dict[str, list[Parcel]]]:
    """The binding function of ``pick``: of the parcels on the shelf, the heaviest
    two of the pallet's zone, a tie going to the older parcel, or nothing where fewer
    than two are of its zone. It reads every parcel's zone, so a parcel whose label
    was never read makes it raise."""
    ours = [parcel for parcel in parcels if zone_of(parcel) == pallet.zone]
    if len(ours) < 2:
        return None
    return {"parcels": sorted(ours, key=lambda parcel: -parcel.weight)[:2]}


def light_enough(parcels: list[Parcel], pallet: Pallet) -> bool:
    """The guard of ``pick``: the parcels weigh no more together than the pallet
    carries."""
    return sum(parcel.weight for parcel in parcels) <= pallet.carries


def pick(parcels: list[Parcel], pallet: Pallet) -> list[PassOn[Parcel]]:
    """The two parcels picked for the pallet, passed on; the pallet is used up."""
    return [PassOn(parcel) for parcel in parcels]


def scan(parcel: Parcel) -> None:
    """The parcel on the shelf, scanned: nothing is put anywhere."""
    return None


def consolidate(booking: str, north: list[Parcel], south: list[Parcel]) -> Results:
    """The parcels shared out from both bays, passed on to the trailer; the booking
    is used up."""
    return Results(
        from_north=[PassOn(parcel) for parcel in north], from_south=[PassOn(parcel) for parcel in south],
    )


def labelled(parcel: Parcel) -> bool:
    """The guard of ``send_back``: a returned parcel goes back to the dock once its
    label is read, which raises for a label never read."""
    return zone_of(parcel) > 0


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
        Place("Shelf", Parcel, port=True),
        Place("Pallets", Pallet, port=True),
        Place("Picked", Parcel),
        Place("North Bay", Parcel, port=True),
        Place("South Bay", Parcel, port=True),
        Place("Bookings", str, port=True),
        Place("Trailer", Parcel, capacity=4),
        Place("Returns", Parcel, port=True),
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
        Transition(
            "pick", pick,
            binding_function=BindingFunctions.function(heaviest_pair),
            guard=Guards.function(light_enough),
            inputs=[Arcs.take("parcels", "Shelf", list_of=2), Arcs.take("pallet", "Pallets")],
            outputs=[Arcs.output("picked", "Picked", passes_on="parcels")],
        ),
        Transition("scan", scan, inputs=[Arcs.read("parcel", "Shelf")], waits_for_launch=True),
        Transition(
            "consolidate", consolidate,
            binding_function=BindingFunctions.even_shares(),
            inputs=[
                Arcs.take("booking", "Bookings"),
                Arcs.take("north", "North Bay", list_of="all"),
                Arcs.take("south", "South Bay", list_of="all"),
            ],
            outputs=[
                Arcs.output("from_north", "Trailer", passes_on="north"),
                Arcs.output("from_south", "Trailer", passes_on="south"),
            ],
        ),
        Transition(
            "send_back", pass_on,
            guard=Guards.function(labelled),
            inputs=[Arcs.take("parcel", "Returns")],
            outputs=[Arcs.output("back", "Dock", passes_on="parcel")],
        ),
    ], params={"limit": 20.0, "home": 1}, tie_break="last_declared")
