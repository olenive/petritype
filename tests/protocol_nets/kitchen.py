"""The shared conformance net ``kitchen`` (PROTOCOL.md §11, §5.1): inhibitor arcs,
weights and leasts, so that a transcript shows each of them change whether its
transition is enabled.

``Cook`` takes three eggs, reads two recipes and is held back by a sign in
``Closed``, which ``Open`` takes down. ``Serve Routine`` takes a routine order
while fewer than two urgent orders wait in the same place, and ``Serve Urgent``
takes an urgent one. ``Clear Crates`` takes every crate once two stand,
``Compost`` every scrap that is food once there is one, and ``Brief Staff``
takes a notice and reads every member of staff once there is one. Every body
writes one line into ``Log``. The kitchen's selector, ``prefer_urgent``, serves an
urgent order whenever that is one of the things it could do, and otherwise does the
first declared.

Its names, places, transitions, keys and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/22_inhibitor_arcs_and_weights.json``. Each place the transcript
writes into from outside is a port.
"""

from pydantic import BaseModel

from petritype import Selectors, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.filters import Filter, Filters


class Order(BaseModel):
    """An order for a dish, ``"urgent"`` or ``"routine"``."""

    dish: str
    priority: str


class Scrap(BaseModel):
    """A scrap of something, of a kind: ``"food"`` or anything else."""

    name: str
    kind: str


def priority(name: str) -> Filter:
    return Filters.equal("priority", name)


FOOD = Filters.equal("kind", "food")


def open_kitchen(sign: str) -> str:
    """The sign taken down."""
    return f"{sign} sign taken down"


def cook(eggs: list[str], recipes: list[str]) -> str:
    """An omelette of the eggs, oldest first, by the recipes."""
    return f"omelette of {', '.join(eggs)} by {' and '.join(recipes)}"


def serve(order: Order) -> str:
    """The dish ordered."""
    return f"{order.dish} served"


def clear_crates(crates: list[str]) -> str:
    """How many crates were stacked."""
    return f"{len(crates)} crates stacked"


def compost(food: list[Scrap]) -> str:
    """The food composted, oldest first."""
    return "composted " + ", ".join(scrap.name for scrap in food)


def brief_staff(notice: str, staff: list[str]) -> str:
    """The notice read to the staff, oldest first."""
    return f"{notice} read to {', '.join(staff)}"


def prefer_urgent(names: list[str]) -> str:
    """``Serve Urgent`` when it is offered, else the first offered."""
    return "Serve Urgent" if "Serve Urgent" in names else names[0]


@petri_net(name="kitchen", description="A kitchen waits for enough eggs, crates and staff, and for fewer urgent orders")
def kitchen() -> Net:
    return NetOperations.build([
        Place("Closed", str, port=True),
        Place("Eggs", str, ["egg 1", "egg 2"], port=True),
        Place("Recipes", str, ["Basque"], port=True),
        Place("Orders", Order, [Order(dish="toast", priority="routine"), Order(dish="soup", priority="urgent")],
              keys=("priority",), port=True),
        Place("Crates", str, ["crate 1"], port=True),
        Place("Scraps", Scrap, [Scrap(name="wrapper", kind="plastic")], keys=("kind",), port=True),
        Place("Notices", str, ["fire drill"]),
        Place("Staff", str, port=True),
        Place("Log", str),
        Transition(
            "Open", open_kitchen,
            inputs=[Arcs.take("sign", "Closed")],
            outputs=[Arcs.output("opening", "Log")],
        ),
        Transition(
            "Cook", cook,
            inputs=[
                Arcs.take("eggs", "Eggs", list_of=3),
                Arcs.read("recipes", "Recipes", list_of=2),
                Arcs.inhibit("closed", "Closed"),
            ],
            outputs=[Arcs.output("omelette", "Log")],
        ),
        Transition(
            "Serve Routine", serve,
            inputs=[
                Arcs.take("order", "Orders", filter=priority("routine")),
                Arcs.inhibit("urgent", "Orders", count=2, filter=priority("urgent")),
            ],
            outputs=[Arcs.output("meal", "Log")],
        ),
        Transition(
            "Serve Urgent", serve,
            inputs=[Arcs.take("order", "Orders", filter=priority("urgent"))],
            outputs=[Arcs.output("meal", "Log")],
        ),
        Transition(
            "Clear Crates", clear_crates,
            inputs=[Arcs.take("crates", "Crates", list_of="all", at_least=2)],
            outputs=[Arcs.output("stack", "Log")],
        ),
        Transition(
            "Compost", compost,
            inputs=[Arcs.take("food", "Scraps", list_of="all", at_least=1, filter=FOOD)],
            outputs=[Arcs.output("compost", "Log")],
        ),
        Transition(
            "Brief Staff", brief_staff,
            inputs=[Arcs.take("notice", "Notices"), Arcs.read("staff", "Staff", list_of="all", at_least=1)],
            outputs=[Arcs.output("briefing", "Log")],
        ),
    ], transition_selector=Selectors.function(prefer_urgent))
