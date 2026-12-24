"""Nets whose transition function blocks for a minute, for heartbeats while it
runs and for ``shutdown`` abandoning it: ``sleeper``, a transition function of
the loaded net, and ``deep-sleeper``, the same function in a subnet inside a net
that a token carries."""

import time

from petritype import petri_net
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)


def linger(x: int) -> int:
    time.sleep(60)
    return x


@petri_net(name="sleeper")
def sleeper():
    return NetOperations.build([
        Place("In", int, [1]),
        Transition("Linger", linger, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ])


@petri_net(name="deep-sleeper")
def deep_sleeper():
    """A ship on the quay, a net its token carries, whose subnet place ``Hold``
    holds a ``sleeper``."""
    hold = NetOperations.build([
        Place("In", int, [1]),
        Transition("Linger", linger, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("out", "Out")]),
        Place("Out", int),
    ], template="Sleeping Hold")
    ship = NetOperations.build([SubnetPlace("Hold", hold)], template="Sleeping Ship")
    return NetOperations.build([Place("Quay", Net, [ship], nested=True)])
