"""Levels: a world whose places hold nets of their own (subnet places).

A small world with two levels built from one registered template, ``Level``. The
world has a ``Door``, where Ada, Bram and Cato wait, and ``Outside``, where they
end up; between them stand two subnet places, ``Level 1`` and ``Level 2``. A
level has three port places, ``Lobby``, ``Exit Hall`` and ``Gate``, through which the
world reaches it, and a place of its own, ``Arena``, which the world cannot see:

- the world's ``Enter`` takes a hero from ``Door`` into level 1's lobby, ``Climb``
  from level 1's exit hall into level 2's lobby, not having fought there yet, and
  ``Leave`` from level 2's exit hall to ``Outside``;
- inside a level, ``Walk In`` takes a hero from the lobby into the arena;
  ``Fight``, an arc from the arena back to it, takes a hero who has not fought,
  adds the level's ``reward`` to their ``xp`` and marks them as having fought;
  ``Win`` takes a hero who has fought on to the exit hall;
- ``Gate`` holds one token, ``"open"``, while a level can let a hero in. ``Enter``
  and ``Climb`` take it, and the level's ``Win`` puts it back.

The reward is the level's net parameter, 1 at level 1 and 2 at level 2, fixed
when the template builds the level; nothing over the wire sets it. ``Fight`` and
``Climb`` change the hero, so each gives a new token; the other transitions pass
the hero on.

The world never reaches into a level any other way: its arcs name a port by the
pair ``Port("Level 1", "Lobby")``. The world marks no port and is encapsulated,
so it shields its levels: a token from outside reaches a level only through the
world's own transitions. While a hero rests in a port both nets see the same
token, with the same id, minted by the level.

The world and its levels launch in turn, and the arcs say who waits for whom. The
gate of a level lets each hero clear it before the next comes in. An inhibitor arc on
``Door`` and a read arc on level 1's gate keep ``Climb`` waiting until every hero has
cleared level 1. The journey takes 27 firings. Run it to watch, with the world's log
showing each level's firings under the path of the level they happened in::

    uv run python examples/subnet_places/levels.py

or serve the world as the net ``levels``, which a viewer can host and open each
level of (PROTOCOL.md §11, §12.7)::

    python -m petritype.runner --module examples.subnet_places.levels
"""

from __future__ import annotations

import asyncio
from typing import Optional, Union

from pydantic import BaseModel

from petritype import Filters, PassOn, Results, petri_net
from petritype.core.events import InnerFiring, Landed, Nested, PathStep
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.nested import Port, SubnetPlace
from petritype.core.serialisation import Templates


class Hero(BaseModel):
    """A hero, the experience gained so far, and whether they have fought in the
    level they are in."""

    name: str
    xp: int
    fought: bool


def moves(hero: Hero) -> PassOn[Hero]:
    """A hero moves on unchanged, passed on: ``Walk In`` and ``Leave``."""
    return PassOn(hero)


def enters(hero: Hero, gate: str) -> PassOn[Hero]:
    """A hero passes the open gate, which closes behind them."""
    return PassOn(hero)


# --- the subnet: one template, two levels ---------------------------------------------------


def fight(hero: Hero, reward: int) -> Hero:
    """The hero fights, gains the level's reward and has fought: a new hero.
    ``reward`` is the level's net parameter of that name, handed to the function
    because it declares a parameter so named and no arc supplies it."""
    return hero.model_copy(update={"xp": hero.xp + reward, "fought": True})


def wins(hero: Hero) -> Results:
    """The hero moves on to the exit hall, passed on, and the level's gate opens again."""
    return Results(hero=PassOn(hero), gate="open")


def has_not_fought(hero: Hero) -> bool:
    """``Fight``'s filter."""
    return not hero.fought


def has_fought(hero: Hero) -> bool:
    """``Win``'s filter."""
    return hero.fought


@Templates.template("Level")
def level(reward: int = 1) -> Net:
    """A level: ``Lobby``, ``Exit Hall`` and ``Gate`` are its ports, ``Arena`` is its own.
    ``reward`` is the experience a fight here gives; a saved level
    is built again with the reward it was built with."""
    return NetOperations.build([
        Place("Lobby", Hero, port=True),
        Place("Arena", Hero),
        Place("Exit Hall", Hero, port=True),
        Place("Gate", str, ["open"], port=True),
        Transition(
            "Walk In", moves, inputs=[Arcs.take("hero", "Lobby")],
            outputs=[Arcs.output("hero", "Arena", passes_on="hero")],
        ),
        Transition(
            "Fight", fight,
            inputs=[Arcs.take("hero", "Arena", filter=Filters.function(has_not_fought))],
            outputs=[Arcs.output("hero", "Arena")],
        ),
        Transition(
            "Win", wins,
            inputs=[Arcs.take("hero", "Arena", filter=Filters.function(has_fought))],
            outputs=[Arcs.output("hero", "Exit Hall", passes_on="hero"), Arcs.output("gate", "Gate")],
        ),
    ], params={"reward": reward}, template="Level")


# --- the world --------------------------------------------------------------------------------


# The seed's heroes, waiting at the door in the order they arrived.
HEROES = ("Ada", "Bram", "Cato")


def climb(hero: Hero, gate: str, cleared: str) -> Hero:
    """Up to level 2 through its open gate, not having fought there yet: a new hero, the
    same with ``fought`` false. ``cleared``, level 1's gate, is read: nobody is inside."""
    return hero.model_copy(update={"fought": False})


@petri_net(
    name="levels",
    description="Heroes clear two levels built from one template, entering by the lobby and leaving by the exit hall",
)
def levels() -> Net:
    """The world: three heroes at the door, two levels from one template, level 2
    giving twice level 1's reward, and nobody outside yet. Built afresh at each load
    and reset; it records its events, so ``journey`` can drain them."""
    return NetOperations.build([
        Place("Door", Hero, [Hero(name=name, xp=0, fought=False) for name in HEROES]),
        SubnetPlace("Level 1", level(reward=1), stepping="take_turns"),
        SubnetPlace("Level 2", level(reward=2), stepping="take_turns"),
        Place("Outside", Hero),
        Transition(
            "Enter", enters,
            inputs=[Arcs.take("hero", "Door"), Arcs.take("gate", Port("Level 1", "Gate"))],
            outputs=[Arcs.output("hero", Port("Level 1", "Lobby"), passes_on="hero")],
        ),
        Transition(
            "Climb", climb,
            inputs=[
                Arcs.take("hero", Port("Level 1", "Exit Hall")), Arcs.take("gate", Port("Level 2", "Gate")),
                Arcs.read("cleared", Port("Level 1", "Gate")), Arcs.inhibit("waiting", "Door"),
            ],
            outputs=[Arcs.output("hero", Port("Level 2", "Lobby"))],
        ),
        Transition(
            "Leave", moves,
            inputs=[Arcs.take("hero", Port("Level 2", "Exit Hall"))],
            outputs=[Arcs.output("hero", "Outside", passes_on="hero")],
        ),
    ], record_events=True)


# --- stepping ---------------------------------------------------------------------------------


async def step(world: Net) -> Optional[Union[str, InnerFiring]]:
    """One firing, the engine's own choice: the world and its two levels launch in turn,
    and one with nothing to fire is passed over. The world's choice is its first firable
    transition in declared order. Returns what fired: the world's transition by name, a level's
    as an ``InnerFiring`` (``InnerFiring((PathStep("Level 1"),), "Fight")``), or
    ``None`` once nothing can fire."""
    firing = await NetOperations.fire(world, wait=True)
    if firing is None:
        return None
    if firing.outcome is not None and firing.outcome.error is not None:
        raise firing.outcome.error
    return InnerFiring(firing.path, firing.transition) if firing.path else firing.transition


def where(path: tuple[PathStep, ...]) -> str:
    """Where an inner net is, in words: ``"Level 1"`` for a subnet, one clause
    per level."""
    return ", in ".join(
        step.place if step.is_subnet else f"the {step.net or 'net'} of token {step.token} in {step.place}"
        for step in reversed(path)
    )


def label(fired: Union[str, InnerFiring]) -> str:
    """What a step fired, in words: the world's transition by name, a level's as
    ``"Fight, in Level 1"``."""
    if isinstance(fired, InnerFiring):
        return f"{fired.transition}, in {where(fired.path)}"
    return fired


async def journey(world: Net, budget: int = 100) -> list:
    """Step until nothing can fire or ``budget`` firings have been made; returns
    the world's event log. The world comes to rest by itself, every hero outside."""
    for _ in range(budget):
        if await step(world) is None:
            break
    return world.drain_events()


def describe_log(events: list) -> list[str]:
    lines = []
    for event in events:
        if isinstance(event, Nested) and isinstance(event.event, Landed):
            lines.append(f"{event.event.transition}, in {where(event.path)}")
        elif isinstance(event, Landed):
            lines.append(event.transition)
    return lines


def main() -> None:
    world = levels()
    events = asyncio.run(journey(world))
    for number, line in enumerate(describe_log(events), 1):
        print(f"{number:3}. {line}")
    print("outside:", ", ".join(f"{hero.name} ({hero.xp} xp)" for hero in world.place("Outside").tokens))


if __name__ == "__main__":
    main()
