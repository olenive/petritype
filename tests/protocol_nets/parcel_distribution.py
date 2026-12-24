"""The shared conformance net ``parcel-distribution`` (PROTOCOL.md §11).

A twin of the Rust net ``petritype-rs/petritype/examples/parcel_distribution/net.rs``.
It is finite and deterministic, since a transcript has to be reproducible. Place names,
transition names, seeds, arcs with their names and the deferral rule are the same in
both, so that a transcript recorded against either runtime replays against the other.

``Receiving -Sort-> Sorting -Stage-> Staging Area -Dispatch Truck-> Dispatched``,
seeded with seven parcels. ``Receiving`` is a port, where parcels arrive from
outside: a transcript ``inject``s one there, which lands only at a port of an
encapsulated net. ``Dispatch Truck`` takes the whole platform at once (a reset arc
with a least of 2) and writes the parcels it leaves behind back to it (``left``);
every fourth parcel misses its first truck. ``Dispatch Last Truck``, the same
transition function and arcs with a least of 1, takes what is left once nothing more is
coming: inhibitor arcs on ``Receiving`` and ``Sorting`` hold it back while either holds
a parcel. Parcel 4, left behind alone, goes on the last truck.

``Parcel`` is a pydantic model, so every place is ``serializable`` (the Rust
side needs ``Serialize``/``Deserialize`` on its ``Parcel`` and every place
marked ``serializable`` to agree).
"""

from pydantic import BaseModel

from petritype import PassOn, Results, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)


class Parcel(BaseModel):
    """A parcel, and how many trucks have already gone without it."""

    id: int
    deferrals: int = 0


def sort(parcel: Parcel) -> PassOn[Parcel]:
    return PassOn(parcel)


def stage(parcel: Parcel) -> PassOn[Parcel]:
    return PassOn(parcel)


def dispatch_truck(parcels: list[Parcel]) -> Results:
    """``dispatched`` leaves on the truck, passed on as it is, ``left`` waits for
    the next one. Every fourth parcel misses its first truck, and is counted as deferred: a
    changed parcel, so a new token."""
    gone, left = [], []
    for parcel in parcels:
        if parcel.id % 4 == 0 and parcel.deferrals == 0:
            left.append(parcel.model_copy(update={"deferrals": parcel.deferrals + 1}))
        else:
            gone.append(PassOn(parcel))
    return Results(dispatched=gone, left=left)


@petri_net(name="parcel-distribution", description="Sort, stage and dispatch parcels")
def parcel_distribution() -> Net:
    return NetOperations.build([
        Place("Receiving", Parcel, [Parcel(id=i) for i in range(1, 8)], port=True),
        Place("Sorting", Parcel),
        Place("Staging Area", Parcel),
        Place("Dispatched", Parcel),
        Transition(
            "Sort", sort,
            inputs=[Arcs.take("parcel", "Receiving")],
            outputs=[Arcs.output("parcel", "Sorting", passes_on="parcel")],
        ),
        Transition(
            "Stage", stage,
            inputs=[Arcs.take("parcel", "Sorting")],
            outputs=[Arcs.output("parcel", "Staging Area", passes_on="parcel")],
        ),
        Transition(
            "Dispatch Truck", dispatch_truck,
            inputs=[Arcs.take("parcels", "Staging Area", list_of="all", at_least=2)],
            outputs=[
                Arcs.output("dispatched", "Dispatched", passes_on="parcels", at_least=0),
                Arcs.output("left", "Staging Area", at_most=Arcs.as_many_as("parcels")),
            ],
        ),
        Transition(
            "Dispatch Last Truck", dispatch_truck,
            inputs=[
                Arcs.take("parcels", "Staging Area", list_of="all", at_least=1),
                Arcs.inhibit("receiving", "Receiving"),
                Arcs.inhibit("sorting", "Sorting"),
            ],
            outputs=[
                Arcs.output("dispatched", "Dispatched", passes_on="parcels", at_least=0),
                Arcs.output("left", "Staging Area", at_most=Arcs.as_many_as("parcels")),
            ],
        ),
    ])
