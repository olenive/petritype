"""A timed transition is firable when it is enabled, the clock reads its due instant
or later, and no transition of higher priority in its net is firable or in flight;
one enabled and not yet due holds no lower priority back. Everything that chooses
asks firable, and a firing by name before the due instant is refused with
``NotDueError``. Among timed transitions firable together at one priority, one that
came due later is never chosen before one that came due earlier. A firing of a timed
transition tells ``due_at``, the due instant it was chosen for, never after it was
chosen. On a clock that moves, a late transition fires once, in due order, and its
next wait starts from the instant it was chosen: nothing is made up and nothing
piles up. No test here sleeps: the clock stands still, or reads a source moved by
hand."""

import asyncio
import datetime

import pytest

from petritype import (
    Arcs, Clock, ControlSpec, Fire, Launched, ManualTime, Net, NetOperations, NotDueError, NotEnabledError,
    OutrankedError, Place, Reserved, RunContext, Runner, Selectors, Timings, TooManyFiringsError, Transition,
    TransitionStatuses, apply_control,
)
from petritype.core.net_components import NestedNets

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)


def same(x: int) -> int:
    return x


def at(seconds: float) -> datetime.datetime:
    return NINE + datetime.timedelta(seconds=seconds)


def looping(name: str, place: str, timing=None, **transition) -> list:
    """A place with one token and a transition that takes it and puts it back."""
    return [
        Place(place, int, [1]),
        Transition(name, same, inputs=[Arcs.take("x", place)], outputs=[Arcs.output("y", place)], inline=True,
                   timing=timing, **transition),
    ]


def firable(net: Net) -> dict[str, bool]:
    return {name: status.firable for name, status in TransitionStatuses.of_net(net).items()}


# --- C1: firable once due ----------------------------------------------------------------------


def test_a_timed_transition_is_firable_from_its_due_instant_and_not_before():
    net = NetOperations.build(looping("Ping", "P", Timings.after(5 * SECOND)), clock=Clock.simulated(NINE))
    assert TransitionStatuses.of_net(net)["Ping"].enabling.enabled and not firable(net)["Ping"]
    NetOperations.advance(net, by=4 * SECOND)
    assert not firable(net)["Ping"]
    NetOperations.advance(net, by=SECOND)
    assert firable(net)["Ping"]


# --- C2: not yet due, it holds nothing back; outranked, its delay goes on --------------------------


def test_a_timed_transition_not_yet_due_holds_no_lower_priority_back_and_does_once_due():
    net = NetOperations.build([
        *looping("Urgent", "U", Timings.after(5 * SECOND), priority=5),
        *looping("Routine", "R"),
    ], clock=Clock.simulated(NINE))
    assert firable(net) == {"Urgent": False, "Routine": True}
    assert TransitionStatuses.of_net(net)["Routine"].outranked_by is None
    NetOperations.advance(net, by=5 * SECOND)
    assert firable(net) == {"Urgent": True, "Routine": False}
    assert TransitionStatuses.of_net(net)["Routine"].outranked_by.transition == "Urgent"


def test_being_outranked_does_not_stop_the_delay_of_a_timed_transition():
    net = NetOperations.build([
        *looping("Timed", "T", Timings.after(5 * SECOND)),
        Place("Work", int, [1]), Place("Done", int),
        Transition("Busy", same, priority=1, inputs=[Arcs.take("x", "Work")], outputs=[Arcs.output("y", "Done")],
                   inline=True),
    ], clock=Clock.simulated(NINE))
    NetOperations.advance(net, by=5 * SECOND)
    assert firable(net) == {"Timed": False, "Busy": True}
    assert TransitionStatuses.of(net, "Timed").due == at(5), "its start and due instant stand while it is outranked"
    fired = asyncio.run(NetOperations.fire(net))
    assert fired is not None and fired.transition == "Busy"
    fired = asyncio.run(NetOperations.fire(net))
    assert fired is not None and fired.transition == "Timed" and fired.due_at == at(5), "due already: at once"


# --- C3: everything that chooses asks firable; a firing by name is refused, NotDue ----------------


def test_a_firing_by_name_before_the_due_instant_is_refused_naming_the_net_the_transition_and_the_instant():
    net = NetOperations.build(looping("Ping", "P", Timings.after(5 * SECOND)), clock=Clock.simulated(NINE))
    with pytest.raises(NotDueError) as refused:
        asyncio.run(NetOperations.fire(net, "Ping"))
    error = refused.value
    assert isinstance(error, ValueError)
    assert (error.net, error.transition, error.due, error.act) == (
        f"#{net.net_id}", "Ping", at(5), "firing 'Ping' by name",
    )
    assert str(error) == (
        f"firing 'Ping' by name is refused: transition 'Ping' of net '#{net.net_id}' is not due until "
        f"2026-12-12T09:00:05.000Z, and the clock reads 2026-12-12T09:00:00.000Z"
    )
    assert NetOperations.now(net) == NINE and TransitionStatuses.of(net, "Ping").due == at(5), "nothing changed"


def test_not_due_says_the_clock_s_reading_as_it_refused():
    """The clock read two seconds past nine as it refused: the words say so, the
    reading the refusal was judged by."""
    net = NetOperations.build(looping("Ping", "P", Timings.after(5 * SECOND)), clock=Clock.simulated(NINE))
    NetOperations.advance(net, by=2 * SECOND)
    with pytest.raises(NotDueError) as refused:
        asyncio.run(NetOperations.fire(net, "Ping"))
    assert str(refused.value).endswith(
        "is not due until 2026-12-12T09:00:05.000Z, and the clock reads 2026-12-12T09:00:02.000Z"
    )


def test_not_due_tells_the_net_the_transition_the_due_instant_and_the_clock_s_reading_and_nothing_else():
    net = NetOperations.build(looping("Ping", "P", Timings.after(5 * SECOND)), clock=Clock.simulated(NINE))
    with pytest.raises(NotDueError) as refused:
        asyncio.run(NetOperations.fire(net, "Ping"))
    told = {name for name in vars(refused.value) if not name.startswith("_")}
    assert told == {"act", "net", "transition", "due", "now"}, "act, as every refusal of the library has it"


def test_not_due_comes_after_not_enabled_and_before_outranked():
    net = NetOperations.build([
        *looping("Ping", "P", Timings.after(5 * SECOND)),
        *looping("High", "H", priority=1),
    ], clock=Clock.simulated(NINE))
    with pytest.raises(NotDueError):
        asyncio.run(NetOperations.fire(net, "Ping"))  # outranked as well, and not yet due
    NetOperations.switch_off(net, "Ping")
    with pytest.raises(NotEnabledError):
        asyncio.run(NetOperations.fire(net, "Ping"))
    NetOperations.switch_on(net, "Ping")
    NetOperations.advance(net, by=5 * SECOND)
    with pytest.raises(OutrankedError):
        asyncio.run(NetOperations.fire(net, "Ping"))


def test_an_unnamed_fire_a_step_and_a_run_launch_nothing_not_yet_due():
    net = NetOperations.build(looping("Ping", "P", Timings.after(5 * SECOND)), clock=Clock.simulated(NINE))
    assert asyncio.run(NetOperations.fire(net)) is None
    assert asyncio.run(NetOperations.step(net)) == []
    summary = asyncio.run(Runner.run(RunContext(net)))
    assert summary.counts.launched == 0


def test_a_deep_step_does_not_fire_a_net_inside_before_its_timed_transition_is_due():
    inner = NetOperations.build(looping("Ping", "P", Timings.after(5 * SECOND)))
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True)], clock=Clock.simulated(NINE))
    assert asyncio.run(NetOperations.fire(outer)) is None
    NetOperations.advance(outer, by=5 * SECOND)
    fired = asyncio.run(NetOperations.fire(outer))
    assert fired is not None and fired.transition == "Ping" and fired.path and fired.due_at == at(5)


def test_a_fire_control_of_a_transition_not_yet_due_is_refused_and_the_run_goes_on():
    net = NetOperations.build(looping("Ping", "P", Timings.after(5 * SECOND)), clock=Clock.simulated(NINE))
    ctx = RunContext(net, inbox=asyncio.Queue(), strict=True)
    apply_control(ctx, ControlSpec.fire("Ping", "Ping now"), None)
    with pytest.raises(ValueError, match="is not due until"):
        Runner.drain_inbox(ctx)
    ctx.inbox.put_nowait(Fire("Ping"))
    with pytest.raises(ValueError, match="is not due until"):
        Runner.drain_inbox(ctx)


def test_the_selector_is_offered_only_what_is_firable():
    offered: list[list[str]] = []

    def pick(names: list[str]) -> str:
        offered.append(list(names))
        return names[0]

    net = NetOperations.build([
        *looping("Timed", "T", Timings.after(5 * SECOND)), *looping("Plain", "U"),
    ], clock=Clock.simulated(NINE), transition_selector=Selectors.function(pick))
    asyncio.run(NetOperations.fire(net))
    NetOperations.advance(net, by=5 * SECOND)
    asyncio.run(NetOperations.fire(net))
    assert offered == [["Plain"], ["Timed", "Plain"]]


# --- C4: due order ------------------------------------------------------------------------------


def test_of_timed_transitions_firable_at_one_priority_only_those_due_first_are_offered_beside_the_untimed():
    offered: list[list[str]] = []

    def pick(names: list[str]) -> str:
        offered.append(list(names))
        return names[0]

    source = ManualTime(NINE)  # late things come only on a clock that moves
    net = NetOperations.build([
        *looping("Later", "L", Timings.after(7 * SECOND)),
        *looping("Sooner", "S", Timings.after(3 * SECOND)),
        *looping("Same", "M", Timings.after(3 * SECOND)),
        *looping("Plain", "U"),
    ], clock=Clock.real(source), transition_selector=Selectors.function(pick))
    source.move_on(7 * SECOND)
    asyncio.run(NetOperations.fire(net))
    assert offered[-1] == ["Sooner", "Same", "Plain"], "Later came due after them, declared first as it is"
    assert firable(net)["Later"], "firable, and not offered until those due first are chosen"


def test_a_timed_transition_due_later_waits_behind_the_one_due_first_that_cannot_launch_for_a_token_in_use():
    """``Sooner`` came due first, but its token is in use, read by ``Read``'s firing in
    flight: ``Later``, due as well, is not offered until ``Sooner`` has been chosen."""
    gate = asyncio.Event()

    async def read(x: int) -> int:
        await gate.wait()
        return x

    source = ManualTime(NINE)
    net = NetOperations.build([
        *looping("Later", "L", Timings.after(7 * SECOND)),
        *looping("Sooner", "S", Timings.after(3 * SECOND)),
        Place("Seen", int),
        Transition("Read", read, inputs=[Arcs.read("x", "S")], outputs=[Arcs.output("y", "Seen")]),
    ], clock=Clock.real(source))

    async def go() -> list[str]:
        reading = await NetOperations.fire(net, "Read")
        source.move_on(7 * SECOND)
        assert firable(net)["Later"] and firable(net)["Sooner"]
        assert await NetOperations.fire(net) is None, "Sooner waits for its token, and Later behind it"
        assert await NetOperations.step(net) == []
        gate.set()
        await NetOperations.wait(net, [reading])
        return [firing.transition for firing in await NetOperations.step(net)]

    assert asyncio.run(go()) == ["Sooner", "Later"]


def test_a_step_launches_several_timed_transitions_in_the_order_they_came_due():
    source = ManualTime(NINE)
    net = NetOperations.build([
        *looping("Third", "C", Timings.after(9 * SECOND)),
        *looping("First", "A", Timings.after(2 * SECOND)),
        *looping("Second", "B", Timings.after(5 * SECOND)),
    ], clock=Clock.simulated(NINE, rate=1, source=source))
    source.move_on(9 * SECOND)
    fired = asyncio.run(NetOperations.step(net))
    assert [(firing.transition, firing.due_at) for firing in fired] == [
        ("First", at(2)), ("Second", at(5)), ("Third", at(9)),
    ]


def delay_of_0(**transition) -> Net:
    """``Ping`` waits 0s, a timing that answers its own start, so it is due again at
    once after each launch; its auto-concurrency would let a step launch it three
    times, and ``P`` has a token for each."""
    return NetOperations.build([
        Place("P", int, [1, 2, 3]), Place("Out", int),
        Transition("Ping", same, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Out")],
                   timing=Timings.after(0 * SECOND), auto_concurrency=3, **transition),
    ], clock=Clock.simulated(NINE), record_events=True)


@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
def test_a_step_launches_a_timed_transition_once_though_its_timing_answers_its_own_start(inline):
    net = delay_of_0(inline=inline)

    async def go() -> None:
        fired = await NetOperations.step(net)
        assert [firing.transition for firing in fired] == ["Ping"], "once, though due again at once"
        assert len(net.place("P").tokens) == 2
        await NetOperations.wait(net, fired)

    asyncio.run(go())


@pytest.mark.parametrize("mode", ["concurrent", "sequential"])
def test_a_run_launches_a_timed_transition_again_only_on_a_later_round(mode):
    """Nothing lands while a round launches, so a launch after a landing is a later
    round's."""
    from petritype import ExecutionMode, Landed, Launched

    net = delay_of_0(inline=True)
    summary = asyncio.run(Runner.run(RunContext(net, mode=ExecutionMode(mode))))
    assert summary.quiesced and summary.counts.landed == 3
    said = [(type(event).__name__, event.firing) for event in net.drain_events()
            if isinstance(event, (Launched, Landed))]
    assert said == [(kind, firing) for firing in (1, 2, 3) for kind in ("Launched", "Landed")]


def test_the_fuse_passes_over_a_transition_waiting_out_its_delay():
    net = NetOperations.build(looping("Ping", "P", Timings.after(5 * SECOND)), clock=Clock.simulated(NINE))
    for mode in ("sequential", "concurrent"):
        from petritype import ExecutionMode
        ctx = RunContext(net, mode=ExecutionMode(mode), error_after_n_firings=0)
        summary = asyncio.run(Runner.run(ctx))
        assert summary.counts.launched == 0 and summary.waiting is not None
    NetOperations.advance(net, by=5 * SECOND)
    with pytest.raises(TooManyFiringsError):
        asyncio.run(Runner.run(RunContext(net, error_after_n_firings=0)))


# --- C6 and D1: a reservation, and what a firing tells ---------------------------------------------


def test_a_firing_tells_the_due_instant_it_was_chosen_for_wherever_it_tells_its_instants():
    told: list = []

    def function(x: int, firing) -> int:
        told.append(firing.due_at)
        return x

    net = NetOperations.build([
        Place("P", int, [1, 2]), Place("Q", int, [1]), Place("Out", int),
        Transition("Hold", same, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Out")],
                   timing=Timings.after(3 * SECOND), waits_for_launch=True),
        Transition("Run", function, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "Out")],
                   timing=Timings.after(3 * SECOND)),
    ], clock=Clock.simulated(NINE), record_events=True)
    NetOperations.advance(net)
    assert NetOperations.now(net) == at(3)

    async def go() -> None:
        handles = await NetOperations.step(net)
        assert [(handle.transition, handle.due_at) for handle in handles] == [("Hold", at(3)), ("Run", at(3))]
        [reserved] = NetOperations.firings_reserved(net)
        [flying] = NetOperations.firings_in_flight(net)
        assert (reserved.due_at, flying.due_at) == (at(3), at(3))
        NetOperations.advance(net, by=SECOND)
        launched = await NetOperations.launch(net, "Hold")
        assert launched.due_at == at(3)
        await NetOperations.wait(net, [handles[1], launched])

    asyncio.run(go())
    assert told == [at(3)], "the transition function reads it from its firing"
    events = [event for event in net.drain_events() if isinstance(event, (Reserved, Launched))]
    assert [(type(event).__name__, event.transition, event.due_at) for event in events] == [
        ("Reserved", "Hold", at(3)), ("Launched", "Run", at(3)), ("Launched", "Hold", at(3)),
    ]


def test_an_untimed_firing_tells_no_due_instant():
    net = NetOperations.build(looping("Plain", "P"), clock=Clock.simulated(NINE), record_events=True)
    handle = asyncio.run(NetOperations.fire(net))
    assert handle is not None and handle.due_at is None
    assert [event.due_at for event in net.drain_events() if isinstance(event, Launched)] == [None]


# --- D2: never after it was chosen; equal on a clock that stands still ----------------------------


def test_on_a_clock_that_stands_still_a_firing_is_chosen_at_its_due_instant():
    net = NetOperations.build(looping("Ping", "P", Timings.every(10 * SECOND)), clock=Clock.simulated(NINE),
                              record_events=True)
    for _ in range(3):
        NetOperations.advance(net)
        asyncio.run(NetOperations.step(net))
    launched = [event for event in net.drain_events() if isinstance(event, Launched)]
    assert [(event.due_at, event.launched_at) for event in launched] == [(at(t), at(t)) for t in (10, 20, 30)]


# --- F: late on a clock that moves ---------------------------------------------------------------


def test_late_on_a_clock_that_moves_it_fires_once_telling_both_instants_and_waits_from_when_it_was_chosen():
    source = ManualTime(NINE)
    net = NetOperations.build(
        looping("Ping", "P", Timings.every(10 * SECOND)), clock=Clock.simulated(NINE, rate=1, source=source),
    )
    source.move_on(95 * SECOND)  # nine due instants pass with nobody looking
    fired = asyncio.run(NetOperations.step(net))
    assert [(firing.due_at, NetOperations.now(net)) for firing in fired] == [(at(10), at(95))], "once, not nine times"
    assert TransitionStatuses.of(net, "Ping").due == at(100), "the grid point after the instant it was chosen"
    assert asyncio.run(NetOperations.step(net)) == [], "nothing is made up"


def test_late_things_go_in_the_order_they_came_due():
    source = ManualTime(NINE)
    net = NetOperations.build([
        *looping("Second", "B", Timings.after(8 * SECOND)),
        *looping("First", "A", Timings.after(6 * SECOND)),
    ], clock=Clock.real(source))
    source.move_on(30 * SECOND)
    first = asyncio.run(NetOperations.fire(net))
    second = asyncio.run(NetOperations.fire(net))
    assert first is not None and second is not None
    assert [(first.transition, first.due_at), (second.transition, second.due_at)] == [
        ("First", at(6)), ("Second", at(8)),
    ]


def test_a_net_inside_late_on_the_trees_clock_fires_in_its_turn_for_the_instant_it_was_due():
    source = ManualTime(NINE)
    inner = NetOperations.build(looping("Ping", "P", Timings.after(4 * SECOND)))
    outer = NetOperations.build([
        Place("Dock", Net, [inner], nested=True, port=True), *looping("Own", "O", Timings.after(9 * SECOND)),
    ], clock=Clock.simulated(NINE, rate=1, source=source))
    source.move_on(20 * SECOND)
    first, second = (asyncio.run(NetOperations.fire(outer)) for _ in range(2))
    assert first is not None and (first.transition, first.due_at) == ("Own", at(9))
    assert second is not None and (second.transition, second.due_at) == ("Ping", at(4))
    assert NestedNets.any_nested(outer)
