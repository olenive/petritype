"""A net waits for the clock when something timed is enabled and not yet due, nothing
is firable and nothing is in flight. ``next_due`` tells the earliest instant anything
is due in its tree. On a clock that stands still such a net is at rest: a run that
ends returns, saying it waits for the clock, and a run that goes on is idle, with no
timer, thread or poll. On a clock that moves it is not at rest: a run sleeps until
the next due instant and goes on. A run may be given ``until``. ``advance`` counts
timed transitions among what is due. No test here sleeps: the clock stands still and
is advanced, or reads a source moved by hand."""

import asyncio
import datetime
from typing import Optional

import pytest

from petritype import (
    Arcs, Clock, DueFirstError, ExecutionMode, Extend, ExternalState, FreeTokenWaiting, Guards, LaunchWaiting,
    ManualTime, Net, NetOperations, Place, RunContext, Runner, Timings, Transition, TransitionStatuses, Waiting,
    petri_net,
)
from petritype import runtime
from petritype.runner.owner import Owner
from tests.test_runner_owner import Harness

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]
# What a net that waits for the clock begins with, as the Rust library says it; what is first
# due, and when, follows (``due``), the instant the one ``next_due`` gives here.
CLOCK = "waits for the clock"


def due(what: str) -> str:
    """What a net that waits for the clock says, ``what`` first due."""
    return f"{CLOCK}: {what}"


def words(waiting: Optional[Waiting]) -> Optional[str]:
    """What a net waits for, in words (``Waiting.words``), or ``None``."""
    return None if waiting is None else waiting.words


BUSY_WHY = (
    "every arc passes over a token whose net, at any depth, has a firing in flight, so that the firing lands in a "
    "net no firing of the net around it has. Fire it again once that firing has landed"
)


def same(x: int) -> int:
    return x


def at(seconds: float) -> datetime.datetime:
    return NINE + datetime.timedelta(seconds=seconds)


def pinging(clock: Clock, every: datetime.timedelta = 10 * SECOND, **build) -> Net:
    """``Ping``, every ``every``, takes its one token and puts it back, inline."""
    return NetOperations.build([
        Place("P", int, [1]),
        Transition("Ping", same, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "P")], inline=True,
                   timing=Timings.every(every)),
    ], clock=clock, **build)


async def turns(n: int = 50) -> None:
    """``n`` turns of the event loop: what a run does in them needs no timer."""
    for _ in range(n):
        await asyncio.sleep(0)


# --- E1 and E2: waiting for the clock, and when anything is next due ---------------------------------


def test_a_net_with_a_timed_transition_enabled_and_not_yet_due_waits_for_the_clock():
    net = pinging(Clock.simulated(NINE))
    assert words(NetOperations.waiting(net)) == due("transition 'Ping' is due to fire at 2026-12-12T09:00:10.000Z")
    assert NetOperations.next_due(net) == at(10)
    NetOperations.advance(net)
    assert words(NetOperations.waiting(net)) is None, "due: firable, not waiting"


def test_next_due_tells_the_earliest_instant_in_the_whole_tree_and_none_when_nothing_is_due():
    inner = pinging(Clock.real(), every=4 * SECOND)
    outer = NetOperations.build([
        Place("Dock", Net, [inner], nested=True, stepping="passive"), Place("Q", int, [1]), Place("R", int),
        Transition("Slow", same, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "R")],
                   timing=Timings.after(9 * SECOND)),
    ], clock=Clock.simulated(NINE))
    assert NetOperations.next_due(outer) == at(4), "a net in a passive place counts"
    assert NetOperations.next_due(NetOperations.build([Place("P", int)], clock=Clock.simulated(NINE))) is None


def test_next_due_counts_a_recheck_and_may_be_before_the_reading():
    sky = []

    def clear(x: int) -> bool:
        return bool(sky)

    source = ManualTime(NINE)
    net = NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int),
        Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")],
                   reads_external_state=ExternalState(what="the sky", recheck_every=30 * SECOND)),
    ], clock=Clock.real(source))
    TransitionStatuses.of(net, "Look")  # asked: kept until 09:00:30
    assert NetOperations.next_due(net) == at(30)
    late = pinging(Clock.real(source))
    source.move_on(25 * SECOND)
    assert NetOperations.next_due(late) == at(10), "late: before the reading"


def test_a_net_waits_for_the_clock_for_what_is_due_in_a_net_its_step_enters():
    inner = pinging(Clock.real())
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True)], clock=Clock.simulated(NINE))
    assert words(NetOperations.waiting(outer)) == due(
        "transition 'Ping' is due to fire at 2026-12-12T09:00:10.000Z (in the net of token 1 of place 'Dock')"
    )
    assert NetOperations.next_due(outer) == at(10)


# --- E3: on a clock that stands still, at rest ---------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_ends_returns_saying_the_net_waits_for_the_clock_and_the_next_due_instant_can_be_read(mode):
    net = pinging(Clock.simulated(NINE))
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode)))
    assert (summary.quiesced, words(summary.waiting)) == (
        False, due("transition 'Ping' is due to fire at 2026-12-12T09:00:10.000Z"),
    )
    assert NetOperations.next_due(net) == at(10) and NetOperations.now(net) == NINE


@pytest.mark.parametrize("mode", MODES)
def test_where_a_firing_waits_for_its_launch_too_the_launch_is_told(mode):
    net = NetOperations.build([
        Place("P", int, [1]), Place("Out", int), Place("Q", int, [1]),
        Transition("Ping", same, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "P")], inline=True,
                   timing=Timings.every(10 * SECOND)),
        Transition("Hold", same, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "Out")], waits_for_launch=True),
    ], clock=Clock.simulated(NINE))
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode)))
    assert words(summary.waiting) == "firing 1 of transition 'Hold' waits for a launch"


def keep_net(x: Net) -> Net:
    return x


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("off, told", [
    ((), "firing 1 of transition 'Hold' waits for a launch"),
    (("Hold",), "waits for the clock: transition 'Ping' is due to fire at 2026-12-12T09:00:10.000Z"),
    (("Hold", "Ping", "Take"), None),
], ids=["a launch", "the clock", "nothing left"])
def test_of_the_reasons_a_run_ends_without_quiescing_the_first_that_holds_is_told(mode, off, told):
    """Waits for a launch, then waits for the clock. ``Post`` runs: its ``Work`` is in
    flight while ``Grab``, in the net around, comes to wait for the token that carries
    ``Post`` and holds it still; ``Take`` would take the token that carries ``clerk``,
    whose ``File`` the program keeps in flight; ``Ping`` is not yet due; ``Hold``'s
    firing waits for its launch. Each reason in turn is switched off to let the next be
    told. Neither tokens in use nor the hold ends the run while those firings are in
    flight: it waits for both and lands them (since 2026-12-14, when each was a reason
    told in turn)."""
    release, done = asyncio.Event(), asyncio.Event()

    async def file(letter: str) -> str:
        await release.wait()
        return letter

    async def work(x: int) -> int:
        await done.wait()
        return x

    clerk = NetOperations.build([
        Place("Inbox", str, ["x"], port=True), Place("Ledger", str),
        Transition("File", file, inputs=[Arcs.take("letter", "Inbox")], outputs=[Arcs.output("ledger", "Ledger")]),
    ], exposed=True)
    post = NetOperations.build([
        Place("Clerks", Net, [clerk], nested=True, stepping="passive"), Place("Taken", Net, nested=True),
        Place("P", int, [1]), Place("W", int, [1]), Place("Q", int, [1]), Place("Out", int),
        Transition("Work", work, inputs=[Arcs.take("x", "W")], outputs=[Arcs.output("y", "Out")]),
        Transition("Hold", same, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "Out")], waits_for_launch=True),
        Transition("Ping", same, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "P")], inline=True,
                   timing=Timings.every(10 * SECOND)),
        Transition("Take", keep_net, inputs=[Arcs.take("x", "Clerks")], outputs=[Arcs.output("y", "Taken")]),
    ], exposed=True)
    outer = NetOperations.build([
        Place("Posts", Net, [post], nested=True, stepping="passive"), Place("Grabbed", Net, nested=True),
        Transition("Grab", keep_net, inputs=[Arcs.take("x", "Posts")], outputs=[Arcs.output("y", "Grabbed")]),
    ], exposed=True, clock=Clock.simulated(NINE))
    for name in off:
        NetOperations.switch_off(post, name)

    async def go() -> tuple[bool, Optional[str]]:
        if "Hold" not in off:
            assert (await NetOperations.fire(post, "Hold")).reserved  # type: ignore[union-attr]
        filing = await NetOperations.fire(clerk, "File")
        run = asyncio.ensure_future(Runner.run(RunContext(post, mode=mode)))
        await turns()
        assert await NetOperations.fire(outer) is None, "Grab waits for the token that carries Post, and holds it"
        done.set()
        await turns()
        assert not run.done(), "held still, File in flight in a net inside: the run waits for File"
        found = NetOperations.waiting(post)
        if "Take" not in off and "Hold" in off:
            assert isinstance(found, FreeTokenWaiting) and found.words == (
                f"transition 'Take' waits for a free token: a firing of transition 'File' is in flight in net "
                f"'#{clerk.net_id}', which a token it would take at place 'Clerks' carries, until it lands, and "
                f"{BUSY_WHY}"
            )
        elif "Hold" not in off:
            assert isinstance(found, LaunchWaiting) and found.transition == "Hold", "a reservation is told first"
        release.set()
        summary = await asyncio.wait_for(run, 5)
        assert filing is not None and filing.outcome is not None and filing.outcome.landed, "the run landed it"
        return summary.quiesced, words(summary.waiting)

    quiesced, waiting = asyncio.run(go())
    assert (quiesced, waiting) == (told is None, told)
    if waiting is not None and waiting.startswith(CLOCK):
        assert NetOperations.next_due(post) == at(10), "Ping's due instant"


@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_goes_on_is_idle_until_the_clock_is_advanced(mode):
    net = pinging(Clock.simulated(NINE))
    stop = asyncio.Event()

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net, mode=mode, stop=stop)))
        await turns()
        assert TransitionStatuses.of(net, "Ping").due == at(10) and not run.done(), "idle: nothing fired, nothing ended"
        NetOperations.advance(net)
        await turns()
        assert TransitionStatuses.of(net, "Ping").due == at(20), "woken by the advance, it fired"
        stop.set()
        await run

    asyncio.run(go())


# --- E4: on a clock that moves, a run sleeps until the next due instant --------------------------


@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_ends_sleeps_until_the_next_due_instant_and_goes_on(mode):
    source = ManualTime(NINE)
    net = pinging(Clock.simulated(NINE, rate=1, source=source))

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), stop_after_n_firings=2))
        await turns()
        assert not run.done() and TransitionStatuses.of(net, "Ping").due == at(10), (
            "it waits for the clock: not at rest"
        )
        source.move_on(6 * SECOND)
        await turns()
        assert not run.done() and TransitionStatuses.of(net, "Ping").due == at(10)
        source.move_on(4 * SECOND)
        await turns()
        assert TransitionStatuses.of(net, "Ping").due == at(20), "woken at the instant, it fired"
        source.move_on(10 * SECOND)
        summary = await run
        assert summary.counts.launched == 2

    asyncio.run(go())


def looking(sky: list, clock: Clock, asked: Optional[list] = None) -> Net:
    """``Look`` takes ``Sky``'s token once the sky is clear, an answer from outside the
    net, rechecked every 5 seconds, noting each ask in ``asked`` when given; ``Slow``,
    timed after 20 seconds, takes ``Q``'s."""
    def clear(x: int) -> bool:
        if asked is not None:
            asked.append(x)
        return bool(sky)

    return NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int), Place("Q", int, [1]), Place("R", int),
        Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")], inline=True,
                   reads_external_state=ExternalState(what="the sky", recheck_every=5 * SECOND)),
        Transition("Slow", same, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "R")], inline=True,
                   timing=Timings.after(20 * SECOND)),
    ], clock=clock)


@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_ends_asleep_for_a_timed_transition_wakes_for_a_recheck_that_falls_sooner(mode):
    sky: list[str] = []
    source = ManualTime(NINE)
    net = looking(sky, Clock.simulated(NINE, rate=1, source=source))

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        await turns()
        assert not run.done() and net.place_named("Seen").tokens == [], "asleep for Slow, due at 09:00:20"
        sky.append("clear")  # outside the net: no event tells it
        source.move_on(5 * SECOND)
        await turns()
        assert net.place_named("Seen").tokens == [1] and not run.done(), "woken at the recheck, it went on and fired"
        source.move_on(15 * SECOND)
        summary = await run
        assert summary.quiesced and summary.counts.launched == 2 and net.place_named("R").tokens == [1]

    asyncio.run(go())


@pytest.mark.parametrize("ends", [True, False], ids=["a run that ends", "a run that goes on"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_about_to_sleep_asks_no_external_state_again_so_it_sleeps_on_its_rounds_answer(mode, ends, monkeypatch):
    """The sky clears as the run begins to work out its sleep. Nothing asks ``Look``
    again before it sleeps, so the last answer is its round's, which let nothing
    launch: it sleeps, and launches at the recheck."""
    sky: list[str] = []
    asked: list[int] = []
    source = ManualTime(NINE)
    net = looking(sky, Clock.simulated(NINE, rate=1, source=source), asked)
    name = "_at_rest" if ends else "_wait_for_a_change"
    rest = getattr(runtime, name)
    at_rest: list[int] = []

    async def resting(*arguments, **keywords):
        sky.append("clear")
        at_rest.append(len(asked))
        return await rest(*arguments, **keywords)

    monkeypatch.setattr(runtime, name, resting)
    ctx = RunContext(net, mode=mode, stop=None if ends else asyncio.Event())

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(ctx) if ends else Runner.run_indefinitely(ctx))
        await turns()
        assert not run.done() and net.place_named("Seen").tokens == [], "asleep, for the recheck at 09:00:05"
        assert len(asked) == at_rest[0] > 0, "nothing asked Look again as the run worked out its sleep"
        source.move_on(5 * SECOND)
        await turns()
        assert net.place_named("Seen").tokens == [1], "asked again at its recheck, it launched"
        source.move_on(15 * SECOND)
        await turns()
        assert net.place_named("R").tokens == [1]
        if ctx.stop is not None:
            ctx.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


def sky_watch(sky: list, clock: Clock, asked: Optional[list] = None) -> Net:
    """``Look`` takes ``Sky``'s token once the sky is clear, asked again at every choice
    and reading, and rechecked every 30 seconds, noting each ask in ``asked`` when
    given."""
    def clear(x: int) -> bool:
        if asked is not None:
            asked.append(x)
        return bool(sky)

    return NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int),
        Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")], inline=True,
                   reads_external_state=ExternalState(what="the sky", recheck_every=30 * SECOND)),
    ], clock=clock)


@pytest.mark.parametrize("rate", [0, 1], ids=["a clock that stands still", "a clock that moves"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_about_to_end_asks_no_external_state_again_so_it_ends_on_its_rounds_answer(mode, rate, monkeypatch):
    """The sky clears as the run begins to work out why it ends. Nothing asks ``Look``
    again before it ends, so the last answer is its round's, which let nothing
    launch: it ends, and the next run, a new piece of work, asks again and launches
    (until 2026-12-21 the run asked again as it ended, and went on at once to launch)."""
    sky: list[str] = []
    asked: list[int] = []
    net = sky_watch(sky, Clock.simulated(NINE, rate=rate, source=ManualTime(NINE)), asked)
    rest = runtime._at_rest
    at_rest: list[int] = []

    async def resting(*arguments, **keywords):
        sky.append("clear")
        at_rest.append(len(asked))
        return await rest(*arguments, **keywords)

    monkeypatch.setattr(runtime, "_at_rest", resting)
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode)))
    assert (summary.quiesced, summary.waiting, summary.counts.launched) == (True, None, 0)
    assert asked == [1] and at_rest == [1], "asked once, in the round, and not again as the run worked out its end"
    assert net.place_named("Seen").tokens == [] and NetOperations.now(net) == NINE
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode)))
    assert net.place_named("Seen").tokens == [1] and summary.counts.launched == 1, "asked again by the next run"


def changing_as_it_ends(monkeypatch, *outside: list[str]) -> None:
    """The sky clears, and the door opens, each a list given in ``outside``, as the run
    begins to work out why it ends (``runtime._at_rest``)."""
    rest = runtime._at_rest

    async def changing(*arguments, **keywords):
        for each in outside:
            each.append("now")
        return await rest(*arguments, **keywords)

    monkeypatch.setattr(runtime, "_at_rest", changing)


@pytest.mark.parametrize("stepping", ["inner_first", "take_turns", "outer_first"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_about_to_end_asks_no_external_state_again_in_a_net_inside_its_round_entered(
    mode, stepping, monkeypatch,
):
    """``Look`` is in a net inside, which the run's round enters by its stepping rule.
    The sky clears as the run works out why it ends: it ends on its round's answer,
    launching nothing, and ``Look`` is asked once (until 2026-12-21 it was asked again
    as the run ended, and the run went on at once to launch it)."""
    asked: list[int] = []
    sky: list[str] = []
    inner = NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int),
        Transition("Look", same, guard=Guards.function(lambda x: asked.append(x) is None and bool(sky), name="clear"),
                   inputs=[Arcs.take("x", "Sky")], outputs=[Arcs.output("y", "Seen")], inline=True,
                   reads_external_state=ExternalState(what="the sky")),
    ])
    outer = NetOperations.build([Place("Units", Net, [inner], nested=True, stepping=stepping)],
                                clock=Clock.simulated(NINE))
    changing_as_it_ends(monkeypatch, sky)
    summary = asyncio.run(Runner.run(RunContext(outer, mode=mode)))
    assert (summary.quiesced, summary.waiting, summary.counts.launched) == (True, None, 0)
    assert asked == [1] and inner.place_named("Seen").tokens == []


@pytest.mark.parametrize("mode", MODES)
def test_a_run_about_to_end_asks_no_guard_again_so_it_reserves_nothing_its_round_refused(mode, monkeypatch):
    """As the run works out why it ends the sky clears, so that ``Look`` could launch,
    and the door opens, so that ``Hold``, which reads the door and waits for its launch,
    could be reserved. The run ends on its round's answers: it reserves and launches
    nothing, waits for nothing, and asks each guard once (until 2026-12-21 it asked
    both again as it ended, and went on at once to launch ``Look`` and reserve
    ``Hold``)."""
    sky: list[str] = []
    door: list[str] = []
    asked: list[str] = []
    outer = NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int), Place("Door", int, [1]), Place("Out", int),
        Transition("Look", same, guard=Guards.function(lambda x: asked.append("sky") is None and bool(sky), name="clear"),
                   inputs=[Arcs.take("x", "Sky")], outputs=[Arcs.output("y", "Seen")],
                   reads_external_state=ExternalState(what="the sky")),
        Transition("Hold", same, guard=Guards.function(lambda x: asked.append("door") is None and bool(door), name="open"),
                   inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=True, reads_external_state=ExternalState(what="the door")),
    ], clock=Clock.simulated(NINE))
    changing_as_it_ends(monkeypatch, sky, door)
    summary = asyncio.run(Runner.run(RunContext(outer, mode=mode)))
    assert (summary.counts.reserved, summary.counts.launched) == (0, 0)
    assert (summary.quiesced, summary.waiting) == (True, None)
    assert asked == ["sky", "door"], "each asked once, in the round"


def test_the_runners_run_about_to_stop_asks_no_external_state_again_in_a_net_inside_its_turn_entered(monkeypatch):
    """The runner's run stops on its turn's answers as the library's run ends on its
    round's: ``Look``, in a net inside that the turn entered, is asked once, though the
    sky clears as the run works out why it stops (until 2026-12-21 the runner asked the
    nets inside again there)."""
    asked: list[int] = []
    sky: list[str] = []

    @petri_net(name="units")
    def units() -> Net:
        inner = NetOperations.build([
            Place("Sky", int, [1]), Place("Seen", int),
            Transition("Look", same, guard=Guards.function(lambda x: asked.append(x) is None and bool(sky),
                                                           name="clear"),
                       inputs=[Arcs.take("x", "Sky")], outputs=[Arcs.output("y", "Seen")], inline=True,
                       reads_external_state=ExternalState(what="the sky")),
        ])
        return NetOperations.build([Place("Units", Net, [inner], nested=True)], clock=Clock.simulated(NINE),
                                   exposed=True)

    rest = Owner._at_rest

    def changing(owner, *arguments, **keywords):
        sky.append("clear")
        return rest(owner, *arguments, **keywords)

    async def go() -> list:
        runner = Harness(units)
        await runner.loaded("units")
        asked.clear()
        monkeypatch.setattr(Owner, "_at_rest", changing)
        return await runner.send("start")

    lines = asyncio.run(go())
    assert [line["params"]["reason"] for line in lines if line.get("method") == "execution_stopped"] == [
        "no_enabled_transitions",
    ]
    assert asked == [1], "asked once, in the turn"


# --- E5: until -------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_until_on_a_clock_that_stands_still_advances_to_each_due_instant_then_to_until(mode):
    net = pinging(Clock.simulated(NINE), record_events=True)
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode), until=at(35)))
    assert summary.counts.launched == 3
    assert [event.launched_at for event in net.drain_events() if type(event).__name__ == "Launched"] == [
        at(10), at(20), at(30),
    ]
    assert NetOperations.now(net) == at(35)
    assert words(summary.waiting) == due("transition 'Ping' is due to fire at 2026-12-12T09:00:40.000Z")
    assert NetOperations.next_due(net) == at(40)


def test_until_on_a_quiet_net_advances_the_clock_to_until():
    net = NetOperations.build([Place("P", int)], clock=Clock.simulated(NINE))
    summary = asyncio.run(Runner.run(RunContext(net), until=at(60)))
    assert summary.quiesced and NetOperations.now(net) == at(60)


def test_a_run_that_ends_for_another_reason_leaves_the_clock_where_it_got_to():
    net = pinging(Clock.simulated(NINE))
    summary = asyncio.run(Runner.run(RunContext(net), stop_after_n_firings=2, until=at(60)))
    assert summary.counts.launched == 2 and NetOperations.now(net) == at(20)


@pytest.mark.parametrize("mode", MODES)
def test_until_on_a_clock_that_moves_ends_the_run_once_the_clock_reads_it(mode):
    source = ManualTime(NINE)
    net = pinging(Clock.simulated(NINE, rate=1, source=source))

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), until=at(25)))
        await turns()
        source.move_on(10 * SECOND)
        await turns()
        source.move_on(10 * SECOND)
        await turns()
        assert not run.done()
        source.move_on(5 * SECOND)
        summary = await run
        assert summary.counts.launched == 2 and NetOperations.now(net) == at(25)

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_until_on_a_clock_that_moves_does_not_end_the_run_before_it_for_want_of_anything_to_do(mode):
    """Quiet at once, the run sleeps until ``until``: input that comes meanwhile is
    taken and fires."""
    source = ManualTime(NINE)
    net = NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int),
        Transition("Move", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=True),
    ], clock=Clock.simulated(NINE, rate=1, source=source))
    inbox: asyncio.Queue = asyncio.Queue()

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode, inbox=inbox), until=at(25)))
        await turns()
        assert not run.done() and net.place_named("Out").tokens == [1], "quiet, and not ended"
        source.move_on(10 * SECOND)
        inbox.put_nowait(Extend("In", [2]))
        await turns()
        assert not run.done() and net.place_named("Out").tokens == [1, 2], "the input came and fired"
        source.move_on(15 * SECOND)
        summary = await run
        assert (summary.quiesced, summary.waiting, summary.counts.launched) == (True, None, 2)
        assert NetOperations.now(net) == at(25)

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_until_on_a_clock_that_moves_wakes_the_run_for_a_recheck_before_it(mode):
    sky: list[str] = []

    def clear(x: int) -> bool:
        return bool(sky)

    source = ManualTime(NINE)
    net = NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int),
        Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")], inline=True,
                   reads_external_state=ExternalState(what="the sky", recheck_every=10 * SECOND)),
    ], clock=Clock.simulated(NINE, rate=1, source=source))

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), until=at(30)))
        await turns()
        sky.append("clear")  # outside the net: no event tells it
        source.move_on(5 * SECOND)
        await turns()
        assert net.place_named("Seen").tokens == [], "asked again only once the answer stops holding"
        source.move_on(5 * SECOND)
        await turns()
        assert not run.done() and net.place_named("Seen").tokens == [1], "woken at the recheck, it fired"
        source.move_on(20 * SECOND)
        summary = await run
        assert summary.quiesced and summary.counts.launched == 1 and NetOperations.now(net) == at(30)

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_until_on_a_clock_that_moves_ends_a_busy_run_after_one_round_at_it_as_a_limit_does(mode):
    """Each firing moves the clock on ten seconds, so there is always something to fire:
    the round that begins once the clock reads ``until``, at 30 seconds, is the run's
    last, and it ends as a limit ends it (until 2026-12-20 the run launched nothing once
    the clock read ``until``, three launches)."""
    source = ManualTime(NINE)

    def tick(x: int) -> int:
        source.move_on(10 * SECOND)
        return x

    net = NetOperations.build([
        Place("P", int, [1]),
        Transition("Tick", tick, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "P")], inline=True),
    ], clock=Clock.simulated(NINE, rate=1, source=source))
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode), stop_after_n_firings=10, until=at(25)))
    assert (summary.counts.launched, summary.quiesced, summary.waiting) == (4, False, None)
    assert NetOperations.now(net) == at(40)


@pytest.mark.parametrize("mode", MODES)
def test_until_on_a_clock_that_moves_ends_on_its_last_rounds_answers(mode, monkeypatch):
    """The sky clears as the run lands what is in flight after its last round, the one
    that began at ``until``. Nothing asks ``Look`` again before the run ends, so it ends
    at rest on that round's answer, ``Look`` asked once in each round (until 2026-12-21
    the run asked again there, and ended as a limit ends it)."""
    sky: list[str] = []
    asked: list[int] = []
    source = ManualTime(NINE)
    net = sky_watch(sky, Clock.simulated(NINE, rate=1, source=source), asked)
    land_all = runtime._land_all

    async def clearing(*arguments, **keywords):
        sky.append("clear")
        return await land_all(*arguments, **keywords)

    monkeypatch.setattr(runtime, "_land_all", clearing)

    async def go():
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode), until=at(10)))
        await turns()
        assert asked == [1] and not run.done(), "asleep until 09:00:10"
        source.move_on(10 * SECOND)
        return await run

    summary = asyncio.run(go())
    assert (summary.quiesced, summary.waiting, summary.counts.launched) == (True, None, 0)
    assert asked == [1, 1], "asked once in each round, and not again as the run ended"


def test_until_on_a_clock_that_stands_still_ends_waiting_for_the_clock_at_what_is_due_in_a_net_no_step_enters():
    """``next_due`` and ``advance`` count the whole tree; what the net waits for counts
    the nets a step enters. The run advances to the passive net's due instant, cannot
    advance past it, and ends there, saying it waits for the clock."""
    inner = pinging(Clock.real(), every=4 * SECOND)
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True, stepping="passive")],
                                clock=Clock.simulated(NINE))
    assert NetOperations.next_due(outer) == at(4) and words(NetOperations.waiting(outer)) is None
    summary = asyncio.run(Runner.run(RunContext(outer), until=at(10)))
    assert (summary.quiesced, words(summary.waiting)) == (False, due(
        "transition 'Ping' has been due to fire since 2026-12-12T09:00:04.000Z (in the net of token 1 of place 'Dock')"
    ))
    assert NetOperations.now(outer) == at(4) and NetOperations.next_due(outer) == at(4), "due there, and held up"


def test_until_on_a_clock_that_stands_still_ends_waiting_for_the_clock_at_a_recheck_in_a_net_no_step_enters():
    def clear(x: int) -> bool:
        return False

    inner = NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int),
        Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")],
                   reads_external_state=ExternalState(what="the sky", recheck_every=3 * SECOND)),
    ], clock=Clock.real())
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True, stepping="passive")],
                                clock=Clock.simulated(NINE))
    TransitionStatuses.of(inner, "Look")  # asked: kept until 09:00:03
    summary = asyncio.run(Runner.run(RunContext(outer), until=at(10)))
    assert (summary.quiesced, words(summary.waiting)) == (False, due(
        "transition 'Look' has been due to be asked again since 2026-12-12T09:00:03.000Z (in the net of token 1 of "
        "place 'Dock')"
    ))
    assert NetOperations.now(outer) == at(3) and NetOperations.next_due(outer) == at(3), "asked again there"


@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_ends_on_a_clock_that_moves_does_not_sleep_for_a_net_no_step_enters(mode):
    inner = pinging(Clock.real(), every=4 * SECOND)
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True, stepping="passive")],
                                clock=Clock.simulated(NINE, rate=1, source=ManualTime(NINE)))
    summary = asyncio.run(Runner.run(RunContext(outer, mode=mode)))
    assert summary.quiesced and NetOperations.next_due(outer) == at(4), "it ends at once"


def test_until_before_the_reading_or_no_instant_is_refused():
    net = pinging(Clock.simulated(NINE))
    NetOperations.advance(net)
    with pytest.raises(ValueError, match="never goes back"):
        asyncio.run(Runner.run(RunContext(net), until=at(5)))
    with pytest.raises(ValueError, match="names no time zone"):
        asyncio.run(Runner.run(RunContext(net), until=datetime.datetime(2026, 12, 12, 10)))
    with pytest.raises(TypeError):
        asyncio.run(Runner.run(RunContext(net), until="2026-12-12T10:00:00Z"))  # type: ignore[arg-type]
    assert NetOperations.now(net) == at(10)


LAST = datetime.datetime(9999, 12, 31, 23, 59, 59, 999000, tzinfo=UTC)


@pytest.mark.parametrize("rate", [0, 1], ids=["a clock that stands still", "a clock that moves"])
def test_until_after_the_last_instant_a_nets_clock_keeps_is_refused(rate):
    net = NetOperations.build([Place("P", int, [1])], clock=Clock.simulated(LAST - SECOND, rate=rate,
                                                                            source=ManualTime(NINE)))
    for until in (LAST + datetime.timedelta(microseconds=500), datetime.datetime.max.replace(tzinfo=UTC)):
        with pytest.raises(ValueError, match=(
            r"a run until 9999-12-31T23:59:59\.999[0-9]{3}\+00:00 is refused: it is past 9999-12-31T23:59:59\.999Z, the "
            r"last instant a net's clock keeps"
        )):
            asyncio.run(Runner.run(RunContext(net), until=until))
        assert NetOperations.now(net) == LAST - SECOND
    if rate == 0:
        summary = asyncio.run(Runner.run(RunContext(net), until=LAST))
        assert summary.quiesced and NetOperations.now(net) == LAST, "to the last instant itself"


# --- E6: advance counts timed transitions among what is due ----------------------------------------


def test_advance_goes_no_further_than_a_due_instant_until_it_has_been_chosen_or_stops_being_enabled():
    net = pinging(Clock.simulated(NINE))
    with pytest.raises(DueFirstError) as refused:
        NetOperations.advance(net, by=11 * SECOND)
    assert (refused.value.transition, refused.value.due) == ("Ping", at(10))
    assert "is due to fire at 2026-12-12T09:00:10.000Z, before that" in str(refused.value)
    assert NetOperations.advance(net) == at(10), "to the due instant itself"
    with pytest.raises(DueFirstError, match="the clock's reading, and has not been chosen"):
        NetOperations.advance(net, by=SECOND)
    NetOperations.switch_off(net, "Ping")
    assert NetOperations.advance(net, by=SECOND) == at(11), "no longer enabled: its due instant has happened"


def test_a_due_instant_holds_advance_whatever_holds_the_transition_up():
    inner = pinging(Clock.real(), every=4 * SECOND)
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True, stepping="passive")], clock=Clock.simulated(NINE))
    NetOperations.advance(outer)
    assert NetOperations.now(outer) == at(4)
    with pytest.raises(DueFirstError):
        NetOperations.advance(outer, by=SECOND)
    asyncio.run(NetOperations.fire(inner))  # the program steps the passive net's own
    assert NetOperations.advance(outer, by=SECOND) == at(5)
