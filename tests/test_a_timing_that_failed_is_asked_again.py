"""A timing that failed is asked again in a new piece of work, and handed the same start
(``rules/nets-and-tokens.md`` 14, ``rules/time.md`` 8). A piece of work is a step, a fire
that names no transition, a round of a run or a report of the net's state. ``Ship`` takes
an order from ``Orders`` and has a timing. The net asks the timing once as it is built,
before any piece of work, since ``Ship`` is enabled then; each test counts from there. The
clock stands still, and only ``advance`` moves it.

The depot's place ``Vans`` holds one van, a net with ``Ship`` in it. The depot has no
transition of its own."""

import datetime
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, NestedNets, Net, NetOperations, Parameter, Place, RunContext, Runner, Timing, Timings,
    Transition, TransitionStatuses,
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
    ], params=params or {}, clock=Clock.simulated(NINE), exposed=True)


def scheduled() -> tuple[Net, Schedule]:
    """The net with the designer's timing, which failed as the net was built, and no call counted yet."""
    schedule = Schedule()
    net = shipping(Timings.function(schedule.answer, name="schedule"))
    assert schedule.starts == [NINE], "asked once as the net is built"
    schedule.starts.clear()
    return net, schedule


def depot() -> tuple[Net, Net, Schedule]:
    """The depot, its van and the van's timing, which failed as the van came to stand in
    the depot, and no call counted yet."""
    van, schedule = scheduled()
    net = NetOperations.build([Place("Vans", Net, [van], nested=True)], clock=Clock.simulated(NINE), exposed=True)
    schedule.starts.clear()
    return net, van, schedule


def packing() -> tuple[Net, Schedule]:
    """``Pack``, which is due, and ``Ship``, of lower priority, take from ``Orders``, which
    holds two orders. No call of ``Ship``'s timing, which fails, is counted yet."""
    schedule = Schedule()
    net = NetOperations.build([
        Place("Orders", str, ["order 1", "order 2"]), Place("Packed", str), Place("Shipped", str),
        Transition(
            "Pack", lambda order: order, inline=True, timing=Timings.after(MINUTE), priority=2,
            inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("packed", "Packed")],
        ),
        Transition(
            "Ship", lambda order: order, inline=True, timing=Timings.function(schedule.answer, name="schedule"),
            priority=1, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("shipped", "Shipped")],
        ),
    ], clock=Clock.simulated(NINE))
    NetOperations.advance(net, by=MINUTE)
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


@pytest.mark.counts_calls
@pytest.mark.parametrize("piece", [FIRE, *RUNS])
async def test_a_net_inside_whose_timing_failed_is_asked_again_in_a_new_piece_of_work(piece: str):
    net, _van, schedule = depot()
    for _ in range(3):
        await fails(net, piece)
    assert schedule.starts == [NINE] * 3, "each piece of work asks once"

    net, van, schedule = depot()
    await fails(net, piece)
    schedule.starts.clear()
    schedule.closed = False
    await work(net, piece)
    assert schedule.starts == [NINE], "the second piece of work"
    assert TransitionStatuses.of(van, "Ship").due == NINE + 10 * MINUTE
    summary = await Runner.run(RunContext(net=net))
    assert summary.reasons == ("waiting",)
    assert [(each.kind, each.at) for each in summary.waits_for] == [("clock", NINE + 10 * MINUTE)]
    for _ in range(3):
        await work(net, piece)
    assert schedule.starts == [NINE], "an answer stands"


@pytest.mark.counts_calls
@pytest.mark.parametrize("pieces", [1, 2, 3, 4])
async def test_a_net_taken_out_of_its_tree_after_its_timing_failed_is_asked_again(pieces: int):
    """The timing fails in each of so many pieces of work of the depot, since each net
    numbers its own pieces of work."""
    net, van, schedule = depot()
    for _ in range(pieces):
        await fails(net, FIRE)
    assert NestedNets.take(net, "Vans") == [van]
    schedule.starts.clear()
    schedule.closed = False
    NetOperations.advance(van, by=MINUTE)
    assert await NetOperations.step(van) == []
    assert schedule.starts == [NINE], "asked once, with the start it had"
    assert TransitionStatuses.of(van, "Ship").due == NINE + 10 * MINUTE


async def test_a_fire_by_name_asks_no_failed_timing_that_it_does_not_need():
    net, schedule = packing()
    await fails(net, REPORT_OF_ONE)
    schedule.starts.clear()
    fired = await NetOperations.fire(net, "Pack", wait=True)
    assert fired is not None and fired.transition == "Pack"
    assert net.place("Packed").tokens == ["order 1"]
    assert schedule.starts == []


async def test_the_check_of_what_a_net_keeps_passes_over_a_timing_that_failed_and_would_answer_now():
    net, schedule = scheduled()
    NetOperations.check_kept_answers(net)
    await fails(net, REPORT)
    schedule.starts.clear()
    schedule.closed = False
    assert NetOperations.next_due(net) is None
    assert schedule.starts == []


async def test_a_fire_by_name_with_the_check_of_what_a_net_keeps_on_asks_no_failed_timing_that_it_does_not_need():
    net, schedule = packing()
    NetOperations.check_kept_answers(net)
    await fails(net, REPORT_OF_ONE)
    schedule.starts.clear()
    fired = await NetOperations.fire(net, "Pack", wait=True)
    assert fired is not None and fired.transition == "Pack"
    assert net.place("Packed").tokens == ["order 1"]
    assert schedule.starts == []


def shipping_and_billing(*bills: str) -> tuple[Net, Schedule]:
    """``Ship`` takes from ``Orders``, which holds an order, and ``Bill`` from ``Bills``, which
    holds ``bills``, and both are given one timing, which fails."""
    schedule = Schedule()
    timing = Timings.function(schedule.answer, name="schedule")
    return NetOperations.build([
        Place("Orders", str, ["order"]), Place("Bills", str, list(bills)), Place("Sent", str),
        *[Transition(
            name, lambda paper: paper, inline=True, timing=timing,
            inputs=[Arcs.take("paper", place)], outputs=[Arcs.output("sent", "Sent")],
        ) for name, place in (("Ship", "Orders"), ("Bill", "Bills"))],
    ], clock=Clock.simulated(NINE), exposed=True), schedule


@pytest.mark.counts_calls
@PIECES
async def test_a_timing_given_to_two_transitions_is_asked_once_for_both(piece: str):
    net, schedule = shipping_and_billing("bill")
    assert schedule.starts == [NINE], "as the net is built"
    for times in (2, 3):
        await fails(net, piece)
        assert schedule.starts == [NINE] * times, "each piece of work asks once"
    schedule.closed = False
    await work(net, piece)
    assert [TransitionStatuses.of(net, name).due for name in ("Ship", "Bill")] == [NINE + 10 * MINUTE] * 2
    assert schedule.starts == [NINE] * 4

    # Bill becomes enabled a minute after Ship.
    net, schedule = shipping_and_billing()
    later = NINE + MINUTE
    NetOperations.advance(net, by=MINUTE)
    NestedNets.put(net, "Bills", ["bill"])
    assert schedule.starts == [NINE, later], "each as it became enabled"
    schedule.closed = False
    await work(net, piece)
    assert [TransitionStatuses.of(net, name).due for name in ("Ship", "Bill")] == [
        NINE + 10 * MINUTE, later + 10 * MINUTE,
    ]
    assert schedule.starts == [NINE, later] * 2, "once for each start"


@pytest.mark.counts_calls
async def test_a_parameter_that_a_shared_timing_reads_asks_it_once_when_it_is_set():
    asked: list[int] = []

    def after(start: datetime.datetime, minutes: int) -> datetime.datetime:
        asked.append(minutes)
        return start + minutes * MINUTE

    timing = Timings.function(after, name="after some minutes")
    net = NetOperations.build([
        Place("Orders", str, ["order"]), Place("Bills", str, ["bill"]),
        *[Transition(name, lambda paper: None, inline=True, timing=timing, inputs=[Arcs.take("paper", place)])
          for name, place in (("Ship", "Orders"), ("Bill", "Bills"))],
    ], params={"minutes": 10}, clock=Clock.simulated(NINE))
    assert asked == [10]
    NetParams.set(net, "minutes", 20)
    assert [TransitionStatuses.of(net, name).due for name in ("Ship", "Bill")] == [NINE + 20 * MINUTE] * 2
    assert asked == [10, 20]


@pytest.mark.counts_calls
async def test_a_shared_timing_is_asked_again_for_a_later_start():
    schedule = Schedule()
    schedule.closed = False
    timing, later = Timings.function(schedule.answer, name="schedule"), NINE + MINUTE
    net = NetOperations.build([
        Place("Orders", str, ["order"]), Place("Bills", str), Place("Vans", str),
        *[Transition(name, lambda taken: None, inline=True, timing=each, inputs=[Arcs.take("taken", place)])
          for name, place, each in (("Ship", "Orders", timing), ("Bill", "Bills", timing),
                                    ("Wash", "Vans", Timings.after(MINUTE)))],
    ], clock=Clock.simulated(NINE), exposed=True)
    NetOperations.advance(net, by=MINUTE)
    NestedNets.put(net, "Vans", ["van"])
    NestedNets.put(net, "Bills", ["bill"])
    assert schedule.starts == [NINE, later]
    assert [TransitionStatuses.of(net, name).due for name in ("Ship", "Bill")] == [
        NINE + 10 * MINUTE, later + 10 * MINUTE,
    ]
