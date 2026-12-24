"""Where one firing's deadline and another's next try are due at one instant in one net, the
deadline is named first, whichever firing was launched first, since the next call that lands
fails that firing before it launches the try (``rules/firing.md`` 2): in a refused advance, in
its ``also``, and in what a net that a firing holds waits for.

A shop: ``Charge`` is declined and tries again ten seconds on; ``Glaze`` fails its first try
and must land by ten seconds after its launch. The clock stands still."""

import asyncio
import datetime
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, DueFirstError, Failed, Landed, Net, NetOperations, PassOn, Place, Timings, Transition, TryLaunched,
)

NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
DUE = NINE + 10 * SECOND
FIRST = pytest.mark.parametrize("first", ["Charge", "Glaze"])


def shop() -> Net:
    def once_failing() -> Any:
        tried: list[int] = []

        def work(token: int) -> None:
            tried.append(token)
            if len(tried) == 1:
                raise ValueError("not yet")
        return work

    return NetOperations.build([
        Place("Orders", int, [1]), Place("Cakes", int, [1]),
        Transition("Charge", once_failing(), inline=True, inputs=[Arcs.take("token", "Orders")], tries=2,
                   wait_between_tries=Timings.after(10 * SECOND)),
        Transition("Glaze", once_failing(), inline=True, inputs=[Arcs.take("token", "Cakes")], tries=2,
                   wait_between_tries=Timings.after(60 * SECOND), net_time_deadline=Timings.after(10 * SECOND)),
    ], exposed=True, record_events=True, clock=Clock.simulated(NINE))


async def both_fired(net: Net, first: str) -> int:
    """``first`` and then the other launched, each between tries: the id of ``Glaze``'s firing."""
    ids = {}
    for name in (first, "Glaze" if first == "Charge" else "Charge"):
        firing = await NetOperations.fire(net, name)
        assert firing is not None and firing.between_tries
        ids[name] = firing.id
    return ids["Glaze"]


@FIRST
def test_a_refused_advance_names_the_deadline_and_then_the_try_and_the_next_call_does_them_so(first: str):
    async def go() -> None:
        net = shop()
        glaze = await both_fired(net, first)
        for reached in (False, True):
            if reached:
                assert NetOperations.advance(net) == DUE
            with pytest.raises(DueFirstError) as refused:
                NetOperations.advance(net, to=DUE + SECOND)
            [other] = refused.value.also
            assert isinstance(other, DueFirstError)
            assert [(each.transition, each.due) for each in (refused.value, other)] == [("Glaze", DUE), ("Charge", DUE)]
            assert f"firing {glaze} of transition 'Glaze'" in str(refused.value).split("; also, ")[0]
        net.drain_events()
        await NetOperations.catch_up(net)
        told = [(type(event), event.transition) for event in net.drain_events()
                if isinstance(event, (Failed, TryLaunched, Landed))]
        assert told == [(Failed, "Glaze"), (TryLaunched, "Charge"), (Landed, "Charge")]

    asyncio.run(go())


@FIRST
def test_a_net_that_a_firing_holds_waits_for_the_deadline(first: str):
    async def go() -> None:
        inside = shop()
        street = NetOperations.build([
            Place("Shops", Net, [inside], nested=True, stepping="passive"),
            Place("Moved", Net, nested=True, stepping="passive"),
            Transition("Move", lambda shop: PassOn(shop), inputs=[Arcs.take("shop", "Shops")], waits_for_launch=True,
                       inline=True, outputs=[Arcs.output("moved", "Moved", passes_on="shop")]),
        ], exposed=True, clock=Clock.simulated(NINE))
        glaze = await both_fired(inside, first)
        await NetOperations.fire(street, "Move")
        NetOperations.advance(street)
        waiting = NetOperations.waiting(inside)
        assert waiting is not None and waiting.kind == "clock"
        assert (waiting.what, waiting.transition, waiting.firing) == ("deadline", "Glaze", glaze)

    asyncio.run(go())
