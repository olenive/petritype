"""The shared conformance net ``couriers`` (PROTOCOL.md §11, §13.5): orders are
loaded onto the courier they name, and a call sends that courier out, so that a
transcript shows ``same_key``, the guard that pairs two arcs by a key of each, on
arcs that take.

Its names, places, transitions, keys and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/16_same_key_guard.json``. ``Load`` takes the oldest order whose
courier is there and the courier whose ``name`` is the order's ``courier`` (an arc
paired with the order), passes the order on to ``Loaded`` and puts back into
``Couriers`` a new courier with one more parcel, the newest there; ``Dispatch`` takes the
oldest call whose courier is there and takes the courier the call names (an arc
paired with the call). An order whose courier is not there waits, and the orders
behind it go first.
``Dispatch`` fails for a courier with nothing to carry, and the failed firing
puts back what it took, each token where it was. Each transition declares the arc it pairs on before the
arc paired with it, so its ``consumed`` lists that one first. ``Couriers`` and ``Calls`` are
the net's ports, where a transcript ``inject``s a courier and the calls: every net
not declared exposed is encapsulated, and from outside an encapsulated net takes
tokens only at its ports.
"""

from pydantic import BaseModel

from petritype import Guard, Guards, PassOn, Results, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)


class Courier(BaseModel):
    """A courier, and how many parcels it carries."""

    name: str
    parcels: int


class Order(BaseModel):
    """An item, and the courier it is for."""

    item: str
    courier: str


class Call(BaseModel):
    """A call for a courier to set out."""

    courier: str


class NothingToCarry(Exception):
    """A courier called out with no parcel."""


def load(order: Order, courier: Courier) -> Results:
    """The order is passed on, and the courier it names comes back with one more
    parcel, a new token."""
    return Results(order=PassOn(order), courier=courier.model_copy(update={"parcels": courier.parcels + 1}))


def dispatch(call: Call, courier: Courier) -> PassOn[Courier]:
    """The courier the call names sets out, passed on, unless it has nothing to carry."""
    if courier.parcels == 0:
        raise NothingToCarry(f"{courier.name} has nothing to carry")
    return PassOn(courier)


# The courier whose name is the courier key of the order or the call.
def named_by(arc: str) -> Guard:
    return Guards.same_key((arc, "courier"), ("courier", "name"))


@petri_net(name="couriers", description="Orders are loaded onto the courier they name, and a call sends that courier out")
def couriers() -> Net:
    return NetOperations.build([
        Place("Couriers", Courier, [
            Courier(name="Ada", parcels=0), Courier(name="Ben", parcels=0), Courier(name="Dot", parcels=0),
        ], keys=("name",), port=True),
        Place("Orders", Order, [
            Order(item="Lamp", courier="Cleo"), Order(item="Book", courier="Ben"), Order(item="Kite", courier="Ada"),
        ], keys=("courier",)),
        Place("Calls", Call, keys=("courier",), port=True),
        Place("Loaded", Order),
        Place("On Road", Courier),
        Transition(
            "Load", load, guard=named_by("order"),
            inputs=[Arcs.take("order", "Orders"), Arcs.take("courier", "Couriers")],
            outputs=[Arcs.output("order", "Loaded", passes_on="order"), Arcs.output("courier", "Couriers")],
        ),
        Transition(
            "Dispatch", dispatch, guard=named_by("call"),
            inputs=[Arcs.take("call", "Calls"), Arcs.take("courier", "Couriers")],
            outputs=[Arcs.output("courier", "On Road", passes_on="courier")],
        ),
    ])
