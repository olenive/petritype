"""A net for ``tests/test_runner_process.py`` whose guard writes a line to the file
named by ``PETRITYPE_TEST_ASKED`` each time it is asked, so that a test can tell
whether anything asks it between requests. A guard keeps no state outside the net;
this one breaks that rule on purpose, to be seen."""

import os

from petritype import Guards, petri_net
from petritype.core.net_components import (
    Arcs,
    NetOperations,
    Transition,
    Place,
)


def asked(x: int) -> bool:
    with open(os.environ["PETRITYPE_TEST_ASKED"], "a") as file:
        file.write("asked\n")
    return False


def keep(x: int) -> int:
    return x


@petri_net(name="unpolled", mode="24/7", description="A guard that tells each time it is asked, and refuses")
def unpolled():
    return NetOperations.build([
        Place("In", int, [1]),
        Transition("Wait", keep, guard=Guards.function(asked), inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("y", "Out")]),
        Place("Out", int),
    ])
