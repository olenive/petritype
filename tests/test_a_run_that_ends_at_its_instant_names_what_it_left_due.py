"""A run on a clock that moves, given an instant to run until, ends there though a
function abandoned in its tree holds up every launch, waiting for no return, and names
what was due by then and not launched (rules/time.md 20, 21, rules/firing.md 19). No test
sleeps or polls: the clock reads a source moved by hand, moved once a run listens on it,
and transition functions wait at gates."""

import asyncio
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ClockWaiting, ExecutionMode, LaunchWaiting, Net, NetOperations, Place, RunContext, Runner, Timings,
    Transition,
)
from petritype.core.clock import ClockStates
from petritype.core.net_components import AbandonedFunctions
from petritype.core.waiting import Outstanding, Waits
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import (
    MODES, NINE, SECOND, Declined, Listened, placed, tokens,
)
from tests.test_the_wire_tells_what_a_net_waits_for import hold_nodes, same

HELD_BY = ["a try", "a timed transition"]


class Held:
    """``Work``'s function, on a thread, which says it has begun and waits at a gate."""

    def __init__(self) -> None:
        self.begun, self.gate = threading.Event(), threading.Event()

    def function(self, job: int) -> int:
        self.begun.set()
        assert self.gate.wait(5), "the test never opened the gate"
        return job


def desk(held: Held, what: Optional[str], *more: Any) -> Net:
    """``Work``, whose real-time limit is 5 seconds, switched off when it fails; and,
    due 10 seconds after nine, ``Charge``'s second try, on a thread, its first declined
    at once, or ``Ring``, timed, inline; or neither."""
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    due = {
        None: [],
        "a try": [
            Place("Orders", int, [7]), Place("Paid", int),
            Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                       tries=2, wait_between_tries=Timings.after(10 * SECOND)),
        ],
        "a timed transition": [
            Place("Bells", int, [7]), Place("Paid", int),
            Transition("Ring", same, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Paid")],
                       inline=True, timing=Timings.after(10 * SECOND)),
        ],
    }[what]
    return NetOperations.build([
        *due, Place("Jobs", int, [1]), Place("Done", int),
        Transition("Work", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   real_time_limit=5, switched_off_when_failed=True),
        *more,
    ], exposed=True)


async def abandoned(outer: Net, inner: Net, held: Held, what: Optional[str], source: Listened, threads: int) -> Any:
    """``Charge`` left between tries, and ``Work``, launched after it, out of time at 6
    seconds past nine: its function abandoned and running on."""
    if what == "a try":
        firing = await NetOperations.fire(inner, "Charge", threads=threads)
        assert firing is not None
        await NetOperations.until_returned(outer)
        await NetOperations.catch_up(outer)
        assert firing.between_tries
    work = await NetOperations.fire(inner, "Work", threads=threads)
    assert work is not None and await asyncio.to_thread(held.begun.wait, 5)
    source.move_on(6 * SECOND)
    await NetOperations.catch_up(outer)
    assert work.outcome is not None and work.outcome.kind == "timed_out"
    [record] = AbandonedFunctions.in_tree(outer)
    return record


async def run_to(outer: Net, mode: ExecutionMode, source: Listened, until: int, *seconds: int) -> Any:
    """A run until ``until`` seconds past nine, the source moved to each of ``seconds``
    past nine in turn, each time once the run listens on it."""
    run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode), until=NINE + until * SECOND))
    now = 6
    for each in seconds:
        source._heard.clear()
        # The run listens afresh for each instant it sleeps to.
        await asyncio.wait_for(source.until_heard(), 5)
        assert not run.done()
        source.move_on((each - now) * SECOND)
        now = each
    return await asyncio.wait_for(run, 5)


@pytest.mark.parametrize("threads", [1, 4])
@pytest.mark.parametrize("what", HELD_BY)
@pytest.mark.parametrize("where", ["its own net", "a subnet"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_whose_launch_an_abandoned_function_holds_up_ends_at_until_naming_what_is_due(
    mode: ExecutionMode, where: str, what: str, threads: int,
):
    """``Work``'s abandoned function holds up every launch in the tree, whether or not
    it holds the only thread: the run ends at its instant, the function running still,
    and names what has been due since 10 seconds past nine. It ended as a limit ends
    it, naming nothing."""
    source, held = Listened(NINE), Held()
    inner = desk(held, what)
    outer = placed(inner, where, Clock.simulated(NINE, rate=1, source=source))

    async def go() -> Any:
        record = await abandoned(outer, inner, held, what, source, threads)
        try:
            summary = await run_to(outer, mode, source, 10, 10)
            assert not record.returned.is_set(), "the run waited for no return"
        finally:
            held.gate.set()
        await AbandonedFunctions.returned(record)
        return summary

    summary = asyncio.run(go())
    waiting = summary.waiting
    assert summary.quiesced is False and isinstance(waiting, ClockWaiting)
    assert (waiting.what, waiting.transition, waiting.at) == (
        ("try", "Charge", NINE + 10 * SECOND) if what == "a try" else ("fire", "Ring", NINE + 10 * SECOND)
    )
    since = "2026-12-12T09:00:10.000Z"
    inside = "" if where == "its own net" else " (in the net of the subnet place 'Till')"
    said = "the next try of firing 1 of transition 'Charge' has been due" if what == "a try" \
        else "transition 'Ring' has been due to fire"
    assert waiting.words == f"waits for the clock: {said} since {since}{inside}"
    assert tokens(inner, "Paid") == []


@pytest.mark.parametrize("mode", MODES)
def test_a_run_whose_abandoned_function_holds_up_a_try_in_a_passive_net_names_it_beside_a_reservation(
    mode: ExecutionMode,
):
    source, held = Listened(NINE), Held()
    inner = desk(held, "a try")
    outer = NetOperations.build([
        Place("Tills", Net, [inner], nested=True, stepping="passive"), *hold_nodes(),
    ], exposed=True, clock=Clock.simulated(NINE, rate=1, source=source))

    async def go() -> Any:
        assert (await NetOperations.fire(outer, "Hold")).reserved
        record = await abandoned(outer, inner, held, "a try", source, 1)
        try:
            return await run_to(outer, mode, source, 10, 10)
        finally:
            held.gate.set()
            await AbandonedFunctions.returned(record)

    summary = asyncio.run(go())
    waiting = summary.waiting
    assert isinstance(waiting, LaunchWaiting) and waiting.transition == "Hold" and waiting.clock is not None
    assert (waiting.clock.what, waiting.clock.transition, waiting.clock.at) == ("try", "Charge", NINE + 10 * SECOND)


@pytest.mark.parametrize("what", [None, "a try"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_held_up_by_an_abandoned_function_ends_at_until_though_nothing_comes_due_then(
    mode: ExecutionMode, what: Optional[str],
):
    """``until`` is 15 seconds past nine: nothing is due then, or the try since 10. The
    run wakes at its instant, where it waited on for the function's return past it.
    With nothing due it ends as a limit ends it, since ``Note`` launches once the
    function has returned."""
    source, held = Listened(NINE), Held()
    net = desk(
        held, what, Place("Notes", int, [1]), Place("Noted", int),
        Transition("Note", same, inputs=[Arcs.take("x", "Notes")], outputs=[Arcs.output("y", "Noted")], inline=True),
    )
    NetOperations.set_clock(net, Clock.simulated(NINE, rate=1, source=source))

    async def go() -> Any:
        record = await abandoned(net, net, held, what, source, 1)
        try:
            return await run_to(net, mode, source, 15, *([15] if what is None else [10, 15]))
        finally:
            held.gate.set()
            await AbandonedFunctions.returned(record)

    summary = asyncio.run(go())
    assert summary.quiesced is False and tokens(net, "Noted") == []
    if what is None:
        assert summary.waiting is None
    else:
        assert isinstance(summary.waiting, ClockWaiting) and summary.waiting.at == NINE + 10 * SECOND


def test_an_abandoned_function_that_has_returned_holds_nothing_up():
    """Its return is told by a round's first look, which then launches the try."""
    source, held = Listened(NINE), Held()
    net = desk(held, "a try")
    NetOperations.set_clock(net, Clock.simulated(NINE, rate=1, source=source))

    def left() -> list[tuple]:
        """What is waited for, and what holds each back."""
        Waits.begin(net)
        named = Outstanding.of(net, until=ClockStates.reading(net._clock))
        return [(each.what or each.kind, each.transition, [by.kind for by in each.held_back_by]) for each in named]

    async def go() -> None:
        record = await abandoned(net, net, held, "a try", source, 1)
        source.move_on(4 * SECOND)
        try:
            assert left() == [("try", "Charge", ["abandoned_function"]), ("abandoned_function", "Work", [])]
        finally:
            held.gate.set()
        await AbandonedFunctions.returned(record)
        assert left() == [("try", "Charge", [])]

    asyncio.run(go())
