"""The shared conformance net ``harbour`` (PROTOCOL.md §11, §12.1, §12.6, §12.7):
ships that are nets of their own, each holding a subnet place, so that a
transcript shows a subnet inside a net that a token carries: its path through
the token's step, its nested id, reading and firing it, its path as the token
moves, and its end when the token is consumed.

Its names, places, transitions, templates and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/14_subnet_in_a_token.json``. The outer net's places,
``Quay`` and ``Sea``, hold ships, and a ship is a net, so each holds one inner
net named with the empty string. A ship stows the crate on its ``Deck`` into the
port ``Hatch`` of its subnet place ``Hold``, whose own transition, ``Settle``, settles
it into its ``Bay``. ``Settle`` waits for its launch (``waits_for_launch``): the deep
step that chooses it reserves it, and the program, or a ``launch`` addressed to the
hold, launches it. The outer net's ``Sail`` takes the ship from the quay and passes it
on to sea, once the filter of its arc finds the ship ready: no crate is on its deck or
waits in the hatch. And ``Scrap`` takes it from the sea and puts nothing back, cancelling what is
reserved in it (``cancels_reserved``): a ``Settle`` still reserved in its hold is
cancelled as ``Scrap`` lands, so the transcript's second voyage, after a ``reset``,
shows that cancel told before the ship's end. Every other transition function passes its
token on (``PassOn``), and none fails.

The ship's and the hold's nets are built by the templates ``Ship`` and ``Hold``,
registered by those names, so that a saved ship or hold is read (§12.5).
"""

from petritype import Filters, PassOn, petri_net
from petritype.core.events import Port
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)
from petritype.core.serialisation import Templates


def moves(crate: str) -> PassOn[str]:
    """A crate moves on, passed on."""
    return PassOn(crate)


def ready(ship: Net) -> bool:
    """No crate is on the ship's deck, nor waits in the hatch of its hold."""
    return not ship.place("Deck").tokens and not ship.subnet("Hold").place("Hatch").tokens


def sail(ship: Net) -> PassOn[Net]:
    """A ship puts to sea, passed on: its nets go with it."""
    return PassOn(ship)


def scrap(ship: Net) -> None:
    """A ship is broken up: nothing is put back, and what is reserved in it is cancelled."""
    return None


@Templates.template("Hold")
def hold() -> Net:
    """The ``Hold`` template: ``Hatch -Settle-> Bay``, with ``Hatch`` its port and
    ``Settle`` waiting for its launch. No parameters, no tokens."""
    return NetOperations.build([
        Place("Hatch", str, port=True),
        Place("Bay", str),
        Transition(
            "Settle", moves, inputs=[Arcs.take("crate", "Hatch")],
            outputs=[Arcs.output("crate", "Bay", passes_on="crate")],
            waits_for_launch=True,
        ),
    ])


@Templates.template("Ship")
def ship() -> Net:
    """The ``Ship`` template: ``Deck``, holding one crate, ``"Crate"``, and the
    subnet place ``Hold``, a ``Hold``, with ``Stow`` from the deck
    into the hold's port ``Hatch``. No parameters."""
    return NetOperations.build([
        Place("Deck", str, ["Crate"]),
        SubnetPlace("Hold", hold()),
        Transition(
            "Stow", moves,
            inputs=[Arcs.take("crate", "Deck")],
            outputs=[Arcs.output("crate", Port("Hold", "Hatch"), passes_on="crate")],
        ),
    ])


@petri_net(name="harbour", description="A ship stows its crate in its hold, sails and is scrapped")
def harbour() -> Net:
    return NetOperations.build([
        Place("Quay", Net, [ship()], nested=True),
        Place("Sea", Net, nested=True),
        Transition("Sail", sail, inputs=[Arcs.take("ship", "Quay", filter=Filters.function(ready))],
                   outputs=[Arcs.output("ship", "Sea", passes_on="ship")]),
        Transition("Scrap", scrap, inputs=[Arcs.take("ship", "Sea", cancels_reserved=True)]),
    ])
