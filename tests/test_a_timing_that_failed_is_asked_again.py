"""A timing that failed is asked again in a new piece of work, and handed the same start
(``rules/nets-and-tokens.md`` 14, ``rules/time.md`` 8). A piece of work is a step, a fire
that names no transition, a round of a run or a report of the net's state. ``Ship`` takes
an order from ``Orders`` and has a timing. The net asks the timing once as it is built,
before any piece of work, since ``Ship`` is enabled then; each test counts from there. The
clock stands still, and only ``advance`` moves it."""

import datetime
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Net, NetOperations, Parameter, Place, RunContext, Runner, Timing, Timings, Transition,
    TransitionStatuses,
)
from petritype.core.net_components import NetParams

pytestmark = pytest.mark.asyncio

NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)

STEP, FIRE, REPORT, REPORT_OF_ONE = "a step", "an unnamed fire", "a report", "a report of one transition"
RUNS = {f"a round of a {mode.value} run": mode for mode in ExecutionMode}
PIECES = pytest.mark.parametrize("piece", [STEP, FIRE, *RUNS, REPORT, REPORT_OF_ONE])


class Schedule:
    """The designer's timing of ``Ship``: ten minutes after its start, or a failure while
    ``closed``. ``starts`` holds the start each call was handed."""

    def __init__(self) -> None:
        self.closed = True
        self.starts: list[datetime.datetime] = []

    def answer(self, start: datetime.datetime) -> datetime.datetime:
        self.starts.append(start)
        if self.closed:
            raise RuntimeError("the schedule is closed")
        return start + 10 * MINUTE


def shipping(timing: Timing, params: Optional[dict[str, Any]] = None) -> Net:
    return NetOperations.build([
        Place("Orders", str, ["order"]), Place("Shipped", str),
        Transition(
            "Ship", lambda order: order, inline=True, timing=timing,
            inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("shipped", "Shipped")],
        ),
    ], params=params or {}, clock=Clock.simulated(NINE))


def scheduled() -> tuple[Net, Schedule]:
    """The net with the designer's timing, which failed as the net was built, and no call counted yet."""
    schedule = Schedule()
    net = shipping(Timings.function(schedule.answer, name="schedule"))
    assert schedule.starts == [NINE], "asked once as the net is built"
    schedule.starts.clear()
    return net, schedule


async def work(net: Net, piece: str) -> None:
    """One piece of work of ``net``."""
    if piece == STEP:
        await NetOperations.step(net)
    elif piece == FIRE:
        await NetOperations.fire(net, wait=True)
    elif piece == REPORT:
        TransitionStatuses.of_net(net)
    elif piece == REPORT_OF_ONE:
        TransitionStatuses.of(net, "Ship")
    else:
        await Runner.run(RunContext(net=net, mode=RUNS[piece]))


async def fails(net: Net, piece: str) -> None:
    """One piece of work, which meets the failure: a report tells it as a mark of the
    transition, and any other raises the function's own error."""
    if piece == REPORT:
        status = TransitionStatuses.of_net(net)["Ship"]
        assert status.timing_failed and status.due is None and not status.firable
    elif piece == REPORT_OF_ONE:
        status = TransitionStatuses.of(net, "Ship")
        assert status.timing_failed and status.due is None and not status.firable
    else:
        with pytest.raises(RuntimeError, match="^the schedule is closed$"):
            await work(net, piece)


@pytest.mark.counts_calls
@PIECES
@pytest.mark.parametrize("answers", [True, False], ids=["fails once and then answers", "fails every time"])
async def test_a_timing_that_failed_is_asked_again_in_a_new_piece_of_work(answers: bool, piece: str):
    net, schedule = scheduled()
    await fails(net, piece)
    assert len(schedule.starts) == 1, "the first piece of work"
    if not answers:
        await fails(net, piece)
        await fails(net, piece)
        assert len(schedule.starts) == 3, "each piece of work asks once"
        return
    schedule.closed = False
    await work(net, piece)
    assert len(schedule.starts) == 2, "the second piece of work"
    for _ in range(3):
        await work(net, piece)
        status = TransitionStatuses.of(net, "Ship")
        assert (status.due, status.timing_failed, status.firable) == (NINE + 10 * MINUTE, False, False)
    assert len(schedule.starts) == 2, "an answer stands"
    assert net.place("Orders").tokens == ["order"], "Ship waits until it is due"
    NetOperations.advance(net, by=10 * MINUTE)
    assert TransitionStatuses.of(net, "Ship").firable
    await work(net, STEP if piece in (REPORT, REPORT_OF_ONE) else piece)
    assert net.place("Shipped").tokens == ["order"]
    assert len(schedule.starts) == 2, "due, it launches without being asked"


@PIECES
@pytest.mark.counts_calls
async def test_a_timing_asked_again_after_a_failure_is_handed_the_same_start(piece: str):
    net, schedule = scheduled()
    await fails(net, piece)
    NetOperations.advance(net, by=MINUTE)
    schedule.closed = False
    await work(net, piece)
    assert schedule.starts == [NINE, NINE]
    status = TransitionStatuses.of(net, "Ship")
    assert (status.enabled_since, status.due) == (NINE, NINE + 10 * MINUTE)


async def test_a_timing_that_cannot_use_its_parameter_is_asked_again_when_the_parameter_changes():
    net = shipping(Timings.after(Parameter("packing")), {"packing": -MINUTE})
    with pytest.raises(ValueError, match="the length of the timing of transition 'Ship' is -60 seconds"):
        await NetOperations.step(net)
    NetOperations.advance(net, by=MINUTE)
    NetParams.set(net, "packing", 5 * MINUTE)
    assert await NetOperations.step(net) == []
    status = TransitionStatuses.of(net, "Ship")
    assert (status.enabled_since, status.due, status.timing_failed) == (NINE, NINE + 5 * MINUTE, False)
    NetOperations.advance(net, by=4 * MINUTE)
    await NetOperations.step(net)
    assert net.place("Shipped").tokens == ["order"]
