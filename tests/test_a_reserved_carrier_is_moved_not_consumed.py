"""A reservation inside a carried net (rules/enabling.md, rule 8; rules/nets-inside-nets.md,
rule 15): the net around may read the token that carries it and may move that token,
but not consume it, so the reservation is never lost.

``Work`` waits for its launch in the worker net, which the token at ``Dock`` carries,
or carries inside a net of its own one level deeper. An arc that takes the token
passes over it, the transition waiting for a free token, until the reservation is
launched and has landed or failed, or is cancelled; a fire by name is refused with
``CarrierBusyError``, on the wire ``carrier_busy``. An arc whose every token is passed
on (``PassingOn.whole``) takes it, and the reservation is launched where it arrives. A
read takes nothing and goes ahead. A transition function's removal of such a token fails its
firing. While a firing holds the net, a launch or a cancel of its reservation is refused.
"""

import asyncio
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs,
    Cancel,
    CarrierBusyError,
    Enabling,
    HeldByFiringError,
    InFlightError,
    NoSuchTokenError,
    Fire,
    Launch,
    NestedNets,
    Net,
    NetOperations,
    Place,
    Remove,
    Replace,
    RunContext,
    Runner,
    Transition,
    TransitionFailedError,
    TransitionStatuses,
    petri_net,
)
from petritype.core.net_components import PassingOn
from petritype.core.pass_on import PassOn
from petritype import ControlSpec, Extend, apply_control
from petritype.runtime import SetTokens, by_control
from tests.test_runner_owner import Harness

WAITING = Enabling(enabled=True, waiting_for_free_token=True)
FREE = Enabling(enabled=True, enabling_degree=1)


def worker(gate: Optional[threading.Event] = None, fails: bool = False) -> Net:
    """``In -(Work)-> Out``, ``Work`` waiting for its launch; its transition
    function waits for ``gate`` where one is given, and raises with
    ``fails``."""

    def work(x: int) -> int:
        if gate is not None:
            assert gate.wait(5), "the test never opened the gate"
        if fails:
            raise RuntimeError("the work fails")
        return x

    return NetOperations.build([
        Place("In", int, [1], port=True), Place("Out", int, port=True),
        Transition("Work", work, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=True),
    ], template="Worker")


def carrying(work: Net, depth: int) -> Net:
    """The net the token at ``Dock`` carries: ``work`` itself, or, ``depth`` levels
    deeper, a net whose token carries the net one level less deep."""
    for _ in range(depth):
        work = NetOperations.build([Place("Seats", Net, [work], nested=True, port=True)], template="Middle")
    return work


def around(carried: Net, *transitions: Transition) -> Net:
    return NetOperations.build([
        Place("Dock", Net, [carried], nested=True, stepping="passive"),
        Place("Yard", Net, nested=True, stepping="passive"), Place("Gone", int), *transitions,
    ])


def eat() -> Transition:
    """Takes the carrier and passes nothing on."""
    return Transition("Eat", lambda m: 1, inputs=[Arcs.take("m", "Dock")], outputs=[Arcs.output("n", "Gone")])


def count(ms: list[Net]) -> int:
    return len(ms)


def sweep() -> Transition:
    """A reset arc: takes every carrier and passes nothing on."""
    return Transition("Eat", count, inputs=[Arcs.take("ms", "Dock", list_of="all")], outputs=[Arcs.output("n", "Gone")])


def move(**declared: Any) -> Transition:
    """Takes the carrier and passes it on to ``Yard``, declaring ``declared`` too."""
    return Transition("Move", lambda m: PassOn(m), inputs=[Arcs.take("m", "Dock")],
                      outputs=[Arcs.output("m", "Yard", passes_on="m", **declared)])


def standing(net: Net, name: str) -> Enabling:
    return TransitionStatuses.of(net, name).enabling


async def landed(net: Net, name: str) -> None:
    firing = await NetOperations.fire(net, name, wait=True)
    assert firing.outcome is not None and firing.outcome.landed, firing.outcome


# --- consuming waits ---------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("settled", ["lands", "fails", "is cancelled"])
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
@pytest.mark.parametrize("taker", [eat, sweep], ids=["a take", "a reset arc"])
async def test_an_arc_that_consumes_a_carrier_waits_until_its_reservation_is_settled(taker, depth, settled):
    gate = threading.Event()
    work = worker(gate, fails=settled == "fails")
    carried = carrying(work, depth)
    net = around(carried, taker())
    reservation = await NetOperations.fire(work, "Work")
    inside = "" if depth == 0 else ", a net inside net 'Middle'"
    for _ in range(2):
        assert standing(net, "Eat") == WAITING, "enabled with degree 0, waiting for a free token"
        assert await NetOperations.fire(net) is None and await NetOperations.step(net) == [], "nothing launches it"
        with pytest.raises(CarrierBusyError) as refused:
            await NetOperations.fire(net, "Eat")
        assert (refused.value.transition, refused.value.holder) == ("Eat", "Work")
        assert (
            f"firing 'Eat' by name is refused: transition 'Eat' waits for a free token: a firing of transition "
            f"'Work' is reserved in net 'Worker'{inside}, which a token it would take at place 'Dock' carries, until "
            f"it lands or is cancelled, and an arc that takes passes over a token whose net, at any depth, has a "
            f"firing reserved, unless every token the arc takes is passed on, so that the firing lands in the tree "
            f"it began in, or the arc declares that it cancels what is reserved. Fire it again once that firing has "
            f"landed or has been cancelled."
        ) == str(refused.value)
        assert net.place("Dock").tokens == [carried] and NetOperations.firings_reserved(work)
        assert reservation.outcome is None
        if settled == "is cancelled":
            break
        launched = await NetOperations.launch(work, "Work")
        with pytest.raises(CarrierBusyError, match="is in flight in net 'Worker'"):
            await NetOperations.fire(net, "Eat")
        gate.set()
        await NetOperations.wait(work, [launched])
        assert launched.outcome is not None and launched.outcome.landed is (settled == "lands")
        break
    if settled == "is cancelled":
        await NetOperations.cancel(work, "Work")
    assert standing(net, "Eat") == FREE, "free once the reservation is settled"
    await landed(net, "Eat")
    assert net.place("Dock").tokens == [] and net.place("Gone").tokens == [1]


@pytest.mark.asyncio
async def test_a_take_passes_over_a_carrier_whose_net_has_a_firing_reserved_for_a_free_one():
    busy, free = worker(), worker()
    net = NetOperations.build([
        Place("Dock", Net, [busy, free], nested=True, stepping="passive"),
        Place("Taken", Net, nested=True, stepping="passive"),
        Transition("Take", lambda m: m, inputs=[Arcs.take("m", "Dock")], outputs=[Arcs.output("n", "Taken")]),
    ])
    await NetOperations.fire(busy, "Work")
    assert standing(net, "Take") == FREE
    await landed(net, "Take")
    assert net.place("Dock").tokens == [busy] and net.place("Taken").tokens == [free]
    await NetOperations.cancel(busy, "Work")


@pytest.mark.asyncio
async def test_a_fire_by_name_of_a_consumer_is_carrier_busy_on_the_wire():
    @petri_net(name="reserved dock")
    def dock() -> Net:
        return around(worker(), eat())

    h = Harness(dock)
    await h.loaded("reserved dock")
    loaded = h.owner._loaded
    assert loaded is not None
    net = loaded.outer.net
    [work] = net.place("Dock").tokens
    await NetOperations.fire(work, "Work")
    lines = await h.send("fire", {"transition": "Eat"})
    assert lines[-1]["error"]["code"] == "carrier_busy"
    assert "a firing of transition 'Work' is reserved in net 'Worker'" in lines[-1]["error"]["message"]
    assert net.place("Dock").tokens == [work]


# --- moving and reading are free ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
async def test_a_take_that_passes_on_every_token_moves_the_carrier_and_the_reservation_is_launched_there(depth):
    work = worker()
    carried = carrying(work, depth)
    net = around(carried, move())
    reservation = await NetOperations.fire(work, "Work")
    assert standing(net, "Move") == FREE
    await landed(net, "Move")
    assert net.place("Yard").tokens == [carried] and net.place("Dock").tokens == []
    assert NetOperations.firings_reserved(work) and reservation.outcome is None, "it travelled with its net"
    launched = await NetOperations.launch(work, "Work", wait=True)
    assert launched.outcome is not None and launched.outcome.landed and work.place("Out").tokens == [1]


@pytest.mark.asyncio
async def test_a_reach_entry_that_passes_on_every_token_into_a_net_passed_on_moves_the_carrier():
    """``Board`` moves the carrier into the bus's ``Seats`` through its reach, and the bus
    itself is passed on: both arcs' tokens stay in the tree."""
    work = worker()
    bus = NetOperations.build([Place("Seats", Net, nested=True, port=True)], template="Bus")
    net = NetOperations.build([
        Place("Dock", Net, [work], nested=True, stepping="passive"),
        Place("Buses", Net, [bus], nested=True, stepping="passive"),
        Transition("Board", lambda p, b: PassOn(b) if NestedNets.put(b, "Seats", [PassOn(p)]) == [] else None,
                   inputs=[Arcs.take("p", "Dock"), Arcs.take("b", "Buses", reaches=[Arcs.reach("Seats", passes_on="p")])],
                   outputs=[Arcs.output("b", "Buses", passes_on="b")]),
    ])
    reservation = await NetOperations.fire(work, "Work")
    assert standing(net, "Board") == FREE
    await landed(net, "Board")
    assert bus.place("Seats").tokens == [work] and net.place("Dock").tokens == []
    launched = await NetOperations.launch(work, "Work", wait=True)
    assert reservation.outcome is not None and launched.outcome is not None and launched.outcome.landed


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
async def test_a_read_goes_ahead_and_leaves_the_reservation_standing(depth):
    work = worker()
    carried = carrying(work, depth)
    net = around(carried, Transition("Look", lambda m: 1, inputs=[Arcs.read("m", "Dock")],
                                     outputs=[Arcs.output("n", "Gone")]))
    await NetOperations.fire(work, "Work")
    assert standing(net, "Look") == FREE
    await landed(net, "Look")
    assert net.place("Dock").tokens == [carried] and net.place("Gone").tokens == [1]
    assert NetOperations.firings_reserved(work)
    await NetOperations.cancel(work, "Work")


# --- an arc that may pass on only some waits ----------------------------------------------------------


def board(bus_out: Any) -> Transition:
    return Transition(
        "Move", lambda p, b: 1, inputs=[Arcs.take("p", "Dock"), Arcs.take("b", "Buses", reaches=[
            Arcs.reach("Seats", passes_on="p")])], outputs=[bus_out],
    )


SOME = {
    "an output arc with a least of 0": lambda: move(at_least=0),
    "an output arc with a most": lambda: move(at_most=1),
    "an output arc with a count equal to the arc's": lambda: move(count=1),
    "an output arc of as many as the arc took": lambda: move(count=Arcs.as_many_as("m")),
    "a reach entry into a net the firing consumes": lambda: board(Arcs.output("n", "Gone")),
    "a reach entry with a least of 0": lambda: Transition(
        "Move", lambda p, b: PassOn(b), inputs=[Arcs.take("p", "Dock"), Arcs.take("b", "Buses", reaches=[
            Arcs.reach("Seats", passes_on="p", at_least=0)])], outputs=[Arcs.output("b", "Buses", passes_on="b")],
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("declared", SOME)
async def test_an_arc_whose_tokens_are_not_all_passed_on_as_the_net_is_built_waits(declared):
    """Only an output arc or a reach entry that passes the arc on with nothing else
    declared, the reach's own arc passed on so, guarantees every token is passed on:
    the smallest rule. Any other declaration waits, however the transition function
    would behave."""
    work = worker()
    bus = NetOperations.build([Place("Seats", Net, nested=True, port=True)], template="Bus")
    transition = SOME[declared]()
    net = NetOperations.build([
        Place("Dock", Net, [work], nested=True, stepping="passive"), Place("Yard", Net, nested=True),
        Place("Buses", Net, [bus], nested=True, stepping="passive"), Place("Gone", int), transition,
    ])
    assert not {"m", "p"} & PassingOn.whole(transition)
    await NetOperations.fire(work, "Work")
    assert standing(net, "Move") == WAITING
    with pytest.raises(CarrierBusyError, match="is reserved in net 'Worker'"):
        await NetOperations.fire(net, "Move")
    await NetOperations.cancel(work, "Work")
    assert standing(net, "Move") == FREE


def test_whole_names_each_arc_passed_on_with_nothing_else_declared_through_the_reaches():
    passed = Transition(
        "T", lambda a, b, c, d: None,
        inputs=[
            Arcs.take("a", "A"), Arcs.take("b", "B", reaches=[Arcs.reach("S", passes_on="a")]),
            Arcs.take("c", "C", reaches=[Arcs.reach("S", passes_on="b")]), Arcs.take("d", "D"),
        ],
        outputs=[Arcs.output("c", "C", passes_on="c"), Arcs.output("d", "D", passes_on="d", at_least=0)],
    )
    assert PassingOn.whole(passed) == {"a", "b", "c"}


# --- a transition function does not remove a busy carrier -------------------------------------------


def holding(work: Net, depth: int) -> Net:
    """The net whose ``Seats`` the transition function writes: its token carries
    ``work``, or a net whose token carries it."""
    return NetOperations.build([Place("Seats", Net, [carrying(work, depth)], nested=True, port=True)], template="Hall")


def writer(how: str) -> Transition:
    """``Drop`` takes the hall, its transition function removing its seat's token
    ``how`` says: by ``NestedNets.remove`` or ``take``, or by a ``Remove`` or a
    ``SetTokens`` command."""

    def drop(hall: Net) -> PassOn:
        [seat] = hall.place("Seats").token_ids
        if how == "remove":
            NestedNets.remove(hall, "Seats", seat)
        elif how == "take":
            NestedNets.take(hall, "Seats")
        else:
            inbox: asyncio.Queue = asyncio.Queue()
            inbox.put_nowait(Remove("Seats", seat) if how == "Remove" else SetTokens("Seats", []))
            Runner.drain_inbox(RunContext(net=hall, inbox=inbox, strict=True))
        return PassOn(hall)

    return Transition("Drop", drop, inline=True, inputs=[Arcs.take("hall", "Dock", reaches=[Arcs.reach("Seats", removes_at_most="any")])],
                      outputs=[Arcs.output("hall", "Dock", passes_on="hall")])


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1], ids=["the token carries the net", "one level deeper"])
@pytest.mark.parametrize("how", ["remove", "take", "Remove", "SetTokens"])
async def test_a_transition_function_s_removal_of_a_carrier_whose_net_has_a_firing_reserved_fails_its_firing(how, depth):
    work = worker()
    hall = holding(work, depth)
    [carrier] = hall.place("Seats").tokens
    [token] = hall.place("Seats").token_ids
    net = around(hall, writer(how))
    await NetOperations.fire(work, "Work")
    firing = await NetOperations.fire(net, "Drop", wait=True)
    assert firing.outcome is not None and not firing.outcome.landed and firing.outcome.kind == "transition_function"
    error = firing.outcome.error
    assert isinstance(error, TransitionFailedError) and isinstance(error.__cause__, HeldByFiringError)
    refusal = error.__cause__
    assert isinstance(refusal, InFlightError) and refusal.holder == "in_flight"
    assert (refusal.place, refusal.token, refusal.firing, refusal.transition) == ("Seats", token, 1, "Work")
    assert refusal.reserved and not refusal.between_tries
    where = "a firing of its transition 'Work'" if depth == 0 else "a firing of transition 'Work' of net 'Worker', inside it,"
    act = {"remove": "a removal from", "take": "a take from", "Remove": "a Remove at", "SetTokens": "a SetTokens at"}[how]
    assert str(refusal) == (
        f"{act} place 'Seats' on net '{'Worker' if depth == 0 else 'Middle'}' is refused: {where} is reserved, and "
        f"token {token} there carries the net; a firing lands in the tree it began in, so a token that carries a "
        f"net leaves its place between firings. Cancel the firing, or make the change once it has landed."
    )
    assert hall.place("Seats").tokens == [carrier] and net.place("Dock").tokens == [hall], "nothing changed"
    launched = await NetOperations.launch(work, "Work", wait=True)
    assert launched.outcome is not None and launched.outcome.landed
    await landed(net, "Drop")
    assert hall.place("Seats").tokens == [], "free once the reservation has landed"


# --- a held net's reservation waits ------------------------------------------------------------------


def holding_net(carried: Net, does: str, holder: str, gate: threading.Event) -> Net:
    """The net around ``carried`` whose ``Hold`` takes, passing it on, or reads the token
    that carries it, its transition function waiting for ``gate``; reserved, or launched
    as fired."""

    def hold(m: Net) -> Any:
        assert gate.wait(5), "the test never opened the gate"
        return PassOn(m) if does == "take" else 1

    arc = Arcs.take("m", "Dock") if does == "take" else Arcs.read("m", "Dock")
    out = Arcs.output("m", "Yard", passes_on="m") if does == "take" else Arcs.output("n", "Gone")
    return around(carried, Transition("Hold", hold, inputs=[arc], outputs=[out], waits_for_launch=holder == "reserved"))


async def let_go(net: Net, work: Net, holding_firing: Any, holder: str, gate: threading.Event) -> None:
    """The reservation stands and nothing changed the net; once the holding firing has
    landed, the reservation is launched and lands."""
    assert [each.transition for each in NetOperations.firings_reserved(work)] == ["Work"], "the reservation stands"
    assert work.place("In").tokens == [] and work.place("Out").tokens == [], "and nothing changed the net"
    gate.set()
    if holder == "reserved":
        holding_firing = await NetOperations.launch(net, "Hold")
    await NetOperations.wait(net, [holding_firing])
    assert holding_firing.outcome is not None and holding_firing.outcome.landed
    launched = await NetOperations.launch(work, "Work", wait=True)
    assert launched.outcome is not None and launched.outcome.landed and work.place("Out").tokens == [1]


@pytest.mark.asyncio
@pytest.mark.parametrize("holder", ["reserved", "in flight"])
@pytest.mark.parametrize("depth", [0, 1], ids=["in the carried net", "one level deeper"])
@pytest.mark.parametrize("does", ["take", "read"])
async def test_a_launch_and_a_cancel_of_a_reservation_in_a_net_a_firing_holds_are_refused(does, depth, holder):
    gate = threading.Event()
    work = worker()
    net = holding_net(carrying(work, depth), does, holder, gate)
    await NetOperations.fire(work, "Work")
    holding_firing = await NetOperations.fire(net, "Hold")
    verb = "has" if does == "take" else "reads"
    what = "the net" if depth == 0 else "a net it is inside"
    said = f"firing {holding_firing.id} of transition 'Hold' of net '#{net.net_id}' {verb} the token that carries {what}"
    for refused in (lambda: NetOperations.launch(work, "Work"), lambda: NetOperations.cancel(work, "Work")):
        with pytest.raises(HeldByFiringError) as refusal:
            await refused()
        assert said in str(refusal.value) and refusal.value.holder == "other"
    await let_go(net, work, holding_firing, holder, gate)


DEPTHS = {"in the carried net": 0, "one level deeper": 1, "two levels deeper": 2}


def drain(net: Net, *commands: Any) -> int:
    inbox: asyncio.Queue = asyncio.Queue()
    for command in commands:
        inbox.put_nowait(command)
    return Runner.drain_inbox(RunContext(net=net, inbox=inbox, strict=True))


@pytest.mark.asyncio
@pytest.mark.parametrize("holder", ["reserved", "in flight"])
@pytest.mark.parametrize("depth", DEPTHS.values(), ids=DEPTHS.keys())
@pytest.mark.parametrize("does", ["take", "read"])
@pytest.mark.parametrize("given", ["by the program", "by a control"])
async def test_a_launch_and_a_cancel_command_in_a_net_a_firing_holds_are_refused(given, does, depth, holder):
    """At any depth, as ``NetOperations.launch`` and ``cancel`` are; in the net whose
    token the firing holds, with the refusal of a command while a transition function
    holds the net."""
    gate = threading.Event()
    work = worker()
    net = holding_net(carrying(work, depth), does, holder, gate)
    await NetOperations.fire(work, "Work")
    holding_firing = await NetOperations.fire(net, "Hold")
    verb = "has" if does == "take" else "reads"
    for command, act in ((Launch("Work"), "launching 'Work'"), (Cancel("Work"), "cancelling 'Work'")):
        with pytest.raises(HeldByFiringError) as refusal:
            drain(work, command if given == "by the program" else by_control(command))
        assert refusal.value.holder == "other"
        if depth == 0:
            assert "a firing holds the net until it lands" in str(refusal.value)
        else:
            assert str(refusal.value).startswith(
                f"{act} on net 'Worker' is refused: firing {holding_firing.id} of transition 'Hold' of net "
                f"'#{net.net_id}' {verb} the token that carries a net it is inside, until it lands"
            ), str(refusal.value)
    await let_go(net, work, holding_firing, holder, gate)


@pytest.mark.asyncio
@pytest.mark.parametrize("does", ["take", "read"])
async def test_a_fire_a_controls_write_and_a_press_in_a_net_inside_a_net_a_firing_holds_are_refused(does):
    """A fire by name and a control's write, launch and fire, one level inside a held
    net: refused with the words ``NetOperations`` and the program's own write give; a
    press of a control there before the control is asked. The settings are in
    ``test_a_net_inside_a_held_net_is_held_too``."""
    gate = threading.Event()
    work = worker()
    net = holding_net(carrying(work, 1), does, "in flight", gate)
    await NetOperations.fire(work, "Work")
    holding_firing = await NetOperations.fire(net, "Hold")
    verb = "has" if does == "take" else "reads"
    commands = {
        "firing 'Work' by name": [Fire("Work"), by_control(Fire("Work"))],
        "an Extend at place 'In'": [by_control(Extend("In", [2]))],
        "a SetTokens at place 'In'": [by_control(SetTokens("In", [2]))],
        "a Remove at place 'In'": [by_control(Remove("In", 99))],
        "a Replace at place 'In'": [by_control(Replace("In", 99, 2))],
    }
    for act, given in commands.items():
        for command in given:
            with pytest.raises((HeldByFiringError, NoSuchTokenError)) as refusal:
                drain(work, command)
            [held] = [each for each in (refusal.value, *refusal.value.also) if isinstance(each, HeldByFiringError)]
            lead = NoSuchTokenError if isinstance(command, (Remove, Replace)) else HeldByFiringError
            assert type(refusal.value) is lead, "a token the place does not hold leads"
            assert str(held).startswith(
                f"{act} on net 'Worker' is refused: firing {holding_firing.id} of transition 'Hold' of net "
                f"'#{net.net_id}' {verb} the token that carries a net it is inside, until it lands"
            ), str(held)
    ctx = RunContext(net=work, inbox=asyncio.Queue(), strict=True)
    with pytest.raises(HeldByFiringError, match="pressing control 'Launch' on net 'Worker' is refused: firing"):
        apply_control(ctx, ControlSpec.launch("Work", "Launch"), None)
    assert ctx.inbox is not None and ctx.inbox.empty(), "the press is refused before its control is asked"
    await let_go(net, work, holding_firing, "in flight", gate)
