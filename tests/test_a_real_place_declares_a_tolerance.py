"""What a real quantitative place may declare as its absolute and its relative tolerance, and
what is refused, in whole messages (``QuantitativePlace``, ``QuantityLimits``)."""

import copy
import math
import pickle
import sys

import pytest
from pydantic import ValidationError

from petritype import Parameter, QuantitativePlace
from petritype.core.quantities import QuantityLimits, QuantityPlaces


def refusal(*given, **declared) -> str:
    with pytest.raises(ValidationError) as refused:
        QuantitativePlace(*given, **declared)
    [error] = refused.value.errors()
    return error["msg"].removeprefix("Value error, ")


@pytest.mark.parametrize("given, kept", [(1e-6, 1e-6), (1, 1.0), (5e-324, 5e-324), (0, 0.0), (-0.0, 0.0)])
def test_a_real_place_keeps_its_absolute_tolerance_as_a_float(given, kept):
    place = QuantitativePlace("Syrup", "real", 0.7, absolute_tolerance=given)
    assert place.absolute_tolerance == place._limits.absolute_tolerance == kept
    assert type(place.absolute_tolerance) is type(place._limits.absolute_tolerance) is float
    assert str(place.absolute_tolerance) == str(kept), "minus zero is kept as zero"


BOTH = (
    "which is not less than half of what lies between them, so that one number could be the same amount as both: "
    "count from another origin"
)


@pytest.mark.parametrize("kind, declared, words", [
    ("whole", {"absolute_tolerance": 1},
     "an absolute tolerance is declared, and whole numbers are compared exactly: only a real place may declare one"),
    ("whole", {"relative_tolerance": 0.5},
     "a relative tolerance is declared, and whole numbers are compared exactly: only a real place may declare one"),
    ("real", {"absolute_tolerance": -0.1}, "the absolute tolerance is -0.1: it is 0 or more"),
    ("real", {"absolute_tolerance": -5e-324}, "the absolute tolerance is -5e-324: it is 0 or more"),
    ("real", {"absolute_tolerance": math.inf}, "the absolute tolerance is inf: a real number is finite"),
    ("real", {"absolute_tolerance": math.nan}, "the absolute tolerance is nan: a real number is finite"),
    ("real", {"absolute_tolerance": True}, "the absolute tolerance is a bool, not a real number"),
    ("real", {"absolute_tolerance": "0.1"}, "the absolute tolerance is a str, not a real number"),
    ("real", {"absolute_tolerance": Parameter("slack")},
     "the absolute tolerance is the net parameter 'slack': a quantitative place declares a number of its own there"),
    ("real", {"relative_tolerance": 0}, "the relative tolerance is 0.0: it is no less than 1e-09"),
    ("real", {"relative_tolerance": math.nextafter(1e-9, 0)},
     "the relative tolerance is 9.999999999999999e-10: it is no less than 1e-09"),
    ("real", {"relative_tolerance": 1}, "the relative tolerance is 1.0: it is a share, less than 1"),
    ("real", {"relative_tolerance": math.nan}, "the relative tolerance is nan: a real number is finite"),
    ("real", {"relative_tolerance": Parameter("slack")},
     "the relative tolerance is the net parameter 'slack': a quantitative place declares a number of its own there"),
    ("real", {"absolute_tolerance": 1.0, "capacity": 2.0},
     "the absolute tolerance 1.0 and the relative tolerance 1e-09 allow a difference of 1.000000002 at the capacity 2.0 and "
     f"the minimum 0.0, {BOTH}"),
    ("real", {"relative_tolerance": 0.5, "capacity": 2},
     f"the absolute tolerance 0.0 and the relative tolerance 0.5 allow a difference of 1.0 at the capacity 2.0 and the "
     f"minimum 0.0, {BOTH}"),
    # A narrow range far from 0, with neither declared.
    ("real", {"minimum": 1e9, "capacity": 1e9 + 2},
     f"the absolute tolerance 0.0 and the relative tolerance 1e-09 allow a difference of 1.0000000020000002 at the capacity "
     f"1000000002.0 and the minimum 1000000000.0, {BOTH}"),
])
def test_a_tolerance_that_cannot_hold_is_refused_naming_the_place(kind, declared, words):
    assert refusal("Syrup", kind, **declared) == f"quantitative place 'Syrup': {words}"
    if "capacity" not in declared:
        with pytest.raises(ValidationError) as refused:
            QuantityLimits(kind=kind, **declared)
        assert words in str(refused.value)


def contradiction(minimum, capacity, absolute=None, relative=None):
    return QuantityPlaces.limits_contradiction("real", minimum, capacity, absolute, relative)


@pytest.mark.parametrize("minimum, capacity", [(0.0, 2.0), (0.5, 2.0), (-3.0, -1.0), (0.0, 1e300), (0.0, 1e-300)])
def test_what_they_allow_at_the_limits_is_less_than_half_of_what_lies_between_by_any_step(minimum, capacity):
    """Exactly half is refused, and what is a step of a float less than that is taken."""
    half, largest = (capacity - minimum) / 2, max(abs(minimum), abs(capacity))
    absolute = half - 1e-9 * largest
    for _ in range(3):
        absolute = math.nextafter(absolute, math.inf)
    taken = 0
    for _ in range(8):
        allowed = absolute + 1e-9 * largest
        assert (contradiction(minimum, capacity, absolute) is None) == (allowed < half)
        taken += allowed < half
        absolute = math.nextafter(absolute, 0)
    assert 0 < taken < 8


def test_a_capacity_equal_to_the_minimum_leaves_nothing_between_and_any_tolerance_may_be_declared():
    for limit in (0.0, -2.0, 1e12):
        assert contradiction(limit, limit) is contradiction(limit, limit, 5.0, 0.5) is None
        place = QuantitativePlace("Syrup", "real", limit, capacity=limit, minimum=limit)
        assert place.amount == limit


def test_the_limits_apart_may_be_past_the_range():
    largest = sys.float_info.max
    for absolute, fits in ((largest, False), (largest / 2, False), (largest / 2 * (1 - 1e-8), True), (0.0, True)):
        assert (contradiction(-largest, largest, absolute) is None) == fits


def test_it_is_told_beside_the_other_reasons():
    assert refusal("Syrup", "real", 3.0, capacity=math.inf, absolute_tolerance=-1, relative_tolerance=0) == (
        "quantitative place 'Syrup': the capacity is inf: a real number is finite; also, the absolute tolerance is -1.0: it "
        "is 0 or more; also, the relative tolerance is 0.0: it is no less than 1e-09"
    )
    assert refusal("Syrup", "real", 3.0, capacity=2.0, absolute_tolerance=1.0) == (
        "quantitative place 'Syrup': the absolute tolerance 1.0 and the relative tolerance 1e-09 allow a difference of "
        f"1.000000002 at the capacity 2.0 and the minimum 0.0, {BOTH}; also, the initial number 3.0 is above the capacity 2.0"
    )
    assert refusal("Syrup", "real", capacity=1.0, minimum=2.0, absolute_tolerance=0.5) == (
        "quantitative place 'Syrup': the minimum 2.0 is above the capacity 1.0"
    ), "limits that contradict each other are compared with no tolerance"
    assert refusal("Till", "whole", absolute_tolerance=1, relative_tolerance=0.5).count("only a real place may declare one") == 2


def test_the_declared_numbers_are_compared_exactly():
    """The tolerance is for what is measured as the net runs, not for what is written down."""
    assert refusal("Syrup", "real", 0.30000000000000004, capacity=0.3, absolute_tolerance=1e-6) == (
        "quantitative place 'Syrup': the initial number 0.30000000000000004 is above the capacity 0.3"
    )
    assert "is above the capacity" in refusal("Syrup", "real", minimum=0.30000000000000004, capacity=0.3)


def test_they_are_fixed_and_every_copy_has_them():
    place = QuantitativePlace("Syrup", "real", 0.7, absolute_tolerance=1e-6, relative_tolerance=1e-5)
    for act in (
        lambda: setattr(place, "absolute_tolerance", 0.1), lambda: delattr(place, "absolute_tolerance"),
        lambda: setattr(place, "relative_tolerance", 0.1), lambda: delattr(place, "relative_tolerance"),
    ):
        with pytest.raises(AttributeError, match="quantitative place 'Syrup' is fixed once built"):
            act()
    for made in (
        place.model_copy(), place.model_copy(update={"name": "Vat"}), copy.copy(place), copy.deepcopy(place),
        pickle.loads(pickle.dumps(place)),
    ):
        assert made.absolute_tolerance == made._limits.absolute_tolerance == 1e-6
        assert made.relative_tolerance == made._limits.relative_tolerance == 1e-5
