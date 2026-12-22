"""A net a firing holds, taken with its token by a firing reserved or in flight, stays in
the tree of the net it was taken from, from an ordinary place and through a subnet's port
alike: a summary counts its firings (``rules/firing.md`` 7, PROTOCOL.md §6.3, §7.2). The till rests at ``Bay`` and ``Move`` takes it. No test
sleeps: the clock stands still, and a function on a thread waits at a gate."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExternalState, Net, NetOperations, PassOn, Place, Port, SubnetPlace, Timings, Transition,
    TransitionStatuses,
)

NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)

# Where ``Move`` takes the till from, as the net asked sees it.
WHERE = ["a place", "a port", "a place of a net inside", "a port of a net inside"]
HELD = ["reserved", "in flight"]


class Declined(Exception):
    """The card was declined."""


def charge(order: int) -> int:
    raise Declined("declined")


def same(x: Any) -> Any:
    return x


def till(what: str) -> Net:
    """A net with something due a minute past nine, once ``begun`` has touched it."""
    if what in ("a try", "a deadline"):
        wait, more = (MINUTE, {}) if what == "a try" else (2 * MINUTE, {"net_time_deadline": Timings.after(MINUTE)})
        return NetOperations.build([
            Place("Orders", int, [1]), Place("Paid", int),
            Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                       inline=True, tries=2, wait_between_tries=Timings.after(wait), **more),
        ], exposed=True)
    more = {"timing": Timings.after(MINUTE)} if what == "a timed transition" else \
        {"reads_external_state": ExternalState(what="the sky", recheck_every=MINUTE)}
    return NetOperations.build([
        Place("Bells", int, [1]), Place("Rung", int),
        Transition("Ring", same, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Rung")], inline=True,
                   **more),
    ], exposed=True)


async def begun(inner: Net, what: str) -> None:
    if what in ("a try", "a deadline"):
        firing = await NetOperations.fire(inner, "Charge")
        assert firing is not None and firing.between_tries
    elif what == "a recheck":
        TransitionStatuses.of(inner, "Ring")  # a reading: the answer is kept, for a minute


class Yard:
    """The net asked, ``net``; ``holder``, the net ``Move`` is a transition of; and
    ``desk``, the subnet whose port the till rests at, where it is one."""

    def __init__(self, where: str, inner: Net) -> None:
        self.gate, self.till = threading.Event(), inner

        def move(till: Net) -> PassOn[Net]:
            assert self.gate.wait(5), "the test never opened the gate"
            return PassOn(till)

        port = "port" in where
        bay = Place("Bay", Net, [inner], nested=True, stepping="passive", port=port)
        self.desk = NetOperations.build([bay], exposed=True) if port else None
        inside = "inside" in where
        self.holder = NetOperations.build([
            bay if self.desk is None else SubnetPlace("Desk", self.desk), Place("Moved", Net, nested=True, stepping="passive"),
            Transition("Move", move, inputs=[Arcs.take("till", Port("Desk", "Bay") if port else "Bay")],
                       outputs=[Arcs.output("till", "Moved", passes_on="till")], waits_for_launch=True),
        ], exposed=True, **({} if inside else {"clock": Clock.simulated(NINE)}))
        self.net = self.holder if not inside else NetOperations.build(
            [SubnetPlace("Block", NetOperations.build([SubnetPlace("Yard", self.holder)], exposed=True))],
            exposed=True, clock=Clock.simulated(NINE),
        )

    async def take(self, how: str) -> None:
        reserved = await NetOperations.fire(self.holder, "Move")
        assert reserved is not None and reserved.reserved
        if how == "in flight":
            await NetOperations.launch(self.holder, "Move")

    async def let_go(self, how: str) -> None:
        """``Move`` lands, or, reserved, is cancelled."""
        self.gate.set()
        if how == "reserved":
            await NetOperations.cancel(self.holder, "Move")
        else:
            await NetOperations.until_returned(self.holder)
            await NetOperations.catch_up(self.holder)


def counted(net: Optional[Net]) -> Optional[tuple[int, int, int]]:
    """A summary's firings reserved, in flight and between tries."""
    if net is None:
        return None
    summary = NetOperations.in_flight_summary(net)
    return summary.reserved, summary.in_flight, summary.between_tries


@pytest.mark.parametrize("how", HELD)
@pytest.mark.parametrize("where", WHERE)
def test_a_summary_counts_the_firings_of_a_net_a_firing_holds(where: str, how: str):
    """The till's one firing is between tries throughout: counted at rest, while
    ``Move`` holds the till, and once ``Move`` has let it go, in the net around and in
    the subnet it was taken from until it has landed elsewhere."""
    async def go() -> None:
        yard = Yard(where, till("a try"))
        await begun(yard.till, "a try")
        subnet = None if yard.desk is None else (0, 0, 1)
        assert (counted(yard.net), counted(yard.desk)) == ((0, 0, 1), subnet)
        await yard.take(how)
        move = (1, 0, 1) if how == "reserved" else (0, 1, 1)
        assert (counted(yard.net), counted(yard.holder), counted(yard.desk)) == (move, move, subnet)
        assert counted(yard.till) == (0, 0, 1), "as the net held says"
        await yard.let_go(how)
        landed = None if yard.desk is None else subnet if how == "reserved" else (0, 0, 0)
        assert (counted(yard.net), counted(yard.desk)) == ((0, 0, 1), landed)

    asyncio.run(go())
