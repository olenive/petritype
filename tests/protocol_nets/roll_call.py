"""The shared conformance net ``roll-call`` (PROTOCOL.md §11, §5.1, §5.2, §13.5): a
roll call that reads the squads in a barracks without taking them, so that a
transcript shows the three read arcs on a place whose tokens carry nets: a
survey arc, a read arc and a read arc paired with another input by
``same_key``. No squad read moves, keeps another id or has its net copied, and no
line tells of one. ``Check the Front`` has an auto-concurrency of 2, so two checks
waiting give it an enabling degree of 2, and its function is inline, so that a step
that launches both, or launches one beside ``Inspect``'s function on a thread, is
told in one order. ``Dismiss`` takes a squad, and waits while
a call is pending, an inhibitor arc on ``Calls``: so the launch of ``Call the Roll``,
which takes the last call and reads every squad, enables it waiting for a free
token. Its priority, 1, is above the readers' 0: a taker that readers must not
overtake. While it is firable, waiting or not, the readers are not, and once the
roll has landed it is dismissed before any check. ``Muster`` takes a muster order,
its priority its function's answer for the order: 2 for a parade, 0 for a drill,
and for any other order not a number, so that its priority function fails and its
state says so (``priority_failed``).

Its names, places, transitions, keys, template and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/17_read_arcs.json``. A squad is a net built
from the template ``Squad``, one place ``Members`` of strings, holding the
members it is built with, since a squad, encapsulated like every net not declared
exposed, refuses a write from outside; its leader is its first member and its
size its number of members, and a roll line writes it as ``<leader> <size>``.
Each transition takes the oldest request in its own place of requests, ``Calls``,
``Checks``, ``Inspections`` or ``Dismissals`` (``Inspect`` the oldest that names the
leader of a squad in the barracks), each a port where a transcript ``inject``s a
request, reads the squads (``Dismiss`` takes the oldest), and produces one line into
``Roll``. Each declares its request's arc first; ``Dismiss`` its inhibitor arc,
``pending``, last.

The template is registered, so a squad has a saved form and ``Barracks`` is
serializable through it, as the ``stepping-rules`` net registers its own.
"""

from pydantic import BaseModel

from petritype import Guards, Priorities, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.serialisation import Templates


class Inspection(BaseModel):
    """An inspection of the squad whose leader it names."""

    leader: str


@Templates.template("Squad")
def squad_template(members: tuple[str, ...] = ()) -> Net:
    """The ``Squad`` template: one place, ``Members``, of strings, holding
    ``members`` in order (none by default, as a saved squad is rebuilt before its
    marking is loaded), and no transitions. No net parameters."""
    return NetOperations.build([Place("Members", str, list(members))])


def squad(*members: str) -> Net:
    """A squad built from the template with its members."""
    return squad_template(members)


def members(squad: Net) -> list[str]:
    return list(squad.place_named("Members").tokens)


def leader(squad: Net) -> str:
    """The squad's first member, or ``""`` for an empty squad."""
    return next(iter(members(squad)), "")


def written(squad: Net) -> str:
    """A squad as a roll line writes it: ``<leader> <size>``."""
    return f"{leader(squad)} {len(members(squad))}"


def call_the_roll(caller: str, squads: list[Net]) -> str:
    """Every squad, oldest first, or ``nobody``."""
    return f"{caller}: " + (", ".join(written(squad) for squad in squads) or "nobody")


def check_the_front(checker: str, squad: Net) -> str:
    """The front squad."""
    return f"{checker}: {written(squad)}"


def inspect(inspection: Inspection, squad: Net) -> str:
    """The squad the inspection names."""
    return f"Inspected {written(squad)}"


def dismiss(order: str, squad: Net) -> str:
    """The oldest squad, which leaves the barracks."""
    return f"{order}: dismissed {written(squad)}"


def muster(order: str) -> str:
    """A muster, called."""
    return f"muster: {order}"


def rank(order: str) -> float:
    """A muster's priority: 2 for a parade, 0 for a drill, and not a number for any
    other order, which no rank is known for."""
    return {"parade": 2.0, "drill": 0.0}.get(order, float("nan"))


@petri_net(name="roll-call", description="A roll call reads the squads in the barracks without taking them")
def roll_call() -> Net:
    return NetOperations.build([
        Place("Barracks", Net, [squad("Ada", "Ben"), squad("Cy")], nested=True,
                      keys={"leader": leader}),
        Place("Calls", str, port=True),
        Place("Checks", str, port=True),
        Place("Inspections", Inspection, keys=("leader",), port=True),
        Place("Dismissals", str, port=True),
        Place("Roll", str),
        Place("Musters", str, port=True),
        Transition(
            "Call the Roll", call_the_roll,
            inputs=[Arcs.take("caller", "Calls"), Arcs.read("squads", "Barracks", list_of="all")],
            outputs=[Arcs.output("entry", "Roll")],
        ),
        Transition(
            "Check the Front", check_the_front,
            inputs=[Arcs.take("checker", "Checks"), Arcs.read("squad", "Barracks")],
            outputs=[Arcs.output("entry", "Roll")],
            auto_concurrency=2, inline=True,
        ),
        Transition(
            "Inspect", inspect,
            inputs=[
                Arcs.take("inspection", "Inspections"),
                Arcs.read("squad", "Barracks"),
            ],
            guard=Guards.same_key(("inspection", "leader"), ("squad", "leader")),
            outputs=[Arcs.output("entry", "Roll")],
        ),
        Transition(
            "Dismiss", dismiss,
            inputs=[
                Arcs.take("order", "Dismissals"),
                Arcs.take("squad", "Barracks"),
                Arcs.inhibit("pending", "Calls"),
            ],
            outputs=[Arcs.output("entry", "Roll")],
            priority=1,
        ),
        Transition(
            "Muster", muster,
            inputs=[Arcs.take("order", "Musters")],
            outputs=[Arcs.output("entry", "Roll")],
            priority=Priorities.function(rank),
        ),
    ])
