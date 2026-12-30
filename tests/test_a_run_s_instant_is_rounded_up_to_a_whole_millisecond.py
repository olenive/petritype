"""The instant that a run is given to run until is rounded up to a whole millisecond, once, as
the run begins, and everything after goes by the rounded instant (rules/time.md 5): whether it
is past, how far the clock is moved, what is due by then, whether the run was held past it, and
why the run ended (rules/firing.md 36).

The clock starts at eight, and most runs go until half a millisecond past it, which is one
millisecond past. No test waits by time: the clock stands still, or its source of real time is
moved by hand. A bound of 5 seconds is reached only by a run that never ends."""

import asyncio
import datetime
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BeforeNowError, Clock, ExecutionMode, HorizonForRunsInside, Net, NetOperations, Place, RunContext, Runner,
    RunSummary, Timings, Transition,
)
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import Listened

EIGHT = datetime.datetime(2026, 12, 30, 8, tzinfo=datetime.timezone.utc)
MS = datetime.timedelta(milliseconds=1)
HALF = datetime.timedelta(microseconds=500)
MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])
CLOCKS = pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])


def timer(name: str, due: datetime.timedelta = MS, function: Callable[[int], None] = lambda x: None, **declared: Any) -> list[Any]:
    """``name``, due once, ``due`` after eight, inline unless declared otherwise."""
    return [
        Place(f"{name} left", int, [1]),
        Transition(name, function, inputs=[Arcs.take("x", f"{name} left")],
                   **{"inline": True, "timing": Timings.after(due), **declared}),
    ]


def net_of(*nodes: Any, moving: bool = False, source: Optional[Listened] = None, **of: Any) -> Net:
    clock = Clock.simulated(EIGHT, rate=1 if moving else 0, source=source or Listened(EIGHT))
    return NetOperations.build([Place("Bells", int), *nodes], exposed=True, clock=clock, **of)


def run(net: Net, mode: ExecutionMode, until: datetime.datetime, source: Optional[Listened] = None, **of: Any) -> RunSummary:
    """A run of ``net``; with ``source``, that source goes on by one millisecond once the run sleeps."""
    async def go() -> RunSummary:
        running = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode), until=until, **of))
        if source is not None:
            await source.until_heard()
            source.move_on(MS)
        return await asyncio.wait_for(running, 5)

    return asyncio.run(go())


def left(net: Net, name: str) -> int:
    return len(net.place(f"{name} left").tokens)


def named(summary: RunSummary) -> list[tuple]:
    return [(each.transition, each.at, [by.kind for by in each.held_back_by]) for each in summary.waits_for]


@MODES
@CLOCKS
def test_the_run_goes_to_the_millisecond_after_its_instant_and_says_it_was_reached(mode: ExecutionMode, moving: bool):
    source = Listened(EIGHT)
    net = net_of(moving=moving, source=source)
    summary = run(net, mode, EIGHT + HALF, source if moving else None)
    assert NetOperations.now(net) == EIGHT + MS
    assert (summary.reasons, summary.waits_for) == (("instant_reached", "at_rest"), ())


@MODES
@CLOCKS
def test_a_second_run_until_the_same_instant_is_not_past(mode: ExecutionMode, moving: bool):
    source = Listened(EIGHT)
    net = net_of(moving=moving, source=source)
    run(net, mode, EIGHT + HALF, source if moving else None)
    summary = run(net, mode, EIGHT + HALF)
    assert summary.reasons == ("instant_reached", "at_rest") and NetOperations.now(net) == EIGHT + MS


@MODES
@CLOCKS
def test_an_instant_whose_millisecond_is_before_the_reading_is_past(mode: ExecutionMode, moving: bool):
    """The refusal names the rounded instant, and its field holds the instant that was given."""
    source = Listened(EIGHT)
    net = net_of(moving=moving, source=source)
    if moving:
        source.move_on(2 * MS)
    else:
        NetOperations.advance(net, by=2 * MS)
    with pytest.raises(BeforeNowError, match=r"a run until 2026-12-30T08:00:00\.001Z is refused") as refused:
        run(net, mode, EIGHT + HALF)
    assert refused.value.until == EIGHT + HALF and refused.value.now == EIGHT + 2 * MS


@MODES
@CLOCKS
def test_a_timer_due_at_the_rounded_instant_is_launched(mode: ExecutionMode, moving: bool):
    source = Listened(EIGHT)
    net = net_of(*timer("Ring"), *timer("Later", 2 * MS), moving=moving, source=source)
    summary = run(net, mode, EIGHT + HALF, source if moving else None)
    assert (left(net, "Ring"), left(net, "Later")) == (0, 1) and summary.counts.launched == 1
    assert (summary.reasons, summary.waits_for) == (("instant_reached",), ())


@MODES
@CLOCKS
def test_a_timer_due_at_the_rounded_instant_that_cannot_launch_is_named(mode: ExecutionMode, moving: bool):
    """``Ring`` is due in the net of a passive place, where no run fires it."""
    source = Listened(EIGHT)
    inner = NetOperations.build(timer("Ring"), exposed=True)
    net = net_of(Place("Lot", Net, [inner], nested=True, stepping="passive"), moving=moving, source=source)
    summary = run(net, mode, EIGHT + HALF, source if moving else None)
    assert left(inner, "Ring") == 1 and NetOperations.now(net) == EIGHT + MS
    assert summary.reasons == ("instant_reached", "waiting") and not summary.quiesced
    assert named(summary) == [("Ring", EIGHT + MS, ["not_fired_here"])]


@MODES
@CLOCKS
def test_a_try_due_at_the_rounded_instant_is_launched(mode: ExecutionMode, moving: bool):
    calls: list[int] = []

    def charge(x: int) -> None:
        calls.append(x)
        if len(calls) == 1:
            raise ValueError("declined")

    source = Listened(EIGHT)
    net = net_of(*timer("Charge", 0 * MS, charge, tries=2, wait_between_tries=Timings.after(MS)), moving=moving, source=source)
    summary = run(net, mode, EIGHT + HALF, source if moving else None)
    assert len(calls) == 2 and summary.counts.landed == 1
    assert summary.reasons == ("instant_reached", "at_rest")


@MODES
@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
def test_a_function_that_returns_at_the_rounded_instant_has_not_held_the_run_past_it(mode: ExecutionMode, inline: bool):
    """``Mix`` returns as the clock, which moves, reads the millisecond, so the run has its last
    round, which launches ``Ring``."""
    source = Listened(EIGHT)
    net = net_of(*timer("Mix", 0 * MS, lambda x: source.move_on(MS), inline=inline), *timer("Ring"), moving=True, source=source)
    summary = run(net, mode, EIGHT + HALF)
    assert NetOperations.now(net) == EIGHT + MS
    assert left(net, "Ring") == 0 and summary.reasons == ("instant_reached", "at_rest")


@MODES
def test_a_clock_that_stands_between_two_milliseconds_goes_on_to_the_rounded_instant(mode: ExecutionMode):
    """The clock was advanced by 0.7 ms and reads eight: the run's instant, 0.5 ms past, is not
    behind it, but the millisecond after."""
    net = net_of(*timer("Ring"))
    NetOperations.advance(net, by=datetime.timedelta(microseconds=700))
    assert NetOperations.now(net) == EIGHT
    summary = run(net, mode, EIGHT + HALF)
    assert NetOperations.now(net) == EIGHT + MS and left(net, "Ring") == 0
    assert summary.reasons == ("instant_reached", "at_rest")


@MODES
@pytest.mark.parametrize("horizon, reading, launched, reasons", [
    pytest.param(MS, MS, 1, ("instant_reached", "horizon_reached", "at_rest"), id="at the rounded instant"),
    pytest.param(HALF, 0 * MS, 0, ("horizon_reached",), id="taken down to the millisecond before"),
])
def test_a_run_of_a_net_inside_goes_to_the_earlier_of_the_rounded_instant_and_the_horizon(
    horizon: datetime.timedelta, reading: datetime.timedelta, launched: int, reasons: tuple, mode: ExecutionMode,
):
    inner = NetOperations.build(timer("Ring"), exposed=True)
    net = net_of(Place("Cars", Net, [inner], nested=True), horizon_for_runs_inside=HorizonForRunsInside.up_to(EIGHT + horizon))
    summary = run(inner, mode, EIGHT + HALF)
    assert NetOperations.now(net) == EIGHT + reading and summary.counts.launched == launched
    assert summary.reasons == reasons


@MODES
@CLOCKS
def test_a_run_at_its_limit_on_launches_says_that_the_rounded_instant_was_reached(mode: ExecutionMode, moving: bool):
    """``Ring`` spends the limit as the clock reads the millisecond."""
    source = Listened(EIGHT)
    net = net_of(*timer("Ring"), moving=moving, source=source)
    summary = run(net, mode, EIGHT + HALF, source if moving else None, stop_after_n_firings=1)
    assert left(net, "Ring") == 0 and summary.reasons == ("instant_reached", "launch_limit_reached")
