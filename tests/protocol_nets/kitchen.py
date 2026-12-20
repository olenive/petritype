"""The shared conformance net ``kitchen`` (PROTOCOL.md §11, §5.1): inhibitor arcs,
weights and leasts, and arcs of one transition sharing a place, so that the
transcripts show each of them change whether its transition is enabled and what
a firing takes, reads and puts.

``Cook`` takes three eggs, reads two recipes and is held back by a sign in
``Closed``, which ``Open`` takes down. ``Serve Routine`` takes a routine order
while fewer than two urgent orders wait in the same place, and ``Serve Urgent``
takes an urgent one. ``Clear Crates`` takes every crate once two stand,
``Compost`` every scrap that is food once there is one, and ``Brief Staff``
takes a notice and reads every member of staff once there is one. Each of these
transition functions writes one line into ``Log``. The kitchen's selector,
``prefer_urgent``, serves an urgent order whenever that is one of the things it
could do, and otherwise does the first declared.

The transitions declared after them show arcs of one transition sharing a place,
each place empty at load. ``Sort Fridge`` has three arcs on ``Fridge``, declared
as a survey of the dairy, at least one, a reset of the spoiled food and a take of
one item, the snack. The take chooses first, by the search: the oldest item that
leaves the survey some dairy. Then the reset takes the spoiled food left, and the
survey reads the dairy left. It fails when it would throw out more than two
items, and the items go back where they stood. ``Cover`` takes a cook from
``Brigade`` and reads another of the same station there (``same_key``), three
firings at most at a time. ``Plate Up`` passes a dish from ``Hob`` on into
``Pass``, which holds three at most, and puts a new side of bread in after it, so
it needs room for two. ``Taste`` takes a check from ``Checks`` and two plates from
``Pass`` and passes both back, along arcs declared in the other order, so it needs
no room. ``Clear Pass``, a batch of three at most, takes one plate a time and
surveys the plates left, at least one. Each of these but ``Plate Up`` writes into
``Log`` too.

``Line Up``, declared last, takes two soups from ``Soups`` and a salad from
``Salads`` and passes all three on into ``Counter``, along two arcs, as its
placement function ``soup_salad_soup`` places them: the first soup, the salad,
then the second soup. A soup gone cold, named ``cold ...``, it leaves out, which
the arc that passes on the soups does not allow, so that firing fails and its
dishes go back. A salad dropped, named ``dropped ...``, it raises for, so that
firing fails as its placement function's and its dishes go back too.

Its names, places, transitions, keys and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/22_inhibitor_arcs_and_weights.json``,
``30_arcs_sharing_a_place.json`` and ``31_a_placement_function.json``. Each place the transcripts write into from outside is a port.
"""

from pydantic import BaseModel

from petritype import Guards, PassOn, Placement, Results, Selectors, petri_net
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


class Item(BaseModel):
    """Something in the fridge, dairy or not, fresh or spoiled."""

    name: str
    dairy: bool
    fresh: bool


class Cook(BaseModel):
    """A cook of the brigade, at a station."""

    name: str
    station: str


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


def listed(items: list[Item]) -> str:
    """The items' names, oldest first, ``"a, b, c"``, or ``"nothing"``."""
    return ", ".join(item.name for item in items) or "nothing"


def sort_fridge(kept: list[Item], spoiled: list[Item], snack: Item) -> str:
    """The snack eaten, the spoiled food thrown out and the dairy kept; more than
    two items to throw out fail, since the bin holds two."""
    if len(spoiled) > 2:
        raise ValueError(f"the bin holds two items, not {listed(spoiled)}")
    return f"ate {snack.name}, threw out {listed(spoiled)}, kept {listed(kept)}"


def cover(cook: Cook, partner: Cook) -> str:
    """The cook relieved and the partner of the same station who covers."""
    return f"{partner.name} covers {cook.name} at the {cook.station}"


def plate_up(dish: str) -> Results:
    """The dish passed on to the pass, and a new side of bread after it."""
    return Results(plated=PassOn(dish), side=f"bread for {dish}")


def taste(check: str, first: str, second: str) -> Results:
    """Both plates passed back, and a note of the tasting."""
    return Results(second_back=PassOn(second), first_back=PassOn(first), note=f"{check}: {first} and {second} tasted")


def clear_pass(plates: list[str], left: list[str]) -> list[str]:
    """One line a time: the plate served, and the plates left on the pass."""
    return [f"{plate} served, {', '.join(left)} left" for plate in plates]


def line_up(soups: list[str], salad: str) -> tuple[list[PassOn[str]], PassOn[str]]:
    """The soups and the salad, each passed on."""
    return [PassOn(soup) for soup in soups], PassOn(salad)


class Dropped(Exception):
    """A dish dropped on its way to the counter."""


def soup_salad_soup(dishes: tuple[list[PassOn[str]], PassOn[str]]) -> Placement:
    """The first soup, the salad, then the second soup, each along its arc into
    ``Counter``; a soup gone cold, named ``"cold ..."``, left out; a salad dropped,
    named ``"dropped ..."``, has no place: ``Dropped``."""
    (first, second), salad = dishes
    if salad.token.startswith("dropped"):
        raise Dropped(f"{salad.token} is on the floor")
    pairs = [("soups_out", first), ("salad_out", salad), ("soups_out", second)]
    return Placement([(arc, dish) for arc, dish in pairs if not dish.token.startswith("cold")])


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
        Place("Fridge", Item, keys=("dairy", "fresh"), port=True),
        Place("Brigade", Cook, keys=("station",), port=True),
        Place("Hob", str, port=True),
        Place("Pass", str, port=True, capacity=3),
        Place("Checks", str, port=True),
        Place("Soups", str, port=True),
        Place("Salads", str, port=True),
        Place("Counter", str),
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
        Transition(
            "Sort Fridge", sort_fridge,
            inputs=[
                Arcs.read("kept", "Fridge", list_of="all", at_least=1, filter=Filters.equal("dairy", True)),
                Arcs.take("spoiled", "Fridge", list_of="all", filter=Filters.equal("fresh", False)),
                Arcs.take("snack", "Fridge"),
            ],
            outputs=[Arcs.output("sorted", "Log")],
        ),
        Transition(
            "Cover", cover,
            guard=Guards.same_key(("cook", "station"), ("partner", "station")),
            inputs=[Arcs.take("cook", "Brigade"), Arcs.read("partner", "Brigade")],
            outputs=[Arcs.output("relief", "Log")],
            auto_concurrency=3,
        ),
        Transition(
            "Plate Up", plate_up,
            inputs=[Arcs.take("dish", "Hob")],
            outputs=[Arcs.output("plated", "Pass", passes_on="dish"), Arcs.output("side", "Pass")],
        ),
        Transition(
            "Taste", taste,
            inputs=[Arcs.take("check", "Checks"), Arcs.take("first", "Pass"), Arcs.take("second", "Pass")],
            outputs=[
                Arcs.output("second_back", "Pass", passes_on="second"),
                Arcs.output("first_back", "Pass", passes_on="first"),
                Arcs.output("note", "Log"),
            ],
        ),
        Transition(
            "Clear Pass", clear_pass,
            inputs=[Arcs.take("plates", "Pass", list_of=1), Arcs.read("left", "Pass", list_of="all", at_least=1)],
            outputs=[Arcs.output("served", "Log")],
            batch_at_most=3,
        ),
        Transition(
            "Line Up", line_up, placement_function=soup_salad_soup,
            inputs=[Arcs.take("soups", "Soups", list_of=2), Arcs.take("salad", "Salads")],
            outputs=[
                Arcs.output("soups_out", "Counter", passes_on="soups"),
                Arcs.output("salad_out", "Counter", passes_on="salad"),
            ],
        ),
    ], transition_selector=Selectors.function(prefer_urgent))
