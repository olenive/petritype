"""The shared conformance net ``cellar`` (PROTOCOL.md §11, §12.7, §13): bottles
on a rack in a cellar, a subnet place whose one port the house reaches from
outside, so that a transcript shows a port's tokens read, changed and filtered
by the net around the subnet.

Its names, places, transition, key, template and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/13_ports_from_outside.json``. A ``Bottle`` is ``{name,
years}``, and every place of bottles declares one key, ``years``. The house
keeps one bottle on its ``Table`` and reaches the cellar's ``Rack``, its port,
through ``Age``, which takes the bottle at the front of the rack and puts back a
new bottle a year older, the newest in the rack. Its ``Inspect``, declared after ``Age``,
reads the bottle at the front of the rack through the port and waits for its launch
(``waits_for_launch``): reserved, it holds the bottle it reads, which the cellar then
shows held by the house's firing; launched, it ends, putting nothing anywhere. The
cellar's net has no transition of its own, so a fire that leaves the choice to it always comes to ``Age`` while
the rack holds a bottle. The house is
declared exposed. Every net not declared exposed is encapsulated, and an encapsulated
net refuses a write from outside at the pair of a subnet's port and at any place of a
net inside it, the cellar's port included, however it is addressed. Exposed, the house
lets the transcript bring a bottle into the rack with an ``inject`` by the pair on the
house, and the cellar, which is encapsulated, takes it at ``Rack`` because ``Rack`` is
its port.

The cellar's net is stamped with the template name ``Cellar`` by
``build(template=...)`` and not registered by that name: nothing in the protocol
rebuilds a subnet by its template's name (§12.5).
"""

from pydantic import BaseModel

from petritype import petri_net
from petritype.core.events import Port
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)


class Bottle(BaseModel):
    """A bottle, and how many years it has aged."""

    name: str
    years: int


KEYS = ("years",)


def age(bottle: Bottle) -> Bottle:
    """The bottle at the front of the rack, a year older: a new token, back in the rack."""
    return bottle.model_copy(update={"years": bottle.years + 1})


def inspect(bottle: Bottle) -> None:
    """The bottle at the front of the rack, looked at: nothing is put anywhere."""
    return None


def cellar() -> Net:
    """The ``Cellar`` template: one place, ``Rack``, its port, holding one bottle,
    ``{"name": "Rioja", "years": 0}``, and no transition. No parameters."""
    return NetOperations.build([
        Place("Rack", Bottle, [Bottle(name="Rioja", years=0)], keys=KEYS, port=True),
    ], template="Cellar")


@petri_net(name="cellar", description="Bottles age on a rack in a cellar that the house reaches through its port")
def house() -> Net:
    return NetOperations.build([
        Place("Table", Bottle, [Bottle(name="Claret", years=4)], keys=KEYS),
        SubnetPlace("Cellar", cellar()),
        Transition(
            "Age", age,
            inputs=[Arcs.take("bottle", Port("Cellar", "Rack"))],
            outputs=[Arcs.output("bottle", Port("Cellar", "Rack"))],
        ),
        Transition("Inspect", inspect, inputs=[Arcs.read("bottle", Port("Cellar", "Rack"))], waits_for_launch=True),
    ], exposed=True)
