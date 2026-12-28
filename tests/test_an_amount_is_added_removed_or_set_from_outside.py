"""A program adds an amount to a quantitative place, removes one and sets the number
(``NestedNets.add_amount``, ``remove_amount``, ``set_amount``): at a place of whole numbers
and at one of reals, up to each limit and one step past it, at a port and in a net inside a
net. A write is done whole or refused whole, telling every reason."""

import asyncio
import math
import re
import sys
from typing import Any, Callable

import pytest

from petritype import (
    AmountBeingReadError, Arcs, BelowMinimumError, EncapsulatedNetError, Guards, HeldByFiringError, Key, NestedNets, Net, NetOperations, Place,
    PlaceFullError, Port, QuantitativePlace, ReadOnlyError, SubnetHeldError, SubnetPlace, Transition, UnfitAmountError,
    WithinToleranceError,
)
from petritype.core.quantities import QuantityHolds

KEG = Port("Cellar", "Keg")
WRITES = (NestedNets.add_amount, NestedNets.remove_amount, NestedNets.set_amount)
NAMES = ("adding an amount", "removing an amount", "setting the amount")


def of(*places: Any, **declared: Any) -> Net:
    return NetOperations.build([*places], **{"exposed": True, "record_events": True, **declared})


def whole(amount: int = 3, **limits: Any) -> Net:
    return of(QuantitativePlace("Till", "whole", amount, **limits))


def real(amount: float = 1.5, **limits: Any) -> Net:
    return of(QuantitativePlace("Water", "real", amount, **limits))


def cellar(**declared: Any) -> Net:
    return of(
        QuantitativePlace("Keg", "real", 1.5, capacity=2.0, minimum=0.5, port=True), QuantitativePlace("Spilt", "real"),
        **declared,
    )


def tavern(**declared: Any) -> Net:
    return of(SubnetPlace("Cellar", cellar(**declared)), Place("Orders", str), **declared)


def now(net: Net, place: Any) -> Any:
    return NestedNets.level(net, place).amount


def refused(write: Callable, net: Net, place: Any, amount: Any) -> Any:
    """The refusal of ``write``, which leaves the net as it was and tells nobody."""
    before = NestedNets.level(net, place)
    net.drain_events()
    with pytest.raises(ValueError) as met:
        write(net, place, amount)
    assert NestedNets.level(net, place) == before and net.drain_events() == []
    return met.value


def holds(net: Net, name: str, **by_firing: Any) -> None:
    """Has firings of the net itself hold what ``by_firing`` says at the place, as they will
    once arcs may stand on it."""
    place: Any = net.place_named(name)
    place._holds = {
        (0, number): QuantityHolds.of_firing(place.kind, **held) for number, held in enumerate(by_firing.values(), 1)
    }


# --- what is done ---


def test_a_whole_number_is_added_to_removed_from_and_set():
    net = whole(3, capacity=5, minimum=1)
    assert NestedNets.add_amount(net, "Till", 2) is None and now(net, "Till") == 5
    assert NestedNets.remove_amount(net, "Till", 4) is None and now(net, "Till") == 1
    assert NestedNets.set_amount(net, "Till", 4) is None and now(net, "Till") == 4
    assert type(now(net, "Till")) is int


def test_a_real_number_is_added_to_removed_from_and_set():
    net = real(1.5, capacity=2.0, minimum=0.5)
    NestedNets.add_amount(net, "Water", 0.5)
    assert now(net, "Water") == 2.0
    NestedNets.remove_amount(net, "Water", 1.5)
    assert now(net, "Water") == 0.5
    NestedNets.set_amount(net, "Water", 1)
    assert now(net, "Water") == 1.0 and type(now(net, "Water")) is float, "an int serves for a real"


def test_what_is_declared_stays_as_built():
    net = whole(3)
    NestedNets.set_amount(net, "Till", 8)
    assert net.place_named("Till").amount == 3


def test_a_sum_that_rounding_would_carry_past_a_limit_ends_at_the_limit():
    net = of(
        QuantitativePlace("Dissolved", "real", 0.3, capacity=0.9), QuantitativePlace("Vat", "real", 0.7, minimum=0.1),
    )
    NestedNets.add_amount(net, "Dissolved", NestedNets.level(net, "Dissolved").room)
    NestedNets.remove_amount(net, "Vat", NestedNets.level(net, "Vat").available)
    assert (now(net, "Dissolved"), now(net, "Vat")) == (0.9, 0.1)
    assert 0.3 + (0.9 - 0.3) > 0.9 and 0.7 - (0.7 - 0.1) < 0.1


def test_with_a_tolerance_an_amount_as_much_as_fits_is_done_and_ends_at_the_limit():
    net = real(0.7, capacity=1.0, absolute_tolerance=0.001)
    NestedNets.remove_amount(net, "Water", 0.7005)
    assert now(net, "Water") == 0.0
    NestedNets.add_amount(net, "Water", 1.0005)
    assert now(net, "Water") == 1.0
    NestedNets.set_amount(net, "Water", 1.0005)
    assert now(net, "Water") == 1.0
    NestedNets.set_amount(net, "Water", 0.9995)
    assert now(net, "Water") == 1.0, "within it on either side"


def test_a_place_below_its_minimum_is_added_to_and_set_higher():
    net = whole(2, minimum=5)
    NestedNets.add_amount(net, "Till", 1)
    NestedNets.set_amount(net, "Till", 4)
    assert now(net, "Till") == 4
    assert isinstance(refused(NestedNets.set_amount, net, "Till", 3), BelowMinimumError)


def test_a_number_below_0_is_set_where_the_minimum_lets_it():
    net = whole(-20, minimum=-500, capacity=0)
    NestedNets.remove_amount(net, "Till", 480)
    assert now(net, "Till") == -500
    NestedNets.set_amount(net, "Till", -1)
    assert now(net, "Till") == -1


def test_a_port_is_written_by_its_pair_and_a_net_inside_by_itself():
    street = of(SubnetPlace("Tavern", tavern()))
    inner = street.subnet("Tavern")
    NestedNets.add_amount(inner, KEG, 0.25)
    assert now(inner, KEG) == now(inner.subnet("Cellar"), "Keg") == 1.75
    NestedNets.set_amount(inner.subnet("Cellar"), "Spilt", 0.1)
    assert now(inner.subnet("Cellar"), "Spilt") == 0.1
    carrier = of(Place("Cellars", Net, [cellar()], nested=True))
    [(step, _net)] = NestedNets.walk(carrier)
    NestedNets.remove_amount(NestedNets.resolve(carrier, [step]), "Keg", 1.0)
    assert now(carrier.place("Cellars").tokens[0], "Keg") == 0.5


def test_a_port_of_an_encapsulated_net_is_written_from_outside():
    net = tavern(exposed=False)
    keg = NestedNets.resolve(net, [])
    assert isinstance(refused(NestedNets.add_amount, keg, KEG, 0.25), EncapsulatedNetError), "of a subnet, no port of its own"
    alone = cellar(exposed=False)
    NestedNets.add_amount(alone, "Keg", 0.25)
    assert now(alone, "Keg") == 1.75


def test_the_keys_of_a_token_are_worked_out_again_as_an_amount_in_the_net_it_carries_changes():
    net = of(Place(
        "Cellars", Net, [cellar()], nested=True, keys={"left": Key(lambda inner: now(inner, "Keg"), kind=float)},
    ))
    NestedNets.set_amount(net.place("Cellars").tokens[0], "Keg", 0.75)
    assert net.place("Cellars")._keys[0][1] == {"left": 0.75}


def test_a_guard_that_reads_an_amount_in_a_carried_net_is_asked_again():
    def full(cellar: Net) -> bool:
        return now(cellar, "Keg") == 2.0

    net = of(
        Place("Cellars", Net, [cellar()], nested=True, stepping="passive"), Place("Sold", Net, nested=True),
        Transition(
            "Sell", lambda cellar: cellar, guard=Guards.function(full), inputs=[Arcs.take("cellar", "Cellars")],
            outputs=[Arcs.output("sold", "Sold")], inline=True,
        ),
    )
    assert not NestedNets.can_fire(net)
    NestedNets.set_amount(net.place("Cellars").tokens[0], "Keg", 2.0)
    assert NestedNets.can_fire(net)


# --- what is refused, one step past ---


@pytest.mark.parametrize("write, amount, error, words", [
    (NestedNets.add_amount, 3, PlaceFullError, "has a capacity of 5 and holds 3, so it has room for 2 and not for 3"),
    (NestedNets.remove_amount, 3, BelowMinimumError, "keeps 1 and holds 3, so 2 may be removed and not 3"),
    (NestedNets.set_amount, 6, PlaceFullError, "has a capacity of 5, and 6 is above it"),
    (NestedNets.set_amount, 0, BelowMinimumError, "keeps 1 and holds 3, and 0 is less than both"),
])
def test_one_step_past_a_limit_of_a_whole_place_is_refused(write, amount, error, words):
    refusal = refused(write, whole(3, capacity=5, minimum=1), "Till", amount)
    name = NAMES[WRITES.index(write)]
    assert type(refusal) is error and refusal.also == ()
    assert str(refusal) == f"{name} at place 'Till' is refused: place 'Till' {words}"


@pytest.mark.parametrize("write, amount, error, words", [
    (NestedNets.add_amount, 0.500001, PlaceFullError,
     "has a capacity of 2.0 and holds 1.5, so it has room for 0.5 and not for 0.500001"),
    (NestedNets.remove_amount, 1.000001, BelowMinimumError,
     "keeps 0.5 and holds 1.5, so 1.0 may be removed and not 1.000001"),
    (NestedNets.set_amount, 2.000001, PlaceFullError, "has a capacity of 2.0, and 2.000001 is above it"),
    (NestedNets.set_amount, 0.499999, BelowMinimumError, "keeps 0.5 and holds 1.5, and 0.499999 is less than both"),
])
def test_more_than_rounding_past_a_limit_of_a_real_place_is_refused(write, amount, error, words):
    refusal = refused(write, real(1.5, capacity=2.0, minimum=0.5), "Water", amount)
    assert type(refusal) is error and str(refusal).endswith(f"place 'Water' {words}")


@pytest.mark.parametrize("write, amount, limit", [
    (NestedNets.add_amount, math.nextafter(0.5, 1), 2.0), (NestedNets.remove_amount, math.nextafter(1.0, 2), 0.5),
    (NestedNets.set_amount, math.nextafter(2.0, 3), 2.0), (NestedNets.set_amount, math.nextafter(0.5, 0), 0.5),
])
def test_one_step_past_a_limit_of_a_real_place_lands_at_the_limit(write, amount, limit):
    net = real(1.5, capacity=2.0, minimum=0.5)
    write(net, "Water", amount)
    assert NestedNets.level(net, "Water").amount == limit


@pytest.mark.parametrize("write, fits", [
    (NestedNets.add_amount, 0.75), (NestedNets.remove_amount, 1.25), (NestedNets.set_amount, 2.25),
])
def test_more_than_the_tolerances_allow_is_refused(write, fits):
    limits = {"capacity": 2.0, "minimum": 0.5, "absolute_tolerance": 0.25}
    write(real(1.5, **limits), "Water", fits)
    refusal = refused(write, real(1.5, **limits), "Water", fits + 1e-6)
    assert isinstance(refusal, (PlaceFullError, BelowMinimumError))


def test_the_fields_of_a_refusal_are_the_place_s_figures():
    net = real(1.5, capacity=2.0, minimum=0.5)
    full = refused(NestedNets.add_amount, net, "Water", 1.0)
    assert (full.place, full.capacity, full.held, full.present, full.adding) == ("Water", 2.0, 1.5, 1.5, 1.0)
    full = refused(NestedNets.set_amount, net, "Water", 5.0)
    assert (full.capacity, full.held, full.present, full.adding) == (2.0, 0.0, 1.5, 5.0)
    low = refused(NestedNets.remove_amount, net, "Water", 1.25)
    assert (low.place, low.minimum, low.present, low.left) == ("Water", 0.5, 1.5, 0.25)
    low = refused(NestedNets.set_amount, net, "Water", 0.25)
    assert (low.minimum, low.present, low.left) == (0.5, 1.5, 0.25)


def test_the_range_bounds_a_place_that_declares_no_capacity():
    assert str(refused(NestedNets.add_amount, whole(2**63 - 2), "Till", 2)) == (
        "adding an amount at place 'Till' is refused: place 'Till' may hold at most 9223372036854775807, the end of the "
        "range of a whole number, and holds 9223372036854775806, so it has room for 1 and not for 2"
    )


@pytest.mark.parametrize("write, name", zip(WRITES, NAMES))
@pytest.mark.parametrize("net, place, amount, words", [
    (whole, "Till", 2.0, "is 2.0, a float, not a whole number, which is an int"),
    (whole, "Till", True, "is a bool, not a whole number"),
    (whole, "Till", "2", "is a str, not a whole number"),
    (whole, "Till", 2**63, "is 9223372036854775808, past the range of a whole number, 64 bits signed"),
    (real, "Water", math.nan, "is nan: a real number is finite"),
    (real, "Water", math.inf, "is inf: a real number is finite"),
    (real, "Water", 2**53 + 1, "is 9007199254740993, an int that no float holds exactly: an int serves for a real "
                               "number only where one does"),
])
def test_what_is_no_number_of_the_place_s_kind_is_refused(write, name, net, place, amount, words):
    refusal = refused(write, net(), place, amount)
    assert type(refusal) is UnfitAmountError and refusal.place == place
    assert str(refusal) == f"{name} at place {place!r} is refused: the amount {words}"


@pytest.mark.parametrize("write", WRITES[:2])
@pytest.mark.parametrize("amount, net, place", [(0, whole, "Till"), (-1, whole, "Till"), (0.0, real, "Water"), (-0.5, real, "Water")])
def test_an_amount_added_or_removed_is_above_0(write, amount, net, place):
    assert str(refused(write, net(), place, amount)).endswith(
        f"the amount is {amount}: an amount added or removed is above 0"
    )


def syrup(**declared: Any) -> Net:
    """``Syrup`` stands full, so that any more is past its room."""
    return of(QuantitativePlace("Syrup", "real", 2.0, capacity=2.0, minimum=1.0, absolute_tolerance=0.1, port=True), **declared)


def kinds(refusal: Any) -> list[type]:
    return [type(each) for each in (refusal, *refusal.also)]


@pytest.mark.parametrize("write", WRITES[:2])
def test_an_amount_no_more_than_the_tolerance_is_told_alone_among_the_place_s_own_reasons(write):
    net = syrup()
    holds(net, "Syrup", taste={"read": 2.0})
    refusal = refused(write, net, "Syrup", 0.1)
    assert kinds(refusal) == [WithinToleranceError] and refusal.reason == "within_tolerance"
    assert (refusal.place, refusal.amount, refusal.absolute_tolerance) == ("Syrup", 0.1, 0.1)
    assert str(refusal) == (
        f"{NAMES[WRITES.index(write)]} at place 'Syrup' is refused: the amount 0.1 is no more than the absolute tolerance 0.1 of "
        f"quantitative place 'Syrup', and so is nothing there"
    )
    assert WithinToleranceError not in kinds(refused(write, net, "Syrup", 0.25))


@pytest.mark.parametrize("write", WRITES[:2])
@pytest.mark.parametrize("exposed", [True, False])
@pytest.mark.parametrize("held", [True, False])
def test_an_amount_within_the_tolerance_is_told_with_each_reason_of_another_kind(write, exposed, held):
    """That the place is no port of an encapsulated net, and that a firing holds the net."""
    inner = of(QuantitativePlace("Syrup", "real", 2.0, capacity=2.0, minimum=1.0, absolute_tolerance=0.1), exposed=exposed)
    net = of(
        Place("Jars", Net, [inner], nested=True), Place("Sold", Net, nested=True),
        Transition(
            "Sell", lambda jar: jar, inputs=[Arcs.take("jar", "Jars")], outputs=[Arcs.output("sold", "Sold")],
            waits_for_launch=True, inline=True,
        ),
    )
    if held:
        asyncio.run(NetOperations.fire(net, "Sell"))
    refusal = refused(write, inner, "Syrup", 0.05)
    assert kinds(refusal) == [
        WithinToleranceError, *([] if exposed else [EncapsulatedNetError]), *([HeldByFiringError] if held else []),
    ]


@pytest.mark.parametrize("held", [True, False])
def test_it_is_told_with_the_encapsulated_net_around_and_the_firing_that_holds_the_subnet(held):
    inside = of(
        QuantitativePlace("Syrup", "real", 1.0, absolute_tolerance=0.1, port=True), Place("Taps", str, ["left"], port=True),
        exposed=False,
    )
    net = of(
        SubnetPlace("Bar", inside), Place("Open", str),
        Transition(
            "Open tap", lambda tap: tap, inputs=[Arcs.take("tap", Port("Bar", "Taps"))],
            outputs=[Arcs.output("open", "Open")], waits_for_launch=True, inline=True,
        ),
        exposed=False,
    )
    if held:
        asyncio.run(NetOperations.fire(net, "Open tap"))
    for writer, place in ((net, Port("Bar", "Syrup")), (inside, "Syrup")):
        refusal = refused(NestedNets.add_amount, writer, place, 0.05)
        assert kinds(refusal) == [WithinToleranceError, EncapsulatedNetError, *([SubnetHeldError] if held else [])]


def test_a_set_within_the_tolerance_of_what_is_present_is_done():
    net = real(1.0, absolute_tolerance=0.1)
    NestedNets.set_amount(net, "Water", 1.05)
    assert now(net, "Water") == 1.05


# --- what firings hold ---


def tank() -> Net:
    """``Tank`` as a drain of 2.5 and a fill of 3.0 under way leave it."""
    net = of(QuantitativePlace("Tank", "real", 6.0, minimum=1.0, capacity=10.0))
    holds(net, "Tank", drain={"take": 2.5}, fill={"put": 3.0})
    return net


def test_a_write_counts_what_firings_took_and_the_room_they_reserved():
    net = tank()
    assert str(refused(NestedNets.add_amount, net, "Tank", 1.5)) == (
        "adding an amount at place 'Tank' is refused: place 'Tank' has a capacity of 10.0 and holds 3.5, with 2.5 out and "
        "3.0 coming by firings reserved, in flight or between tries, so it has room for 1.0 and not for 1.5"
    )
    assert str(refused(NestedNets.set_amount, net, "Tank", 5.0)) == (
        "setting the amount at place 'Tank' is refused: place 'Tank' has a capacity of 10.0, and 5.0, with 2.5 out and "
        "3.0 coming by firings reserved, in flight or between tries, comes to 10.5"
    )
    assert isinstance(refused(NestedNets.set_amount, net, "Tank", 0.5), BelowMinimumError)
    NestedNets.add_amount(net, "Tank", 1.0)
    level = NestedNets.level(net, "Tank")
    assert (level.amount, level.out, level.coming, level.room) == (4.5, 2.5, 3.0, 0.0)


def test_a_set_past_the_range_while_firings_hold_an_amount_is_told_in_one_sentence():
    net = of(QuantitativePlace("Tank", "whole", 7))
    holds(net, "Tank", drain={"take": 5})
    assert str(refused(NestedNets.set_amount, net, "Tank", 2**63 - 1)) == (
        "setting the amount at place 'Tank' is refused: place 'Tank' may hold at most 9223372036854775807, the end of the "
        "range of a whole number, and 9223372036854775807, with 5 out and 0 coming by firings reserved, in flight or "
        "between tries, comes to 9223372036854775807"
    )


def test_a_set_leaves_what_firings_took_out_beside_it():
    net = tank()
    NestedNets.set_amount(net, "Tank", 4.0)
    level = NestedNets.level(net, "Tank")
    assert (level.amount, level.out, level.coming, level.room) == (4.0, 2.5, 3.0, 0.5)
    place: Any = net.place_named("Tank")
    assert [(key, hold.before_set) for key, hold in sorted(place._holds.items())] == [((0, 1), True), ((0, 2), True)]
    NestedNets.remove_amount(net, "Tank", 3.0)
    assert now(net, "Tank") == 1.0


def test_a_write_that_would_leave_less_than_a_firing_reads_is_refused():
    net = whole(8, minimum=1)
    holds(net, "Till", taste={"read": 5}, sip={"read": 2})
    NestedNets.remove_amount(net, "Till", 1)
    refusal = refused(NestedNets.remove_amount, net, "Till", 4)
    assert type(refusal) is AmountBeingReadError and refusal.reason == "amount_being_read"
    assert (refusal.place, refusal.amount, refusal.present, refusal.reading) == ("Till", 4, 7, 5)
    assert str(refusal) == (
        "removing an amount at place 'Till' is refused: firings read 5 of the 7 that place 'Till' holds, so 2 may be "
        "removed and not 4"
    )
    refusal = refused(NestedNets.set_amount, net, "Till", 7)
    assert refusal.reason == "amount_being_read" and refusal.also == ()
    assert str(refusal) == (
        "setting the amount at place 'Till' is refused: firings read 5 of the 7 that place 'Till' holds, and the amount "
        "is set only while none reads it"
    )
    NestedNets.add_amount(net, "Till", 4)
    assert now(net, "Till") == 11


# --- every reason, in the order of a write of tokens ---


def test_every_reason_is_told_in_order():
    net = tavern(exposed=False)
    subnet = net.subnet("Cellar")
    holds(subnet, "Keg", taste={"read": 1.25})
    refusal = refused(NestedNets.remove_amount, net, KEG, 1.25)
    assert [type(each) for each in (refusal, *refusal.also)[:2]] == [EncapsulatedNetError, BelowMinimumError]
    assert [getattr(each, "reason", None) for each in refusal.also] == [None, "amount_being_read"]
    unfit = refused(NestedNets.remove_amount, net, KEG, -1)
    assert [isinstance(each, EncapsulatedNetError) for each in (unfit, *unfit.also)] == [False, True]
    assert "keeps" not in str(unfit), "what is no amount is compared with nothing"


@pytest.mark.parametrize("number, error", [(6, PlaceFullError), (0, BelowMinimumError)])
def test_a_set_past_a_limit_of_a_place_being_read_tells_both(number, error):
    net = whole(3, capacity=5, minimum=1)
    holds(net, "Till", taste={"read": 2})
    refusal = refused(NestedNets.set_amount, net, "Till", number)
    assert type(refusal) is error and [each.reason for each in refusal.also] == ["amount_being_read"]


def test_a_net_inside_an_encapsulated_one_is_written_by_nobody_outside():
    net = of(SubnetPlace("Cellar", cellar()), exposed=False)
    refusal = refused(NestedNets.set_amount, net.subnet("Cellar"), "Spilt", 1.0)
    assert isinstance(refusal, EncapsulatedNetError) and "is inside" in str(refusal)


@pytest.mark.parametrize("write", WRITES)
def test_a_private_place_of_an_encapsulated_net_is_refused(write):
    net = cellar(exposed=False)
    refusal = refused(write, net, "Spilt", 0.5)
    assert isinstance(refusal, EncapsulatedNetError) and refusal.place == "Spilt"
    assert str(refusal).startswith(f"{NAMES[WRITES.index(write)]} at place 'Spilt' of net ")


@pytest.mark.parametrize("write, name", zip(WRITES, NAMES))
@pytest.mark.parametrize("place, error, words", [
    ("Vat", KeyError, "the net has no place 'Vat'"), (Port("Cellar", "Spilt"), KeyError, "the net has no place"),
    ("Cellar", KeyError, "is a subnet place"),
    ("Orders", ValueError, "place 'Orders' is refused: place 'Orders' holds tokens and is no quantitative place"),
])
def test_only_a_quantitative_place_the_net_reaches_is_written(write, name, place, error, words):
    with pytest.raises(error, match=words) as met:
        write(tavern(), place, "no number")
    assert error is KeyError or str(met.value).startswith(f"{name} at place 'Orders'")


# --- who may write ---


def with_a_firing_that(act: Callable[[Net], Any]) -> tuple[Net, Net, list[Exception]]:
    """A net whose firing takes a token that carries a cellar and does ``act`` to it."""
    met: list[Exception] = []

    def serve(cellar: Net) -> Net:
        try:
            act(cellar)
        except Exception as error:
            met.append(error)
        return cellar

    inner = cellar()
    net = of(
        Place("Cellars", Net, [inner], nested=True), Place("Served", Net, nested=True),
        Transition(
            "Serve", serve, inputs=[Arcs.take("cellar", "Cellars")], outputs=[Arcs.output("served", "Served")], inline=True,
        ),
    )
    return net, inner, met


@pytest.mark.parametrize("write, name", zip(WRITES, NAMES))
def test_a_transition_function_changes_no_amount_in_a_net_it_took(write, name):
    net, inner, met = with_a_firing_that(lambda cellar: write(cellar, "Keg", 0.75))
    firing = asyncio.run(NetOperations.fire(net, wait=True))
    [refusal] = met
    assert str(refusal) == (
        f"{name} at place 'Keg' by a transition function: a transition function changes no amount in a net it took. Put a "
        f"token at a port of that net, for a transition of its own to act on"
    )
    assert firing.outcome.error.__cause__ is refusal, "though the function caught it"
    assert now(inner, "Keg") == 1.5 and list(net.place("Cellars").tokens) == [inner]


def test_a_transition_function_writes_no_other_net_of_its_tree():
    net, inner, met = with_a_firing_that(lambda _cellar: NestedNets.set_amount(net, "Stock", 1))
    asyncio.run(NetOperations.fire(net, wait=True))
    assert isinstance(met[0], ReadOnlyError)


def test_an_observer_changes_no_amount():
    net, met = whole(), []

    def observe(event: Any, path: Any, told: Net) -> None:
        with pytest.raises(ReadOnlyError) as refusal:
            NestedNets.set_amount(net, "Till", 9)
        met.append(refusal.value)

    NetOperations.observe(net, observe)
    NestedNets.add_amount(net, "Till", 1)
    assert len(met) == 1 and now(net, "Till") == 4


def test_a_net_a_firing_holds_is_written_by_nobody_else():
    net = of(
        Place("Cellars", Net, [cellar()], nested=True), Place("Sold", Net, nested=True),
        Transition(
            "Sell", lambda cellar: cellar, inputs=[Arcs.take("cellar", "Cellars")], outputs=[Arcs.output("sold", "Sold")],
            waits_for_launch=True, inline=True,
        ),
    )
    inner = net.place("Cellars").tokens[0]
    asyncio.run(NetOperations.fire(net, "Sell"))
    for write in WRITES:
        assert isinstance(refused(write, inner, "Keg", 0.5), HeldByFiringError)
        unfit = refused(write, inner, "Keg", "half")
        assert [isinstance(each, HeldByFiringError) for each in (unfit, *unfit.also)] == [False, True]


def test_a_subnet_held_still_by_a_firing_at_its_port_is_not_written():
    inside = of(QuantitativePlace("Keg", "real", 1.5, port=True), Place("Taps", str, ["left"], port=True))
    net = of(
        SubnetPlace("Cellar", inside), Place("Open", str),
        Transition(
            "Open tap", lambda tap: tap, inputs=[Arcs.take("tap", Port("Cellar", "Taps"))],
            outputs=[Arcs.output("open", "Open")], waits_for_launch=True, inline=True,
        ),
    )
    asyncio.run(NetOperations.fire(net, "Open tap"))
    assert isinstance(refused(NestedNets.add_amount, net, KEG, 0.25), SubnetHeldError)
    assert isinstance(refused(NestedNets.add_amount, inside, "Keg", 0.25), SubnetHeldError)


def test_a_place_below_its_minimum_is_not_set_down_a_tolerance_at_a_time():
    net = real(0.625, minimum=1.0, absolute_tolerance=0.25)
    assert isinstance(refused(NestedNets.set_amount, net, "Water", 0.5), BelowMinimumError)
    NestedNets.set_amount(net, "Water", 0.625)
    assert now(net, "Water") == 0.625


END, TOP = sys.float_info.max, 2**63 - 1  # the ends of the two ranges


@pytest.mark.parametrize("kind, number, minimum, held, out, coming", [
    ("whole", TOP, -(2**63), {"take": 5 * 10**18}, TOP, 0),
    ("whole", -(2**63), -(2**63), {"put": 5 * 10**18}, 0, TOP),
    ("real", END, -END, {"take": 1e308}, END, 0.0),
])
def test_what_firings_hold_is_told_as_the_end_of_the_range_where_it_adds_up_to_more(
    kind, number, minimum, held, out, coming,
):
    end = TOP if kind == "whole" else END
    net = of(
        QuantitativePlace("Vat", kind, number, minimum=minimum), QuantitativePlace("Slips", "whole", 1),
        Transition(
            "Fill", None, inputs=[Arcs.take("slip", "Slips", amount=1)], outputs=[Arcs.output("mix", "Vat", amount=end)],
        ),
    )
    holds(net, "Vat", first=held, second=held, third=held)
    under_way = f"with {out} out and {coming} coming by firings reserved, in flight or between tries"
    a_set = refused(NestedNets.set_amount, net, "Vat", end)
    added = refused(NestedNets.add_amount, net, "Vat", end)
    with pytest.raises(ValueError) as fired:
        asyncio.run(NetOperations.fire(net, "Fill"))
    assert isinstance(a_set, PlaceFullError) and isinstance(added, PlaceFullError)
    for told in (a_set, added, fired.value):
        assert under_way in str(told) and not {"inf", "nan"} & set(re.findall(r"\w+", str(told)))
        assert all(abs(int(figure)) <= 2**63 for figure in re.findall(r"\b\d{19,}\b", str(told)))
    assert a_set.held == end


def test_what_a_place_holds_is_no_infinity_where_what_firings_took_is_past_the_range():
    """A firing took from it before the number was set, and another after."""
    net = of(QuantitativePlace("Vat", "real", 0.0, minimum=-END))
    holds(net, "Vat", first={"take": 1e308}, second={"take": 1e308})
    place: Any = net.place_named("Vat")
    place._holds[(0, 1)] = QuantityHolds.as_a_set_leaves([place._holds[(0, 1)]])[0]
    assert refused(NestedNets.add_amount, net, "Vat", 5e307).held == END
