"""The two tests of the rules of a net's clock that both libraries have, in the same
words: a net that never catches up, and a transition function slower than its
cadence. Each runs on a clock that moves: the real clock, or a simulated clock at
rate 1, each over a source of real time the test moves by hand (``ManualTime``), so
no test here sleeps. Each ``step`` is one look of the engine. A late timed
transition fires once, the earliest due first; its firing tells when it was due
beside when it launched; its next wait starts from the instant it was chosen, so a
cadence is back on its grid and the times missed are not made up. A transition that
is not enabled while its transition function runs is never due, so the grid points
that pass meanwhile are not late."""

import asyncio
import collections
import datetime
from typing import Callable, NamedTuple

import pytest

from petritype import (
    Arcs, Clock, Firing, FiringInfo, Launched, ManualTime, Net, NetOperations, Place, Timings, Transition,
    TransitionStatuses,
)

UTC = datetime.timezone.utc
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=UTC)
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
NOTHING = datetime.timedelta(0)

PING_EVERY = 10 * SECOND
TICK_EVERY = 60 * SECOND
TICK_FROM = NINE + 7 * SECOND
LOOK_EVERY = 25 * SECOND
FUNCTION_TAKES = 25 * SECOND

CLOCKS: dict[str, Callable[[ManualTime], Clock]] = {
    "simulated at rate 1": lambda source: Clock.simulated(NINE, rate=1, source=source),
    "real": lambda source: Clock.real(source),
}


def first_grid_point_after(
    instant: datetime.datetime, length: datetime.timedelta, anchor: datetime.datetime = EPOCH,
) -> datetime.datetime:
    """The first instant strictly after ``instant`` a whole number of ``length`` from ``anchor``."""
    return anchor + ((instant - anchor) // length + 1) * length


def on_the_grid(instant: datetime.datetime, length: datetime.timedelta, anchor: datetime.datetime = EPOCH) -> bool:
    return (instant - anchor) % length == NOTHING


class Look(NamedTuple):
    """One step: the clock's reading when it was taken, the firings it handed back, and
    the ``Launched`` events it recorded, in the order launched."""

    at: datetime.datetime
    fired: list[Firing]
    launched: list[Launched]

    def of(self, transition: str) -> list[Launched]:
        return [event for event in self.launched if event.transition == transition]


async def look(net: Net) -> Look:
    """One step of ``net``, with what it launched."""
    at = NetOperations.now(net)
    fired = await NetOperations.step(net)
    launched = [event for event in net.drain_events() if isinstance(event, Launched)]
    assert [(f.id, f.transition, f.due_at) for f in fired] == [(e.firing, e.transition, e.due_at) for e in launched], (
        "the step hands back the firings its events tell, in the order launched"
    )
    assert all(event.launched_at == at for event in launched), "a step launches at the clock's reading"
    return Look(at, fired, launched)


# --- A net that never catches up -------------------------------------------------------------------


def put_back_ping(x: int) -> int:
    return x


def put_back_tick(x: int) -> int:
    return x


def ping_and_tick(clock: Clock) -> Net:
    return NetOperations.build([
        Place("Pings", int, [1]), Place("Ticks", int, [1]),
        Transition("Ping", put_back_ping, inputs=[Arcs.take("x", "Pings")], outputs=[Arcs.output("y", "Pings")],
                   inline=True, timing=Timings.every(PING_EVERY)),
        Transition("Tick", put_back_tick, inputs=[Arcs.take("x", "Ticks")], outputs=[Arcs.output("y", "Ticks")],
                   inline=True, timing=Timings.every(TICK_EVERY, anchor=TICK_FROM)),
    ], clock=clock, record_events=True)


def holds_one_due_time_each_and_nothing_more(net: Net, when: str) -> dict:
    """Outcome 5 at one moment: one due time for each transition, after the clock's
    reading; nothing in flight or reserved; nothing firable, so nothing waits to be
    made up. Hands back what the net holds, to compare two moments."""
    now = NetOperations.now(net)
    dues = {name: NetOperations.due(net, name) for name in ("Ping", "Tick")}
    for name, due in dues.items():
        assert due is not None and due > now, f"5: {when}, {name} has one due time, after the clock's reading"
    assert NetOperations.next_due(net) == min(due for due in dues.values() if due is not None), (
        f"5: {when}, nothing is due before the two"
    )
    assert NetOperations.firings_in_flight(net) == (), f"5: {when}, nothing is in flight"
    assert NetOperations.firings_reserved(net) == (), f"5: {when}, nothing is reserved"
    statuses = TransitionStatuses.of_net(net)
    firable = sorted(name for name, status in statuses.items() if status.firable)
    assert firable == [], f"5: {when}, nothing is firable: nothing waits to be made up"
    return {
        "due times": {name: due is not None for name, due in dues.items()},
        "in flight": len(NetOperations.firings_in_flight(net)),
        "reserved": len(NetOperations.firings_reserved(net)),
        "firable": firable,
        "tokens": {place: len(net.place(place).tokens) for place in ("Pings", "Ticks")},
    }


@pytest.mark.parametrize("kind", list(CLOCKS))
def test_a_net_that_never_catches_up(kind):
    """Given ``Ping``, timed every 10 seconds, and ``Tick``, timed every 60 seconds from
    7 seconds past, so the two are never due together; transition functions that return
    at once; a clock starting at 09:00:00.
    When, 100 times, the test moves time on by 25 seconds and steps.
    Then:
    1. each step launches ``Ping`` once: 100 firings, where the ideal clock would have
       had 250;
    2. every firing of ``Ping`` is late, by less than 25 seconds, and no later at the
       end than at the start;
    3. each tells a due time on the 10-second grid, the first after its previous launch;
    4. where ``Ping`` and ``Tick`` are both late, the earlier due launches first, and
       ``Tick`` is never passed over;
    5. the net holds no more at the end than after the first step: one due time for
       each transition, nothing in flight, nothing waiting to be made up.
    And when the test then moves time on 10 seconds at a time for 10 steps, every
    ``Ping`` is on time from the first: the net is back on the ideal clock, and nothing
    is made up."""
    source = ManualTime(NINE)
    net = ping_and_tick(CLOCKS[kind](source))

    async def go() -> tuple[list[Look], dict, dict, list[Look]]:
        looks: list[Look] = []
        after_first: dict = {}
        for n in range(100):
            source.move_on(LOOK_EVERY)
            looks.append(await look(net))
            if n == 0:
                after_first = holds_one_due_time_each_and_nothing_more(net, "after the first step")
        at_end = holds_one_due_time_each_and_nothing_more(net, "at the end")
        again: list[Look] = []
        for _ in range(10):
            source.move_on(PING_EVERY)
            again.append(await look(net))
        return looks, after_first, at_end, again

    looks, after_first, at_end, again = asyncio.run(go())
    end = looks[-1].at

    # 1: each step launches Ping once, where the ideal clock would have had 250.
    assert all(len(each.of("Ping")) == 1 for each in looks), "1: each step launches Ping once"
    pings = [each.of("Ping")[0] for each in looks]
    assert len(pings) == 100, "1: 100 firings of Ping"
    assert end == NINE + 100 * LOOK_EVERY, "1: the clock read 25 seconds later at each step"
    assert (end - NINE) // PING_EVERY == 250, "1: the ideal clock would have had 250 firings of Ping"

    # 2: every Ping is late, by less than 25 seconds, and no later at the end than at the start.
    lateness = [ping.launched_at - ping.due_at for ping in pings if ping.due_at is not None]
    assert len(lateness) == 100, "2: every firing of Ping tells when it was due"
    assert all(late > NOTHING for late in lateness), "2: every firing of Ping is late"
    assert all(late < LOOK_EVERY for late in lateness), "2: every firing of Ping is late by less than 25 seconds"
    # The lateness alternates 15 s and 20 s, so "at the start" and "at the end" are each
    # read over one cycle of the pattern: the first two steps and the last two.
    assert max(lateness[-2:]) <= max(lateness[:2]), "2: no later at the end than at the start"

    # 3: each tells a due time on the 10-second grid, the first after its previous launch;
    # the first Ping's start is 09:00:00, the instant the net was made.
    previous = NINE
    for ping in pings:
        assert ping.due_at is not None and on_the_grid(ping.due_at, PING_EVERY), (
            "3: each Ping tells a due time on the 10-second grid"
        )
        assert ping.due_at == first_grid_point_after(previous, PING_EVERY), (
            "3: each Ping's due time is the first grid point after its previous launch"
        )
        previous = ping.launched_at

    # 4: where both are late, the earlier due launches first; Tick is never passed over.
    assert all(len(each.of("Tick")) <= 1 for each in looks), "4: a step launches Tick at most once"
    both = [each for each in looks if each.of("Tick")]
    assert both, "4: some steps launch both"
    first_launched = []
    for each in both:
        ping, tick = each.of("Ping")[0], each.of("Tick")[0]
        assert ping.due_at is not None and tick.due_at is not None, "4: both tell when they were due"
        assert ping.due_at != tick.due_at, "4: the two are never due together"
        assert ping.launched_at > ping.due_at and tick.launched_at > tick.due_at, "4: where both are late"
        earlier = "Tick" if tick.due_at < ping.due_at else "Ping"
        assert [event.transition for event in each.launched] == [earlier, "Ping" if earlier == "Tick" else "Tick"], (
            "4: the earlier due launches first"
        )
        first_launched.append(earlier)
    assert set(first_launched) == {"Ping", "Tick"}, "4: each of the two is the earlier due in some step"
    ticks = [each.of("Tick")[0] for each in both]
    previous = NINE
    for tick in ticks:
        assert tick.due_at == first_grid_point_after(previous, TICK_EVERY, TICK_FROM), (
            "4: each Tick is due at the first point of its grid after its previous launch"
        )
        assert tick.launched_at - tick.due_at < LOOK_EVERY, "4: each Tick launches at the first step after it is due"
        previous = tick.launched_at
    tick_grid = [TICK_FROM + k * TICK_EVERY for k in range((end - TICK_FROM) // TICK_EVERY + 1)]
    assert [tick.due_at for tick in ticks] == tick_grid, (
        "4: Tick is never passed over: every point of its grid up to the end is launched"
    )

    # 5: the net holds no more at the end than after the first step.
    assert at_end == after_first, "5: the net holds no more at the end than after the first step"

    # And: 10 seconds at a time for 10 steps, every Ping is on time from the first.
    assert all(len(each.of("Ping")) == 1 for each in again), "And: nothing is made up: one Ping in each step"
    assert all(len(each.of("Tick")) <= 1 for each in again), "And: nothing is made up: at most one Tick in each step"
    on_time = [each.of("Ping")[0] for each in again]
    assert all(ping.due_at == ping.launched_at for ping in on_time), "And: every Ping is on time from the first"
    assert [ping.due_at for ping in on_time] == [end + k * PING_EVERY for k in range(1, 11)], (
        "And: the net is back on the ideal clock: every grid point from the first is kept"
    )


# --- A transition function slower than its cadence -------------------------------------------------


def slow_ping(auto_concurrency: int, clock: Clock, gates: dict[int, asyncio.Event]) -> Net:
    """``Ping``, timed every 10 seconds, its transition function held open by the gate
    of its firing. It takes and puts back one of five tokens, more than its
    auto-concurrency, so only its auto-concurrency bounds its firings."""

    async def ping(x: int, firing: FiringInfo) -> int:
        await gates[firing.id].wait()
        return x

    return NetOperations.build([
        Place("Ready", int, [1, 2, 3, 4, 5]),
        Transition("Ping", ping, inputs=[Arcs.take("x", "Ready")], outputs=[Arcs.output("y", "Ready")],
                   auto_concurrency=auto_concurrency, timing=Timings.every(PING_EVERY)),
    ], clock=clock, record_events=True)


def launches_one_ping_on_time(each: Look, when: str) -> Launched:
    assert [event.transition for event in each.launched] == ["Ping"], f"{when}: the step launches one Ping"
    ping = each.launched[0]
    assert ping.due_at == ping.launched_at, f"{when}: the Ping launches at its own due time, on time"
    return ping


@pytest.mark.parametrize("kind", list(CLOCKS))
def test_a_transition_function_slower_than_its_cadence(kind):
    """Given ``Ping``, timed every 10 seconds, auto-concurrency 1, its transition
    function held open by a gate.
    When, repeatedly, time moves to the due time, the net steps, time moves on 25
    seconds, and the gate opens.
    Then each firing launches at its own due time, 30 seconds after the last. Two grid
    points in three pass while it is in flight and were never due, since the transition
    was not enabled; nothing is called late and nothing piles up. With auto-concurrency
    3 the same net keeps every grid point."""
    source = ManualTime(NINE)
    gates: dict[int, asyncio.Event] = collections.defaultdict(asyncio.Event)
    net = slow_ping(1, CLOCKS[kind](source), gates)

    async def go() -> list[Look]:
        looks: list[Look] = []
        for _ in range(6):
            due = NetOperations.due(net, "Ping")
            assert due is not None, "between its firings Ping is enabled and due at an instant"
            source.move_on(due - NetOperations.now(net))
            each = await look(net)
            launches_one_ping_on_time(each, "auto-concurrency 1")
            looks.append(each)
            source.move_on(FUNCTION_TAKES)
            assert NetOperations.enabled_since(net, "Ping") is None and NetOperations.due(net, "Ping") is None, (
                "while its firing is in flight Ping is not enabled, so the grid points that pass are never due"
            )
            assert not TransitionStatuses.of_net(net)["Ping"].firable, "while its firing is in flight Ping is not firable"
            gates[each.fired[0].id].set()
            outcome = (await NetOperations.wait(net, each.fired))[0]
            assert outcome is not None and outcome.landed, "the gate opens and the firing lands"
        return looks

    looks = asyncio.run(go())
    pings = [each.launched[0] for each in looks]
    launched = [ping.launched_at for ping in pings]
    # It lands 25 s after its launch, and is due at the first grid point after that:
    # 30 s after its launch, which is on the grid.
    assert [later - earlier for earlier, later in zip(launched, launched[1:])] == [30 * SECOND] * 5, (
        "each firing launches 30 seconds after the last"
    )
    assert all(ping.due_at == ping.launched_at for ping in pings), "nothing is called late"
    grid = [launched[0] + k * PING_EVERY for k in range((launched[-1] - launched[0]) // PING_EVERY + 1)]
    never_due = [point for point in grid if point not in {ping.due_at for ping in pings}]
    assert len(never_due) == 2 * (len(pings) - 1), (
        "two grid points in three pass while it is in flight and were never due"
    )
    assert all(len(each.fired) == 1 for each in looks), "nothing piles up: one firing in each step"
    assert NetOperations.firings_in_flight(net) == () and NetOperations.firings_reserved(net) == (), (
        "nothing piles up: nothing is in flight or reserved at the end"
    )
    due = NetOperations.due(net, "Ping")
    assert due is not None and due > NetOperations.now(net), "nothing piles up: one due time, after the reading"

    # With auto-concurrency 3 the same net keeps every grid point: time moves to each due
    # instant in turn, the net steps, and each firing's gate opens 25 s after its launch,
    # those whose gate opens first landing before time moves on.
    source3 = ManualTime(NINE)
    gates3: dict[int, asyncio.Event] = collections.defaultdict(asyncio.Event)
    net3 = slow_ping(3, CLOCKS[kind](source3), gates3)

    async def go3() -> tuple[list[Look], int]:
        looks3: list[Look] = []
        flying: list[tuple[datetime.datetime, Firing]] = []
        most_in_flight = 0
        while len(looks3) < 9:
            due = NetOperations.due(net3, "Ping")
            opens = flying[0][0] if flying else None
            if due is not None and (opens is None or due < opens):
                source3.move_on(due - NetOperations.now(net3))
                each = await look(net3)
                launches_one_ping_on_time(each, "auto-concurrency 3")
                looks3.append(each)
                flying.append((each.at + FUNCTION_TAKES, each.fired[0]))
                most_in_flight = max(most_in_flight, len(NetOperations.firings_in_flight(net3)))
            else:
                assert opens is not None, "Ping is due or a firing of it is in flight"
                source3.move_on(opens - NetOperations.now(net3))
                _, firing = flying.pop(0)
                gates3[firing.id].set()
                outcome = (await NetOperations.wait(net3, [firing]))[0]
                assert outcome is not None and outcome.landed, "the gate opens and the firing lands"
        for _, firing in flying:
            gates3[firing.id].set()
        await NetOperations.wait(net3, [firing for _, firing in flying])
        return looks3, most_in_flight

    looks3, most_in_flight = asyncio.run(go3())
    pings3 = [each.launched[0] for each in looks3]
    launched3 = [ping.launched_at for ping in pings3]
    assert [later - earlier for earlier, later in zip(launched3, launched3[1:])] == [PING_EVERY] * 8, (
        "with auto-concurrency 3 consecutive launches are 10 seconds apart"
    )
    assert all(ping.due_at == ping.launched_at for ping in pings3), "with auto-concurrency 3 every launch is on time"
    assert most_in_flight == 3, "with auto-concurrency 3 at most 3 firings are in flight at once, and 3 are"
    assert [ping.due_at for ping in pings3] == [NINE + k * PING_EVERY for k in range(1, 10)], (
        "with auto-concurrency 3 the net keeps every grid point from the first to the last"
    )
