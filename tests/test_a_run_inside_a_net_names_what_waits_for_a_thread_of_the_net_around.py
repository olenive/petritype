"""A run on a net inside another, given an instant to run until, ends there naming what was
due by then and waited for a thread that a firing of the net around it had, on either
clock (rules/time.md 20, 21): a round more would launch nothing. One given no instant that
ends so has not come to rest (rules/firing.md 4). No test sleeps or polls:
the clock stands still, or reads a source moved by hand once the run listens on it, and
transition functions wait at gates."""

import asyncio
from typing import Any, Optional, Sequence

import pytest

from petritype import (
    Arcs, ClockWaiting, ExecutionMode, LaunchWaiting, Net, NetOperations, Place, RunContext, Runner, SubnetPlace,
    Timings, Transition,
)
from petritype.core.clock import ClockStates
from petritype.core.net_components import NestedNets, ThreadLimits
from petritype.core.waiting import Waits
from tests.test_a_run_that_ends_at_its_instant_names_what_it_left_due import Held
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import (
    MODES, NINE, SECOND, Declined, Listened, clock_of, tokens,
)
from tests.test_the_wire_tells_what_a_net_waits_for import hold_nodes, same

CLOCKS = pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])


def oven(what: str) -> list[Any]:
    """What waits for a thread 10 seconds past nine: ``Charge``'s second try, or
    ``Ring``, timed; or ``Ring``, not timed, from the first."""
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    timing = {} if what == "an untimed transition" else {"timing": Timings.after(10 * SECOND)}
    return {
        "a try": [
            Place("Orders", int, [7]), Place("Paid", int),
            Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                       tries=2, wait_between_tries=Timings.after(10 * SECOND)),
        ],
    }.get(what, [
        Place("Bells", int, [7]), Place("Paid", int),
        Transition("Ring", same, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Paid")], **timing),
    ])


def house(what: str, held: Held, source: Listened, moving: bool, *more: Any) -> tuple[Net, Net]:
    """The net around, whose ``Mix`` takes the one thread and waits at a gate, and the
    subnet ``Oven``, run on its own, with ``what`` and ``more``."""
    inner = NetOperations.build([*oven(what), *more], exposed=True)
    return NetOperations.build([
        SubnetPlace("Oven", inner), Place("Jobs", int, [1]), Place("Done", int),
        Transition("Mix", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   real_time_limit=600),
    ], exposed=True, clock=clock_of(moving, source)), inner


async def tried_once(outer: Net, inner: Net) -> None:
    """``Charge``, where ``inner`` has it, left between its tries."""
    if inner.place_named("Orders") is None:
        return
    firing = await NetOperations.fire(inner, "Charge", threads=1)
    assert firing is not None
    await NetOperations.until_returned(outer)
    await NetOperations.catch_up(outer)
    assert firing.between_tries


async def ended(
    outer: Net, inner: Net, held: Held, source: Listened, moving: bool, mode: ExecutionMode, *,
    threads: Optional[int] = None, sleeps: Sequence[int] = (10, 5),
) -> Any:
    """What a run on ``inner`` until 15 seconds past nine ends with, ``Mix`` in flight
    in ``outer`` from before it. A clock that stands still is moved to 10 past before
    the run, through the net around, as no run on a net inside moves it; one that moves
    is moved by each of ``sleeps`` in turn, once the run sleeps."""
    await tried_once(outer, inner)
    mix = await NetOperations.fire(outer, "Mix", threads=1)
    assert mix is not None and await asyncio.to_thread(held.begun.wait, 5)
    try:
        if not moving:
            NetOperations.advance(outer, by=10 * SECOND)
        run = asyncio.ensure_future(Runner.run(RunContext(inner, mode=mode, threads=threads), until=NINE + 15 * SECOND))
        for seconds in (sleeps if moving else ()):
            source._heard.clear()
            await asyncio.wait_for(source.until_heard(), 5)
            assert not run.done()
            source.move_on(seconds * SECOND)
        summary = await asyncio.wait_for(run, 5)
        assert mix.outcome is None, "the run waited for no firing of the net around it"
        return summary
    finally:
        held.gate.set()
        await NetOperations.wait(outer, [mix])


@CLOCKS
@pytest.mark.parametrize("reserved", [False, True], ids=["alone", "beside a reservation"])
@pytest.mark.parametrize("what", ["a try", "a timed transition"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_names_at_until_what_waited_for_the_thread_of_the_net_around(
    mode: ExecutionMode, what: str, reserved: bool, moving: bool,
):
    source, held = Listened(NINE), Held()
    outer, inner = house(what, held, source, moving, *(hold_nodes() if reserved else []))

    async def go() -> Any:
        if reserved:
            assert (await NetOperations.fire(inner, "Hold")).reserved
        return await ended(outer, inner, held, source, moving, mode)

    summary = asyncio.run(go())
    waiting = summary.waiting
    if reserved:
        assert isinstance(waiting, LaunchWaiting) and waiting.transition == "Hold"
        waiting = waiting.clock
    assert summary.quiesced is False and isinstance(waiting, ClockWaiting)
    said = f"the next try of firing {2 if reserved else 1} of transition 'Charge' has been due" if what == "a try" \
        else "transition 'Ring' has been due to fire"
    assert (waiting.what, waiting.at) == ("try" if what == "a try" else "fire", NINE + 10 * SECOND)
    assert waiting.words == f"waits for the clock: {said} since 2026-12-12T09:00:10.000Z"
    assert tokens(inner, "Paid") == []


@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_with_nothing_due_that_waits_for_the_thread_ends_as_a_limit_ends_it(mode: ExecutionMode):
    """``Ring``, not timed, waits for the thread: nothing is due, and it launches once
    ``Mix`` has landed, so the run has not come to rest and names nothing."""
    source, held = Listened(NINE), Held()
    outer, inner = house("an untimed transition", held, source, True)
    summary = asyncio.run(ended(outer, inner, held, source, True, mode, sleeps=[15]))
    assert (summary.quiesced, summary.waiting) == (False, None) and tokens(inner, "Paid") == []


@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_whose_limit_leaves_a_thread_launches_what_is_due(mode: ExecutionMode):
    source, held = Listened(NINE), Held()
    outer, inner = house("a timed transition", held, source, True)
    summary = asyncio.run(ended(outer, inner, held, source, True, mode, threads=2))
    assert tokens(inner, "Paid") == [7] and (summary.quiesced, summary.waiting) == (True, None)


@pytest.mark.parametrize("what", ["a try", "a timed transition"])
def test_a_thread_whose_function_has_returned_holds_nothing_due_up(what: str):
    """A round more lands ``Mix`` first, as every call on the tree does, and then
    launches what is due. While ``Mix`` runs it would launch nothing."""
    source, held = Listened(NINE), Held()
    outer, inner = house(what, held, source, True)
    due = "Charge" if what == "a try" else "Ring"

    def left() -> tuple[bool, Optional[str]]:
        """Whether a round more would launch something, and what is due."""
        Waits.begin(inner)
        due = Waits.due_by(inner, ClockStates.reading(outer._clock), launches=True)
        return Waits.a_round_more(inner), None if due is None else due.transition

    async def go() -> None:
        await tried_once(outer, inner)
        mix = await NetOperations.fire(outer, "Mix", threads=1)
        assert mix is not None
        source.move_on(10 * SECOND)
        try:
            assert left() == (False, due)
            ThreadLimits.set(outer, 2)
            assert left() == (True, due), "a second thread is free"
            ThreadLimits.set(outer, 1)
        finally:
            held.gate.set()
        await NetOperations.until_returned(outer)
        assert mix.outcome is None and left() == (True, due)
        await NetOperations.wait(outer, [mix])

    asyncio.run(go())


@CLOCKS
@pytest.mark.parametrize("what", ["a try", "a timed transition", "an untimed transition"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_given_no_instant_that_waits_for_the_thread_has_not_come_to_rest(
    mode: ExecutionMode, what: str, moving: bool,
):
    """What is firable, or a try due, waits for the thread ``Mix`` has, and launches once
    ``Mix`` has landed: the run ends, having nothing it can launch or land, but its net
    has not quiesced, where it said it had. It names nothing, as the run given an
    instant with nothing due. A run once ``Mix`` has landed launches it and quiesces."""
    source, held = Listened(NINE), Held()
    outer, inner = house(what, held, source, moving)

    async def go() -> None:
        await tried_once(outer, inner)
        mix = await NetOperations.fire(outer, "Mix", threads=1)
        assert mix is not None and await asyncio.to_thread(held.begun.wait, 5)
        try:
            source.move_on(10 * SECOND) if moving else NetOperations.advance(outer, by=10 * SECOND)
            waits = await asyncio.wait_for(Runner.run(RunContext(inner, mode=mode)), 5)
            assert mix.outcome is None and tokens(inner, "Paid") == []
            assert (waits.quiesced, waits.waiting, waits.counts.launched) == (False, None, 0)
        finally:
            held.gate.set()
        await NetOperations.wait(outer, [mix])
        rests = await asyncio.wait_for(Runner.run(RunContext(inner, mode=mode)), 5)
        assert (rests.quiesced, rests.waiting) == (True, None) and tokens(inner, "Paid") == [7]

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_inside_with_nothing_firable_quiesces_though_the_net_around_has_the_thread(mode: ExecutionMode):
    source, held = Listened(NINE), Held()
    outer, inner = house("an untimed transition", held, source, False)
    NestedNets.take(inner, "Bells")

    async def go() -> None:
        mix = await NetOperations.fire(outer, "Mix", threads=1)
        assert mix is not None
        try:
            summary = await asyncio.wait_for(Runner.run(RunContext(inner, mode=mode)), 5)
            assert mix.outcome is None and (summary.quiesced, summary.waiting) == (True, None)
        finally:
            held.gate.set()
        await NetOperations.wait(outer, [mix])

    asyncio.run(go())
