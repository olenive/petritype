"""Minus zero is kept as zero in every figure of a level made by hand, as it is wherever else
a number of a quantitative place enters: stated, worked out, and in the words of a refusal."""

import math

import pytest
from pydantic import ValidationError

from petritype import Level


def signs(level: Level[float]) -> set[float]:
    return {math.copysign(1.0, figure) for _name, figure in level if figure is not None}


ALL = {name: -0.0 for name in ("amount", "out", "coming", "minimum", "capacity", "available", "room", "reading")}


@pytest.mark.parametrize("name", ALL)
def test_each_figure_stated_as_minus_zero_is_zero(name):
    level = Level[float](**{"amount": 0.0, "capacity": 0.0, name: -0.0})
    assert math.copysign(1.0, getattr(level, name)) == 1.0 and signs(level) == {1.0}


def test_every_figure_at_once_and_those_worked_out_are_zero():
    assert signs(Level[float](**ALL)) == signs(Level[float](amount=-0.0, minimum=-0.0, capacity=-0.0)) == {1.0}
    assert repr(Level[float](**ALL)) == repr(Level[float](**{name: 0.0 for name in ALL}))


def test_a_level_read_from_json_keeps_it_as_zero_too():
    assert signs(Level[float].model_validate_json('{"amount": -0.0, "capacity": -0.0}')) == {1.0}


def test_a_refusal_tells_it_as_zero():
    with pytest.raises(ValidationError, match="a level of 0.0 present and minimum 0.0 has 0.0 available"):
        Level[float](amount=-0.0, available=1.0)


def test_a_figure_of_the_other_kind_is_refused_though_it_is_0():
    with pytest.raises(ValidationError, match="what is present is 0: its figures are all reals"):
        Level[float](amount=0)
    with pytest.raises(ValidationError, match=r"what is present is -0\.0: its figures are all whole numbers"):
        Level(amount=-0.0)  # pyright: ignore[reportArgumentType]


def test_a_number_below_0_stays_as_it_is():
    assert Level[float](amount=-5e-324, minimum=-1.0).amount == -5e-324
