"""Where firings on both sides of a port hold one token there, the refusal to fire a
transition that would take it, and what the net waits for, name the firing that the list
of holders puts first (``NetOperations.token_held_by``): the first to take hold, and at one
instant the firing of the net around."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from petritype import (
    Arcs, Clock, FreeTokenWaiting, Net, NetOperations, Place, Port, SubnetPlace, Transition, TokensBeingReadError,
)

pytestmark = pytest.mark.asyncio
NINE = datetime(2026, 12, 29, 9, tzinfo=timezone.utc)
PORT = Port("Shed", "Door")


def reads(name, place) -> Transition:
    async def look(crate):
        """In flight until it is cancelled."""
        await asyncio.Event().wait()

    return Transition(name, look, inputs=[Arcs.read("crate", place)])


def takes(name, place) -> Transition:
    return Transition(name, lambda crate: None, inputs=[Arcs.take("crate", place)], inline=True)


def yard() -> Net:
    shed = NetOperations.build([
        Place("Door", str, ["pears"], port=True), reads("Inside", "Door"),
    ], exposed=True, template="Shed")
    return NetOperations.build(
        [SubnetPlace("Shed", shed), reads("Around", PORT), takes("Grab", PORT)], template="Yard", clock=Clock.simulated(NINE),
    )


async def ensure_named(net: Net, transition: str) -> None:
    shed = net.subnet("Shed")
    assert shed is not None
    [token_id] = shed.place("Door").token_ids
    held_by = NetOperations.token_held_by(net, PORT, token_id)
    assert len(held_by) == 2 and held_by[0].transition == transition
    with pytest.raises(TokensBeingReadError) as refused:
        await NetOperations.fire(net, "Grab")
    assert (refused.value.holder, refused.value.firing) == (transition, held_by[0].firing)
    waiting = NetOperations.waiting(net)
    assert isinstance(waiting, FreeTokenWaiting)
    assert (waiting.holder.transition, waiting.holder.firing) == (transition, held_by[0].firing)
    assert f"firing {held_by[0].firing} of transition {transition!r}" in waiting.words
    await NetOperations.cancel_in_flight(net)


async def test_at_one_instant_the_firing_of_the_net_around_is_named():
    net = yard()
    await NetOperations.fire(net.subnet("Shed"), "Inside")
    await NetOperations.fire(net, "Around")
    await ensure_named(net, "Around")


async def test_at_two_instants_the_first_to_take_hold_is_named():
    net = yard()
    await NetOperations.fire(net.subnet("Shed"), "Inside")
    NetOperations.advance(net, by=timedelta(seconds=1))
    await NetOperations.fire(net, "Around")
    await ensure_named(net, "Inside")
