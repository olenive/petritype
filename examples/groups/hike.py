"""Hike: a flat net whose concerns all read and change one shared place (groups).

A hiker has one store of energy, the place ``Energy``, holding one token. Three
concerns use it, and each is a **group**, a label on its places and transitions
that only drawings read:

- **Walk**: ``Walk`` takes the next leg from ``Trail``, spends two energy and puts
  the leg into ``Walked``. It needs two energy to set off.
- **Eat**: ``Eat`` takes a snack from ``Pack``, gains three energy and puts the
  snack into ``Eaten``. The hiker eats only when too tired to walk.
- **Rest**: ``Rest`` takes a bench from ``Benches``, gains one energy and puts
  the bench into ``Rested At``. The hiker rests only when too tired to walk and
  with nothing left to eat.

Each takes the energy through an arc whose filter says when it may, and puts back
a new energy token with the new level; the leg, the snack and the bench are passed
on, keeping their ids. ``Energy`` is in no group: every concern takes and puts it,
so the concerns cannot be split into subnets without moving their rules into the
net around them. The net stays flat, and the groups
gather its parts under names for a drawing: each is a dotted frame titled with
its name, and ``Energy`` stands outside them. Being in a group changes nothing
about how the net runs.

The filters, and ``Rest``'s inhibitor arc on ``Pack``, leave one transition
enabled at a time, so the day goes the same way whatever the selector or the
tie-break: walk, eat the apple, walk twice, rest on both benches, walk the last
leg, and then nothing can fire, the trail walked with no energy left. Rust's
``hike`` is the same net, and the two are held to one stated run
(``tests/test_groups.py``). Run it to watch the day::

    uv run python examples/groups/hike.py

or serve it as a net process, ``hike``, which a viewer can host and draw with its
groups (PROTOCOL.md §5.1)::

    python -m petritype.runner --module examples.groups.hike
"""

from __future__ import annotations

import asyncio
from typing import Optional

from pydantic import BaseModel

from petritype import Filters, PassOn, Results, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)


class Energy(BaseModel):
    """How much the hiker has left to spend."""

    level: int


# What a leg costs and what a snack and a rest give back.
WALK_COST = 2
SNACK_GAIN = 3
REST_GAIN = 1

# The seed: the trail's legs, the snack in the pack and the benches along the way.
LEGS = ("Leg 1", "Leg 2", "Leg 3", "Leg 4")
SNACKS = ("Apple",)
BENCHES = ("Bench 1", "Bench 2")


def energy_of(net: Net) -> int:
    return net.place("Energy").tokens[0].level


def can_walk(energy: Energy) -> bool:
    """``Walk``'s filter on the energy: enough for a leg."""
    return energy.level >= WALK_COST


def too_tired(energy: Energy) -> bool:
    """``Eat``'s and ``Rest``'s filter on the energy: not enough for a leg. ``Rest`` waits
    for the pack to be empty too, through an inhibitor arc."""
    return energy.level < WALK_COST


def walk(leg: str, energy: Energy) -> Results:
    return Results(walked=PassOn(leg), energy=Energy(level=energy.level - WALK_COST))


def eat(snack: str, energy: Energy) -> Results:
    return Results(eaten=PassOn(snack), energy=Energy(level=energy.level + SNACK_GAIN))


def rest(bench: str, energy: Energy) -> Results:
    return Results(rested_at=PassOn(bench), energy=Energy(level=energy.level + REST_GAIN))


def build_hike(record_events: bool = True) -> Net:
    """The hiker at the start of the day, with three energy. The groups come in
    the order of their first mention: Walk, Eat, Rest."""
    return NetOperations.build([
        Place("Energy", Energy, [Energy(level=3)]),
        Place("Trail", str, list(LEGS), group="Walk"),
        Place("Walked", str, group="Walk"),
        Place("Pack", str, list(SNACKS), group="Eat"),
        Place("Eaten", str, group="Eat"),
        Place("Benches", str, list(BENCHES), group="Rest"),
        Place("Rested At", str, group="Rest"),
        Transition(
            "Walk", walk, group="Walk",
            inputs=[Arcs.take("leg", "Trail"), Arcs.take("energy", "Energy", filter=Filters.function(can_walk))],
            outputs=[Arcs.output("walked", "Walked", passes_on="leg"), Arcs.output("energy", "Energy")],
        ),
        Transition(
            "Eat", eat, group="Eat",
            inputs=[Arcs.take("snack", "Pack"), Arcs.take("energy", "Energy", filter=Filters.function(too_tired))],
            outputs=[Arcs.output("eaten", "Eaten", passes_on="snack"), Arcs.output("energy", "Energy")],
        ),
        Transition(
            "Rest", rest, group="Rest",
            inputs=[
                Arcs.take("bench", "Benches"),
                Arcs.take("energy", "Energy", filter=Filters.function(too_tired)),
                Arcs.inhibit("pack", "Pack"),
            ],
            outputs=[Arcs.output("rested_at", "Rested At", passes_on="bench"), Arcs.output("energy", "Energy")],
        ),
    ], record_events=record_events)


@petri_net(name="hike", description="A hiker walks, eats and rests, every concern drawing on one store of energy")
def hike() -> Net:
    """The hike as the protocol runner serves it, built afresh at each load and reset."""
    return build_hike()


async def step(net: Net) -> Optional[str]:
    """One firing, the engine's own choice; the transition's name, or ``None``
    once nothing can fire."""
    firing = await NetOperations.fire(net, wait=True)
    if firing is None:
        return None
    if firing.outcome is not None and firing.outcome.error is not None:
        raise firing.outcome.error
    return firing.transition


async def day(net: Net, budget: int = 100) -> list[str]:
    """Step until nothing can fire or ``budget`` firings have been made; returns
    what fired, in order. The day comes to rest by itself."""
    fired = []
    for _ in range(budget):
        name = await step(net)
        if name is None:
            break
        fired.append(name)
    return fired


def main() -> None:
    net = build_hike()
    number = 0
    while (name := asyncio.run(step(net))) is not None:
        number += 1
        print(f"{number:3}. {name}, energy {energy_of(net)}")
    for group in net.groups:
        members = [node.name for node in (*net.places, *net.transitions) if node.group == group]
        print(f"group {group}: {', '.join(members)}")


if __name__ == "__main__":
    main()
