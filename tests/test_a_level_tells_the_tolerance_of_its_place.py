"""A level tells the tolerance of its place, beside figures that it does not widen, so that a
designer's function may judge as the engine does (``Level.tolerance``)."""

import math

import pytest
from pydantic import ValidationError

from petritype import Level, NestedNets, NetOperations, QuantitativePlace
from petritype.core.quantities import QuantityHolds, QuantityLevels, QuantityLimits

KEG = {
    "amount": 1.5, "out": 0.5, "coming": 0.25, "minimum": 0.5, "capacity": 4.0, "available": 1.0, "room": 1.75,
    "reading": None, "tolerance": 0.25,
}


def refusal(made, figures) -> str:
    with pytest.raises(ValidationError) as refused:
        made(**figures)
    [error] = refused.value.errors()
    return error["msg"].removeprefix("Value error, ")


def test_a_level_read_from_a_net_has_the_tolerance_its_place_declares():
    net = NetOperations.build([
        QuantitativePlace("Syrup", "real", 0.7, tolerance=1e-6), QuantitativePlace("Air", "real"),
        QuantitativePlace("Bottles", "whole", 4),
    ])
    assert NestedNets.level(net, "Syrup") == Level[float](
        amount=0.7, out=0.0, coming=0.0, minimum=0.0, capacity=None, available=0.7, room=None, tolerance=1e-6,
    )
    assert NestedNets.level(net, "Air").tolerance is None
    assert NestedNets.level(net, "Bottles").tolerance is None


def test_no_other_figure_is_widened_by_it():
    holds = [QuantityHolds.of_firing("real", take=0.5, read=0.75), QuantityHolds.of_firing("real", put=0.25)]
    with_one, without = (
        QuantityLevels.level(QuantityLevels.standing(
            QuantityLimits(kind="real", minimum=0.5, capacity=4.0, tolerance=tolerance), 2.0, holds,
        )) for tolerance in (0.25, None)
    )
    assert with_one == Level[float](**{**KEG, "reading": 0.75, "available": 0.75})
    assert without == with_one.model_copy(update={"tolerance": None})


def test_a_hand_made_level_may_have_one_and_has_none_unless_said():
    assert Level[float](**KEG).tolerance == 0.25
    del (figures := dict(KEG))["tolerance"]
    assert Level[float](**figures).tolerance is None


@pytest.mark.parametrize("tolerance, words", [
    (0.0, "a level says that the tolerance is 0.0: it is above 0"),
    (-0.25,
     "a level says that the tolerance is -0.25: only what is present, the minimum and the capacity may be below 0"),
    (math.nan, "a level says that the tolerance is nan: a real number is finite"),
    (math.inf, "a level says that the tolerance is inf: a real number is finite"),
    (1, "a level of 1.5 present says that the tolerance is 1: its figures are of one kind, all whole numbers, each an "
        "int, or all reals, each a float"),
    (1.75, "a level says that the tolerance 1.75 is not less than half the difference between the capacity 4.0 and the "
           "minimum 0.5, so that one number could be within it of both limits"),
])
def test_a_tolerance_no_place_could_have_is_refused(tolerance, words):
    assert refusal(Level[float], {**KEG, "tolerance": tolerance}) == words


@pytest.mark.parametrize("tolerance", [1, 0.5])
def test_a_level_in_whole_numbers_has_none(tolerance):
    figures = {"amount": 3, "out": 0, "coming": 1, "minimum": 0, "capacity": 5, "available": 3, "room": 1}
    assert refusal(Level, {**figures, "tolerance": tolerance}) == (
        f"a level in whole numbers has a tolerance of {tolerance}: only one in reals may have one"
    )
