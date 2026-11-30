"""The shared conformance net ``ballroom`` (PROTOCOL.md §11, §5.1, §13.5): two
consuming edges of one transition on one place, in two forms, so that a
transcript shows the order of a topology's edges that readers may rely on.

``Dance`` takes a lady and a gentleman from one ``Floor`` through two keyed
edges that differ only in their filter, the lady's declared first, so that its
``consumed`` names the lady first although a gentleman stood before her.
``Form a Set`` takes two couples from ``Couples`` through two plain take edges,
two entries of the topology equal in every field. ``Form a Set`` is declared
first, so that a set forms as soon as two couples stand. ``Dance`` fails for a
gentleman named Fred, and the net restores what a failed firing took: this
library sets that for the whole net (``restore_tokens_on_failure``), the Rust
core for each transition, so the Rust twin sets it on both.

Its names, places, transitions, keys and seed are fixed in PROTOCOL.md §11, so
that the Rust runner can build the same net from the text alone and replay
``tests/protocol/20_edge_order.json``, which steps it, and
``21_edge_order_running.json``, which runs it. Nothing is written from outside,
so the net has no port.
"""

from pydantic import BaseModel

from petritype import petri_net
from petritype.core.executable_graph_components import (
    ArgumentEdgeToTransition,
    ExecutableGraph,
    ExecutableGraphOperations,
    FunctionTransitionNode,
    ListPlaceNode,
    ReturnedEdgeFromTransition,
)
from petritype.core.keys import Clause, Filter, TakeWhereEdge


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
    return Filter((Clause("role", values=(name,)),))


SEED = (("Ben", "gentleman"), ("Ada", "lady"), ("Dan", "gentleman"), ("Cleo", "lady"), ("Eve", "lady"),
        ("Fred", "gentleman"))


@petri_net(name="ballroom", description="A dance takes a lady and a gentleman from the floor, and two couples form a set")
def ballroom() -> ExecutableGraph:
    return ExecutableGraphOperations.construct_graph([
        ListPlaceNode("Floor", Dancer, [Dancer(name=name, role=kind) for name, kind in SEED], keys=("role",)),
        ListPlaceNode("Couples", str),
        ListPlaceNode("Sets", str),
        FunctionTransitionNode("Form a Set", form_a_set),
        ArgumentEdgeToTransition("Couples", "Form a Set", "first"),
        ArgumentEdgeToTransition("Couples", "Form a Set", "second"),
        ReturnedEdgeFromTransition("Form a Set", "Sets"),
        FunctionTransitionNode("Dance", dance),
        TakeWhereEdge("Floor", "Dance", "lady", where=role("lady")),
        TakeWhereEdge("Floor", "Dance", "gentleman", where=role("gentleman")),
        ReturnedEdgeFromTransition("Dance", "Couples"),
    ], restore_tokens_on_failure=True)
