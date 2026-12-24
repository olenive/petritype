"""What a net tells of its firings in flight, so that a reader that joins at any
moment can draw every firing, every token a firing holds and why a transition waits,
working none of it out itself (PROTOCOL.md §5.2, §5.3, §7.1).

- ``NetOperations.firings_in_flight``: each firing in flight with its id, transition,
  launch time, the one its ``Launched`` carries, and every token it took or reads,
  the value of each.
- ``NetOperations.token_held_by``: the firings that hold a token, a firing in flight
  that reads it or an abandoned function that keeps it, of either net at a port, each
  a ``Holder`` as ``net_held_by`` gives it.
- ``NetOperations.net_held_by``: the firings that hold a net a token carries, an
  abandoned function that keeps the token among them, of either net at a port; and a
  write into a held net is refused naming each of them.
- Holders are listed oldest launched first, then the firing of the net nearer the
  outermost net, then by firing id.
- ``TransitionStatus.outranked_by`` and ``priority_failed``: what holds an enabled
  transition back by priority, the one the ``OutrankedError`` refusal names.
- ``Failed.abandoned``, and the record of an abandoned function with its ``kind`` and
  ``launched_at``.
- The ``Added`` and ``Removed`` of a transition function's write into a net its token
  carries name the firing.
- An abandoned function's return is told by the next call on its net, never by
  itself; and ``until_returned`` does not end over and over for a net its step passes
  over.
- ``NetOperations.in_flight_summary``: the firings in flight and the abandoned
  functions of a tree, and the firing launched earliest, for the heartbeat.

Every transition function that matters to an order waits on a gate the test opens.
"""

import asyncio
import datetime
import threading
from typing import Optional

import pytest

from petritype import (
    Arcs, Clock, ManualTime, Net, NetOperations, PassOn, Place, Priorities, SubnetPlace, Timings, Transition,
    TransitionStatuses,
)
from petritype.core.events import (
    Added, Failed, FunctionReturned, Launched, LaunchedToken, Nested, PathStep, Port, Removed,
)
from petritype.core.net_components import (
    AbandonedFunctions,
    ExternalState,
    FiringInFlight,
    HeldByFiringError,
    SubnetHeldError,
    Holder,
    NestedNets,
    OutrankedError,
    Outranker,
    UnknownTransitionError,
)

# An instant for a clock built to tell, standing still or on a source moved by hand.
ONE_INSTANT = datetime.datetime(2026, 12, 8, 12, 0, tzinfo=datetime.timezone.utc)


class Gate:
    """A transition function on a thread that waits until the test opens the gate."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def function(self, parcel: int, rate: str) -> int:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return parcel

    def take(self, x: Net) -> Net:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return x

    def read(self, x: Net) -> int:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return 1


def sorting(gate: Gate, clock: Optional[Clock] = None, **settings) -> Net:
    """``Sort`` takes a parcel and reads the rates; it may launch twice at once."""
    return NetOperations.build([
        Place("Parcels", int, [1, 2]), Place("Rates", str, ["r"]), Place("Out", int),
        Transition("Sort", gate.function, inputs=[Arcs.take("parcel", "Parcels"), Arcs.read("rate", "Rates")],
                   outputs=[Arcs.output("y", "Out")], auto_concurrency=2, **settings),
    ], record_events=True, clock=clock)


async def told_returned(net: Net) -> list:
    """Await the return of each function abandoned in ``net``, then make the call on
    the net that tells it; the ``FunctionReturned`` it recorded."""
    for record in AbandonedFunctions.of(net):
        await AbandonedFunctions.returned(record)
    await NetOperations.catch_up(net)
    return [event for event in net.drain_events() if isinstance(event, FunctionReturned)]


# --- firings in flight ---------------------------------------------------------------------


def test_the_firings_in_flight_are_listed_with_their_tokens_and_launch_time():
    gate = Gate()
    net = sorting(gate, Clock.simulated(ONE_INSTANT))

    async def go():
        assert NetOperations.firings_in_flight(net) == ()
        await NetOperations.step(net, threads=4)
        first, second = NetOperations.firings_in_flight(net)
        assert isinstance(first, FiringInFlight)
        assert (first.firing, first.transition, second.firing) == (1, "Sort", 2), "oldest first"
        assert first.launched_at.tzinfo is not None and first.launched_at == second.launched_at == ONE_INSTANT, (
            "launched at the reading of the net's clock"
        )
        rates_id = net.place("Rates").token_ids[0]
        assert first.tokens == (
            LaunchedToken("parcel", "Parcels", 1, "take"), LaunchedToken("rate", "Rates", rates_id, "read"),
        ), "each token as its launch lists it"
        assert first.values == (1, "r"), "a token taken is read through its entry"
        assert second.values == (2, "r")
        launched = [event for event in net.drain_events() if isinstance(event, Launched)]
        assert [(event.firing, event.launched_at) for event in launched] == [
            (first.firing, first.launched_at), (second.firing, second.launched_at),
        ], "a firing's Launched carries the time it is listed with"
        assert net.place("Parcels").tokens == [], "a token taken is in no place"
        gate.open.set()
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)
        assert sorted(net.place("Out").tokens) == [1, 2], (
            "both land; no order is promised between two firings of one transition in flight at once"
        )

    asyncio.run(go())


def test_a_firing_whose_function_was_abandoned_is_not_in_flight_but_abandoned_with_why_and_since_when():
    gate = Gate()
    net = sorting(gate)

    async def go():
        [handle] = [await NetOperations.fire(net, threads=4)]
        assert handle is not None
        [flying] = NetOperations.firings_in_flight(net)
        await asyncio.to_thread(gate.entered.wait, 5)
        await NetOperations.cancel_in_flight(net)
        assert NetOperations.firings_in_flight(net) == ()
        [record] = AbandonedFunctions.of(net)
        assert (record.firing, record.kind, record.launched_at) == (1, "cancelled", flying.launched_at)
        gate.open.set()
        assert await told_returned(net) == [FunctionReturned(firing=1, transition="Sort")]

    asyncio.run(go())


def test_a_timed_out_firing_whose_function_runs_on_is_failed_abandoned_and_recorded_as_timed_out():
    gate = Gate()
    source = ManualTime(ONE_INSTANT)
    net = sorting(gate, Clock.real(source), real_time_limit=30)

    async def go():
        handle = await NetOperations.fire(net, threads=4)
        assert handle is not None
        assert await asyncio.to_thread(gate.entered.wait, 5), "the transition function began"
        source.move_on(datetime.timedelta(seconds=31))
        [outcome] = await NetOperations.wait(net, [handle])
        assert outcome.kind == "timed_out"
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert failed.abandoned is True
        [record] = AbandonedFunctions.of(net)
        assert record.kind == "timed_out" and record.launched_at is not None
        assert "abandoned" in str(outcome.error.__cause__), "the time-out's words say the function was abandoned"
        gate.open.set()
        await told_returned(net)

    asyncio.run(go())


def test_a_failure_that_leaves_nothing_running_is_not_abandoned():
    def fails(parcel: int, rate: str) -> int:
        raise ValueError("cracked")

    net = NetOperations.build([
        Place("Parcels", int, [1]), Place("Rates", str, ["r"]), Place("Out", int),
        Transition("Sort", fails, inputs=[Arcs.take("parcel", "Parcels"), Arcs.read("rate", "Rates")],
                   outputs=[Arcs.output("y", "Out")]),
    ], record_events=True)

    async def go():
        await NetOperations.fire(net, wait=True, threads=4)
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert failed.kind == "transition_function" and failed.abandoned is False
        assert AbandonedFunctions.of(net) == ()

    asyncio.run(go())


# --- the tokens a firing holds -------------------------------------------------------------


def test_a_token_read_is_held_by_each_reader_oldest_first_and_free_once_they_land():
    gate = Gate()
    net = sorting(gate)

    async def go():
        rates_id = net.place("Rates").token_ids[0]
        assert NetOperations.token_held_by(net, "Rates", rates_id) == ()
        await NetOperations.step(net, threads=4)
        held = NetOperations.token_held_by(net, "Rates", rates_id)
        assert held == (Holder(1, "Sort", net), Holder(2, "Sort", net)), "readers share a token"
        assert all(holder.net is net for holder in held)
        gate.open.set()
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)
        assert NetOperations.token_held_by(net, "Rates", rates_id) == ()
        with pytest.raises(KeyError):
            NetOperations.token_held_by(net, "Nowhere", rates_id)

    asyncio.run(go())


def test_an_abandoned_function_holds_what_it_read_and_what_it_took_until_its_return_is_told():
    gate = Gate()
    net = sorting(gate)

    async def go():
        rates_id = net.place("Rates").token_ids[0]
        await NetOperations.fire(net, threads=4)
        await asyncio.to_thread(gate.entered.wait, 5)
        await NetOperations.cancel_in_flight(net)
        parcel_id = net.place("Parcels").token_ids[0]
        assert net.place("Parcels").tokens == [1, 2], "the parcel is back"
        assert NetOperations.token_held_by(net, "Rates", rates_id) == (Holder(1, "Sort", net),)
        assert NetOperations.token_held_by(net, "Parcels", parcel_id) == (Holder(1, "Sort", net),), "put back and kept"
        assert NetOperations.token_held_by(net, "Parcels", net.place("Parcels").token_ids[1]) == ()
        gate.open.set()
        await told_returned(net)
        assert NetOperations.token_held_by(net, "Rates", rates_id) == ()
        assert NetOperations.token_held_by(net, "Parcels", parcel_id) == ()

    asyncio.run(go())


def test_a_port_token_is_held_by_the_firings_of_both_nets_at_the_port_whichever_is_asked():
    inner, outer = Gate(), Gate()

    def peek(x: str) -> int:
        return inner.function(1, x)

    def look(x: str) -> int:
        return outer.function(2, x)

    net = NetOperations.build([
        SubnetPlace("Level", NetOperations.build([
            Place("Lobby", str, ["key"], port=True), Place("Seen", int),
            Transition("Peek", peek, inputs=[Arcs.read("x", "Lobby")], outputs=[Arcs.output("y", "Seen")]),
        ])),
        Place("Out", int),
        Transition("Look", look, inputs=[Arcs.read("x", Port("Level", "Lobby"))], outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.real(source := ManualTime(ONE_INSTANT)))
    level = net.subnet("Level")
    assert level is not None
    [key_id] = level.place("Lobby").token_ids

    async def go():
        await NetOperations.fire(level, "Peek", threads=4)
        await asyncio.to_thread(inner.entered.wait, 5)
        source.move_on(datetime.timedelta(milliseconds=1))  # launched a millisecond later
        await NetOperations.fire(net, "Look", threads=4)
        await asyncio.to_thread(outer.entered.wait, 5)
        from_inside = NetOperations.token_held_by(level, "Lobby", key_id)
        from_around = NetOperations.token_held_by(net, Port("Level", "Lobby"), key_id)
        assert from_inside == from_around == (Holder(1, "Peek", level), Holder(1, "Look", net)), "oldest first"
        assert all(held.net is each for pair in (from_inside, from_around) for held, each in zip(pair, (level, net)))
        inner.open.set()
        outer.open.set()
        while NetOperations.firings_in_flight(net) or NetOperations.firings_in_flight(level):
            await asyncio.wait_for(NetOperations.until_returned(net), 5)
            await NetOperations.catch_up(net)
            await NetOperations.catch_up(level)
        assert NetOperations.token_held_by(level, "Lobby", key_id) == ()

    asyncio.run(go())


# --- the nets a firing holds ---------------------------------------------------------------


def cargo() -> Net:
    """A net with a place of its own and a subnet."""
    return NetOperations.build([
        Place("Hold", int, [7]),
        SubnetPlace("Engine", NetOperations.build([Place("Fuel", int, [1], port=True)])),
    ])


def depot(gate: Gate, outer: Net, read: Net) -> Net:
    """``Load`` takes a crate that carries ``outer``, which carries a net of its own;
    ``Inspect`` reads a crate that carries ``read``."""
    return NetOperations.build([
        Place("Crates", Net, [outer], nested=True), Place("Shelf", Net, [read], nested=True),
        Place("Loaded", Net, nested=True), Place("Seen", int),
        Transition("Load", gate.take, inputs=[Arcs.take("x", "Crates")], outputs=[Arcs.output("y", "Loaded")]),
        Transition("Inspect", gate.read, inputs=[Arcs.read("x", "Shelf")], outputs=[Arcs.output("y", "Seen")]),
    ], record_events=True)


def test_a_net_a_firing_took_or_reads_is_held_by_it_at_any_depth():
    gate = Gate()
    outer = NetOperations.build([Place("Inside", Net, [cargo()], nested=True)])
    inner = outer.place("Inside").tokens[0]
    read = cargo()
    net = depot(gate, outer, read)

    async def go():
        assert NetOperations.net_held_by(outer) == ()
        await NetOperations.step(net, threads=4)
        [load] = NetOperations.net_held_by(outer)
        assert (load.firing, load.transition, load.net) == (1, "Load", net)
        assert NetOperations.net_held_by(inner) == (load,), "a net inside a held net is held by the same firing"
        assert NetOperations.net_held_by(inner.subnet("Engine")) == (load,)
        assert NestedNets.find(net, outer.net_id) is None, "a token taken is in no place"
        [inspect] = NetOperations.net_held_by(read)
        assert (inspect.firing, inspect.transition) == (2, "Inspect")
        gate.open.set()
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)
        assert NetOperations.net_held_by(outer) == () and NetOperations.net_held_by(read) == ()

    asyncio.run(go())


def test_a_net_whose_token_an_abandoned_function_keeps_is_held_by_it_until_its_return_is_told():
    gate = Gate()
    read = NetOperations.build([Place("Hold", int, [7])], exposed=True)
    net = NetOperations.build([
        Place("Shelf", Net, [read], nested=True), Place("Seen", int),
        Transition("Inspect", gate.read, inputs=[Arcs.read("x", "Shelf")], outputs=[Arcs.output("y", "Seen")]),
    ], record_events=True, exposed=True)

    async def go():
        await NetOperations.fire(net, "Inspect", threads=4)
        await asyncio.to_thread(gate.entered.wait, 5)
        await NetOperations.cancel_in_flight(net)
        assert NetOperations.firings_in_flight(net) == ()
        [inspect] = NetOperations.net_held_by(read)
        assert (inspect.firing, inspect.transition) == (1, "Inspect") and inspect.net is net
        with pytest.raises(HeldByFiringError, match="abandoned when its firing was cancelled"):
            NestedNets.put(read, "Hold", [8])
        gate.open.set()
        await told_returned(net)
        assert NetOperations.net_held_by(read) == ()

    asyncio.run(go())


def test_a_subnet_behind_a_port_a_firing_touches_is_not_held():
    gate = Gate()
    net = NetOperations.build([
        SubnetPlace("Level", NetOperations.build([Place("Lobby", int, [1], port=True)])),
        Place("Out", int),
        Transition("Leave", lambda x: gate.read(None), inputs=[Arcs.take("x", Port("Level", "Lobby"))],
                   outputs=[Arcs.output("y", "Out")]),
    ])

    async def go():
        await NetOperations.fire(net, threads=4)
        assert NetOperations.firings_in_flight(net)
        assert NetOperations.net_held_by(net.subnet("Level")) == ()
        gate.open.set()
        await NetOperations.cancel_in_flight(net)

    asyncio.run(go())


def test_a_net_at_a_port_is_held_by_the_firings_of_both_nets_and_a_write_there_names_each():
    """The net that a token at a port carries is held by firings of the subnet and by
    one of the net around it that reads the token through the port, launched after
    them: a firing on a port holds the subnet still, so the subnet's firings are in
    flight before it. A write into the net is refused, naming each by its id, its
    transition and its net; at one instant, the net around's first."""
    inner, outer = Gate(), Gate()

    def peek(tick: int, x: Net) -> int:
        return inner.function(tick, "")

    def look(x: Net) -> int:
        return outer.read(x)

    cargo = NetOperations.build([Place("Hold", int, [7])], exposed=True)
    level = NetOperations.build([
        Place("Lobby", Net, [cargo], nested=True, port=True), Place("Ticks", int, [1, 2]), Place("Seen", int),
        Transition("Peek", peek, inputs=[Arcs.take("tick", "Ticks"), Arcs.read("x", "Lobby")],
                   outputs=[Arcs.output("y", "Seen")], auto_concurrency=2),
    ], exposed=True)
    net = NetOperations.build([
        SubnetPlace("Level", level), Place("Out", int),
        Transition("Look", look, inputs=[Arcs.read("x", Port("Level", "Lobby"))], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True, clock=Clock.simulated(ONE_INSTANT))

    async def go():
        await NetOperations.step(level, threads=4)
        await asyncio.to_thread(inner.entered.wait, 5)
        assert [(held.firing, held.transition, held.net) for held in NetOperations.net_held_by(cargo)] == [
            (1, "Peek", level), (2, "Peek", level),
        ]
        with pytest.raises(HeldByFiringError) as refused:
            NestedNets.put(cargo, "Hold", [8])
        assert f"firing 1 of transition 'Peek' of net '#{level.net_id}' reads the token that carries the net" in str(
            refused.value
        )
        assert "Make the change once that firing has landed; also, firing 2 of transition 'Peek'" in str(refused.value)
        assert [(each.firing, each.transition) for each in (refused.value, *refused.value.also)] == [(1, "Peek"), (2, "Peek")]
        assert cargo.place("Hold").tokens == [7], "nothing changes"
        await NetOperations.fire(net, "Look", threads=4)
        await asyncio.to_thread(outer.entered.wait, 5)
        assert [(held.firing, held.transition, held.net) for held in NetOperations.net_held_by(cargo)] == [
            (1, "Look", net), (1, "Peek", level), (2, "Peek", level),
        ], "a firing of the net around, at a port, first at one instant"
        with pytest.raises(HeldByFiringError) as refused:
            NestedNets.put(cargo, "Hold", [8])
        said = str(refused.value)
        assert said.index("firing 1 of transition 'Look'") < said.index("firing 1 of transition 'Peek'") < said.index(
            "firing 2 of transition 'Peek'"
        ), "each, in the order the holders are listed"
        assert [(type(each), each.transition) for each in (refused.value, *refused.value.also)] == [
            (HeldByFiringError, "Look"), (HeldByFiringError, "Peek"), (HeldByFiringError, "Peek"), (SubnetHeldError, "Look"),
        ], "and the subnet the net is inside, which the firing at its port holds too"
        assert cargo.place("Hold").tokens == [7], "nothing changes"
        inner.open.set()
        outer.open.set()
        while NetOperations.firings_in_flight(net) or NetOperations.firings_in_flight(level):
            await asyncio.wait_for(NetOperations.until_returned(net), 5)
            await NetOperations.catch_up(net)
            await NetOperations.catch_up(level)
        assert NetOperations.net_held_by(cargo) == ()
        NestedNets.put(cargo, "Hold", [8])

    asyncio.run(go())


# --- the order of holders ------------------------------------------------------------------


def test_holders_launched_at_one_instant_are_listed_the_net_around_first_then_by_firing_id():
    inner, outer = Gate(), Gate()

    def peek(tick: int, x: Net) -> int:
        return inner.function(tick, "")

    def look(x: Net) -> int:
        return outer.read(x)

    cargo = NetOperations.build([Place("Hold", int, [7])])
    level = NetOperations.build([
        Place("Lobby", Net, [cargo], nested=True, port=True), Place("Ticks", int, [1, 2]), Place("Seen", int),
        Transition("Peek", peek, inputs=[Arcs.take("tick", "Ticks"), Arcs.read("x", "Lobby")],
                   outputs=[Arcs.output("y", "Seen")], auto_concurrency=2),
    ])
    net = NetOperations.build([
        SubnetPlace("Level", level), Place("Out", int),
        Transition("Look", look, inputs=[Arcs.read("x", Port("Level", "Lobby"))], outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.simulated(ONE_INSTANT))
    [key_id] = level.place("Lobby").token_ids

    async def go():
        await NetOperations.step(level, threads=4)
        await asyncio.to_thread(inner.entered.wait, 5)
        await NetOperations.fire(net, "Look", threads=4)
        await asyncio.to_thread(outer.entered.wait, 5)
        assert {flight.launched_at for each in (net, level) for flight in NetOperations.firings_in_flight(each)} == {
            ONE_INSTANT,
        }
        holders = (Holder(1, "Look", net), Holder(1, "Peek", level), Holder(2, "Peek", level))
        assert NetOperations.token_held_by(level, "Lobby", key_id) == holders
        assert NetOperations.token_held_by(net, Port("Level", "Lobby"), key_id) == holders
        assert NetOperations.net_held_by(cargo) == holders
        assert [held.net for held in NetOperations.net_held_by(cargo)] == [net, level, level]
        inner.open.set()
        outer.open.set()
        while NetOperations.firings_in_flight(net) or NetOperations.firings_in_flight(level):
            await asyncio.wait_for(NetOperations.until_returned(net), 5)
            await NetOperations.catch_up(net)
            await NetOperations.catch_up(level)

    asyncio.run(go())


# --- what outranks -------------------------------------------------------------------------


def ranked(gate: Gate, failing: bool = False) -> Net:
    """``Low`` (0) and ``Mid`` (1) take from ``A``; ``High`` (2) from ``B``, declared
    before ``Peer`` (2), which takes from ``P``; ``Odd``, whose priority function fails
    when asked, from ``C``."""

    def odd_priority(x: int) -> float:
        raise ValueError("no priority today")

    return NetOperations.build([
        Place("A", int, [1, 2]), Place("B", int), Place("C", int, [1] if failing else []), Place("P", int),
        Place("Out", int),
        Transition("Low", lambda x: x, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")], priority=0),
        Transition("Mid", lambda x: x, inputs=[Arcs.take("x", "A")], outputs=[Arcs.output("y", "Out")], priority=1),
        Transition("High", lambda parcel: gate.function(parcel, ""), inputs=[Arcs.take("parcel", "B")],
                   outputs=[Arcs.output("y", "Out")], priority=2),
        Transition("Peer", lambda x: x, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "Out")], priority=2),
        Transition("Odd", lambda x: x, inputs=[Arcs.take("x", "C")], outputs=[Arcs.output("y", "Out")],
                   priority=Priorities.function(odd_priority)),
    ], exposed=True)


def test_an_outranked_transition_names_what_outranks_it_as_the_refusal_does():
    gate = Gate()
    net = ranked(gate)

    async def go():
        assert TransitionStatuses.of(net, "Low").outranked_by == Outranker(transition="Mid", priority=1.0)
        assert TransitionStatuses.of(net, "Mid").outranked_by is None, "firable"
        assert TransitionStatuses.of(net, "High").outranked_by is None, "not enabled"
        with pytest.raises(OutrankedError) as refused:
            await NetOperations.fire(net, "Low", threads=4)
        assert "transition 'Mid', of priority 1, is firable" in str(refused.value)
        NestedNets.put(net, "B", [5])
        assert TransitionStatuses.of(net, "Mid").outranked_by == Outranker(transition="High", priority=2.0)
        await NetOperations.fire(net, "High", threads=4)
        outranker = Outranker(transition="High", priority=2.0, firing=1)
        assert TransitionStatuses.of(net, "Mid").outranked_by == outranker, "a firing in flight outranks"
        assert TransitionStatuses.of(net, "Low").outranked_by == outranker
        with pytest.raises(OutrankedError) as refused:
            await NetOperations.fire(net, "Mid", threads=4)
        assert "a firing of transition 'High', of priority 2, is in flight" in str(refused.value)
        NestedNets.put(net, "P", [6])
        assert TransitionStatuses.of(net, "Mid").outranked_by == Outranker(transition="Peer", priority=2.0), (
            "a firable transition is named before a firing in flight at the same priority"
        )
        with pytest.raises(OutrankedError) as refused:
            await NetOperations.fire(net, "Mid", threads=4)
        assert "transition 'Peer', of priority 2, is firable" in str(refused.value)
        with pytest.raises(UnknownTransitionError):
            TransitionStatuses.of(net, "Nowhere")
        gate.open.set()
        await NetOperations.cancel_in_flight(net)

    asyncio.run(go())


def test_a_transition_whose_priority_function_failed_says_so_and_names_no_outranker():
    net = ranked(Gate(), failing=True)
    odd, low = TransitionStatuses.of(net, "Odd"), TransitionStatuses.of(net, "Low")
    assert odd.priority_failed is True and odd.outranked_by is None
    assert low.priority_failed is False
    assert low.outranked_by == Outranker(transition="Mid", priority=1.0), "a failed priority holds nothing back"


# --- a transition function's write into a net its token carries ----------------------------


def test_a_transition_function_s_write_into_a_net_its_token_carries_names_its_firing():
    def unload(x: Net) -> Net:
        NestedNets.take(x, "Hold", 1)
        NestedNets.put(x, "Hold", [8])
        return x

    carried = NetOperations.build([Place("Hold", int, [7], port=True)])
    net = NetOperations.build([
        Place("Crates", Net, [carried], nested=True), Place("Done", Net, nested=True),
        Transition("Unload", unload, inputs=[Arcs.take("x", "Crates", reaches=(Arcs.reach("Hold", at_most="any", removes_at_most="any"),))],
                   outputs=[Arcs.output("y", "Done")]),
    ], record_events=True, exposed=True)

    async def go():
        await NetOperations.fire(net, wait=True, threads=4)
        writes = [event.event for event in net.drain_events() if isinstance(event, Nested)]
        assert [type(event) for event in writes] == [Removed, Added]
        assert [event.firing for event in writes] == [1, 1]
        NestedNets.put(net.place("Done").tokens[0], "Hold", [9])
        [put] = [event.event for event in net.drain_events() if isinstance(event, Nested)]
        assert isinstance(put, Added) and put.firing is None, "a program's write names no firing"

    asyncio.run(go())


# --- an abandoned function's return is told by a call ---------------------------------------


def test_an_abandoned_functions_return_is_told_by_the_next_call_on_its_net_and_not_by_itself():
    gate = Gate()
    net = sorting(gate)

    async def go():
        await NetOperations.fire(net, threads=4)
        await asyncio.to_thread(gate.entered.wait, 5)
        await NetOperations.cancel_in_flight(net)
        net.drain_events()
        [record] = AbandonedFunctions.of(net)
        gate.open.set()
        await AbandonedFunctions.returned(record)
        for _turn in range(5):
            await asyncio.sleep(0)  # the loop runs on: nothing tells the return by itself
        assert AbandonedFunctions.of(net) == (record,), "still listed until a call on the net"
        assert not [event for event in net.drain_events() if isinstance(event, FunctionReturned)]
        await NetOperations.until_returned(net)  # ends at once: a call has a return to tell
        await NetOperations.catch_up(net)
        assert AbandonedFunctions.of(net) == ()
        assert [event for event in net.drain_events() if isinstance(event, FunctionReturned)] == [
            FunctionReturned(firing=1, transition="Sort"),
        ]

    asyncio.run(go())


# --- the wait at a transition function's return and a net held ------------------------------


def test_the_wait_at_a_return_does_not_end_over_and_over_for_a_held_nets_answer_past_its_time():
    """The net a token carries rechecks an answer after a microsecond; while a firing
    reads the token, no step enters it to ask again, so the wait waits for the
    transition function."""
    gate = Gate()
    inner = NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int),
        Transition("Look", lambda x: x, inputs=[Arcs.take("x", "Sky")], outputs=[Arcs.output("y", "Seen")],
                   reads_external_state=ExternalState(recheck_every=datetime.timedelta(microseconds=1))),
    ])
    source = ManualTime(ONE_INSTANT)
    net = NetOperations.build([
        Place("Shelf", Net, [inner], nested=True), Place("Seen", int),
        Transition("Inspect", gate.read, inputs=[Arcs.read("x", "Shelf")], outputs=[Arcs.output("y", "Seen")]),
    ], clock=Clock.real(source))

    async def go():
        TransitionStatuses.of(inner, "Look")  # a reading: the answer is kept, for a microsecond
        source.move_on(datetime.timedelta(seconds=1))
        due = NetOperations.next_due(inner)
        assert due is not None and due <= NetOperations.now(inner), "its time has passed"
        await NetOperations.fire(net, "Inspect", threads=4)
        assert NetOperations.net_held_by(inner)
        wait = asyncio.ensure_future(NetOperations.until_returned(net))
        for _turn in range(5):
            await asyncio.sleep(0)
        assert not wait.done(), "the held net's answer, past its time, does not end the wait"
        gate.open.set()
        await asyncio.wait_for(wait, 5)
        await NetOperations.catch_up(net)

    asyncio.run(go())


@pytest.mark.parametrize("stepping, counted", [("inner_first", True), ("passive", False)])
def test_a_net_in_a_place_that_takes_no_turn_sets_no_time_to_look_again(stepping, counted):
    inner = NetOperations.build([
        Place("Sky", int, [1]), Place("Seen", int),
        Transition("Look", lambda x: x, inputs=[Arcs.take("x", "Sky")], outputs=[Arcs.output("y", "Seen")],
                   reads_external_state=ExternalState(recheck_every=datetime.timedelta(minutes=1))),
    ])
    net = NetOperations.build([Place("Shelf", Net, [inner], nested=True, stepping=stepping)],
                              clock=Clock.simulated(ONE_INSTANT))
    TransitionStatuses.of(inner, "Look")  # a reading: the answer is kept, for a minute
    minute = datetime.timedelta(minutes=1)
    assert NetOperations.recheck_in(inner) == minute
    assert NetOperations.recheck_in(net) == (minute if counted else None), "only a net a step of the net enters counts"


# --- what is in flight in a tree, for the heartbeat -----------------------------------------


def test_the_summary_counts_a_trees_firings_and_abandoned_functions_and_names_the_earliest():
    inner_gate, outer_gate = Gate(), Gate()
    inner = NetOperations.build([
        Place("Bags", int, [1]), Place("Stacked", int),
        Transition("Stack", lambda x: inner_gate.read(None) and x, inputs=[Arcs.take("x", "Bags")],
                   outputs=[Arcs.output("y", "Stacked")]),
    ])
    source = ManualTime(ONE_INSTANT)
    net = NetOperations.build([
        Place("Shelf", Net, [inner], nested=True, stepping="passive"), Place("In", int, [1]), Place("Out", int),
        Transition("Work", lambda x: outer_gate.read(None) and x, inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.real(source))
    [shelf_id] = net.place("Shelf").token_ids

    async def go():
        nothing = NetOperations.in_flight_summary(net)
        assert (nothing.in_flight, nothing.abandoned, nothing.longest) == (0, 0, None)
        await NetOperations.fire(inner, "Stack", threads=4)
        source.move_on(datetime.timedelta(milliseconds=1))
        await NetOperations.fire(net, "Work", threads=4)
        summary = NetOperations.in_flight_summary(net)
        assert (summary.in_flight, summary.abandoned) == (2, 0), "the net's own and those of the nets inside"
        longest = summary.longest
        assert longest is not None and (longest.firing, longest.transition, longest.net) == (1, "Stack", inner)
        assert longest.path == (PathStep("Shelf", shelf_id, ""),)
        [stack] = NetOperations.firings_in_flight(inner)
        assert longest.launched_at == stack.launched_at, "as the state of its net tells it"
        await asyncio.to_thread(inner_gate.entered.wait, 5)
        await asyncio.to_thread(outer_gate.entered.wait, 5)
        await NetOperations.cancel_in_flight(net)
        abandoned = NetOperations.in_flight_summary(net)
        assert (abandoned.in_flight, abandoned.abandoned, abandoned.longest) == (0, 2, None), (
            "an abandoned function is counted, and never the longest"
        )
        built_anew = NetOperations.build([Place("In", int)])
        AbandonedFunctions._carry_over(net, built_anew)  # as the runner's reset does
        assert [record.transition for record in AbandonedFunctions.of(built_anew)] == ["Work"], (
            "the old net's own is listed; the one of a net inside is not"
        )
        assert NetOperations.in_flight_summary(built_anew).abandoned == 2, "both hold the net built anew"
        inner_gate.open.set()
        outer_gate.open.set()
        for record in AbandonedFunctions.in_tree(built_anew, sweep=False):
            await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        await NetOperations.catch_up(built_anew)
        assert NetOperations.in_flight_summary(built_anew).abandoned == 0

    asyncio.run(go())


class Declined(Exception):
    """The card was declined."""


def test_a_net_taken_through_a_window_leaves_the_subnet_s_summary_as_it_lands():
    """A till whose ``Charge`` is between tries sits at the port ``Bay`` of the subnet
    ``Desk``; ``Move``, of the net around, takes it through that port, reserved, then
    launched, and passes it on to ``Moved``. Each summary counts the till's firing: in
    both nets at the port, and while ``Move``'s reservation holds the till, which was
    taken from there (``rules/firing.md`` 7); and in the net around alone once ``Move``
    has landed, the subnet counting it no longer."""

    def charge(order: int) -> int:
        raise Declined(f"order {order} declined")

    def move(till: Net) -> PassOn[Net]:
        return PassOn(till)

    till = NetOperations.build([
        Place("Orders", int, [1]), Place("Paid", int),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   inline=True, tries=2, wait_between_tries=Timings.after(datetime.timedelta(seconds=60))),
    ], exposed=True)
    desk = NetOperations.build([Place("Bay", Net, [till], nested=True, port=True)])
    net = NetOperations.build([
        SubnetPlace("Desk", desk), Place("Moved", Net, nested=True),
        Transition("Move", move, inputs=[Arcs.take("till", Port("Desk", "Bay"))],
                   outputs=[Arcs.output("till", "Moved", passes_on="till")], waits_for_launch=True, inline=True),
    ], clock=Clock.simulated(ONE_INSTANT))

    def counted() -> tuple[int, int, int]:
        """The net around's reserved and between tries, and the subnet's between tries."""
        around, subnet = NetOperations.in_flight_summary(net), net.subnet("Desk")
        assert subnet is not None
        return around.reserved, around.between_tries, NetOperations.in_flight_summary(subnet).between_tries

    async def go() -> None:
        charging = await NetOperations.fire(till, "Charge")
        assert charging is not None and charging.between_tries
        assert counted() == (0, 1, 1), "at the port"
        reserved = await NetOperations.fire(net, "Move")
        assert reserved is not None and reserved.reserved
        assert counted() == (1, 1, 1), "taken from the port by the reservation"
        landed = await NetOperations.launch(net, "Move", wait=True)
        assert landed is not None and landed.outcome is not None and landed.outcome.landed
        assert net.place("Moved").tokens == [till] and desk.place("Bay").tokens == []
        assert charging.between_tries
        assert counted() == (0, 1, 0), "in Moved alone"

    asyncio.run(go())
