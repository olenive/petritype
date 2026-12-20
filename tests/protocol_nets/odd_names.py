"""The shared conformance net ``odd-names`` (PROTOCOL.md §2, §11, §12.1): a
net whose places, transitions, port, subnet place and template all have names
holding a slash, a hash, a space and a double quote, so that a transcript
shows such names addressed by path and carried in requests, results,
notifications and the log, compared exactly as given.

Its names, places, transitions, template and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/15_odd_names.json``. Every place holds strings and is
serializable. A memo goes from the outer place ``Inbox #1 / "new"`` by the
transition ``File it #1 / "now"`` into the port ``Clerk's tray #4 / "in"`` of
the subnet place ``Cabinet "C" #2/3``, whose own transition ``Sort #2 / "A-Z"``
moves it into its place ``Folder "D" #5/6``. Every transition function passes its
memo on (``PassOn``), and none fails. The inbox is the net's port, where a transcript
``inject``s a note: every net not declared exposed is encapsulated, and from outside
an encapsulated net takes tokens only at its ports.

The cabinet's net is stamped with the template name ``Cabinet #9 / "steel"``
by ``build(template=...)`` and not registered by that name: nothing in the
protocol rebuilds a subnet by its template's name (§12.5).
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

INBOX = 'Inbox #1 / "new"'
CABINET = 'Cabinet "C" #2/3'
TRAY = 'Clerk\'s tray #4 / "in"'
FOLDER = 'Folder "D" #5/6'
FILE_IT = 'File it #1 / "now"'
SORT = 'Sort #2 / "A-Z"'
TEMPLATE = 'Cabinet #9 / "steel"'


def moves(memo: str) -> PassOn[str]:
    """A memo moves on, passed on."""
    return PassOn(memo)


def cabinet() -> Net:
    """The cabinet's template: its port, the tray, then the folder, with the
    sort from one to the other. No parameters, no tokens."""
    return NetOperations.build([
        Place(TRAY, str, port=True),
        Place(FOLDER, str),
        Transition(SORT, moves, inputs=[Arcs.take("memo", TRAY)],
                   outputs=[Arcs.output("memo", FOLDER, passes_on="memo")]),
    ], template=TEMPLATE)


@petri_net(name="odd-names", description="Every name holds a slash, a hash, a space and a double quote")
def odd_names() -> Net:
    return NetOperations.build([
        Place(INBOX, str, ["Memo"], port=True),
        SubnetPlace(CABINET, cabinet()),
        Transition(
            FILE_IT, moves,
            inputs=[Arcs.take("memo", INBOX)],
            outputs=[Arcs.output("memo", Port(CABINET, TRAY), passes_on="memo")],
        ),
    ])
