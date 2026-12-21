"""A run lands every firing in flight in its net and in every net inside it, at any
depth, whoever launched it, the nets of passive places included (``firing.md`` 4,
``nets-inside-nets.md`` 22). It waits for such a firing as for one of its own: it is
not at rest while one is in flight, it wakes as its transition function returns and
at its real-time limit or deadline, and fails it then. A failure it lands ends it
with that failure as its error. The program's handle tells the outcome afterwards.
Where a run launches is unchanged: nothing in the nets of passive places, and no
reservation.

A harbour: ``Yard`` holds ships and is passive; each ship is a net with ``Inspect``;
the harbour's ``Unload`` moves a ship from ``Yard`` to ``Docked``, also passive. The
program fires ``Inspect`` inside a ship without waiting, then runs the harbour.

Transition functions are async and gated by events, and time moves only when a test
moves the source of real time (``ManualTime``) or advances the simulated clock, so
every order a test checks is fixed by the test."""

import asyncio
import datetime
from typing import Any, Optional

import pytest

from petritype import (
    Arcs,
    LaunchWaiting,
    PathStep,
    Clock,
    Counts,
    DeadlinePassedError,
    ExecutionMode,
    Firing,
    Landed,
    Launched,
    ManualTime,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    SubnetPlace,
    TimedOutError,
    Timings,
    Transition,
    TransitionFailedError,
)

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
HOUR = datetime.timedelta(hours=1)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]


class Gate:
    """An async transition function that says it has started, waits until the test
    opens the gate, then hands back what it took or, if it ``fails``, raises."""

    def __init__(self, fails: bool = False) -> None:
        self.started = asyncio.Event()
        self.open = asyncio.Event()
        self.fails = fails

    async def function(self, x: int) -> int:
        self.started.set()
        await self.open.wait()
        if self.fails:
            raise ValueError(f"check {x} found a fault")
        return x


async def at_once(x: int) -> int:
    return x


def keep_ship(ship: Net) -> Net:
    return ship


def ship(function: Any = at_once, checks: tuple[int, ...] = (1,), template: str = "Ship", **inspect: Any) -> Net:
    """A ship: ``Inspect`` takes a check and logs it."""
    return NetOperations.build([
        Place("Checks", int, list(checks)), Place("Logged", int),
        Transition("Inspect", function, inputs=[Arcs.take("x", "Checks")], outputs=[Arcs.output("logged", "Logged")],
                   **inspect),
    ], template=template)


def harbour(*ships: Net, clock: Optional[Clock] = None, extra: tuple = ()) -> Net:
    """The yard, passive, whose ``Unload`` moves the oldest free ship to ``Docked``,
    passive too; ``extra`` parts are added to it."""
    return NetOperations.build([
        Place("Yard", Net, list(ships), nested=True, stepping="passive"),
        Place("Docked", Net, nested=True, stepping="passive"),
        Transition("Unload", keep_ship, inline=True, inputs=[Arcs.take("ship", "Yard")],
                   outputs=[Arcs.output("docked", "Docked")]),
        *extra,
    ], template="Harbour", clock=clock if clock is not None else Clock.real())


async def turns(n: int = 50) -> None:
    """``n`` turns of the event loop: what a run does in them needs no timer."""
    for _ in range(n):
        await asyncio.sleep(0)


async def inspecting(inner: Net, gate: Optional[Gate] = None) -> Firing:
    """The program fires ``Inspect`` in ``inner`` and does not wait for it."""
    firing = await NetOperations.fire(inner, "Inspect")
    assert firing is not None and firing.outcome is None
    if gate is not None:
        await asyncio.wait_for(gate.started.wait(), 5)
    return firing


def tokens(net: Net, place: str) -> list:
    return list(net.place_named(place).tokens)


# --- the example: the run waits, lands, fails ------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_run_waits_for_a_firing_the_program_launched_in_a_passive_net_lands_it_and_goes_on(mode):
    gate = Gate()
    first = ship(gate.function)
    net = harbour(first)
    inspect = await inspecting(first, gate)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await turns()
    assert not run.done(), "Unload waits for Inspect, and the run is not at rest while Inspect is in flight"
    assert tokens(net, "Yard") == [first] and inspect.outcome is None
    gate.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert (summary.quiesced, summary.waiting) == (True, None)
    assert summary.counts == Counts(reserved=1, launched=1, landed=2), "Unload, and Inspect, landed and not launched"
    assert summary.transition_counts == {"Unload": Counts(reserved=1, launched=1, landed=1)}
    assert tokens(net, "Docked") == [first] and tokens(first, "Logged") == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_the_programs_handle_tells_the_outcome_of_a_firing_the_run_landed(mode):
    gate = Gate()
    first = ship(gate.function)
    net = harbour(first)
    inspect = await inspecting(first, gate)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await turns()
    gate.open.set()
    await asyncio.wait_for(run, 5)
    outcome = inspect.outcome
    assert outcome is not None and outcome.landed and outcome.error is None
    assert [(token.arc, token.place) for token in outcome.produced] == [("logged", "Logged")]
    assert await NetOperations.wait(first, [inspect]) == [outcome], "a wait answers at once"
    assert await NetOperations.catch_up(first) == [] and NetOperations.firings_in_flight(first) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_the_failure_of_a_firing_the_program_launched_inside_ends_the_run_with_that_failure(mode):
    gate = Gate(fails=True)
    first = ship(gate.function)
    net = harbour(first)
    inspect = await inspecting(first, gate)
    context = RunContext(net=net, mode=mode)
    run = asyncio.ensure_future(Runner.run(context))
    await turns()
    assert not run.done()
    gate.open.set()
    with pytest.raises(TransitionFailedError) as failed:
        await asyncio.wait_for(run, 5)
    outcome = inspect.outcome
    assert outcome is not None and not outcome.landed and outcome.kind == "transition_function"
    assert failed.value is outcome.error and failed.value.transition_name == "Inspect"
    assert isinstance(failed.value.__cause__, ValueError)
    assert (context.n_launched, context._n_landed, context._n_failed) == (0, 0, 1), "failed in the run, not launched"
    assert tokens(first, "Checks") == [1] and tokens(net, "Yard") == [first], "the check back; nothing unloaded"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_the_run_fails_a_firing_inside_at_its_real_time_limit_the_earliest_first_and_ends_with_it(mode):
    """Two ships, the second's ``Inspect`` limited to 10 seconds, the first's to 30. The
    run wakes as the source of real time passes 10 seconds, fails that one as timed out,
    lets the other land, and ends with the failure."""
    source = ManualTime(NINE)
    slow, quick = Gate(), Gate()
    first, second = ship(slow.function, real_time_limit=30), ship(quick.function, real_time_limit=10)
    net = harbour(first, second, clock=Clock.simulated(NINE, source=source))
    landing = await inspecting(first, slow)
    timing_out = await inspecting(second, quick)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await turns()
    source.move_on(9 * SECOND)
    await turns()
    assert not run.done() and timing_out.outcome is None, "within its limit"
    source.move_on(2 * SECOND)
    await turns()
    outcome = timing_out.outcome
    assert outcome is not None and outcome.kind == "timed_out", "failed at its limit, while the run waited"
    assert tokens(second, "Checks") == [1]
    assert not run.done(), "the other lands before the run ends"
    slow.open.set()
    with pytest.raises(TransitionFailedError) as failed:
        await asyncio.wait_for(run, 5)
    assert failed.value is outcome.error and isinstance(failed.value.__cause__, TimedOutError)
    assert landing.outcome is not None and landing.outcome.landed


@pytest.mark.asyncio
@pytest.mark.parametrize("moves", [True, False], ids=["a clock that moves", "a clock that stands still"])
@pytest.mark.parametrize("mode", MODES)
async def test_the_run_fails_a_firing_inside_at_its_deadline_and_ends_with_it(mode, moves):
    """On a clock that moves the run wakes as the clock reads the deadline; on one that
    stands still only the holder's advance reaches it, the run waiting meanwhile."""
    source = ManualTime(NINE)
    gate = Gate()
    first = ship(gate.function, net_time_deadline=Timings.after(5 * SECOND), real_time_limit=600)
    net = harbour(first, clock=Clock.simulated(NINE, rate=1 if moves else 0, source=source))
    inspect = await inspecting(first, gate)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await turns()
    assert not run.done() and NetOperations.now(net) == NINE
    if moves:
        source.move_on(5 * SECOND)
    else:
        NetOperations.advance(net)
    with pytest.raises(TransitionFailedError) as failed:
        await asyncio.wait_for(run, 5)
    outcome = inspect.outcome
    assert outcome is not None and outcome.kind == "deadline_passed" and failed.value is outcome.error
    assert isinstance(failed.value.__cause__, DeadlinePassedError)
    assert NetOperations.now(net) == NINE + 5 * SECOND and tokens(first, "Checks") == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_run_indefinitely_lands_a_firing_inside_and_ends_on_one_that_fails(mode):
    gate = Gate()
    first = ship(gate.function)
    net = harbour(first)
    inspect = await inspecting(first, gate)
    stop = asyncio.Event()
    run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=net, mode=mode, stop=stop)))
    await turns()
    gate.open.set()
    await turns()
    assert inspect.outcome is not None and inspect.outcome.landed, "landed by the run, which went on"
    assert tokens(net, "Docked") == [first]
    stop.set()
    await asyncio.wait_for(run, 5)

    failing = Gate(fails=True)
    second = ship(failing.function)
    net = harbour(second)
    await inspecting(second, failing)
    run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=net, mode=mode, stop=asyncio.Event())))
    await turns()
    failing.open.set()
    with pytest.raises(TransitionFailedError):
        await asyncio.wait_for(run, 5)


# --- every depth, every way of holding a net --------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_run_lands_a_firing_two_levels_deep_and_its_events_reach_the_net_around(mode):
    """A crate in a passive hold of a ship in the yard: the program fires ``Seal`` in
    the crate; the run waits, lands it, then unloads the ship. The landing is told to an
    observer of the harbour with the way down to the crate."""
    gate = Gate()
    crate = NetOperations.build([
        Place("Open", int, [1]), Place("Sealed", int),
        Transition("Seal", gate.function, inputs=[Arcs.take("x", "Open")], outputs=[Arcs.output("y", "Sealed")]),
    ], template="Crate")
    carrier = NetOperations.build([Place("Hold", Net, [crate], nested=True, stepping="passive")], template="Ship")
    net = harbour(carrier)
    told: list[tuple[str, str, int]] = []
    NetOperations.observe(net, lambda event, path, _net: told.append((type(event).__name__, getattr(
        event, "transition", ""), len(path))) if isinstance(event, (Landed, Launched)) else None)
    firing = await NetOperations.fire(crate, "Seal")
    assert firing is not None
    await asyncio.wait_for(gate.started.wait(), 5)
    told.clear()
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await turns()
    assert not run.done() and tokens(net, "Yard") == [carrier], "the ship's net is busy two levels down"
    gate.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert summary.quiesced and summary.counts == Counts(reserved=1, launched=1, landed=2)
    assert firing.outcome is not None and firing.outcome.landed and tokens(crate, "Sealed") == [1]
    assert told == [("Landed", "Seal", 2), ("Launched", "Unload", 0), ("Landed", "Unload", 0)]
    assert tokens(net, "Docked") == [carrier]


@pytest.mark.asyncio
@pytest.mark.parametrize("stepping", ["passive", "inner_first"])
@pytest.mark.parametrize("mode", MODES)
async def test_a_run_lands_a_firing_the_program_launched_in_a_subnet(mode, stepping):
    """The harbour's office is a subnet; the program fires ``File`` there. The run lands
    it whether or not its steps enter the office, and a failure there ends it."""
    for fails in (False, True):
        gate = Gate(fails=fails)
        office = NetOperations.build([
            Place("Forms", int, [1]), Place("Filed", int),
            Transition("File", gate.function, inputs=[Arcs.take("x", "Forms")], outputs=[Arcs.output("y", "Filed")]),
        ], template="Office")
        net = harbour(extra=(SubnetPlace("Office", office, stepping=stepping),))
        firing = await NetOperations.fire(office, "File")
        assert firing is not None
        await asyncio.wait_for(gate.started.wait(), 5)
        run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
        await turns()
        assert not run.done(), "the run waits for File"
        gate.open.set()
        if fails:
            with pytest.raises(TransitionFailedError) as failed:
                await asyncio.wait_for(run, 5)
            assert firing.outcome is not None and failed.value is firing.outcome.error
            assert tokens(office, "Forms") == [1]
        else:
            summary = await asyncio.wait_for(run, 5)
            assert summary.quiesced and summary.counts == Counts(landed=1)
            assert firing.outcome is not None and firing.outcome.landed and tokens(office, "Filed") == [1]


# --- where the run lands, and in what order ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_round_lands_its_net_first_then_each_net_inside_in_walk_order(mode):
    """Three ships, ``A``, ``B`` and ``C``: the program fires ``Inspect`` in ``C``, then in
    ``A``, then the harbour's own ``Paint``, and the three transition functions have
    returned as the run starts. Its first round lands them before it launches anything:
    the harbour's first, then the ships' in the order the yard holds them, ``A`` before
    ``C``, whatever order they were launched in. Then it unloads the ships, every one
    free, the oldest first."""
    gates = {name: Gate() for name in ("A", "C", "Paint")}
    a, b, c = ship(gates["A"].function, template="A"), ship(template="B"), ship(gates["C"].function, template="C")
    net = harbour(a, b, c, extra=(
        Place("Hulls", int, [1]), Place("Painted", int),
        Transition("Paint", gates["Paint"].function, inputs=[Arcs.take("x", "Hulls")],
                   outputs=[Arcs.output("y", "Painted")]),
    ))
    told: list[tuple[str, str, str]] = []

    def note(event: Any, _path: Any, where: Net) -> None:
        if isinstance(event, (Launched, Landed)):
            told.append((type(event).__name__, event.transition, where.template))

    NetOperations.observe(net, note)
    await inspecting(c, gates["C"])
    await inspecting(a, gates["A"])
    paint = await NetOperations.fire(net, "Paint")
    assert paint is not None
    await asyncio.wait_for(gates["Paint"].started.wait(), 5)
    gates["Paint"].open.set()
    await asyncio.wait_for(NetOperations.until_returned(net), 5)  # Paint's, the only one let through
    for name, inner in (("C", c), ("A", a)):
        gates[name].open.set()
        await asyncio.wait_for(NetOperations.until_returned(inner), 5)
    told.clear()
    summary = await asyncio.wait_for(Runner.run(RunContext(net=net, mode=mode)), 5)
    assert summary.quiesced and summary.counts == Counts(reserved=3, launched=3, landed=6)
    assert told == [
        ("Landed", "Paint", "Harbour"), ("Landed", "Inspect", "A"), ("Landed", "Inspect", "C"),
        ("Launched", "Unload", "Harbour"), ("Landed", "Unload", "Harbour"),
        ("Launched", "Unload", "Harbour"), ("Landed", "Unload", "Harbour"),
        ("Launched", "Unload", "Harbour"), ("Landed", "Unload", "Harbour"),
    ]
    assert tokens(net, "Docked") == [a, b, c], "every ship free, the oldest first"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_run_lands_a_firing_the_program_launches_inside_while_it_goes_as_it_returns(mode):
    """The harbour's own ``Paint`` keeps the run going; meanwhile the program fires
    ``Inspect`` in a ship. The run lands ``Inspect`` as its transition function
    returns, before ``Paint``'s does."""
    paint, gate = Gate(), Gate()
    first = ship(gate.function)
    net = harbour(first, extra=(
        Place("Hulls", int, [1]), Place("Painted", int),
        Transition("Paint", paint.function, inputs=[Arcs.take("x", "Hulls")], outputs=[Arcs.output("y", "Painted")]),
    ))
    NetOperations.switch_off(net, "Unload")
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await asyncio.wait_for(paint.started.wait(), 5)
    inspect = await inspecting(first, gate)
    gate.open.set()
    await turns()
    assert inspect.outcome is not None and inspect.outcome.landed, "landed by the run while Paint is in flight"
    assert not run.done()
    paint.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert summary.counts == Counts(reserved=2, launched=2, landed=2), "the program's Inspect counted as the run's"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_an_idle_run_that_goes_on_wakes_for_a_firing_the_program_launches_inside_and_lands_it(mode):
    """``run_indefinitely`` waits with nothing to do; the program fires ``Inspect`` in a
    ship. The run looks again as the transition function starts, and lands it as it
    returns, not only once the run is stopped."""
    gate = Gate()
    first = ship(gate.function)
    net = harbour(first)
    NetOperations.switch_off(net, "Unload")
    stop = asyncio.Event()
    run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=net, mode=mode, stop=stop)))
    await turns()
    inspect = await inspecting(first, gate)
    await turns()
    gate.open.set()
    await turns()
    assert inspect.outcome is not None and inspect.outcome.landed, "landed while the run went on"
    stop.set()
    await asyncio.wait_for(run, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_run_still_launches_nothing_in_a_passive_net_where_it_lands(mode):
    """The ship has two checks; the program fires ``Inspect`` once. The run lands it, and
    though ``Inspect`` is enabled again it launches nothing there: the nets of passive
    places count for no rest."""
    gate = Gate()
    first = ship(gate.function, checks=(1, 2))
    net = harbour(first)
    NetOperations.switch_off(net, "Unload")
    inspect = await inspecting(first, gate)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await turns()
    assert not run.done()
    gate.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert (summary.quiesced, summary.waiting, summary.counts) == (True, None, Counts(landed=1))
    assert inspect.outcome is not None and inspect.outcome.landed
    assert tokens(first, "Logged") == [1] and tokens(first, "Checks") == [2], "the second check is not taken"
    assert NetOperations.firings_in_flight(first) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_cancelled_run_cancels_a_firing_inside_it_did_not_launch(mode):
    gate = Gate()
    first = ship(gate.function)
    net = harbour(first)
    inspect = await inspecting(first, gate)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await turns()
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    assert inspect.outcome is not None and inspect.outcome.kind == "cancelled"
    assert tokens(first, "Checks") == [1] and NetOperations.firings_in_flight(first) == ()


# --- an instant to run until ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_on_a_clock_that_stands_still_a_run_until_an_instant_waits_for_a_firing_inside_before_it_advances(mode):
    gate = Gate()
    first = ship(gate.function)
    net = harbour(first, clock=Clock.simulated(NINE))
    inspect = await inspecting(first, gate)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode), until=NINE + HOUR))
    await turns()
    assert not run.done() and NetOperations.now(net) == NINE, "not at rest: it waits and moves no clock"
    gate.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert (summary.quiesced, summary.waiting) == (True, None)
    assert NetOperations.now(net) == NINE + HOUR, "at rest, it went to the instant"
    assert inspect.outcome is not None and inspect.outcome.landed and tokens(net, "Docked") == [first]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_on_a_clock_that_moves_a_run_that_comes_to_its_instant_lands_a_firing_inside_before_it_ends(mode):
    """The clock reads the instant while ``Inspect`` is in flight, which the run waits
    for. The round its return wakes is the run's last: it lands ``Inspect`` first, then
    fires what that let fire, ``Unload`` of the ship now free, as any round does, and
    the run ends."""
    source = ManualTime(NINE)
    gate = Gate()
    first = ship(gate.function)
    net = harbour(first, clock=Clock.simulated(NINE, rate=1, source=source))
    inspect = await inspecting(first, gate)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode), until=NINE + 10 * SECOND))
    await turns()
    source.move_on(20 * SECOND)
    await turns()
    assert not run.done() and inspect.outcome is None, "past the instant, the run waits for Inspect"
    gate.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert (summary.quiesced, summary.waiting, summary.counts) == (
        True, None, Counts(reserved=1, launched=1, landed=2),
    )
    assert inspect.outcome is not None and inspect.outcome.landed
    assert tokens(net, "Yard") == [] and tokens(net, "Docked") == [first], "the last round unloaded it"


# --- a reservation inside ----------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_run_launches_no_reservation_inside_and_lands_it_once_the_program_launches_it(mode):
    """A firing reserved in a ship waits for its launch: the run ends saying so, the
    ship in the yard, its check held. Launched by the program, it is in flight, and the
    next run waits for it and lands it."""
    gate = Gate()
    first = ship(gate.function, waits_for_launch=True)
    net = harbour(first)
    reserved = await NetOperations.fire(first, "Inspect")
    assert reserved is not None and reserved.reserved
    summary = await asyncio.wait_for(Runner.run(RunContext(net=net, mode=mode)), 5)
    assert (summary.quiesced, summary.counts) == (False, Counts())
    assert isinstance(summary.waiting, LaunchWaiting)
    assert (summary.waiting.firing, summary.waiting.transition) == (reserved.id, "Inspect")
    assert summary.waiting.path == (PathStep("Yard", net.place_named("Yard").token_ids[0], ""),)
    assert tokens(net, "Yard") == [first] and reserved.outcome is None and reserved.reserved
    launched = await NetOperations.launch(first, "Inspect")
    assert launched.id == reserved.id
    await asyncio.wait_for(gate.started.wait(), 5)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await turns()
    assert not run.done()
    gate.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert summary.quiesced and summary.counts == Counts(reserved=1, launched=1, landed=2)
    assert reserved.outcome is not None and reserved.outcome.landed and tokens(net, "Docked") == [first]
