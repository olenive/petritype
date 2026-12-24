"""A firing reserved, then launched on request (stage 3, step 9).

A transition that declares ``waits_for_launch`` has each firing it is chosen for
reserved, not launched: everything that decides a launch is asked then, the tokens
are taken and held, the firing has its id and ``Reserved`` is told, and nothing of
the launch happens. ``NetOperations.launch`` (the runtime's ``Launch``, a ``launch``
control) launches it later, handing it a value: then, and only then, the thread is
taken, the parameters are read, the clock starts and ``Launched`` is told. A
reservation is a state of rest: it is not in flight, holds no lower priority back and
is no firing a wait waits on, and a net with only reservations is at rest. The counts
are four: reserved, launched, landed, failed.

Every transition function that must be held open waits on a gate the test opens.
"""

import asyncio
import copy
import datetime
import math
import pickle
import re
import threading
from copy import deepcopy

import pytest

from petritype import (
    Arcs, CarrierBusyError, Clock, ControlSpec, Counts, ExecutionMode, FiringCounts, FiringReserved, Guards, Launch,
    LaunchWaiting, Net, NetOperations, ManualTime, NotReservedError, PassOn, Place, Priorities, RunContext, Runner,
    SubnetPlace, TooManyFiringsError, Transition, TransitionStatuses,
)
from petritype.core.events import Failed, Landed, Launched, LaunchedToken, Nested, Reserved

NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone.utc)
from petritype.core.net_components import (
    EnablingDegrees, FunctionStillRunningError, HeldByFiringError, NestedNets, NetHeldError, NetParams,
    NotEnabledError, UnknownTransitionError, WaitingForThreadError,
)
from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz
from petritype.runtime import Fire


class Gate:
    """A transition function on a thread that waits until the test opens the gate."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def function(self, order: str) -> str:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return order

    def move(self, crate: Net) -> PassOn:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"
        return PassOn(crate)


def ship(crate: int) -> int:
    return crate


def move(crate: Net) -> PassOn:
    """Passes the crate on: a net with a firing reserved moves, and is not consumed."""
    return PassOn(crate)


def seen(order: str, firing, rate: float) -> str:
    """What the transition function was handed: its token, its launch value and the parameter."""
    return f"{order}:{firing.launch_value!r}:{rate}"


def approvals(*, auto_concurrency: int = 1, **settings) -> Net:
    """``Approve`` waits for its launch: it takes an order and reads the parameter
    ``rate``; ``Ship`` beside it launches as it is chosen."""
    return NetOperations.build([
        Place("Orders", str, ["a", "b", "c"]), Place("Approved", str),
        Place("Crates", int, [1]), Place("Shipped", int),
        Transition("Approve", seen, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                   waits_for_launch=True, auto_concurrency=auto_concurrency, **settings),
        Transition("Ship", ship, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Shipped")]),
    ], record_events=True, params={"rate": 1.0})


def events(net: Net, *kinds: type) -> list:
    return [event for event in net.drain_events() if not kinds or isinstance(event, kinds)]


# --- A. declared --------------------------------------------------------------------------------


def test_a_transition_waits_for_its_launch_only_when_it_declares_so_and_a_copy_keeps_it():
    net = approvals()
    assert net.transition_named("Approve").waits_for_launch is True
    assert net.transition_named("Ship").waits_for_launch is False, "false unless declared"
    copied = deepcopy(net)
    assert copied.transition_named("Approve").waits_for_launch is True
    assert pickle.loads(pickle.dumps(net)).transition_named("Approve").waits_for_launch is True
    remade = net.transition_named("Ship").model_copy(update={"waits_for_launch": True})
    assert remade.waits_for_launch is True


@pytest.mark.parametrize("value", [1, 0, "yes", None])
def test_waits_for_launch_is_true_or_false_and_nothing_else(value):
    with pytest.raises(ValueError, match="the waits_for_launch of transition 'T' is .*; it is True or False"):
        Transition("T", lambda: None, waits_for_launch=value)


def test_a_transition_that_does_not_wait_is_reserved_and_launched_at_one_moment_with_one_launched():
    net = approvals()

    async def go():
        handle = await NetOperations.fire(net, "Ship", wait=True)
        assert handle.reserved is False and handle.reserved_at is None
        told = events(net, Reserved, Launched)
        assert [type(event) for event in told] == [Launched], "one Launched, no Reserved"
        assert told[0].tokens == (LaunchedToken("crate", "Crates", 4, "take"),) and told[0].launch_value is None
        assert FiringCounts.of_transition(net, "Ship") == Counts(reserved=1, launched=1, landed=1, failed=0)

    asyncio.run(go())


# --- B. reserved --------------------------------------------------------------------------------


def test_a_firing_chosen_is_reserved_its_tokens_taken_and_nothing_of_the_launch_happens():
    called: list[str] = []

    def function(order: str) -> str:
        called.append(order)
        return order

    net = NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str),
        Transition("Approve", function, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                   waits_for_launch=True),
    ], record_events=True, clock=Clock.real(ManualTime(NINE)))

    async def go():
        handle = await NetOperations.fire(net, "Approve")
        assert handle.reserved is True and handle.outcome is None
        assert handle.reserved_at == NINE, "the instant of its reservation, on the net's clock"
        assert repr(handle) == "Firing(id=1, transition='Approve', reserved)"
        assert called == [], "the function does not start"
        assert net.place("Orders").tokens == [], "its token is taken"
        assert net.in_flight == set(), "a reservation is not in flight"
        assert NetOperations.in_flight_summary(net).longest is None, "no clock runs"
        told = events(net)
        assert told == [Reserved(1, "Approve", handle.reserved_at, (LaunchedToken("order", "Orders", 1, "take"),))]
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=0, landed=0, failed=0)

    asyncio.run(go())


def test_every_way_of_choosing_reserves_and_each_takes_an_id_from_the_one_sequence():
    async def go():
        net = approvals(auto_concurrency=3)
        unnamed = await NetOperations.fire(net)
        assert unnamed.transition == "Approve" and unnamed.reserved
        stepped = await NetOperations.step(net)
        assert [(each.transition, each.reserved) for each in stepped] == [("Approve", True), ("Approve", True), ("Ship", False)]
        assert [unnamed.id, *(each.id for each in stepped)] == [1, 2, 3, 4], "one sequence of firing ids"
        assert FiringCounts.of_transition(net, "Approve").reserved == 3

        ran = approvals()
        summary = await Runner.run(RunContext(ran, mode=ExecutionMode.CONCURRENT, threads=2))
        assert NetOperations.firings_reserved(ran)[0].transition == "Approve", "a run reserves"
        assert summary.counts.reserved == 2 and summary.counts.launched == 1

        commanded = approvals()
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(Fire("Approve"))
        Runner.drain_inbox(RunContext(commanded, inbox=inbox))
        assert [each.transition for each in NetOperations.firings_reserved(commanded)] == ["Approve"], "a Fire reserves"

    asyncio.run(go())


def test_a_deep_step_reserves_in_the_net_inside_and_hands_the_reservation_back_unended():
    inner = approvals()
    outer = NetOperations.build([Place("Inside", Net, [inner], nested=True)])

    async def go():
        handle = await NetOperations.fire(outer)
        assert handle.transition == "Approve" and handle.path and handle.reserved and handle.outcome is None
        assert [each.transition for each in NetOperations.firings_reserved(inner)] == ["Approve"]
        assert NetOperations.in_flight_summary(outer).reserved == 1

    asyncio.run(go())


def test_the_program_launches_what_a_deep_step_reserved_in_a_net_a_token_carries_and_in_a_subnet():
    """As it fires by name or sets a switch there: on the net inside, encapsulated or exposed."""
    def desk(**settings) -> Net:
        return NetOperations.build([
            Place("Orders", str, ["a"]), Place("Approved", str),
            Transition("Approve", seen, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                       waits_for_launch=True),
        ], params={"rate": 1.0}, **settings)

    carried, office = desk(), desk(exposed=True)
    outer = NetOperations.build([Place("Inside", Net, [carried], nested=True), SubnetPlace("Office", office)])

    async def go():
        first = await NetOperations.fire(outer)
        second = await NetOperations.fire(outer)
        assert first is not None and second is not None and first.reserved and second.reserved
        assert [len(NetOperations.firings_reserved(each)) for each in (carried, office)] == [1, 1]
        [token_net] = outer.place("Inside").tokens
        launched = await NetOperations.launch(token_net, "Approve", value="go", wait=True)
        assert launched is first and first.path == launched.path, "the handle the deep step handed back"
        assert first.outcome is not None and first.outcome.landed and carried.place("Approved").tokens == ["a:'go':1.0"]
        launched = await NetOperations.launch(outer.subnet("Office"), firing=second.id, value=2, wait=True)
        assert launched is second and second.outcome is not None and second.outcome.landed
        assert office.place("Approved").tokens == ["a:2:1.0"]
        assert NetOperations.in_flight_summary(outer).reserved == 0

    asyncio.run(go())


def test_what_decides_a_launch_is_asked_at_the_reservation_and_never_again():
    asked: list[str] = []

    def guard(order: str) -> bool:
        asked.append(f"guard {order}")
        return True

    def priority(order: str) -> int:
        asked.append(f"priority {order}")
        return 5

    net = NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str),
        Transition("Approve", lambda order: order, guard=Guards.function(guard), priority=Priorities.function(priority),
                   inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                   waits_for_launch=True),
    ])

    async def go():
        await NetOperations.fire(net, "Approve")
        before = list(asked)
        assert before, "asked at the reservation"
        await NetOperations.launch(net, "Approve", wait=True)
        assert asked == before, "nothing is asked again at the launch"
        assert net.place("Approved").tokens == ["a"]

    asyncio.run(go())


def test_a_reservation_takes_no_thread_and_is_not_refused_for_want_of_one():
    gate = Gate()
    net = NetOperations.build([
        Place("Jobs", str, ["j"]), Place("Done", str), Place("Orders", str, ["a"]), Place("Approved", str),
        Transition("Work", gate.function, inputs=[Arcs.take("order", "Jobs")], outputs=[Arcs.output("out", "Done")]),
        Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True),
    ])

    async def go():
        await NetOperations.fire(net, "Work", threads=1)
        reserved = await NetOperations.fire(net, "Approve", threads=1)
        assert reserved.reserved, "the one thread is in use, and a reservation needs none"
        with pytest.raises(WaitingForThreadError):
            await NetOperations.launch(net, "Approve", threads=1)
        assert NetOperations.firings_reserved(net)[0].firing == reserved.id, "the reservation stands"
        gate.open.set()
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)
        await NetOperations.launch(net, "Approve", threads=1, wait=True)
        assert net.place("Approved").tokens == ["a"]

    asyncio.run(go())


# --- C. a state of rest ---------------------------------------------------------------------------


def test_the_reserved_are_listed_in_the_order_reserved_and_not_among_the_firings_in_flight():
    net = approvals(auto_concurrency=2)

    async def go():
        first = await NetOperations.fire(net, "Approve")
        second = await NetOperations.fire(net, "Approve")
        assert NetOperations.firings_in_flight(net) == ()
        listed = NetOperations.firings_reserved(net)
        assert [type(each) for each in listed] == [FiringReserved, FiringReserved]
        assert [(each.firing, each.transition, each.reserved_at) for each in listed] == [
            (first.id, "Approve", first.reserved_at), (second.id, "Approve", second.reserved_at),
        ]
        assert listed[0].tokens == (LaunchedToken("order", "Orders", 1, "take"),) and listed[0].values == ("a",)
        assert (FiringCounts.in_flight(net, "Approve"), FiringCounts.of_transition(net, "Approve").unended) == (0, 2)
        await NetOperations.launch(net, "Approve")
        assert [each.firing for each in NetOperations.firings_reserved(net)] == [second.id], "the oldest launched"
        assert [each.firing for each in NetOperations.firings_in_flight(net)] == [first.id]
        assert FiringCounts.in_flight(net, "Approve") == 1 and net.in_flight == {"Approve"}
        await NetOperations.wait(net, [first])
        assert net.in_flight == set(), "the reservation left standing is not in flight"

    asyncio.run(go())


def test_a_reserved_firing_holds_what_it_reads_and_the_net_its_token_carries():
    cargo = NetOperations.build([Place("Hold", int, [1])], exposed=True)
    net = NetOperations.build([
        Place("Rates", str, ["r"]), Place("Crates", Net, [cargo], nested=True), Place("Out", Net, nested=True),
        Transition("Load", lambda rate, crate: crate, inputs=[Arcs.read("rate", "Rates"), Arcs.take("crate", "Crates")],
                   outputs=[Arcs.output("out", "Out")], waits_for_launch=True),
    ], exposed=True)

    async def go():
        handle = await NetOperations.fire(net, "Load")
        rate_id = net.place("Rates").token_ids[0]
        holders = NetOperations.token_held_by(net, "Rates", rate_id)
        assert [(holder.firing, holder.transition) for holder in holders] == [(handle.id, "Load")]
        assert [(holder.firing, holder.transition) for holder in NetOperations.net_held_by(cargo)] == [
            (handle.id, "Load"),
        ]
        with pytest.raises(HeldByFiringError):
            await NetOperations.fire(cargo)
        with pytest.raises(HeldByFiringError):
            NestedNets.put(cargo, "Hold", [2])
        assert cargo.place("Hold").tokens == [1], "nothing is put into a held net"

    asyncio.run(go())


def test_holders_are_listed_by_when_they_took_their_tokens_a_reservation_among_them():
    gate = Gate()
    net = NetOperations.build([
        Place("Rates", str, ["r"]), Place("Seen", str), Place("Approved", str),
        Transition("Peek", gate.function, inputs=[Arcs.read("order", "Rates")], outputs=[Arcs.output("out", "Seen")]),
        Transition("Approve", lambda order: order, inputs=[Arcs.read("order", "Rates")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True),
    ])

    async def go():
        peek = await NetOperations.fire(net, "Peek")
        approve = await NetOperations.fire(net, "Approve")
        rate_id = net.place("Rates").token_ids[0]
        assert [holder.firing for holder in NetOperations.token_held_by(net, "Rates", rate_id)] == [
            peek.id, approve.id,
        ], "the reservation after the firing launched before it"
        gate.open.set()
        await NetOperations.wait(net, [peek])

    asyncio.run(go())


def test_a_holder_says_whether_it_is_reserved_at_a_token_and_at_a_net_until_its_launch():
    gate = Gate()
    released = threading.Event()

    def load(rate: str, crate: Net) -> Net:
        assert released.wait(5), "the test never let the load go"
        return crate

    cargo = NetOperations.build([Place("Hold", int, [1])], exposed=True)
    net = NetOperations.build([
        Place("Rates", str, ["r"]), Place("Seen", str),
        Place("Crates", Net, [cargo], nested=True), Place("Out", Net, nested=True),
        Transition("Peek", gate.function, inputs=[Arcs.read("order", "Rates")], outputs=[Arcs.output("out", "Seen")]),
        Transition("Load", load, inputs=[Arcs.read("rate", "Rates"), Arcs.take("crate", "Crates")],
                   outputs=[Arcs.output("out", "Out")], waits_for_launch=True),
    ], exposed=True)

    def told(holders) -> list:
        return [(holder.firing, holder.transition, holder.reserved) for holder in holders]

    async def go():
        peek = await NetOperations.fire(net, "Peek")
        reserved = await NetOperations.fire(net, "Load")
        rate_id = net.place("Rates").token_ids[0]
        assert told(NetOperations.token_held_by(net, "Rates", rate_id)) == [
            (peek.id, "Peek", False), (reserved.id, "Load", True),
        ]
        assert told(NetOperations.net_held_by(cargo)) == [(reserved.id, "Load", True)]
        launched = await NetOperations.launch(net, "Load")
        assert told(NetOperations.token_held_by(net, "Rates", rate_id)) == [
            (peek.id, "Peek", False), (reserved.id, "Load", False),
        ], "launched, it is no longer reserved"
        assert told(NetOperations.net_held_by(cargo)) == [(reserved.id, "Load", False)]
        gate.open.set()
        released.set()
        await NetOperations.wait(net, [peek, launched])

    asyncio.run(go())


def test_a_reservation_counts_against_the_auto_concurrency():
    net = approvals(auto_concurrency=1)

    async def go():
        await NetOperations.fire(net, "Approve")
        assert EnablingDegrees.room(net, net.transition_named("Approve")) == 0
        with pytest.raises(NotEnabledError, match="auto-concurrency, 1, is reached"):
            await NetOperations.fire(net, "Approve")
        assert TransitionStatuses.of(net, "Approve").enabling.enabling_degree == 0

    asyncio.run(go())


def test_a_reservation_holds_no_lower_priority_back_until_its_launch():
    gate = Gate()
    net = NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str), Place("Jobs", str, ["j"]), Place("Done", str),
        Transition("Approve", gate.function, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                   priority=5, waits_for_launch=True),
        Transition("Work", lambda order: order, inputs=[Arcs.take("order", "Jobs")], outputs=[Arcs.output("out", "Done")]),
    ])

    async def go():
        await NetOperations.fire(net, "Approve")
        assert TransitionStatuses.of(net, "Work").outranked_by is None, "a reservation outranks nothing"
        await NetOperations.launch(net, "Approve")
        outranker = TransitionStatuses.of(net, "Work").outranked_by
        assert outranker is not None and outranker.transition == "Approve" and outranker.firing == 1
        gate.open.set()
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)

    asyncio.run(go())


def test_no_wait_waits_on_a_reservation():
    net = approvals(auto_concurrency=2)

    async def go():
        fired = await NetOperations.fire(net, "Approve", wait=True)
        assert fired.reserved and fired.outcome is None, "a fire that waits answers at once"
        stepped = await NetOperations.step(net, wait=True)
        assert [each.reserved for each in stepped] == [True, False], "a step waits for what it launched alone"
        assert stepped[1].outcome is not None
        assert await NetOperations.wait(net, [fired, stepped[1]]) == [None, stepped[1].outcome], (
            "a reservation is not waited for: what the wait hands back lines up with what it was handed, the "
            "reservation's place holding no outcome"
        )
        assert fired.reserved and stepped[0].reserved, "still reserved"
        assert await NetOperations.wait(net, [stepped[0]]) == [None], "a wait handed only a reservation answers at once"

    asyncio.run(go())


def test_a_finite_run_with_only_reservations_left_returns_waiting_for_a_launch():
    async def go():
        for mode in (ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT):
            net = approvals()
            summary = await Runner.run(RunContext(net, mode=mode, threads=2))
            assert summary.quiesced is False
            assert summary.waiting is not None and summary.waiting.words == (
                "firing 1 of transition 'Approve' waits for a launch"
            ), mode
            assert net.place("Shipped").tokens == [1], "what does not wait ran"

    asyncio.run(go())


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_reservation_is_no_launch_the_fuse_counts(mode):
    net = NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str),
        Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True),
    ])

    async def go():
        ctx = RunContext(net, mode=mode, error_after_n_firings=0, threads=2)
        summary = await Runner.run(ctx)
        assert summary.waiting is not None and summary.waiting.words == "firing 1 of transition 'Approve' waits for a launch"
        assert (ctx.n_launched, summary.counts.reserved, summary.counts.launched) == (0, 1, 0)

    asyncio.run(go())


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_limit_on_a_run_counts_a_launch_and_not_a_reservation(mode):
    def desk() -> Net:
        return NetOperations.build([
            Place("Orders", str, ["a"]), Place("Approved", str), Place("Crates", int, [1, 2]), Place("Shipped", int),
            Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("out", "Approved")], waits_for_launch=True, inline=True),
            Transition("Ship", ship, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Shipped")],
                       inline=True),
        ])

    async def go():
        net = desk()
        summary = await Runner.run(RunContext(net, mode=mode, threads=2), stop_after_n_firings=1)
        assert summary.quiesced is False and net.place("Shipped").tokens == [1], "the reservation was not the one"
        assert (summary.counts.reserved, summary.counts.launched) == (2, 1)

        net = desk()
        await NetOperations.fire(net, "Approve")
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(Launch("Approve"))
        ctx = RunContext(net, mode=mode, threads=2, inbox=inbox, error_after_n_firings=1)
        with pytest.raises(TooManyFiringsError):
            await Runner.run(ctx)
        assert ctx.n_launched == 1 and net.place("Approved").tokens == ["a"], "the fuse counted the launch"
        assert net.place("Shipped").tokens == [], "and blew before a second"

    asyncio.run(go())


def inline_desk() -> Net:
    """``Approve`` waits for its launch; ``Ship`` beside it, with two crates, does not.
    Both transition functions run inline."""
    return NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str), Place("Crates", int, [1, 2]), Place("Shipped", int),
        Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True, inline=True),
        Transition("Ship", ship, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Shipped")],
                   inline=True),
    ])


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_limit_on_a_run_counts_a_launch_or_a_fire_given_as_input_and_agrees_with_the_summary(mode):
    async def run(net: Net, command, limit: int):
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(command)
        return await Runner.run(RunContext(net, mode=mode, threads=2, inbox=inbox), stop_after_n_firings=limit)

    async def go():
        net = inline_desk()
        await NetOperations.fire(net, "Approve")
        summary = await run(net, Launch("Approve"), 1)
        assert net.place("Approved").tokens == ["a"] and net.place("Shipped").tokens == [], "the launch was the one"
        assert (summary.quiesced, summary.counts.launched) == (False, 1)

        net = inline_desk()
        await NetOperations.fire(net, "Approve")
        summary = await run(net, Launch("Approve"), 2)
        assert net.place("Approved").tokens == ["a"] and net.place("Shipped").tokens == [1], "one launch of its own"
        assert (summary.quiesced, summary.counts.launched) == (False, 2)

        net = inline_desk()
        summary = await run(net, Fire("Ship"), 1)
        assert net.place("Shipped").tokens == [1] and net.place("Crates").tokens == [2], "the Fire was the one"
        assert (summary.quiesced, summary.counts.reserved, summary.counts.launched) == (False, 1, 1)
        assert NetOperations.firings_reserved(net) == (), "nothing of the run's own, a reservation neither"

    asyncio.run(go())


def waiting_desk(crates: tuple[int, ...] = ()) -> Net:
    """``Approve`` waits for its launch; ``Ship`` beside it does not, and has a crate to
    take only when given one."""
    return NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str), Place("Crates", int, list(crates)), Place("Shipped", int),
        Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True),
        Transition("Ship", ship, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Shipped")]),
    ])


def carried(inner: Net, depth: int) -> Net:
    """``inner`` carried by a token, ``depth`` nets down."""
    net = inner
    for _ in range(depth):
        net = NetOperations.build([Place("Inside", Net, [net], nested=True)])
    return net


@pytest.mark.parametrize("depth", [1, 2])
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_the_fuse_passes_over_a_transition_that_waits_for_its_launch_in_every_net_inside(mode, depth):
    async def go():
        inner = waiting_desk()
        ctx = RunContext(carried(inner, depth), mode=mode, error_after_n_firings=0, threads=2)
        summary = await Runner.run(ctx)
        found = summary.waiting
        assert isinstance(found, LaunchWaiting) and (found.firing, found.transition) == (1, "Approve")
        assert len(found.path) == depth and found.words.startswith("firing 1 of transition 'Approve' waits for a launch (in ")
        assert (ctx.n_launched, summary.counts.reserved, summary.counts.launched) == (0, 1, 0)

        inner = waiting_desk(crates=(1,))
        inside = " (in the net of token 1 of place 'Inside')" * depth
        with pytest.raises(TooManyFiringsError, match=re.escape(f"transition 'Ship'{inside} was about to launch")):
            await Runner.run(RunContext(carried(inner, depth), mode=mode, error_after_n_firings=0, threads=2))
        assert inner.place("Crates").tokens == [1], "a transition that launches still meets the fuse"

    asyncio.run(go())


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_fire_given_as_input_reserves_past_a_spent_fuse_and_launches_not(mode):
    async def run(net: Net, command):
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(command)
        ctx = RunContext(net, mode=mode, inbox=inbox, error_after_n_firings=0, threads=2)
        return ctx, await Runner.run(ctx)

    async def go():
        net = waiting_desk()
        ctx, summary = await run(net, Fire("Approve"))
        assert summary.waiting is not None and summary.waiting.words == "firing 1 of transition 'Approve' waits for a launch"
        assert (ctx.n_launched, summary.counts.reserved) == (0, 1)

        net = waiting_desk(crates=(1,))
        with pytest.raises(TooManyFiringsError, match="transition 'Ship' was about to launch"):
            await run(net, Fire("Ship"))
        assert net.place("Crates").tokens == [1]

    asyncio.run(go())


def test_a_run_that_does_not_end_sleeps_with_only_reservations_and_launches_on_input():
    net = approvals()

    async def go():
        inbox: asyncio.Queue = asyncio.Queue()
        stop = asyncio.Event()
        reserved, landed = asyncio.Event(), asyncio.Event()

        def told(event, _path, _net) -> None:
            if isinstance(event, Reserved):
                reserved.set()
            if isinstance(event, Landed) and event.transition == "Approve":
                landed.set()

        NetOperations.observe(net, told)
        ctx = RunContext(net, mode=ExecutionMode.CONCURRENT, inbox=inbox, stop=stop, threads=2)
        task = asyncio.create_task(Runner.run_indefinitely(ctx))
        await reserved.wait()
        assert not task.done(), "a run with only reservations left sleeps"
        inbox.put_nowait(Launch("Approve", 2))
        await landed.wait()
        stop.set()
        await task
        assert net.place("Approved").tokens == ["a:2:1.0"]

    asyncio.run(go())


def test_a_net_with_only_reservations_is_at_rest_and_its_token_moves_with_them():
    inner = approvals()
    outer = NetOperations.build([
        Place("Here", Net, [inner], nested=True, stepping="passive"), Place("There", Net, nested=True),
        Transition("Move", move, inputs=[Arcs.take("crate", "Here")],
                   outputs=[Arcs.output("out", "There", passes_on="crate")]),
        Transition("Eat", lambda crate: crate, inputs=[Arcs.take("crate", "Here")], outputs=[Arcs.output("out", "There")]),
    ])

    async def go():
        await NetOperations.fire(inner, "Approve")
        with pytest.raises(CarrierBusyError, match="is reserved"):
            await NetOperations.fire(outer, "Eat")
        moved = await NetOperations.fire(outer, "Move", wait=True)
        assert moved.outcome is not None and moved.outcome.landed, "a net with only reservations is at rest"
        assert outer.place("There").tokens == [inner]
        assert [each.transition for each in NetOperations.firings_reserved(inner)] == ["Approve"]
        await NetOperations.launch(inner, "Approve", wait=True)
        assert inner.place("Approved").tokens == ["a:None:1.0"]

    asyncio.run(go())


def test_a_launch_in_a_net_a_firing_holds_is_refused_as_a_fire_there_is():
    gate = Gate()
    inner = approvals()
    outer = NetOperations.build([
        Place("Here", Net, [inner], nested=True, stepping="passive"), Place("There", Net, nested=True),
        Transition("Move", gate.move, inputs=[Arcs.take("crate", "Here")],
                   outputs=[Arcs.output("out", "There", passes_on="crate")]),
    ])

    async def go():
        await NetOperations.fire(inner, "Approve")
        await NetOperations.fire(outer, "Move")
        with pytest.raises(HeldByFiringError):
            await NetOperations.launch(inner, "Approve")
        assert NetOperations.firings_reserved(inner), "the reservation stands"
        gate.open.set()
        while NetOperations.firings_in_flight(outer):
            await NetOperations.until_returned(outer)
            await NetOperations.catch_up(outer)

    asyncio.run(go())


def test_the_summary_counts_the_reserved_and_its_longest_is_among_the_launched():
    gate = Gate()
    net = NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str), Place("Jobs", str, ["j"]), Place("Done", str),
        Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True),
        Transition("Work", gate.function, inputs=[Arcs.take("order", "Jobs")], outputs=[Arcs.output("out", "Done")]),
    ])

    async def go():
        await NetOperations.fire(net, "Approve")
        await NetOperations.fire(net, "Work")
        summary = NetOperations.in_flight_summary(net)
        assert (summary.reserved, summary.in_flight) == (1, 1)
        assert summary.longest is not None and summary.longest.transition == "Work", "the reservation is older"
        gate.open.set()
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)

    asyncio.run(go())


def test_a_reservation_has_no_real_time_limit_and_its_limit_runs_from_its_launch():
    seen_left: list[float] = []

    def function(order: str, firing) -> str:
        seen_left.append(firing.real_time_left)
        return order

    net = NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str),
        Transition("Approve", function, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("out", "Approved")],
                   waits_for_launch=True, real_time_limit=1000.0, inline=True),
    ])

    async def go():
        handle = await NetOperations.fire(net, "Approve")
        assert handle._flight.firing_ids.deadline is None, "no deadline while reserved"
        await NetOperations.launch(net, "Approve", wait=True)
        assert 999.0 < seen_left[0] <= 1000.0

    asyncio.run(go())


def test_a_copy_treats_a_reservation_and_a_firing_in_flight_as_never_made():
    gate = Gate()

    def work(order: str) -> str:  # a function, which a copy shares, where a bound method's gate would be copied
        return gate.function(order)

    net = NetOperations.build([
        Place("Orders", str, ["a", "b", "c"]), Place("Approved", str), Place("Jobs", str, ["j", "k"]), Place("Done", str),
        Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True),
        Transition("Work", work, inputs=[Arcs.take("order", "Jobs")], outputs=[Arcs.output("out", "Done")],
                   priority=1),
    ])

    async def go():
        NetOperations.switch_off(net, "Work")
        await NetOperations.fire(net, "Approve")
        NetOperations.switch_on(net, "Work")
        work = await NetOperations.fire(net, "Work")
        assert gate.entered.wait(5)
        for copied in (deepcopy(net), copy.copy(net), net.model_copy(), NestedNets.duplicate(net)):
            # The five tokens the build seeded have ids 1 to 5; a copy numbers its tokens as a restore
            # does, from 6, the counter as the build left it.
            assert (copied.place("Orders").tokens, copied.place("Orders").token_ids) == (["a", "b", "c"], (6, 7, 8))
            assert (copied.place("Jobs").tokens, copied.place("Jobs").token_ids) == (["j", "k"], (9, 10)), (
                "each token back in its place, where it was among the others, with the id a restore gives it"
            )
            assert NetOperations.firings_reserved(copied) == () and NetOperations.firings_in_flight(copied) == ()
            assert copied.in_flight == set()
            assert FiringCounts.of_net(copied) == Counts(), "the copy's counts do not count them"
            assert [EnablingDegrees.room(copied, each) for each in copied.transitions] == [1, 1], "the room is right"
            NetOperations.switch_off(copied, "Work")
            assert TransitionStatuses.of(copied, "Approve").outranked_by is None, "no firing in flight outranks it"
        assert net.place("Orders").tokens == ["b", "c"] and net.in_flight == {"Work"}, "the original is as it was"
        assert FiringCounts.of_net(net) == Counts(reserved=2, launched=1, landed=0, failed=0)
        assert work is not None and work.outcome is None
        gate.open.set()
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)

    asyncio.run(go())


def test_a_copy_puts_back_a_net_a_reservation_took_and_the_net_inside_drops_its_own():
    inner = approvals()
    outer = NetOperations.build([
        Place("Here", Net, [inner], nested=True, stepping="passive"), Place("There", Net, nested=True),
        Transition("Move", move, inputs=[Arcs.take("crate", "Here")],
                   outputs=[Arcs.output("out", "There", passes_on="crate")], waits_for_launch=True),
    ])

    async def go():
        await NetOperations.fire(inner, "Approve")
        await NetOperations.fire(outer, "Move")
        for copied in (deepcopy(outer), pickle.loads(pickle.dumps(outer))):
            [carried] = copied.place("Here").tokens
            assert carried is not inner and carried.net_id != inner.net_id, "a copy of the net, back in its place"
            assert carried.place("Orders").tokens == ["a", "b", "c"] and NetOperations.firings_reserved(carried) == ()
            assert FiringCounts.of_net(carried) == Counts() and FiringCounts.of_net(copied) == Counts()
            assert NetOperations.net_held_by(carried) == (), "no firing holds the copy"
            await NetOperations.fire(copied, "Move")
            assert NetOperations.firings_reserved(copied)[0].transition == "Move", "the copy reserves afresh"
        assert outer.place("Here").tokens == [] and NetOperations.firings_reserved(inner)

    asyncio.run(go())


# --- D. launched ----------------------------------------------------------------------------------


def test_a_launch_hands_back_the_handle_fire_did_and_tells_launched_without_tokens():
    net = approvals(auto_concurrency=2)

    async def go():
        first = await NetOperations.fire(net, "Approve")
        second = await NetOperations.fire(net, "Approve")
        events(net)
        NetParams.set(net, "rate", 2.0)
        launched = await NetOperations.launch(net, firing=second.id, value="go", wait=True)
        assert launched is second and second.outcome is not None and second.outcome.landed
        assert first.reserved, "the firing named, not the oldest"
        assert net.place("Approved").tokens == ["b:'go':2.0"], "the parameter is read at the launch"
        told = events(net, Launched, Landed)
        assert isinstance(told[0], Launched) and told[0].firing == second.id
        assert told[0].tokens is None and told[0].launch_value == "go"
        assert isinstance(told[1], Landed)
        assert FiringCounts.of_net(net) == Counts(reserved=2, launched=1, landed=1, failed=0)

    asyncio.run(go())


@pytest.mark.parametrize("value", [None, True, False, 0, 3, -2.5, "", "text"])
def test_a_launch_hands_its_value_to_the_transition_function_as_launch_value(value):
    net = approvals()

    async def go():
        await NetOperations.fire(net, "Approve")
        await NetOperations.launch(net, "Approve", value=value, wait=True)
        assert net.place("Approved").tokens == [f"a:{value!r}:1.0"]

    asyncio.run(go())


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, [1], {"a": 1}, b"x", object()])
def test_a_launch_value_of_another_kind_is_refused_before_anything_happens(value):
    net = approvals()

    async def go():
        await NetOperations.fire(net, "Approve")
        with pytest.raises(ValueError, match="a launch hands its firing nothing, true or false, a finite number or a text"):
            await NetOperations.launch(net, "Approve", value=value)
        assert NetOperations.firings_reserved(net) and not NetOperations.firings_in_flight(net)

    asyncio.run(go())


def test_a_launch_names_a_transition_or_a_firing_and_not_both():
    net = approvals()

    async def go():
        with pytest.raises(TypeError, match="one of the two"):
            await NetOperations.launch(net)
        with pytest.raises(TypeError, match="one of the two"):
            await NetOperations.launch(net, "Approve", firing=1)

    asyncio.run(go())


def test_a_firing_launched_at_once_has_no_launch_value():
    def function(crate: int, firing) -> int:
        assert firing.launch_value is None
        return crate

    net = NetOperations.build([
        Place("Crates", int, [1]), Place("Shipped", int),
        Transition("Ship", function, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Shipped")]),
    ])
    asyncio.run(NetOperations.fire(net, "Ship", wait=True))
    assert net.place("Shipped").tokens == [1]


def test_a_launch_is_refused_naming_the_net_and_the_reservation_stands():
    net = approvals(auto_concurrency=1)
    net_label = f"#{net.net_id}"

    async def go():
        with pytest.raises(NotReservedError) as nothing:
            await NetOperations.launch(net, "Approve")
        assert str(nothing.value) == (
            f"launching 'Approve' is refused: transition 'Approve' of net '{net_label}' has no firing reserved; a "
            f"launch launches a firing that waits for it"
        )
        assert (nothing.value.net, nothing.value.transition, nothing.value.firing) == (net_label, "Approve", None)
        with pytest.raises(NotReservedError, match="transition 'Ship' of net .* does not wait for its launch"):
            await NetOperations.launch(net, "Ship")
        with pytest.raises(NotReservedError, match="firing 7 of net .* is not reserved") as unknown:
            await NetOperations.launch(net, firing=7)
        assert (unknown.value.transition, unknown.value.firing) == (None, 7)
        with pytest.raises(UnknownTransitionError):
            await NetOperations.launch(net, "Nowhere")
        shipped = await NetOperations.fire(net, "Ship", wait=True)
        with pytest.raises(NotReservedError):
            await NetOperations.launch(net, firing=shipped.id)
        reserved = await NetOperations.fire(net, "Approve")
        await NetOperations.launch(net, firing=reserved.id, wait=True)
        with pytest.raises(NotReservedError):
            await NetOperations.launch(net, firing=reserved.id)

    asyncio.run(go())


def test_a_launch_is_refused_while_an_abandoned_function_runs_in_the_tree():
    gate = Gate()
    worker = NetOperations.build([
        Place("Jobs", str, ["j"]), Place("Done", str),
        Transition("Work", gate.function, inputs=[Arcs.take("order", "Jobs")], outputs=[Arcs.output("out", "Done")]),
    ])
    net = NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str),
        Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True),
        Place("Workers", Net, [worker], nested=True, stepping="passive"),
    ])

    async def go():
        await NetOperations.fire(net, "Approve")
        await NetOperations.fire(worker, "Work")
        assert gate.entered.wait(5)
        await NetOperations.cancel_in_flight(worker)  # its function runs on, abandoned
        with pytest.raises(FunctionStillRunningError):
            await NetOperations.launch(net, "Approve")
        assert NetOperations.firings_reserved(net), "the reservation stands"
        gate.open.set()

    asyncio.run(go())


def test_a_launch_in_a_net_held_still_is_refused_as_a_fire_there_is():
    gate = Gate()
    inner = NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str), Place("Jobs", str, ["j"]), Place("Done", str),
        Transition("Approve", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True),
        Transition("Work", gate.function, inputs=[Arcs.take("order", "Jobs")], outputs=[Arcs.output("out", "Done")]),
    ])
    outer = NetOperations.build([
        Place("Here", Net, [inner], nested=True, stepping="passive"), Place("There", Net, nested=True),
        Transition("Move", lambda crate: crate, inputs=[Arcs.take("crate", "Here")], outputs=[Arcs.output("out", "There")]),
    ])

    async def go():
        await NetOperations.fire(inner, "Approve")
        await NetOperations.fire(inner, "Work")
        assert await NetOperations.fire(outer) is None, "Move waits for the token, holding the net inside still"
        with pytest.raises(NetHeldError):
            await NetOperations.launch(inner, "Approve")
        assert NetOperations.firings_reserved(inner), "the reservation stands"
        gate.open.set()
        while NetOperations.firings_in_flight(inner):
            await NetOperations.until_returned(inner)
            await NetOperations.catch_up(inner)

    asyncio.run(go())


# --- E. ended without a launch ---------------------------------------------------------------------


def test_a_cancellation_ends_a_reservation_as_cancelled_its_tokens_back():
    net = approvals()

    async def go():
        handle = await NetOperations.fire(net, "Approve")
        events(net)
        ended = await NetOperations.cancel_in_flight(net)
        assert ended == [handle] and handle.outcome is not None and handle.outcome.kind == "cancelled"
        assert not handle.reserved
        assert net.place("Orders").tokens == ["a", "b", "c"], "its token back where it stood"
        told = events(net)
        assert len(told) == 1 and isinstance(told[0], Failed)
        assert (told[0].kind, told[0].abandoned) == ("cancelled", False)
        assert FiringCounts.of_net(net) == Counts(reserved=1, launched=0, landed=0, failed=1)
        assert NetOperations.firings_reserved(net) == ()

    asyncio.run(go())


def test_a_cancellation_reaches_a_reservation_in_a_net_inside():
    inner = approvals()
    outer = NetOperations.build([Place("Inside", Net, [inner], nested=True)], record_events=True)

    async def go():
        await NetOperations.fire(outer)
        ended = await NetOperations.cancel_in_flight(outer)
        assert [each.transition for each in ended] == ["Approve"] and ended[0].path
        assert inner.place("Orders").tokens == ["a", "b", "c"]
        failed = [event for event in outer.drain_events() if isinstance(event, Nested) and isinstance(event.event, Failed)]
        assert [each.event.kind for each in failed] == ["cancelled"]

    asyncio.run(go())


# --- G. controls ------------------------------------------------------------------------------------


def test_a_launch_control_of_each_kind_hands_the_value_its_kind_carries():
    assert ControlSpec.launch("Approve", "Approve").to_command(True) == Launch("Approve", None), "a button none"
    toggle = ControlSpec.launch("Approve", "Rush", kind="toggle")
    assert toggle.action == "launch" and toggle.to_command(True) == Launch("Approve", True)
    assert ControlSpec.launch("Approve", "Rate", kind="slider").to_command(2.5) == Launch("Approve", 2.5)
    assert ControlSpec.launch("Approve", "Note", kind="text").to_command("hi") == Launch("Approve", "hi")
    select = ControlSpec.launch("Approve", "How", kind="select", config={"options": ["fast", "slow"]})
    assert select.to_command("slow") == Launch("Approve", "slow")


def test_a_notebook_button_hands_its_control_none_whatever_its_action():
    pytest.importorskip("marimo")
    from petritype.marimo_controls import drain_controls

    class Widget:
        def __init__(self, value):
            self.value = value

    handed: list = []
    controls = {
        "launch": ControlSpec("Approve", "button", "Go", lambda value: handed.append(("launch", value)), action="launch"),
        "fire": ControlSpec("Ship", "button", "Ship", lambda value: handed.append(("fire", value)), action="fire"),
    }

    async def run():
        ctx = RunContext(net=approvals(), inbox=asyncio.Queue())
        drain_controls(controls, {"launch": Widget(True), "fire": Widget(True)}, ctx, {})
        assert handed == [("launch", None), ("fire", None)]

    asyncio.run(run())


def test_a_launch_command_launches_the_oldest_reservation_and_is_refused_as_launch_is(caplog):
    net = approvals(auto_concurrency=2)

    async def go():
        first = await NetOperations.fire(net, "Approve")
        await NetOperations.fire(net, "Approve")
        inbox: asyncio.Queue = asyncio.Queue()
        ctx = RunContext(net, inbox=inbox)
        inbox.put_nowait(Launch("Approve", 7))
        assert Runner.drain_inbox(ctx) == 1 and ctx.n_launched == 1
        assert [each.firing for each in NetOperations.firings_in_flight(net)] == [first.id]
        inbox.put_nowait(Launch("Ship"))
        assert Runner.drain_inbox(ctx) == 0, "refused, and dropped"
        assert "does not wait for its launch" in caplog.text
        with pytest.raises(NotReservedError):
            inbox.put_nowait(Launch(firing=99))
            Runner.drain_inbox(RunContext(net, inbox=inbox, strict=True))
        with pytest.raises(ValueError, match="a launch hands its firing"):
            inbox.put_nowait(Launch("Approve", math.nan))
            Runner.drain_inbox(RunContext(net, inbox=inbox, strict=True))
        await NetOperations.wait(net, [first])
        assert net.place("Approved").tokens == ["a:7:1.0"]

    asyncio.run(go())


# --- I. drawn ----------------------------------------------------------------------------------------


def test_the_box_of_a_transition_that_waits_has_its_row():
    net = approvals()
    rows = [row for row, _what in NodeLabel.transition_rows(net.transition_named("Approve"))]
    assert rows == ["Approve", "waits for launch", "(seen)"]
    assert "waits for launch" not in [row for row, _ in NodeLabel.transition_rows(net.transition_named("Ship"))]


def test_a_transition_with_a_reservation_is_drawn_light_goldenrod_and_its_token_stays_marked_in_its_place():
    net = approvals()

    async def go():
        handle = await NetOperations.fire(net, "Approve")
        node_attrs, _edges = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        assert node_attrs(net.transition_named("Approve"))["fillcolor"] == "lightgoldenrod1"
        assert node_attrs(net.transition_named("Ship"))["fillcolor"] == "lightgreen"
        label = node_attrs(net.place("Orders"))["label"]
        assert label.endswith(f"b\nc\na (held by firing {handle.id})"), "after the place's own tokens"
        await NetOperations.launch(net, "Approve")
        node_attrs, _edges = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        assert node_attrs(net.transition_named("Approve"))["fillcolor"] == "gold", "a firing in flight wins"

    asyncio.run(go())


def test_a_transition_with_a_reservation_keeps_the_outline_of_its_landing():
    net = approvals(auto_concurrency=2)

    async def go():
        await NetOperations.fire(net, "Approve")
        await NetOperations.launch(net, "Approve", wait=True)
        await NetOperations.fire(net, "Approve")
        node_attrs, _edges = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        attrs = node_attrs(net.transition_named("Approve"))
        assert (attrs["fillcolor"], attrs["color"], attrs["penwidth"]) == ("lightgoldenrod1", "magenta", "3"), (
            "it landed last, and has a firing reserved"
        )
        shipping = node_attrs(net.transition_named("Ship"))
        assert (shipping["fillcolor"], shipping["color"], shipping["penwidth"]) == ("lightgreen", "black", "1")

    asyncio.run(go())


def test_a_token_held_is_marked_in_its_place_whoever_holds_it():
    gate = Gate()

    def work(job: str, rate: list[str]) -> str:
        return gate.function(job)

    net = NetOperations.build([
        Place("Orders", str, ["a"]), Place("Approved", str), Place("Jobs", str, ["j"]), Place("Done", str),
        Place("Rates", str, ["shared", "own"]),
        Transition("Approve", lambda order, rate: order, inputs=[Arcs.take("order", "Orders"), Arcs.read("rate", "Rates")],
                   outputs=[Arcs.output("out", "Approved")], waits_for_launch=True),
        Transition("Work", work, inputs=[Arcs.take("job", "Jobs"), Arcs.read("rate", "Rates", list_of="all")],
                   outputs=[Arcs.output("out", "Done")]),
    ])

    async def go():
        reserved = await NetOperations.fire(net, "Approve")
        launched = await NetOperations.fire(net, "Work")
        assert reserved is not None and launched is not None and gate.entered.wait(5)
        shared, own = net.place("Rates").token_ids
        both = [holder.firing for holder in NetOperations.token_held_by(net, "Rates", shared)]
        assert sorted(both) == sorted([reserved.id, launched.id])
        node_attrs, _edges = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        assert node_attrs(net.place("Rates"))["label"].splitlines()[2:] == [
            f"shared (held by firings {both[0]} and {both[1]})", f"own (held by firing {launched.id})",
        ], "a token a launched firing reads is marked as a reserved one is"
        gate.open.set()
        while NetOperations.firings_in_flight(net):
            await NetOperations.until_returned(net)
            await NetOperations.catch_up(net)

    asyncio.run(go())
