"""The commands ``AddAmount``, ``RemoveAmount`` and ``SetAmount`` change a quantitative place's
number as ``NestedNets.add_amount``, ``remove_amount`` and ``set_amount`` do: given by the
program, to a run too, or by a control, which writes from inside its net."""

import asyncio
import logging
from typing import Any, Callable, Optional

import pytest

from petritype import (
    AddAmount, Arcs, BelowMinimumError, CommandRefused, ControlSpec, EncapsulatedNetError, HeldByFiringError, NestedNets,
    Net, NetOperations, Place, PlaceFullError, Port, QuantitativePlace, RemoveAmount, RunContext, Runner, SetAmount,
    SubnetPlace, Transition, WithinToleranceError, apply_control,
)

KEG = Port("Cellar", "Keg")


def tavern(**declared: Any) -> Net:
    return NetOperations.build([
        QuantitativePlace("Till", "whole", 20, capacity=30, minimum=5), Place("Orders", str),
        SubnetPlace("Cellar", NetOperations.build([
            QuantitativePlace("Keg", "real", 1.5, capacity=2.0, port=True), QuantitativePlace("Spilt", "real"),
        ], **declared)),
    ], record_events=True, **declared)


def give(net: Net, command: Any, strict: bool = True) -> int:
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=strict)
    ctx.inbox.put_nowait(command)
    return Runner.drain_inbox(ctx)


def press(net: Net, command: Any, strict: bool = True) -> None:
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=strict)
    assert apply_control(ctx, ControlSpec("Till", "button", "Press", lambda _value: command), None) == command
    Runner.drain_inbox(ctx)


COMMANDS = [
    (AddAmount("Till", 10), NestedNets.add_amount, 30), (RemoveAmount("Till", 15), NestedNets.remove_amount, 5),
    (SetAmount("Till", 7), NestedNets.set_amount, 7), (AddAmount(KEG, 0.5), NestedNets.add_amount, 2.0),
    (RemoveAmount(KEG, 1), NestedNets.remove_amount, 0.5), (SetAmount(KEG, 0), NestedNets.set_amount, 0.0),
]


@pytest.mark.parametrize("way", [give, press])
@pytest.mark.parametrize("command, call, number", COMMANDS)
def test_a_command_does_and_tells_what_the_program_s_call_does(way, command, call, number):
    net, same = tavern(exposed=True), tavern(exposed=True)
    way(net, command)
    call(same, command.place, command.amount)
    level = NestedNets.level(net, command.place)
    assert level.amount == number and type(level.amount) is type(number)
    assert level == NestedNets.level(same, command.place) and net.drain_events() == same.drain_events() != []


def test_a_run_takes_one_as_input():
    net = tavern(exposed=True)
    ctx = RunContext(net=net, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(AddAmount("Till", 1))
    ctx.inbox.put_nowait(SetAmount("Till", 9))
    asyncio.run(Runner.run(ctx))
    assert NestedNets.level(net, "Till").amount == 9


REFUSED = [
    (AddAmount("Till", 11), "an AddAmount", PlaceFullError,
     "place 'Till' has a capacity of 30 and holds 20, so it has room for 10 and not for 11"),
    (RemoveAmount("Till", 16), "a RemoveAmount", BelowMinimumError,
     "place 'Till' keeps 5 and holds 20, so 15 may be removed and not 16"),
    (SetAmount("Till", 31), "a SetAmount", PlaceFullError, "place 'Till' has a capacity of 30, and 31 is above it"),
    (SetAmount("Till", 1.0), "a SetAmount", ValueError, "the amount is 1.0, a float, not a whole number, which is an int"),
    (AddAmount("Till", 0), "an AddAmount", ValueError, "the amount is 0: an amount added or removed is above 0"),
]


@pytest.mark.parametrize("way", [give, press])
@pytest.mark.parametrize("command, name, error, words", REFUSED)
def test_one_refused_is_told_raised_where_strict_and_else_dropped(way, command, name, error, words, caplog):
    net = tavern(exposed=True)
    said = f"{name} at place 'Till' is refused: {words}"
    with pytest.raises(error) as met:
        way(net, command)
    assert str(met.value) == said
    with caplog.at_level(logging.WARNING, "petritype"):
        way(net, command, strict=False)
    assert caplog.messages == [f"dropping refused command: {said}"]
    told = net.drain_events()
    assert [type(event) for event in told] == [CommandRefused] * 2 and str(told[1].refusal) == said
    assert NestedNets.level(net, "Till").amount == 20


@pytest.mark.parametrize("command", [AddAmount("Till", 11), RemoveAmount("Till", 1), SetAmount("Till", 7)])
def test_an_encapsulated_net_refuses_the_program_s_in_every_context(command):
    net = tavern()
    for strict in (True, False):
        with pytest.raises(EncapsulatedNetError) as met:
            give(net, command, strict)
        assert [type(each) for each in met.value.also] == ([PlaceFullError] if command.amount == 11 else [])
    assert NestedNets.level(net, "Till").amount == 20


@pytest.mark.parametrize("place, number", [("Till", 21), (KEG, 1.75)])
def test_a_control_writes_from_inside_its_net(place, number):
    net = tavern()
    press(net, AddAmount(place, number - NestedNets.level(net, place).amount))
    assert NestedNets.level(net, place).amount == number


def test_a_control_reads_the_level_to_choose_its_command():
    net = tavern()

    def top_up(_value: Any, net: Net) -> Optional[AddAmount]:
        room = NestedNets.level(net, "Till").room
        return AddAmount("Till", room) if room else None

    control = ControlSpec("Till", "button", "Top up", top_up)
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    assert apply_control(ctx, control, None) == AddAmount("Till", 10)
    Runner.drain_inbox(ctx)
    assert apply_control(ctx, control, None) is None


@pytest.mark.parametrize("make", [AddAmount, RemoveAmount, SetAmount])
def test_one_that_names_no_quantitative_place_is_refused(make):
    name = "an AddAmount" if make is AddAmount else f"a {make.__name__}"
    for place, words in (
        ("Vat", "invalid command: unknown place 'Vat'"),
        ("Cellar", "invalid command: 'Cellar' is a subnet place, which holds no number of its own; name one of its ports"),
        ("Orders", f"{name} at place 'Orders' is refused: place 'Orders' holds tokens and is no quantitative place"),
    ):
        with pytest.raises(ValueError) as met:
            give(tavern(), make(place, 1))
        assert str(met.value) == words
    with pytest.raises(ValueError, match="holds tokens"):
        give(tavern(), make("Orders", 1), strict=False)
    assert give(tavern(), make("Vat", 1), strict=False) == 0


def carrying(act: Callable[[Net], Any]) -> tuple[Net, list[Exception]]:
    met: list[Exception] = []

    def serve(tavern: Net) -> Net:
        try:
            act(tavern)
        except Exception as error:
            met.append(error)
        return tavern

    return NetOperations.build([
        Place("Taverns", Net, [tavern()], nested=True), Place("Served", Net, nested=True),
        Transition(
            "Serve", serve, inputs=[Arcs.take("tavern", "Taverns")], outputs=[Arcs.output("served", "Served")], inline=True,
        ),
    ]), met


@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize("make", [AddAmount, RemoveAmount, SetAmount])
def test_a_transition_function_s_fails_its_try_raised_or_dropped(make, strict):
    net, met = carrying(lambda inner: give(inner, make("Till", 1), strict))
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    refusal = firing.outcome.error.__cause__
    assert "by a transition function: a transition function changes no amount in a net it took" in str(refusal)
    assert met == ([refusal] if strict else [])


def test_a_transition_function_applies_no_control_s_command_to_a_net_it_holds():
    net, met = carrying(lambda inner: press(inner, SetAmount("Till", 7)))
    asyncio.run(NetOperations.fire(net, wait=True))
    assert isinstance(met[0], HeldByFiringError)


def test_one_within_the_tolerance_at_a_private_place_is_raised_in_every_context():
    """As any command that an encapsulated net is among the reasons against."""
    net = NetOperations.build([QuantitativePlace("Syrup", "real", 1.0, absolute_tolerance=0.1)])
    for strict in (True, False):
        with pytest.raises(WithinToleranceError) as met:
            give(net, AddAmount("Syrup", 0.05), strict)
        assert [type(each) for each in met.value.also] == [EncapsulatedNetError]
    with pytest.raises(WithinToleranceError) as met:
        press(net, AddAmount("Syrup", 0.05))
    assert met.value.also == (), "a control writes from inside"
