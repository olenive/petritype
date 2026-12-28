"""A write from outside a firing that is refused for several reasons at once tells them all
(``rules/from-outside.md`` 2): the first leads, and the others follow as ``also``, from what
never changes to what soon does: what is given, the net's definition, the place as it
stands, what a firing holds. It asks a designer's function what an accepted write asks, each
once. So a program is not run again and again to meet one reason after another."""

import asyncio
import logging
from functools import partial
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, BeingReadError, BelowMinimumError, EncapsulatedNetError, Extend, HeldByFiringError, InFlightError, Key,
    KeyFailedError, NestedNets, Net, NetInTwoPlacesError, NetOperations, NoSuchTokenError, ParamTypeMismatchError,
    PetritypeError, Place, PlaceFullError, Port, ReachWithoutMostError, ReadOnlyError, Remove, Replace, RunContext, Runner,
    SetParam, SetTokens, SubnetHeldError, SubnetPlace, SwitchOff, TooFewTokensError, Transition, TypeMismatchError,
    apply_control,
)
from petritype.runtime import ControlSpec, by_control


def drain(net: Net, command: Any, strict: bool = True) -> int:
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(command)
    return Runner.drain_inbox(RunContext(net=net, inbox=inbox, strict=strict))


def fire(net: Net, transition: str) -> int:
    firing = asyncio.run(NetOperations.fire(net, transition))
    assert firing is not None
    return firing.id


def reasons(write: Callable[[], Any]) -> list[Exception]:
    """The reasons ``write`` is refused for, the one that leads first."""
    with pytest.raises(PetritypeError) as refused:
        write()
    return [refused.value, *refused.value.also]


def kinds(write: Callable[[], Any]) -> list[type[Exception]]:
    return [type(each) for each in reasons(write)]


class Label:
    """A key function that keeps what it is asked, and cannot read a negative jar."""

    def __init__(self) -> None:
        self.asked: list[int] = []

    def __call__(self, jar: int) -> int:
        self.asked.append(jar)
        if jar < 0:
            raise ValueError(f"no label for {jar}")
        return jar


def shop(label: Any = None, exposed: bool = False) -> Net:
    """``Shelf`` is no port, keeps 1, holds 3 at most and has a key. ``Weigh`` reads its
    oldest jar, waiting for its launch."""
    return NetOperations.build([
        Place("Shelf", int, [7, 8], capacity=3, minimum=1, keys={"label": Key(label or Label(), kind=int)}),
        Place("Door", int, port=True), Place("Turns", int, [1, 2, 3]),
        Transition("Weigh", lambda jar, turn: None, inputs=[Arcs.read("jar", "Shelf"), Arcs.take("turn", "Turns")],
                   waits_for_launch=True, auto_concurrency=3),
    ], exposed=exposed, params={"speed": 3}, template="Shop")


def street(*shops: Net, exposed: bool = False) -> Net:
    """A net whose tokens carry shops. ``Visit`` reads the oldest, waiting for its launch."""
    return NetOperations.build([
        Place("Shops", Net, list(shops), nested=True, stepping="passive"), Place("Days", int, [1, 2]),
        Transition("Visit", lambda shop, day: None, inputs=[Arcs.read("shop", "Shops"), Arcs.take("day", "Days")],
                   waits_for_launch=True, auto_concurrency=2),
    ], exposed=exposed, template="Street")


def marking(net: Net) -> list:
    return [(place.name, list(place.tokens), list(place.token_ids)) for place in net.places if isinstance(place, Place)]


# --- the order, by each write ------------------------------------------------------------------------


def refused_at_the_shelf() -> tuple[Net, Net, list[int]]:
    """A shop inside an encapsulated street, held by ``Visit``, its oldest jar being weighed."""
    the_shop = shop()
    the_street = street(the_shop)
    fire(the_shop, "Weigh")
    fire(the_street, "Visit")
    return the_shop, the_street, list(the_shop.place("Shelf").token_ids)


SHUT = [EncapsulatedNetError, EncapsulatedNetError]
WRITES: dict[str, tuple[Callable[[Net, list[int]], Any], list[type[Exception]]]] = {
    "a put": (lambda net, _ids: NestedNets.put(net, "Shelf", ["x", -1, 1]),
              [TypeMismatchError, KeyFailedError, *SHUT, PlaceFullError, HeldByFiringError]),
    "an Extend": (lambda net, _ids: drain(net, Extend("Shelf", ["x", -1, 1])),
                  [TypeMismatchError, KeyFailedError, *SHUT, PlaceFullError, HeldByFiringError]),
    "a SetTokens of too many": (lambda net, _ids: drain(net, SetTokens("Shelf", ["x", -1, 1, 2])),
                                [TypeMismatchError, KeyFailedError, *SHUT, PlaceFullError, HeldByFiringError, BeingReadError]),
    "a SetTokens of too few": (lambda net, _ids: drain(net, SetTokens("Shelf", [])),
                               [*SHUT, BelowMinimumError, HeldByFiringError, BeingReadError]),
    "a take": (lambda net, _ids: NestedNets.take(net, "Shelf", 2),
               [*SHUT, BelowMinimumError, HeldByFiringError, BeingReadError]),
    "a take of more than it holds": (lambda net, _ids: NestedNets.take(net, "Shelf", 5),
                                     [*SHUT, TooFewTokensError, HeldByFiringError, BeingReadError]),
    "a removal": (lambda net, ids: NestedNets.remove(net, "Shelf", ids[0]), [*SHUT, HeldByFiringError, BeingReadError]),
    "a Remove": (lambda net, ids: drain(net, Remove("Shelf", ids[0])), [*SHUT, HeldByFiringError, BeingReadError]),
    "a removal of no token": (lambda net, _ids: NestedNets.remove(net, "Shelf", 99), [*SHUT, NoSuchTokenError, HeldByFiringError]),
    "a replacement": (lambda net, ids: NestedNets.replace(net, "Shelf", ids[0], "x"),
                      [TypeMismatchError, *SHUT, HeldByFiringError, BeingReadError]),
    "a Replace": (lambda net, ids: drain(net, Replace("Shelf", ids[0], -1)),
                  [KeyFailedError, *SHUT, HeldByFiringError, BeingReadError]),
    "a Replace of no token": (lambda net, _ids: drain(net, Replace("Shelf", 99, "x")),
                              [TypeMismatchError, *SHUT, NoSuchTokenError, HeldByFiringError]),
}


@pytest.mark.parametrize("name", WRITES)
def test_every_reason_is_told_in_its_order_and_nothing_changes(name: str):
    write, expected = WRITES[name]
    net, around, ids = refused_at_the_shelf()
    before = marking(net), marking(around)
    found = reasons(lambda: write(net, ids))
    assert [type(each) for each in found] == expected
    assert all(each.also == () for each in found[1:] if isinstance(each, PetritypeError))
    assert (marking(net), marking(around)) == before
    said = str(found[0])
    assert said.count("; also, ") == len(expected) - 1 and said.count("is refused") == 1, "one act, and each reason once"


def test_the_words():
    net, around, ids = refused_at_the_shelf()
    assert str(reasons(lambda: NestedNets.take(net, "Shelf", 2))[0]) == (
        "a take at place 'Shelf' of net 'Shop' is refused: the net is encapsulated, so from outside it only its ports may "
        "be written. To make it land, start the net with the token in its definition, mark the place as a port, or declare "
        "the net exposed; also, net 'Shop' is inside net 'Street', which is encapsulated, so from outside 'Street' nothing "
        "inside it is written. Put the token at a port of 'Street' and let one of its transitions carry it in, or declare "
        "'Street' exposed; also, place 'Shelf' keeps 1, and it would be left with 0 of the 2 present; also, firing 1 of "
        "transition 'Visit' of net 'Street' reads the token that carries the net, until it lands; also, firing 1 of "
        f"transition 'Weigh' reads token {ids[0]}, until it lands"
    )


def test_the_owner_s_example():
    net = shop(exposed=True)
    NestedNets.take(net, "Shelf")
    [last] = net.place("Shelf").token_ids
    fire(net, "Weigh")
    [lead, reader] = reasons(lambda: NestedNets.remove(net, "Shelf", last))
    assert str(lead) == (
        "a removal from place 'Shelf' is refused: place 'Shelf' keeps 1, and it would be left with 0 of the 1 present; "
        f"also, firing 1 of transition 'Weigh' reads token {last}, until it lands"
    )
    assert isinstance(lead, BelowMinimumError) and isinstance(reader, BeingReadError)
    assert (reader.place, reader.token, reader.firing, reader.transition) == ("Shelf", last, 1, "Weigh")
    assert str(reader).startswith("a removal at place 'Shelf' on net 'Shop' is refused: "), "whole by itself"


def test_one_reason_is_told_as_it_is():
    net = shop(exposed=True)
    [lead] = reasons(lambda: NestedNets.put(net, "Shelf", [1, 2]))
    assert isinstance(lead, PlaceFullError) and "; also, " not in str(lead)


# --- what a reason leaves out ------------------------------------------------------------------------


def test_what_does_not_exist_or_is_malformed_is_told_alone():
    net, _around, _ids = refused_at_the_shelf()
    for write in (
        lambda: NestedNets.put(net, "Cellar", ["x"]), lambda: NestedNets.take(net, "Cellar"),
        lambda: NestedNets.set_param(net, "colour", 1),
    ):
        with pytest.raises(KeyError):
            write()
    for write in (
        lambda: NestedNets.take(net, "Shelf", -1), lambda: drain(net, Extend("Cellar", ["x"])),
        lambda: drain(net, Extend("Shelf", ("x",))), lambda: drain(net, Remove("Shelf", "1")),
    ):
        with pytest.raises(ValueError) as refused:
            write()
        assert not isinstance(refused.value, PetritypeError)


def test_a_question_that_asks_for_a_write_is_told_that_alone():
    net = shop()
    spare = shop()

    def label(jar: int) -> int:
        NestedNets.put(spare, "Shelf", ["x"] * 9)
        return jar

    asking = shop(label=lambda jar: jar, exposed=True)
    asking.place("Shelf").keys["label"] = Key(label, kind=int)
    found = reasons(lambda: NestedNets.put(asking, "Shelf", [1, 2]))
    assert [type(each) for each in found] == [ReadOnlyError, ReadOnlyError, PlaceFullError], "one for each token asked of"
    assert net.place("Shelf").tokens == spare.place("Shelf").tokens == [7, 8]


def test_a_take_of_more_than_the_place_holds_tells_the_reader_of_a_token_there_and_no_minimum():
    net = shop(exposed=True)
    fire(net, "Weigh")
    few, read = reasons(lambda: NestedNets.take(net, "Shelf", 5))
    assert isinstance(few, TooFewTokensError) and (few.holds, few.count) == (2, 5)
    assert isinstance(read, BeingReadError) and read.token == net.place("Shelf").token_ids[0]


# --- a designer's function is asked once --------------------------------------------------------------


ASKING: dict[str, Callable[[Net, list[int]], Any]] = {
    "a put": lambda net, given: NestedNets.put(net, "Shelf", given),
    "an Extend": lambda net, given: drain(net, Extend("Shelf", given)),
    "a SetTokens": lambda net, given: drain(net, SetTokens("Shelf", given)),
}


@pytest.mark.counts_calls
@pytest.mark.parametrize("name", ASKING)
def test_a_key_function_is_asked_once_of_each_token_whether_the_write_lands_or_not(name: str):
    write, given = ASKING[name], [1, 2, 3, 4]
    for weighed, exposed, tokens in ((False, True, given[:1]), (True, False, given[:1]), (True, True, given), (True, False, given)):
        label = Label()
        net = shop(label, exposed)
        if weighed:
            fire(net, "Weigh")
        label.asked.clear()
        if weighed and (not exposed or tokens == given):
            reasons(partial(write, net, tokens))
        else:
            write(net, tokens)
        assert label.asked == tokens


@pytest.mark.counts_calls
@pytest.mark.parametrize("name", ASKING)
def test_a_key_that_fails_keeps_no_other_token_from_being_asked_and_one_of_another_type_is_not_asked(name: str):
    label = Label()
    net = shop(label)
    label.asked.clear()
    found = reasons(lambda: ASKING[name](net, [-1, "x", 5, -2]))
    assert [type(each) for each in found[:3]] == [TypeMismatchError, KeyFailedError, KeyFailedError]
    assert label.asked == [-1, 5, -2]
    assert [str(each.__cause__) for each in found[1:3]] == ["no label for -1", "no label for -2"]
    assert "key 'label' of a token in 'Shelf' cannot be read: its function raised ValueError: no label for -2" in str(found[0])


@pytest.mark.counts_calls
def test_each_key_of_a_token_is_asked_though_another_fails():
    asked: list[str] = []

    def key(name: str) -> Callable[[int], int]:
        def read(jar: int) -> int:
            asked.append(name)
            raise ValueError(name)
        return read

    net = NetOperations.build([Place("Shelf", int, keys={name: Key(key(name), kind=int) for name in ("a", "b")})], exposed=True)
    found = reasons(lambda: NestedNets.put(net, "Shelf", [1]))
    assert [each.key for each in found if isinstance(each, KeyFailedError)] == ["a", "b"] and asked == ["a", "b"]


class Crate:
    """A token that counts how often it is asked for the net it carries."""

    def __init__(self) -> None:
        self.net, self.asked = shop(), 0

    def __petritype_nets__(self) -> dict[str, Net]:
        self.asked += 1
        return {"net": self.net}


@pytest.mark.counts_calls
def test_a_refused_write_asks_a_token_for_its_nets_no_more_than_an_accepted_one():
    def yard(capacity: int) -> Net:
        return NetOperations.build([
            Place("Crates", Crate, nested=True, stepping="passive", capacity=capacity, keys={"k": Key(lambda crate: 1, kind=int)}),
        ], exposed=True)

    lands, full, twice, elsewhere = Crate(), Crate(), Crate(), Crate()
    NestedNets.put(yard(1), "Crates", [lands])
    its_place = yard(1)  # which lives on, or the crate would rest in no place
    NestedNets.put(its_place, "Crates", [elsewhere])
    elsewhere.asked = 0
    assert kinds(lambda: NestedNets.put(yard(1), "Crates", [full, Crate(), 5])) == [TypeMismatchError, PlaceFullError]
    assert kinds(lambda: NestedNets.put(yard(1), "Crates", [twice, twice])) == [NetInTwoPlacesError, PlaceFullError]
    assert kinds(lambda: NestedNets.put(yard(1), "Crates", [elsewhere])) == [NetInTwoPlacesError]
    assert its_place.place("Crates").tokens == [elsewhere]
    assert 0 < full.asked <= lands.asked and 0 < twice.asked <= 2 * lands.asked and 0 < elsewhere.asked <= lands.asked


# --- the same reason several times --------------------------------------------------------------------


def test_each_token_of_another_type_is_told_and_the_words_name_three():
    net = shop(exposed=True)
    found = reasons(lambda: NestedNets.put(net, "Shelf", list("abcde")))
    assert [type(each) for each in found] == [TypeMismatchError] * 5 + [PlaceFullError]
    said = str(found[0])
    assert [name for name in "abcde" if f"token '{name}'" in said] == ["a", "b", "c"]
    assert "type <class 'int'>, and 2 more; also, place 'Shelf' has a capacity" in said


def test_each_firing_that_reads_a_token_is_told_the_tokens_as_they_stand():
    net = shop(exposed=True)
    first, second = net.place("Shelf").token_ids
    for _each in range(3):
        fire(net, "Weigh")
    found = reasons(lambda: drain(net, SetTokens("Shelf", [1])))
    assert [(each.token, each.firing) for each in found if isinstance(each, BeingReadError)] == [(first, 1), (first, 2), (first, 3)]
    assert len(found) == 3 and str(found[0]).endswith(
        f"; also, firing 2 of transition 'Weigh' reads token {first}, until it lands; also, firing 3 of transition 'Weigh' "
        f"reads token {first}, until it lands"
    )
    assert second not in [getattr(each, "token", None) for each in found]


def test_each_firing_that_holds_the_net_is_told():
    the_shop = shop(exposed=True)
    the_street = street(the_shop, exposed=True)
    fire(the_street, "Visit")
    fire(the_street, "Visit")
    found = reasons(lambda: NestedNets.put(the_shop, "Shelf", [1]))
    assert [(type(each), each.firing, each.place) for each in found if isinstance(each, HeldByFiringError)] == [
        (HeldByFiringError, 1, "Shelf"), (HeldByFiringError, 2, "Shelf"),
    ]


# --- the nets a token carries -------------------------------------------------------------------------


def busy_shop() -> Net:
    the_shop = shop()
    fire(the_shop, "Weigh")
    fire(the_shop, "Weigh")
    return the_shop


def test_a_token_whose_net_has_firings_tells_each_leaving_and_entering():
    old, new = shop(), busy_shop()
    the_street = street(old, exposed=True)
    fire(old, "Weigh")
    fire(old, "Weigh")
    [place] = the_street.place("Shops").token_ids
    fire(the_street, "Visit")
    for write in (
        lambda: NestedNets.replace(the_street, "Shops", place, new), lambda: drain(the_street, Replace("Shops", place, new)),
        lambda: drain(the_street, SetTokens("Shops", [new])),
    ):
        found = reasons(write)
        assert [type(each) for each in found] == [BeingReadError] + [InFlightError] * 4
        assert [(each.token, each.firing, each.place) for each in found[1:] if isinstance(each, InFlightError)] == [
            (None, 1, "Shops"), (None, 2, "Shops"), (place, 1, "Shops"), (place, 2, "Shops"),
        ], "what would enter, then what would leave"
        assert str(found[0]).endswith(
            f"; also, a token given carries net 'Shop', and firing 1 of its transition 'Weigh' is reserved; also, a token given "
            f"carries net 'Shop', and firing 2 of its transition 'Weigh' is reserved; also, token {place} carries net 'Shop', "
            f"and firing 1 of its transition 'Weigh' is reserved; also, token {place} carries net 'Shop', and firing 2 of its "
            f"transition 'Weigh' is reserved"
        )


class Van:
    """A token of no place here, which carries a net and counts how often it is asked for it."""

    def __init__(self, load: Net) -> None:
        self.load, self.asked = load, 0

    def __petritype_nets__(self) -> dict[str, Net]:
        self.asked += 1
        return {"load": self.load}


@pytest.mark.parametrize("write", [
    lambda net, _old, van: NestedNets.put(net, "Shops", [van]),
    lambda net, _old, van: drain(net, Extend("Shops", [van])),
    lambda net, _old, van: drain(net, SetTokens("Shops", [van])),
    lambda net, old, van: NestedNets.replace(net, "Shops", old, van),
    lambda net, old, van: drain(net, Replace("Shops", old, van)),
], ids=["put", "Extend", "SetTokens", "replace", "Replace"])
def test_a_token_of_another_type_is_told_for_its_type_alone_whatever_it_carries(write: Callable[[Net, int, Van], Any]):
    """Its net has two firings and rests in a place: neither is told, and the token is not
    asked for it."""
    van = Van(shop())
    parked = street(van.load)
    fire(van.load, "Weigh")
    fire(van.load, "Weigh")
    net = street(shop(), exposed=True)
    [old] = net.place("Shops").token_ids
    assert kinds(lambda: write(net, old, van)) == [TypeMismatchError]
    assert van.asked == 0 and parked.place("Shops").tokens == [van.load]


def test_beside_a_token_of_another_type_the_nets_of_the_others_are_told():
    van, busy = Van(busy_shop()), busy_shop()
    found = reasons(lambda: NestedNets.put(street(exposed=True), "Shops", [van, busy]))
    assert [type(each) for each in found] == [TypeMismatchError, InFlightError, InFlightError]
    assert van.asked == 0


def test_a_net_in_another_place_and_one_whose_reach_has_no_most():
    garage = NetOperations.build([Place("Bay", int, port=True, capacity=2)], template="Garage")
    elsewhere = NetOperations.build([Place("Garages", Net, [garage], nested=True, stepping="passive")], template="Depot")
    net = NetOperations.build([
        Place("Garages", Net, nested=True, stepping="passive", capacity=1),
        Transition("Park", lambda garage: None, inputs=[Arcs.take("garage", "Garages", reaches=["Bay"])]),
    ], exposed=True)
    found = reasons(lambda: NestedNets.put(net, "Garages", [5, garage]))
    assert [type(each) for each in found] == [TypeMismatchError, ReachWithoutMostError, NetInTwoPlacesError, PlaceFullError]
    assert "; also, a token given carries net 'Garage', and input arc 'garage' of transition 'Park' takes from" in str(found[0])
    assert "enters with a net that rests in a place, net 'Garage', in place 'Garages' of net 'Depot'" in str(found[0])
    assert elsewhere.place("Garages").tokens == [garage]


# --- subnets, parameters, switches and controls -------------------------------------------------------


def house() -> tuple[Net, Net]:
    """A room at a port of which two firings of the house wait, inside a held house."""
    room = NetOperations.build([
        Place("Door", int, [1, 2, 3], port=True, capacity=3), Place("Bed", int),
        Transition("Sleep", lambda who: who, inputs=[Arcs.take("who", "Door")], outputs=[Arcs.output("in_bed", "Bed")]),
    ], exposed=True, params={"heat": 3}, template="Room")
    return room, NetOperations.build([
        SubnetPlace("Room", room),
        Transition("Enter", lambda who: None, inputs=[Arcs.take("who", Port("Room", "Door"))], waits_for_launch=True,
                   auto_concurrency=2),
    ], exposed=True, template="House")


def test_a_subnet_held_still_by_two_firings():
    room, net = house()
    fire(net, "Enter")
    fire(net, "Enter")
    leads = reasons(lambda: NestedNets.put(net, Port("Room", "Door"), []))
    assert [type(each) for each in leads] == [SubnetHeldError, SubnetHeldError]
    assert str(leads[0]).endswith(
        " is refused: " + "; also, ".join(
            f"the subnet of 'Room' is held still while firing {firing} of transition 'Enter', which has an arc on one of "
            f"its ports, is reserved{once}" for firing, once in ((1, ". Make the change once that firing has ended"), (2, ""))
        )
    ), "the one that leads says when the change can be made"
    for write in (
        lambda: NestedNets.put(net, Port("Room", "Door"), ["x", 9]), lambda: NestedNets.put(room, "Door", ["x", 9]),
    ):
        found = reasons(write)
        assert [type(each) for each in found] == [TypeMismatchError, PlaceFullError, SubnetHeldError, SubnetHeldError]
        assert [each.firing for each in found if isinstance(each, SubnetHeldError)] == [1, 2]
        assert str(found[0]).endswith(
            "; also, the subnet of 'Room' is held still while firing 2 of transition 'Enter', which has an arc on one of its "
            "ports, is reserved"
        )


@pytest.mark.parametrize("by", [lambda command: command, by_control], ids=["the program", "a control"])
def test_a_parameter_of_another_kind_and_a_switch_in_a_net_held_twice(by: Callable[[Any], Any]):
    room, the_house = house()
    town = street(the_house, exposed=True)
    fire(the_house, "Enter")
    fire(town, "Visit")
    held = [HeldByFiringError, SubnetHeldError]
    assert kinds(lambda: drain(room, by(SetParam("heat", "hot")))) == [ParamTypeMismatchError, *held]
    assert kinds(lambda: drain(room, by(SwitchOff("Sleep")))) == held
    assert room.params["heat"] == 3 and not room.switched_off
    assert kinds(lambda: NestedNets.set_param(room, "heat", "hot")) == [ParamTypeMismatchError, *held]
    assert kinds(lambda: NetOperations.switch_off(room, "Sleep")) == held
    ctx = RunContext(net=room, inbox=asyncio.Queue(), strict=True)
    assert kinds(lambda: apply_control(ctx, ControlSpec.fire("Sleep", "Sleep"), None)) == held
    assert ctx.inbox is not None and ctx.inbox.empty()


def test_the_knobs_of_the_very_net_a_firing_holds_are_refused_in_words_of_their_own():
    the_shop = shop()
    the_street = street(the_shop)
    fire(the_street, "Visit")
    fire(the_street, "Visit")
    found = reasons(lambda: NestedNets.set_param(the_shop, "speed", "fast"))
    assert [type(each) for each in found] == [ParamTypeMismatchError, HeldByFiringError, HeldByFiringError]
    assert str(found[0]).endswith(
        "; also, firing 1 of transition 'Visit' of net 'Street' reads the token that carries the net, until it lands; also, "
        "firing 2 of transition 'Visit' of net 'Street' reads the token that carries the net, until it lands"
    )
    [lead, _second] = reasons(lambda: NestedNets.set_param(the_shop, "speed", 4))
    assert str(lead).startswith("setting parameter 'speed' on net 'Shop' is refused: a firing holds the net until it lands")


def test_a_control_s_command_is_from_inside_the_net_and_tells_the_rest():
    net, _around, ids = refused_at_the_shelf()
    found = reasons(lambda: drain(net, by_control(Extend("Shelf", ["x", 1]))))
    assert [type(each) for each in found] == [TypeMismatchError, PlaceFullError, HeldByFiringError]
    assert kinds(lambda: drain(net, by_control(Remove("Shelf", ids[0])))) == [HeldByFiringError, BeingReadError]


# --- raised or dropped --------------------------------------------------------------------------------


def test_a_command_dropped_is_logged_with_every_reason(caplog):
    net = shop(exposed=True)
    fire(net, "Weigh")
    with caplog.at_level(logging.WARNING, logger="petritype.runtime"):
        assert drain(net, SetTokens("Shelf", ["x"] * 4), strict=False) == 0
    [record] = caplog.records
    assert record.getMessage().startswith("dropping refused command: a SetTokens at place 'Shelf' is refused: token 'x'")
    assert "has a capacity of 3" in record.getMessage() and "firing 1 of transition 'Weigh' reads token" in record.getMessage()


@pytest.mark.parametrize("command, lead", [(Extend("Shelf", ["x"]), TypeMismatchError), (Extend("Shelf", [1]), EncapsulatedNetError)])
def test_one_an_encapsulated_net_refuses_is_raised_though_not_strict_whatever_leads(command: Any, lead: type[Exception]):
    """The place is no port, which no later moment changes: a dropped command would leave a
    program waiting for a token that never arrives."""
    with pytest.raises(lead) as refused:
        drain(shop(), command, strict=False)
    assert any(isinstance(each, EncapsulatedNetError) for each in (refused.value, *refused.value.also))


# --- a transition function's write into a net of another tree -----------------------------------------


@pytest.mark.parametrize("place, lands", [("Door", True), ("Shelf", False)])
def test_a_function_s_write_into_a_net_it_built_is_judged_so_too_and_fails_its_firing_as_before(place: str, lands: bool):
    """A firing that holds a net fails with the refusal of an encapsulated net, one that
    leads or one that follows; one for what it gives alone is the function's to handle."""
    met: list[PetritypeError] = []

    def visit(the_shop: Net) -> None:
        try:
            NestedNets.put(shop(), place, ["x"] * 9)
        except TypeError as error:
            assert isinstance(error, PetritypeError)
            met.append(error)

    net = NetOperations.build([
        Place("Shops", Net, [shop()], nested=True, stepping="passive"),
        Transition("Visit", visit, inputs=[Arcs.take("the_shop", "Shops")], inline=True),
    ])
    firing = asyncio.run(NetOperations.fire(net, "Visit"))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed is lands
    [refusal] = met
    assert isinstance(refusal, TypeMismatchError)
    if not lands:
        assert firing.outcome.error is not None and firing.outcome.error.__cause__ is refusal, "one failure, with all its reasons"
        assert "; also, net 'Shop' is encapsulated and place 'Shelf' is not one of its ports" in str(refusal)
