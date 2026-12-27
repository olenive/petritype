"""A level tells the two tolerances of its place, beside figures that they do not widen, so that
a designer's function may judge as the engine does (``Level.absolute_tolerance``,
``Level.relative_tolerance``)."""

import math

import pytest
from pydantic import ValidationError

from petritype import Level, NestedNets, NetOperations, QuantitativePlace
from petritype.core.quantities import QuantityHolds, QuantityLevels, QuantityLimits

KEG = {
    "amount": 1.5, "out": 0.5, "coming": 0.25, "minimum": 0.5, "capacity": 4.0, "available": 1.0, "room": 1.75,
    "reading": None, "absolute_tolerance": 0.25, "relative_tolerance": 1e-6,
}


def refusal(made, figures) -> str:
    with pytest.raises(ValidationError) as refused:
        made(**figures)
    [error] = refused.value.errors()
    return error["msg"].removeprefix("Value error, ")


def test_a_level_read_from_a_net_has_the_tolerances_of_its_place():
    net = NetOperations.build([
        QuantitativePlace("Syrup", "real", 0.7, absolute_tolerance=1e-6, relative_tolerance=1e-5), QuantitativePlace("Air", "real"),
        QuantitativePlace("Bottles", "whole", 4),
    ])
    assert NestedNets.level(net, "Syrup") == Level[float](
        amount=0.7, out=0.0, coming=0.0, minimum=0.0, capacity=None, available=0.7, room=None, absolute_tolerance=1e-6,
        relative_tolerance=1e-5,
    )
    air, bottles = NestedNets.level(net, "Air"), NestedNets.level(net, "Bottles")
    assert (air.absolute_tolerance, air.relative_tolerance) == (0.0, 1e-9)
    assert (bottles.absolute_tolerance, bottles.relative_tolerance) == (None, None)


def test_no_other_figure_is_widened_by_them():
    holds = [QuantityHolds.of_firing("real", take=0.5, read=0.75), QuantityHolds.of_firing("real", put=0.25)]
    with_one, without = (
        QuantityLevels.level(QuantityLevels.standing(
            QuantityLimits(kind="real", minimum=0.5, capacity=4.0, **tolerances), 2.0, holds,
        )) for tolerances in ({"absolute_tolerance": 0.25, "relative_tolerance": 1e-6}, {})
    )
    assert with_one == Level[float](**{**KEG, "reading": 0.75, "available": 0.75})
    assert without == with_one.model_copy(update={"absolute_tolerance": 0.0, "relative_tolerance": 1e-9})


def test_a_hand_made_level_in_reals_states_them_or_has_those_of_a_place_that_declares_none():
    keg = Level[float](**KEG)
    assert (keg.absolute_tolerance, keg.relative_tolerance) == (0.25, 1e-6)
    figures = {name: figure for name, figure in KEG.items() if "tolerance" not in name}
    keg = Level[float](**figures)
    assert (keg.absolute_tolerance, keg.relative_tolerance) == (0.0, 1e-9)


@pytest.mark.parametrize("tolerance, words", [
    (-0.25,
     "a level says that the absolute tolerance is -0.25: only what is present, the minimum and the capacity may be below 0"),
    (math.nan, "a level says that the absolute tolerance is nan: a real number is finite"),
    (math.inf, "a level says that the absolute tolerance is inf: a real number is finite"),
    (1, "a level of 1.5 present says that the absolute tolerance is 1: its figures are of one kind, all whole numbers, each an "
        "int, or all reals, each a float"),
    (1.75, "a level says that the absolute tolerance 1.75 and the relative tolerance 1e-06 allow a difference of 1.750004 "
           "at the capacity 4.0 and the minimum 0.5, which is not less than half of what lies between them, so that one "
           "number could be the same amount as both: count from another origin"),
])
def test_a_tolerance_no_place_could_have_is_refused(tolerance, words):
    assert refusal(Level[float], {**KEG, "absolute_tolerance": tolerance}) == words


@pytest.mark.parametrize("tolerance, words", [
    (1e-10, "a level says that the relative tolerance is 1e-10: it is no less than 1e-09"),
    (1.0, "a level says that the relative tolerance is 1.0: it is a share, less than 1"),
])
def test_a_relative_tolerance_no_place_could_have_is_refused(tolerance, words):
    assert refusal(Level[float], {**KEG, "relative_tolerance": tolerance}) == words


@pytest.mark.parametrize("tolerance", [1, 0.5])
def test_a_level_in_whole_numbers_has_none(tolerance):
    figures = {"amount": 3, "out": 0, "coming": 1, "minimum": 0, "capacity": 5, "available": 3, "room": 1}
    assert refusal(Level, {**figures, "absolute_tolerance": tolerance}) == (
        f"a level in whole numbers has an absolute tolerance of {tolerance}: only one in reals may have one"
    )
