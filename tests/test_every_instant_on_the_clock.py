"""Every instant a net tells is on the clock of its tree: when a firing was reserved
and when it launched, in its events, in the firings reserved and in flight, on the
handle a ``fire`` hands back, in the summary of a tree and on an abandoned function;
and a transition function learns the instant of its launch from its firing
(``FiringInfo.launched_at``). Nothing orders by instant alone, since on a clock that
stands still many firings share one: among equal instants, by firing id within a net and
by the order the tree is walked across nets. Real time stays what the real-time limit
counts and a transition function's duration is measured in
(``test_the_source_of_real_time.py``)."""

import asyncio
import datetime
import threading

from petritype import (
    Arcs, Clock, FiringInfo, Launched, ManualTime, Net, NetOperations, Place, Reserved, SubnetPlace, Transition,
)
from petritype.core.net_components import AbandonedFunctions

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
MINUTE = datetime.timedelta(minutes=1)


class Gate:
    """Transition functions on threads that note their firing's launch instant, then
    wait until the test opens the gate."""

    def __init__(self) -> None:
        self.entered = threading.Semaphore(0)
        self.open = threading.Event()
        self.launched: list[datetime.datetime] = []

    def function(self, x: int, firing: FiringInfo) -> int:
        self.launched.append(firing.launched_at)
        self.entered.release()
        assert self.open.wait(5), "the test never opened the gate"
        return x

    async def entered_by(self, count: int) -> None:
        for _ in range(count):
            assert await asyncio.to_thread(self.entered.acquire, True, 5)


def work(function, clock: Clock, tokens=(1,), **transition) -> Net:
    return NetOperations.build([
        Place("In", int, list(tokens)), Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **transition),
    ], clock=clock, record_events=True)


async def land_all(net: Net, gate: Gate) -> None:
    gate.open.set()
    while NetOperations.firings_in_flight(net):
        await asyncio.wait_for(NetOperations.until_returned(net), 5)
        await NetOperations.catch_up(net)


# --- C1, C2: reserved and launched on the clock, wherever told ----------------------------------


def test_a_reservation_and_its_launch_are_told_at_their_instants_on_the_clock():
    gate = Gate()
    net = work(gate.function, Clock.simulated(NINE), waits_for_launch=True)

    async def go():
        handle = await NetOperations.fire(net, "Work")
        assert handle.reserved_at == NINE
        [reserved] = NetOperations.firings_reserved(net)
        assert reserved.reserved_at == NINE
        NetOperations.advance(net, by=MINUTE)
        await NetOperations.launch(net, "Work")
        await gate.entered_by(1)
        [flying] = NetOperations.firings_in_flight(net)
        assert flying.launched_at == NINE + MINUTE
        summary = NetOperations.in_flight_summary(net)
        assert summary.longest is not None and summary.longest.launched_at == NINE + MINUTE
        await land_all(net, gate)

    asyncio.run(go())
    assert gate.launched == [NINE + MINUTE], "a transition function is handed the instant of its launch"
    told = [event for event in net.drain_events() if isinstance(event, (Reserved, Launched))]
    assert [event.reserved_at if isinstance(event, Reserved) else event.launched_at for event in told] == [
        NINE, NINE + MINUTE,
    ]


def test_a_firing_launched_as_it_is_chosen_is_reserved_and_launched_at_one_instant_on_a_clock_that_moves():
    source = ManualTime(NINE)
    gate = Gate()
    net = work(gate.function, Clock.simulated(NINE, rate=60, source=source), tokens=(1, 2), auto_concurrency=2)

    async def go():
        source.move_on(datetime.timedelta(seconds=2))
        await NetOperations.fire(net, "Work", threads=4)
        source.move_on(datetime.timedelta(seconds=1))
        await NetOperations.fire(net, "Work", threads=4)
        await gate.entered_by(2)
        assert [flight.launched_at for flight in NetOperations.firings_in_flight(net)] == [
            NINE + 2 * MINUTE, NINE + 3 * MINUTE,
        ]
        await land_all(net, gate)

    asyncio.run(go())
    assert sorted(gate.launched) == [NINE + 2 * MINUTE, NINE + 3 * MINUTE]
    launched = [event for event in net.drain_events() if isinstance(event, Launched)]
    assert [event.launched_at for event in launched] == [NINE + 2 * MINUTE, NINE + 3 * MINUTE]


def test_an_abandoned_function_tells_its_launch_on_the_clock():
    source = ManualTime(NINE)
    gate = Gate()
    net = work(gate.function, Clock.simulated(NINE + MINUTE, source=source), real_time_limit=5)

    async def go():
        await NetOperations.fire(net, "Work")
        await gate.entered_by(1)
        source.move_on(datetime.timedelta(seconds=6))
        await NetOperations.catch_up(net)
        [record] = AbandonedFunctions.of(net)
        gate.open.set()
        await AbandonedFunctions.returned(record)
        await NetOperations.catch_up(net)
        return record

    record = asyncio.run(go())
    assert (record.kind, record.launched_at) == ("timed_out", NINE + MINUTE), "the clock stood still; real time passed"


def test_a_net_inside_tells_its_instants_on_the_clock_of_the_outermost_net():
    gate = Gate()
    inner = work(gate.function, Clock.simulated(NINE - datetime.timedelta(days=1)))
    outer = NetOperations.build([SubnetPlace("Level", inner)], clock=Clock.simulated(NINE))

    async def go():
        NetOperations.advance(outer, by=MINUTE)
        await NetOperations.fire(inner, "Work")
        await gate.entered_by(1)
        [flying] = NetOperations.firings_in_flight(inner)
        summary = NetOperations.in_flight_summary(outer)
        assert flying.launched_at == NINE + MINUTE
        assert summary.longest is not None and summary.longest.launched_at == NINE + MINUTE
        await land_all(inner, gate)

    asyncio.run(go())
    assert gate.launched == [NINE + MINUTE]


# --- C3: nothing orders by instant alone --------------------------------------------------------


def test_the_longest_firing_among_equal_instants_is_the_first_by_firing_id():
    gate = Gate()
    net = work(gate.function, Clock.simulated(NINE), tokens=(1, 2, 3), auto_concurrency=3)

    async def go():
        await NetOperations.step(net, threads=4)
        await gate.entered_by(3)
        assert {flight.launched_at for flight in NetOperations.firings_in_flight(net)} == {NINE}
        summary = NetOperations.in_flight_summary(net)
        assert summary.longest is not None and summary.longest.firing == 1
        await land_all(net, gate)

    asyncio.run(go())


def test_the_longest_firing_among_equal_instants_across_nets_is_the_first_the_tree_walk_meets():
    """The firing inside launched first, at the same instant: the walk meets the net
    around first, so its firing is the longest."""
    inner_gate, outer_gate = Gate(), Gate()
    inner = work(inner_gate.function, Clock.real())
    outer = NetOperations.build([
        Place("Shelf", Net, [inner], nested=True, stepping="passive"), Place("In", int, [1]), Place("Out", int),
        Transition("Work", outer_gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.simulated(NINE))

    async def go():
        await NetOperations.fire(inner, "Work", threads=4)
        await NetOperations.fire(outer, "Work", threads=4)
        await inner_gate.entered_by(1)
        await outer_gate.entered_by(1)
        longest = NetOperations.in_flight_summary(outer).longest
        assert longest is not None and (longest.net, longest.firing, longest.launched_at) == (outer, 1, NINE)
        await NetOperations.cancel_in_flight(outer)
        inner_gate.open.set()
        outer_gate.open.set()

    asyncio.run(go())
