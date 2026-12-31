"""The shared conformance net ``scrapyard`` (PROTOCOL.md §6.3, §11, §12.3): a car, which is a
net that a token is, is stripped before the yard crushes it, so that a transcript shows requests
answered while a transition function inside the car still runs, and the key ``quiescent`` of the
car, which ``Crush`` waits for.

Its names, places, transitions, template and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/38_a_firing_inside_in_flight.json``. The yard holds, in this
order, ``Cars``, whose nets are autonomous, with one car, and ``Keys``, a port, empty; then
``Crush``, inline, which takes a car (arc ``car``) with the filter ``quiescent`` equal to true, and
``Open the gate``, inline, which takes a key (arc ``key``). A car, the template ``Car``, holds
``Radio`` with ``"radio"`` and ``Oil``, a port, with ``"oil"``; then ``Remove radio``, on a thread,
which takes the radio (arc ``radio``), and ``Drain oil``, on a thread, which takes the oil (arc
``oil``) and waits for its launch. No transition has an output. Every token but the car is a
string.

The function of ``Remove radio`` waits at the yard's gate, which is shut until the function of
``Open the gate`` opens it, so that a request decides when it returns and no time does. Every other
function returns at once. The yard is declared exposed, so that a transcript can put more oil into
the car, at its port ``Oil``; a car is encapsulated.

The template is registered, so a car has a saved form and ``Cars`` is serializable through it. A
car built by the template alone stands at no gate, and its radio comes out at once.
"""

import threading
from typing import Optional

from petritype import Filters, petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.serialisation import Templates

# The most seconds the function of ``Remove radio`` waits at the gate, so that a replay that never
# opens it fails and does not hang.
HELD_AT_MOST = 30.0


def drain(oil: str) -> None:
    pass


def crush(car: Net) -> None:
    pass


@Templates.template("Car")
def car(gate: Optional[threading.Event] = None) -> Net:
    """A car with its radio and its oil, whose radio waits at ``gate`` where given."""

    def remove(radio: str) -> None:
        if gate is not None and not gate.wait(HELD_AT_MOST):
            raise TimeoutError("nobody opened the gate")

    return NetOperations.build([
        Place("Radio", str, ["radio"]),
        Place("Oil", str, ["oil"], port=True),
        Transition("Remove radio", remove, inputs=[Arcs.take("radio", "Radio")]),
        Transition("Drain oil", drain, inputs=[Arcs.take("oil", "Oil")], waits_for_launch=True),
    ])


@petri_net(name="scrapyard", description="A car is stripped of its radio and its oil, and then crushed")
def scrapyard() -> Net:
    gate = threading.Event()

    def open_the_gate(key: str) -> None:
        gate.set()

    return NetOperations.build([
        Place("Cars", Net, [car(gate)], nested=True),
        Place("Keys", str, port=True),
        Transition("Crush", crush, inputs=[Arcs.take("car", "Cars", filter=Filters.equal("quiescent", True))], inline=True),
        Transition("Open the gate", open_the_gate, inputs=[Arcs.take("key", "Keys")], inline=True),
    ], exposed=True)
