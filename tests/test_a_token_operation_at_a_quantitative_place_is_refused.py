"""Every call that puts, takes, reads, lists, moves or counts tokens at a named place is
refused at a quantitative place, with the reason ``quantitative_place``, naming the place,
and changes nothing: from outside, by a command, by a control and by a transition function
into a net it took."""

import asyncio

import pytest

from petritype import (
    Arcs, ControlSpec, Extend, NestedNets, Net, NetOperations, Place, PlaceLimits, Port,
    QuantitativePlace, QuantitativePlaceError, Query, Reach, Remove, Replace, RunContext, Runner, SetTokens, SubnetPlace,
    Transition, apply_control,
)

KEG = Port("Cellar", "Keg")


def tavern() -> Net:
    return NetOperations.build([
        QuantitativePlace("Till", "whole", 20, port=True), Place("Orders", str, ["ale"], port=True),
        SubnetPlace("Cellar", NetOperations.build([QuantitativePlace("Keg", "real", 1.5, port=True)])),
    ], record_events=True)


def levels(net: Net) -> tuple:
    return NestedNets.level(net, "Till"), NestedNets.level(net, KEG), tuple(net.place("Orders").tokens), net.drain_events()


def ensure_refused(refusal: Exception, act: str, place, said: str) -> None:
    assert isinstance(refusal, QuantitativePlaceError)
    assert (refusal.reason, refusal.place) == ("quantitative_place", place)
    assert str(refusal) == f"{act} is refused: {said} is a quantitative place, which holds a number and no tokens"


@pytest.mark.parametrize("place, said", [("Till", "place 'Till'"), (KEG, "port 'Keg' of subnet place 'Cellar'")])
@pytest.mark.parametrize("call, act", [
    (lambda net, place: NestedNets.put(net, place, [3]), "a put into {}"),
    (lambda net, place: NestedNets.put(net, place, []), "a put into {}"),
    (lambda net, place: NestedNets.take(net, place), "a take from {}"),
    (lambda net, place: NestedNets.take(net, place, 0), "a take from {}"),
    (lambda net, place: NestedNets.remove(net, place, 1), "a removal from {}"),
    (lambda net, place: NestedNets.replace(net, place, 1, 3), "a replacement at {}"),
    (lambda net, place: net.place(place), "reading the tokens of {}"),
    (lambda net, place: NestedNets.token_place(net, place), "reading the tokens of {}"),
    (lambda net, place: PlaceLimits.holding(net, place), "reading the tokens of {}"),
    (lambda net, place: NetOperations.token_held_by(net, place, 1), "reading the tokens of {}"),
    (lambda net, place: Query.matches(net, places=["Orders", place]), "asking for the tokens of {}"),
    (lambda net, place: Query.distinct(net, "name", places=["Orders", place]), "asking for the tokens of {}"),
])
def test_a_call_of_the_program_s_is_refused(call, act, place, said):
    net = tavern()
    before = levels(net)
    with pytest.raises(QuantitativePlaceError) as refused:
        call(net, place)
    ensure_refused(refused.value, act.format(said), place, said)
    assert levels(net) == before


COMMANDS = [
    (Extend("Till", [3]), "an Extend"), (SetTokens("Till", []), "a SetTokens"), (Remove("Till", 1), "a Remove"),
    (Replace("Till", 1, 3), "a Replace"),
]


@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize("command, name", COMMANDS)
def test_a_command_is_refused_and_never_dropped(command, name, strict):
    """As one at a place that is no port is: the net's definition refuses it, not the
    moment, so dropping it would leave a program waiting."""
    net = tavern()
    before = levels(net)
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=strict)
    ctx.inbox.put_nowait(command)
    with pytest.raises(QuantitativePlaceError) as refused:
        Runner.drain_inbox(ctx)
    ensure_refused(refused.value, f"{name} at place 'Till'", "Till", "place 'Till'")
    assert [each for each in levels(net)[:3]] == list(before[:3])


def test_a_control_s_command_is_refused():
    net = tavern()
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    with pytest.raises(QuantitativePlaceError) as refused:
        apply_control(ctx, ControlSpec.inject("Till", lambda _: 3, "Pay"), None)
        Runner.drain_inbox(ctx)
    ensure_refused(refused.value, "an Extend at place 'Till'", "Till", "place 'Till'")


def test_what_names_no_place_passes_it_by():
    net = tavern()
    assert [match.place for match in Query.matches(net)] == ["Orders"]
    assert [match.place for match in Query.matches(net, prefix="T")] == []
    assert NestedNets.token_count(net) == 1


def command(net: Net, command) -> None:
    ctx = RunContext(net=net, inbox=asyncio.Queue())
    ctx.inbox.put_nowait(command)
    Runner.drain_inbox(ctx)


@pytest.mark.parametrize("write, act", [
    (lambda net: NestedNets.put(net, "Till", [3]), "a put into"), (lambda net: NestedNets.take(net, "Till"), "a take from"),
    (lambda net: command(net, Extend("Till", [3])), "an Extend at"),
    (lambda net: command(net, Remove("Till", 1)), "a Remove at"),
])
def test_a_transition_function_s_write_fails_its_try_though_it_catches_the_refusal(write, act):
    met = []

    def pay(tavern: Net) -> Net:
        try:
            write(tavern)
        except QuantitativePlaceError as refusal:
            met.append(refusal)
        return tavern

    inner = tavern()
    net = NetOperations.build([
        Place("Taverns", Net, [inner], nested=True), Place("Paid", Net, nested=True),
        Transition(
            "Pay", pay, inputs=[Arcs.take("tavern", "Taverns", reaches=[Reach(place="Orders", at_most=1)])],
            outputs=[Arcs.output("paid", "Paid")], inline=True,
        ),
    ])
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    [refusal] = met
    ensure_refused(refusal, f"{act} place 'Till'", "Till", "place 'Till'")
    assert firing.outcome.error.__cause__ is refusal
    assert list(net.place("Taverns").tokens) == [inner]
    assert NestedNets.level(inner, "Till").amount == 20
