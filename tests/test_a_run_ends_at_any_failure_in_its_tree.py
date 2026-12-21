"""A run ends at any failure in its tree (``firing.md`` 4 and 22, PROTOCOL.md §6.3).

While a run goes, a firing that fails in its net or in a net inside it, at any depth,
ends it with that failure as its error, whoever launched the firing and whoever landed
it: the run, the program's own wait, or the program's fire of an inline transition
function. A cancelled firing ends nothing: it is counted failed, and the run goes on.
The run ends at its first chance: it launches nothing more, lands what is in flight, and
gives the first failure told as its error, a note for each other. A failure before it
started ends nothing. The protocol runner's started net stops the same way.

A bell tower: ``Ring`` takes a rope and rings, switched off so that the run leaves it to
the program, which switches it on and fires it; ``Toll`` takes a bell and tolls;
``Bless`` takes a candle and waits for its launch. A harbour: ships in a passive
``Yard``, each with ``Inspect``.

The source of real time is moved only by the test (``ManualTime``) and the clock
stands still. A run that goes on until stopped is given a pace on that source, so it
sleeps between rounds until the test moves it: what the program does meanwhile, the run
sees only in its next round. Transition functions are inline, or async and gated."""

import asyncio
import datetime
import inspect
from typing import Any, Optional

import pytest

from petritype import (
    Arcs,
    Cancel,
    Clock,
    ControlSpec,
    Counts,
    ExecutionMode,
    Extend,
    Failed,
    Firing,
    ManualTime,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    SwitchOn,
    Timings,
    Transition,
    TransitionFailedError,
    apply_control,
    petri_net,
)
from tests.test_runner_owner import Harness, methods

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
PACE = 60  # seconds of the source from the start of one round to the start of the next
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
            raise ValueError(f"{x} snapped")
        return x


def snap(x: int) -> int:
    raise ValueError(f"{x} snapped")


def mute(x: int) -> Any:
    return f"bell {x}"  # no int: the result cannot be placed


def ring(x: int) -> int:
    return x


def tower(
    source: ManualTime, ring_function: Any = snap, *, ropes: tuple[int, ...] = (1,), bells: tuple[int, ...] = (),
    toll: Any = ring, candles: tuple[int, ...] = (), **ringing: Any,
) -> Net:
    """The bell tower, ``Ring`` switched off: inline unless its transition function is async."""
    net = NetOperations.build([
        Place("Ropes", int, list(ropes)), Place("Rung", int),
        Place("Bells", int, list(bells)), Place("Tolled", int),
        Place("Candles", int, list(candles)), Place("Blessed", int),
        Transition("Ring", ring_function, inputs=[Arcs.take("x", "Ropes")], outputs=[Arcs.output("y", "Rung")],
                   inline=not inspect.iscoroutinefunction(ring_function), **ringing),
        Transition("Toll", toll, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Tolled")],
                   inline=not inspect.iscoroutinefunction(toll)),
        Transition("Bless", ring, inline=True, waits_for_launch=True, inputs=[Arcs.take("x", "Candles")],
                   outputs=[Arcs.output("y", "Blessed")]),
    ], template="Tower", clock=Clock.simulated(NINE, source=source))
    NetOperations.switch_off(net, "Ring")
    return net


def keep(ship: Net) -> Net:
    return ship


def ship(function: Any = snap, template: str = "Ship", **inspecting: Any) -> Net:
    return NetOperations.build([
        Place("Checks", int, [1]), Place("Logged", int),
        Transition("Inspect", function, inputs=[Arcs.take("x", "Checks")], outputs=[Arcs.output("y", "Logged")],
                   inline=not inspect.iscoroutinefunction(function), **inspecting),
    ], template=template)


def harbour(source: ManualTime, *ships: Net, extra: tuple = ()) -> Net:
    """Ships in a passive ``Yard``; nothing of the harbour's own is enabled."""
    return NetOperations.build([
        Place("Yard", Net, list(ships), nested=True, stepping="passive"),
        Place("Docked", Net, nested=True, stepping="passive"),
        *extra,
    ], template="Harbour", clock=Clock.simulated(NINE, source=source))


async def turns(n: int = 50) -> None:
    """``n`` turns of the event loop: what a run does in them needs no timer."""
    for _ in range(n):
        await asyncio.sleep(0)


def tokens(net: Net, place: str) -> list:
    return list(net.place_named(place).tokens)


async def asleep(net: Net, mode: ExecutionMode, stop: Optional[asyncio.Event] = None) -> tuple[RunContext, Any]:
    """``run_indefinitely`` with a pace, its first round taking one command that
    changes nothing: it then sleeps until the test moves the source by ``PACE``."""
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(SwitchOn("Toll"))
    context = RunContext(net=net, mode=mode, inbox=inbox, stop=stop if stop is not None else asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(context, pace=PACE))
    await turns()
    assert not run.done() and inbox.empty()
    return context, run


async def ringing(net: Net) -> Firing:
    """The program switches ``Ring`` on, fires it and switches it off again, so that the
    run never fires it."""
    NetOperations.switch_on(net, "Ring")
    firing = await NetOperations.fire(net, "Ring")
    NetOperations.switch_off(net, "Ring")
    assert firing is not None
    return firing


def failed_with(firing: Firing, kind: str = "transition_function") -> TransitionFailedError:
    outcome = firing.outcome
    assert outcome is not None and not outcome.landed and outcome.kind == kind, outcome
    assert outcome.error is not None
    return outcome.error


# --- the examples: who launched it, who landed it -----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_firing_the_program_leaves_in_flight_that_fails_ends_the_run(mode):
    source, gate = ManualTime(NINE), Gate(fails=True)
    net = tower(source, gate.function)
    run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=net, mode=mode, stop=asyncio.Event())))
    await turns()
    firing = await ringing(net)
    await turns()
    assert not run.done() and firing.outcome is None
    gate.open.set()
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(run, 5)
    assert raised.value is failed_with(firing)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_firing_the_program_waits_for_itself_that_fails_ends_the_run(mode):
    """The race: the program's own wait lands the failure while the run sleeps; the run
    ends at its next round all the same, counting the failure."""
    source, gate = ManualTime(NINE), Gate(fails=True)
    net = tower(source, gate.function)
    context, run = await asleep(net, mode)
    firing = await ringing(net)
    waiting = asyncio.ensure_future(NetOperations.wait(net, [firing]))
    await turns()
    gate.open.set()
    [outcome] = await asyncio.wait_for(waiting, 5)
    assert outcome is not None and outcome.kind == "transition_function", "the program's wait landed it"
    await turns()
    assert not run.done(), "the run sleeps between rounds"
    source.move_on(PACE * SECOND)
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(run, 5)
    assert raised.value is failed_with(firing)
    assert (context.n_launched, context._n_landed, context._n_failed) == (1, 0, 1), "the program's Ring, counted"
    assert tokens(net, "Ropes") == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_an_inline_firing_the_program_fires_that_fails_ends_a_run_that_waits(mode):
    """The failure lands within the program's fire; it wakes the run, which waits for
    nothing else, and ends it at once."""
    source = ManualTime(NINE)
    net = tower(source)
    run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=net, mode=mode, stop=asyncio.Event())))
    await turns()
    firing = await ringing(net)
    error = failed_with(firing)
    await turns()
    assert run.done(), "woken by the failure"
    with pytest.raises(TransitionFailedError) as raised:
        await run
    assert raised.value is error


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_an_inline_failure_ends_a_run_that_ends_and_what_is_in_flight_lands_first(mode):
    """``Toll``, the run's own, is in flight; the program's inline ``Ring`` fails. The run
    launches nothing more, waits for ``Toll`` and lands it, then ends with the failure."""
    source, gate = ManualTime(NINE), Gate()
    net = tower(source, bells=(1, 2), toll=gate.function)
    context = RunContext(net=net, mode=mode)
    run = asyncio.ensure_future(Runner.run(context))
    await asyncio.wait_for(gate.started.wait(), 5)
    firing = await ringing(net)
    await turns()
    assert not run.done(), "Toll lands first"
    gate.open.set()
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(run, 5)
    assert raised.value is failed_with(firing)
    assert tokens(net, "Tolled") == [1] and tokens(net, "Bells") == [2], "Toll landed; nothing more launched"
    assert (context.n_launched, context._n_landed, context._n_failed) == (2, 1, 1), "the program's Ring counted too"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_failure_the_programs_wait_lands_in_a_passive_net_ends_the_run(mode):
    """``Inspect`` in a ship in the passive yard, launched by the program, fails, and
    the program's wait lands it while the run sleeps."""
    source, gate = ManualTime(NINE), Gate(fails=True)
    first = ship(gate.function)
    net = harbour(source, first)
    inspect = await NetOperations.fire(first, "Inspect")
    assert inspect is not None
    context, run = await asleep(net, mode)
    waiting = asyncio.ensure_future(NetOperations.wait(first, [inspect]))
    await turns()
    gate.open.set()
    await asyncio.wait_for(waiting, 5)
    await turns()
    assert not run.done() and inspect.outcome is not None
    source.move_on(PACE * SECOND)
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(run, 5)
    assert raised.value is failed_with(inspect)
    assert context._n_failed == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_failure_two_levels_deep_ends_the_run(mode):
    """A crate in the passive hold of a ship in the yard: the program fires ``Seal`` in
    the crate, inline, and it fails."""
    source = ManualTime(NINE)
    crate = NetOperations.build([
        Place("Open", int, [1]), Place("Sealed", int),
        Transition("Seal", snap, inline=True, inputs=[Arcs.take("x", "Open")], outputs=[Arcs.output("y", "Sealed")]),
    ], template="Crate")
    carrier = NetOperations.build([Place("Hold", Net, [crate], nested=True, stepping="passive")], template="Ship")
    net = harbour(source, carrier)
    context = RunContext(net=net, mode=mode, stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(context))
    await turns()
    seal = await NetOperations.fire(crate, "Seal")
    assert seal is not None
    await turns()
    assert run.done()
    with pytest.raises(TransitionFailedError) as raised:
        await run
    assert raised.value is failed_with(seal) and context._n_failed == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_failure_before_the_run_started_does_not_end_it(mode):
    source = ManualTime(NINE)
    net = tower(source, bells=(1,))
    firing = await ringing(net)
    failed_with(firing)
    NetOperations.switch_off(net, "Ring")
    summary = await asyncio.wait_for(Runner.run(RunContext(net=net, mode=mode)), 5)
    assert summary.quiesced and summary.counts == Counts(reserved=1, launched=1, landed=1)
    assert tokens(net, "Tolled") == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["transition_function", "result", "timed_out", "deadline_passed"])
@pytest.mark.parametrize("mode", MODES)
async def test_every_kind_of_failure_but_a_cancel_ends_the_run(mode, kind):
    """The function failed, the result could not be placed, the real-time limit, the
    deadline on the net's clock: each landed by the program while the run sleeps."""
    source = ManualTime(NINE)
    if kind in ("transition_function", "result"):
        net = tower(source, snap if kind == "transition_function" else mute)
        context, run = await asleep(net, mode)
        firing = await ringing(net)
    else:
        gate = Gate()
        limits: dict[str, Any] = (
            {"real_time_limit": 5} if kind == "timed_out"
            else {"net_time_deadline": Timings.after(5 * SECOND), "real_time_limit": 600}
        )
        net = tower(source, gate.function, **limits)
        context, run = await asleep(net, mode)
        firing = await ringing(net)
        waiting = asyncio.ensure_future(NetOperations.wait(net, [firing]))
        await turns()
        if kind == "timed_out":
            source.move_on(10 * SECOND)  # past the limit, short of the pace
        else:
            NetOperations.advance(net)
        await asyncio.wait_for(waiting, 5)
    error = failed_with(firing, kind)
    await turns()
    assert not run.done()
    source.move_on(PACE * SECOND)
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(run, 5)
    assert raised.value is error and context._n_failed == 1


# --- when the run ends, and with which error ---------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_the_first_failure_told_is_the_runs_error_and_each_other_a_note(mode):
    source = ManualTime(NINE)
    net = tower(source)
    context, run = await asleep(net, mode)
    first = await ringing(net)
    second = await ringing(net)
    assert (first.id, second.id) == (1, 2)
    source.move_on(PACE * SECOND)
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(run, 5)
    assert raised.value is failed_with(first)
    notes = getattr(raised.value, "__notes__", [])
    assert [note for note in notes if "'Ring' failed too, before the run ended" in note and "snapped" in note]
    assert context._n_failed == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_run_that_has_seen_a_failure_launches_nothing_more(mode):
    """While the run sleeps, a bell is given to it as input and the program's ``Ring``
    fails: the run's next round ends it before it takes the input, so ``Toll`` never
    launches."""
    source = ManualTime(NINE)
    net = tower(source)
    context, run = await asleep(net, mode)
    assert context.inbox is not None
    context.inbox.put_nowait(Extend("Bells", [1]))
    firing = await ringing(net)
    source.move_on(PACE * SECOND)
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(run, 5)
    assert raised.value is failed_with(firing)
    assert tokens(net, "Bells") == [] and tokens(net, "Tolled") == [] and context.inbox.qsize() == 1
    assert context.n_launched == 1, "the program's Ring alone"


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_failure_as_the_run_is_stopped_ends_it_with_that_failure(mode):
    source = ManualTime(NINE)
    net = tower(source)
    stop = asyncio.Event()
    _context, run = await asleep(net, mode, stop)
    firing = await ringing(net)
    stop.set()
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(run, 5)
    assert raised.value is failed_with(firing)


# --- a cancel ends nothing ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_the_programs_cancel_of_a_firing_of_the_runs_in_flight_ends_nothing_and_counts_failed(mode):
    """``Toll``, launched by the run, is cancelled by the program
    (``cancel_in_flight``): the run goes on, launches ``Toll`` again on the bell put
    back, and quiesces, the cancelled firing counted failed."""
    source, gate = ManualTime(NINE), Gate()
    net = tower(source, bells=(1,), toll=gate.function)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await asyncio.wait_for(gate.started.wait(), 5)
    [cancelled] = await NetOperations.cancel_in_flight(net)
    assert cancelled.outcome is not None and cancelled.outcome.kind == "cancelled"
    gate.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert summary.quiesced and summary.counts == Counts(reserved=2, launched=2, landed=1, failed=1)
    assert tokens(net, "Tolled") == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_the_programs_cancel_of_a_reservation_ends_nothing_and_counts_failed(mode):
    """The run reserves ``Bless``; the program cancels it. The run goes on and reserves
    it again on the candle put back."""
    source = ManualTime(NINE)
    net = tower(source, candles=(1,))
    stop = asyncio.Event()
    context = RunContext(net=net, mode=mode, stop=stop)
    run = asyncio.ensure_future(Runner.run_indefinitely(context))
    await turns()
    assert context._n_reserved == 1
    cancelled = await NetOperations.cancel(net, "Bless")
    assert cancelled.outcome is not None and cancelled.outcome.kind == "cancelled"
    await turns()
    assert not run.done() and context._n_reserved == 2, "it went on and reserved again"
    stop.set()
    await asyncio.wait_for(run, 5)
    assert (context._n_reserved, context.n_launched, context._n_landed, context._n_failed) == (2, 0, 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["command", "control"])
@pytest.mark.parametrize("mode", MODES)
async def test_a_cancel_given_as_input_or_by_a_control_ends_nothing_and_counts_failed(mode, how):
    source = ManualTime(NINE)
    net = tower(source, candles=(1,))
    stop = asyncio.Event()
    context = RunContext(net=net, mode=mode, stop=stop, inbox=asyncio.Queue())
    run = asyncio.ensure_future(Runner.run_indefinitely(context))
    await turns()
    if how == "command":
        assert context.inbox is not None
        context.inbox.put_nowait(Cancel("Bless"))
    else:
        apply_control(context, ControlSpec.cancel("Bless", "Call off"), None)
    await turns()
    assert not run.done() and context._n_reserved == 2
    stop.set()
    await asyncio.wait_for(run, 5)
    assert (context._n_reserved, context._n_failed) == (2, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_an_arc_that_cancels_what_is_reserved_ends_nothing_and_counts_failed(mode):
    """``Scrap`` takes the ship from the yard and cancels its reserved ``Inspect``: the
    run goes on and quiesces, the cancelled firing counted failed."""
    source = ManualTime(NINE)
    first = ship(ring, waits_for_launch=True)
    net = harbour(source, first, extra=(
        Place("Scrapped", int),
        Transition("Scrap", lambda ship: 1, inline=True, inputs=[Arcs.take("ship", "Yard", cancels_reserved=True)],
                   outputs=[Arcs.output("n", "Scrapped")]),
    ))
    reserved = await NetOperations.fire(first, "Inspect")
    assert reserved is not None and reserved.reserved
    summary = await asyncio.wait_for(Runner.run(RunContext(net=net, mode=mode)), 5)
    assert reserved.outcome is not None and reserved.outcome.kind == "cancelled"
    assert summary.quiesced and summary.counts == Counts(reserved=1, launched=1, landed=1, failed=1)


# --- what a run counts ------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_a_run_counts_what_the_program_does_in_its_tree_while_it_goes(mode):
    """``Toll``, the run's own, is in flight; the program fires ``Ring``, which lands
    within its fire. The run counts both: its summary agrees with what moved on the
    net's transitions."""
    source, gate = ManualTime(NINE), Gate()
    net = tower(source, ring, bells=(1,), toll=gate.function)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))
    await asyncio.wait_for(gate.started.wait(), 5)
    firing = await ringing(net)
    assert firing.outcome is not None and firing.outcome.landed
    gate.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert summary.counts == Counts(reserved=2, launched=2, landed=2)
    assert summary.transition_counts == {
        "Toll": Counts(reserved=1, launched=1, landed=1), "Ring": Counts(reserved=1, launched=1, landed=1),
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES)
async def test_the_programs_launch_while_a_run_goes_counts_against_its_limit(mode):
    """A limit of two launches: the run's ``Toll`` and the program's ``Ring``. ``Ring``
    is left switched on with a rope to spare, and the run launches it no more."""
    source, gate = ManualTime(NINE), Gate()
    net = tower(source, ring, ropes=(1, 2), bells=(1,), toll=gate.function)
    run = asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode), stop_after_n_firings=2))
    await asyncio.wait_for(gate.started.wait(), 5)
    NetOperations.switch_on(net, "Ring")
    assert await NetOperations.fire(net, "Ring") is not None
    gate.open.set()
    summary = await asyncio.wait_for(run, 5)
    assert (summary.quiesced, summary.counts.launched) == (False, 2)
    assert tokens(net, "Ropes") == [2] and tokens(net, "Rung") == [1]


# --- a cancel no one asked for ends the run -----------------------------------------------------------


async def gives_up(x: int) -> int:
    raise asyncio.CancelledError("the transition function gave up")


def halts(x: int) -> int:
    raise SystemExit("the transition function halted")


def belltower(function: Any) -> Net:
    """``Toll`` takes the one bell; its transition function, never inline, is ``function``."""
    return NetOperations.build([
        Place("Bells", int, [1]), Place("Tolled", int),
        Transition("Toll", function, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Tolled")]),
    ], template="Belltower")


def kinds_failed(net: Net) -> list[str]:
    """The kind of each ``Failed`` told on ``net`` from now on."""
    told: list[str] = []
    NetOperations.observe(net, lambda event, _path, _net: told.append(event.kind) if isinstance(event, Failed) else None)
    return told


@pytest.mark.asyncio
@pytest.mark.parametrize("function", [gives_up, halts], ids=["a transition function that ends as cancelled", "a transition function that raises SystemExit"])
@pytest.mark.parametrize("mode", MODES)
async def test_a_firing_cancelled_at_no_ones_asking_ends_the_run(mode, function):
    """Told as cancelled, but no one asked for it: an unexpected failure."""
    net = belltower(function)
    told = kinds_failed(net)
    context = RunContext(net=net, mode=mode)
    with pytest.raises(TransitionFailedError) as raised:
        await asyncio.wait_for(Runner.run(context), 5)
    assert raised.value.transition_name == "Toll" and told == ["cancelled"]
    assert isinstance(raised.value.__cause__, asyncio.CancelledError if function is gives_up else SystemExit)
    assert tokens(net, "Bells") == [1] and context._n_failed == 1


@pytest.mark.parametrize("mode", MODES)
def test_a_firing_whose_event_loop_closed_under_it_ends_the_run(mode):
    """The program fires ``Toll`` on one event loop, which closes with its transition
    function still running; a run on another loop lands it, cancelled, and ends with
    it."""
    gate = Gate()
    net = belltower(gate.function)
    told = kinds_failed(net)
    first = asyncio.new_event_loop()
    try:
        firing = first.run_until_complete(NetOperations.fire(net, "Toll"))
    finally:
        first.close()
    assert firing is not None and firing.outcome is None
    context = RunContext(net=net, mode=mode)
    with pytest.raises(TransitionFailedError) as raised:
        asyncio.run(asyncio.wait_for(Runner.run(context), 5))
    assert told == ["cancelled"] and context.n_launched == 0, "the run ended on it and launched nothing"
    assert raised.value is failed_with(firing, "cancelled") and "closed" in str(raised.value.__cause__)


# --- the protocol runner -----------------------------------------------------------------------------


def belfry(gate: asyncio.Event):
    """The bell tower as the runner serves it: ``Toll``, async and gated, is the run's
    own firing; ``Ring``, inline, fails; ``Bless`` waits for its launch and fails."""

    async def toll(x: int) -> int:
        await gate.wait()
        return x

    @petri_net(name="belfry", controls={"pull": ControlSpec.fire("Ring", "Pull")})
    def factory() -> Net:
        return NetOperations.build([
            Place("Bells", int, [1]), Place("Tolled", int),
            Place("Ropes", int), Place("Rung", int),
            Place("Candles", int), Place("Blessed", int),
            Transition("Toll", toll, inputs=[Arcs.take("x", "Bells")], outputs=[Arcs.output("y", "Tolled")]),
            Transition("Ring", snap, inline=True, inputs=[Arcs.take("x", "Ropes")], outputs=[Arcs.output("y", "Rung")]),
            Transition("Bless", snap, inline=True, waits_for_launch=True, inputs=[Arcs.take("x", "Candles")],
                       outputs=[Arcs.output("y", "Blessed")]),
        ], exposed=True)

    return factory


async def running(gate: asyncio.Event) -> Harness:
    """The belfry loaded and started: its run's ``Toll`` in flight, the wake held."""
    h = Harness(belfry(gate))
    await h.loaded("belfry")
    lines = await h.send("start", land=False)
    assert "launched" in methods(lines) and h.owner.running
    return h


@pytest.mark.asyncio
@pytest.mark.parametrize("request_", ["fire", "step", "launch", "press"])
async def test_a_hosts_request_whose_firing_fails_while_the_net_runs_stops_it(request_):
    gate = asyncio.Event()
    h = await running(gate)
    if request_ == "launch":
        await h.send("inject", {"place": "Candles", "token": 1})
        assert methods(await h.send("fire", {"transition": "Bless"}))[0] == "reserved"
        lines = await h.send("launch", {"transition": "Bless"})
    else:
        await h.send("inject", {"place": "Ropes", "token": 1})
        asked = {"fire": ("fire", {"transition": "Ring"}), "step": ("step", None),
                 "press": ("press", {"control": "pull"})}[request_]
        lines = await h.send(*asked)
    said = methods(lines)
    assert said[-2:] == ["result", "execution_stopped"] and "failed" in said, said
    stopped = lines[-1]["params"]
    assert (stopped["reason"], stopped["error_type"], stopped["running"]) == ("transition_failed", "ValueError", False)
    assert "snapped" in stopped["message"] and not h.owner.running
    gate.set()
    lines = await h.land()
    assert "landed" in methods(lines) and "launched" not in methods(lines), "Toll lands; nothing more launches"


def hesitant(function_gives: str):
    """``Toll`` takes the one bell. Its transition function, the first time, ends as
    cancelled by itself (``"cancelled"``, async) or raises ``SystemExit`` (on a
    thread), and lands after that."""
    tries: list[int] = []

    async def wavers(x: int) -> int:
        tries.append(x)
        if len(tries) == 1:
            raise asyncio.CancelledError("the transition function gave up")
        return x

    def stalls(x: int) -> int:
        tries.append(x)
        if len(tries) == 1:
            raise SystemExit("the transition function halted")
        return x

    @petri_net(name="hesitant")
    def factory() -> Net:
        return belltower(wavers if function_gives == "cancelled" else stalls)

    return factory


@pytest.mark.asyncio
@pytest.mark.parametrize("function_gives", ["cancelled", "SystemExit"])
async def test_a_runs_firing_cancelled_at_no_ones_asking_stops_the_net(function_gives):
    h = Harness(hesitant(function_gives))
    await h.loaded("hesitant")
    lines = await h.send("start")
    said = methods(lines)
    assert "landed" not in said and said[-1] == "execution_stopped", said
    [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
    assert failed["kind"] == "cancelled"
    stopped = lines[-1]["params"]
    expected = "CancelledError" if function_gives == "cancelled" else "SystemExit"
    assert (stopped["reason"], stopped["error_type"]) == ("transition_failed", expected) and not h.owner.running


@pytest.mark.asyncio
async def test_a_hosts_cancel_while_the_net_runs_stops_nothing():
    gate = asyncio.Event()
    h = await running(gate)
    await h.send("inject", {"place": "Candles", "token": 1})
    await h.send("fire", {"transition": "Bless"})
    lines = await h.send("cancel", {"transition": "Bless"})
    assert "failed" in methods(lines) and "execution_stopped" not in methods(lines)
    assert h.owner.running
    gate.set()
    lines = await h.land()
    stopped = [
        (line["params"]["reason"], line["params"]["waiting"]["kind"]) for line in lines
        if line.get("method") == "execution_stopped"
    ]
    assert stopped == [("waiting", "launch")], "it went on: Toll landed, Bless was reserved again, and it came to rest"


@pytest.mark.asyncio
async def test_a_failure_before_the_net_was_started_stops_nothing():
    gate = asyncio.Event()
    h = Harness(belfry(gate))
    await h.loaded("belfry")
    await h.send("inject", {"place": "Ropes", "token": 1})
    assert "failed" in methods(await h.send("fire", {"transition": "Ring", "wait": True}))
    await h.send("start", land=False)
    assert h.owner.running
    lines = await h.send("get_state")
    assert lines[-1]["result"]["running"] is True
    gate.set()
    await h.land()
