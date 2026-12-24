"""A command taken from ``RunContext.inbox`` and refused is told to the net's observers, as
``CommandRefused`` with the command and the refusal, so that the program that queued it
learns why. Dropped with a warning, the run going on, where the context is not ``strict``;
raised after it is told where it is. A change a program asks by a call of its own is raised
to it, as before, with nothing told, and the protocol runner, which answers its client,
writes no line of it."""

import asyncio
import logging
from typing import Any

import pytest

from petritype import (
    Added, Arcs, BelowMinimumError, Cancel, CommandRefused, EncapsulatedNetError, Extend, Fire, Guards, HeldByFiringError,
    Launch, Net, NetOperations, NestedNets, NoSuchTokenError, NotEnabledError, NotReservedError, ParamChanged,
    ParamTypeMismatchError, PathStep, Place, PlaceFullError, Remove, Replace, RunContext, Runner, SetParam, SetTokens,
    SubnetPlace, SwitchOff, SwitchOn, Transition, TypeMismatchError, UnknownTransitionError, petri_net,
)
from petritype.core.events import Nested
from petritype.runner.owner import Owner
from petritype.runner.protocol import Request
from petritype.runner.registry import Registry


def kiln(**settings: Any) -> Net:
    """``Fire`` waits for a pot; ``Shelf`` keeps one of its two pots and holds three."""
    return NetOperations.build([
        Place("Pots", int, port=True), Place("Shelf", int, [1, 2], capacity=3, minimum=1),
        Place("Fired", int),
        Transition("Bake", lambda pot: pot, inline=True, inputs=[Arcs.take("pot", "Pots")],
                   outputs=[Arcs.output("fired", "Fired")]),
        Transition("Glaze", lambda pot: pot, inline=True, waits_for_launch=True, inputs=[Arcs.take("pot", "Pots")],
                   outputs=[Arcs.output("fired", "Fired")]),
    ], params={"heat": 900}, template="Kiln", **{"exposed": True, "record_events": True, **settings})


def told_of(net: Net) -> list[tuple]:
    """What an observer of ``net`` is called with from now on."""
    told: list[tuple] = []
    NetOperations.observe(net, lambda event, path, at: told.append((event, path, at)))
    return told


def queued(net: Net, *commands: Any, strict: bool = False) -> RunContext:
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=strict)
    assert ctx.inbox is not None
    for command in commands:
        ctx.inbox.put_nowait(command)
    return ctx


REFUSED: dict[str, tuple[Any, list[type[Exception]]]] = {
    "a put refused for two reasons": (Extend("Shelf", ["x", 3, 4]), [TypeMismatchError, PlaceFullError]),
    "a place set below its minimum": (SetTokens("Shelf", []), [BelowMinimumError]),
    "a token that is not there": (Remove("Shelf", 99), [NoSuchTokenError]),
    "a replacement of another type": (Replace("Shelf", 1, "x"), [TypeMismatchError]),
    "a parameter of another kind": (SetParam("heat", "hot"), [ParamTypeMismatchError]),
    "a transition not enabled": (Fire("Bake"), [NotEnabledError]),
    "a transition the net lacks": (Fire("Smash"), [UnknownTransitionError]),
    "a launch with nothing reserved": (Launch("Glaze"), [NotReservedError]),
    "a cancel with nothing reserved": (Cancel("Glaze"), [NotReservedError]),
    # Malformed, each rejected with a plain ``ValueError`` as it is under ``strict``.
    "a parameter the net lacks": (SetParam("cold", 1), [ValueError]),
    "a switch of a transition the net lacks": (SwitchOn("Smash"), [ValueError]),
    "a place the net lacks": (Extend("Barn", [1]), [ValueError]),
    "a launch that names nothing": (Launch(), [ValueError]),
    "no command at all": ("fire the kiln", [ValueError]),
}


def is_told(told: list[tuple], net: Net, command: Any, kinds: list[type[Exception]]) -> CommandRefused:
    [(event, path, at)] = told
    assert type(event) is CommandRefused and event.command is command and path == () and at is net
    assert [type(each) for each in (event.refusal, *getattr(event.refusal, "also", ()))] == kinds
    return event


@pytest.mark.parametrize("command, kinds", REFUSED.values(), ids=REFUSED)
def test_one_dropped_is_told_with_every_reason_and_the_run_goes_on(command, kinds, caplog):
    net = kiln()
    told = told_of(net)
    ctx = queued(net, command, SetParam("heat", 950))
    with caplog.at_level(logging.WARNING, logger="petritype.runtime"):
        assert asyncio.run(Runner.run(ctx)).quiesced
    event = is_told(told[:1], net, command, kinds)
    assert told[1][0] == ParamChanged("heat") and len(told) == 2 and net.params["heat"] == 950
    assert net.drain_events() == [event, ParamChanged("heat")], "the net's record holds it too"
    [warning] = caplog.records
    words = str(event.refusal).removeprefix("invalid command: ")
    assert warning.getMessage() in (f"dropping refused command: {words}", f"dropping invalid command: {words}")


@pytest.mark.parametrize("command, kinds", REFUSED.values(), ids=REFUSED)
def test_one_refused_under_strict_is_told_and_then_raised(command, kinds, caplog):
    net = kiln()
    told = told_of(net)
    with pytest.raises(kinds[0]) as refused:
        asyncio.run(Runner.run(queued(net, command, SetParam("heat", 950), strict=True)))
    assert is_told(told, net, command, kinds).refusal is refused.value
    assert net.params["heat"] == 900 and caplog.records == []


def test_a_program_that_drains_the_inbox_itself_is_told_the_same():
    net = kiln()
    told, command = told_of(net), SwitchOff("Smash")
    assert Runner.drain_inbox(queued(net, command, SwitchOff("Bake"))) == 1
    assert told[0][0].command is command and len(told) == 2


def test_one_an_encapsulated_net_refuses_is_told_and_raised_though_the_context_is_not_strict():
    net = kiln(exposed=False)
    told, command = told_of(net), Extend("Shelf", [3])
    with pytest.raises(EncapsulatedNetError) as refused:
        Runner.drain_inbox(queued(net, command))
    assert is_told(told, net, command, [EncapsulatedNetError]).refusal is refused.value


def test_the_rejection_of_a_malformed_command_keeps_its_cause():
    net = kiln()
    told = told_of(net)
    Runner.drain_inbox(queued(net, Launch("Glaze", value=float("nan"))))
    [(event, _path, _net)] = told
    assert str(event.refusal).startswith("invalid command: ") and isinstance(event.refusal.__cause__, ValueError)


CALLS = {
    "a put": lambda net: NestedNets.put(net, "Shelf", ["x"]),
    "a set": lambda net: NestedNets.set_param(net, "heat", "hot"),
    "a switch": lambda net: NetOperations.switch_on(net, "Smash"),
    "a fire": lambda net: asyncio.run(NetOperations.fire(net, "Bake")),
    "a launch": lambda net: asyncio.run(NetOperations.launch(net, "Glaze")),
}


@pytest.mark.parametrize("call", CALLS.values(), ids=CALLS)
def test_a_change_a_program_asks_by_a_call_is_raised_to_it_and_told_to_no_observer(call):
    net = kiln()
    told = told_of(net)
    with pytest.raises((ValueError, LookupError, RuntimeError)):
        call(net)
    assert told == [] and net.drain_events() == []


def test_one_applied_is_told_as_ever():
    net = kiln()
    told = told_of(net)
    assert Runner.drain_inbox(queued(net, Extend("Shelf", [3]))) == 1
    assert [type(event) for event, _path, _net in told] == [Added]


def test_a_refusal_on_a_net_inside_is_told_to_the_observers_of_the_nets_around():
    inner = kiln()
    world = NetOperations.build([SubnetPlace("Pottery", inner)], record_events=True)
    told, alone = told_of(world), []
    NetOperations.observe(world, lambda event, path, at: alone.append(event), inside=False)
    command = Fire("Bake")
    Runner.drain_inbox(queued(inner, command))
    [(event, path, at)] = told
    assert event.command is command and path == (PathStep("Pottery"),) and at is inner and alone == []
    assert world.drain_events() == [Nested(path, inner.net_id, event)]


def test_a_net_nobody_observes_is_told_nothing():
    net = kiln(record_events=False)
    assert Runner.drain_inbox(queued(net, Fire("Bake"))) == 0
    NetOperations.observe(net, lambda *_: None)
    assert net.drain_events() == []


@pytest.mark.parametrize("strict", [True, False], ids=["strict", "not strict"])
def test_an_observer_that_stops_on_failure_stops_the_run_and_loses_no_refusal(strict):
    net = kiln()

    def failing(event, path, at):
        raise RuntimeError("no screen")

    NetOperations.observe(net, failing, stop_on_failure=True)
    with pytest.raises(NotEnabledError if strict else RuntimeError) as raised:
        Runner.drain_inbox(queued(net, Fire("Bake"), strict=strict))
    if strict:
        assert any("no screen" in note for note in raised.value.__notes__), "both are told"
    else:
        assert str(raised.value) == "no screen"


def test_one_refused_while_a_firing_holds_the_net_is_told():
    """The holder is told by the refusal: the program that queued it can try again."""
    met: list[tuple] = []

    def work(unit: Net) -> str:
        return "done"

    inner = kiln()
    world = NetOperations.build([
        Place("Units", Net, [inner], nested=True), Place("Done", str),
        Transition("Inspect", work, waits_for_launch=True, inputs=[Arcs.read("unit", "Units")],
                   outputs=[Arcs.output("done", "Done")]),
    ])
    asyncio.run(NetOperations.fire(world))
    met = told_of(inner)
    Runner.drain_inbox(queued(inner, SetParam("heat", 1000)))
    [(event, _path, _net)] = met
    assert isinstance(event.refusal, HeldByFiringError)


def test_a_command_a_function_of_the_net_gives_is_its_own_affair():
    """A guard that applies a command is refused it at once, and the choice it was asked for
    fails with that: no observer is called from inside it."""
    held: list[Net] = []

    def meddling(pot: int) -> bool:
        Runner.drain_inbox(queued(held[0], SetParam("heat", 1)))
        return True

    net = NetOperations.build([
        Place("Pots", int, [1]), Place("Fired", int),
        Transition("Bake", lambda pot: pot, inline=True, guard=Guards.function(meddling),
                   inputs=[Arcs.take("pot", "Pots")], outputs=[Arcs.output("fired", "Fired")]),
    ], params={"heat": 900})
    held.append(net)
    told = told_of(net)
    with pytest.raises(Exception, match="guard"):
        asyncio.run(NetOperations.fire(net))
    assert told == [] and net.params["heat"] == 900


@pytest.mark.parametrize("fires", [True, False], ids=["a transition function that holds the net", "one of its own tree"])
def test_a_command_a_transition_function_gives_fails_its_firing_alone(fires):
    inner = kiln()

    def work(unit: Net) -> str:
        Runner.drain_inbox(queued(unit if fires else world, SetParam("heat", 1)))
        return "done"

    world = NetOperations.build([
        Place("Units", Net, [inner], nested=True), Place("Done", str),
        Transition("Inspect", work, inline=True, inputs=[Arcs.take("unit", "Units")],
                   outputs=[Arcs.output("done", "Done")]),
    ], params={"heat": 900})
    told, inside = told_of(world), told_of(inner)
    asyncio.run(NetOperations.fire(world))
    assert inside == [] and [type(event).__name__ for event, _path, _net in told] == ["Launched", "Failed"]


def test_the_protocol_runner_answers_its_client_and_writes_no_line_of_it():
    @petri_net(name="kiln")
    def make() -> Net:
        return kiln()

    async def go() -> None:
        owner = Owner(Registry.from_factories([make]))

        async def lines(request_id: str, method: str, **params: Any) -> list[dict]:
            return (await owner.handle(Request(request_id, method, params))).lines

        await lines("1", "load", net="kiln")
        stamp = owner.marking_stamp
        for request_id, method, params in [
            ("2", "set_param", {"param": "heat", "value": "hot"}), ("3", "inject", {"place": "Shelf", "token": "x"}),
            ("4", "switch_on", {"transition": "Smash"}), ("5", "fire", {"transition": "Bake"}),
        ]:
            [answer] = await lines(request_id, method, **params)
            assert answer["id"] == request_id and "error" in answer
        told = await lines("6", "set_param", param="heat", value=950)
        assert [line.get("method", "answer") for line in told] == ["param_changed", "answer"]
        assert owner.marking_stamp == stamp + 1
        # A program beside the runner, in its process, that drives the net it serves.
        Runner.drain_inbox(queued(owner._loaded.outer.net, Fire("Bake")))
        told = await lines("7", "set_param", param="heat", value=960)
        assert [line.get("method", "answer") for line in told] == ["param_changed", "answer"]
    asyncio.run(go())
