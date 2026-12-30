"""A quantitative place holds one number in place of tokens: what it declares, and what it
refuses to be declared with, every reason at once (``QuantitativePlace``)."""

import copy
import inspect
import pickle

import pytest
from pydantic import ValidationError

from petritype import NestedNets, NetOperations, Parameter, Place, QuantitativePlace


def refusal(*given, **declared) -> str:
    with pytest.raises(ValidationError) as refused:
        QuantitativePlace(*given, **declared)
    [error] = refused.value.errors()
    return error["msg"].removeprefix("Value error, ")


def number_of(place):
    """What the net of ``place`` alone tells of it."""
    return NestedNets.level(NetOperations.build([place]), place.name).amount


def test_it_is_given_a_name_a_kind_and_a_number_and_the_rest_by_keyword():
    parameters = inspect.signature(QuantitativePlace).parameters
    assert [name for name, each in parameters.items() if each.kind is each.POSITIONAL_OR_KEYWORD] == [
        "name", "kind", "amount",
    ]
    assert [name for name, each in parameters.items() if each.kind is each.KEYWORD_ONLY] == [
        "capacity", "minimum", "absolute_tolerance", "relative_tolerance", "port", "group",
    ]


def test_it_holds_0_with_a_minimum_of_0_and_no_capacity_unless_said():
    place = QuantitativePlace("Keg", "real")
    assert (place.amount, place.minimum, place.capacity, place.port, place.group) == (0.0, 0.0, None, False, None)


@pytest.mark.parametrize("kind, kept", [("whole", int), ("real", float)])
def test_its_numbers_are_kept_as_its_kind_keeps_them(kind, kept):
    place = QuantitativePlace("Keg", kind, 3, capacity=5, minimum=1)
    assert (place.amount, place.capacity, place.minimum) == (3, 5, 1)
    assert {type(number) for number in (place.amount, place.capacity, place.minimum)} == {kept}


def test_its_number_may_be_below_its_minimum_and_all_of_them_below_0():
    assert QuantitativePlace("Stock", "whole", 3, minimum=5).amount == 3
    overdraft = QuantitativePlace("Account", "whole", -20, capacity=-18, minimum=-30)
    assert (overdraft.amount, overdraft.capacity, overdraft.minimum) == (-20, -18, -30)
    assert QuantitativePlace("Closed", "whole", capacity=0).capacity == 0


@pytest.mark.parametrize("given, declared, words", [
    (("Keg", "whole", 2.0), {}, "the initial number is 2.0, a float, not a whole number, which is an int"),
    (("Keg", "real", True), {}, "the initial number is a bool, not a real number"),
    (("Keg", "real", float("inf")), {}, "the initial number is inf: a real number is finite"),
    (("Keg", "whole", 4), {"capacity": 3}, "the initial number 4 is above the capacity 3"),
    (("Keg", "whole", 1), {"capacity": 3, "minimum": 5}, "the minimum 5 is above the capacity 3"),
    (("Keg", "complex"), {}, "the kind of a quantitative place is \"whole\" or \"real\", not 'complex'"),
    (("Keg", "real"), {"capacity": Parameter("size")},
     "the capacity is the net parameter 'size': a quantitative place declares a number of its own there"),
    (("Keg", "real"), {"minimum": Parameter("least")},
     "the minimum is the net parameter 'least': a quantitative place declares a number of its own there"),
])
def test_a_declaration_that_cannot_hold_is_refused_naming_the_place(given, declared, words):
    assert refusal(*given, **declared) == f"quantitative place 'Keg': {words}"


def test_every_reason_is_told_at_once():
    assert refusal("Keg", "whole", 9, capacity=3, minimum=5, group="") == (
        "quantitative place 'Keg': the minimum 5 is above the capacity 3; also, the initial number 9 is above the "
        "capacity 3; also, its group is named by the empty string; a name holds at least one character"
    )
    assert refusal("Keg", "whole", 1.5, capacity=2.5, minimum=True) == (
        "quantitative place 'Keg': the minimum is a bool, not a whole number; also, the capacity is 2.5, a float, not "
        "a whole number, which is an int; also, the initial number is 1.5, a float, not a whole number, which is an int"
    )
    assert refusal("Keg", "whole", 9, capacity=3, minimum=Parameter("least")).count("; also, ") == 1


def test_a_capacity_below_0_needs_a_number_given():
    assert refusal("Account", "whole", capacity=-18, minimum=-30) == (
        "quantitative place 'Account': the initial number 0 is above the capacity -18"
    )


def test_an_empty_name_is_refused():
    assert refusal("", "whole") == (
        "quantitative place '': it is named by the empty string; a name holds at least one character"
    )


@pytest.mark.parametrize("word", ["type", "tokens", "nested", "autonomous", "keys", "filter"])
def test_it_has_nothing_of_a_token_place(word):
    with pytest.raises(TypeError, match=word):
        QuantitativePlace("Keg", "real", **{word: None})
    assert word == "tokens" or not hasattr(QuantitativePlace("Keg", "real"), word)


def test_its_tokens_read_as_none_so_that_a_program_may_go_over_every_place():
    net = NetOperations.build([QuantitativePlace("Keg", "real", 1.5), Place("Orders", str, ["ale"])])
    assert [len(place.tokens) for place in net.places] == [0, 1]


@pytest.mark.parametrize("attribute", ["name", "kind", "amount", "capacity", "minimum", "port", "group"])
def test_what_it_declares_is_fixed(attribute):
    place = QuantitativePlace("Keg", "real", 1.0)
    for act in (lambda: setattr(place, attribute, 1.0), lambda: delattr(place, attribute)):
        with pytest.raises(AttributeError, match="quantitative place 'Keg' is fixed once built"):
            act()


def test_a_copy_of_it_belongs_to_no_net_and_keeps_its_number():
    place = QuantitativePlace("Keg", "real", 1.5, capacity=2.0, minimum=0.5, port=True, group="Cellar")
    NetOperations.build([place])
    for made in (place.model_copy(), copy.copy(place), copy.deepcopy(place), pickle.loads(pickle.dumps(place))):
        assert made.model_dump() == place.model_dump() and made is not place
        assert number_of(made) == 1.5


def test_a_copy_with_changes_is_built_through_every_check():
    place = QuantitativePlace("Keg", "real", 1.0, capacity=2.0)
    place._number = 1.5  # as a landing leaves it
    assert number_of(place.model_copy()) == number_of(place.model_copy(update={"name": "Vat"})) == 1.5
    with pytest.raises(ValidationError, match="the initial number 1.5 is above the capacity 1.0"):
        place.model_copy(update={"capacity": 1.0})
