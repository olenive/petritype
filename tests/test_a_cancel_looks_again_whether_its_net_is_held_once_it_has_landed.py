"""A cancel first lands in every net of its tree, and may give another call its turn as it
stops an async function out of time there. A net a firing holds by then is refused, as
before the landing: with its token, or at one of its ports (rules/nets-inside-nets.md 5,
20). What was under way in it stays. A net that has left the tree by then is no longer that
of a cancel of the net around it. No test waits by time: the clocks read a source moved by
hand."""

import asyncio
import threading
from typing import Any, Awaitable, Callable

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, Firing, HeldByFiringError, ManualTime, NestedNets, Net, NetOperations, PassOn, Place, Port,
    SubnetHeldError, SubnetPlace, Transition,
)
from tests.test_a_cancel_ends_what_was_under_way_when_it_asked import MINUTE, NINE, fired, how, in_a_turn_of, nodes

CALLS: dict[str, Callable[[Net], Awaitable[Any]]] = {
    "a cancel of all under way": NetOperations.cancel_in_flight,
    "a cancel of one firing": lambda net: NetOperations.cancel(net, "Hold Bay"),
}
HOLDS = ["reads its token", "takes its token", "holds its port"]


class Yard:
    """A net around ``yard``, where ``Park``, async, is out of time, and ``bay``, where
    ``Hold`` is reserved. ``Move``, launched or reserved, holds ``bay`` as ``holds`` says."""

    def __init__(self, holds: str, reserved: bool) -> None:
        self.gate, source = threading.Event(), ManualTime(NINE)
        self.yard = NetOperations.build(nodes("Yard", 60), exposed=True)
        self.bay = NetOperations.build([*nodes("Bay"), Place("Door", int, [1], port=True)], exposed=True)
        takes = holds == "takes its token"

        def move(bay: Any) -> Any:
            assert self.gate.wait(5), "the test never opened the gate"
            return PassOn(bay) if takes else None

        place = SubnetPlace("Bay", self.bay, stepping="passive") if holds == "holds its port" \
            else Place("Bay", Net, [self.bay], nested=True, stepping="passive")
        arc = Arcs.take("bay", "Bay") if takes else \
            Arcs.read("bay", Port("Bay", "Door") if holds == "holds its port" else "Bay")
        self.net = NetOperations.build([
            SubnetPlace("Yard", self.yard), place,
            Transition("Move", move, inputs=[arc], waits_for_launch=reserved,
                       outputs=[Arcs.output("out", "Bay", passes_on="bay")] if takes else []),
        ], exposed=True, clock=Clock.simulated(NINE, source=source))
        self.source = source

    async def begun(self) -> tuple[Firing, Firing]:
        """``Hold`` reserved and ``Park`` out of time, no call having looked."""
        hold, park = await fired(self.bay, "Hold Bay"), await fired(self.yard, "Park Yard")
        await asyncio.sleep(0)  # it begins
        self.source.move_on(MINUTE)
        return hold, park


@pytest.mark.parametrize("reserved", [True, False], ids=["reserved", "in flight"])
@pytest.mark.parametrize("holds", HOLDS)
@pytest.mark.parametrize("call", CALLS)
def test_a_cancel_of_a_net_held_as_the_cancel_lands_around_it_is_refused(
    call: str, holds: str, reserved: bool, monkeypatch: pytest.MonkeyPatch,
):
    async def go() -> None:
        yard, late = Yard(holds, reserved), []
        hold, park = await yard.begun()

        async def meanwhile() -> None:
            late.append(await fired(yard.net, "Move"))

        given = in_a_turn_of(monkeypatch, "landing", yard.yard, meanwhile)
        try:
            with pytest.raises(SubnetHeldError if holds == "holds its port" else HeldByFiringError):
                await CALLS[call](yard.bay)
            assert given and how(park) == "timed_out", "what was out of time has failed"
            assert hold.outcome is None and hold._flight.cancel is None and late[0].outcome is None
        finally:
            yard.gate.set()
        if reserved:
            await NetOperations.launch(yard.net, "Move")
        await NetOperations.wait(yard.net, late)
        await CALLS[call](yard.bay)
        assert late[0].outcome.landed and how(hold) == "cancelled", "let go of, it is cancelled"

    asyncio.run(go())


@pytest.mark.parametrize("holds", HOLDS)
@pytest.mark.parametrize("call", CALLS)
def test_a_cancel_of_a_net_held_before_it_is_refused_at_once(call: str, holds: str):
    """It lands nothing: ``Park``, out of time since, has not failed."""
    async def go() -> None:
        yard = Yard(holds, True)
        hold, park = await fired(yard.bay, "Hold Bay"), await fired(yard.yard, "Park Yard")
        await fired(yard.net, "Move")
        yard.source.move_on(MINUTE)
        with pytest.raises(SubnetHeldError if holds == "holds its port" else HeldByFiringError):
            await CALLS[call](yard.bay)
        assert park.outcome is None and hold.outcome is None
        await NetOperations.cancel_in_flight(yard.net)

    asyncio.run(go())


@pytest.mark.parametrize("reserved", [True, False], ids=["reserved", "in flight"])
@pytest.mark.parametrize("holds", HOLDS)
def test_a_cancel_of_the_net_around_ends_the_firing_that_holds_it_too(
    holds: str, reserved: bool, monkeypatch: pytest.MonkeyPatch,
):
    """``Move`` is launched before the cancel asks, so it is the cancel's. Its function runs
    on where it was in flight, and keeps the token: ``Hold`` then ends once it has returned."""
    async def go() -> None:
        yard, late = Yard(holds, reserved), []
        hold, park = await yard.begun()

        async def meanwhile() -> None:
            late.append(await fired(yard.net, "Move"))

        in_a_turn_of(monkeypatch, "landing", yard.yard, meanwhile)
        try:
            assert await NetOperations.cancel_in_flight(yard.net) == [*late, hold]
            keeps = not reserved and holds != "holds its port"
            assert how(park) == "timed_out" and how(late[0]) == "cancelled" and how(hold) == (None if keeps else "cancelled")
            records = AbandonedFunctions.of(yard.net)
        finally:
            yard.gate.set()
        for record in records:
            await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(yard.net)
        assert how(hold) == "cancelled"

    asyncio.run(go())


def test_a_cancel_of_the_net_around_leaves_a_net_that_left_the_tree(monkeypatch: pytest.MonkeyPatch):
    """The program cancels ``Hold``, takes the token of ``Bay``'s net out, and reserves
    ``Hold`` there again, while the cancel lands."""
    async def go() -> None:
        yard, late = Yard("reads its token", True), []
        hold, park = await yard.begun()

        async def meanwhile() -> None:
            await NetOperations.cancel(yard.bay, "Hold Bay")
            NestedNets.remove(yard.net, "Bay", yard.net.place("Bay").token_ids[0])
            late.append(await fired(yard.bay, "Hold Bay"))

        in_a_turn_of(monkeypatch, "landing", yard.yard, meanwhile)
        assert await NetOperations.cancel_in_flight(yard.net) == [], "the calls made meanwhile ended the others"
        assert how(park) == "timed_out" and how(hold) == "cancelled" and late[0].outcome is None and late[0]._flight.cancel is None

    asyncio.run(go())
