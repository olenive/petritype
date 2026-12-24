"""The answer about a transition that reads external state with ``recheck_every``
holds until an instant on the net's clock: the reading when it was given, plus the
interval, the one kind of time that is due so far. On a clock that moves, a run that
goes on wakes at that instant, sleeping the interval left divided by the rate. On a
clock that stands still nothing wakes for it and nothing polls: the instant is the
next time anything is due for ``advance``, which goes no further until the
transition has been asked again. A run that ends does not wait for a recheck. No test
here sleeps: the clock stands still or reads a source moved by hand."""

import asyncio
import copy
import datetime
import pickle

import pytest

from petritype import (
    Arcs, Clock, DueFirstError, ExecutionMode, ExternalState, Guards, ManualTime, Net, NetOperations, Place,
    RunContext, Runner, Timings, Transition, TransitionStatuses,
)
from petritype.core.net_components import NestedNets
from firing_helpers import until

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)


async def turns(n: int = 50) -> None:
    """``n`` turns of the event loop: what a run does in them needs no timer, though a
    transition function on a thread returns only once the system gives its thread a turn
    (``until``)."""
    for _ in range(n):
        await asyncio.sleep(0)


class Sky:
    """A guard on outside state, counting how often it is asked."""

    def __init__(self, clear: bool = False) -> None:
        self.asked = 0
        self.clear = clear

    def look(self, x: int) -> bool:
        self.asked += 1
        return self.clear


def watching(sky: Sky, clock: Clock, every: datetime.timedelta = 30 * SECOND) -> Net:
    return NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int),
        Transition("Look", lambda x: x, guard=Guards.function(sky.look),
                   inputs=[Arcs.take("x", "Sky")], outputs=[Arcs.output("y", "Seen")],
                   reads_external_state=ExternalState(what="the sky", recheck_every=every)),
    ], clock=clock)


def never(x: int) -> bool:
    return False


def look(x: int) -> None:
    pass


def ask(net: Net) -> None:
    """A reading of the net, which asks the transition again and keeps its answer."""
    TransitionStatuses.of(net, "Look")


# --- D1: the answer holds until an instant on the net's clock -------------------------------------


def test_an_answer_holds_until_the_reading_when_it_was_given_plus_the_interval():
    net = watching(Sky(), Clock.simulated(NINE))
    ask(net)
    assert NetOperations.next_due(net) == NINE + 30 * SECOND
    NetOperations.advance(net, by=10 * SECOND)
    assert NetOperations.next_due(net) == NINE + 30 * SECOND
    source = ManualTime(NINE)
    real = watching(Sky(), Clock.real(source))
    ask(real)
    source.move_on(12 * SECOND)
    assert NetOperations.next_due(real) == NINE + 30 * SECOND


def test_an_interval_between_two_milliseconds_is_taken_as_the_next_so_nothing_is_early():
    net = watching(Sky(), Clock.simulated(NINE), every=datetime.timedelta(microseconds=1500))
    ask(net)
    assert NetOperations.recheck_in(net) == datetime.timedelta(milliseconds=2)


class SlowSky(Sky):
    """A guard on outside state that takes ten seconds of the net's clock to answer."""

    def __init__(self, source: ManualTime) -> None:
        super().__init__()
        self.source = source

    def look(self, x: int) -> bool:
        self.source.move_on(10 * SECOND)
        return super().look(x)


def test_a_recheck_counts_from_the_reading_as_the_answer_is_asked_for():
    source = ManualTime(NINE)
    sky = SlowSky(source)
    net = watching(sky, Clock.simulated(NINE, rate=1, source=source))
    ask(net)
    assert sky.asked == 1 and NetOperations.now(net) == NINE + 10 * SECOND, "the clock moved as it answered"
    assert NetOperations.next_due(net) == NINE + 30 * SECOND, "from the reading before the answer, never after"
    assert NetOperations.recheck_in(net) == 20 * SECOND


LAST = datetime.datetime(9999, 12, 31, 23, 59, 59, 999000, tzinfo=UTC)


def test_a_recheck_or_a_due_instant_after_the_last_instant_is_never_due_and_advance_does_not_go_there():
    late = LAST - 10 * SECOND
    net = watching(Sky(), Clock.simulated(late))
    ask(net)
    timed = NetOperations.build([
        Place("Bell", int, [1]), Place("Rung", int),
        Transition("Tick", lambda x: x, inputs=[Arcs.take("x", "Bell")], outputs=[Arcs.output("y", "Rung")],
                   timing=Timings.after(datetime.timedelta(minutes=1))),
    ], clock=Clock.simulated(late))
    for each in (net, timed):
        assert NetOperations.next_due(each) is None and NetOperations.recheck_in(each) is None
        with pytest.raises(ValueError, match="nothing is due"):
            NetOperations.advance(each)
        assert NetOperations.now(each) == late, "refused, it did not move"
        assert NetOperations.advance(each, to=LAST) == LAST


# --- D2: on a clock that moves, a run wakes at the instant --------------------------------------


@pytest.mark.parametrize("rate, short, rest", [(1, 29, 1), (2, 14, 1), (0.5, 59, 1)])
def test_a_run_on_a_clock_that_moves_wakes_at_the_instant_after_the_interval_left_divided_by_the_rate(
    rate, short, rest,
):
    source = ManualTime(NINE)
    sky = Sky()
    net = watching(sky, Clock.simulated(NINE, rate=rate, source=source))
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())

    async def go():
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
        await turns()
        first = sky.asked
        assert first > 0
        source.move_on(short * SECOND)
        await turns()
        assert sky.asked == first, "short of the instant, the run looks again for nothing"
        source.move_on(rest * SECOND)
        await turns()
        assert sky.asked > first, "at the instant it asks again"
        assert ctx.stop is not None
        ctx.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


def test_a_run_on_the_real_clock_wakes_at_the_instant_on_its_source():
    source = ManualTime(NINE)
    sky = Sky()
    net = watching(sky, Clock.real(source))
    ctx = RunContext(net=net, mode=ExecutionMode.SEQUENTIAL, stop=asyncio.Event())

    async def go():
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
        await turns()
        first = sky.asked
        source.move_on(29 * SECOND)
        await turns()
        assert sky.asked == first
        source.move_on(SECOND)
        await turns()
        assert sky.asked > first
        assert ctx.stop is not None
        ctx.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


def test_a_rate_set_while_a_run_waits_changes_when_it_wakes():
    source = ManualTime(NINE)
    sky = Sky()
    net = watching(sky, Clock.simulated(NINE, rate=0, source=source))
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())

    async def go():
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
        await turns()
        first = sky.asked
        source.move_on(datetime.timedelta(hours=1))
        await turns()
        assert sky.asked == first, "a clock that stands still is not moved by real time"
        NetOperations.set_clock_rate(net, 10)
        source.move_on(2 * SECOND)
        await turns()
        assert sky.asked == first
        source.move_on(SECOND)
        await turns()
        assert sky.asked > first, "30 seconds of the clock in 3 of real time"
        assert ctx.stop is not None
        ctx.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


# --- D3: on a clock that stands still, nothing wakes; advance goes no further ---------------------------


def test_a_run_on_a_clock_that_stands_still_is_idle_until_the_clock_is_advanced_to_the_instant():
    sky = Sky()
    net = watching(sky, Clock.simulated(NINE))
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())

    async def go():
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
        await turns()
        first = sky.asked
        await turns(200)
        assert sky.asked == first and not run.done(), "nothing wakes it and nothing polls"
        NetOperations.advance(net, by=29 * SECOND)
        await turns()
        assert sky.asked == first
        assert NetOperations.advance(net) == NINE + 30 * SECOND, "to the next time anything is due"
        await turns()
        assert sky.asked > first, "the run looks again, and the transition is asked"
        assert NetOperations.recheck_in(net) == 30 * SECOND
        assert ctx.stop is not None
        ctx.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


def test_on_a_clock_that_stands_still_advance_goes_no_further_than_what_is_due_until_it_has_happened():
    net = watching(Sky(), Clock.simulated(NINE))
    ask(net)
    with pytest.raises(DueFirstError) as past:
        NetOperations.advance(net, to=NINE + 40 * SECOND)
    assert (past.value.transition, past.value.due) == ("Look", NINE + 30 * SECOND)
    assert past.value.net == f"#{net.net_id}" and "2026-12-12T09:00:30.000Z" in str(past.value)
    assert "before that; advance to 2026-12-12T09:00:30.000Z first" in str(past.value)
    assert NetOperations.now(net) == NINE, "refused, it did not move"
    assert NetOperations.advance(net, to=NINE + 30 * SECOND) == NINE + 30 * SECOND, "to the instant exactly"
    for refused in ({"by": SECOND}, {"to": NINE + 31 * SECOND}, {}):
        with pytest.raises(DueFirstError) as due:
            NetOperations.advance(net, **refused)
        assert due.value.due == NINE + 30 * SECOND
        assert "at 2026-12-12T09:00:30.000Z, the clock's reading, and has not been" in str(due.value)
    assert NetOperations.advance(net, by=datetime.timedelta(0)) == NINE + 30 * SECOND, "where it stands changes nothing"
    ask(net)
    assert NetOperations.advance(net, by=SECOND) == NINE + 31 * SECOND, "asked again, it has happened"
    assert NetOperations.advance(net) == NINE + 60 * SECOND


def test_an_advance_that_moves_nothing_is_allowed_while_what_is_due_has_not_happened():
    net = watching(Sky(), Clock.simulated(NINE))
    ask(net)
    NetOperations.advance(net, to=NINE + 30 * SECOND)
    assert NetOperations.advance(net, to=NINE + 30 * SECOND) == NINE + 30 * SECOND, "to the reading itself"
    assert NetOperations.advance(net, by=datetime.timedelta(0)) == NINE + 30 * SECOND, "by a length of nothing"
    with pytest.raises(DueFirstError):
        NetOperations.advance(net)


def test_on_a_clock_that_stands_still_a_target_behind_is_refused_before_what_is_due():
    net = watching(Sky(), Clock.simulated(NINE))
    ask(net)
    NetOperations.advance(net, to=NINE + 30 * SECOND)
    with pytest.raises(ValueError, match="never goes back"):
        NetOperations.advance(net, to=NINE + 29 * SECOND)
    with pytest.raises(ValueError, match="not negative"):
        NetOperations.advance(net, by=-datetime.timedelta(milliseconds=1))


def test_due_first_compares_the_instant_asked_with_its_fractions_of_a_millisecond():
    net = watching(Sky(), Clock.simulated(NINE))
    ask(net)
    half = datetime.timedelta(microseconds=500)
    for target in ({"to": NINE + 30 * SECOND + half}, {"by": 30 * SECOND + half}):
        with pytest.raises(DueFirstError):
            NetOperations.advance(net, **target)
    assert NetOperations.now(net) == NINE
    assert NetOperations.advance(net, by=30 * SECOND) == NINE + 30 * SECOND


def test_due_first_tells_the_net_the_transition_and_the_instant_it_is_due_and_nothing_else():
    net = watching(Sky(), Clock.simulated(NINE))
    ask(net)
    with pytest.raises(DueFirstError) as refused:
        NetOperations.advance(net, by=datetime.timedelta(minutes=1))
    told = {name: value for name, value in vars(refused.value).items() if not name.startswith("_")}
    assert told == {"act": "advancing the clock", "net": f"#{net.net_id}", "transition": "Look", "due": NINE + 30 * SECOND}


def test_a_recheck_due_in_a_net_inside_holds_the_clock_of_the_tree():
    sky = Sky()
    inner = watching(sky, Clock.real())
    outer = NetOperations.build([Place("Shelf", Net, [inner], nested=True)], clock=Clock.simulated(NINE))
    ask(inner)
    with pytest.raises(DueFirstError) as due:
        NetOperations.advance(outer, by=datetime.timedelta(minutes=1))
    assert (due.value.net, due.value.transition) == (f"#{inner.net_id}", "Look")
    assert NetOperations.advance(outer) == NINE + 30 * SECOND


def test_a_recheck_due_in_a_net_no_step_enters_holds_the_clock_of_the_tree():
    inner = watching(Sky(), Clock.real())
    outer = NetOperations.build(
        [Place("Shelf", Net, [inner], nested=True, stepping="passive")], clock=Clock.simulated(NINE),
    )
    ask(inner)
    with pytest.raises(DueFirstError) as due:
        NetOperations.advance(outer, by=datetime.timedelta(minutes=1))
    assert due.value.net == f"#{inner.net_id}", "a passive place's net is looked in"
    assert NetOperations.advance(outer) == NINE + 30 * SECOND


@pytest.mark.parametrize("does", ["take", "read"])
def test_a_recheck_due_in_a_net_a_firing_holds_holds_the_clock_of_the_tree(does):
    inner = watching(Sky(), Clock.real())
    arc = Arcs.take("n", "Shelf") if does == "take" else Arcs.read("n", "Shelf")
    outer = NetOperations.build([
        Place("Shelf", Net, [inner], nested=True), Place("Done", Net, nested=True),
        Transition("Hold", lambda n: n, inputs=[arc], outputs=[Arcs.output("m", "Done")], waits_for_launch=True),
    ], clock=Clock.simulated(NINE))
    ask(inner)

    async def go():
        await NetOperations.fire(outer, "Hold")
        assert NetOperations.firings_reserved(outer), "the firing holds the token that carries the net"
        with pytest.raises(DueFirstError) as due:
            NetOperations.advance(outer, by=datetime.timedelta(minutes=1))
        assert (due.value.net, due.value.due) == (f"#{inner.net_id}", NINE + 30 * SECOND)
        assert NetOperations.advance(outer) == NINE + 30 * SECOND

    asyncio.run(go())


def test_among_equal_instants_the_net_comes_first_then_the_nets_inside_in_walk_order_then_declaration_order():
    def two(sky: Sky) -> Net:
        external = ExternalState(what="the sky", recheck_every=30 * SECOND)
        guard = Guards.function(sky.look)
        return NetOperations.build([
            Place("Sky", int, [1]), Place("Seen", int),
            *(Transition(name, lambda x: x, guard=guard, inputs=[Arcs.take("x", "Sky")],
                         outputs=[Arcs.output("y", "Seen")], reads_external_state=external)
              for name in ("First", "Second")),
        ])

    first, second = two(Sky()), two(Sky())
    outer = NetOperations.build([
        Place("A", Net, [first], nested=True, stepping="passive"), Place("B", Net, [second], nested=True),
    ], clock=Clock.simulated(NINE))
    for net in (second, first):
        for name in ("Second", "First"):
            TransitionStatuses.of(net, name)
    with pytest.raises(DueFirstError) as due:
        NetOperations.advance(outer, by=datetime.timedelta(minutes=1))
    assert (due.value.net, due.value.transition) == (f"#{first.net_id}", "First"), "the first place, the first declared"
    sky = Sky()
    own = watching(sky, Clock.simulated(NINE))
    holder = NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int), Place("A", Net, [own], nested=True),
        Transition("Look", lambda x: x, guard=Guards.function(sky.look), inputs=[Arcs.take("x", "Sky")],
                   outputs=[Arcs.output("y", "Seen")],
                   reads_external_state=ExternalState(what="the sky", recheck_every=30 * SECOND)),
    ], clock=Clock.simulated(NINE))
    ask(own)
    ask(holder)
    with pytest.raises(DueFirstError) as due:
        NetOperations.advance(holder, by=datetime.timedelta(minutes=1))
    assert due.value.net == f"#{holder.net_id}", "the net's own first"


def test_among_equal_instants_the_tree_is_walked_depth_first_a_net_with_everything_inside_it_before_the_next():
    # Places [A: S1, which holds S1a; B: S2]: depth first meets S1a before S2.
    deep = watching(Sky(), Clock.real())
    s1 = NetOperations.build([Place("Inner", Net, [deep], nested=True, stepping="passive")])
    s2 = watching(Sky(), Clock.real())
    outer = NetOperations.build([
        Place("A", Net, [s1], nested=True, stepping="passive"), Place("B", Net, [s2], nested=True, stepping="passive"),
    ], clock=Clock.simulated(NINE))
    ask(s2)
    ask(deep)
    with pytest.raises(DueFirstError) as due:
        NetOperations.advance(outer, by=datetime.timedelta(minutes=1))
    assert due.value.net == f"#{deep.net_id}", "the net under the earlier place, two levels down, first"


def test_the_longest_firing_among_equal_instants_is_the_first_met_walking_the_tree_depth_first():
    gate = asyncio.Event()

    async def hold(x: int) -> int:
        await gate.wait()
        return x

    def worker() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Work", hold, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        ])

    deep, s2 = worker(), worker()
    s1 = NetOperations.build([Place("Inner", Net, [deep], nested=True, stepping="passive")])
    outer = NetOperations.build([
        Place("A", Net, [s1], nested=True, stepping="passive"), Place("B", Net, [s2], nested=True, stepping="passive"),
    ], clock=Clock.simulated(NINE))

    async def go() -> None:
        late = await NetOperations.fire(s2, "Work")
        early = await NetOperations.fire(deep, "Work")
        longest = NetOperations.in_flight_summary(outer).longest
        assert longest is not None and longest.launched_at == NINE
        assert longest.net is deep, "both launched at nine: the net under the earlier place, two levels down"
        gate.set()
        await NetOperations.wait(s2, [late])
        await NetOperations.wait(deep, [early])

    asyncio.run(go())


def test_a_net_moved_within_its_tree_keeps_what_it_waits_for():
    sky = Sky()
    inner = watching(sky, Clock.real())
    outer = NetOperations.build([
        Place("Here", Net, [inner], nested=True, stepping="passive"),
        Place("There", Net, nested=True, stepping="passive"),
        Transition("Move", lambda n: n, inputs=[Arcs.take("n", "Here")], outputs=[Arcs.output("m", "There")],
                   waits_for_launch=True),
    ], clock=Clock.simulated(NINE))
    ask(inner)

    async def go():
        await NetOperations.fire(outer, "Move")
        NetOperations.advance(outer, by=10 * SECOND)
        await NetOperations.launch(outer, "Move")
        while NetOperations.firings_in_flight(outer):
            await asyncio.wait_for(NetOperations.until_returned(outer), 5)
            await NetOperations.catch_up(outer)

    asyncio.run(go())
    assert outer.place("There").tokens == [inner]
    asked = sky.asked
    assert NetOperations.advance(outer) == NINE + 30 * SECOND, "the instant it waited for, the clock moved meanwhile"
    assert sky.asked == asked


def test_on_a_clock_that_moves_advance_passes_what_is_due():
    net = watching(Sky(), Clock.simulated(NINE, rate=1, source=ManualTime(NINE)))
    ask(net)
    assert NetOperations.advance(net, by=datetime.timedelta(minutes=5)) == NINE + datetime.timedelta(minutes=5)
    assert NetOperations.advance(net) == NINE + datetime.timedelta(minutes=5), "what it passed is late: it stays"


def test_a_net_that_enters_another_clock_forgets_the_instants_of_its_own():
    inner = watching(Sky(), Clock.simulated(NINE - datetime.timedelta(days=1)))
    ask(inner)
    outer = NetOperations.build([Place("Shelf", Net, nested=True, port=True)], clock=Clock.simulated(NINE))
    NestedNets.put(outer, "Shelf", [inner])
    assert NetOperations.next_due(inner) is None, "an instant of another clock means nothing on this one"
    assert NetOperations.advance(outer, by=SECOND) == NINE + SECOND


# --- a new clock: every wait starts over --------------------------------------------------------------


def test_a_new_clock_forgets_the_instants_of_the_old_one_in_the_net_and_every_net_inside():
    net = watching(Sky(), Clock.simulated(NINE))
    ask(net)
    NetOperations.set_clock(net, Clock.simulated(NINE))
    assert NetOperations.next_due(net) is None, "the same setting makes a new clock all the same"
    inner = watching(Sky(), Clock.real())
    shelf = NetOperations.build([Place("Shelf", Net, [inner], nested=True)], clock=Clock.simulated(NINE))
    ask(inner)
    NetOperations.set_clock(shelf, Clock.simulated(NINE + datetime.timedelta(days=1)))
    assert NetOperations.next_due(inner) is None
    with pytest.raises(ValueError, match="nothing is due"):
        NetOperations.advance(shelf)


def test_a_run_waiting_on_a_clock_that_stands_still_looks_again_on_a_new_clock():
    sky = Sky()
    net = watching(sky, Clock.simulated(NINE))
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
    later = NINE + datetime.timedelta(days=1)

    async def go():
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
        await turns()
        first = sky.asked
        NetOperations.set_clock(net, Clock.simulated(later))
        await turns()
        assert sky.asked > first, "the run looks again, and the transition is asked on the new clock"
        assert NetOperations.recheck_in(net) == 30 * SECOND
        asked = sky.asked
        sky.clear = True
        assert NetOperations.advance(net) == later + 30 * SECOND
        await turns()
        assert sky.asked > asked and net.place("Sky").tokens == [], "it wakes on the new clock and launches Look"
        await until(lambda: net.place("Seen").tokens == [1])
        assert ctx.stop is not None
        ctx.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


def test_a_run_waiting_on_a_clock_that_moves_wakes_on_a_new_clock_that_reads_earlier():
    source = ManualTime(NINE)
    sky = Sky()
    net = watching(sky, Clock.simulated(NINE, rate=1, source=source))
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())

    async def go():
        run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
        await turns()
        source.move_on(30 * SECOND)
        await turns()
        asked = sky.asked
        NetOperations.set_clock(net, Clock.simulated(NINE - datetime.timedelta(hours=1), rate=1))
        await turns()
        assert sky.asked > asked and NetOperations.recheck_in(net) == 30 * SECOND, "asked again on the new clock"
        sky.clear = True
        source.move_on(30 * SECOND)
        await turns()
        assert net.place("Sky").tokens == [], "it wakes at the instant on the new clock and launches Look"
        await until(lambda: net.place("Seen").tokens == [1])
        assert ctx.stop is not None
        ctx.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


# --- D4: a run that ends does not wait for a recheck --------------------------------------------------


@pytest.mark.parametrize("clock", [Clock.simulated(NINE), Clock.real(ManualTime(NINE))], ids=["still", "real"])
def test_a_run_that_ends_does_not_wait_for_a_recheck(clock):
    sky = Sky()
    net = watching(sky, clock)
    summary = asyncio.run(asyncio.wait_for(Runner.run(RunContext(net=net)), 5))
    assert summary.quiesced and sky.asked > 0


# --- a recheck is due from the asking until the transition is next asked ----------------------------


def lookout(sky: Sky, clock: Clock, **how) -> Net:
    """``watching`` whose guard also names a parameter, beside a place it has no arc on."""
    return NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int), Place("Elsewhere", int),
        Transition("Look", lambda x: x, guard=Guards.function(lambda x, lamp: sky.look(x), name="clear"),
                   inputs=[Arcs.take("x", "Sky")], outputs=[Arcs.output("y", "Seen")],
                   reads_external_state=ExternalState(what="the sky", recheck_every=30 * SECOND), **how),
    ], clock=clock, params={"lamp": 1}, exposed=True)


CHANGES = {
    "a token on its place": lambda net: NestedNets.put(net, "Sky", [2]),
    "a token elsewhere": lambda net: NestedNets.put(net, "Elsewhere", [2]),
    "its parameter": lambda net: NestedNets.set_param(net, "lamp", 2),
    "switched off and on": lambda net: (NetOperations.switch_off(net, "Look"), NetOperations.switch_on(net, "Look")),
    "a load": lambda net: net.import_marking(net.export_marking()),
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_change_of_the_net_does_not_end_a_recheck_that_is_due(change):
    sky = Sky()
    net = lookout(sky, Clock.simulated(NINE))
    ask(net)
    change(net)
    asked = sky.asked
    assert NetOperations.next_due(net) == NINE + 30 * SECOND
    with pytest.raises(DueFirstError) as past:
        NetOperations.advance(net, by=60 * SECOND)
    assert (past.value.transition, past.value.due) == ("Look", NINE + 30 * SECOND)
    assert NetOperations.advance(net) == NINE + 30 * SECOND
    assert sky.asked == asked, "none of these asks it"
    ask(net)
    assert sky.asked > asked and NetOperations.next_due(net) == NINE + 60 * SECOND, "counted from the new asking"


def test_a_net_taken_out_of_its_tree_keeps_its_recheck_on_the_copy_of_the_clock_it_goes_by():
    inner = watching(Sky(), Clock.real())
    outer = NetOperations.build([Place("Shelf", Net, [inner], nested=True, port=True)], clock=Clock.simulated(NINE))
    ask(inner)
    assert NestedNets.take(outer, "Shelf") == [inner]
    assert NetOperations.advance(outer, by=60 * SECOND) == NINE + 60 * SECOND, "the net that left is due nothing here"
    assert NetOperations.next_due(inner) == NINE + 30 * SECOND
    assert NetOperations.advance(inner) == NINE + 30 * SECOND


def test_a_wait_at_a_return_wakes_at_a_recheck_though_a_token_came_since_the_asking():
    source = ManualTime(NINE)
    net = lookout(Sky(), Clock.real(source))
    ask(net)
    NestedNets.put(net, "Sky", [2])

    async def go():
        waiting = asyncio.ensure_future(NetOperations.until_returned(net))
        await turns()
        source.move_on(29 * SECOND)
        await turns()
        assert not waiting.done(), "a second short of the recheck"
        source.move_on(SECOND)
        await asyncio.wait_for(waiting, 5)

    asyncio.run(go())


def test_an_asking_that_fails_ends_the_recheck_that_was_due_and_sets_none():
    class Broken(Sky):
        def look(self, x: int) -> bool:
            if super().look(x):
                raise RuntimeError("no view")
            return False

    sky = Broken()
    net = lookout(sky, Clock.simulated(NINE))
    ask(net)
    NetOperations.advance(net)
    sky.clear = True
    ask(net)
    assert NetOperations.next_due(net) is None, "it was asked again, and gave no answer to hold for a time"
    assert NetOperations.advance(net, by=60 * SECOND) == NINE + 90 * SECOND


@pytest.mark.parametrize("copied", [copy.deepcopy, lambda net: pickle.loads(pickle.dumps(net))], ids=["copy", "pickle"])
def test_a_copy_has_asked_nothing_so_it_is_due_nothing(copied):
    net = NetOperations.build([
        Place("Sky", int, [1]),
        Transition("Look", look, guard=Guards.function(never), inputs=[Arcs.take("x", "Sky")],
                   reads_external_state=ExternalState(recheck_every=30 * SECOND)),
    ], clock=Clock.simulated(NINE))
    ask(net)
    assert NetOperations.next_due(net) == NINE + 30 * SECOND
    assert NetOperations.next_due(copied(net)) is None


# --- a transition that cannot launch another firing has no recheck ----------------------------------


@pytest.mark.parametrize("read", [False, True], ids=["not read since", "read since"])
def test_a_transition_switched_off_has_no_recheck(read):
    sky = Sky()
    net = lookout(sky, Clock.simulated(NINE))
    ask(net)
    NetOperations.switch_off(net, "Look")
    asked = sky.asked
    if read:
        TransitionStatuses.of_net(net)
        assert NetOperations.recheck_in(net) is None
    assert NetOperations.next_due(net) is None and sky.asked == asked
    assert NetOperations.advance(net, by=60 * SECOND) == NINE + 60 * SECOND
    NetOperations.switch_on(net, "Look")
    # Asked nothing while off, a reading then has ended the recheck; with none, it is as it was.
    assert NetOperations.next_due(net) == (None if read else NINE + 30 * SECOND)


@pytest.mark.parametrize("read", [False, True], ids=["not read since", "read since"])
def test_a_transition_with_no_room_for_another_firing_has_no_recheck(read):
    net = lookout(Sky(clear=True), Clock.simulated(NINE), waits_for_launch=True)
    NestedNets.put(net, "Sky", [2])

    async def go():
        await NetOperations.fire(net, "Look")
        assert NetOperations.firings_reserved(net)
        if read:
            TransitionStatuses.of_net(net)
        assert NetOperations.next_due(net) is None and NetOperations.recheck_in(net) is None
        assert NetOperations.advance(net, by=60 * SECOND) == NINE + 60 * SECOND

    asyncio.run(go())


def test_a_recheck_of_a_transition_that_cannot_launch_does_not_hide_a_later_one_of_another():
    guard = Guards.function(lambda x: False, name="never")
    net = NetOperations.build([
        Place("Sky", int, [1]),
        *(Transition(name, lambda x: None, guard=guard, inputs=[Arcs.take("x", "Sky")],
                     reads_external_state=ExternalState(recheck_every=every))
          for name, every in (("Soon", 10 * SECOND), ("Late", 20 * SECOND))),
    ], clock=Clock.simulated(NINE))
    TransitionStatuses.of_net(net)
    NetOperations.switch_off(net, "Soon")
    assert NetOperations.next_due(net) == NINE + 20 * SECOND
    assert NetOperations.recheck_in(net) == 20 * SECOND


# --- how long until something is asked again is itself a reading, which asks ------------------------


def test_how_long_until_a_recheck_asks_first_so_it_is_never_unknown_for_want_of_asking():
    sky = Sky()
    net = watching(sky, Clock.simulated(NINE))
    assert NetOperations.next_due(net) is None and sky.asked == 0, "what is next due asks nothing"
    assert NetOperations.recheck_in(net) == 30 * SECOND and sky.asked == 1
    NetOperations.advance(net, by=10 * SECOND)
    assert NetOperations.recheck_in(net) == 30 * SECOND and sky.asked == 2, "asked again, once"
    assert NetOperations.next_due(net) == NINE + 40 * SECOND


def test_how_long_until_a_recheck_asks_the_nets_a_step_enters_and_no_other():
    skies = {name: Sky() for name in ("entered", "passive")}
    inner = {name: watching(sky, Clock.real()) for name, sky in skies.items()}
    outer = NetOperations.build([
        Place("Shelf", Net, [inner["entered"]], nested=True),
        Place("Store", Net, [inner["passive"]], nested=True, stepping="passive"),
    ], clock=Clock.simulated(NINE))
    assert NetOperations.recheck_in(outer) == 30 * SECOND
    assert (skies["entered"].asked, skies["passive"].asked) == (1, 0)


def test_how_long_until_a_recheck_passes_over_a_transition_whose_guard_fails():
    def broken(x: int) -> bool:
        raise RuntimeError("no view")

    net = NetOperations.build([
        Place("Sky", int, [1]),
        *(Transition(name, lambda x: None, guard=guard, inputs=[Arcs.take("x", "Sky")],
                     reads_external_state=ExternalState(recheck_every=every))
          for name, guard, every in (
              ("Broken", Guards.function(broken), 10 * SECOND),
              ("Look", Guards.function(Sky().look), 30 * SECOND),
          )),
    ], clock=Clock.simulated(NINE))
    assert NetOperations.recheck_in(net) == 30 * SECOND
