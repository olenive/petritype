"""A hold is for a firing in flight (rules/nets-inside-nets.md, rule 21).

``Eat``, in the net around, takes the token at ``Dock`` that carries the worker net,
or carries it one level deeper. The worker has a firing of ``Work`` in flight and one
reserved. ``Eat`` waits for the token, and a choice of the net around holds the worker
still, so the reservation cannot be launched. Once the firing in flight has landed,
``Eat`` waits only for the reservation, and the next choice of the net around (an
unnamed ``fire``, a ``step`` or a step of a run) ends the hold: the reservation is
launched, the worker is held again while that firing is in flight, and once it lands
``Eat`` takes the token. A wait that only the launch or the cancel of a firing
reserved can end holds no net still; one for a token a launched firing reads still
does, as before.

Every transition function that must be held open waits on a gate the test opens.
"""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, Counts, Enabling, ExecutionMode, FreeTokenWaiting, LaunchWaiting, ManualTime, Net, NetOperations,
    Place, RunContext, Runner, Transition, TransitionStatuses, petri_net,
)
from petritype.core.firings import Firing
from petritype.core.net_components import Firable, NestedNets, NetHeldError
from petritype.core.waiting import Waits
from tests.test_runner_owner import result
from tests.test_the_wire_tells_the_clock import AT_NINE, loaded

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)

WAITING = Enabling(enabled=True, waiting_for_free_token=True)
BUSY_WHY = (
    "a token whose net, at any depth, has a firing in flight is taken only by an arc that only passes its tokens on, "
    "of a transition that has one try and does not wait for its launch. Fire it again once that firing has landed"
)


def reserved_inside(waiting: object, depth: int) -> bool:
    """Whether ``waiting`` is the reservation of ``Work`` in the worker on ``Dock``,
    ``depth`` levels deeper."""
    return isinstance(waiting, LaunchWaiting) and waiting.transition == "Work" and (
        [step.place for step in waiting.path] == ["Dock", *(["Seats"] * depth)]
    )


def worker(gates: dict[int, threading.Event]) -> Net:
    """``In -(Work)-> Out``, ``In`` holding the keys of ``gates``; ``Work`` waits for
    its launch, two firings at once, and the transition function of the firing that
    took ``x`` waits for ``gates[x]``."""

    def work(x: int) -> int:
        assert gates[x].wait(5), "the test never opened the gate"
        return x

    return NetOperations.build([
        Place("In", int, list(gates), port=True), Place("Out", int, port=True),
        Transition("Work", work, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=True, auto_concurrency=2),
    ], template="Worker")


def carrying(work: Net, depth: int) -> Net:
    """The net the token at ``Dock`` carries: ``work`` itself, or, ``depth`` levels
    deeper, a net whose token carries the net one level less deep."""
    for _ in range(depth):
        work = NetOperations.build([Place("Seats", Net, [work], nested=True, port=True)], template="Middle")
    return work


def around(carried: Net, *places: Place, eat: Optional[Transition] = None, more: tuple = ()) -> Net:
    """``Dock -(Eat)-> Gone``, ``Dock`` passive, so that only the program drives the
    worker."""
    eat = eat if eat is not None else Transition(
        "Eat", lambda m: 1, inputs=[Arcs.take("m", "Dock")], outputs=[Arcs.output("n", "Gone")],
    )
    return NetOperations.build([
        Place("Dock", Net, [carried], nested=True, stepping="passive"), Place("Gone", int), *places, eat, *more,
    ])


def held_by(net: Net) -> str:
    return f"transition 'Eat' of net '#{net.net_id}' is firable and waits"


def standing(net: Net, name: str) -> Enabling:
    return TransitionStatuses.of(net, name).enabling


async def in_flight_and_reserved(work: Net) -> tuple[Firing, Firing]:
    """A firing of ``Work`` in flight, which took 1, and one reserved, which took 2."""
    await NetOperations.fire(work, "Work")
    flying = await NetOperations.launch(work, "Work")
    reserved = await NetOperations.fire(work, "Work")
    assert not flying.reserved and reserved.reserved
    return flying, reserved


async def choose(net: Net, how: str) -> None:
    """A choice of ``net`` that launches nothing: an unnamed ``fire``, or a ``step``."""
    if how == "fire":
        assert await NetOperations.fire(net) is None
    else:
        assert await NetOperations.step(net) == []


async def lands(net: Net, firing: Firing) -> None:
    await NetOperations.wait(net, [firing])
    assert firing.outcome is not None and firing.outcome.landed, firing.outcome


async def assert_held(work: Net, net: Net, reserved: Optional[Firing] = None) -> None:
    """``work`` is held still by ``Eat`` of ``net``: a launch and an unnamed fire are
    refused, and a reservation stands."""
    assert Firable.holder(work) == held_by(net)
    for refused in (NetOperations.launch(work, "Work"), NetOperations.fire(work)):
        with pytest.raises(NetHeldError) as held:
            await refused
        assert (held.value.transition, held.value.around) == ("Eat", f"#{net.net_id}")
    if reserved is not None:
        assert reserved.reserved, "the reservation stands"


# --- the hold ends once only a reservation is left ------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["fire", "step"])
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
async def test_a_hold_ends_at_the_next_choice_once_its_transition_waits_only_for_a_reservation(depth, how):
    gates = {1: threading.Event(), 2: threading.Event()}
    work = worker(gates)
    net = around(carrying(work, depth))
    flying, reserved = await in_flight_and_reserved(work)
    await choose(net, how)
    await assert_held(work, net, reserved)
    gates[1].set()
    await lands(work, flying)
    await assert_held(work, net, reserved)  # until the next choice of the net around
    await choose(net, how)
    assert standing(net, "Eat") == WAITING, "Eat still waits for the token, now for the reservation"
    assert Firable.holder(work) is None, "a wait that only the reservation can end holds nothing"
    launched = await NetOperations.launch(work, "Work")
    assert launched.id == reserved.id and not reserved.reserved
    await choose(net, how)
    await assert_held(work, net)  # again, while the launched firing is in flight
    gates[2].set()
    await lands(work, reserved)
    if how == "fire":
        eaten = [await NetOperations.fire(net, wait=True)]
    else:
        eaten = await NetOperations.step(net, wait=True)
    assert [(firing.transition, firing.outcome.landed) for firing in eaten if firing.outcome] == [("Eat", True)]
    assert net.place("Dock").tokens == [] and net.place("Gone").tokens == [1]
    assert work.place("Out").tokens == [1, 2] and Firable.holder(work) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT], ids=["sequential", "concurrent"])
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
async def test_a_step_of_a_run_ends_the_hold_and_the_run_ends_waiting_for_the_launch(depth, mode):
    """Each run waits for the firing in flight in the worker, which the program
    launched, holding the worker still meanwhile, and lands it (since 2026-12-14; it
    ended at once, the firing still in flight); then it ends once nothing more can
    launch. While the reservation stands it says so, and the hold ends at its step once
    the firing in flight has landed."""
    gates = {1: threading.Event(), 2: threading.Event()}
    work = worker(gates)
    net = around(carrying(work, depth))
    flying, reserved = await in_flight_and_reserved(work)

    def run() -> Any:
        return asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode)))

    running = run()
    for _ in range(50):
        await asyncio.sleep(0)
    assert not running.done(), "the run waits for the firing in flight"
    await assert_held(work, net, reserved)
    gates[1].set()
    summary = await asyncio.wait_for(running, 5)
    assert flying.outcome is not None and flying.outcome.landed, "the run landed it"
    assert (summary.quiesced, summary.counts) == (False, Counts(landed=1))
    assert reserved_inside(summary.waiting, depth)
    assert Firable.holder(work) is None, "its step ended the hold"
    summary = await asyncio.wait_for(run(), 5)
    assert not summary.quiesced, "it neither stalls nor spins"
    assert reserved_inside(summary.waiting, depth)
    await NetOperations.launch(work, "Work")
    running = run()
    for _ in range(50):
        await asyncio.sleep(0)
    assert not running.done(), "the run waits for the launched firing"
    inside = "" if depth == 0 else ", a net inside net 'Middle'"
    found = NetOperations.waiting(net)
    assert isinstance(found, FreeTokenWaiting) and found.words == (
        f"transition 'Eat' waits for a free token: a firing of transition 'Work' is in flight in net 'Worker'{inside}, "
        f"which a token it would take at place 'Dock' carries, until it lands, and {BUSY_WHY}"
    )
    await assert_held(work, net)
    gates[2].set()
    summary = await asyncio.wait_for(running, 5)
    assert summary.quiesced and summary.counts == Counts(reserved=1, launched=1, landed=2)
    assert reserved.outcome is not None and reserved.outcome.landed
    assert net.place("Gone").tokens == [1] and Firable.holder(work) is None


# --- a firing in flight alone holds as before -------------------------------------------------------


@pytest.mark.asyncio
async def test_a_hold_for_a_firing_in_flight_alone_lasts_until_its_transition_is_offered():
    gates = {1: threading.Event()}
    work = worker(gates)
    net = around(work)
    await NetOperations.fire(work, "Work")
    flying = await NetOperations.launch(work, "Work")
    await choose(net, "fire")
    await assert_held(work, net)
    gates[1].set()
    await lands(work, flying)
    await assert_held(work, net)
    eaten = await NetOperations.fire(net, wait=True)
    assert eaten is not None and eaten.transition == "Eat" and eaten.outcome is not None and eaten.outcome.landed
    assert net.place("Gone").tokens == [1] and Firable.holder(work) is None


# --- mixed cases ------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_with_two_carriers_both_nets_are_held_while_one_has_a_firing_in_flight_and_neither_after():
    """``Eat`` takes one carrier from ``Dock`` and one from ``Shed``: the first's
    net has a firing in flight, the second's only a reservation. Every net the binding
    carries is held while one has a firing in flight; once it has landed, neither is."""
    busy_gates, idle_gates = {1: threading.Event()}, {1: threading.Event()}
    busy, idle = worker(busy_gates), worker(idle_gates)
    net = around(busy, Place("Shed", Net, [idle], nested=True, stepping="passive"), eat=Transition(
        "Eat", lambda m, n: 1, inputs=[Arcs.take("m", "Dock"), Arcs.take("n", "Shed")],
        outputs=[Arcs.output("o", "Gone")],
    ))
    await NetOperations.fire(busy, "Work")
    flying = await NetOperations.launch(busy, "Work")
    reserved = await NetOperations.fire(idle, "Work")
    await choose(net, "fire")
    await assert_held(busy, net)
    await assert_held(idle, net, reserved)
    busy_gates[1].set()
    await lands(busy, flying)
    await choose(net, "fire")
    assert Firable.holder(busy) is None and Firable.holder(idle) is None
    launched = await NetOperations.launch(idle, "Work")
    await choose(net, "fire")
    await assert_held(busy, net)  # the free one's too, as while the first was in flight
    await assert_held(idle, net)
    idle_gates[1].set()
    await lands(idle, launched)
    eaten = await NetOperations.fire(net, wait=True)
    assert eaten is not None and eaten.transition == "Eat"
    assert net.place("Gone").tokens == [1] and net.place("Shed").tokens == []


def looking(gate: threading.Event, waits_for_launch: bool) -> tuple[tuple[Place, ...], Transition, Transition]:
    """``Eat`` takes the carrier and the paper; ``Look``, once, reads the paper, its
    transition function waiting for ``gate``."""

    def look(ticket: int, paper: str) -> int:
        assert gate.wait(5), "the test never opened the gate"
        return ticket

    places = (Place("Papers", str, ["p"]), Place("Tickets", int, [1]), Place("Used", int))
    eat = Transition("Eat", lambda m, paper: 1, inputs=[Arcs.take("m", "Dock"), Arcs.take("paper", "Papers")],
                     outputs=[Arcs.output("n", "Gone")])
    look_transition = Transition(
        "Look", look, inputs=[Arcs.take("ticket", "Tickets"), Arcs.read("paper", "Papers")],
        outputs=[Arcs.output("used", "Used")], waits_for_launch=waits_for_launch,
    )
    return places, eat, look_transition


@pytest.mark.asyncio
async def test_a_hold_lasts_while_its_transition_waits_for_a_token_a_launched_firing_reads():
    """``Eat`` also waits for the paper ``Look`` reads: the worker stays held after its
    firing in flight lands, though it has a reservation, until ``Look`` has landed."""
    gates, look_gate = {1: threading.Event(), 2: threading.Event()}, threading.Event()
    work = worker(gates)
    places, eat, look = looking(look_gate, waits_for_launch=False)
    net = around(work, *places, eat=eat, more=(look,))
    reading = await NetOperations.fire(net, "Look")
    flying, reserved = await in_flight_and_reserved(work)
    await choose(net, "fire")
    await assert_held(work, net, reserved)
    gates[1].set()
    await lands(work, flying)
    await choose(net, "fire")
    await assert_held(work, net, reserved)  # Look must land too
    look_gate.set()
    await lands(net, reading)
    await choose(net, "fire")
    assert Firable.holder(work) is None, "now only the reservation is left"
    await NetOperations.launch(work, "Work")
    gates[2].set()
    await lands(work, reserved)
    eaten = await NetOperations.fire(net, wait=True)
    assert eaten is not None and eaten.transition == "Eat" and net.place("Gone").tokens == [1]


@pytest.mark.asyncio
async def test_a_wait_for_a_token_a_reserved_firing_reads_holds_nothing():
    """``Look`` is reserved, reading the paper ``Eat`` would take: once the worker's
    firing in flight has landed, ``Eat`` waits only for firings reserved, ``Look`` and
    the worker's, and holds nothing."""
    gates, look_gate = {1: threading.Event(), 2: threading.Event()}, threading.Event()
    work = worker(gates)
    places, eat, look = looking(look_gate, waits_for_launch=True)
    net = around(work, *places, eat=eat, more=(look,))
    reading = await NetOperations.fire(net, "Look")
    assert reading.reserved
    flying, reserved = await in_flight_and_reserved(work)
    await choose(net, "fire")
    await assert_held(work, net, reserved)
    gates[1].set()
    await lands(work, flying)
    await choose(net, "fire")
    assert Firable.holder(work) is None
    await NetOperations.launch(work, "Work")
    gates[2].set()
    await lands(work, reserved)
    assert await NetOperations.cancel(net, "Look") is reading
    eaten = await NetOperations.fire(net, wait=True)
    assert eaten is not None and eaten.transition == "Eat" and net.place("Gone").tokens == [1]


# --- a run fires what a hold it ends lets launch --------------------------------------------------------


def lifting(gate: threading.Event, moving: bool) -> tuple[Net, Net]:
    """The box, on ``Boxes``, inner first, has ``Work`` in flight on a thread, which
    waits on ``gate``, and ``Note``, enabled. ``Ship`` takes the box and the order
    ``Check``, reserved, reads; it waits for both, and a choice holds the box still.
    ``Release``, inline, opens the gate and waits until ``Work``'s thread has ended, so
    that ``Work`` lands after the choice of the round that launched ``Release``."""
    started: list[threading.Thread] = []
    begun = threading.Event()

    def work(job: int) -> int:
        started.append(threading.current_thread())
        begun.set()
        assert gate.wait(5), "the test never opened the gate"
        return job

    def release(token: int) -> int:
        assert begun.wait(5), "Work never began"
        gate.set()
        started[0].join(5)
        assert not started[0].is_alive(), "Work's thread never ended"
        return token

    box = NetOperations.build([
        Place("Jobs", int, [1]), Place("Worked", int), Place("Notes", int), Place("Noted", int),
        Transition("Work", work, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("worked", "Worked")],
                   real_time_limit=600),
        Transition("Note", lambda note: note, inputs=[Arcs.take("note", "Notes")],
                   outputs=[Arcs.output("noted", "Noted")], inline=True),
    ], exposed=True)
    outer = NetOperations.build([
        Place("Orders", int, [7]), Place("Boxes", Net, [box], nested=True), Place("Shipped", int),
        Place("Releases", int), Place("Released", int),
        Transition("Check", lambda order: None, inputs=[Arcs.read("order", "Orders")], inline=True,
                   waits_for_launch=True, priority=2),
        Transition("Ship", lambda box, order: order, inputs=[Arcs.take("box", "Boxes"), Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("shipped", "Shipped")], inline=True),
        Transition("Release", release, inputs=[Arcs.take("token", "Releases")],
                   outputs=[Arcs.output("released", "Released")], inline=True),
    ], exposed=True, clock=Clock.simulated(NINE, rate=1 if moving else 0, source=ManualTime(NINE)))
    return outer, box


@pytest.mark.asyncio
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT], ids=["sequential", "concurrent"])
async def test_a_run_fires_in_a_net_whose_hold_its_round_ended_though_the_round_changed_nothing_else(mode, moving):
    """The round that launches ``Release`` lands ``Work`` after its choice, the box
    still held; the next round changes nothing but the hold, which its choice ends,
    ``Ship`` waiting only for the reservation then. A round more fires ``Note``, so the
    run goes on and fires it, and then waits for ``Check``'s launch (rules/firing.md 4:
    it ends once nothing it can launch or land remains)."""
    gate = threading.Event()
    outer, box = lifting(gate, moving)
    assert (await NetOperations.fire(outer, "Check")).reserved
    assert not (await NetOperations.fire(box, "Work")).reserved
    assert await NetOperations.fire(outer) is None, "the choice holds the box"
    NestedNets.put(box, "Notes", [1])
    NestedNets.put(outer, "Releases", [1])
    try:
        summary = await asyncio.wait_for(Runner.run(RunContext(outer, mode=mode)), 5)
    finally:
        gate.set()
    assert box.place("Worked").tokens == [1] and outer.place("Released").tokens == [1]
    assert box.place("Noted").tokens == [1], "the run ended before the launch its last round's choice let"
    assert (summary.quiesced, summary.waiting is not None and summary.waiting.transition) == (False, "Check")
    assert Firable.holder(box) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT], ids=["sequential", "concurrent"])
async def test_a_round_more_that_launches_nothing_ends_the_run_whatever_the_reading_said(mode, monkeypatch):
    """Were the reading to say a round more would launch something where the next
    choice launches nothing, the run goes on once and then ends: it never spins.
    ``Check``, reserved, reads the order ``Charge`` waits for, and the reading is
    made to say yes every time."""
    reads: list[Net] = []

    def always(net: Net) -> bool:
        reads.append(net)
        return True

    monkeypatch.setattr(Waits, "would_launch", staticmethod(always))
    net = NetOperations.build([
        Place("Boxes", Net, [NetOperations.build([Place("Idle", int)])], nested=True),
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Check", lambda order: None, inputs=[Arcs.read("order", "Orders")], inline=True,
                   waits_for_launch=True, priority=2),
        Transition("Charge", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True),
    ])
    summary = await asyncio.wait_for(Runner.run(RunContext(net, mode=mode)), 5)
    assert (summary.quiesced, summary.waiting is not None and summary.waiting.transition) == (False, "Check")
    assert reads == [net], "read once, by the round after the reservation"


# --- the runner's started net goes on as the library's run does -----------------------------------------


class Gate:
    """An async transition function that waits until the test opens it."""

    def __init__(self) -> None:
        self.open = asyncio.Event()

    async def work(self, job: int) -> int:
        await self.open.wait()
        return job


def boxed(gate: Gate) -> Net:
    """``lifting`` without ``Release``: ``Work``, in the box, is async and waits for
    ``gate``, so that the test lands it before the run's first turn; ``Check``,
    reserved, reads the order ``Ship`` would take with the box."""
    box = NetOperations.build([
        Place("Jobs", int, [1]), Place("Worked", int), Place("Notes", int), Place("Noted", int),
        Transition("Work", gate.work, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("worked", "Worked")]),
        Transition("Note", lambda note: note, inputs=[Arcs.take("note", "Notes")],
                   outputs=[Arcs.output("noted", "Noted")], inline=True),
    ], exposed=True)
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Boxes", Net, [box], nested=True), Place("Shipped", int),
        Transition("Check", lambda order: None, inputs=[Arcs.read("order", "Orders")], inline=True,
                   waits_for_launch=True, priority=2),
        Transition("Ship", lambda box, order: order, inputs=[Arcs.take("box", "Boxes"), Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("shipped", "Shipped")], inline=True),
    ], exposed=True)


def stopped(lines: list[dict]) -> dict:
    [found] = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
    return found


@pytest.mark.asyncio
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
async def test_a_started_net_fires_in_a_net_whose_hold_its_turn_ended_where_the_landing_came_first(moving):
    """``Work`` lands before the run's first turn, the box still held; that turn's
    choice ends the hold and fires nothing, ``Ship`` waiting only for the reservation.
    A turn more fires ``Note``, so the run takes it, and then stops waiting for
    ``Check``'s launch, as the library's run ends (rules/firing.md 4)."""
    gate = Gate()

    @petri_net(name="boxed")
    def factory() -> Net:
        return boxed(gate)

    clock = {"kind": "simulated", "start": AT_NINE, **({"rate": 1} if moving else {})}
    h = await loaded(factory, clock=clock, real_time=ManualTime(NINE) if moving else None, net="boxed")
    outer = h.owner._loaded.outer.net
    box = outer.place("Boxes").tokens[0]
    address = {"nested_id": result(await h.send("get_state"))["marking"]["places"]["Boxes"]["tokens"][0]["nets"][0][
        "nested_id"
    ]}
    assert result(await h.send("fire", {"transition": "Check"}))["reserved"] == [{"firing": 1, "transition": "Check"}]
    assert not (await NetOperations.fire(box, "Work")).reserved
    assert result(await h.send("step", land=False))["firings"] == [], "the choice holds the box, its wake held"
    assert Firable.holder(box) == held_by(outer).replace("'Eat'", "'Ship'")
    await h.send("inject", {"place": "Notes", "token": 1, **address})
    gate.open.set()
    await h.land()
    assert box.place("Worked").tokens == [1], "Work landed before the run began"
    found = stopped(await h.send("start"))
    assert box.place("Noted").tokens == [1], "the run stopped before the launch its turn's choice let"
    assert (found["reason"], found["waiting"]["kind"], found["waiting"]["transition"]) == ("waiting", "launch", "Check")
    assert Firable.holder(box) is None


@pytest.mark.asyncio
async def test_a_turn_more_that_launches_nothing_stops_the_started_net_whatever_the_reading_said(monkeypatch):
    """Were the reading to say a turn more would launch something where the next
    turn's choice launches nothing, the started net takes that turn and then stops:
    it never spins."""
    reads: list[Net] = []

    def always(net: Net) -> bool:
        reads.append(net)
        if len(reads) > 3:
            raise RuntimeError("the run spins")  # stops it, failed, rather than hang the test
        return True

    @petri_net(name="till")
    def factory() -> Net:
        return NetOperations.build([
            Place("Boxes", Net, [NetOperations.build([Place("Idle", int)])], nested=True),
            Place("Orders", int, [7]), Place("Paid", int),
            Transition("Check", lambda order: None, inputs=[Arcs.read("order", "Orders")], inline=True,
                       waits_for_launch=True, priority=2),
            Transition("Charge", lambda order: order, inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("paid", "Paid")], inline=True),
        ])

    h = await loaded(factory, clock={"kind": "simulated", "start": AT_NINE}, net="till")
    outer = h.owner._loaded.outer.net
    monkeypatch.setattr(Waits, "would_launch", staticmethod(always))
    found = stopped(await h.send("start"))
    assert (found["reason"], found["waiting"]["transition"]) == ("waiting", "Check")
    assert reads == [outer], "read once, by the turn after the reservation"
