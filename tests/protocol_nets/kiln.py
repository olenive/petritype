"""The shared conformance net ``kiln`` (PROTOCOL.md §5.1, §5.2, §6.6, §11): a
place's limits, its capacity and its minimum, in the places of the net and in a
net a token carries, so that a transcript shows each limit hold a firing back,
fill, leave tokens behind and refuse a write; and batch firing, one firing that
does its transition several times.

Pots arrive at ``Greenware``, a port, which holds six at most.
``Load`` takes exactly two into the ``Kiln``, which holds three at most, and waits
for its launch, two firings at most at a time: one reserved has room for its two
pots in the kiln, a second has none. ``Fire`` takes every pot of the kiln onto
the ``Shelf``, which keeps two. ``Pack`` takes one pot from the shelf, as a list
of one (``list_of=1``), and a crate from ``Crates`` and moves the pot into the
crate's ``Slots``, which holds two at most: a full crate is passed over. ``Sell``
takes every pot of the shelf but the two it keeps into ``Sold``. Each of these
transition functions passes its pots on, and ``Pack`` its crate. Lumps of clay arrive
at ``Clay``, a port which has no limits. ``Throw`` fires in batches, 2 times at least
and 3 at most: each time takes two lumps, reads the ``Wheel``'s one token and throws
one new pot into ``Greenware``, named ``pot-`` and the id of that time's first lump.
Inspectors arrive at ``Inspectors``, the third port, empty at first. ``Inspect``,
declared last, takes one, reads the oldest pot of the shelf and waits for its launch,
four firings at most at a time: while they are reserved the pot they read is neither
removed nor replaced. It puts nothing anywhere.
``Glaze``, a quantitative place and a port, holds up to 10 litres of glaze, none at
first. ``Thin`` and ``Thin Rechecked`` each take 1 litre of it and put back, along
``thinned``, the 1.5 litres their transition function gives, no more than the net
parameter ``load``, 2.0 at first. Each waits for its launch, so that ``load`` may be set
between a firing's reservation and its launch. ``Thin`` goes by the most its firing
began with, and ``Thin Rechecked``, which declares ``recheck_limits_when_landing``, by
that and by the most as its firing lands.
The control ``break_one`` removes the oldest pot of the shelf, the others keeping
their ids, and is refused where that would leave the shelf below its minimum;
``glaze_one`` replaces the oldest pot not yet glazed by the same pot glazed, its id
kept. Each reads the shelf and gives one command, or nothing when there is no such
pot. ``load_switch`` switches ``Load`` on and off, ``launch_load`` launches its oldest
reservation, refused while it is switched off, and ``cancel_load`` cancels it.

Its names, places, transitions, template, controls and seed match its Rust twin's
(PROTOCOL.md §11), so that both runners replay
``tests/protocol/28_a_place_s_limits.json`` and ``29_batch_firing.json``. A crate
is a net built from the registered template ``crate``, exposed, so that ``Crates``
is serializable through it.
"""

from typing import Optional

from pydantic import BaseModel

from petritype import ControlSpec, PassOn, QuantitativePlace, Results, petri_net
from petritype.core.net_components import Arcs, NestedNets, Net, NetOperations, Parameter, Place, Transition
from petritype.core.serialisation import Templates
from petritype.runtime import Remove, Replace


class Pot(BaseModel):
    """A pot, known by its id."""

    id: str


class Lump(BaseModel):
    """A lump of clay, known by its id."""

    id: str


class Inspector(BaseModel):
    """An inspector, known by their id."""

    id: str


@Templates.template("crate")
def crate_template(pots: tuple[str, ...] = ()) -> Net:
    """The ``crate`` template: one place, ``Slots``, of pots, holding two at most,
    with the pots named by ``pots`` in order (none by default, as a saved crate is
    rebuilt before its marking is loaded), and no transitions. Exposed."""
    return NetOperations.build([Place("Slots", Pot, [Pot(id=pot) for pot in pots], capacity=2)], exposed=True)


def crate(*pots: str) -> Net:
    """A crate built from the template, holding ``pots``."""
    return crate_template(pots)


def pass_on_each(pots: list[Pot]) -> list[PassOn[Pot]]:
    """Each pot, passed on."""
    return [PassOn(pot) for pot in pots]


def pack(pot: list[Pot], crate: Net) -> PassOn[Net]:
    """The one pot taken, from its list of one, is moved into the crate's ``Slots``,
    and the crate is passed on."""
    NestedNets.put(crate, "Slots", [PassOn(pot[0])])
    return PassOn(crate)


def throw(lumps: list[Lump], wheel: str) -> list[Pot]:
    """One new pot a time, named ``pot-`` and the id of that time's first lump: the
    lumps come in the order of the times, two for each."""
    return [Pot(id=f"pot-{lump.id}") for lump in lumps[::2]]


def inspect(inspector: Inspector, pot: Pot) -> None:
    """The pot is looked at: nothing is put anywhere."""


def thin() -> Results:
    """The glaze thinned, in litres: always 1.5."""
    return Results(thinned=1.5)


GLAZED = "-glazed"


def break_one(_clicked: object, net: Net) -> Optional[Remove]:
    """The oldest pot of the shelf removed, or nothing when the shelf holds none."""
    ids = net.place("Shelf").token_ids
    return Remove("Shelf", ids[0]) if ids else None


def glaze_one(_clicked: object, net: Net) -> Optional[Replace]:
    """The oldest pot of the shelf not yet glazed replaced by the same pot glazed, its
    id with ``-glazed`` appended, or nothing when the shelf holds no such pot."""
    shelf = net.place("Shelf")
    for token_id, pot in zip(shelf.token_ids, shelf.tokens):
        if not pot.id.endswith(GLAZED):
            return Replace("Shelf", token_id, Pot(id=pot.id + GLAZED))
    return None


CONTROLS = {
    "break_one": ControlSpec("Shelf", "button", "Break One", break_one),
    "glaze_one": ControlSpec("Shelf", "button", "Glaze One", glaze_one),
    "load_switch": ControlSpec.switch("Load", "Load On"),
    "launch_load": ControlSpec.launch("Load", "Launch Load"),
    "cancel_load": ControlSpec.cancel("Load", "Cancel Load"),
}


@petri_net(
    name="kiln",
    description="Pots are loaded, fired, shelved and packed within their places' limits",
    controls=CONTROLS,
)
def kiln() -> Net:
    return NetOperations.build([
        Place("Greenware", Pot, port=True, capacity=6),
        Place("Kiln", Pot, capacity=3),
        Place("Shelf", Pot, minimum=2),
        Place("Crates", Net, [crate("s1", "s2"), crate()], nested=True),
        Place("Sold", Pot),
        Place("Clay", Lump, port=True),
        Place("Wheel", str, ["wheel"]),
        Place("Inspectors", Inspector, port=True),
        QuantitativePlace("Glaze", "real", 0.0, capacity=10.0, port=True),
        Transition(
            "Load", pass_on_each,
            inputs=[Arcs.take("pots", "Greenware", list_of=2)],
            outputs=[Arcs.output("loaded", "Kiln", passes_on="pots")],
            waits_for_launch=True, auto_concurrency=2,
        ),
        Transition(
            "Fire", pass_on_each,
            inputs=[Arcs.take("pots", "Kiln", list_of="all", at_least=1)],
            outputs=[Arcs.output("fired", "Shelf", passes_on="pots")],
        ),
        Transition(
            "Pack", pack,
            inputs=[
                Arcs.take("pot", "Shelf", list_of=1),
                Arcs.take("crate", "Crates", reaches=(Arcs.reach("Slots", passes_on="pot"),)),
            ],
            outputs=[Arcs.output("packed", "Crates", passes_on="crate")],
        ),
        Transition(
            "Sell", pass_on_each,
            inputs=[Arcs.take("pots", "Shelf", list_of="all", at_least=1)],
            outputs=[Arcs.output("sold", "Sold", passes_on="pots")],
        ),
        Transition(
            "Throw", throw,
            inputs=[Arcs.take("lumps", "Clay", list_of=2), Arcs.read("wheel", "Wheel")],
            outputs=[Arcs.output("thrown", "Greenware")],
            batch_at_least=2, batch_at_most=3,
        ),
        Transition(
            "Inspect", inspect,
            inputs=[Arcs.take("inspector", "Inspectors"), Arcs.read("pot", "Shelf")],
            waits_for_launch=True, auto_concurrency=4,
        ),
        Transition(
            "Thin", thin,
            inputs=[Arcs.take("glaze", "Glaze", amount=1.0)],
            outputs=[Arcs.output("thinned", "Glaze", at_most=Parameter("load"))],
            waits_for_launch=True,
        ),
        Transition(
            "Thin Rechecked", thin,
            inputs=[Arcs.take("glaze", "Glaze", amount=1.0)],
            outputs=[Arcs.output("thinned", "Glaze", at_most=Parameter("load"), recheck_limits_when_landing=True)],
            waits_for_launch=True,
        ),
    ], params={"load": 2.0})
