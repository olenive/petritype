"""A cancel of all under way asks the cancel of each firing, then gives each async function
it stops a turn. Where its own task is cancelled in such a turn it goes no further, and
raises that; the firings reserved or between tries whose cancel it asked never launch, and
the first call that lands ends them as cancelled (rules/firing.md 23): once let go, in a net
a firing holds (rules/nets-inside-nets.md 20). On a clock that moves the protocol runner
makes that call itself, at once, as for a try that is due (PROTOCOL.md §6.3).

No test waits by time: the clocks stand still or read a source moved by hand."""

import asyncio
from typing import Any, Awaitable, Callable

import pytest

from petritype import (
    Arcs, Clock, Failed, Firing, Net, NetOperations, NotReservedError, PassOn, Place, SubnetPlace, Timings, Transition,
    TryLaunched,
)
from petritype.core.events import Nested
from tests.test_a_cancel_ends_what_was_under_way_when_it_asked import in_a_turn_of
from tests.test_a_cancel_waits_for_the_net_an_abandoned_function_keeps import (
    CANCELLED, LANDS, MINUTE, NINE, WAITS, fired, how,
)
from tests.test_a_wait_that_failed_at_a_parameter_ends_its_firing_whatever_call_comes_next import (
    close, loaded, woken_at_once,
)
from tests.test_the_wire_tells_the_clock import STILL


def yard(waits: str, **declared: Any) -> tuple[Net, Net]:
    """A net whose ``Park`` runs as a task until stopped, around ``Till``, where ``Charge``
    waits, and ``Move`` may hold it; and ``Till``."""
    async def park(x: int) -> None:
        await asyncio.Event().wait()

    def declined(x: int) -> None:
        raise ValueError("declined")

    till = NetOperations.build([
        Place("Orders", int, [7]),
        Transition("Charge", declined, inputs=[Arcs.take("x", "Orders")], inline=True, **(
            {"waits_for_launch": True} if waits == "reserved" else {"tries": 3, "wait_between_tries": Timings.after(MINUTE)}
        )),
    ], exposed=True)
    return NetOperations.build([
        Place("Cars", int, [1]), Transition("Park", park, inputs=[Arcs.take("x", "Cars")]),
        Place("Bay", Net, [till], nested=True, stepping="passive"),
        Transition("Move", lambda till: PassOn(till), inputs=[Arcs.take("till", "Bay")], waits_for_launch=True, inline=True,
                   outputs=[Arcs.output("out", "Bay", passes_on="till")]),
        Place("Bells", int, [1]), Transition("Ring", lambda x: None, inputs=[Arcs.take("x", "Bells")], inline=True),
    ], exposed=True, **declared), till


async def interrupted(
    net: Net, till: Net, meanwhile: Callable[[], Awaitable[Any]] = lambda: asyncio.sleep(0),
) -> tuple[Firing, Firing]:
    """``Park`` and ``Charge`` under way, and a cancel of all of ``net`` cancelled itself in
    the turn it gives ``Park`` to stop, in which ``meanwhile`` goes first."""
    park, charge = await fired(net, "Park"), await fired(till, "Charge")
    NetOperations.switch_off(net, "Park")
    await asyncio.sleep(0)  # ``Park`` begins

    async def cancelled_meanwhile() -> None:
        await meanwhile()
        cancel.cancel()
        await asyncio.sleep(0)

    with pytest.MonkeyPatch.context() as patch:
        given = in_a_turn_of(patch, "asked", net, cancelled_meanwhile)
        cancel = asyncio.ensure_future(NetOperations.cancel_in_flight(net))
        await asyncio.wait([cancel])
    assert given and cancel.cancelled(), "the interrupted call raises its own cancellation"
    assert charge._flight.cancel and how(charge) is None, "asked, and no call has landed since"
    return park, charge


@pytest.mark.parametrize("waits", WAITS)
@pytest.mark.parametrize("call", LANDS)
def test_the_first_call_that_lands_ends_what_the_cancel_had_asked(call: str, waits: str):
    async def go() -> None:
        net, till = yard(waits, clock=Clock.simulated(NINE))
        NetOperations.switch_off(net, "Move")
        told: list[Any] = []
        NetOperations.observe(net, lambda event, _path, _net: told.append(event.event if isinstance(event, Nested) else event))
        park, charge = await interrupted(net, till)
        if waits == "between tries":
            NetOperations.advance(net, by=MINUTE)
        found = await LANDS[call](net)
        assert how(park) == how(charge) == "cancelled" and till.place("Orders").tokens == [7]
        assert charge.outcome is not None and charge.outcome.error is not None
        assert str(charge.outcome.error.__cause__) == CANCELLED
        assert call != "a cancel" or found == [park, charge], "it hands back what it ended"
        await NetOperations.catch_up(net)
        assert [each.transition for each in told if isinstance(each, Failed)] == ["Park", "Charge"], "each told once"
        assert not any(isinstance(each, TryLaunched) for each in told)

    asyncio.run(go())


def test_no_call_launches_a_reservation_whose_cancel_was_asked():
    async def go() -> None:
        net, till = yard("reserved")
        _park, charge = await interrupted(net, till)
        with pytest.raises(NotReservedError):
            await NetOperations.launch(till, "Charge")
        assert how(charge) == "cancelled"

    asyncio.run(go())


@pytest.mark.parametrize("waits", WAITS)
def test_in_a_net_a_later_firing_holds_it_ends_once_that_lets_go(waits: str):
    async def go() -> None:
        net, till = yard(waits)
        park, charge = await interrupted(net, till, lambda: fired(net, "Move"))
        await NetOperations.catch_up(net)
        assert how(park) == "cancelled" and how(charge) is None, "held"
        assert (await NetOperations.launch(net, "Move")).ended
        await NetOperations.catch_up(net)
        assert how(charge) == "cancelled" and till.place("Orders").tokens == [7]

    asyncio.run(go())


def test_so_do_those_in_nets_the_cancel_had_not_come_to():
    """It is cancelled in the turn it gives in the first of three nets."""
    async def go() -> None:
        yards = [yard("reserved") for _each in range(3)]
        net = NetOperations.build(
            [SubnetPlace(f"Yard {at}", around) for at, (around, _till) in enumerate(yards)], exposed=True,
        )
        charges = [await fired(till, "Charge") for _around, till in yards]
        parks = [await fired(around, "Park") for around, _till in yards]
        await asyncio.sleep(0)  # each begins
        cancel = asyncio.ensure_future(NetOperations.cancel_in_flight(net))
        await asyncio.sleep(0)  # it asks, and stops the first
        cancel.cancel()
        await asyncio.wait([cancel])
        assert cancel.cancelled() and [how(each) for each in charges] == [None] * 3
        await NetOperations.catch_up(net)
        assert [how(each) for each in charges] == ["cancelled"] * 3
        assert [how(each) for each in parks] == ["cancelled", None, None], "in flight, not stopped yet: a landing ends it"
        await NetOperations.cancel_in_flight(net)
        assert [how(each) for each in parks] == ["cancelled"] * 3

    asyncio.run(go())


@pytest.mark.asyncio
@pytest.mark.parametrize("waits", WAITS)
async def test_the_runner_wakes_at_once_for_it(waits: str):
    """The program's own cancel, on the runner's net, is interrupted, and the next request
    lands nothing."""
    h, net = await loaded(lambda: yard(waits)[0])
    [till] = net.place("Bay").tokens
    _park, charge = await interrupted(net, till)
    await h.send("switch_on", {"transition": "Ring"}, land=False)
    assert how(charge) is None
    lines = await woken_at_once(h)
    assert how(charge) == "cancelled"
    assert [line["params"]["event"]["method"] for line in lines if line.get("method") == "nested"][0] == "failed"
    await h.send("switch_on", {"transition": "Ring"}, land=False)
    assert h.owner._left_timer() is None, "once"
    close(h)


@pytest.mark.asyncio
@pytest.mark.parametrize("ends", ["interrupted", "whole"])
@pytest.mark.parametrize("waits", WAITS)
async def test_the_runner_wakes_for_it_once_a_request_lets_go_of_its_net(waits: str, ends: str):
    """``Move``, reserved in the cancel's turn, holds ``Charge``'s net, and a request cancels
    it once it has landed: so where the cancel was not interrupted, too."""
    h, net = await loaded(lambda: yard(waits)[0])
    [till] = net.place("Bay").tokens
    if ends == "interrupted":
        _park, charge = await interrupted(net, till, lambda: fired(net, "Move"))
    else:
        charge, _park = await fired(till, "Charge"), await fired(net, "Park")
        with pytest.MonkeyPatch.context() as patch:
            in_a_turn_of(patch, "asked", net, lambda: fired(net, "Move"))
            assert charge in await NetOperations.cancel_in_flight(net) and how(charge) is None
    await h.send("switch_on", {"transition": "Ring"}, land=False)
    assert h.owner._left_timer() is None, "held, it ends at no call"
    await h.send("cancel", {"transition": "Move"}, land=False)
    assert how(charge) is None, "the request had landed before it let the net go"
    await woken_at_once(h)
    assert how(charge) == "cancelled"
    close(h)


@pytest.mark.asyncio
async def test_on_a_clock_that_stands_still_it_waits_for_the_next_request_that_lands():
    h, net = await loaded(lambda: yard("reserved")[0], STILL)
    [till] = net.place("Bay").tokens
    _park, charge = await interrupted(net, till)
    await h.send("switch_on", {"transition": "Ring"}, land=False)
    assert h.owner._left_timer() is None and how(charge) is None
    await h.send("fire", {"transition": "Ring"}, land=False)
    assert how(charge) == "cancelled"
    close(h)
