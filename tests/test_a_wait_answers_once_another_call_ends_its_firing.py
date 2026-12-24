"""A wait for a firing answers with the firing's end, whoever ends it. Once another
call cancels a firing a wait on another task waits for, the wait answers with the
cancel at once: it does not go on waiting for the abandoned function to return or to
reach its real-time limit, nor, for a firing between tries, for the instant its next
try would have come due.

Transition functions wait at gates the test opens; a clock that moves reads a source
moved by hand. That the wait has answered is read after the loop has had a bounded
number of turns; no test waits by time."""

import asyncio
import datetime

import pytest

from petritype import Arcs, Clock, ManualTime, NetOperations, Place, Timings, Transition
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import Gates

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)


async def turns() -> None:
    """Let the tasks beside the test take every turn they can."""
    for _ in range(100):
        await asyncio.sleep(0)


@pytest.mark.parametrize("how", ["cancel_in_flight, its function running", "a cancel of it between tries"])
@pytest.mark.asyncio
async def test_a_wait_answers_at_once_when_another_call_cancels_its_firing(how):
    """``Work`` runs on a thread at a gate the test keeps shut, or waits between tries
    for a try due a second on, on a clock that moves. A wait for it, on another task,
    waits; another call cancels the firing, and the wait answers with the cancel."""
    gates = Gates(1, 2, fails=(2,))
    gates.open[2].set()
    source = ManualTime(NINE)
    token = 1 if how.startswith("cancel_in_flight") else 2
    net = NetOperations.build([
        Place("In", int, [token]), Place("Out", int),
        Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   tries=2, wait_between_tries=Timings.after(SECOND)),
    ], exposed=True, clock=Clock.simulated(NINE, rate=1, source=source))
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    assert await asyncio.to_thread(gates.begun[token].wait, 5), "its function never began"
    if token == 2:
        await NetOperations.until_returned(net)
        await NetOperations.catch_up(net)
        assert firing.between_tries, "its first call raised"
    waiting: asyncio.Future = asyncio.ensure_future(NetOperations.wait(net, [firing]))
    try:
        await turns()
        assert not waiting.done(), "the wait waits"
        if token == 1:
            assert await NetOperations.cancel_in_flight(net) == [firing]
        else:
            await NetOperations.cancel(net, firing=firing.id)
        assert firing.outcome is not None and firing.outcome.kind == "cancelled"
        await turns()
        assert waiting.done(), "the wait answered with the firing's end"
        [outcome] = waiting.result()
        assert outcome is firing.outcome
    finally:
        if not waiting.done():
            waiting.cancel()
        gates.open[1].set()
    if token == 1:
        [record] = list(net._abandoned)
        assert await asyncio.to_thread(record.returned.wait, 5), "the abandoned function returned"
        await NetOperations.catch_up(net)
    assert net.place("In").tokens == [token] and net.place("Out").tokens == [], "its token back, nothing placed"
