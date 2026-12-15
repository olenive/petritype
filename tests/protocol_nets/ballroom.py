"""The shared conformance net ``ballroom`` (PROTOCOL.md §11, §5.1, §13.5): two
consuming arcs of one transition on one place, in two forms, so that a
transcript shows the order of a topology's arcs that readers may rely on.

``Dance`` takes a lady and a gentleman from one ``Floor`` through two keyed
arcs that differ only in their filter, the lady's declared first, so that its
``consumed`` names the lady first although a gentleman stood before her.
``Form a Set`` takes two couples from ``Couples`` through two plain take arcs,
two entries of the topology equal in every field. ``Form a Set`` is declared
first, so that a set forms as soon as two couples stand. ``Dance`` fails for a
gentleman named Fred, and the failed firing puts back what it took, as every
failed firing does.

Its names, places, transitions, keys and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/20_arc_order.json``, which steps it, and
``21_arc_order_running.json``, which runs it. Nothing is written from outside,
so the net has no port.
"""

from pydantic import BaseModel

from petritype import petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.filters import Filter, Filters


class Dancer(BaseModel):
    """A dancer, and whether a lady or a gentleman."""

    name: str
    role: str


class TwoLeftFeet(Exception):
    """A gentleman who cannot dance."""


def form_a_set(first: str, second: str) -> str:
    """Two couples, in the order taken."""
    return f"{first} with {second}"


def dance(lady: Dancer, gentleman: Dancer) -> str:
    """A couple, the lady named first, unless the gentleman is Fred."""
    if gentleman.name == "Fred":
        raise TwoLeftFeet(f"{gentleman.name} treads on {lady.name}'s toes")
    return f"{lady.name} and {gentleman.name}"


def role(name: str) -> Filter:
    return Filters.equal("role", name)


SEED = (("Ben", "gentleman"), ("Ada", "lady"), ("Dan", "gentleman"), ("Cleo", "lady"), ("Eve", "lady"),
        ("Fred", "gentleman"))


@petri_net(name="ballroom", description="A dance takes a lady and a gentleman from the floor, and two couples form a set")
def ballroom() -> Net:
    return NetOperations.build([
        Place("Floor", Dancer, [Dancer(name=name, role=kind) for name, kind in SEED], keys=("role",)),
        Place("Couples", str),
        Place("Sets", str),
        Transition(
            "Form a Set", form_a_set,
            inputs=[Arcs.take("first", "Couples"), Arcs.take("second", "Couples")],
            outputs=[Arcs.output("set", "Sets")],
        ),
        Transition(
            "Dance", dance,
            inputs=[
                Arcs.take("lady", "Floor", filter=role("lady")),
                Arcs.take("gentleman", "Floor", filter=role("gentleman")),
            ],
            outputs=[Arcs.output("couple", "Couples")],
        ),
    ])
