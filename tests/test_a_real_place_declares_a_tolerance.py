"""A real quantitative place may declare a tolerance, one number in the place's own unit:
two amounts no more than it apart are the same amount there. What may be declared, and what
is refused, in whole messages (``QuantitativePlace``, ``QuantityLimits``)."""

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


def test_none_is_declared_unless_said():
    for kind in ("whole", "real"):
        assert QuantitativePlace("Syrup", kind).tolerance is None
        assert QuantitativePlace("Syrup", kind, tolerance=None).tolerance is None


@pytest.mark.parametrize("given, kept", [(1e-6, 1e-6), (1, 1.0), (5e-324, 5e-324)])
def test_a_real_place_keeps_its_tolerance_as_a_float(given, kept):
    place = QuantitativePlace("Syrup", "real", 0.7, tolerance=given)
    assert place.tolerance == place._limits.tolerance == kept
    assert type(place.tolerance) is type(place._limits.tolerance) is float


@pytest.mark.parametrize("kind, declared, words", [
    ("whole", {"tolerance": 1},
     "a tolerance is declared, and whole numbers are compared exactly: only a real place may declare one"),
    ("whole", {"tolerance": 0.5},
     "a tolerance is declared, and whole numbers are compared exactly: only a real place may declare one"),
    ("real", {"tolerance": 0}, "the tolerance is 0.0: it is above 0"),
    ("real", {"tolerance": -0.0}, "the tolerance is 0.0: it is above 0"),
    ("real", {"tolerance": -0.1}, "the tolerance is -0.1: it is above 0"),
    ("real", {"tolerance": math.inf}, "the tolerance is inf: a real number is finite"),
    ("real", {"tolerance": -math.inf}, "the tolerance is -inf: a real number is finite"),
    ("real", {"tolerance": math.nan}, "the tolerance is nan: a real number is finite"),
    ("real", {"tolerance": True}, "the tolerance is a bool, not a real number"),
    ("real", {"tolerance": "0.1"}, "the tolerance is a str, not a real number"),
    ("real", {"tolerance": Parameter("slack")},
     "the tolerance is the net parameter 'slack': a quantitative place declares a number of its own there"),
    ("real", {"tolerance": 1.0, "capacity": 2.0},
     "the tolerance 1.0 is not less than half the difference between the capacity 2.0 and the minimum 0.0, so that one "
     "number could be within it of both limits"),
    ("real", {"tolerance": 0.75, "capacity": 2, "minimum": 0.5},
     "the tolerance 0.75 is not less than half the difference between the capacity 2.0 and the minimum 0.5, so that "
     "one number could be within it of both limits"),
    ("real", {"tolerance": 1e-9, "capacity": 0.0},
     "the tolerance 1e-09 is not less than half the difference between the capacity 0.0 and the minimum 0.0, so that "
     "one number could be within it of both limits"),
])
def test_a_tolerance_that_cannot_hold_is_refused_naming_the_place(kind, declared, words):
    assert refusal("Syrup", kind, **declared) == f"quantitative place 'Syrup': {words}"
    if "capacity" not in declared:
        with pytest.raises(ValidationError) as refused:
            QuantityLimits(kind=kind, **declared)
        assert words in str(refused.value)


@pytest.mark.parametrize("minimum, capacity, half", [
    (0.0, 2.0, 1.0), (0.5, 2.0, 0.75), (-3.0, -1.0, 1.0), (0.0, 1e-323, 5e-324), (0.0, 1e300, 5e299),
])
def test_it_is_less_than_half_of_the_capacity_less_the_minimum_by_any_step(minimum, capacity, half):
    def fits(tolerance):
        return QuantityPlaces.limits_contradiction("real", minimum, capacity, tolerance) is None

    below = math.nextafter(half, 0)
    assert not below or fits(below)
    assert not fits(half) and not fits(math.nextafter(half, math.inf))


def test_twice_the_tolerance_or_the_limits_apart_may_be_past_the_range():
    """The two limits are further apart than a float holds, and so are two tolerances above
    half of the range, which is refused though it may be a little less than half of them."""
    largest = sys.float_info.max
    for tolerance, fits in ((largest, False), (math.nextafter(largest / 2, math.inf), False), (largest / 2, True)):
        assert (QuantityPlaces.limits_contradiction("real", -largest, largest, tolerance) is None) == fits


def test_it_is_told_beside_the_other_reasons():
    assert refusal("Syrup", "real", 3.0, capacity=math.inf, tolerance=0) == (
        "quantitative place 'Syrup': the capacity is inf: a real number is finite; also, the tolerance is 0.0: it is "
        "above 0"
    )
    assert refusal("Syrup", "real", 3.0, capacity=2.0, tolerance=1.0) == (
        "quantitative place 'Syrup': the tolerance 1.0 is not less than half the difference between the capacity 2.0 and "
        "the minimum 0.0, so that one number could be within it of both limits; also, the initial number 3.0 is above the capacity 2.0"
    )
    assert refusal("Syrup", "real", capacity=1.0, minimum=2.0, tolerance=0.5) == (
        "quantitative place 'Syrup': the minimum 2.0 is above the capacity 1.0"
    ), "limits that contradict each other are compared with no tolerance"


def test_the_declared_numbers_are_compared_exactly():
    """The tolerance is for what is measured as the net runs, not for what is written down."""
    assert refusal("Syrup", "real", 0.30000000000000004, capacity=0.3, tolerance=1e-6) == (
        "quantitative place 'Syrup': the initial number 0.30000000000000004 is above the capacity 0.3"
    )
    assert "is above the capacity" in refusal("Syrup", "real", minimum=0.30000000000000004, capacity=0.3)


def test_it_is_fixed_and_every_copy_has_it():
    place = QuantitativePlace("Syrup", "real", 0.7, tolerance=1e-6)
    for act in (lambda: setattr(place, "tolerance", 0.1), lambda: delattr(place, "tolerance")):
        with pytest.raises(AttributeError, match="quantitative place 'Syrup' is fixed once built"):
            act()
    for made in (
        place.model_copy(), place.model_copy(update={"name": "Vat"}), copy.copy(place), copy.deepcopy(place),
        pickle.loads(pickle.dumps(place)),
    ):
        assert made.tolerance == made._limits.tolerance == 1e-6
