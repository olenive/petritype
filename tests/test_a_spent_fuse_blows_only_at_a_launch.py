"""A run's limit on firings, its fuse (``RunContext.error_after_n_firings``), once spent
raises ``TooManyFiringsError`` only as the run is about to launch one firing more, in
its own net and in the nets inside it, one firing at a time or concurrently alike: never
for a transition that waits for a free token, is outranked, or would be reserved. The
error names the transition and its net, by where that net is from the run's net."""

import asyncio
from typing import Any

import pytest

from petritype import (
    Arcs, ExecutionMode, Net, NetOperations, Place, RunContext, Runner, SubnetPlace, TooManyFiringsError,
    Transition,
)

MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]


def check(order: int) -> None:
    return None


def charge(order: int) -> int:
    return order


def note(note: int) -> int:
    return note


def till() -> Net:
    """``Check``, of priority 2, waits for its launch and reads the order; ``Charge``,
    of priority 1, takes it; ``Note``, of priority 0, takes a note. Once ``Check`` is
    reserved, ``Charge`` waits for a free token and outranks ``Note``: nothing can
    launch."""
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int), Place("Notes", int, [1]), Place("Noted", int),
        Transition("Check", check, inputs=[Arcs.read("order", "Orders")], inline=True, waits_for_launch=True,
                   priority=2),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   inline=True, priority=1),
        Transition("Note", note, inputs=[Arcs.take("note", "Notes")], outputs=[Arcs.output("noted", "Noted")],
                   inline=True),
    ], exposed=True)


def run_of(inner: Net, where: str) -> Net:
    """The net a run goes through: ``inner`` itself, or a net holding it in a subnet
    place or carried by a token."""
    if where == "its own net":
        return inner
    if where == "a subnet":
        return NetOperations.build([SubnetPlace("Till", inner)], exposed=True)
    return NetOperations.build([Place("Tills", Net, [inner], nested=True)], exposed=True)


WHERE = {"its own net": "", "a subnet": " (in the net of the subnet place 'Till')",
         "a token": " (in the net of token 1 of place 'Tills')"}


@pytest.mark.parametrize("where", list(WHERE))
@pytest.mark.parametrize("mode", MODES)
def test_a_spent_fuse_does_not_blow_where_nothing_can_launch(mode: ExecutionMode, where: str):
    """The fuse is 0 and ``Check`` is reserved: ``Charge`` waits for the order and
    outranks ``Note``, so nothing launches, and the run ends waiting for ``Check``'s
    launch. One firing at a time, the fuse blew for ``Charge`` in the run's own net, and
    for "an inner net" below it, in either mode."""
    inner = till()

    ctx = RunContext(run_of(inner, where), mode=mode, error_after_n_firings=0)

    async def go() -> Any:
        assert (await NetOperations.fire(inner, "Check")).reserved
        return await Runner.run(ctx)

    summary = asyncio.run(go())
    assert summary.quiesced is False and summary.waiting is not None
    assert (summary.waiting.kind, summary.waiting.transition) == ("launch", "Check")
    assert ctx.n_launched == 0 and list(inner.place("Noted").tokens) == []


@pytest.mark.parametrize("where", list(WHERE))
@pytest.mark.parametrize("mode", MODES)
def test_a_spent_fuse_blows_at_a_launch_naming_the_transition_and_its_net(mode: ExecutionMode, where: str):
    """The fuse is 0 and ``Note`` alone can launch: the run raises as it is about to
    launch it, naming ``Note`` and where its net is; nothing is taken. Below the run's
    own net the error named "an inner net"."""
    inner = NetOperations.build([
        Place("Notes", int, [1]), Place("Noted", int),
        Transition("Note", note, inputs=[Arcs.take("note", "Notes")], outputs=[Arcs.output("noted", "Noted")],
                   inline=True),
    ], exposed=True)
    ctx = RunContext(run_of(inner, where), mode=mode, error_after_n_firings=0)
    with pytest.raises(TooManyFiringsError) as blown:
        asyncio.run(Runner.run(ctx))
    assert str(blown.value) == (
        f"error_after_n_firings=0 spent after 0 firings, and transition 'Note'{WHERE[where]} was about to launch"
    )
    assert list(inner.place("Notes").tokens) == [1] and ctx.n_launched == 0
