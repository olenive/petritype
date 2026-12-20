"""The shared conformance net ``trays`` (PROTOCOL.md §11, §5.1, §12.7): a unit
that is a net of its own, with two port places, its trays, so that a transcript
shows ``port`` in the topology of a net that a token carries, and outer arcs
that declare which of those ports they reach and what they put and remove there
(``reaches``); and room in a carried net: a unit's ``Orders In`` holds one order
at most, so ``Hand Over`` reserves room there as it takes the unit, and is held
back while it is full, while ``Change Order``, which removes the order there as it
puts the new one, swaps it in a full place and passes over a unit with no order
to remove.

Its names, places, transitions, template, guard and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/18_ports_on_a_token.json``. A unit is a net
built from the template ``Unit``: an order put into its ``Orders In`` is fired
by its ``Fire`` into its ``Shots Out`` as ``"Shot: <order>"``. The net's
``Hand Over`` takes an order and a unit and moves the order into the unit's
``Orders In`` (its reach passes the order on), and its ``Collect`` takes a unit
whose ``Shots Out`` holds a shot, its guard asking the unit, and takes every shot
out into ``Reports`` (its reach removes at least one there, the shot its guard
waits for, and puts none); its ``Change Order`` takes a change from ``Changes`` and
a unit, removes the order in the unit's ``Orders In`` and moves the change in (its
reach removes 1 and passes the change on). Each passes the unit on back into ``Field``, where it keeps its id
and its position, and names in its ``reaches`` the port its transition function
changes, as a transition function changing a port of an encapsulated net it took
must. ``Orders``, holding one order at most, and ``Changes`` are the net's own
ports, where a transcript ``inject``s the orders: every net not declared exposed is
encapsulated, the loaded net included.

The template is registered, so a unit has a saved form and ``Field`` is
serializable through it, as the ``roll-call`` net registers its own.
"""

from petritype import Guards, PassOn, Results, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
)
from petritype.core.serialisation import Templates


def fire(order: str) -> str:
    """A unit fires the order it was handed."""
    return f"Shot: {order}"


@Templates.template("Unit")
def unit_template() -> Net:
    """The ``Unit`` template: the ports ``Orders In``, of capacity 1, and ``Shots
    Out``, of strings, holding no tokens, and ``Fire`` from the one to the other. No
    parameters."""
    return NetOperations.build([
        Place("Orders In", str, port=True, capacity=1),
        Place("Shots Out", str, port=True),
        Transition(
            "Fire", fire,
            inputs=[Arcs.take("order", "Orders In")],
            outputs=[Arcs.output("shot", "Shots Out")],
        ),
    ])


def hand_over(order: str, unit: Net) -> PassOn[Net]:
    """The order taken is moved into the unit's ``Orders In``, and the unit is passed on."""
    NestedNets.put(unit, "Orders In", [PassOn(order)])
    return PassOn(unit)


def collect(unit: Net) -> Results:
    """Every shot comes out of the unit's ``Shots Out``, oldest first, and the unit
    is passed on."""
    shots = NestedNets.take(unit, "Shots Out", len(unit.place_named("Shots Out").tokens))
    return Results(shots=shots, unit=PassOn(unit))


def change_order(change: str, unit: Net) -> PassOn[Net]:
    """The order in the unit's ``Orders In`` is removed and the change taken is moved
    in, and the unit is passed on."""
    NestedNets.take(unit, "Orders In")
    NestedNets.put(unit, "Orders In", [PassOn(change)])
    return PassOn(unit)


def a_shot_is_waiting(unit: Net) -> bool:
    """``Collect``'s guard: the unit's ``Shots Out`` holds at least one shot."""
    return bool(unit.place_named("Shots Out").tokens)


@petri_net(name="trays", description="A unit is handed an order through one tray and its shots are collected from another")
def trays() -> Net:
    return NetOperations.build([
        Place("Orders", str, port=True, capacity=1),
        Place("Field", Net, [unit_template()], nested=True),
        Place("Reports", str),
        Place("Changes", str, port=True),
        Transition(
            "Hand Over", hand_over,
            inputs=[
                Arcs.take("order", "Orders"),
                Arcs.take("unit", "Field", reaches=(Arcs.reach("Orders In", passes_on="order"),)),
            ],
            outputs=[Arcs.output("unit", "Field", passes_on="unit")],
        ),
        Transition(
            "Collect", collect, guard=Guards.function(a_shot_is_waiting),
            inputs=[Arcs.take("unit", "Field", reaches=(Arcs.reach("Shots Out", removes_at_least=1),))],
            outputs=[
                Arcs.output("shots", "Reports", at_least=1, at_most="any"),
                Arcs.output("unit", "Field", passes_on="unit"),
            ],
        ),
        Transition(
            "Change Order", change_order,
            inputs=[
                Arcs.take("change", "Changes"),
                Arcs.take("unit", "Field", reaches=(Arcs.reach("Orders In", passes_on="change", removes=1),)),
            ],
            outputs=[Arcs.output("unit", "Field", passes_on="unit")],
        ),
    ])
