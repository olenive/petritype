"""An instant the library hands out is accepted when given back, whatever its year: the
instant a net's clock reads, and one at which something is due (``rules/time.md`` 3, 5). A
clock keeps every whole millisecond up to 9999-12-31T23:59:59.999Z, so the instant it is
moved to is that millisecond, not one beside it."""

from datetime import datetime, timedelta, timezone

import pytest

from petritype import Arcs, Clock, Net, NetOperations, Place, Timings, Transition

NINE = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
LAST = datetime(9999, 12, 31, 23, 59, 59, 999000, tzinfo=timezone.utc)
# Milliseconds spread over every year a clock keeps, none a round number.
INSTANTS = [EPOCH + timedelta(milliseconds=each) for each in range(663, (LAST - EPOCH) // timedelta(milliseconds=1), 1_234_567_890_123)]


def eat(x: int) -> None:
    return None


@pytest.mark.asyncio
async def test_each_next_try_of_a_wait_that_doubles_is_reached_by_the_instant_handed_out():
    """From 1 ms, the wait doubled 47 times passes the year 6400."""

    def broken(x: int) -> None:
        raise RuntimeError("the press is jammed")

    net = NetOperations.build([
        Place("S", int, [1]),
        Transition("Press", broken, inputs=[Arcs.take("x", "S")], inline=True, tries=60,
                   wait_between_tries=Timings.doubling(timedelta(milliseconds=1))),
    ], clock=Clock.simulated(NINE))
    firing = await NetOperations.fire(net)
    assert firing is not None
    due = NINE
    for tried in range(47):
        due += timedelta(milliseconds=2 ** tried)
        assert firing.next_try_at == due
        assert NetOperations.advance(net, to=firing.next_try_at) == due
        await NetOperations.catch_up(net)
        assert firing.try_number == tried + 2
    assert due.year > 6000


def test_a_timed_transition_due_at_any_instant_is_reached_by_it():
    for each in INSTANTS[2:]:
        start = each - timedelta(hours=1)
        net = NetOperations.build([
            Place("S", int, [1]),
            Transition("T", eat, inputs=[Arcs.take("x", "S")], inline=True, timing=Timings.after(timedelta(hours=1))),
        ], clock=Clock.simulated(start))
        due = NetOperations.next_due(net)
        assert due is not None and due == each
        assert NetOperations.advance(net, to=due) == each


def test_a_clock_started_or_moved_at_any_instant_reads_that_instant():
    moved: Net = NetOperations.build([Place("S", int)], clock=Clock.simulated(EPOCH))
    for each in [*INSTANTS, LAST]:
        assert NetOperations.advance(moved, to=each) == each
        assert NetOperations.advance(moved, to=NetOperations.now(moved)) == each
        assert NetOperations.now(NetOperations.build([Place("S", int)], clock=Clock.simulated(each))) == each
