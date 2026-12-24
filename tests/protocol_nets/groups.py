"""The shared conformance net ``groups`` (PROTOCOL.md §5.1, §11): a net with two
groups, a place in no group, a transition in each group, and a subnet place in
one of the groups whose subnet declares a group of its own, so that a transcript
shows ``topology.groups`` and ``group`` for a net and for an inner net.

Its names, places, transitions, groups, template and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/11_groups.json``. Letters are sorted in the
group ``Sorting`` and packed in the group ``Packing`` into the port ``Tray`` of
the subnet place ``Box``, which seals them in its own group ``Sealing``. Every
transition function passes its letter on (``PassOn``), and none fails.

The box's net is stamped with the template name ``Box`` by
``build(template=...)`` and not registered by that name: nothing in the protocol
rebuilds a subnet by its template's name (§12.5).
"""

from petritype import PassOn, petri_net
from petritype.core.events import Port
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)


def moves(letter: str) -> PassOn[str]:
    """A letter moves on, passed on."""
    return PassOn(letter)


def box() -> Net:
    """The ``Box`` template: ``Tray -Seal-> Sealed``, with ``Tray`` its port, and
    ``Tray`` and ``Seal`` in its group ``Sealing``. No parameters, no tokens."""
    return NetOperations.build([
        Place("Tray", str, port=True, group="Sealing"),
        Place("Sealed", str),
        Transition(
            "Seal", moves, group="Sealing",
            inputs=[Arcs.take("letter", "Tray")],
            outputs=[Arcs.output("letter", "Sealed", passes_on="letter")],
        ),
    ], template="Box")


@petri_net(
    name="groups",
    description="Letters are sorted in one group and packed in another, into a box that seals them in a group of its own",
)
def groups() -> Net:
    return NetOperations.build([
        Place("Inbox", str, ["Letter"]),
        Place("Sorted", str, group="Sorting"),
        SubnetPlace("Box", box(), group="Packing"),
        Transition(
            "Sort", moves, group="Sorting",
            inputs=[Arcs.take("letter", "Inbox")],
            outputs=[Arcs.output("letter", "Sorted", passes_on="letter")],
        ),
        Transition(
            "Pack", moves, group="Packing",
            inputs=[Arcs.take("letter", "Sorted")],
            outputs=[Arcs.output("letter", Port("Box", "Tray"), passes_on="letter")],
        ),
    ])
