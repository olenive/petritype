"""The arithmetic of a quantitative place, which holds one number in place of tokens.

Pure functions of numbers: no net, place or arc is read here, and nothing in the engine
calls them yet. A number is of its place's kind, ``"whole"`` or ``"real"``, and of the
type that kind keeps, as ``QuantityKinds.settled`` gives it.

A second library works out the same figures and agrees with these to the bit, so the
order of every sum and difference is part of what a function answers:

- a whole number is reckoned exactly, whatever its size on the way, and only a figure
  handed on is brought within the range;
- a real number is reckoned in 64-bit floats, one operation after another, in the order
  the function states. A difference, or a sum that ends at a place's number, that passes
  the range is taken as its end before the next operation.
"""

import sys
from typing import Any, Literal, Optional, Union, get_args

from pydantic import BaseModel, ConfigDict, ValidationInfo, field_validator, model_validator


QuantityKind = Literal["whole", "real"]
Quantity = Union[int, float]


class QuantityKinds:
    """Functions of the two kinds of number a quantitative place may hold. A whole number
    is a 64-bit signed integer, a real a finite 64-bit float."""

    @staticmethod
    def contradiction(kind: QuantityKind, value: Any, what: str = "the amount") -> Optional[str]:
        """Why ``value`` is no number of ``kind``, in words that call it ``what``, or
        ``None`` where it is one. A whole number is an ``int`` within 64 bits, never a
        ``bool``. A real is a finite ``float``; an ``int`` serves for a real where a float
        holds it exactly."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f"{what} is a {type(value).__name__}, not a {kind} number"
        if kind == "whole":
            if isinstance(value, float):
                return f"{what} is {float(value)!r}, a float, not a whole number, which is an int"
            if not QuantityKinds.lowest(kind) <= value <= QuantityKinds.highest(kind):
                return f"{what} is {QuantityKinds._shown(value)}, past the range of a whole number, 64 bits signed"
            return None
        if isinstance(value, float):
            finite = QuantityKinds.lowest(kind) <= value <= QuantityKinds.highest(kind)
            return None if finite else f"{what} is {float(value)!r}: a real number is finite"
        try:
            exact = float(value) == value
        except OverflowError:
            exact = False
        return None if exact else (
            f"{what} is {QuantityKinds._shown(value)}, an int that no float holds exactly: an int serves for a real "
            f"number only where one does"
        )

    @staticmethod
    def _shown(value: int) -> str:
        """An ``int`` as a message writes it: its digits, or its size where it is far past
        any range, since Python refuses to write out a very long one."""
        return str(int(value)) if value.bit_length() <= 128 else f"an int of {value.bit_length()} bits"

    @staticmethod
    def settled(kind: QuantityKind, value: Quantity) -> Quantity:
        """``value``, a number of ``kind`` by ``contradiction``, as a place keeps it: an
        ``int`` for a whole number and a ``float`` for a real, minus zero kept as zero."""
        return int(value) if kind == "whole" else float(value) + 0.0

    @staticmethod
    def zero(kind: QuantityKind) -> Quantity:
        """0 as a number of ``kind``."""
        return 0 if kind == "whole" else 0.0

    @staticmethod
    def lowest(kind: QuantityKind) -> Quantity:
        """The lower end of the range of ``kind``."""
        return -(2**63) if kind == "whole" else -sys.float_info.max

    @staticmethod
    def highest(kind: QuantityKind) -> Quantity:
        """The upper end of the range of ``kind``."""
        return 2**63 - 1 if kind == "whole" else sys.float_info.max

    @staticmethod
    def within(kind: QuantityKind, figure: Quantity) -> Quantity:
        """``figure``, or the end of the range where it would pass it."""
        return min(max(figure, QuantityKinds.lowest(kind)), QuantityKinds.highest(kind))

    @staticmethod
    def step(kind: QuantityKind, figure: Quantity) -> Quantity:
        """``figure``, the outcome of one operation, as the next is given it: a whole number
        as it is, and a real within the range, so that no later one meets an infinity
        less an infinity."""
        return figure if kind == "whole" else QuantityKinds.within(kind, figure)

    @staticmethod
    def text(kind: QuantityKind, number: Quantity) -> str:
        """``number`` in writing: a whole number's digits, and a real as Python's ``repr``
        writes it, the fewest digits that read back as the same float."""
        return repr(QuantityKinds.settled(kind, number))


class QuantityLimits(BaseModel):
    """What bounds the number of a quantitative place, as the place declares it: its
    ``kind``, its ``minimum``, 0 unless declared, and its ``capacity``, ``None`` where it
    declares none. The minimum may be below 0 and is no more than the capacity, which
    may then be 0 or below. Each number is settled as its kind keeps it. Limits that
    contradict one another are refused with pydantic's ``ValidationError``, a
    ``ValueError`` (``QuantityPlaces.limits_contradiction``)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, validate_default=True)

    kind: QuantityKind
    minimum: Quantity = 0
    capacity: Optional[Quantity] = None

    @field_validator("minimum", "capacity", mode="before")
    @classmethod
    def _settles_the_number(cls, value: Any, info: ValidationInfo) -> Any:
        kind = info.data.get("kind")
        if kind is None or (value is None and info.field_name == "capacity"):
            return value
        found = QuantityKinds.contradiction(kind, value, f"the {info.field_name}")
        if found is not None:
            raise ValueError(found)
        return QuantityKinds.settled(kind, value)

    @model_validator(mode="after")
    def _refuses_a_contradiction(self) -> "QuantityLimits":
        found = QuantityPlaces.limits_contradiction(self.kind, self.minimum, self.capacity)
        if found is not None:
            raise ValueError(found)
        return self


class QuantityPlaces:
    """Functions of what a quantitative place declares."""

    @staticmethod
    def limits_contradiction(kind: Any, minimum: Any = 0, capacity: Any = None) -> Optional[str]:
        """The first contradiction among a place's kind, minimum and capacity, in words, or
        ``None`` for limits a place may have: each is a number of the place's kind, and the
        minimum is no more than the capacity, where one is declared."""
        if kind not in get_args(QuantityKind):
            return f"the kind of a quantitative place is \"whole\" or \"real\", not {kind!r}"
        found = QuantityKinds.contradiction(kind, minimum, "the minimum")
        if found is None and capacity is not None:
            found = QuantityKinds.contradiction(kind, capacity, "the capacity")
            if found is None and minimum > capacity:
                found = (
                    f"the minimum {QuantityKinds.text(kind, minimum)} is above the capacity "
                    f"{QuantityKinds.text(kind, capacity)}"
                )
        return found

    @staticmethod
    def amount_contradiction(limits: QuantityLimits, amount: Any) -> Optional[str]:
        """Why ``amount`` is no initial number of a place of ``limits``, in words, or
        ``None`` where it is one: a number of the place's kind within its capacity. It may be
        below the minimum."""
        found = QuantityKinds.contradiction(limits.kind, amount, "the initial number")
        if found is None and limits.capacity is not None and amount > limits.capacity:
            found = (
                f"the initial number {QuantityKinds.text(limits.kind, amount)} is above the capacity "
                f"{QuantityKinds.text(limits.kind, limits.capacity)}"
            )
        return found
