"""A level made by hand, to try a designer's function without a net, states what is present
and whatever else its test is about. A figure left out is as at a place that declares
nothing, and what is available and the room are worked out from the others (``Level``)."""

import math
from typing import Any

import pytest
from pydantic import ValidationError

from petritype import Level

LARGEST = 1.7976931348623157e308
SYRUP = {
    "amount": 1.5, "out": 0.0, "coming": 0.0, "minimum": 0.5, "capacity": 2.0, "available": 1.0, "room": 0.5,
    "reading": None, "absolute_tolerance": 0.01, "relative_tolerance": 1e-9,
}
SHELF = {
    "amount": 3, "out": 1, "coming": 2, "minimum": 1, "capacity": 8, "available": 1, "room": 2, "reading": 2,
    "absolute_tolerance": None, "relative_tolerance": None,
}
NOTHING = {
    "out": 0, "coming": 0, "minimum": 0, "capacity": None, "reading": None, "absolute_tolerance": None,
    "relative_tolerance": None,
}


def level_of(figures: dict[str, Any]) -> Any:
    """The level with ``figures``, in reals where what is present is a float."""
    return (Level[float] if isinstance(figures["amount"], float) else Level)(**figures)


def refusal(figures: dict[str, Any]) -> str:
    with pytest.raises(ValidationError) as refused:
        level_of(figures)
    [error] = refused.value.errors()
    return error["msg"].removeprefix("Value error, ")


def assert_is(level: Any, figures: dict[str, Any]) -> None:
    """``level`` cannot be told from the one with every one of ``figures`` stated."""
    stated = level_of(figures)
    assert level == stated and hash(level) == hash(stated) and type(level) is type(stated)
    assert repr(level) == repr(stated)
    assert level.model_dump() == figures
    for unset in (False, True):
        assert level.model_dump_json(exclude_unset=unset) == stated.model_dump_json(exclude_unset=unset)
    assert {type(figure) for _, figure in level if figure is not None} == {type(figures["amount"])}


def test_a_syrup_tank_states_what_it_holds_and_declares():
    assert_is(Level[float](amount=1.5, minimum=0.5, capacity=2.0, absolute_tolerance=0.01), SYRUP)


def test_a_shelf_in_whole_numbers_states_what_firings_hold_there():
    assert_is(Level(amount=3, out=1, coming=2, minimum=1, capacity=8, reading=2), SHELF)


def test_what_is_present_is_enough():
    assert_is(Level(amount=3), {"amount": 3, **NOTHING, "available": 3, "room": None})
    assert_is(
        Level[float](amount=3.0),
        {"amount": 3.0, "out": 0.0, "coming": 0.0, "minimum": 0.0, "capacity": None, "available": 3.0, "room": None,
         "reading": None, "absolute_tolerance": 0.0, "relative_tolerance": 1e-9},
    )


def test_what_is_present_is_always_stated():
    made: Any = Level
    with pytest.raises(ValidationError) as refused:
        made(capacity=5)
    assert [(error["type"], error["loc"]) for error in refused.value.errors()] == [("missing", ("amount",))]


@pytest.mark.parametrize("name, rest", [
    ("out", {"out": 0, "room": 3}), ("coming", {"coming": 0, "room": 4}), ("minimum", {"minimum": 0}),
    ("capacity", {"capacity": None, "coming": 0, "room": None}), ("available", {}), ("room", {}),
    ("reading", {"reading": None, "available": 2}), ("absolute_tolerance", {}), ("relative_tolerance", {}),
])
@pytest.mark.parametrize("kind", [int, float])
def test_each_figure_may_be_left_out_alone(kind, name, rest):
    """``rest`` is what the shelf then is, the figure left out among it."""
    whole = {**SHELF, **rest}
    figures = {each: None if figure is None else kind(figure) for each, figure in whole.items()}
    if kind is float:
        figures.update(absolute_tolerance=0.0, relative_tolerance=1e-9)
    assert_is(level_of({each: figure for each, figure in figures.items() if each != name}), figures)


def test_none_stated_and_left_out_are_the_same():
    assert Level(amount=3, capacity=None, room=None, reading=None, absolute_tolerance=None) == Level(amount=3)
    assert Level[float](amount=3.0, absolute_tolerance=None, relative_tolerance=None) == Level[float](amount=3.0)
    assert Level(amount=3, capacity=5, room=None).room == 2


@pytest.mark.parametrize("figures, words", [
    ({"amount": 3, "minimum": 1, "available": 3},
     "a level of 3 present and minimum 1 has 2 available, what is present above its minimum, not 3"),
    ({"amount": 3, "capacity": 5, "room": 1},
     "a level has a room of 2, its capacity less what is present, out and coming, not 1"),
    ({"amount": 1.5, "capacity": 2.0, "room": 0.25},
     "a level has a room of 0.5, its capacity less what is present, out and coming, not 0.25"),
    ({"amount": 3, "room": 1}, "a level without a capacity has a room of 1: room is under a capacity alone"),
    ({"amount": 6, "capacity": 5}, "a level of 6 present is over its capacity of 5"),
    ({"amount": -10, "capacity": -5},
     "a level of capacity -5 and minimum 0: no minimum is above the capacity"),
])
def test_a_figure_that_is_stated_is_checked_against_those_left_out(figures, words):
    assert refusal(figures) == words


@pytest.mark.parametrize("figures, words", [
    ({"amount": math.nan, "capacity": 2.0}, "a level says that what is present is nan: a real number is finite"),
    ({"amount": 1.0, "minimum": math.inf}, "a level says that the minimum is inf: a real number is finite"),
    ({"amount": 1.0, "capacity": math.nan}, "a level says that the capacity is nan: a real number is finite"),
    ({"amount": 1.0, "reading": math.nan}, "a level says that what is being read is nan: a real number is finite"),
    ({"amount": 1.0, "capacity": 2.0, "coming": math.inf},
     "a level says that what is coming is inf: a real number is finite"),
    ({"amount": 1, "capacity": 2, "out": -1},
     "a level says that what is out is -1: only what is present, the minimum and the capacity may be below 0"),
    ({"amount": 1, "capacity": 2.0},
     "a level of 1 present says that the capacity is 2.0: its figures are of one kind, all whole numbers, each an "
     "int, or all reals, each a float"),
])
def test_a_refusal_is_of_the_figure_stated_and_never_of_one_worked_out_from_it(figures, words):
    assert refusal(figures) == words


@pytest.mark.parametrize("figures", [{"amount": "3"}, {"amount": True}, {"amount": 3, "minimum": "1"},
                                     {"amount": 3, "capacity": "5"}, {"amount": 3, "out": None}])
def test_a_figure_that_is_no_number_is_refused_alone(figures):
    with pytest.raises(ValidationError) as refused:
        level_of(figures)
    assert {error["loc"][0] for error in refused.value.errors()} == {list(figures)[-1]}


def test_a_figure_worked_out_past_the_range_is_its_end():
    assert Level(amount=2**63 - 1, minimum=-(2**63)).available == 2**63 - 1
    assert Level(amount=-(2**63), minimum=-(2**63), capacity=2**63 - 1).room == 2**63 - 1
    assert Level[float](amount=LARGEST, minimum=-LARGEST).available == LARGEST


def test_the_room_of_reals_is_worked_out_in_its_stated_order():
    assert Level[float](amount=0.1, out=0.2, coming=0.3, capacity=0.9).room == ((0.9 - 0.1) - 0.2) - 0.3
    assert ((0.9 - 0.1) - 0.2) - 0.3 not in (0.9 - (0.1 + 0.2 + 0.3), ((0.9 - 0.3) - 0.2) - 0.1)
    assert Level[float](amount=0.9 - 0.3, out=0.3, capacity=0.9).room == 0.0


def test_a_level_read_from_json_may_leave_figures_out_too():
    assert Level.model_validate_json('{"amount": 3, "capacity": 5}') == Level(amount=3, capacity=5)
    assert Level[float].model_validate_json('{"amount": 1.5, "capacity": 2.0}').room == 0.5
