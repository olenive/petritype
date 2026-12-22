"""What is due in a net a firing holds, reserved or in flight, taken or read with its token
or held at one of its ports, once a clock that stands still has come to it. A try and a
timed transition there launch at no call while the net is held, and the clock is not
advanced past them (``rules/firing.md`` 27, ``rules/nets-inside-nets.md`` 5 and 20,
``rules/time.md`` 15); once the firing has let the net go they do. A deadline between tries
fails its firing at the next call that lands though the net is read, or held at a port
(``rules/firing.md`` 2), and a recheck is made as the net is read (PROTOCOL.md §6.3). No
test sleeps: a function on a thread waits at a gate."""

import asyncio
import datetime
import threading
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, ExternalState, Net, NetOperations, PassOn, Place, Port, SubnetPlace, Timings, Transition,
    TransitionStatuses,
)
from petritype.core.net_components import DueFirstError

NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)

HOLDS = ["takes its token", "takes its token through a port", "reads its token", "reads its token through a port",
         "holds its port"]
HOW = pytest.mark.parametrize("how", ["reserved", "in flight"])


def till(what: str) -> Net:
    """A net with ``what`` due a minute past nine, once ``begun``, and ``Door``, a port."""
    door = Place("Door", int, [1], port=True)
    if what in ("a try", "a deadline"):
        calls: list[int] = []

        def charge(order: int) -> int:
            calls.append(order)
            if len(calls) == 1:
                raise ValueError("declined")
            return order

        wait, more = (1, {}) if what == "a try" else (2, {"net_time_deadline": Timings.after(MINUTE)})
        return NetOperations.build([
            door, Place("Orders", int, [7]), Place("Paid", int),
            Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                       inline=True, tries=2, wait_between_tries=Timings.after(wait * MINUTE), **more),
        ], exposed=True)
    more = {"timing": Timings.after(MINUTE)} if what == "a timed transition" else \
        {"reads_external_state": ExternalState(what="the sky", recheck_every=MINUTE)}
    return NetOperations.build([
        door, Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, **more),
    ], exposed=True)


class Yard:
    """``net``, whose ``Move`` holds the ``till`` as ``holds`` says, its function on a thread
    at a gate; what is due in the till a minute past nine is the clock's reading."""

    def __init__(self, holds: str, what: str) -> None:
        self.gate, self.till, self.what = threading.Event(), till(what), what

        def move(**_handed: Any) -> Any:
            assert self.gate.wait(5), "the test never opened the gate"
            return PassOn(_handed["till"]) if holds.startswith("takes") else None

        port = holds.endswith("through a port")
        bay = Place("Bay", Net, [self.till], nested=True, stepping="passive", port=port)
        at = Port("Desk", "Bay") if port else "Bay"
        if holds == "holds its port":
            desk, arc = [SubnetPlace("Desk", self.till, stepping="passive")], Arcs.read("till", Port("Desk", "Door"))
        else:
            desk = [SubnetPlace("Desk", NetOperations.build([bay], exposed=True)) if port else bay]
            arc = Arcs.take("till", at) if holds.startswith("takes") else Arcs.read("till", at)
        self.net = NetOperations.build([
            *desk, Place("Moved", Net, nested=True, stepping="passive"), Place("Go", int, [1]),
            Transition("Move", move, inputs=[arc, Arcs.take("go", "Go")], waits_for_launch=True,
                       outputs=[Arcs.output("moved", "Moved", passes_on="till")] if holds.startswith("takes") else []),
        ], exposed=True, clock=Clock.simulated(NINE))

    async def held(self, how: str) -> Any:
        """The till begun, then held, the clock at what is due there; its firing between
        tries, if any."""
        firing = None
        if self.what in ("a try", "a deadline"):
            firing = await NetOperations.fire(self.till, "Charge")
            assert firing is not None and firing.between_tries
        elif self.what == "a recheck":
            TransitionStatuses.of(self.till, "Charge")
        await NetOperations.fire(self.net, "Move")
        if how == "in flight":
            await NetOperations.launch(self.net, "Move")
        assert NetOperations.advance(self.net) == NINE + MINUTE
        return firing

    async def let_go(self, how: str) -> None:
        self.gate.set()
        if how == "reserved":
            await NetOperations.cancel(self.net, "Move")
        else:
            await NetOperations.until_returned(self.net)
            await NetOperations.catch_up(self.net)

    def may_go_on(self) -> bool:
        """Whether the clock may be advanced past what is due."""
        try:
            NetOperations.advance(self.net, by=MINUTE / 60)
        except DueFirstError:
            return False
        return True


@HOW
@pytest.mark.parametrize("what", ["a try", "a timed transition"])
@pytest.mark.parametrize("holds", HOLDS)
def test_what_would_launch_in_a_net_a_firing_holds_waits_until_it_lets_go(holds: str, what: str, how: str):
    async def go() -> None:
        yard = Yard(holds, what)
        try:
            await yard.held(how)
            for call in (NetOperations.catch_up, NetOperations.fire, NetOperations.step):
                await call(yard.net)
                assert yard.till.place("Paid").tokens == [] and not yard.may_go_on()
                assert NetOperations.next_due(yard.net) == NINE + MINUTE
        finally:
            yard.gate.set()
        await yard.let_go(how)
        await NetOperations.catch_up(yard.net)
        if what == "a timed transition":
            await NetOperations.fire(yard.till, "Charge")
        assert yard.till.place("Paid").tokens == [7] and yard.may_go_on()

    asyncio.run(go())


@HOW
@pytest.mark.parametrize("holds", [each for each in HOLDS if not each.startswith("takes")])
def test_a_deadline_between_tries_fails_its_firing_in_a_net_that_is_read_or_held_at_a_port(holds: str, how: str):
    async def go() -> None:
        yard = Yard(holds, "a deadline")
        try:
            firing = await yard.held(how)
            assert not yard.may_go_on()
            await NetOperations.catch_up(yard.net)
            assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
            assert yard.till.place("Orders").tokens == [7] and yard.may_go_on()
        finally:
            yard.gate.set()
        await yard.let_go(how)

    asyncio.run(go())


@HOW
@pytest.mark.parametrize("holds", HOLDS)
def test_a_recheck_in_a_net_a_firing_holds_is_made_as_the_net_is_read(holds: str, how: str):
    async def go() -> None:
        yard = Yard(holds, "a recheck")
        try:
            await yard.held(how)
            assert not yard.may_go_on()
            TransitionStatuses.of(yard.till, "Charge")
            assert yard.may_go_on()
        finally:
            yard.gate.set()
        await yard.let_go(how)

    asyncio.run(go())
