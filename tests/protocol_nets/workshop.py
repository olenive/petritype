"""The shared conformance net ``workshop`` (PROTOCOL.md §6.3, §7.1, §11, §12.7):
pots glazed on a bench and unloaded from a kiln through its port, where a
cracked pot fails the firing that holds it, so that a transcript shows a failed
firing that gives its token back, also for a firing that took its token from a
port place of a subnet; a pot moulded into what the transition has no output for,
a failure of kind ``result``; and a pot that dries far longer than its transition's
real-time limit, a failure of kind ``timed_out`` whose function is abandoned and
holds the net until it returns, and a cracked one whose abandoned function then
raises; a pot packed while the workshop runs, whose
reserved firing a cancel ends without stopping the run and whose launch, for a
cracked pot, fails and stops it; and a pot polished, tried again after its first
coat fails, which lands, and a cracked one whose last try fails, switching
``Polish`` off while the workshop runs on; and a pot shipped by an async transition
function, which lands, and a lost one, whose function is stopped at its limit, nothing
abandoned.

Its names, places, transitions, template and seed match its Rust twin's (PROTOCOL.md §11), so that both
runners replay ``tests/protocol/12_failures.json``. ``Bench`` and ``Shelf``
hold pots, which are strings; ``Kiln`` is a subnet place whose subnet has one
place, its port ``Hatch``, and no transition. ``Glaze`` takes a pot from the
bench and ``Unload`` takes one from the kiln's hatch, each passing it on to the
shelf, and each transition function fails for a pot whose text begins with
``"Cracked"``; a failed firing puts back what it took. ``Mould`` takes a pot from
``Clay`` and gives it along ``vase``, which is none of its outputs (its one output,
``pot``, goes to the shelf), so its result cannot be placed. ``Dry`` takes a pot from
``Rack`` and passes it on to the shelf, its function on a thread; a pot that dries is waited
for, not worked on, so ten calls of its function count as one thread against the thread
limit, each running on a thread of its own (``per_thread``). ``Pack`` takes a pot from
the shelf into ``Crate``, its function inline and failing for a cracked pot as ``Glaze``'s
does, and waits for its launch, so that a running workshop, which is ``"24/7"`` and idles at
rest, reserves it and leaves the launch to the host. ``Polish`` takes a pot from
``Rough`` and passes it on to the shelf, its function inline; it has 2 tries, its wait
between them the library's, doubling from one second, and is switched off when a
firing of it fails. Its function fails the first coat of every pot it has not polished
before, so a whole pot lands at its second try, and fails every coat of a cracked
pot, so a cracked pot fails at its second try. ``Ship`` takes a pot from ``Crate`` and
passes it on to ``Sent``; its function is async, a task of the runner's event loop that
takes no thread, so its launch changes no threads in use. It passes a pot on at once, and for one
whose text begins with ``"Lost"`` it awaits a van that never comes, far past its real-time
limit (below). The transcript loads the workshop again
on a simulated clock that stands still to show it, so that ``advance`` alone brings
the next try due. ``Dry`` and ``Mould`` are
declared first, so each is the one a step chooses once its place has a pot. Every place starts empty;
the transcript brings each pot in with ``inject``, so that one transition at most is
enabled at a time: into ``Bench``, the workshop's port, or into ``Hatch``, the
kiln's, addressed to the kiln by path. Every net not declared exposed is
encapsulated, and an encapsulated net shields the nets inside it: the program and
the runner write no place of a subnet of an encapsulated net, however they address
it. So the workshop is declared exposed, and the injects addressed to the kiln land
at ``Hatch``, the kiln's port; the kiln is encapsulated and takes them there because
``Hatch`` is its port. ``Bench`` stays marked as a port, where pots come in.

The workshop reads real time from a source of its own (``ManualTime``), which stands
still at ``OPENING`` until a drying pot moves it, so that how ``Dry`` fails does not
depend on how fast the machine is. ``Dry``'s function, once begun, moves that source on by
``DRYING`` seconds, past its ``real_time_limit`` of ``DRY_LIMIT`` seconds: its firing
has run out of time while the function runs, and the function is abandoned. The function
then cools for ``COOLING`` seconds of the machine's time, so that it still runs while the
host asks for the state and fires again, and returns, or, for a cracked pot, raises.
``Ship``'s function, for a lost pot, sets a timer outside its own task that moves the source
on by ``LOST_FOR`` seconds, past its ``real_time_limit`` of ``SHIP_LIMIT``, ``LOST_AFTER``
seconds of the machine's time later, and then awaits what never comes: by then it waits, so
the call that notices its limit passed stops it at once, and nothing is abandoned. So no
transition function can find its limit passed before it begins, and no limit but ``Dry``'s
and ``Ship``'s is ever reached.

The kiln's net is stamped with the template name ``Kiln`` by
``build(template=...)`` and not registered by that name: nothing in the protocol
rebuilds a subnet by its template's name (§12.5).
"""

import asyncio
import datetime
import time
from typing import Awaitable, Callable

from petritype import Clock, ManualTime, PassOn, Results, petri_net
from petritype.core.events import Port
from petritype.core.net_components import (
    Arcs,
    Net,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)


# Where the workshop's source of real time stands until a pot dries.
OPENING = datetime.datetime(2026, 12, 14, 8, 0, tzinfo=datetime.timezone.utc)
# How far a drying pot moves the workshop's real time on, and the most real time a firing
# of ``Dry`` may take, in seconds.
DRYING = 0.55
DRY_LIMIT = 0.05
# How long, in seconds of the machine's time, a dried pot cools in its abandoned function.
COOLING = 1.0
# The most real time a firing of ``Ship`` may take, in seconds; how long, in seconds of the
# machine's time, a lost pot's transition function waits before the workshop's real time moves
# on; and how far.
SHIP_LIMIT = 0.05
LOST_AFTER = 0.25
LOST_FOR = 0.55


class Cracked(Exception):
    """A pot that breaks in the hands of the firing that holds it."""


def handle(pot: str) -> PassOn[str]:
    """A whole pot is passed on; a cracked one fails the firing."""
    if pot.startswith("Cracked"):
        raise Cracked(f"{pot} broke")
    return PassOn(pot)


def mould(pot: str) -> Results:
    """The pot, given along ``vase``, which is no output of ``Mould``."""
    return Results(vase=pot)


def drying(source: ManualTime) -> Callable[[str], PassOn[str]]:
    """``Dry``'s function, on the workshop's source of real time."""

    def dry(pot: str) -> PassOn[str]:
        """The pot, passed on once it has dried, long after its firing ran out of time,
        and cooled; a cracked one breaks as it cools."""
        source.move_on(datetime.timedelta(seconds=DRYING))
        time.sleep(COOLING)
        if pot.startswith("Cracked"):
            raise Cracked(f"{pot} broke as it cooled")
        return PassOn(pot)

    return dry


class Streaky(Exception):
    """A coat that did not take: the pot needs another."""


def polishing() -> Callable[[str], PassOn[str]]:
    """``Polish``'s function, which knows the pots it has coated once, for one net."""
    coated: set[str] = set()

    def polish(pot: str) -> PassOn[str]:
        """A cracked pot breaks; any other is passed on at its second coat."""
        if pot.startswith("Cracked"):
            raise Cracked(f"{pot} broke")
        if pot not in coated:
            coated.add(pot)
            raise Streaky(f"{pot} needs another coat")
        return PassOn(pot)

    return polish


def shipping(source: ManualTime) -> Callable[[str], Awaitable[PassOn[str]]]:
    """``Ship``'s function, on the workshop's source of real time."""

    async def ship(pot: str) -> PassOn[str]:
        """A pot passed on at once; a lost one awaits a van that never comes, while a
        timer outside its task moves real time on past its limit."""
        if pot.startswith("Lost"):
            asyncio.get_running_loop().call_later(LOST_AFTER, source.move_on, datetime.timedelta(seconds=LOST_FOR))
            await asyncio.Event().wait()
        return PassOn(pot)

    return ship


def kiln() -> Net:
    """The ``Kiln`` template: one place, ``Hatch``, its port, and no transition.
    No parameters, no tokens."""
    return NetOperations.build([
        Place("Hatch", str, port=True),
    ], template="Kiln")


@petri_net(
    name="workshop",
    mode="24/7",
    description="Pots are glazed on a bench and unloaded from a kiln, and a cracked pot fails the firing that holds it",
)
def workshop() -> Net:
    source = ManualTime(OPENING)
    return NetOperations.build([
        Place("Bench", str, port=True),
        SubnetPlace("Kiln", kiln()),
        Place("Shelf", str),
        Place("Clay", str),
        Place("Rack", str),
        Place("Crate", str),
        Place("Rough", str),
        Place("Sent", str),
        Transition(
            "Dry", drying(source), inputs=[Arcs.take("pot", "Rack")], outputs=[Arcs.output("pot", "Shelf", passes_on="pot")],
            real_time_limit=DRY_LIMIT, per_thread=10,
        ),
        Transition("Mould", mould, inputs=[Arcs.take("pot", "Clay")], outputs=[Arcs.output("pot", "Shelf")]),
        Transition(
            "Glaze", handle, inputs=[Arcs.take("pot", "Bench")], outputs=[Arcs.output("pot", "Shelf", passes_on="pot")],
        ),
        Transition(
            "Unload", handle,
            inputs=[Arcs.take("pot", Port("Kiln", "Hatch"))],
            outputs=[Arcs.output("pot", "Shelf", passes_on="pot")],
        ),
        Transition(
            "Pack", handle, inputs=[Arcs.take("pot", "Shelf")], outputs=[Arcs.output("pot", "Crate", passes_on="pot")],
            inline=True, waits_for_launch=True,
        ),
        Transition(
            "Polish", polishing(), inputs=[Arcs.take("pot", "Rough")],
            outputs=[Arcs.output("pot", "Shelf", passes_on="pot")], inline=True, tries=2,
            switched_off_when_failed=True,
        ),
        Transition(
            "Ship", shipping(source), inputs=[Arcs.take("pot", "Crate")],
            outputs=[Arcs.output("pot", "Sent", passes_on="pot")], real_time_limit=SHIP_LIMIT,
        ),
    ], exposed=True, clock=Clock.real(source))
