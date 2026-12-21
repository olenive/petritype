"""A timed transition's start is the reading of its net's clock when it was noted
enabled: the engine notes whether each timed transition is enabled after every
event of its net, and when the net is made, loaded or given a clock. The start is
set when the transition is noted enabled and has none, set again each time it is
chosen to fire if it is still enabled after that, and cleared when it is noted not
enabled; one that stops being enabled and is enabled again within one event keeps
it. Its due instant is its timing's answer for its start, kept until the start or a
parameter the timing asks for changes. An untimed net pays nothing for this, and a
timed one only for the timed transitions an event could have changed. No test here
sleeps: the clock stands still and is advanced, or reads a source moved by hand."""

import asyncio
import copy
import datetime
import pickle

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, Guards, ManualTime, Net, NetJson, NetOperations, PassOn, Place, RunContext,
    Runner, SetTokens, Templates, Timings, Transition, TransitionStatuses,
)
from petritype.core.net_components import NestedNets, NetParams

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
EVERY_TEN = Timings.every(10 * SECOND)


def same(x: int) -> int:
    return x


def carry(x: Net) -> Net:
    return x


def waiting(tokens=(), *, clock=None, **transition) -> Net:
    """``Wait``, timed every ten seconds, needs a token in ``In`` and puts it in ``Out``."""
    return NetOperations.build([
        Place("In", int, list(tokens), port=True), Place("Out", int),
        Transition("Wait", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   timing=transition.pop("timing", EVERY_TEN), inline=True, **transition),
    ], clock=clock or Clock.simulated(NINE))


def since(net: Net, name: str = "Wait"):
    return TransitionStatuses.of(net, name).enabled_since


def due(net: Net, name: str = "Wait"):
    return TransitionStatuses.of(net, name).due


def at(seconds: float) -> datetime.datetime:
    return NINE + datetime.timedelta(seconds=seconds)


# --- B1: noted when the net is made, and after every event -------------------------------------


def test_a_timed_transition_enabled_as_its_net_is_made_is_enabled_since_the_reading_then():
    net = waiting([1])
    assert (since(net), due(net)) == (NINE, at(10))
    assert (since(waiting()), due(waiting())) == (None, None), "not enabled: no start, no due instant"


def test_a_token_put_enables_it_and_a_token_taken_disables_it_at_the_reading_of_each_event():
    net = waiting()
    NetOperations.advance(net, by=3 * SECOND)
    NestedNets.put(net, "In", [1])
    assert (since(net), due(net)) == (at(3), at(10))
    NetOperations.advance(net, by=4 * SECOND)
    NestedNets.take(net, "In")
    assert (since(net), due(net)) == (None, None)
    NetOperations.advance(net, by=5 * SECOND)
    NestedNets.put(net, "In", [2])
    assert (since(net), due(net)) == (at(12), at(20))


def test_a_firing_that_lands_enables_it_at_the_reading_of_its_landing():
    gate = asyncio.Event()

    async def slow(x: int) -> int:
        await gate.wait()
        return x

    net = NetOperations.build([
        Place("Start", int, [1]), Place("In", int), Place("Out", int),
        Transition("Bring", slow, inputs=[Arcs.take("x", "Start")], outputs=[Arcs.output("y", "In")]),
        Transition("Wait", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], timing=EVERY_TEN),
    ], clock=Clock.simulated(NINE))

    async def go() -> None:
        firing = await NetOperations.fire(net, "Bring")
        NetOperations.advance(net, by=7 * SECOND)
        assert since(net) is None
        gate.set()
        await NetOperations.wait(net, [firing])

    asyncio.run(go())
    assert (since(net), due(net)) == (at(7), at(10))


def test_a_guard_that_raises_as_its_transition_is_noted_leaves_it_noted_not_enabled_and_raises_only_when_asked():
    def fits(x: int, mode: str) -> bool:
        if mode == "broken":
            raise RuntimeError("the guard broke")
        return True

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Wait", same, guard=Guards.function(fits), inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("y", "Out")], timing=EVERY_TEN),
    ], clock=Clock.simulated(NINE), params={"mode": "fine"})
    NetOperations.advance(net, by=3 * SECOND)
    NetParams.set(net, "mode", "broken")  # noted at once: the noting raises nothing
    assert NetOperations.next_due(net) is None, "noted not enabled: its start cleared, nothing due"
    with pytest.raises(RuntimeError, match="the guard broke"):
        TransitionStatuses.of(net, "Wait")
    with pytest.raises(RuntimeError, match="the guard broke"):
        TransitionStatuses.of_net(net)
    with pytest.raises(RuntimeError, match="the guard broke"):
        asyncio.run(NetOperations.fire(net))
    NetOperations.advance(net, by=2 * SECOND)
    NetParams.set(net, "mode", "fine")
    assert (since(net), due(net)) == (at(5), at(10)), "a new start"


def test_a_parameter_set_and_a_switch_are_events_that_note_it():
    def open_(x: int, opened: bool) -> bool:
        return opened

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Wait", same, guard=Guards.function(open_), inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("y", "Out")], timing=EVERY_TEN),
    ], clock=Clock.simulated(NINE), params={"opened": False})
    assert since(net) is None
    NetOperations.advance(net, by=2 * SECOND)
    NetParams.set(net, "opened", True)
    assert since(net) == at(2)
    NetOperations.advance(net, by=SECOND)
    NetOperations.switch_off(net, "Wait")
    assert since(net) is None
    NetOperations.advance(net, by=SECOND)
    NetOperations.switch_on(net, "Wait")
    assert since(net) == at(4)


def test_a_load_is_an_event_that_notes_it():
    net = waiting()
    NetOperations.advance(net, by=6 * SECOND)
    NetJson.import_marking(net, {"In": [1], "Out": []})
    assert since(net) == at(6)
    NetOperations.advance(net, by=SECOND)
    NetJson.import_marking(net, {"In": [], "Out": [1]})
    assert since(net) is None


def one() -> int:
    return 1


def test_a_load_that_switches_it_off_is_an_event_that_notes_it_though_no_place_of_it_changed():
    net = NetOperations.build([
        Place("Out", int),
        Transition("Wait", one, outputs=[Arcs.output("y", "Out")], timing=EVERY_TEN),  # no input arc
    ], clock=Clock.simulated(NINE))
    saved = NetJson.save(net)
    saved["switched_on"] = {"Wait": False}
    NetOperations.advance(net, by=2 * SECOND)
    NetJson.load_into(net, saved)
    assert since(net) is None
    saved["switched_on"] = {"Wait": True}
    NetOperations.advance(net, by=SECOND)
    NetJson.load_into(net, saved)
    assert since(net) == at(3)


def test_a_firing_inside_a_net_a_token_carries_is_an_event_of_the_net_around_its_guard_reads():
    """A guard that reads into the net a token carries: a change there is an event the
    net around notes too."""
    inner = NetOperations.build([
        Place("Box", int), Place("Done", int, [1]),
        Transition("Fill", same, inputs=[Arcs.take("x", "Done")], outputs=[Arcs.output("y", "Box")], inline=True),
    ])

    def full(crate: Net) -> bool:
        return bool(crate.place("Box").tokens)

    def ship(crate: Net) -> None:
        return None

    outer = NetOperations.build([
        Place("Crates", Net, [inner], nested=True, port=True), Place("Out", Net),
        Transition("Ship", ship, guard=Guards.function(full), inputs=[Arcs.read("crate", "Crates")],
                   outputs=[], timing=EVERY_TEN),
    ], clock=Clock.simulated(NINE))
    assert since(outer, "Ship") is None
    NetOperations.advance(outer, by=4 * SECOND)
    asyncio.run(NetOperations.fire(inner, "Fill"))
    assert since(outer, "Ship") == at(4)


# --- B2: the start, set, set again when chosen, cleared --------------------------------------------


def test_chosen_while_it_stays_enabled_its_start_is_set_again_to_the_reading_one_firing_each_time_it_comes_due():
    net = waiting([1, 2, 3], auto_concurrency=3)
    NetOperations.advance(net)
    assert NetOperations.now(net) == at(10)
    fired = asyncio.run(NetOperations.step(net))
    assert [firing.due_at for firing in fired] == [at(10)], "once for the instant it came due, whatever its auto-concurrency"
    assert (since(net), due(net)) == (at(10), at(20))


def test_chosen_and_no_longer_enabled_its_start_is_cleared_and_set_again_when_it_is_enabled():
    gate = asyncio.Event()

    async def slow(x: int) -> int:
        await gate.wait()
        return x

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Wait", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "In")], timing=EVERY_TEN),
    ], clock=Clock.simulated(NINE))

    async def go() -> None:
        NetOperations.advance(net)
        [firing] = await NetOperations.step(net)
        assert (since(net), due(net)) == (None, None), "its auto-concurrency reached: not enabled"
        NetOperations.advance(net, by=SECOND)  # nothing is due: it is not enabled
        gate.set()
        await NetOperations.wait(net, [firing])

    asyncio.run(go())
    assert (since(net), due(net)) == (at(11), at(20))


def test_a_reservation_is_a_choice_and_sets_its_start_again():
    net = waiting([1, 2], waits_for_launch=True, auto_concurrency=2)
    NetOperations.advance(net)
    firing = asyncio.run(NetOperations.fire(net))
    assert firing is not None and firing.reserved and firing.due_at == at(10)
    assert (since(net), due(net)) == (at(10), at(20))


def test_a_transition_disabled_and_enabled_again_within_one_event_keeps_its_start():
    net = waiting([1])
    NetOperations.advance(net, by=5 * SECOND)
    NetJson.import_marking(net, {"In": [7], "Out": []})  # its token goes and another comes, in one load
    assert since(net) == NINE, "only what holds after an event is noted"


def test_a_reading_in_the_middle_of_a_change_tells_what_was_last_noted():
    """A command that replaces the tokens of a place is one change, told as an event
    for each token it removes and each it puts: an observer that reads as it is told
    reads the start noted before the change, and the change, whole, keeps it."""
    net = waiting([1])
    read: list[tuple[str, object]] = []
    NetOperations.observe(net, lambda event, _path, _net: read.append((type(event).__name__, since(net))))
    NetOperations.advance(net, by=5 * SECOND)
    ctx = RunContext(net, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(SetTokens("In", [7]))  # type: ignore[union-attr]
    Runner.drain_inbox(ctx)
    assert read == [("Removed", NINE), ("Added", NINE)], "the place is empty at the first: not noted then"
    assert since(net) == NINE


def test_a_landing_that_passes_a_token_back_where_it_was_taken_keeps_the_start_of_a_transition_reading_there():
    gate = asyncio.Event()

    async def back(x: int) -> PassOn[int]:
        await gate.wait()
        return PassOn(x)

    net = NetOperations.build([
        Place("P", int, [1, 2]), Place("Seen", int),
        Transition("Turn", back, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "P", passes_on="x")]),
        Transition("Look", same, inputs=[Arcs.read("x", "P")], outputs=[Arcs.output("y", "Seen")],
                   timing=Timings.after(60 * SECOND)),
    ], clock=Clock.simulated(NINE))
    read: list[object] = []
    NetOperations.observe(net, lambda event, _path, _net: read.append(since(net, "Look")))

    async def go() -> None:
        firing = await NetOperations.fire(net, "Turn")
        NetOperations.advance(net, by=5 * SECOND)
        gate.set()
        await NetOperations.wait(net, [firing])

    asyncio.run(go())
    assert net.place_named("P").tokens == [1, 2], "passed back where it was"
    assert read and set(read) == {NINE}
    assert (since(net, "Look"), due(net, "Look")) == (NINE, at(60))


def test_a_reader_of_a_place_whose_only_token_a_firing_took_is_not_enabled_in_its_flight_and_starts_over_at_its_landing():
    gate = asyncio.Event()

    async def back(x: int) -> PassOn[int]:
        await gate.wait()
        return PassOn(x)

    net = NetOperations.build([
        Place("P", int, [1]), Place("Seen", int),
        Transition("Turn", back, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "P", passes_on="x")]),
        Transition("Look", same, inputs=[Arcs.read("x", "P")], outputs=[Arcs.output("y", "Seen")],
                   timing=Timings.after(60 * SECOND)),
    ], clock=Clock.simulated(NINE))
    assert since(net, "Look") == NINE

    async def go() -> None:
        firing = await NetOperations.fire(net, "Turn")
        assert net.place_named("P").tokens == [], "the token left at the launch"
        assert not TransitionStatuses.of_net(net)["Look"].enabling.enabled
        assert (since(net, "Look"), due(net, "Look")) == (None, None), "not enabled while it flies"
        NetOperations.advance(net, by=5 * SECOND)
        gate.set()
        await NetOperations.wait(net, [firing])

    asyncio.run(go())
    assert net.place_named("P").tokens == [1]
    assert (since(net, "Look"), due(net, "Look")) == (at(5), at(65)), "its wait started over at the landing"


def test_the_firings_a_cancelled_run_ends_are_one_change():
    """Two firings each took a token ``Look`` reads; the run is cancelled and both
    put their tokens back in one change: an observer reading as each is told reads
    what was noted before it."""
    async def stuck(x: int) -> int:
        await asyncio.Event().wait()
        return x

    net = NetOperations.build([
        Place("P", int, [1, 2]), Place("Out", int), Place("Seen", int),
        Transition("Hold", stuck, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Out")], auto_concurrency=2),
        Transition("Look", same, inputs=[Arcs.read("x", "P")], outputs=[Arcs.output("y", "Seen")],
                   timing=Timings.after(60 * SECOND)),
    ], clock=Clock.simulated(NINE))
    read: list[object] = []
    NetOperations.observe(
        net, lambda event, _path, _net: read.append(since(net, "Look")) if isinstance(event, Failed) else None,
    )

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=ExecutionMode.CONCURRENT)))
        for _ in range(50):
            await asyncio.sleep(0)
        assert net.place_named("P").tokens == [] and since(net, "Look") is None
        NetOperations.advance(net, by=5 * SECOND)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run

    asyncio.run(go())
    assert read == [None, None], "the first put back is not noted before the second is told"
    assert since(net, "Look") == at(5)


def test_disabled_and_enabled_again_by_two_events_it_starts_again():
    net = waiting([1])
    NetOperations.advance(net, by=5 * SECOND)
    NestedNets.take(net, "In")
    NestedNets.put(net, "In", [7])
    assert since(net) == at(5)


def test_a_transition_that_stays_enabled_keeps_its_start_through_events_that_reach_it():
    net = waiting([1])
    NetOperations.advance(net, by=5 * SECOND)
    NestedNets.put(net, "In", [2, 3])
    NestedNets.take(net, "In")
    assert (since(net), due(net)) == (NINE, at(10))


# --- B3: the due instant is kept until the start or a parameter changes ------------------------------


@pytest.mark.counts_calls
def test_the_due_instant_is_worked_out_when_the_start_or_a_parameter_it_asks_for_changes_and_only_then():
    asked: list[datetime.datetime] = []

    def after_wait(start: datetime.datetime, wait: int) -> datetime.datetime:
        asked.append(start)
        return start + datetime.timedelta(seconds=wait)

    net = NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int),
        Transition("Wait", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   timing=Timings.function(after_wait)),
    ], clock=Clock.simulated(NINE), params={"wait": 30, "other": 0})
    assert (asked, due(net)) == ([NINE], at(30))
    NestedNets.put(net, "In", [2])
    NetParams.set(net, "other", 1)
    for _ in range(3):
        TransitionStatuses.of_net(net)
    assert asked == [NINE], "kept: neither its start nor a parameter it asks for changed"
    NetOperations.advance(net, by=5 * SECOND)
    NetParams.set(net, "wait", 8)
    assert (asked, since(net), due(net)) == ([NINE, NINE], NINE, at(8)), "worked out again from the same start"


# --- B4: what is read ---------------------------------------------------------------------------


def test_an_untimed_transition_has_no_start_and_no_due_instant_and_its_standing_tells_them_for_a_timed_one():
    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Plain", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        Transition("Wait", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], timing=EVERY_TEN),
    ], clock=Clock.simulated(NINE))
    assert (since(net, "Plain"), due(net, "Plain")) == (None, None)
    statuses = TransitionStatuses.of_net(net)
    assert (statuses["Wait"].enabled_since, statuses["Wait"].due, statuses["Wait"].timing_failed) == (NINE, at(10), False)
    assert (statuses["Plain"].enabled_since, statuses["Plain"].due) == (None, None)


# --- B5: what it costs --------------------------------------------------------------------------


@pytest.mark.counts_calls
def test_an_untimed_net_works_nothing_out_at_an_event():
    asked: list[int] = []

    def look(x: int) -> bool:
        asked.append(x)
        return True

    net = NetOperations.build([
        Place("In", int, port=True), Place("Out", int),
        Transition("Plain", same, guard=Guards.function(look), inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.simulated(NINE))
    NestedNets.put(net, "In", [1, 2])
    NestedNets.take(net, "In")
    assert asked == [], "nothing is asked until the net is read or chosen from"


@pytest.mark.counts_calls
def test_a_timed_net_works_out_again_only_its_timed_transitions_an_event_reached_and_keeps_the_answer():
    asked: dict[str, int] = {"A": 0, "B": 0}

    def counted(name: str):
        def guard(x: int) -> bool:
            asked[name] += 1
            return True
        guard.__name__ = f"look_{name}"
        return Guards.function(guard)

    net = NetOperations.build([
        Place("PA", int, [1], port=True), Place("PB", int, [1]), Place("Out", int),
        Transition("A", same, guard=counted("A"), inputs=[Arcs.take("x", "PA")], outputs=[Arcs.output("y", "Out")],
                   timing=EVERY_TEN),
        Transition("B", same, guard=counted("B"), inputs=[Arcs.take("x", "PB")], outputs=[Arcs.output("y", "Out")],
                   timing=EVERY_TEN),
    ], clock=Clock.simulated(NINE))
    before = dict(asked)
    NestedNets.put(net, "PA", [2])
    assert asked["A"] > before["A"], "the event reached A: noted at once"
    assert asked["B"] == before["B"], "nor did it reach B"
    worked = dict(asked)
    TransitionStatuses.of_net(net)
    assert asked == worked, "the reading takes the answers the noting kept"


# --- B6: a net that enters a tree on another clock, and a net given a new clock, start over -----------


def test_a_net_that_enters_a_tree_whose_clock_is_another_starts_every_start_over_at_the_reading_then():
    inner = waiting([1], clock=Clock.simulated(NINE - datetime.timedelta(days=1)))
    assert since(inner) == NINE - datetime.timedelta(days=1)
    outer = NetOperations.build([Place("Dock", Net, nested=True, port=True, stepping="passive")], clock=Clock.simulated(NINE))
    NetOperations.advance(outer, by=4 * SECOND)
    NestedNets.put(outer, "Dock", [inner])
    assert (since(inner), due(inner)) == (at(4), at(10))


def test_a_net_moved_within_its_tree_keeps_its_starts():
    inner = waiting([1])
    outer = NetOperations.build([
        Place("Here", Net, [inner], nested=True, stepping="passive"),
        Place("There", Net, nested=True, stepping="passive"),
        Transition("Move", carry, inputs=[Arcs.take("x", "Here")], outputs=[Arcs.output("y", "There")], inline=True),
    ], clock=Clock.simulated(NINE))
    assert since(inner) == NINE
    NetOperations.advance(outer, by=3 * SECOND)
    asyncio.run(NetOperations.fire(outer, "Move"))
    assert since(inner) == NINE, "the same clock: nothing starts over"


def test_a_net_given_a_new_clock_starts_every_start_over_at_its_reading():
    net = waiting([1])
    NetOperations.advance(net, by=4 * SECOND)
    NetOperations.set_clock(net, Clock.simulated(NINE + datetime.timedelta(hours=1)))
    assert (since(net), due(net)) == (at(3600), at(3610))


def test_a_net_that_leaves_its_tree_keeps_its_starts_on_its_copy_of_the_clock():
    inner = waiting([1])
    outer = NetOperations.build(
        [Place("Dock", Net, [inner], nested=True, port=True, stepping="passive")], clock=Clock.simulated(NINE),
    )
    NetOperations.advance(outer, by=3 * SECOND)
    [taken] = NestedNets.take(outer, "Dock")
    assert taken is inner
    NetOperations.advance(outer, by=SECOND)  # it is given its copy of the clock now
    assert (since(inner), NetOperations.now(inner)) == (NINE, at(3))


def test_a_copy_and_a_pickle_start_every_start_over_at_the_reading_of_their_copy_of_the_clock():
    net = waiting([1])
    NetOperations.advance(net, by=5 * SECOND)
    for made in (copy.deepcopy(net), pickle.loads(pickle.dumps(net))):
        assert (since(made), due(made)) == (at(5), at(10)), "a net made: noted at its reading"
    assert since(net) == NINE


# --- B7: a save keeps no start -------------------------------------------------------------------


def test_a_restored_net_starts_every_start_at_the_reading_at_the_restore():
    source = ManualTime(NINE)

    def factory() -> Net:
        return waiting([1], clock=Clock.real(source))

    Templates.register("Waiting", factory)
    try:
        net = Templates.build("Waiting")
        assert since(net) == NINE
        source.move_on(5 * SECOND)
        restored = NetJson.restore(NetJson.save(net))
        assert (since(restored), due(restored)) == (at(5), at(10))
        assert since(net) == NINE
    finally:
        Templates.forget("Waiting")
