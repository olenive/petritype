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
from collections.abc import Iterable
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


class QuantityHold(BaseModel):
    """What one firing, reserved, in flight or between tries, holds at one quantitative
    place: its ``take``, which is out; ``coming``, the room it reserved beyond that; its
    ``read``, the amount it reads until it ends, ``None`` for none; and ``before_set``,
    whether its take was made before the place's number was last set, so that the number
    no longer counts it. Made by ``QuantityHolds.of_firing``. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    take: Quantity
    coming: Quantity
    read: Optional[Quantity] = None
    before_set: bool = False


class QuantityHolds:
    """Functions of what firings hold at one place. They are kept per firing and added up
    afresh, never kept as a running total, which in real numbers would not return to
    where it was. Whoever asks gives them in the order they are added in: that of the
    firings' ids, at a port those of the port's own net first and then those of the net
    around."""

    @staticmethod
    def of_firing(
        kind: QuantityKind, take: Optional[Quantity] = None, put: Optional[Quantity] = None,
        read: Optional[Quantity] = None,
    ) -> QuantityHold:
        """What a firing holds from its first moment: its ``take`` is out, room is reserved
        for its ``put`` and its ``read`` holds, each ``None`` where it has none. An amount
        left to the transition function is put as the most it may be."""
        zero = QuantityKinds.zero(kind)
        return QuantityHold(
            take=zero if take is None else take, coming=QuantityHolds.reserved(kind, take, put), read=read,
        )

    @staticmethod
    def reserved(kind: QuantityKind, take: Optional[Quantity], put: Optional[Quantity]) -> Quantity:
        """The room a firing reserves in a place: its put less its take there, never below 0,
        so that the larger of the two is held, not the sum."""
        zero = QuantityKinds.zero(kind)
        return max((zero if put is None else put) - (zero if take is None else take), zero)

    @staticmethod
    def total(kind: QuantityKind, amounts: Iterable[Quantity]) -> Quantity:
        """``amounts`` added up: from 0, in the order given, by plain addition one after
        another. Never ``sum``, which compensates for rounding, so that a second library
        agrees to the bit. A real total past the range is an infinity, which a difference
        then takes to the end of the range (``QuantityKinds.step``)."""
        total = QuantityKinds.zero(kind)
        for amount in amounts:
            total = total + amount
        return total

    @staticmethod
    def as_a_set_leaves(holds: Iterable[QuantityHold]) -> tuple[QuantityHold, ...]:
        """``holds`` once the place's number is set: what the firings had taken stays out
        beside the number set, no longer in it."""
        return tuple(hold.model_copy(update={"before_set": True}) for hold in holds)


class QuantityStanding(BaseModel):
    """What stands at a quantitative place, as its limits judge it: its ``limits``;
    ``amount``, what is present; ``out``, what firings took; ``coming``, the room they
    reserved beyond that, counted also where no capacity is declared, since the range
    then bounds the place; and ``reading``, the most that is being read, ``None`` where
    nothing is. ``out`` and ``coming`` may be past the range. ``QuantityLevels.level``
    gives the figures to hand on. Made by ``QuantityLevels.standing``. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    limits: QuantityLimits
    amount: Quantity
    out: Quantity
    coming: Quantity
    reading: Optional[Quantity] = None


class QuantityLevel(BaseModel):
    """The figures of a quantitative place's level, each a number of its kind:
    ``amount``, what is present; ``out``, what firings reserved, in flight or between
    tries took; ``coming``, the room coming, 0 at a place without a capacity; its
    ``minimum``; its ``capacity``; ``available``, ``amount`` less the larger of the
    minimum and the most that is being read there; ``room``, the capacity less
    ``amount``, ``out`` and ``coming``; and ``reading``, the most that is being read,
    ``None`` where nothing is. ``capacity`` and ``room`` are ``None`` where no capacity
    is declared. ``amount``, ``minimum`` and ``capacity`` may be below 0; no other may.
    A figure that would pass the range is handed as its end. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    amount: Quantity
    out: Quantity
    coming: Quantity
    minimum: Quantity
    capacity: Optional[Quantity]
    available: Quantity
    room: Optional[Quantity]
    reading: Optional[Quantity]


class QuantityLevels:
    """Functions of the level of a quantitative place."""

    @staticmethod
    def standing(limits: QuantityLimits, number: Quantity, holds: Iterable[QuantityHold] = ()) -> QuantityStanding:
        """What stands at a place that keeps ``number`` while firings hold ``holds``. What is
        present is the number less what is out, one subtraction of the total; what was taken
        before a set is out and no longer in the number. An earlier firing of an enabling
        degree is one of ``holds``: its takes out, its room coming and its reads held. Read
        from outside, the level counts no transition's own arcs."""
        kind, holds = limits.kind, tuple(holds)
        total = QuantityHolds.total
        reads = [hold.read for hold in holds if hold.read is not None]
        return QuantityStanding(
            limits=limits,
            amount=QuantityKinds.step(kind, number - total(kind, (h.take for h in holds if not h.before_set))),
            out=total(kind, (hold.take for hold in holds)),
            coming=total(kind, (hold.coming for hold in holds)),
            reading=max(reads, default=None),
        )

    @staticmethod
    def as_own_arcs_leave(
        standing: QuantityStanding, take: Optional[Quantity] = None, put: Optional[Quantity] = None,
        read: Optional[Quantity] = None,
    ) -> QuantityStanding:
        """``standing`` as a transition's own fixed amounts there leave it: its fixed
        ``take`` gone from what is present and its room given back; its fixed ``put``, or the
        most it leaves to the transition function, counted in what is coming, less that take;
        and its fixed ``read`` counted among the reads. Its take is subtracted from what is
        present, and its room added last to what is coming. A named amount is no part of
        this."""
        kind = standing.limits.kind
        zero = QuantityKinds.zero(kind)
        reads = [amount for amount in (standing.reading, read) if amount is not None]
        return QuantityStanding(
            limits=standing.limits,
            amount=QuantityKinds.step(kind, standing.amount - (zero if take is None else take)),
            out=standing.out,
            coming=standing.coming + QuantityHolds.reserved(kind, take, put),
            reading=max(reads, default=None),
        )

    @staticmethod
    def above(standing: QuantityStanding, floor: Quantity) -> Quantity:
        """What is present above ``floor``, 0 where that is below 0."""
        kind = standing.limits.kind
        return max(QuantityKinds.within(kind, standing.amount - floor), QuantityKinds.zero(kind))

    @staticmethod
    def available(standing: QuantityStanding) -> Quantity:
        """What is present less the larger of the minimum and the most that is being read, 0
        where that is below 0: the most that may be taken. Where nothing is being read the
        minimum alone counts, also one below 0."""
        minimum, reading = standing.limits.minimum, standing.reading
        return QuantityLevels.above(standing, minimum if reading is None else max(minimum, reading))

    @staticmethod
    def room(standing: QuantityStanding) -> Quantity:
        """The capacity less what is present, less what is out, less what is coming, in that
        order, 0 where that is below 0: the most that may be put. Where no capacity is
        declared the upper end of the range bounds the place as a capacity does."""
        kind = standing.limits.kind
        room = QuantityKinds.step(kind, QuantityLevels.top(standing.limits) - standing.amount)
        room = QuantityKinds.step(kind, room - standing.out)
        room = QuantityKinds.step(kind, room - standing.coming)
        return max(QuantityKinds.within(kind, room), QuantityKinds.zero(kind))

    @staticmethod
    def top(limits: QuantityLimits) -> Quantity:
        """The most a place may hold: its capacity, or the upper end of the range where it
        declares none."""
        return QuantityKinds.highest(limits.kind) if limits.capacity is None else limits.capacity

    @staticmethod
    def level(standing: QuantityStanding) -> QuantityLevel:
        """The figures of ``standing`` as they are handed on."""
        limits = standing.limits
        kind, declared = limits.kind, limits.capacity is not None
        return QuantityLevel(
            amount=QuantityKinds.within(kind, standing.amount),
            out=QuantityKinds.within(kind, standing.out),
            coming=QuantityKinds.within(kind, standing.coming) if declared else QuantityKinds.zero(kind),
            minimum=limits.minimum,
            capacity=limits.capacity,
            available=QuantityLevels.available(standing),
            room=QuantityLevels.room(standing) if declared else None,
            reading=standing.reading,
        )
