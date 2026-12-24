"""The numbers a quantitative place may hold, by its kind, and the limits it may declare.

A whole number is an ``int`` within 64 bits, never a ``bool``. A real is a finite
``float``, and an ``int`` serves where a float holds it exactly. A place's minimum is no
more than its capacity, and its initial number is within the capacity and may be below
the minimum. What is refused is told in words (``QuantityKinds``, ``QuantityPlaces``)."""

import math
from enum import IntEnum
from typing import Any

import pytest
from pydantic import ValidationError

from petritype.core.quantities import QuantityKinds, QuantityLimits, QuantityPlaces


class Size(IntEnum):
    SMALL = 3


class Metres(float):
    pass


@pytest.mark.parametrize("value", [0, 5, -7, 2**63 - 1, -(2**63), Size.SMALL])
def test_an_int_within_64_bits_is_a_whole_number(value):
    assert QuantityKinds.contradiction("whole", value) is None


@pytest.mark.parametrize("value", [0.0, -0.0, 0.1, -1e308, 5e-324, 3, -(2**53), 2**53 + 2, 2**70, Metres(1.5)])
def test_a_finite_float_or_an_int_that_a_float_holds_is_a_real(value):
    assert QuantityKinds.contradiction("real", value) is None


@pytest.mark.parametrize("kind, value, words", [
    ("whole", 2.0, "the amount is 2.0, a float, not a whole number, which is an int"),
    ("whole", True, "the amount is a bool, not a whole number"),
    ("whole", "5", "the amount is a str, not a whole number"),
    ("whole", None, "the amount is a NoneType, not a whole number"),
    ("whole", 2**63, "the amount is 9223372036854775808, past the range of a whole number, 64 bits signed"),
    ("whole", -(2**63) - 1, "the amount is -9223372036854775809, past the range of a whole number, 64 bits signed"),
    pytest.param("whole", 10**5000, "the amount is an int of 16610 bits, past the range of a whole number, 64 bits "
                                    "signed", id="whole-very-long"),
    ("whole", math.nan, "the amount is nan, a float, not a whole number, which is an int"),
    ("real", True, "the amount is a bool, not a real number"),
    ("real", "0.5", "the amount is a str, not a real number"),
    ("real", math.inf, "the amount is inf: a real number is finite"),
    ("real", -math.inf, "the amount is -inf: a real number is finite"),
    ("real", math.nan, "the amount is nan: a real number is finite"),
    ("real", 2**53 + 1, "the amount is 9007199254740993, an int that no float holds exactly: an int serves for a real "
                        "number only where one does"),
    pytest.param("real", 10**5000, "the amount is an int of 16610 bits, an int that no float holds exactly: an int "
                                   "serves for a real number only where one does", id="real-very-long"),
])
def test_any_other_value_is_refused_in_words(kind, value, words):
    assert QuantityKinds.contradiction(kind, value) == words


def test_the_refusal_calls_the_number_what_it_is_told():
    assert QuantityKinds.contradiction("whole", 2.0, "the capacity") == (
        "the capacity is 2.0, a float, not a whole number, which is an int"
    )


@pytest.mark.parametrize("kind, value, kept", [
    ("whole", 5, 5), ("whole", Size.SMALL, 3), ("real", 3, 3.0), ("real", 0, 0.0), ("real", -0.0, 0.0),
    ("real", Metres(1.5), 1.5), ("real", 0.1, 0.1),
])
def test_a_number_is_kept_as_its_kinds_own_type_and_minus_zero_as_zero(kind, value, kept):
    settled = QuantityKinds.settled(kind, value)
    assert settled == kept
    assert type(settled) is (int if kind == "whole" else float)
    assert math.copysign(1.0, settled) == math.copysign(1.0, kept)


@pytest.mark.parametrize("kind, number, text", [
    ("real", 0.1 + 0.2, "0.30000000000000004"), ("real", 1.0, "1.0"), ("real", 1e16, "1e+16"), ("real", 1e-05, "1e-05"),
    ("real", 0.0001, "0.0001"), ("real", 123456789012345.0, "123456789012345.0"), ("real", -0.0, "0.0"),
    ("real", 3, "3.0"), ("real", 5e-324, "5e-324"), ("whole", 100, "100"), ("whole", -(2**63), "-9223372036854775808"),
])
def test_a_number_is_written_as_repr_writes_it(kind, number, text):
    assert QuantityKinds.text(kind, number) == text


@pytest.mark.parametrize("kind, minimum, capacity", [
    ("whole", 0, None), ("whole", 0, 0), ("whole", -30, -18), ("whole", 5, 5), ("whole", 5, None),
    ("real", 0.1, 0.9), ("real", 1, 2), ("real", -1.5, None),
])
def test_limits_a_place_may_have(kind, minimum, capacity):
    assert QuantityPlaces.limits_contradiction(kind, minimum, capacity) is None
    limits = QuantityLimits(kind=kind, minimum=minimum, capacity=capacity)
    assert (limits.minimum, limits.capacity) == (minimum, capacity)
    kept = int if kind == "whole" else float
    assert type(limits.minimum) is kept and type(limits.capacity) in (kept, type(None))


@pytest.mark.parametrize("kind, declared, words", [
    ("whole", {"capacity": -18}, "the minimum 0 is above the capacity -18"),
    ("whole", {"minimum": 5, "capacity": 3}, "the minimum 5 is above the capacity 3"),
    ("real", {"minimum": 0.30000000000000004, "capacity": 0.3},
     "the minimum 0.30000000000000004 is above the capacity 0.3"),
    ("whole", {"minimum": 2.0}, "the minimum is 2.0, a float, not a whole number, which is an int"),
    ("whole", {"minimum": None}, "the minimum is a NoneType, not a whole number"),
    ("whole", {"capacity": 2**63}, "the capacity is 9223372036854775808, past the range of a whole number, 64 bits "
                                   "signed"),
    ("real", {"capacity": math.inf}, "the capacity is inf: a real number is finite"),
    ("real", {"capacity": True}, "the capacity is a bool, not a real number"),
    ("number", {}, "the kind of a quantitative place is \"whole\" or \"real\", not 'number'"),
])
def test_limits_no_place_may_have_are_refused_in_words(kind: Any, declared, words):
    assert QuantityPlaces.limits_contradiction(kind, **declared) == words
    with pytest.raises(ValidationError):
        QuantityLimits(kind=kind, **declared)


def test_limits_are_a_frozen_value_with_a_minimum_of_0_and_no_capacity_unless_declared():
    limits = QuantityLimits(kind="real")
    assert (limits.minimum, limits.capacity, type(limits.minimum)) == (0.0, None, float)
    with pytest.raises(ValidationError):
        limits.minimum = 1.0  # type: ignore[misc]


@pytest.mark.parametrize("kind, minimum, capacity, amount, words", [
    ("whole", 5, None, 3, None),
    ("whole", 5, 10, 10, None),
    ("whole", -30, -18, -20, None),
    ("whole", -30, -18, 0, "the initial number 0 is above the capacity -18"),
    ("whole", 0, 10, 11, "the initial number 11 is above the capacity 10"),
    ("real", 0, 1, 1, None),
    ("real", 0, 0.3, 0.1 + 0.2, "the initial number 0.30000000000000004 is above the capacity 0.3"),
    ("whole", 0, None, 2.0, "the initial number is 2.0, a float, not a whole number, which is an int"),
    ("whole", 0, None, 2**63, "the initial number is 9223372036854775808, past the range of a whole number, 64 bits "
                              "signed"),
    ("real", 0, None, 2**53 + 1, "the initial number is 9007199254740993, an int that no float holds exactly: an int "
                                 "serves for a real number only where one does"),
])
def test_an_initial_number_is_within_the_capacity_and_may_be_below_the_minimum(kind, minimum, capacity, amount, words):
    limits = QuantityLimits(kind=kind, minimum=minimum, capacity=capacity)
    assert QuantityPlaces.amount_contradiction(limits, amount) == words
