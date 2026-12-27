"""A level made by hand whose figures contradict one another is refused with every reason, as
a quantitative place's declaration is, in the order they are checked in. A figure refused
for itself judges no other, so no reason only follows from one already told (``Level``)."""

import math
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from petritype import Level, QuantitativePlace

TOP = 2**63 - 1
FINITE = "a real number is finite"
BELOW = "only what is present, the minimum and the capacity may be below 0"
ONE_KIND = "its figures are of one kind, all whole numbers, each an int, or all reals, each a float"
AS_REALS = (
    "a Level[int], as a plain Level is, says that what is present is 3.0: its figures are all whole numbers, each an "
    "int; a level in reals is a Level[float]"
)
AS_WHOLE = (
    "a Level[float] says that what is present is 3: its figures are all reals, each a float; a level in whole numbers "
    "is a Level[int]"
)


def told(made: Any, figures: dict[str, Any]) -> list[str]:
    """Every reason ``made`` refuses ``figures`` for, in one error of the level as a whole."""
    with pytest.raises(ValidationError) as refused:
        made(**figures)
    [error] = refused.value.errors()
    assert (error["type"], error["loc"]) == ("value_error", ())
    return error["msg"].removeprefix("Value error, ").split("; also, ")


def told_beside(made: Any, figures: dict[str, Any]) -> tuple[list[tuple[str, Any]], list[str]]:
    """The type and place of each error pydantic finds, and the reasons told after them."""
    with pytest.raises(ValidationError) as refused:
        made(**figures)
    *of_pydantic, last = refused.value.errors()
    assert (last["type"], last["loc"]) == ("value_error", ())
    return [(e["type"], e["loc"][0]) for e in of_pydantic], last["msg"].removeprefix("Value error, ").split("; also, ")


def test_a_level_is_refused_as_a_place_is_with_every_reason_in_one_sentence():
    with pytest.raises(ValidationError) as of_a_place:
        QuantitativePlace("Shelf", "whole", 6, minimum=7, capacity=5)
    with pytest.raises(ValidationError) as of_a_level:
        Level(amount=6, minimum=7, capacity=5)
    for refused in (of_a_place, of_a_level):
        [error] = refused.value.errors()
        assert error["type"] == "value_error" and error["msg"].count("; also, ") == 1
    assert told(Level, {"amount": 6, "minimum": 7, "capacity": 5}) == [
        "a level of capacity 5 and minimum 7: no minimum is above the capacity",
        "a level of 6 present is over its capacity of 5",
    ]


def test_every_reason_is_told_in_the_order_of_the_checks():
    assert told(Level[float], {
        "room": 9.0, "available": 4.0, "absolute_tolerance": 1.0, "capacity": 5.0, "minimum": 4.0, "coming": -1.0, "amount": 6.0,
    }) == [
        f"a level says that what is coming is -1.0: {BELOW}",
        "a level of 6.0 present is over its capacity of 5.0",
        "a level says that the absolute tolerance 1.0 and the relative tolerance 1e-09 allow a difference of 1.000000005 at "
        "the capacity 5.0 and the minimum 4.0, which is not less than half of what lies between them, so that one number "
        "could be the same amount as both: count from another origin",
        "a level of 6.0 present and minimum 4.0 has 2.0 available, what is present above its minimum, not 4.0",
    ]
    assert told(Level, {"amount": 3, "coming": 1, "minimum": 1, "available": 3, "room": 1}) == [
        "a level without a capacity has 1 coming: room is reserved under a capacity alone",
        "a level of 3 present and minimum 1 has 2 available, what is present above its minimum, not 3",
        "a level without a capacity has a room of 1: room is under a capacity alone",
    ]


def test_every_figure_refused_for_itself_is_told_in_the_order_of_the_figures():
    assert told(Level[float], {
        "relative_tolerance": 1e-10, "absolute_tolerance": -0.5, "reading": math.inf, "room": 1, "available": -2.0, "minimum": math.nan, "out": -1.0,
        "amount": 1.5,
    }) == [
        f"a level says that what is out is -1.0: {BELOW}",
        f"a level says that the minimum is nan: {FINITE}",
        f"a level says that what is available is -2.0: {BELOW}",
        f"a level of 1.5 present says that the room is 1: {ONE_KIND}",
        f"a level says that what is being read is inf: {FINITE}",
        f"a level says that the absolute tolerance is -0.5: {BELOW}",
        "a level says that the relative tolerance is 1e-10: it is no less than 1e-09",
    ]


@pytest.mark.parametrize("figures, first, others", [
    # The amount judges neither the capacity nor what is available nor the room.
    ({"amount": math.nan, "capacity": 5.0, "available": 1.0, "room": 1.0},
     f"a level says that what is present is nan: {FINITE}", []),
    # What is out judges no sum and no room; the amount still judges the capacity.
    ({"amount": 6, "out": -1, "capacity": 5, "room": 1}, f"a level says that what is out is -1: {BELOW}",
     ["a level of 6 present is over its capacity of 5"]),
    ({"amount": 4, "out": TOP + 1, "capacity": 5},
     f"a level says that what is out is {TOP + 1}, past the range of a whole number, 64 bits signed", []),
    ({"amount": 1, "coming": -1, "room": 1}, f"a level says that what is coming is -1: {BELOW}",
     ["a level without a capacity has a room of 1: room is under a capacity alone"]),
    ({"amount": 1, "coming": -1, "capacity": 5, "room": 1}, f"a level says that what is coming is -1: {BELOW}", []),
    # The minimum judges no capacity, tolerance nor what is available.
    ({"amount": 1.0, "minimum": math.inf, "capacity": 5.0, "absolute_tolerance": 4.0, "available": 9.0},
     f"a level says that the minimum is inf: {FINITE}", []),
    # A capacity refused is a capacity: nothing is said of a level without one.
    ({"amount": 1.0, "coming": 1.0, "capacity": math.nan, "room": 1.0, "absolute_tolerance": 4.0},
     f"a level says that the capacity is nan: {FINITE}", []),
    ({"amount": 1.0, "reading": -1.0, "available": 9.0}, f"a level says that what is being read is -1.0: {BELOW}", []),
    # What is available and the room, refused, are not compared with what they would be.
    ({"amount": 1, "available": -1}, f"a level says that what is available is -1: {BELOW}", []),
    ({"amount": 1, "capacity": 5, "room": -1}, f"a level says that the room is -1: {BELOW}", []),
    ({"amount": 1, "room": -1}, f"a level says that the room is -1: {BELOW}", []),
])
def test_a_figure_refused_for_itself_judges_no_other(figures, first, others):
    made = Level[float] if isinstance(figures["amount"], float) else Level
    assert told(made, figures) == [first, *others]


@pytest.mark.parametrize("figures, words", [
    # More present than the capacity: present and out are then more too.
    ({"amount": 6, "out": 1, "capacity": 5}, "a level of 6 present is over its capacity of 5"),
    # A minimum above the capacity leaves nothing between them for a tolerance to be half of.
    ({"amount": 1.0, "minimum": 7.0, "capacity": 5.0, "absolute_tolerance": 0.5},
     "a level of capacity 5.0 and minimum 7.0: no minimum is above the capacity"),
])
def test_a_reason_that_follows_from_one_told_is_not_told(figures, words):
    made = Level[float] if isinstance(figures["amount"], float) else Level
    assert told(made, figures) == [words]


def test_a_relative_tolerance_no_place_may_declare_is_told_whatever_the_limits():
    assert told(Level[float], {"amount": 1.0, "minimum": 7.0, "capacity": 5.0, "relative_tolerance": 0.0})[1:] == [
        "a level says that the relative tolerance is 0.0: it is no less than 1e-09",
    ]


def test_a_figure_that_only_disagrees_with_another_still_judges_the_rest():
    """6 present is a number a level may have, though this one's capacity is 5: the room is
    judged by both."""
    assert told(Level, {"amount": 6, "capacity": 5, "room": 1}) == [
        "a level of 6 present is over its capacity of 5",
        "a level has a room of 0, its capacity less what is present, out and coming, not 1",
    ]


class TestFiguresOfTheOtherKind:
    def test_a_level_whose_figures_are_all_of_the_other_kind_is_refused_for_its_kind_alone(self):
        figures = {"amount": 3.0, "out": -1.0, "minimum": 7.0, "capacity": 2.0, "absolute_tolerance": 0.5}
        assert told(Level, figures) == [AS_REALS]
        assert told(Level[float], {"amount": 3, "out": -1, "minimum": 7, "capacity": 2}) == [AS_WHOLE]

    def test_figures_of_the_right_kind_beside_it_are_judged_without_it(self):
        assert told(Level[float], {"amount": 3, "out": -1.0, "minimum": 7.0, "capacity": 2.0, "available": 1.0}) == [
            AS_WHOLE, f"a level says that what is out is -1.0: {BELOW}",
            "a level of capacity 2.0 and minimum 7.0: no minimum is above the capacity",
        ]

    def test_each_figure_of_another_kind_than_what_is_present_is_told(self):
        assert told(Level, {"amount": 6, "out": 1.0, "minimum": 9.0, "capacity": 5, "available": 0}) == [
            f"a level of 6 present says that what is out is 1.0: {ONE_KIND}",
            f"a level of 6 present says that the minimum is 9.0: {ONE_KIND}",
            "a level of 6 present is over its capacity of 5",
        ]

    def test_no_reason_names_an_amount_that_is_refused(self):
        assert told(Level[float], {"amount": math.nan, "capacity": 5}) == [
            f"a level says that what is present is nan: {FINITE}", f"a level says that the capacity is 5: {ONE_KIND}",
        ]

    @pytest.mark.parametrize("tolerance", [1, 0.5, -1])
    def test_a_tolerance_in_whole_numbers_is_told_once_and_before_the_figures(self, tolerance):
        assert told(Level, {"amount": 6, "out": -1, "capacity": 5, "absolute_tolerance": tolerance}) == [
            f"a level in whole numbers has an absolute tolerance of {tolerance}: only one in reals may have one",
            f"a level says that what is out is -1: {BELOW}", "a level of 6 present is over its capacity of 5",
        ]
        assert told(Level, {"amount": 6, "absolute_tolerance": tolerance, "relative_tolerance": tolerance}) == [
            f"a level in whole numbers has {which} tolerance of {tolerance}: only one in reals may have one"
            for which in ("an absolute", "a relative")
        ]

    def test_a_number_too_long_to_write_out_hides_no_other_reason(self):
        assert told(Level[float], {"amount": 1.0, "out": 10**5000, "coming": -1.0}) == [
            f"a level of 1.0 present says that what is out is an int of 16610 bits: {ONE_KIND}",
            f"a level says that what is coming is -1.0: {BELOW}",
        ]


class TestWhatPydanticRefuses:
    def test_a_figure_that_is_no_number_is_told_with_the_contradictions_of_the_others(self):
        found, reasons = told_beside(Level, {"amount": 6, "out": "1", "capacity": 5, "room": 1})
        assert {name for _, name in found} == {"out"}
        assert reasons == ["a level of 6 present is over its capacity of 5"]

    def test_what_is_present_left_out_is_told_with_them_too(self):
        found, reasons = told_beside(Level, {"minimum": 7, "capacity": 5, "available": 1})
        assert found == [("missing", "amount")]
        assert reasons == ["a level of capacity 5 and minimum 7: no minimum is above the capacity"]

    def test_none_for_a_figure_every_level_has_is_no_figure_left_out(self):
        found, reasons = told_beside(Level, {"amount": 6, "out": None, "capacity": 5})
        assert {name for _, name in found} == {"out"}
        assert reasons == ["a level of 6 present is over its capacity of 5"]

    @pytest.mark.parametrize("figures, name", [
        ({"amount": 6, "out": True, "capacity": 6}, "out"), ({"amount": True, "capacity": 0}, "amount"),
        ({"amount": 6, "available": None}, "available"),
    ])
    def test_it_is_told_alone_where_the_others_agree(self, figures, name):
        """``True`` is no 1, and none available is no number to compare."""
        with pytest.raises(ValidationError) as refused:
            Level(**figures)
        assert {error["loc"][0] for error in refused.value.errors() if error["loc"]} == {name}
        assert all(error["loc"] for error in refused.value.errors()), "no contradiction is told"

    def test_a_figure_of_the_other_kind_is_told_where_what_is_present_is_left_out(self):
        assert told_beside(Level, {"capacity": 2.0}) == (
            [("missing", "amount")], [f"a level says that the capacity is 2.0: {ONE_KIND}"],
        )

    def test_a_model_that_holds_a_level_tells_where_it_is(self):
        class Shelves(BaseModel):
            top: Level

        with pytest.raises(ValidationError) as refused:
            Shelves.model_validate({"top": {"amount": 6, "out": "1", "capacity": 5}})
        *of_pydantic, last = refused.value.errors()
        assert {error["loc"][:2] for error in of_pydantic} == {("top", "out")}
        assert (last["type"], last["loc"]) == ("value_error", ("top",))

    def test_beside_a_name_no_level_has_a_figure_left_out_is_not_known(self):
        """The name may be that of the figure left out, mistyped."""
        with pytest.raises(ValidationError) as refused:
            Level(**{"amount": 1, "coming": 1, "room": 3, "capcity": 5})
        assert [(error["type"], error["loc"]) for error in refused.value.errors()] == [("extra_forbidden", ("capcity",))]
        found, reasons = told_beside(Level, {"amount": 6, "coming": 1, "capacity": 5, "raeding": 1, "available": 1})
        assert found == [("extra_forbidden", "raeding")]
        assert reasons == ["a level of 6 present is over its capacity of 5"]

    def test_the_errors_are_told_as_they_were(self):
        figures = {"amount": 1.0, "out": "1", "coming": True}
        with pytest.raises(ValidationError) as alone:
            Level[float](**figures)
        with pytest.raises(ValidationError) as beside:
            Level[float](**figures, reading=-1.0)
        assert beside.value.errors()[:-1] == alone.value.errors()
        assert beside.value.title == alone.value.title == "Level[float]"


def test_a_level_that_was_not_checked_as_it_was_made_tells_every_reason_too():
    unchecked = Level.model_construct(
        amount=6, out=-1, coming=0, minimum=0, capacity=5, available=6, room=None, reading=None, absolute_tolerance=None,
        relative_tolerance=None,
    )
    with pytest.raises(ValidationError) as refused:
        Level.model_validate(unchecked)
    [error] = refused.value.errors()
    assert error["msg"].removeprefix("Value error, ").split("; also, ") == [
        f"a level says that what is out is -1: {BELOW}", "a level of 6 present is over its capacity of 5",
    ]


def test_a_level_read_from_json_tells_every_reason():
    with pytest.raises(ValidationError) as refused:
        Level.model_validate_json('{"amount": 6, "out": -1, "capacity": 5}')
    [error] = refused.value.errors()
    assert error["msg"].count("; also, ") == 1
