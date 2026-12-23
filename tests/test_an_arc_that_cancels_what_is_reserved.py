"""An arc that takes and cancels what is reserved (rules/arcs.md, rule 3 and the
input arcs' drawing; rules/enabling.md, rule 8; rules/nets-inside-nets.md, rule 20).

``Arcs.take(..., cancels_reserved=True)`` is the designer's way to consume a token
whose net, at any depth, has a firing reserved. The arc is not held back by such a
reservation; a firing in flight there still holds it back. As its firing lands, once
its result fits, every firing reserved in the nets of the tokens it took, at any
depth, is cancelled, consumed or passed on, each told as any cancelled firing is and
before the firing's own landing. A firing that fails cancels nothing. The arc writes
``cancels reserved`` at its tail, and the wire's topology carries
``"cancels_reserved": true``.
"""

import asyncio
import threading
from typing import Any, Optional

import pytest
from pydantic import ValidationError

from petritype import (
    AbandonedFunctions,
    Arcs,
    CarrierBusyError,
    Enabling,
    NestedNets,
    Net,
    NetOperations,
    PassOn,
    Place,
    PlaceLimits,
    SubnetPlace,
    Transition,
    TransitionFailedError,
    TransitionStatuses,
    petri_net,
)
from petritype.core.events import Failed, Landed, Nested, PathStep, Port
from petritype.core.net_components import InputArc, OutputArc
from petritype.runner import protocol as wire
from petritype.runner.translate import Topologies
from tests.test_runner_owner import Harness

WAITING = Enabling(enabled=True, waiting_for_free_token=True)
FREE = Enabling(enabled=True, enabling_degree=1)
CANCELLED = "the firing was cancelled before it landed"


def worker(
    template: str = "Worker", tokens: tuple = (1,), concurrency: int = 1, gate: Optional[threading.Event] = None,
    capacity: Optional[int] = None, transition: str = "Work",
) -> Net:
    """``In -(Work)-> Out``, ``Work`` waiting for its launch; its transition
    function waits for ``gate`` where one is given."""

    def work(x: int) -> int:
        if gate is not None:
            assert gate.wait(5), "the test never opened the gate"
        return x

    return NetOperations.build([
        Place("In", int, list(tokens), port=True, capacity=capacity), Place("Out", int, port=True),
        Transition(transition, work, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=True, auto_concurrency=concurrency),
    ], template=template)


def carrying(work: Net, depth: int) -> Net:
    """The net the token at ``Dock`` carries: ``work`` itself, or, ``depth`` levels
    deeper, a net whose token carries the net one level less deep."""
    for _ in range(depth):
        work = NetOperations.build([Place("Seats", Net, [work], nested=True, port=True)], template="Middle")
    return work


def around(carried: list, *transitions: Transition) -> Net:
    return NetOperations.build([
        Place("Dock", Net, carried, nested=True, stepping="passive"),
        Place("Yard", Net, nested=True, stepping="passive"), Place("Gone", int), *transitions,
    ])


def eat(declared: bool = True) -> Transition:
    """Takes the carrier and passes nothing on, cancelling what is reserved in it where
    ``declared``."""
    return Transition("Eat", lambda m: 1, inputs=[Arcs.take("m", "Dock", cancels_reserved=declared)],
                      outputs=[Arcs.output("n", "Gone")])


def count(ms: list[Net]) -> int:
    return len(ms)


def sweep() -> Transition:
    """An arc that takes all, cancelling what is reserved."""
    return Transition("Eat", count, inputs=[Arcs.take("ms", "Dock", list_of="all", cancels_reserved=True)],
                      outputs=[Arcs.output("n", "Gone")])


def move() -> Transition:
    """Takes the carrier and passes it on to ``Yard``, cancelling what is reserved in it."""
    return Transition("Move", lambda m: PassOn(m), inputs=[Arcs.take("m", "Dock", cancels_reserved=True)],
                      outputs=[Arcs.output("m", "Yard", passes_on="m")])


def standing(net: Net, name: str) -> Enabling:
    return TransitionStatuses.of(net, name).enabling


def cancelled(firing: Any) -> bool:
    outcome = firing.outcome
    return (
        outcome is not None and not outcome.landed and outcome.kind == "cancelled"
        and isinstance(outcome.error, TransitionFailedError) and CANCELLED in str(outcome.error.__cause__)
    )


def told(events: list) -> list[tuple]:
    """Each ``Failed`` of a net inside and each ``Landed`` of the net's own, in the
    order its record keeps them: ``("failed", path, nested id, firing, kind)`` and
    ``("landed", transition)``."""
    found: list[tuple] = []
    for event in events:
        if isinstance(event, Nested) and isinstance(event.event, Failed):
            found.append(("failed", event.path, event.nested_id, event.event.firing, event.event.kind))
        elif isinstance(event, Landed):
            found.append(("landed", event.transition))
    return found


# --- the declaration --------------------------------------------------------------------------------


class TestTheDeclaration:

    def test_an_arc_that_takes_declares_it_and_none_does_unless_it_says_so(self):
        assert Arcs.take("m", "Dock", cancels_reserved=True).cancels_reserved is True
        assert Arcs.take("ms", "Dock", list_of="all", cancels_reserved=True).cancels_reserved is True
        assert Arcs.take("m", "Dock").cancels_reserved is False
        assert Arcs.read("m", "Dock").cancels_reserved is False

    @pytest.mark.parametrize("declared, words", [
        ({"does": "read"}, "read arc 'm'"),
        ({"does": "read", "list_of": "all"}, "survey arc 'm'"),
        ({"does": "inhibit"}, "inhibitor arc 'm'"),
    ])
    def test_no_other_input_arc_may(self, declared, words):
        with pytest.raises(ValidationError, match=(
            f"{words} on 'Dock' declares cancels_reserved; only an arc that takes consumes the tokens it is "
            r"handed, so only it cancels the firings reserved in the nets they carry. Take the token, "
            r"Arcs.take\(\.\.\., cancels_reserved=True\), or leave the declaration out"
        )):
            InputArc(name="m", place="Dock", cancels_reserved=True, **declared)

    def test_neither_may_an_output_arc_nor_a_read_or_an_inhibit(self):
        with pytest.raises(ValidationError, match="cancels_reserved"):
            OutputArc(name="n", place="Gone", **{"cancels_reserved": True})
        for make in (Arcs.read, Arcs.inhibit, Arcs.output):
            with pytest.raises(TypeError, match="cancels_reserved"):
                make("m", "Dock", **{"cancels_reserved": True})

    def test_it_is_true_or_false(self):
        assert InputArc(name="m", place="Dock", cancels_reserved=True).cancels_reserved is True
        with pytest.raises(ValidationError, match="cancels_reserved"):
            InputArc(name="m", place="Dock", **{"cancels_reserved": 1})

    def test_the_build_refuses_it_on_a_place_that_holds_no_nets(self):
        with pytest.raises(ValueError) as refused:
            NetOperations.build([
                Place("Crates", int, [1]), Place("Gone", int),
                Transition("Eat", lambda m: 1, inputs=[Arcs.take("m", "Crates", cancels_reserved=True)],
                           outputs=[Arcs.output("n", "Gone")]),
            ])
        assert (
            "the input arc 'm' from 'Crates' to transition 'Eat' declares cancels_reserved, but its place holds "
            "no nets: it cancels the firings reserved in the nets a nested place's tokens carry. Leave the "
            "declaration out, or take from a nested place"
        ) in str(refused.value)

    @pytest.mark.parametrize("nested", [True, False])
    def test_a_port_of_a_subnet_place_counts_by_its_own_nested(self, nested):
        def build() -> Net:
            return NetOperations.build([
                SubnetPlace("Hangar", NetOperations.build([Place("Bay", Net, nested=nested, port=True)])),
                Place("Gone", int),
                Transition("Eat", lambda m: 1, inputs=[Arcs.take("m", Port("Hangar", "Bay"), cancels_reserved=True)],
                           outputs=[Arcs.output("n", "Gone")]),
            ])

        if nested:
            assert build().transitions[0].inputs[0].cancels_reserved
        else:
            with pytest.raises(ValueError, match="port 'Bay' of 'Hangar'.*declares cancels_reserved.*holds no nets"):
                build()


# --- what it lets through ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("declared", [True, False], ids=["declared", "not declared"])
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
async def test_a_reservation_holds_back_only_the_arc_that_does_not_declare_it(depth, declared):
    work = worker()
    net = around([carrying(work, depth)], eat(declared))
    await NetOperations.fire(work, "Work")
    assert standing(net, "Eat") == (FREE if declared else WAITING)
    if declared:
        return
    with pytest.raises(CarrierBusyError) as refused:
        await NetOperations.fire(net, "Eat")
    assert str(refused.value).endswith(
        "unless every token the arc takes is passed on, so that the firing lands in the tree it began in, or the "
        "arc declares that it cancels what is reserved. Fire it again once that firing has landed or has been "
        "cancelled."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
async def test_a_firing_in_flight_inside_still_holds_it_back(depth):
    gate = threading.Event()
    work = worker(gate=gate)
    net = around([carrying(work, depth)], eat())
    await NetOperations.fire(work, "Work")
    launched = await NetOperations.launch(work, "Work")
    try:
        assert standing(net, "Eat") == WAITING
        with pytest.raises(CarrierBusyError, match="a firing of transition 'Work' is in flight in net 'Worker'"):
            await NetOperations.fire(net, "Eat")
    finally:
        gate.set()
    await NetOperations.wait(work, [launched])
    assert standing(net, "Eat") == FREE
    eaten = await NetOperations.fire(net, "Eat", wait=True)
    assert eaten is not None and eaten.outcome is not None and eaten.outcome.landed
    assert launched.outcome is not None and launched.outcome.landed, "nothing was left to cancel"


@pytest.mark.asyncio
async def test_a_refusal_names_the_firing_in_flight_and_passes_over_a_reservation():
    """The arc takes two carriers: the first has ``Work`` reserved, the second ``Run`` in
    flight. A fire by name is refused for ``Run``, the reservation being no reason."""
    gate = threading.Event()
    reserved, running = worker(template="Reserved"), worker(template="Running", gate=gate, transition="Run")
    net = around([reserved, running], Transition(
        "Eat", count, inputs=[Arcs.take("ms", "Dock", list_of=2, cancels_reserved=True)],
        outputs=[Arcs.output("n", "Gone")],
    ))
    await NetOperations.fire(reserved, "Work")
    await NetOperations.fire(running, "Run")
    launched = await NetOperations.launch(running, "Run")
    try:
        assert standing(net, "Eat") == WAITING
        with pytest.raises(CarrierBusyError) as refused:
            await NetOperations.fire(net, "Eat")
        assert refused.value.holder == "Run"
        assert "a firing of transition 'Run' is in flight in net 'Running'" in str(refused.value)
        assert "reserved in" not in str(refused.value)
    finally:
        gate.set()
    await NetOperations.wait(running, [launched])
    eaten = await NetOperations.fire(net, "Eat", wait=True)
    assert eaten is not None and eaten.outcome is not None and eaten.outcome.landed


# --- when it cancels, and what is told --------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
async def test_a_consuming_take_cancels_each_reservation_told_before_it_lands(depth):
    work = worker(tokens=(1, 2), concurrency=2)
    carried = carrying(work, depth)
    net = around([carried], eat())
    net.record_events = True
    outside: list[tuple] = []
    NetOperations.observe(net, lambda event, path, inner: outside.append((type(event).__name__, path, inner)), inside=True)
    own: list = []
    NetOperations.observe(work, lambda event, path, inner: own.append(event))
    first = await NetOperations.fire(work, "Work")
    second = await NetOperations.fire(work, "Work")
    net.drain_events()
    outside.clear()
    own.clear()

    eaten = await NetOperations.fire(net, "Eat", wait=True)

    assert eaten is not None and eaten.outcome is not None and eaten.outcome.landed
    assert cancelled(first) and cancelled(second), "each handle says it was cancelled"
    assert not NetOperations.firings_reserved(work) and work.place("In").tokens == [1, 2], "its tokens are back"
    assert net.place("Dock").tokens == [] and net.place("Gone").tokens == [1], "the carrier is consumed"
    path = (PathStep("Dock", 1, ""),) + ((PathStep("Seats", 1, ""),) if depth else ())
    assert told(net.drain_events()) == [
        ("failed", path, work.net_id, 1, "cancelled"), ("failed", path, work.net_id, 2, "cancelled"),
        ("landed", "Eat"),
    ], "each reservation's end is in the record before the landing"
    assert [(name, way, inner is work) for name, way, inner in outside if name in ("Failed", "Landed")] == [
        ("Failed", path, True), ("Failed", path, True), ("Landed", (), False),
    ], "and told to the observers around in that order"
    assert [(type(event).__name__, event.firing, event.kind) for event in own if isinstance(event, Failed)] == [
        ("Failed", 1, "cancelled"), ("Failed", 2, "cancelled"),
    ], "on its net's own stream"


@pytest.mark.asyncio
async def test_an_arc_that_takes_all_cancels_in_the_order_it_took_each_net_before_the_nets_inside_it():
    """Two carriers; the first carries ``Crate``, whose own ``Pack`` is reserved and
    whose token at ``Seats`` carries a worker with two reservations; the second a
    worker with one."""
    deep = worker(template="Deep", tokens=(1, 2), concurrency=2)
    crate = NetOperations.build([
        Place("Box", int, [7]), Place("Packed", int),
        Place("Seats", Net, [deep], nested=True, port=True),
        Transition("Pack", lambda b: b, inputs=[Arcs.take("b", "Box")], outputs=[Arcs.output("p", "Packed")],
                   waits_for_launch=True),
    ], template="Crate")
    other = worker(template="Other")
    net = around([crate, other], sweep())
    net.record_events = True
    reserved = [
        await NetOperations.fire(other, "Work"), await NetOperations.fire(deep, "Work"),
        await NetOperations.fire(deep, "Work"), await NetOperations.fire(crate, "Pack"),
    ]
    net.drain_events()
    assert standing(net, "Eat") == FREE
    eaten = await NetOperations.fire(net, "Eat", wait=True)
    assert eaten is not None and eaten.outcome is not None and eaten.outcome.landed
    assert all(cancelled(firing) for firing in reserved)
    crate_path, other_path = (PathStep("Dock", 1, ""),), (PathStep("Dock", 2, ""),)
    assert told(net.drain_events()) == [
        ("failed", crate_path, crate.net_id, 1, "cancelled"),
        ("failed", crate_path + (PathStep("Seats", 2, ""),), deep.net_id, 1, "cancelled"),
        ("failed", crate_path + (PathStep("Seats", 2, ""),), deep.net_id, 2, "cancelled"),
        ("failed", other_path, other.net_id, 1, "cancelled"),
        ("landed", "Eat"),
    ]
    assert crate.place("Box").tokens == [7] and deep.place("In").tokens == [1, 2] and other.place("In").tokens == [1]


@pytest.mark.asyncio
async def test_a_carrier_taken_at_a_subnets_port_is_told_through_the_subnet():
    """The carrier rests in the port ``Bay`` of the subnet place ``Hangar``, whose ids
    are the subnet's: the step down to its net is the subnet's, under ``Hangar``."""
    work = worker()
    hangar = NetOperations.build([Place("Bay", Net, [work], nested=True, port=True, stepping="passive")])
    net = NetOperations.build([
        SubnetPlace("Hangar", hangar), Place("Gone", int),
        Transition("Eat", lambda m: 1, inputs=[Arcs.take("m", Port("Hangar", "Bay"), cancels_reserved=True)],
                   outputs=[Arcs.output("n", "Gone")]),
    ])
    net.record_events = True
    reservation = await NetOperations.fire(work, "Work")
    net.drain_events()
    await NetOperations.fire(net, "Eat", wait=True)
    assert cancelled(reservation)
    assert told(net.drain_events()) == [
        ("failed", (PathStep("Hangar"), PathStep("Bay", 1, "")), work.net_id, 1, "cancelled"), ("landed", "Eat"),
    ]


@pytest.mark.asyncio
async def test_a_reservation_that_held_a_carrier_is_cancelled_then_the_one_in_that_carrier():
    """``Hold`` in the carried net is reserved and holds, passed on, a token whose net
    has ``Work`` reserved: once ``Hold`` is cancelled that token is back, and ``Work``
    is cancelled too, so that nothing reserved leaves with the net."""
    inner = worker(template="Inner")
    shed = NetOperations.build([
        Place("Bench", Net, [inner], nested=True, stepping="passive"),
        Place("Shelf", Net, nested=True, stepping="passive"),
        Transition("Hold", lambda w: PassOn(w), inputs=[Arcs.take("w", "Bench")],
                   outputs=[Arcs.output("w", "Shelf", passes_on="w")], waits_for_launch=True),
    ], template="Shed")
    net = around([shed], eat())
    net.record_events = True
    work = await NetOperations.fire(inner, "Work")
    hold = await NetOperations.fire(shed, "Hold")
    assert shed.place("Bench").tokens == [], "Hold holds the token that carries Inner"
    net.drain_events()
    await NetOperations.fire(net, "Eat", wait=True)
    assert cancelled(hold) and cancelled(work)
    path = (PathStep("Dock", 1, ""),)
    assert told(net.drain_events()) == [
        ("failed", path, shed.net_id, 1, "cancelled"),
        ("failed", path + (PathStep("Bench", 1, ""),), inner.net_id, 1, "cancelled"),
        ("landed", "Eat"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
async def test_a_token_passed_on_arrives_with_its_reservations_cancelled_and_their_tokens_back(depth):
    work = worker(tokens=(1, 2), concurrency=2)
    carried = carrying(work, depth)
    net = around([carried], move())
    net.record_events = True
    reserved = [await NetOperations.fire(work, "Work"), await NetOperations.fire(work, "Work")]
    net.drain_events()
    assert standing(net, "Move") == FREE
    moved = await NetOperations.fire(net, "Move", wait=True)
    assert moved is not None and moved.outcome is not None and moved.outcome.landed
    assert net.place("Yard").tokens == [carried] and net.place("Dock").tokens == []
    assert all(cancelled(firing) for firing in reserved)
    assert not NetOperations.firings_reserved(work) and work.place("In").tokens == [1, 2]
    path = (PathStep("Dock", 1, ""),) + ((PathStep("Seats", 1, ""),) if depth else ())
    assert told(net.drain_events()) == [
        ("failed", path, work.net_id, 1, "cancelled"), ("failed", path, work.net_id, 2, "cancelled"),
        ("landed", "Move"),
    ], "told where the token was taken from, before the landing"
    again = await NetOperations.fire(work, "Work")
    assert again.reserved, "the net goes on where it arrived"
    await NetOperations.cancel(work, "Work")


@pytest.mark.asyncio
async def test_the_transition_function_s_writes_land_after_the_cancel_within_the_places_limits():
    """``In`` holds 3. ``Work`` reserved took token 1, so ``In`` holds 2 there and 1 out;
    the transition function puts 9 into it through its reach, which reserved the room for
    it. As the firing lands token 1 is back in its place, then 9 lands, the newest: 3,
    its capacity, nothing coming."""
    work = worker(tokens=(1, 2), capacity=3)

    def function(m: Net) -> Any:
        NestedNets.put(m, "In", [9])
        return PassOn(m)

    net = NetOperations.build([
        Place("Dock", Net, [work], nested=True, stepping="passive"),
        Place("Yard", Net, nested=True, stepping="passive"),
        Transition("Move", function, inputs=[Arcs.take("m", "Dock", cancels_reserved=True,
                                                   reaches=[Arcs.reach("In", at_most=1)])],
                   outputs=[Arcs.output("m", "Yard", passes_on="m")]),
    ])
    reservation = await NetOperations.fire(work, "Work")
    assert work.place("In").tokens == [2]
    moved = await NetOperations.fire(net, "Move", wait=True)
    assert moved is not None and moved.outcome is not None and moved.outcome.landed, moved.outcome
    assert cancelled(reservation)
    assert work.place("In").tokens == [1, 2, 9]
    held = PlaceLimits.holding(work, "In")
    assert (held.present, held.out, held.coming) == (3, 0, 0)


@pytest.mark.asyncio
async def test_a_reservation_the_transition_function_moved_in_through_its_reach_stands():
    """``Board`` takes the bus, cancelling what is reserved in it, and passes on into its
    ``Seats`` the worker ``p`` took, whose ``Work`` is reserved: the bus's ``Go`` is
    cancelled, and ``Work``, which was not in the bus when the firing was about to land,
    stands where it arrived."""
    work = worker()
    bus = NetOperations.build([
        Place("Seats", Net, nested=True, port=True), Place("Fuel", int, [1]), Place("Spent", int),
        Transition("Go", lambda f: f, inputs=[Arcs.take("f", "Fuel")], outputs=[Arcs.output("s", "Spent")],
                   waits_for_launch=True),
    ], template="Bus")
    net = NetOperations.build([
        Place("Dock", Net, [work], nested=True, stepping="passive"),
        Place("Buses", Net, [bus], nested=True, stepping="passive"),
        Transition("Board", lambda p, b: PassOn(b) if NestedNets.put(b, "Seats", [PassOn(p)]) == [] else None,
                   inputs=[Arcs.take("p", "Dock"),
                           Arcs.take("b", "Buses", cancels_reserved=True, reaches=[Arcs.reach("Seats", passes_on="p")])],
                   outputs=[Arcs.output("b", "Buses", passes_on="b")]),
    ])
    reservation = await NetOperations.fire(work, "Work")
    go = await NetOperations.fire(bus, "Go")
    boarded = await NetOperations.fire(net, "Board", wait=True)
    assert boarded is not None and boarded.outcome is not None and boarded.outcome.landed
    assert cancelled(go) and bus.place("Fuel").tokens == [1]
    assert reservation.outcome is None and NetOperations.firings_reserved(work)
    assert bus.place("Seats").tokens == [work]
    launched = await NetOperations.launch(work, "Work", wait=True)
    assert launched.outcome is not None and launched.outcome.landed


def raises(m: Net) -> int:
    raise RuntimeError("the transition function fails")


@pytest.mark.asyncio
@pytest.mark.parametrize("fails, output, kind", [
    (raises, {}, "transition_function"),
    (lambda m: "not a number", {}, "result"),
    (lambda m: [1], {"at_least": 2, "at_most": 3}, "result"),
], ids=["its transition function raises", "its result is of no output's type", "its result is too few for its arc"])
async def test_a_firing_that_fails_cancels_nothing(fails, output, kind):
    work = worker()
    net = around([work], Transition("Eat", fails, inputs=[Arcs.take("m", "Dock", cancels_reserved=True)],
                                    outputs=[Arcs.output("n", "Gone", **output)]))
    reservation = await NetOperations.fire(work, "Work")
    eaten = await NetOperations.fire(net, "Eat", wait=True)
    assert eaten is not None and eaten.outcome is not None and eaten.outcome.kind == kind, eaten.outcome
    assert reservation.outcome is None and NetOperations.firings_reserved(work), "it stands"
    assert net.place("Dock").tokens == [work] and work.place("In").tokens == []
    launched = await NetOperations.launch(work, "Work", wait=True)
    assert launched.outcome is not None and launched.outcome.landed


# --- the deep cancel leaves nothing reserved, a held carrier's net included -------------------------


class Gate:
    """A transition function that waits on its thread until the test opens the gate:
    ``entered`` once it runs, ``open`` to let it return."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()

    def wait(self) -> None:
        self.entered.set()
        assert self.open.wait(5), "the test never opened the gate"

    async def is_entered(self) -> None:
        assert await asyncio.to_thread(self.entered.wait, 5), "the transition function never started"


async def lets_go(net: Net, where: Net) -> None:
    """The one abandoned function of ``where`` returns, and a call on ``net`` lands."""
    [record] = AbandonedFunctions.of(where)
    await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
    await NetOperations.catch_up(net)


def holder(kind: str, gate: Gate) -> Transition:
    """``Hold`` holds the carrier at ``Dock`` while its transition function waits for
    ``gate``: it takes it, cancelling what is reserved, and consumes it; it reads it; or
    it takes it and passes it on to ``Yard``."""

    def function(m: Net) -> Any:
        gate.wait()
        return PassOn(m) if kind == "passes on" else 1

    if kind == "takes":
        inputs, outputs = [Arcs.take("m", "Dock", cancels_reserved=True)], [Arcs.output("n", "Gone")]
    elif kind == "reads":
        inputs, outputs = [Arcs.read("m", "Dock")], [Arcs.output("n", "Gone")]
    else:
        inputs, outputs = [Arcs.take("m", "Dock")], [Arcs.output("m", "Yard", passes_on="m")]
    return Transition("Hold", function, inputs=inputs, outputs=outputs)


def ends(events: list) -> list[tuple]:
    """Each ``Failed`` in a net's record, its own and those of the nets inside it, in
    order: ``(path, transition, firing, kind)``, the path ``()`` for its own."""
    found: list[tuple] = []
    for event in events:
        path, event = (event.path, event.event) if isinstance(event, Nested) else ((), event)
        if isinstance(event, Failed):
            found.append((path, event.transition, event.firing, event.kind))
    return found


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [1, 2], ids=["in the carried net", "one level deeper"])
@pytest.mark.parametrize("kind", ["takes", "reads", "passes on"])
async def test_a_deep_cancel_cancels_a_reservation_inside_a_carrier_a_firing_in_flight_holds(kind, depth):
    """``Hold`` is in flight holding the carrier, which ``cancel_in_flight`` puts back as it
    cancels ``Hold``, whose function keeps it until it returns; the reservation in the
    carrier's net, or one level deeper, is cancelled at the first call after, and told so,
    its path where the carrier stands."""
    gate = Gate()
    work = worker()
    carried = carrying(work, depth - 1)
    net = around([carried], holder(kind, gate))
    net.record_events = True
    reservation = await NetOperations.fire(work, "Work")
    hold = await NetOperations.fire(net, "Hold")
    net.drain_events()
    try:
        ended = await NetOperations.cancel_in_flight(net)
    finally:
        gate.open.set()
    assert [firing.transition for firing in ended] == ["Hold", "Work"]
    assert cancelled(hold) and reservation.reserved and work.place("In").tokens == []
    await lets_go(net, net)
    assert cancelled(reservation)
    assert not NetOperations.firings_reserved(work) and work.place("In").tokens == [1]
    assert net.place("Dock").tokens == [carried]
    path = (PathStep("Dock", 1, ""),) + ((PathStep("Seats", 1, ""),) if depth == 2 else ())
    assert ends(net.drain_events()) == [((), "Hold", 1, "cancelled"), (path, "Work", 1, "cancelled")]


@pytest.mark.asyncio
async def test_a_deep_cancel_looks_into_a_carrier_a_firing_in_a_net_inside_holds():
    """``Hold`` is in flight in the shed, a net a token carries, and holds, passed on, the
    carrier of the worker whose ``Work`` is reserved."""
    gate = Gate()
    work = worker()
    shed = around([work], holder("passes on", gate))
    net = NetOperations.build([Place("Sheds", Net, [shed], nested=True, stepping="passive")])
    net.record_events = True
    reservation = await NetOperations.fire(work, "Work")
    hold = await NetOperations.fire(shed, "Hold")
    net.drain_events()
    try:
        ended = await NetOperations.cancel_in_flight(net)
    finally:
        gate.open.set()
    assert [firing.transition for firing in ended] == ["Hold", "Work"]
    assert cancelled(hold) and reservation.reserved
    await lets_go(net, shed)
    assert cancelled(reservation) and not NetOperations.firings_reserved(work)
    shed_path = (PathStep("Sheds", 1, ""),)
    assert ends(net.drain_events()) == [
        (shed_path, "Hold", 1, "cancelled"), (shed_path + (PathStep("Dock", 1, ""),), "Work", 1, "cancelled"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["reset", "load"])
async def test_a_reset_and_a_load_tell_the_reservation_inside_a_held_carrier_cancelled(method):
    """The runner's ``reset`` and ``load`` cancel what is in flight first: ``Hold``'s
    ``failed``, then the worker's ``Work`` ``failed`` on its net's stream, where the
    carrier stands again, before ``reloaded``."""
    gate = Gate()

    @petri_net(name="held dock")
    def dock() -> Net:
        return around([worker()], holder("passes on", gate))

    h = Harness(dock)
    await h.loaded("held dock")
    loaded = h.owner._loaded
    assert loaded is not None
    [work] = loaded.outer.net.place("Dock").tokens
    await NetOperations.fire(work, "Work")
    await h.send("fire", {"transition": "Hold"}, land=False)
    await gate.is_entered()
    params = {"net": "held dock", "params": {}, "threads": 4} if method == "load" else None
    lines = await h.send(method, params, land=False)
    gate.open.set()
    told = [
        (line["method"], line["params"].get("nested_id"), line["params"].get("path"),
         line["params"]["event"] if line["method"] == "nested" else line["params"])
        for line in lines if "method" in line
    ]
    hold = next(index for index, (name, _id, _path, said) in enumerate(told)
                if name == "failed" and said["transition"] == "Hold")
    [work_failed] = [index for index, (name, nested, _path, said) in enumerate(told)
                     if name == "nested" and nested == str(work.net_id) and said["method"] == "failed"]
    reloaded = [name for name, *_rest in told].index("reloaded")
    assert hold < work_failed < reloaded
    _name, _id, path, said = told[work_failed]
    assert path == [{"place": "Dock", "token": "1", "net": ""}]
    assert (said["params"]["transition"], said["params"]["kind"]) == ("Work", "cancelled")
    assert not NetOperations.firings_reserved(work)
    await h.land()
    if h.returning:
        await h.returned()


# --- drawn ------------------------------------------------------------------------------------------


class TestTheDrawing:

    @pytest.fixture(autouse=True)
    def _needs_rustworkx(self):
        pytest.importorskip("rustworkx")

    @pytest.mark.parametrize("declared, marks", [
        ({}, {"taillabel": '"cancels reserved"'}),
        ({"list_of": 3}, {"taillabel": '"cancels reserved\\n3"'}),
        ({"list_of": "all"}, {"dir": "both", "arrowtail": "obox", "taillabel": '"cancels reserved"'}),
        ({"list_of": "all", "at_least": 2}, {"dir": "both", "arrowtail": "box", "taillabel": '"cancels reserved\\n2"'}),
    ], ids=["one token", "a number", "all", "all with a least"])
    def test_the_words_at_its_tail_on_a_line_above_any_number(self, declared, marks):
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks

        line = {"color": "black", "penwidth": "1"}
        assert ArcMarks.of(Arcs.take("m", "Dock", cancels_reserved=True, **declared)) == {**line, **marks}
        plain = ArcMarks.of(Arcs.take("m", "Dock", **declared))
        assert "cancels" not in plain.get("taillabel", ""), "nothing where it is not declared"

    def test_both_drawings_write_them(self, monkeypatch):
        from petritype.plotting.rustworkx_graph import RustworkxGraph, RustworkxInputArcData
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
        from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

        net = around([worker()], eat())
        _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        captured: dict = {}
        monkeypatch.setattr(RustworkxToGraphviz, "draw", lambda pydigraph, **attrs: captured.update(attrs))
        pydigraph = RustworkxGraph.from_net(net)
        SimpleGraphvizVisualization.graph(pydigraph)
        [data] = [data for _s, _t, data in pydigraph.weighted_edge_list() if isinstance(data, RustworkxInputArcData)]
        assert captured["edge_attr_fn"](data)["taillabel"] == arc_attrs(data)["taillabel"] == '"cancels reserved"'

    def test_graphviz_draws_the_words(self):
        import json
        import shutil
        import subprocess

        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        if shutil.which("dot") is None:
            pytest.skip("Graphviz is not installed")
        net = NetOperations.build([
            Place("Dock", Net, nested=True), Place("Gone", int),
            Transition("Eat", count, inputs=[Arcs.take("ms", "Dock", list_of=2, cancels_reserved=True)],
                       outputs=[Arcs.output("n", "Gone")]),
        ])
        _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), None, arc_attrs)
        result = subprocess.run(["dot", "-Tjson"], input=source.encode(), capture_output=True, check=True)
        assert b"Warning" not in result.stderr, result.stderr
        labels = [edge["taillabel"] for edge in json.loads(result.stdout)["edges"] if "taillabel" in edge]
        assert labels == ["cancels reserved\\n2"]


# --- on the wire ------------------------------------------------------------------------------------


class TestTheWire:

    def test_the_topology_carries_it_where_declared_and_nothing_otherwise(self):
        net = NetOperations.build([
            Place("Dock", Net, nested=True), Place("Yard", Net, nested=True), Place("Gone", int),
            Transition("Eat", lambda m, k: 1,
                       inputs=[Arcs.take("m", "Dock", cancels_reserved=True), Arcs.take("k", "Yard")],
                       outputs=[Arcs.output("n", "Gone")]),
        ])
        arcs = {(entry["direction"], entry["name"]): entry for entry in Topologies.of(net).wire()["arcs"]}
        assert arcs[("in", "m")] == {
            "name": "m", "place": "Dock", "transition": "Eat", "direction": "in", "does": "take",
            "cancels_reserved": True,
        }
        assert "cancels_reserved" not in arcs[("in", "k")] and "cancels_reserved" not in arcs[("out", "n")]

    @pytest.mark.parametrize("arc", [
        {"direction": "in", "does": "read"},
        {"direction": "in", "does": "inhibit", "count": 1},
        {"direction": "out", "count": 1},
        {"direction": "in", "does": "take", "cancels_reserved": False},
    ], ids=["a read", "an inhibitor arc", "an output arc", "false"])
    def test_a_reader_refuses_it_where_it_cannot_be(self, arc):
        given = {"name": "m", "place": "Dock", "transition": "Eat", "cancels_reserved": True, **arc}
        with pytest.raises(ValidationError, match="cancels_reserved"):
            wire.Arc.model_validate(given)

    @pytest.mark.parametrize("does", ["take", "consume"])
    def test_a_reader_reads_it_on_an_arc_that_takes_or_does_what_it_does_not_know(self, does):
        read = wire.Arc.model_validate({
            "name": "m", "place": "Dock", "transition": "Eat", "direction": "in", "does": does, "cancels_reserved": True,
        })
        assert read.cancels_reserved is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("passed_on", [False, True], ids=["consumed", "passed on"])
    async def test_the_cancelled_reservation_is_told_failed_on_its_nets_stream_before_the_landing(self, passed_on):
        @petri_net(name="cancelling dock")
        def dock() -> Net:
            return around([worker()], move() if passed_on else eat())

        h = Harness(dock)
        await h.loaded("cancelling dock")
        loaded = h.owner._loaded
        assert loaded is not None
        [work] = loaded.outer.net.place("Dock").tokens
        await NetOperations.fire(work, "Work")
        name = "Move" if passed_on else "Eat"
        lines = await h.send("fire", {"transition": name, "wait": True})
        methods = [
            (line["method"], line["params"].get("nested_id"), line["params"].get("path"),
             line["params"]["event"]["method"] if line["method"] == "nested" else None)
            for line in lines if "method" in line
        ]
        taken_from = [{"place": "Dock", "token": "1", "net": ""}]
        reserved = methods.index(("nested", str(work.net_id), taken_from, "reserved"))
        failed = methods.index(("nested", str(work.net_id), taken_from, "failed"))
        landed = methods.index(("landed", None, None, None))
        assert reserved < failed < landed
        [line] = [line for line in lines if line.get("method") == "nested" and line["params"]["event"]["method"] == "failed"]
        event = line["params"]["event"]["params"]
        assert (event["firing"], event["transition"], event["kind"]) == (1, "Work", "cancelled")
        assert not loaded.reserved, "nor does the runner keep it"
        after = [entry for entry in methods[landed + 1:] if entry[1] == str(work.net_id)]
        if passed_on:
            assert after and all(path == [{"place": "Yard", "token": "1", "net": ""}] for _m, _id, path, _e in after)
        else:
            assert after == [], "nothing is told of a net gone with its token"
