"""A run on a clock that moves whose last round, the one at the instant it was given,
begins with a firing in flight, whoever launched it, lands that firing and names what
was due by then and did not launch, though a round more would launch it (rules/time.md
21), as a started net does at its ``until`` (PROTOCOL.md §6.3). ``Mix`` has the one
thread; ``Bake`` has waited for it since 5 seconds past nine. Where nothing makes a round
begin between the instant and ``Mix``'s landing, the round after the landing is the
last, and launches ``Bake`` late. No test sleeps or polls: the clock reads a source moved
by hand once the run listens on it, and functions on threads wait at gates."""

import asyncio
from typing import Any, Optional, Sequence

import pytest

from petritype import (
    Arcs, Clock, ClockWaiting, ExecutionMode, ExternalState, Guards, Launched, LaunchWaiting, Net, NetOperations,
    Place, RunContext, Runner, RunSummary, Timings, Transition,
)
from tests.test_a_run_that_ends_at_its_instant_names_what_it_left_due import Held
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import (
    MODES, NINE, SECOND, Declined, Listened, tokens,
)
from tests.test_the_wire_tells_what_a_net_waits_for import hold_nodes, same

CONCURRENT = ExecutionMode.CONCURRENT


def mix(held: Held) -> list[Any]:
    return [
        Place("Jobs", int, [1]), Place("Done", int),
        Transition("Mix", held.function, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   real_time_limit=600),
    ]


def timed(name: str, seconds: Optional[int], **more: Any) -> list[Any]:
    """``name``, due ``seconds`` past nine, or not timed, from ``In <name>``."""
    timing = {} if seconds is None else {"timing": Timings.after(seconds * SECOND)}
    return [
        Place(f"In {name}", int, [1]), Place(f"Out {name}", int),
        Transition(name, same, inputs=[Arcs.take("x", f"In {name}")], outputs=[Arcs.output("y", f"Out {name}")],
                   **timing, **more),
    ]


def built(source: Listened, *nodes: Any) -> Net:
    return NetOperations.build(nodes, exposed=True, clock=Clock.simulated(NINE, rate=1, source=source))


class Sky:
    """``Look``, inline, whose guard reads the sky, which the net does not hold, so that
    each round that chooses asks it, and refuses: when it was asked, by the net's clock."""

    def __init__(self) -> None:
        self.asked: list[Any] = []
        self.heard = asyncio.Event()

    def nodes(self, clock: Any) -> list[Any]:
        def clear(x: int) -> bool:
            self.asked.append(clock())
            self.heard.set()
            return False

        return timed("Look", None, inline=True, guard=Guards.function(clear),
                     reads_external_state=ExternalState(what="the sky"))

    async def round_at(self, seconds: int) -> None:
        """Wait until a round has chosen with the clock ``seconds`` past nine: it goes to
        its wait before anything else on the loop has a turn."""
        while NINE + seconds * SECOND not in self.asked:
            await asyncio.wait_for(self.heard.wait(), 5)
            self.heard.clear()


async def ended(
    net: Net, held: Held, source: Listened, mode: ExecutionMode, moves: Sequence[int], *, until: int = 10,
    launch: Optional[Net] = None, sky: Optional[Sky] = None,
) -> RunSummary:
    """A run until ``until`` seconds past nine, one thread, with ``Mix`` in flight: the
    source moved by each of ``moves`` in turn, each time once the run listens on it, and,
    with ``sky``, has made its round there, and 5 seconds past that once more before
    ``Mix`` returns. ``Mix`` is the run's own firing, or the program's in ``launch``,
    before it."""
    if launch is not None:
        assert await NetOperations.fire(launch, "Mix", threads=1) is not None
    source._heard.clear()
    now = 0
    run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode, threads=1), until=NINE + until * SECOND))
    try:
        assert await asyncio.to_thread(held.begun.wait, 5)
        for seconds in moves:
            await asyncio.wait_for(source.until_heard(), 5)
            assert not run.done()
            source._heard.clear()
            source.move_on(seconds * SECOND)
            now += seconds
            if sky is not None:
                await sky.round_at(now)
        await asyncio.wait_for(source.until_heard(), 5)  # the run has looked, and waits for Mix
        assert not run.done(), "a run lands what is in flight"
        source.move_on(5 * SECOND)
    finally:
        held.gate.set()
    return await asyncio.wait_for(run, 5)


def named(waiting: Any, transition: str, seconds: int) -> bool:
    return isinstance(waiting, ClockWaiting) and (waiting.transition, waiting.at) == (transition, NINE + seconds * SECOND)


@pytest.mark.parametrize("reserved", [False, True], ids=["alone", "beside a reservation"])
def test_a_concurrent_run_names_what_its_own_firing_in_flight_at_its_instant_left_due(reserved: bool):
    """``Tick``, due at the instant, makes the last round begin there, ``Mix`` in
    flight: ``Bake``, due first, waits for the thread, and is named once ``Mix`` has
    landed. The run ended naming nothing."""
    source, held = Listened(NINE), Held()
    net = built(source, *mix(held), *timed("Bake", 5), *timed("Tick", 10, inline=True), *(hold_nodes() if reserved else []))

    async def go() -> RunSummary:
        if reserved:
            assert (await NetOperations.fire(net, "Hold")).reserved
        return await ended(net, held, source, CONCURRENT, [5, 5])

    summary = asyncio.run(go())
    assert tokens(net, "Done") == [1] and tokens(net, "Out Bake") == []
    waiting = summary.waiting
    if reserved:
        assert isinstance(waiting, LaunchWaiting) and waiting.transition == "Hold"
        waiting = waiting.clock
    assert summary.quiesced is False and named(waiting, "Bake", 5)
    assert waiting.words == "waits for the clock: transition 'Bake' has been due to fire since 2026-12-12T09:00:05.000Z"


@pytest.mark.parametrize("where", ["its own net", "a passive place's net"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_names_what_a_firing_the_program_launched_left_due_at_its_instant(mode: ExecutionMode, where: str):
    """The clock is past the instant as the run's first round begins, ``Mix`` in flight
    from before it."""
    source, held = Listened(NINE), Held()
    inside = NetOperations.build(mix(held), exposed=True)
    net = built(source, *(
        mix(held) if where == "its own net" else [Place("Lot", Net, [inside], nested=True, stepping="passive")]
    ), *timed("Bake", 5))

    async def go() -> RunSummary:
        source.move_on(10 * SECOND)
        return await ended(net, held, source, mode, [], launch=net if where == "its own net" else inside)

    summary = asyncio.run(go())
    assert summary.quiesced is False and named(summary.waiting, "Bake", 5) and tokens(net, "Out Bake") == []


def test_a_concurrent_run_names_a_try_its_own_firing_in_flight_at_its_instant_left_due():
    source, held, calls = Listened(NINE), Held(), []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    net = built(
        source, *mix(held), Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   tries=2, wait_between_tries=Timings.after(5 * SECOND)),
        *timed("Tick", 10, inline=True),
    )

    async def go() -> RunSummary:
        firing = await NetOperations.fire(net, "Charge", threads=1)
        assert firing is not None
        await NetOperations.until_returned(net)
        await NetOperations.catch_up(net)
        assert firing.between_tries
        return await ended(net, held, source, CONCURRENT, [5, 5])

    summary = asyncio.run(go())
    assert named(summary.waiting, "Charge", 5) and summary.waiting.what == "try" and calls == [7]


@pytest.mark.parametrize("beside", ["nothing due", "something due once the last round had looked"])
def test_a_run_with_a_firing_in_flight_at_its_instant_and_nothing_left_due_by_then_names_nothing(beside: str):
    """``Note``, not timed, waits for the thread, so a round more would launch it: the
    run ends as a limit ends it. ``Late``, due before ``Mix`` lands, was not due by the
    instant."""
    source, held = Listened(NINE), Held()

    async def go() -> RunSummary:
        sky, more = Sky(), timed("Late", 12) if beside != "nothing due" else []
        net = built(source, *mix(held), *timed("Tick", 10, inline=True), *timed("Note", None), *more,
                    *sky.nodes(lambda: NetOperations.now(net)))
        summary = await ended(net, held, source, CONCURRENT, [10], sky=sky)
        assert tokens(net, "Out Tick") == [1] and tokens(net, "Out Note") == []
        return summary

    summary = asyncio.run(go())
    assert (summary.quiesced, summary.waiting) == (False, None)


def test_a_run_does_not_name_what_came_due_past_its_instant_where_the_landing_ended_what_was_due():
    """``Bake`` is enabled no more once ``Mix`` has put its token in ``Done``; ``Late``
    came due 2 seconds past the instant."""
    source, held = Listened(NINE), Held()

    async def go() -> RunSummary:
        sky = Sky()
        net = built(
            source, *mix(held), Place("In Bake", int, [1]), Place("Out Bake", int),
            Transition("Bake", same, inputs=[Arcs.take("x", "In Bake"), Arcs.inhibit("done", "Done")],
                       outputs=[Arcs.output("y", "Out Bake")], timing=Timings.after(5 * SECOND)),
            *timed("Late", 12), *sky.nodes(lambda: NetOperations.now(net)),
        )
        return await ended(net, held, source, CONCURRENT, [10], sky=sky)

    summary = asyncio.run(go())
    assert (summary.quiesced, summary.waiting) == (False, None)


@pytest.mark.parametrize("mode", MODES)
def test_a_run_whose_last_round_begins_once_its_firing_landed_past_the_instant_launches_what_was_due(
    mode: ExecutionMode,
):
    """Nothing makes a round begin between the instant and ``Mix``'s landing, 2 seconds
    past it: the round after the landing is the last, and launches ``Bake``, late. A
    sequential run makes no round while its own firing is in flight."""
    source, held, launched = Listened(NINE), Held(), []

    async def go() -> RunSummary:
        sky = Sky()
        net = built(source, *mix(held), *timed("Bake", 5), *sky.nodes(lambda: NetOperations.now(net)))
        NetOperations.observe(net, lambda event, path, at: launched.append((event.transition, NetOperations.now(net)))
                              if isinstance(event, Launched) else None)
        concurrent = mode is CONCURRENT
        return await ended(net, held, source, mode, [5] if concurrent else [], until=8 if concurrent else 3,
                           sky=sky if concurrent else None)

    summary = asyncio.run(go())
    assert launched == [("Mix", NINE), ("Bake", NINE + (10 if mode is CONCURRENT else 5) * SECOND)]
    assert (summary.quiesced, summary.waiting) == (True, None)


@pytest.mark.counts_calls
def test_the_end_asks_nothing_the_last_round_asked():
    """``Look`` and ``Bake``, whose guards read what the net does not hold, are each
    asked once in the last round, and not again before or after ``Mix`` lands."""
    source, held = Listened(NINE), Held()

    async def go() -> tuple[RunSummary, list[Any]]:
        sky = Sky()
        net = built(source, *mix(held), *timed("Bake", 5, guard=Guards.function(looks), reads_external_state=ExternalState(
            what="the oven",
        )), *timed("Tick", 10, inline=True), *sky.nodes(lambda: NetOperations.now(net)))
        return await ended(net, held, source, CONCURRENT, [5, 5], sky=sky), sky.asked, baked

    baked: list[Any] = []

    def looks(x: int) -> bool:
        baked.append(source.time_of_day())
        return True

    summary, asked, baked = asyncio.run(go())
    assert named(summary.waiting, "Bake", 5) and asked[-1] == baked[-1] == NINE + 10 * SECOND
    for each in (asked, baked):
        assert each.count(NINE + 5 * SECOND) == each.count(NINE + 10 * SECOND) == 1, each
