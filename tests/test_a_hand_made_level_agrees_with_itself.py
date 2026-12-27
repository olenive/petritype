"""A level made by hand, to try a designer's function without a net: its figures are of one
kind, whole numbers or reals, and agree with one another as those of a place do, a token
place's or a quantitative place's (``Level``)."""

import math
from typing import Any

import pytest
from pydantic import ValidationError

from petritype import Level

TOP = 2**63 - 1
KEG = {
    "amount": 1.5, "out": 0.5, "coming": 0.25, "minimum": 0.5, "capacity": 4.0, "available": 1.0, "room": 1.75,
    "reading": None, "absolute_tolerance": 0.0, "relative_tolerance": 1e-9,
}
OVERDRAFT = {
    "amount": -20, "out": 3, "coming": 1, "minimum": -30, "capacity": -10, "available": 10, "room": 6, "reading": None,
    "absolute_tolerance": None, "relative_tolerance": None,
}


def level_of(figures) -> Any:
    """The level with ``figures``, in reals where what is present is a float."""
    return (Level[float] if isinstance(figures["amount"], float) else Level)(**figures)


def refusal(figures) -> str:
    with pytest.raises(ValidationError) as refused:
        level_of(figures)
    [error] = refused.value.errors()
    return error["msg"].removeprefix("Value error, ")


def test_a_level_in_reals_is_taken_and_keeps_floats():
    level = Level[float](**KEG)
    assert level.model_dump() == KEG
    assert {type(figure) for _, figure in level if figure is not None} == {float}


def test_what_is_present_the_minimum_and_the_capacity_may_be_below_0():
    assert Level(**OVERDRAFT).model_dump() == OVERDRAFT


def test_a_capacity_of_0_is_a_capacity():
    assert Level(amount=0, out=0, coming=0, minimum=0, capacity=0, available=0, room=0).room == 0


@pytest.mark.parametrize("name, words", [
    ("out", "what is out"), ("coming", "what is coming"), ("available", "what is available"), ("room", "the room"),
    ("reading", "what is being read"),
])
def test_no_other_figure_may_be_below_0(name, words):
    assert refusal({**KEG, name: -0.5}) == (
        f"a level says that {words} is -0.5: only what is present, the minimum and the capacity may be below 0"
    )


@pytest.mark.parametrize("figures, words", [
    ({**KEG, "out": 1}, "a level of 1.5 present says that what is out is 1"),
    ({**KEG, "reading": 1}, "a level of 1.5 present says that what is being read is 1"),
    ({**OVERDRAFT, "capacity": -10.0}, "a level of -20 present says that the capacity is -10.0"),
])
def test_figures_of_two_kinds_are_refused(figures, words):
    assert refusal(figures) == (
        f"{words}: its figures are of one kind, all whole numbers, each an int, or all reals, each a float"
    )


@pytest.mark.parametrize("figures, words", [
    ({**KEG, "amount": math.nan}, "a level says that what is present is nan: a real number is finite"),
    ({**KEG, "capacity": math.inf}, "a level says that the capacity is inf: a real number is finite"),
    ({**OVERDRAFT, "out": TOP + 1},
     f"a level says that what is out is {TOP + 1}, past the range of a whole number, 64 bits signed"),
])
def test_a_figure_past_the_range_of_its_kind_is_refused(figures, words):
    assert refusal(figures) == words


@pytest.mark.parametrize("figure", [True, "1.5"])
def test_a_figure_that_is_no_number_is_refused(figure):
    with pytest.raises(ValidationError):
        Level[float](**{**KEG, "amount": figure})


@pytest.mark.parametrize("figures, words", [
    ({**KEG, "minimum": 5.0},
     "a level of capacity 4.0 and minimum 5.0: no minimum is above the capacity; also, a level of 1.5 present and "
     "minimum 5.0 has 0.0 available, what is present above its minimum, not 1.0"),
    ({**KEG, "amount": 4.5},
     "a level of 4.5 present is over its capacity of 4.0; also, a level of 4.5 present and minimum 0.5 has 4.0 "
     "available, what is present above its minimum, not 1.0; also, a level has a room of 0.0, its capacity less what "
     "is present, out and coming, not 1.75"),
    ({**OVERDRAFT, "out": 11},
     "a level of -20 present and 11 out is over its capacity of -10: a place holds both within it; also, a level has a "
     "room of 0, its capacity less what is present, out and coming, not 6"),
    ({**KEG, "capacity": None, "room": None},
     "a level without a capacity has 0.25 coming: room is reserved under a capacity alone"),
    ({**KEG, "available": 1.5},
     "a level of 1.5 present and minimum 0.5 has 1.0 available, what is present above its minimum, not 1.5"),
    ({**KEG, "room": 1.5},
     "a level has a room of 1.75, its capacity less what is present, out and coming, not 1.5"),
    ({**KEG, "capacity": None, "coming": 0.0},
     "a level without a capacity has a room of 1.75: room is under a capacity alone"),
])
def test_figures_that_contradict_each_other_are_refused_naming_each(figures, words):
    assert refusal(figures) == words


def test_a_level_of_no_room_under_a_capacity_is_refused_though_none_can_be_made_by_hand():
    """Made by hand, a room of ``None`` is one left out; a level made otherwise is judged as
    it stands."""
    unchecked = Level[float].model_construct(**{**KEG, "room": None})
    with pytest.raises(ValidationError, match="has a room of 1.75, its capacity less what is present, out and coming, "
                                              "not none"):
        Level[float].model_validate(unchecked)


def test_what_is_read_leaves_less_available_where_it_is_above_the_minimum():
    assert Level[float](**{**KEG, "reading": 1.25, "available": 0.25}).reading == 1.25
    assert Level[float](**{**KEG, "reading": 0.25}).available == 1.0, "the minimum is the larger"
    assert Level[float](**{**KEG, "reading": 2.0, "available": 0.0}).available == 0.0
    assert refusal({**KEG, "reading": 1.25}) == (
        "a level of 1.5 present, minimum 0.5 and 1.25 being read has 0.25 available, what is present above its "
        "minimum and what is being read, not 1.0"
    )


def test_nothing_read_and_0_read_differ_at_a_minimum_below_0():
    balance = {"amount": 100, "out": 0, "coming": 0, "minimum": -500, "capacity": None, "room": None}
    assert Level(**balance, available=600).reading is None
    assert Level(**balance, available=100, reading=0).reading == 0
    assert "has 600 available" in refusal({**balance, "available": 100})
    assert "has 100 available" in refusal({**balance, "available": 600, "reading": 0})


def test_the_room_of_a_level_in_reals_is_reckoned_in_its_stated_order():
    figures = {"amount": 0.1, "out": 0.1, "coming": 0.1, "minimum": 0.0, "capacity": 0.5, "available": 0.1}
    assert Level[float](**figures, room=((0.5 - 0.1) - 0.1) - 0.1).room == 0.20000000000000004
    assert "has a room of 0.20000000000000004" in refusal({**figures, "room": 0.2})


def test_what_is_present_and_out_may_pass_the_capacity_in_reals_as_rounding_makes_it():
    """0.3 out of a full 0.9 leaves 0.6000000000000001, and both add up to a step past 0.9."""
    assert (0.9 - 0.3) + 0.3 > 0.9
    Level[float](amount=0.9 - 0.3, out=0.3, coming=0.0, minimum=0.0, capacity=0.9, available=0.9 - 0.3, room=0.0)


def test_a_count_handed_as_the_end_of_the_range_may_leave_less_room_than_it_shows():
    """What firings took of a place that may go far below 0 can pass the range, and is
    handed as its end, while the room is reckoned with all of it."""
    figures = {"amount": -(2**63), "out": TOP, "coming": 0, "minimum": -(2**63), "capacity": TOP, "available": 0}
    assert Level(**figures, room=5).room == 5
    figures["out"] = TOP - 1
    assert "has a room of" in refusal({**figures, "room": 5})
