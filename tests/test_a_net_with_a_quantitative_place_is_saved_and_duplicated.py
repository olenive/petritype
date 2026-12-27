"""A net with quantitative places is saved, loaded, restored, copied and pickled with their
numbers: each as it stands, a real one to the last bit, below its minimum or not, never over
its capacity. A form that leaves a number out, or gives one that is none, is refused with every
such fault at once."""

import asyncio
import copy
import json
import math
import pickle
from typing import Any, Callable

import pytest
from pydantic import BaseModel

from petritype import (
    Arcs, HeldByFiringError, IncompleteSaveError, MalformedSaveError, NestedNets, Net, NetJson, NetOperations, Place,
    PlaceFullError, Port, QuantitativePlace, SubnetPlace, Templates, Transition,
)
from petritype.core.events import Resynced
from petritype.core.quantities import QuantityHolds

CELLAR, TAVERN = "a cellar with a keg", "a tavern over a cellar"
KEG = Port("Cellar", "Keg")


def cellar() -> Net:
    return NetOperations.build([
        QuantitativePlace("Keg", "real", 1.5, capacity=2.0, minimum=0.5, port=True), Place("Orders", str, ["ale"], port=True),
        QuantitativePlace("Till", "whole", 20, capacity=30, minimum=5),
    ], exposed=True)


def greet(guest: str) -> str:
    return guest


def tavern() -> Net:
    return NetOperations.build([
        Place("Guests", str, ["Ann"]), SubnetPlace("Cellar", Templates.build(CELLAR)), QuantitativePlace("Takings", "whole"),
        Transition(
            "Greet", greet, inputs=[Arcs.take("guest", "Guests")], outputs=[Arcs.output("same", "Guests")],
            waits_for_launch=True, inline=True,
        ),
    ], exposed=True)


@pytest.fixture(autouse=True)
def templates():
    Templates.register(CELLAR, cellar)
    Templates.register(TAVERN, tavern)
    yield
    Templates.forget(CELLAR)
    Templates.forget(TAVERN)


def of(template: str) -> Net:
    return Templates.build(template)


def changed() -> Net:
    """A tavern whose every number has moved since it was built, one of them below its minimum."""
    net = of(TAVERN)
    NestedNets.set_amount(net, KEG, 0.1 + 0.2 + 0.5)
    NetJson.load_into(net.subnet("Cellar"), {**NetJson.save(net.subnet("Cellar")), "marking": {
        "Keg": 0.1 + 0.2 + 0.5, "Orders": ["ale", "stout"], "Till": 3,
    }})
    NestedNets.add_amount(net, "Takings", 2**60 + 1)
    return net


def levels(net: Net) -> tuple:
    inner = net.subnet("Cellar")
    return NestedNets.level(net, "Takings"), NestedNets.level(net, KEG), NestedNets.level(inner, "Till")


def through_text(form: Any) -> Any:
    return json.loads(json.dumps(form))


# --- saved and restored ---


def test_a_save_gives_each_number_by_its_place_in_the_order_declared():
    form = NetJson.save(changed())
    assert list(form["marking"]) == ["Guests", "Cellar", "Takings"]
    assert form["marking"]["Takings"] == 2**60 + 1
    [inner] = form["marking"]["Cellar"]
    assert list(inner["marking"].items()) == [("Keg", 0.8), ("Orders", ["ale", "stout"]), ("Till", 3)]
    assert json.dumps(inner["marking"]) == '{"Keg": 0.8, "Orders": ["ale", "stout"], "Till": 3}'
    assert "tolerance" not in json.dumps(form)


@pytest.mark.parametrize("way", [
    lambda net: NetJson.restore(NetJson.save(net)),
    lambda net: NetJson.restore(through_text(NetJson.save(net))),
    lambda net: NetJson.load_into(of(TAVERN), NetJson.save(net)),
    lambda net: Net.model_validate_json(net.model_dump_json()),
    copy.deepcopy, copy.copy, NestedNets.duplicate, lambda net: net.model_copy(), lambda net: pickle.loads(pickle.dumps(net)),
])
def test_what_comes_back_is_the_same_net_and_goes_its_own_way(way: Callable[[Net], Net]):
    net = changed()
    before, form = levels(net), NetJson.save(net)
    back = way(net)
    assert back is not net and NetJson.save(back) == form
    assert levels(back) == before and [type(level) for level in levels(back)] == [type(level) for level in before]
    assert levels(back)[2].amount == 3 < levels(back)[2].minimum
    NestedNets.add_amount(back, "Takings", 5)
    NestedNets.remove_amount(back, KEG, 0.25)
    assert levels(net) == before and levels(back) != before
    NestedNets.add_amount(net, "Takings", 1)
    assert NestedNets.level(back, "Takings").amount == 2**60 + 6


@pytest.mark.parametrize("number", [
    0.1 + 0.2, 1 / 3, math.nextafter(2.0, 0), 5e-324, -0.0, 1e-7, 123456789.123456789, -1.7976931348623157e308, 1e22,
])
def test_a_real_number_comes_back_to_the_last_bit(number):
    def build() -> Net:
        return NetOperations.build([QuantitativePlace("Vat", "real", minimum=-1.7976931348623157e308)], exposed=True)

    net, other = build(), build()
    NestedNets.set_amount(net, "Vat", number)
    marking = json.loads(json.dumps(net.export_marking()))
    other.import_marking(marking)
    assert NestedNets.level(other, "Vat").amount.hex() == (number + 0.0).hex()
    assert repr(marking["Vat"]) == repr(number + 0.0)


def test_a_number_within_the_tolerance_of_a_limit_comes_back_as_it_is():
    def build(amount: float = 0.0) -> Net:
        return NetOperations.build([QuantitativePlace("Vat", "real", amount, capacity=1.0, absolute_tolerance=0.1)], exposed=True)

    net = build(0.95)
    assert net.export_marking() == {"Vat": 0.95}
    other = build()
    other.import_marking({"Vat": 0.95})
    assert NestedNets.level(other, "Vat").amount == NestedNets.level(copy.deepcopy(net), "Vat").amount == 0.95


def test_an_int_serves_for_a_real_in_a_form():
    net = of(CELLAR)
    net.import_marking({"Keg": 2, "Till": 5})
    assert type(net.place_named("Keg")._number) is float


def test_minus_zero_in_a_form_is_kept_as_zero():
    net = of(CELLAR)
    net.import_marking({"Keg": -0.0, "Till": 5})
    assert json.dumps(net.export_marking()["Keg"]) == "0.0"


def test_a_net_a_token_carries_is_saved_and_copied_with_its_numbers():
    class Cart(BaseModel):
        load: Net

        def __petritype_nets__(self) -> dict[str, Net]:
            return {"load": self.load}

    def carts() -> Net:
        return NetOperations.build([Place("Carts", Cart, nested=True)], exposed=True)

    net, other, inner = carts(), carts(), of(CELLAR)
    NestedNets.remove_amount(inner, "Till", 13)
    NestedNets.put(net, "Carts", [Cart(load=inner)])
    other.import_marking(through_text(net.export_marking()))
    for back in (other, copy.deepcopy(net)):
        assert NestedNets.level(back.place("Carts").tokens[0].load, "Till").amount == 7


def test_a_save_and_a_copy_give_back_what_firings_took():
    """As if none had been made; what was taken before a set is out beside the number."""
    net = NetOperations.build([
        QuantitativePlace("Tank", "real", 6.0, minimum=1.0, capacity=10.0), QuantitativePlace("Till", "whole", 9),
    ], exposed=True)
    tank, till = net.place_named("Tank"), net.place_named("Till")
    tank._holds = {(0, 1): QuantityHolds.of_firing("real", take=2.5), (0, 2): QuantityHolds.of_firing("real", put=3.0)}
    till._holds = {(0, 1): QuantityHolds.of_firing("whole", take=4)}
    assert net.export_marking() == {"Tank": 6.0, "Till": 9}
    NestedNets.set_amount(net, "Tank", 4.0)
    assert net.export_marking() == {"Tank": 6.5, "Till": 9}
    for back in (copy.deepcopy(net), pickle.loads(pickle.dumps(net))):
        level = NestedNets.level(back, "Tank")
        assert (level.amount, level.out, level.coming) == (6.5, 0.0, 0.0)
        assert NestedNets.level(back, "Till").amount == 9
    assert copy.copy(tank)._number == tank.model_copy(update={"name": "Vat"}).amount == 6.5
    assert NestedNets.level(net, "Tank").amount == 4.0, "the original as it was"


def test_a_load_is_told_as_every_place_read_again():
    net = of(CELLAR)
    net.record_events = True
    net.import_marking({"Keg": 1.0, "Till": 6})
    assert net.drain_events() == [Resynced("Keg"), Resynced("Orders"), Resynced("Till")]


# --- refused ---


def refused(act: Callable[[], Any], net: Net) -> Any:
    before = NetJson.save(net)
    with pytest.raises((ValueError, KeyError)) as met:
        act()
    assert NetJson.save(net) == before
    return met.value


def with_marking(net: Net, **marking: Any) -> dict:
    form = NetJson.save(net)
    given = {**form["marking"], **marking}
    return {**form, "marking": {name: entry for name, entry in given.items() if entry is not ...}}


def test_a_form_that_leaves_numbers_out_is_refused_naming_each():
    net = of(TAVERN)
    inner = with_marking(net.subnet("Cellar"), Keg=..., Till=...)
    for load in (
        lambda: NetJson.load_into(net, with_marking(net, Takings=..., Cellar=[inner])),
        lambda: NetJson.restore(with_marking(net, Takings=..., Cellar=[inner])),
        lambda: net.import_marking({"Cellar": [inner]}),
    ):
        refusal = refused(load, net)
        assert type(refusal) is IncompleteSaveError and refusal.also == ()
        assert refusal.missing == {(): {"numbers": ("Takings",)}, ("Cellar",): {"numbers": ("Keg", "Till")}}
        assert str(refusal) == (
            "a load is refused: the saved net gives no number for quantitative place 'Takings'; in subnet place "
            "'Cellar': the saved net gives no number for quantitative place 'Keg', 'Till'"
        )


def test_a_marking_alone_gives_the_numbers_of_a_subnet_it_would_empty_too():
    net = of(TAVERN)
    refusal = refused(lambda: net.import_marking({"Takings": 1}), net)
    assert refusal.missing == {("Cellar",): {"numbers": ("Keg", "Till")}}


def test_a_number_left_out_is_told_with_each_given_for_a_place_of_tokens():
    net = of(CELLAR)
    refusal = refused(lambda: NetJson.load_into(net, with_marking(net, Keg=..., Orders=1.5, Till=[3], Vat=2)), net)
    assert type(refusal) is IncompleteSaveError
    assert str(refusal) == (
        "a load is refused: the net has no place 'Vat'; the tokens of 'Orders' must be a list, not float; the number of "
        "'Till' is a list, not a whole number; the saved net gives no number for quantitative place 'Keg'"
    )


@pytest.mark.parametrize("entry, words", [
    ([20], "is a list, not a whole number"), (None, "is a NoneType, not a whole number"), ("20", "is a str, not a whole number"),
    (True, "is a bool, not a whole number"), (20.0, "is 20.0, a float, not a whole number, which is an int"),
    (2**63, "is 9223372036854775808, past the range of a whole number, 64 bits signed"),
])
def test_an_entry_that_is_no_number_of_the_kind_is_malformed(entry, words):
    net = of(CELLAR)
    refusal = refused(lambda: NetJson.load_into(net, with_marking(net, Till=entry)), net)
    assert type(refusal) is MalformedSaveError and refusal.what == "Till" and refusal.also == ()
    assert str(refusal) == f"a load is refused: the number of 'Till' {words}"


@pytest.mark.parametrize("entry", [math.inf, -math.inf, math.nan])
def test_a_real_number_that_is_not_finite_is_malformed(entry):
    net = of(CELLAR)
    refusal = refused(lambda: NetJson.load_into(net, with_marking(net, Keg=entry)), net)
    assert type(refusal) is MalformedSaveError and str(refusal).endswith("a real number is finite")


def test_a_marking_that_is_no_object_is_told_with_no_word_of_its_numbers():
    net = of(CELLAR)
    refusal = refused(lambda: NetJson.load_into(net, {**NetJson.save(net), "marking": [1.5]}), net)
    assert type(refusal) is MalformedSaveError and refusal.what == "marking" and refusal.also == ()


def test_every_malformed_number_is_told_beside_every_other_reason():
    net = of(TAVERN)
    asyncio.run(NetOperations.fire(net, "Greet"))
    inner = with_marking(net.subnet("Cellar"), Keg=2.5, Orders=3, Till="none")
    refusal = refused(lambda: NetJson.load_into(net, with_marking(net, Takings=1.5, Cellar=[inner])), net)
    assert [type(each) for each in (refusal, *refusal.also)] == [
        MalformedSaveError, MalformedSaveError, MalformedSaveError, PlaceFullError, HeldByFiringError,
    ]
    assert "the number of 'Takings' is 1.5" in str(refusal) and "firing 1 of its transition 'Greet' is reserved" in str(refusal)


@pytest.mark.parametrize("place, over, words", [
    ("Keg", math.nextafter(2.0, 3), "place 'Keg' has a capacity of 2.0, and 2.0000000000000004 is above it"),
    ("Till", 31, "place 'Till' has a capacity of 30, and 31 is above it"),
])
def test_a_number_over_the_capacity_is_refused_and_one_at_it_loaded(place, over, words):
    net = of(CELLAR)
    refusal = refused(lambda: NetJson.load_into(net, with_marking(net, **{place: over})), net)
    assert type(refusal) is PlaceFullError and str(refusal) == f"a load is refused: {words}"
    assert (refusal.adding, refusal.held, refusal.present) == (over, 0, NestedNets.level(net, place).amount)
    NetJson.load_into(net, with_marking(net, Keg=2.0, Till=30))
    assert NestedNets.level(net, "Keg").room == 0.0


def test_a_capacity_is_compared_exactly_with_a_number_loaded_whatever_the_tolerance():
    net = NetOperations.build([QuantitativePlace("Vat", "real", capacity=1.0, absolute_tolerance=0.1)], exposed=True)
    assert isinstance(refused(lambda: net.import_marking({"Vat": 1.05}), net), PlaceFullError)


def test_a_net_without_one_is_loaded_as_ever():
    net = NetOperations.build([Place("Orders", str, ["ale"])])
    net.import_marking({})
    assert net.export_marking() == {"Orders": []}
    with pytest.raises(MalformedSaveError, match="the tokens of 'Orders' must be a list, not int"):
        net.import_marking({"Orders": 5})
