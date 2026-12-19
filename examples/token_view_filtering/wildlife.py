"""Wildlife: species occurrences across habitats, with keys to query them by.

The conformance net ``wildlife`` of PROTOCOL.md §11. Places are habitats; a token is one
species occurring in one habitat, and carries its own category (``class``), so "all
birds" is a question about keys the tokens carry, never something derived from
names. Every place declares the keys ``species``, ``class``, ``diet`` and
``population``, and every transition but ``Settle`` acts through a keyed arc: in
autumn, a guard asking the parameter ``season``, the oldest bird of the forest
and of the tundra migrates to the wetland; the savanna's egrets spread to the
wetland while there are more than ``spread_threshold`` of them, the forest's deer
thin down to a floor of ten and the tundra's lemmings crash down to a hundred, each
arc's filter saying which species and how many, and each firing putting the species
back into its habitat as a new token. Crowded egrets, more than ten times the
threshold, spread before anything else: the priority function ``crowding`` reads the
egrets and the parameter, so lowering the threshold holds the rest back. So a plain
run is about nineteen firings and then nothing is enabled. New species are
brought in at any habitat: the five habitats are the net's ports, and ``Migrating``,
where a bird is between two of them, is its own.

Run it to see five questions answered on the seed::

    uv run python examples/token_view_filtering/wildlife.py
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from petritype import Guards, Placement, Priorities, Results, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.filters import Filter, Filters, Parameter
from petritype.core.keys import Key, Query

HABITATS = ("Forest", "Wetland", "Savanna", "Reef", "Tundra")
# Where species are brought in from outside (an ``inject``): every habitat is a port.
# The net is encapsulated, as every net not declared exposed is, so from outside it takes tokens
# only there, and ``Migrating`` takes none.
PORTS = HABITATS
Class = Literal["Bird", "Mammal", "Reptile", "Fish"]
Diet = Literal["Herbivore", "Carnivore", "Insectivore", "Omnivore"]


class Species(BaseModel):
    """One species in one habitat. ``class`` is a Python keyword, so the field is
    ``class_`` and ``class`` on the wire (its alias); either name constructs it."""

    model_config = ConfigDict(populate_by_name=True)

    name: str
    class_: Class = Field(alias="class")
    diet: Diet
    population: int
    destination: Optional[str] = None


KEYS = {
    "species": Key(lambda s: s.name, kind=str),
    "class": Key(lambda s: s.class_, kind=str),
    "diet": Key(lambda s: s.diet, kind=str),
    "population": Key(lambda s: s.population, kind=int),
}


# --- the filters the keyed arcs carry -------------------------------------------------------

BIRDS = Filters.equal("class", "Bird")
# The savanna's birds while there are more than the threshold; the forest's herbivores above
# ten; the tundra's lemmings above a hundred.
BIRDS_ABOVE_THRESHOLD = Filters.all_of(BIRDS, Filters.greater_than("population", Parameter("spread_threshold")))
HERBIVORES_ABOVE_TEN = Filters.all_of(Filters.equal("diet", "Herbivore"), Filters.greater_than("population", 10))
LEMMINGS_ABOVE_A_HUNDRED = Filters.all_of(
    Filters.equal("species", "Lemming"), Filters.greater_than("population", 100),
)


# --- bodies ---------------------------------------------------------------------------------


def migrate(species: Species) -> Species:
    """The keyed arc hands over the oldest bird of the habitat and nothing else;
    the other tokens stay where they are, with their ids."""
    species.destination = "Wetland"
    return species


def settle(species: Species) -> Species:
    return species


def route_settlement(species: Species) -> Placement:
    """Along the output arc to the habitat the species is headed for, named after it."""
    destination, species.destination = species.destination, None
    return Placement([(destination.lower(), species)])


def spread(species: Species) -> Results:
    """Half the population (rounded down) goes back to its habitat as a new
    token; a new token carrying the rest is produced into the wetland."""
    kept = species.population // 2
    return Results(
        species=species.model_copy(update={"population": kept}),
        wetland=species.model_copy(update={"population": species.population - kept}),
    )


def decline(species: Species) -> Species:
    """Half the population (rounded down) goes back to its habitat as a new token."""
    return species.model_copy(update={"population": species.population // 2})


# --- the guard and the priority: they ask for parameters -------------------------------------


def autumn(season: str) -> bool:
    """``Migrate``'s guard, asking only the parameter ``season``."""
    return season == "Autumn"


def crowding(species: Species, spread_threshold: int) -> float:
    """``Spread``'s priority, handed the egrets its arc would take and the parameter:
    1, above the others' 0, while they are more than ten times the threshold."""
    return 1.0 if species.population > 10 * spread_threshold else 0.0


# --- the net ---------------------------------------------------------------------------------


def seed() -> dict[str, list[Species]]:
    def s(name, class_, diet, population):
        return Species(name=name, class_=class_, diet=diet, population=population)
    return {
        "Forest": [
            s("Robin", "Bird", "Insectivore", 120), s("Fox", "Mammal", "Omnivore", 60),
            s("Deer", "Mammal", "Herbivore", 300), s("Woodpecker", "Bird", "Insectivore", 45),
        ],
        "Wetland": [
            s("Robin", "Bird", "Insectivore", 80), s("Heron", "Bird", "Carnivore", 40),
            s("Pike", "Fish", "Carnivore", 150), s("Otter", "Mammal", "Carnivore", 25),
        ],
        "Savanna": [
            s("Zebra", "Mammal", "Herbivore", 5000), s("Gecko", "Reptile", "Insectivore", 200),
            s("Lion", "Mammal", "Carnivore", 40), s("Egret", "Bird", "Insectivore", 1500),
        ],
        "Reef": [
            s("Clownfish", "Fish", "Omnivore", 300), s("Parrotfish", "Fish", "Herbivore", 400),
            s("Reef Shark", "Fish", "Carnivore", 20), s("Sea Turtle", "Reptile", "Herbivore", 80),
        ],
        "Tundra": [
            s("Fox", "Mammal", "Omnivore", 30), s("Arctic Hare", "Mammal", "Herbivore", 90),
            s("Lemming", "Mammal", "Herbivore", 2000), s("Snowy Owl", "Bird", "Carnivore", 15),
        ],
    }


def build_wildlife(record_events: bool = True) -> Net:
    tokens = seed()
    return NetOperations.build([
        *[
            Place(habitat, Species, tokens[habitat], keys=KEYS, port=habitat in PORTS)
            for habitat in HABITATS
        ],
        Place("Migrating", Species, keys=KEYS),
        # In autumn the oldest bird of the forest, and of the tundra, leaves for the wetland.
        Transition(
            "Migrate Forest Wetland", migrate, guard=Guards.function(autumn),
            inputs=[Arcs.take("species", "Forest", filter=BIRDS)],
            outputs=[Arcs.output("migrating", "Migrating")],
        ),
        Transition(
            "Migrate Tundra Wetland", migrate, guard=Guards.function(autumn),
            inputs=[Arcs.take("species", "Tundra", filter=BIRDS)],
            outputs=[Arcs.output("migrating", "Migrating")],
        ),
        Transition(
            "Settle", settle, placement_function=route_settlement,
            inputs=[Arcs.take("species", "Migrating")],
            outputs=[Arcs.output(habitat.lower(), habitat, at_least=0, at_most=1) for habitat in HABITATS],
        ),
        # The savanna's egrets follow the herds and roost in the wetland: half of them go,
        # before anything else while they are crowded (``crowding``).
        Transition(
            "Spread Savanna Wetland", spread, priority=Priorities.function(crowding),
            inputs=[Arcs.take("species", "Savanna", filter=BIRDS_ABOVE_THRESHOLD)],
            outputs=[Arcs.output("wetland", "Wetland"), Arcs.output("species", "Savanna")],
        ),
        # The forest's deer thin, down to a floor; the tundra's lemmings crash.
        Transition(
            "Decline Forest", decline,
            inputs=[Arcs.take("species", "Forest", filter=HERBIVORES_ABOVE_TEN)],
            outputs=[Arcs.output("species", "Forest")],
        ),
        Transition(
            "Decline Tundra", decline,
            inputs=[Arcs.take("species", "Tundra", filter=LEMMINGS_ABOVE_A_HUNDRED)],
            outputs=[Arcs.output("species", "Tundra")],
        ),
    ], params={"season": "Autumn", "spread_threshold": 200}, record_events=record_events)


@petri_net(name="wildlife", description="Species migrate, spread and decline across habitats")
def wildlife() -> Net:
    return build_wildlife()


# --- the five questions ------------------------------------------------------------------------

# Each question: a filter, and the places it is limited to (None for every place).
QUESTIONS: dict[str, tuple[Filter, Optional[tuple[str, ...]]]] = {
    "species is Robin": (Filters.equal("species", "Robin"), None),
    "class is Bird": (Filters.equal("class", "Bird"), None),
    "class is one of Bird, Mammal": (Filters.one_of("class", ["Bird", "Mammal"]), None),
    "class is Bird and diet is Insectivore": (
        Filters.all_of(Filters.equal("class", "Bird"), Filters.equal("diet", "Insectivore")), None,
    ),
    "class is Mammal, in Forest and Tundra": (Filters.equal("class", "Mammal"), ("Forest", "Tundra")),
}


def answer(net: Net, filter: Filter, places: Optional[tuple[str, ...]] = None) -> list[tuple[str, str]]:
    return [(match.place, match.token.name) for match in Query.matches(net, filter, places=places)]


def main() -> None:
    net = build_wildlife()
    for question, (filter, places) in QUESTIONS.items():
        print(f"{question}: {answer(net, filter, places)}")
    print(f"distinct class: {Query.distinct(net, 'class')}")


if __name__ == "__main__":
    main()
