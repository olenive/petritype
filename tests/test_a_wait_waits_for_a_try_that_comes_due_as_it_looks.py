"""A wait for a firing between tries, on a clock that moves, waits through its tries
(``rules/firing.md`` 27). The wait reads the clock before it launches the tries due,
so a try that comes due after that, as the wait looks, is either launched or waited
for, never left between tries for the wait to answer with.

The moment is held by moving a source of real time by hand inside the call that
launches the tries due; no test waits by time."""

import datetime

import pytest

from petritype import Arcs, Clock, ManualTime, NetOperations, Place, Timings, Transition
from petritype.core.firings import Flights

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)


class Declined(Exception):
    """The card was declined."""


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
@pytest.mark.asyncio
async def test_a_try_that_comes_due_as_the_wait_looks_is_launched_and_waited_for(inline, monkeypatch):
    """``Charge`` fails its first try, its next due a second on. A wait for it reads
    the clock; the try comes due just after the wait's call has launched the tries due
    then, none. The wait launches the try once it is due and answers with its landing."""
    source = ManualTime(NINE)
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    net = NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   inline=inline, tries=2, wait_between_tries=Timings.after(SECOND)),
    ], exposed=True, clock=Clock.simulated(NINE, rate=1, source=source))
    firing = await NetOperations.fire(net, "Charge")
    assert firing is not None
    if not inline:
        await NetOperations.until_returned(net)
        await NetOperations.catch_up(net)
    assert firing.between_tries and firing.next_try_at == NINE + SECOND
    launch_due = Flights.launch_due
    moved: list[bool] = []

    def then_due(*args, **kwargs):
        launched = launch_due(*args, **kwargs)
        if not moved:
            moved.append(True)
            source.move_on(SECOND)  # the try comes due once the call has launched what was due
        return launched

    monkeypatch.setattr(Flights, "launch_due", staticmethod(then_due))
    [outcome] = await NetOperations.wait(net, [firing])
    assert moved, "the wait's call launched what was due before the try came due"
    assert outcome is not None and outcome.landed, "the wait launched the try and waited for it"
    assert firing.try_number == 2 and calls == [7, 7] and net.place("Paid").tokens == [7]
