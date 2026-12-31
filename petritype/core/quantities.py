"""The arithmetic of a quantitative place, which holds one number in place of tokens.

Pure functions of numbers: no net, place or arc is read here
(``petritype.core.net_components.QuantitativePlace`` is the place). A number is of its place's kind, ``"whole"`` or ``"real"``, and of the
type that kind keeps, as ``QuantityKinds.settled`` gives it.

A second library works out the same figures and agrees with these to the bit, so the
order of every sum and difference is part of what a function answers:

- a whole number is reckoned exactly, whatever its size on the way, and only a figure
  handed on is brought within the range;
- a real number is reckoned in 64-bit floats, one operation after another, in the order
  the function states. Where one passes the range in the reckoning of a figure of the level,
  or of a sum of what firings hold, the same operations are done on halves of the numbers and
  the outcome doubled, so that only the figure is cut to the range (``QuantityHalves``). In
  any other reckoning a difference, or a sum that ends at a place's number, that passes the
  range is taken as its end before the next operation.
"""

import functools
import math
import sys
from collections.abc import Collection, Iterable
from fractions import Fraction
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, Optional, Union, get_args

from pydantic import BaseModel, ConfigDict, InstanceOf, ValidationInfo, field_validator, model_validator

from petritype.core.filters import Parameter
from petritype.core.finite_numbers import FiniteNumbers

if TYPE_CHECKING:
    from petritype.core.binding_functions import Level


QuantityKind = Literal["whole", "real"]
Quantity = Union[int, float]

# The tolerances of a real place that declares none, the relative one also the least it may declare.
ABSOLUTE_TOLERANCE = 0.0
RELATIVE_TOLERANCE = 1e-9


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
    def passed(kind: QuantityKind, figure: Quantity) -> bool:
        """Whether ``figure``, the outcome of operations on numbers of ``kind``, has passed the
        range of a real number on the way, and so is an infinity. Never true of whole numbers,
        which are exact whatever their size."""
        return kind == "real" and math.isinf(figure)

    @staticmethod
    def doubled(half: Quantity) -> Quantity:
        """The real figure that ``half`` is the half of, within the range."""
        return QuantityKinds.within("real", half + half)

    @staticmethod
    def above(kind: QuantityKind, amount: Quantity, floor: Quantity) -> Quantity:
        """``amount`` less ``floor``, within the range, 0 where that is below 0."""
        return max(QuantityKinds.within(kind, amount - floor), QuantityKinds.zero(kind))

    @staticmethod
    def room(kind: QuantityKind, top: Quantity, amount: Quantity, out: Quantity, coming: Quantity) -> Quantity:
        """``top``, the most a place may hold, less what is present, less what is out, less
        what is coming, in that order, within the range, 0 where that is below 0. Each is a
        number of ``kind``, and where a step passes the range the steps are made on halves
        (``room_on_halves``)."""
        room = top - amount - out - coming
        if QuantityKinds.passed(kind, room):
            return QuantityKinds.room_on_halves(top, QuantityHalves(amount / 2, out / 2, coming / 2))
        return max(QuantityKinds.within(kind, room), QuantityKinds.zero(kind))

    @staticmethod
    def room_on_halves(top: Quantity, halves: "QuantityHalves") -> Quantity:
        """``room`` at a real place of whose figures ``halves`` are the halves."""
        room = QuantityKinds.step("real", top / 2 - halves.amount)
        room = QuantityKinds.step("real", room - halves.out)
        return max(QuantityKinds.doubled(room - halves.coming), 0.0)

    @staticmethod
    def text(kind: QuantityKind, number: Quantity) -> str:
        """``number`` in writing: a whole number's digits, and a real as Python's ``repr``
        writes it, the fewest digits that read back as the same float."""
        return repr(QuantityKinds.settled(kind, number))

    @staticmethod
    def whole_text(kind: QuantityKind, whole: Quantity) -> str:
        """``whole``, what every time of a batch firing moves, in writing: as ``text``, or, where it
        is past the range and so no number of ``kind``, that it is."""
        highest = QuantityKinds.highest(kind)
        if whole <= highest:
            return QuantityKinds.text(kind, whole)
        return f"past {QuantityKinds.text(kind, highest)}, the end of the range of a {kind} number,"


class QuantityHalves(NamedTuple):
    """Half of what is present at a real place, ``amount``, of what is ``out`` and of what is
    ``coming``, where a step of the reckoning of one of them has passed the range. A step on
    halves reaches twice as far, and gives half of what the step on the numbers would.
    ``amount`` is within the range; ``out`` and ``coming`` are an infinity where a sum of halves
    passes the range too."""

    amount: Quantity
    out: Quantity
    coming: Quantity


class WrittenAmounts:
    """Amounts as JSON holds them, in a save and on the wire alike (PROTOCOL.md §2): how one is
    written and how one is read, each in this one place."""

    @staticmethod
    def written(kind: QuantityKind, amount: Quantity) -> Quantity:
        """``amount``, a number of ``kind``, as JSON is given it: a whole number as an ``int``, and
        a real as a ``float``, which JSON writes in the fewest digits that read back as the same
        number."""
        return QuantityKinds.settled(kind, amount)

    @staticmethod
    def read(kind: QuantityKind, value: Any) -> Any:
        """``value``, read from JSON where a number of ``kind`` belongs: a real written without a
        fraction, ``2`` for ``2.0``, is the real nearest to its text. Anything that is no number of
        the kind is given back as it is, for whoever asks to refuse (``QuantityKinds.contradiction``)."""
        if kind == "real" and isinstance(value, int) and not isinstance(value, bool) and FiniteNumbers.fits(value):
            return float(value)
        return value


class QuantityLimits(BaseModel):
    """What bounds the number of a quantitative place, as the place declares it: its
    ``kind``, its ``minimum``, 0 unless declared, and its ``capacity``, ``None`` where it
    declares none. The minimum may be below 0 and is no more than the capacity, which
    may then be 0 or below. A real place always has an ``absolute_tolerance``, 0 unless
    declared, and a ``relative_tolerance``, 1e-09 unless declared, by which two amounts there
    may differ and still be the same amount (``QuantityComparing``); at a whole place both are
    ``None``. Each number is settled as its kind keeps it. Limits that contradict one another
    are refused with pydantic's ``ValidationError``, a ``ValueError``
    (``QuantityPlaces.limits_contradiction``)."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, validate_default=True)

    kind: QuantityKind
    minimum: Quantity = 0
    capacity: Optional[Quantity] = None
    absolute_tolerance: Optional[Quantity] = None
    relative_tolerance: Optional[Quantity] = None

    @field_validator("minimum", "capacity", "absolute_tolerance", "relative_tolerance", mode="before")
    @classmethod
    def _settles_the_number(cls, value: Any, info: ValidationInfo) -> Any:
        kind, name = info.data.get("kind"), info.field_name
        if kind is None:
            return value
        if value is None and name != "minimum":
            return QuantityPlaces.tolerances(kind).get(name or "")
        if name in ("absolute_tolerance", "relative_tolerance"):
            found = QuantityPlaces.tolerance_contradiction(kind, name, value)
        else:
            found = QuantityKinds.contradiction(kind, value, f"the {name}")
        if found is not None:
            raise ValueError(found)
        return QuantityKinds.settled(kind, value)

    @model_validator(mode="after")
    def _refuses_a_contradiction(self) -> "QuantityLimits":
        found = QuantityPlaces.limits_contradiction(
            self.kind, self.minimum, self.capacity, self.absolute_tolerance, self.relative_tolerance,
        )
        if found is not None:
            raise ValueError(found)
        return self


class QuantityPlaces:
    """Functions of what a quantitative place declares."""

    @staticmethod
    def contradictions(
        kind: Any, amount: Any = 0, minimum: Any = 0, capacity: Any = None, absolute_tolerance: Any = None,
        relative_tolerance: Any = None,
    ) -> tuple[str, ...]:
        """Everything that contradicts itself in what a place declares, each in words, none
        for a place that may be built: its limits' (``limits_contradiction``), then its
        initial number's (``amount_contradiction``). A kind that is none is told alone, since
        no number can be judged without one, and a figure that is no number is compared with
        no other. The figures declared are compared exactly, whatever the tolerances."""
        limits = QuantityPlaces._of_the_limits(kind, minimum, capacity, absolute_tolerance, relative_tolerance)
        if kind not in get_args(QuantityKind):
            return limits
        if capacity is not None and QuantityPlaces._no_number(kind, capacity, "the capacity") is not None:
            capacity = None
        found = QuantityPlaces._of_the_amount(kind, capacity, amount)
        return limits if found is None else (*limits, found)

    @staticmethod
    def limits_contradiction(
        kind: Any, minimum: Any = 0, capacity: Any = None, absolute_tolerance: Any = None, relative_tolerance: Any = None,
    ) -> Optional[str]:
        """The first contradiction among a place's kind, minimum, capacity and tolerances, in
        words, or ``None`` for limits a place may have: each is a number of the place's kind,
        the minimum is no more than the capacity, where one is declared, each tolerance is one
        the place may declare (``tolerance_contradiction``), and what they allow is less than
        half of what lies between the limits (``tolerances_contradiction``)."""
        found = QuantityPlaces._of_the_limits(kind, minimum, capacity, absolute_tolerance, relative_tolerance)
        return next(iter(found), None)

    @staticmethod
    def limits_contradictions(
        kind: Any, minimum: Any = 0, capacity: Any = None, absolute_tolerance: Any = None, relative_tolerance: Any = None, *,
        unread: Collection[str] = (),
    ) -> tuple[str, ...]:
        """Every contradiction of ``limits_contradiction``, in its order. ``unread`` names those of
        the four numbers that were given and could not be read as one: each is handed as one not
        given, and none is compared with it."""
        return QuantityPlaces._of_the_limits(kind, minimum, capacity, absolute_tolerance, relative_tolerance, unread)

    @staticmethod
    def tolerances(kind: QuantityKind) -> dict[str, Optional[Quantity]]:
        """The two tolerances, by name, of a place of ``kind`` that declares neither: ``None``
        both at a whole place, which has none."""
        real = kind == "real"
        return {
            "absolute_tolerance": ABSOLUTE_TOLERANCE if real else None,
            "relative_tolerance": RELATIVE_TOLERANCE if real else None,
        }

    @staticmethod
    def tolerance_contradiction(kind: QuantityKind, name: str, tolerance: Any) -> Optional[str]:
        """Why ``tolerance`` is none that a place of ``kind`` may declare as ``name``,
        ``"absolute_tolerance"`` or ``"relative_tolerance"``, in words, or ``None`` where it is
        one: a whole place has none; an absolute one is a real number, 0 or more; and a relative
        one is a share, no less than 1e-09 and less than 1."""
        called = name.replace("_", " ")
        if kind == "whole":
            return (
                f"{'an' if called[0] == 'a' else 'a'} {called} is declared, and whole numbers are compared exactly: only a "
                f"real place may declare one"
            )
        found = QuantityPlaces._no_number(kind, tolerance, f"the {called}")
        if found is not None:
            return found
        if name == "absolute_tolerance":
            must = None if tolerance >= 0 else "0 or more"
        elif tolerance < RELATIVE_TOLERANCE:
            must = f"no less than {RELATIVE_TOLERANCE!r}"
        else:
            must = None if tolerance < 1 else "a share, less than 1"
        return None if must is None else f"the {called} is {QuantityKinds.text(kind, tolerance)}: it is {must}"

    @staticmethod
    def tolerances_contradiction(
        minimum: Quantity, capacity: Optional[Quantity], absolute_tolerance: Quantity, relative_tolerance: Quantity,
    ) -> Optional[str]:
        """Why a real place of these limits may not have these tolerances, in words, or ``None``
        where it may. Where the capacity is above the minimum, what is allowed at those two
        (``QuantityComparing.allowed``) is less than half of the capacity less the minimum, so
        that no number is the same amount as both: twice the difference allowed, one addition,
        is compared with theirs, one subtraction."""
        if capacity is None or capacity <= minimum:
            return None
        allowed = QuantityComparing.difference(absolute_tolerance, relative_tolerance, (minimum, capacity))
        if allowed + allowed < capacity - minimum:
            return None
        text = functools.partial(QuantityKinds.text, "real")
        return (
            f"the absolute tolerance {text(absolute_tolerance)} and the relative tolerance {text(relative_tolerance)} allow a "
            f"difference of {text(allowed)} at the capacity {text(capacity)} and the minimum {text(minimum)}, which is not "
            f"less than half of what lies between them, so that one number could be the same amount as both: count from "
            f"another origin"
        )

    @staticmethod
    def amount_contradiction(limits: QuantityLimits, amount: Any) -> Optional[str]:
        """Why ``amount`` is no initial number of a place of ``limits``, in words, or
        ``None`` where it is one: a number of the place's kind within its capacity. It may be
        below the minimum."""
        return QuantityPlaces._of_the_amount(limits.kind, limits.capacity, amount)

    @staticmethod
    def _of_the_limits(
        kind: Any, minimum: Any, capacity: Any, absolute_tolerance: Any, relative_tolerance: Any,
        unread: Collection[str] = (),
    ) -> tuple[str, ...]:
        """``limits_contradictions``."""
        if kind not in get_args(QuantityKind):
            return (f"the kind of a quantitative place is \"whole\" or \"real\", not {kind!r}",)
        given = [("the minimum", minimum), *([] if capacity is None else [("the capacity", capacity)])]
        found = [
            words for words in (QuantityPlaces._no_number(kind, value, what) for what, value in given)
            if words is not None
        ]
        if not found and capacity is not None and "minimum" not in unread and minimum > capacity:
            found.append(
                f"the minimum {QuantityKinds.text(kind, minimum)} is above the capacity "
                f"{QuantityKinds.text(kind, capacity)}"
            )
        declared = {"absolute_tolerance": absolute_tolerance, "relative_tolerance": relative_tolerance}
        for name, tolerance in declared.items():
            words = None if tolerance is None else QuantityPlaces.tolerance_contradiction(kind, name, tolerance)
            if words is not None:
                found.append(words)
        # What they allow is compared with the limits only where every one of these may be declared.
        if not found and not unread and kind == "real":
            tolerances = [
                default if declared[name] is None else declared[name]
                for name, default in QuantityPlaces.tolerances(kind).items()
            ]
            words = QuantityPlaces.tolerances_contradiction(minimum, capacity, *tolerances)
            found += [] if words is None else [words]
        return tuple(found)

    @staticmethod
    def _of_the_amount(kind: QuantityKind, capacity: Optional[Quantity], amount: Any) -> Optional[str]:
        """``amount_contradiction`` at a place of ``kind`` and ``capacity``."""
        found = QuantityPlaces._no_number(kind, amount, "the initial number")
        if found is None and capacity is not None and amount > capacity:
            found = (
                f"the initial number {QuantityKinds.text(kind, amount)} is above the capacity "
                f"{QuantityKinds.text(kind, capacity)}"
            )
        return found

    @staticmethod
    def _no_number(kind: QuantityKind, value: Any, what: str) -> Optional[str]:
        """Why ``value`` is no number a place of ``kind`` may declare, in words that call it
        ``what``, or ``None``: it is none of its kind (``QuantityKinds.contradiction``), a net
        parameter among them."""
        if isinstance(value, Parameter):
            return f"{what} is the net parameter {value.name!r}: a quantitative place declares a number of its own there"
        return QuantityKinds.contradiction(kind, value, what)


class QuantityComparing:
    """The one place where two numbers of a quantitative place are compared: whoever judges
    an amount there asks these, with the place's ``limits`` and with the ``numbers`` that the
    comparison uses, which say how far apart two numbers may be and still be the same amount
    (``allowed``).

    How far apart they are is worked out as their difference, one subtraction, and that is
    compared with what is allowed, rather than one number with the other moved by it: where
    the numbers are huge, moving one may leave it as it was or move it a whole step. A
    difference past the range is an infinity, which is more than any that is allowed. Of any
    two numbers exactly one is true: the first is less than the second, or the second is no
    more than the first.

    The difference allowed helps only an ``amount`` larger than it, the one asked, or one time's
    of a batch transition: any other is compared exactly, so that no small amount is moved out of
    a place, or into one, again and again while its number stands still. A number that is set
    is no amount moved, and has none. One too small to change the number at all does not fit
    (``too_small``), but for a put that is no more than the room its firing's own take leaves
    (``QuantityJudging.within_what_the_take_leaves``).

    Whole numbers are compared exactly. No number given is ``nan``, which is refused wherever
    a number enters."""

    @staticmethod
    def allowed(limits: QuantityLimits, numbers: Iterable[Quantity]) -> Quantity:
        """How far apart two numbers may be at a place of ``limits`` and still be the same
        amount, in a comparison that uses ``numbers`` (``difference``): 0 at a whole place."""
        absolute, relative = limits.absolute_tolerance, limits.relative_tolerance
        if absolute is None or relative is None:
            return 0
        return QuantityComparing.difference(absolute, relative, numbers)

    @staticmethod
    def difference(absolute: Quantity, relative: Quantity, numbers: Iterable[Quantity]) -> Quantity:
        """The ``absolute`` tolerance plus the ``relative`` one times the largest of ``numbers``,
        each without its sign: one multiplication, then one addition. A number past the range,
        and a sum past it, is taken as the end of the range."""
        highest = sys.float_info.max
        return min(absolute + relative * min(max(map(abs, numbers)), highest), highest)

    @staticmethod
    def no_more(
        limits: QuantityLimits, first: Quantity, second: Quantity, numbers: Iterable[Quantity],
        amount: Optional[Quantity] = None,
    ) -> bool:
        """Whether ``first`` is no more than ``second``, more by no more than ``numbers`` allow
        included, where that helps ``amount``, ``None`` for no amount moved."""
        if first <= second:
            return True
        allowed = QuantityComparing.allowed(limits, numbers)
        return first - second <= allowed and (amount is None or amount > allowed)

    @staticmethod
    def less(
        limits: QuantityLimits, first: Quantity, second: Quantity, numbers: Iterable[Quantity],
        amount: Optional[Quantity] = None,
    ) -> bool:
        """Whether ``first`` is less than ``second``, by more than ``numbers`` allow where that
        helps ``amount``, as ``no_more`` has it."""
        return not QuantityComparing.no_more(limits, second, first, numbers, amount)

    @staticmethod
    def same(limits: QuantityLimits, first: Quantity, second: Quantity, numbers: Iterable[Quantity]) -> bool:
        """Whether ``first`` and ``second`` are the same amount: neither is less."""
        return first == second or abs(first - second) <= QuantityComparing.allowed(limits, numbers)

    @staticmethod
    def nothing(limits: QuantityLimits, amount: Quantity) -> bool:
        """Whether ``amount``, 0 or more, is nothing at a place of ``limits``: 0, or no more than
        the absolute tolerance. The relative one has no part in this. Such an amount is not
        moved alone."""
        return amount <= (limits.absolute_tolerance or 0)

    @staticmethod
    def too_small(number: Quantity, change: Quantity) -> bool:
        """Whether ``change``, what is added to the ``number`` a place keeps, or, below 0, taken
        from it, would leave that number as it stands, one addition, though it is not 0: it is
        less than about half a step of a float there. Such an amount does not fit, and is nothing
        there while that is so. Never true of whole numbers."""
        return change != 0 and number + change == number

    @staticmethod
    def too_small_words(amount: str, number: Quantity, place: str) -> str:
        """Why ``amount``, in words, does not fit at ``place``, in words, which keeps ``number``,
        where it is ``too_small``."""
        return f"{amount} is too small to change the number {QuantityKinds.text('real', number)} of {place}, and so is nothing there"

    @staticmethod
    def nothing_words(place: str, amount: Quantity, tolerance: Quantity, what: str = "the amount") -> str:
        """Why ``amount``, called ``what``, is refused at the place named ``place``, of the
        absolute ``tolerance``, where it is ``nothing``."""
        text = QuantityKinds.text
        return (
            f"{what} {text('real', amount)} is no more than the absolute tolerance {text('real', tolerance)} of "
            f"quantitative place {place!r}, and so is nothing there"
        )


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


class QuantityTotals(NamedTuple):
    """What the firings at one place hold, added up (``QuantityHolds.totals``): ``taken``,
    what they took that is still in the place's number; ``out``, all they took, before a set
    of the number too; ``coming``; ``reading``, the most any of them reads, ``None`` for
    none; and ``on_halves``, the first three added up from halves, ``None`` until one of them
    has passed the range of a real number and so is an infinity."""

    taken: Quantity
    out: Quantity
    coming: Quantity
    reading: Optional[Quantity] = None
    on_halves: Optional["QuantityTotals"] = None


class QuantityHolds:
    """Functions of what firings hold at one place. They are kept per firing and added up
    afresh, never kept as a running total, which in real numbers would not return to
    where it was. Whoever asks gives them in the order they are added in: that of the
    firings' ids, at a port those of the port's own net first and then those of the net
    around. The totals of one set of holds may be kept until a firing leaves it, and one
    that comes last is added to them (``and_one_more``), which gives the same number to the bit."""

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
        agrees to the bit. A real total past the range is an infinity."""
        total = QuantityKinds.zero(kind)
        for amount in amounts:
            total = total + amount
        return total

    @staticmethod
    def totals(kind: QuantityKind, holds: Iterable[QuantityHold]) -> QuantityTotals:
        """``holds`` added up in the order given, each figure as ``total`` adds, and on halves too
        where one passes the range."""
        holds = tuple(holds)
        taken = out = coming = QuantityKinds.zero(kind)
        reading: Optional[Quantity] = None
        for hold in holds:
            take, read = hold.take, hold.read
            out = out + take
            if not hold.before_set:
                taken = taken + take
            coming = coming + hold.coming
            if read is not None and (reading is None or read > reading):
                reading = read
        if math.inf in (out, coming):  # what is taken is among what is out
            zero = QuantityKinds.zero(kind)
            return functools.reduce(QuantityHolds.and_one_more, holds, QuantityTotals(zero, zero, zero))
        return QuantityTotals(taken, out, coming, reading)

    @staticmethod
    def halves(totals: QuantityTotals) -> QuantityTotals:
        """The sums of ``totals``, of a real place, on halves: as they were added up, or, where none
        has passed the range, half of each."""
        return totals.on_halves or QuantityTotals(totals.taken / 2, totals.out / 2, totals.coming / 2)

    @staticmethod
    def and_one_more(totals: QuantityTotals, hold: QuantityHold) -> QuantityTotals:
        """``totals`` with ``hold``, which comes after every hold in them: what adding all of
        them up afresh gives. From the hold with which a sum passes the range all three are added
        up on halves too."""
        taken, out, coming, reading, on_halves = totals
        take, read = hold.take, hold.read
        if read is not None and (reading is None or read > reading):
            reading = read
        out, coming = out + take, coming + hold.coming
        if on_halves is not None or math.inf in (out, coming):
            half, half_take = QuantityHolds.halves(totals), take / 2
            on_halves = QuantityTotals(
                half.taken if hold.before_set else half.taken + half_take, half.out + half_take, half.coming + hold.coming / 2,
            )
        return QuantityTotals(taken if hold.before_set else taken + take, out, coming, reading, on_halves)

    @staticmethod
    def as_a_set_leaves(holds: Iterable[QuantityHold]) -> tuple[QuantityHold, ...]:
        """``holds`` once the place's number is set: what the firings had taken stays out
        beside the number set, no longer in it."""
        return tuple(hold.model_copy(update={"before_set": True}) for hold in holds)


class QuantityStanding(BaseModel):
    """What stands at a quantitative place, as its limits judge it: its ``limits``;
    ``number``, the one it keeps, what firings took still in it; ``amount``, what is present; ``out``, what firings took; ``coming``, the room they
    reserved beyond that, counted also where no capacity is declared, since the range
    then bounds the place; ``reading``, the most that is being read, ``None`` where
    nothing is; and ``halves``, half of ``amount``, ``out`` and ``coming`` at a real place where
    one of them has passed the range, else ``None``. ``out`` and ``coming`` may be past the range,
    a real one an infinity, and ``amount`` is its end where it is past it.
    ``QuantityLevels.level`` gives the figures to hand on. Made by ``QuantityLevels.standing``.
    Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    limits: InstanceOf[QuantityLimits]  # judged as they were made, and not again at every look
    number: Quantity
    amount: Quantity
    out: Quantity
    coming: Quantity
    reading: Optional[Quantity] = None
    halves: Optional[InstanceOf[QuantityHalves]] = None


class QuantityLevels:
    """Functions of the level of a quantitative place."""

    @staticmethod
    def standing(limits: QuantityLimits, number: Quantity, holds: Iterable[QuantityHold] = ()) -> QuantityStanding:
        """What stands at a place that keeps ``number`` while firings hold ``holds``. What is
        present is the number less what is out, one subtraction of the total; what was taken
        before a set is out and no longer in the number. An earlier firing of an enabling
        degree is one of ``holds``: its takes out, its room coming and its reads held. Read
        from outside, the level counts no transition's own arcs."""
        return QuantityLevels.of_totals(limits, number, QuantityHolds.totals(limits.kind, holds))

    @staticmethod
    def of_totals(limits: QuantityLimits, number: Quantity, totals: QuantityTotals) -> QuantityStanding:
        """``standing`` where what firings hold is added up already."""
        amount, halves = number - totals.taken, None
        if totals.on_halves is not None or QuantityKinds.passed(limits.kind, amount):
            half = QuantityHolds.halves(totals)
            halves = QuantityHalves(QuantityKinds.step("real", number / 2 - half.taken), half.out, half.coming)
            if QuantityKinds.passed(limits.kind, amount):
                amount = QuantityKinds.doubled(halves.amount)
        return QuantityStanding(
            limits=limits, number=number, amount=amount, out=totals.out, coming=totals.coming, reading=totals.reading,
            halves=halves,
        )

    @staticmethod
    def halves(standing: QuantityStanding) -> QuantityHalves:
        """Half of what is present, out and coming at a real place."""
        return standing.halves or QuantityHalves(standing.amount / 2, standing.out / 2, standing.coming / 2)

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
        take, reserved = zero if take is None else take, QuantityHolds.reserved(kind, take, put)
        amount, coming, halves = standing.amount - take, standing.coming + reserved, None
        if standing.halves is not None or QuantityKinds.passed(kind, amount) or QuantityKinds.passed(kind, coming):
            half = QuantityLevels.halves(standing)
            halves = QuantityHalves(
                QuantityKinds.step("real", half.amount - take / 2), half.out, half.coming + reserved / 2,
            )
        return QuantityStanding(
            limits=standing.limits,
            number=standing.number,
            amount=QuantityKinds.step(kind, amount),  # only ever past the lower end, where it is that end
            out=standing.out,
            coming=coming,
            reading=max(reads, default=None),
            halves=halves,
        )

    @staticmethod
    def above(standing: QuantityStanding, floor: Quantity) -> Quantity:
        """What is present above ``floor``, 0 where that is below 0."""
        return QuantityKinds.above(standing.limits.kind, standing.amount, floor)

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
        limits, top = standing.limits, QuantityLevels.top(standing.limits)
        if standing.halves is not None:
            return QuantityKinds.room_on_halves(top, standing.halves)
        return QuantityKinds.room(limits.kind, top, standing.amount, standing.out, standing.coming)

    @staticmethod
    def comes_to(standing: QuantityStanding, value: Quantity) -> Quantity:
        """``value``, plus what is out, plus what is coming, added in that order: an infinity where
        the sum itself, and not only a step to it, is past the range of a real number."""
        whole = value + standing.out + standing.coming
        if not QuantityKinds.passed(standing.limits.kind, whole):
            return whole
        half = QuantityLevels.halves(standing)
        return 2 * (value / 2 + half.out + half.coming)

    @staticmethod
    def top(limits: QuantityLimits) -> Quantity:
        """The most a place may hold: its capacity, or the upper end of the range where it
        declares none."""
        return QuantityKinds.highest(limits.kind) if limits.capacity is None else limits.capacity

    @staticmethod
    def level(standing: QuantityStanding) -> "Union[Level[int], Level[float]]":
        """The figures of ``standing`` as they are handed on, a ``Level`` of its place's kind.
        One that would pass the range is handed as its end. They are not checked again as a
        hand-made level's are: every place whose firings fitted has figures that check
        accepts."""
        from petritype.core.binding_functions import Level  # the module imports this one
        limits = standing.limits
        kind, declared = limits.kind, limits.capacity is not None
        made = Level[float] if kind == "real" else Level[int]
        return made.model_construct(
            amount=QuantityKinds.within(kind, standing.amount),
            out=QuantityKinds.within(kind, standing.out),
            coming=QuantityKinds.within(kind, standing.coming) if declared else QuantityKinds.zero(kind),
            minimum=limits.minimum,
            capacity=limits.capacity,
            available=QuantityLevels.available(standing),
            room=QuantityLevels.room(standing) if declared else None,
            reading=standing.reading,
            absolute_tolerance=limits.absolute_tolerance,
            relative_tolerance=limits.relative_tolerance,
        )


class QuantityHeldBack(BaseModel):
    """One reason an amount does not fit: ``by``, what holds it back; ``asked``, the
    amount asked, as it was compared; and ``had``, the figure it was compared with.
    ``by`` is:

    - ``"minimum"``: a take, against what is present above the minimum;
    - ``"own_read"``: a take, against what is present above what its own transition reads;
    - ``"read"``: a take, against what is present above the most other firings read;
    - ``"room"``: a put less its firing's own take there, against the room before that take;
    - ``"present"``: a read, against what is present;
    - ``"at_least"``: the least a survey arc asks for, against what it would hand;
    - ``"inhibitor"``: an inhibitor's amount, against what is present, as much or more;
    - ``"at_most"``: an amount its binding function gave, against the most its arc declares.

    A take or a put that is too small to change the number its place keeps
    (``QuantityComparing.too_small``) has that number for ``had``, and no other reason. Where
    the whole take or the whole put of a batch is past the range, the end of the range is told as
    ``asked``, whatever the firing takes there. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    by: Literal["minimum", "own_read", "read", "room", "present", "at_least", "inhibitor", "at_most"]
    asked: Quantity
    had: Quantity


class QuantityJudging:
    """Functions that judge an amount against what stands at its place. The engine judges
    every amount against every limit and never adjusts it. An amount is compared with the
    figure handed, so an answer of exactly that figure fits, and at a real place one that is
    the same amount as that figure and larger than the difference allowed
    (``QuantityComparing``). A put beside its firing's own take is compared less that take, with
    the room before it, and also fits where it is no more than the room that take leaves. What is
    allowed there goes by the amount asked, what is present, what firings took, and the limit
    compared with; for a put what is coming too. Each answers
    every reason the amount does not fit, none where it fits."""

    @staticmethod
    def take(
        standing: QuantityStanding, asked: Quantity, own_read: Optional[Quantity] = None,
        one_time: Optional[Quantity] = None,
    ) -> tuple[QuantityHeldBack, ...]:
        """Judges a take of ``asked``, fixed or named, by what stands before any arc of its
        own firing, which reads ``own_read`` there. It fits where it is no more than what is
        available, those reads counted: after the take, the largest read or the minimum,
        whichever is larger, is left. Where it does not fit each of the minimum, its own read
        and the others' reads that it would break is told, in that order, with what is present
        above that one: the smallest of them is what is available. What is allowed helps ``asked``, or,
        for the take of every time of a batch firing, ``one_time``, where it is larger. One that
        is too small to change the number of the place is told so alone, by the minimum."""
        limits, amount, out = standing.limits, standing.amount, standing.out
        amount_moved = asked if one_time is None else one_time
        if QuantityComparing.too_small(standing.number, -amount_moved):
            return (QuantityHeldBack(by="minimum", asked=amount_moved, had=standing.number),)
        floors: list[tuple[Any, Optional[Quantity]]] = [
            ("minimum", limits.minimum), ("own_read", own_read), ("read", standing.reading),
        ]
        above = [(by, floor, QuantityLevels.above(standing, floor)) for by, floor in floors if floor is not None]
        return tuple(
            QuantityHeldBack(by=by, asked=QuantityKinds.within(limits.kind, asked), had=had) for by, floor, had in above
            if not QuantityComparing.no_more(limits, asked, had, (asked, amount, out, floor), amount_moved)
        )

    @staticmethod
    def waits_for_a_read(held_back: tuple[QuantityHeldBack, ...]) -> bool:
        """Whether a take that ``held_back`` was answered for fits but for what other firings
        read. A fixed take then waits: its transition is enabled with degree 0. A named take
        never waits for a read."""
        return bool(held_back) and all(reason.by == "read" for reason in held_back)

    @staticmethod
    def beyond(kind: QuantityKind, put: Quantity, own_take: Optional[Quantity]) -> Quantity:
        """What ``put`` adds beyond its firing's ``own_take`` there, ``None`` for none, one
        subtraction: below 0 where it puts back less."""
        return put if own_take is None else QuantityKinds.step(kind, put - own_take)

    @staticmethod
    def put(
        standing: QuantityStanding, asked: Quantity, own_take: Optional[Quantity] = None,
        one_time: Optional[Quantity] = None,
    ) -> tuple[QuantityHeldBack, ...]:
        """Judges a put of ``asked``, fixed, named or the most left to the transition
        function, by what stands before any arc of its own firing, which takes ``own_take``
        there. It fits where what it adds ``beyond`` that take is 0 or less, or where it is
        ``within_what_the_take_leaves``; else what it adds is not too small to change the number of
        the place, which is told alone, and no more than the room, and ``asked``, the whole put of a
        batch firing, is within the range. What is allowed helps it, or, for
        the put of every time of a batch firing, ``one_time``, what one time adds beyond its take,
        where that is larger; and it is what one time adds that may be too small."""
        limits = standing.limits
        past_the_range = asked > QuantityKinds.highest(limits.kind)
        beyond = QuantityJudging.beyond(limits.kind, asked, own_take)
        amount_moved = beyond if one_time is None else one_time
        if amount_moved <= 0:
            return ()
        room = QuantityLevels.room(standing)
        if QuantityComparing.too_small(standing.number, amount_moved):
            held_back = QuantityHeldBack(by="room", asked=amount_moved, had=standing.number)
        elif not past_the_range and (beyond <= room or QuantityComparing.no_more(
            limits, beyond, room, QuantityJudging.numbers_of_the_room(standing, asked, own_take or 0), amount_moved,
        )):
            return ()
        else:
            told = QuantityKinds.within(limits.kind, asked if past_the_range else beyond)
            held_back = QuantityHeldBack(by="room", asked=told, had=room)
        return () if QuantityJudging.within_what_the_take_leaves(standing, asked, own_take) else (held_back,)

    @staticmethod
    def within_what_the_take_leaves(standing: QuantityStanding, put: Quantity, own_take: Optional[Quantity]) -> bool:
        """Whether ``put`` is no more than the room once its firing's ``own_take`` there has gone, the
        room a binding function is told, compared exactly: a function that puts no more than it is
        told is so never held back. What it adds beyond the take may then be too small to change the
        number, which stays as it stood (``QuantityNumbers.landed``). False where nothing is taken there."""
        return bool(own_take) and put <= QuantityLevels.room(QuantityLevels.as_own_arcs_leave(standing, take=own_take))

    @staticmethod
    def numbers_of_the_room(standing: QuantityStanding, *asked: Quantity) -> tuple[Quantity, ...]:
        """The numbers that say what is allowed where an amount is put where ``standing`` is: the
        amounts ``asked`` that it is worked out from, what is present, out and coming, and the
        capacity, where one is declared: the end of the range is no limit."""
        capacity = standing.limits.capacity
        return (*asked, standing.amount, standing.out, standing.coming, 0 if capacity is None else capacity)

    @staticmethod
    def read(standing: QuantityStanding, asked: Quantity) -> tuple[QuantityHeldBack, ...]:
        """Judges a read of ``asked``: it fits where it is no more than what is present,
        whatever the minimum. What its firing takes there as well is judged with it by
        ``take``."""
        present = QuantityKinds.within(standing.limits.kind, standing.amount)
        fits = QuantityComparing.no_more(standing.limits, asked, present, (asked, standing.amount, standing.out), asked)
        return () if fits else (QuantityHeldBack(by="present", asked=asked, had=present),)

    @staticmethod
    def surveyed(
        standing: QuantityStanding, take: Optional[Quantity] = None, read: Optional[Quantity] = None,
    ) -> Quantity:
        """What a survey arc hands: what is present less its firing's own ``take``, less its
        firing's own ``read`` there, in that order."""
        kind = standing.limits.kind
        zero = QuantityKinds.zero(kind)
        left = QuantityKinds.step(kind, standing.amount - (zero if take is None else take))
        return QuantityKinds.within(kind, left - (zero if read is None else read))

    @staticmethod
    def survey(
        standing: QuantityStanding, at_least: Optional[Quantity], take: Optional[Quantity] = None,
        read: Optional[Quantity] = None,
    ) -> tuple[QuantityHeldBack, ...]:
        """Judges a survey arc: it enables only while what it hands (``surveyed``) is at least
        its ``at_least``. One with none never holds its transition back, a number below 0
        included. What is allowed goes by its firing's own take and read there too, and helps an
        ``at_least`` larger than it."""
        left = QuantityJudging.surveyed(standing, take, read)
        if at_least is None or QuantityComparing.no_more(
            standing.limits, at_least, left, (at_least, standing.amount, standing.out, take or 0, read or 0), at_least,
        ):
            return ()
        return (QuantityHeldBack(by="at_least", asked=at_least, had=left),)

    @staticmethod
    def criterion(standing: QuantityStanding, at_least: Optional[Quantity], at_most: Optional[Quantity]) -> bool:
        """Whether a completion criterion is met: what is present is ``at_least`` so much, and with what
        is out and what is coming, added in that order, ``at_most`` so much, each ``None`` for no such
        limit. Each is compared as a number that is set there is with the place's own limits: it
        moves no amount, so what is allowed helps a number of any size."""
        limits, present = standing.limits, QuantityKinds.within(standing.limits.kind, standing.amount)
        enough = at_least is None or QuantityComparing.no_more(limits, at_least, present, (at_least, standing.amount, standing.out))
        return enough and (at_most is None or QuantityComparing.no_more(
            limits, QuantityLevels.comes_to(standing, standing.amount), at_most,
            (standing.amount, standing.out, standing.coming, at_most),
        ))

    @staticmethod
    def inhibitor(standing: QuantityStanding, amount: Quantity) -> tuple[QuantityHeldBack, ...]:
        """Judges an inhibitor arc by what stands before the firing: it enables only while
        less than ``amount`` is present, by more than is allowed there where ``amount`` is larger
        than that. What is out is not counted; what is read or would be taken is."""
        present = QuantityKinds.within(standing.limits.kind, standing.amount)
        enables = QuantityComparing.less(standing.limits, present, amount, (amount, standing.amount, standing.out), amount)
        return () if enables else (QuantityHeldBack(by="inhibitor", asked=amount, had=present),)


class ArcAmounts:
    """Functions of the amounts that arcs on quantitative places carry."""

    @staticmethod
    def contradiction(place: str, limits: QuantityLimits, amount: Quantity) -> Optional[str]:
        """Why no arc on the place named ``place``, of ``limits``, may declare the fixed
        ``amount``, a number of its kind above 0, in words, or ``None`` where one may: it is
        more than the place's absolute tolerance, one time's amount on a batch transition too,
        since a smaller one is nothing there (``QuantityComparing.nothing``)."""
        if not QuantityComparing.nothing(limits, amount):
            return None
        return QuantityComparing.nothing_words(place, amount, limits.absolute_tolerance or 0)

    @staticmethod
    def declared_contradiction(
        place: str, limits: QuantityLimits, amount: Any, puts: bool, least_times: int = 1,
    ) -> Optional[str]:
        """Why no arc that takes from the place named ``place``, of ``limits``, or that ``puts``
        into it, may declare the fixed ``amount``, in words, or ``None`` where one may: it is a
        number of the place's kind, above 0, no net parameter, more than the place's absolute
        tolerance (``contradiction``), and no more than the capacity less the minimum, one subtraction,
        compared exactly as every figure declared is. On a batch transition this last is asked of
        its ``least_times`` times the amount (``BatchAmounts.of_times``), which is also within the
        range, at any place: no firing could move more. Both reasons are told where both hold."""
        found = ArcAmounts._of_the_number(place, limits, amount, "an arc moves more than 0")
        if found is not None:
            return found
        whole = BatchAmounts.of_times(least_times, amount)
        past_the_range = whole > QuantityKinds.highest(limits.kind)
        if puts and not past_the_range:
            never = "it would fit only while the place stands below its minimum"
        else:
            never = f"no firing could {'put' if puts else 'take'} it"
        each, all_told = QuantityKinds.text(limits.kind, amount), QuantityKinds.whole_text(limits.kind, whole)
        batch = f"{each} each time, {all_told} at its least of {least_times} times"
        found = ArcAmounts._more_than_the_limits_leave(limits, whole, "the amount", never, batch if least_times > 1 else None)
        return f"the amount is {batch}: {never}" if found is None and past_the_range else found

    @staticmethod
    def _more_than_the_limits_leave(
        limits: QuantityLimits, value: Quantity, what: str, never: str, shown: Optional[str] = None,
    ) -> Optional[str]:
        """Why ``value``, declared as ``what``, that has to fit between the limits, never does,
        one subtraction, compared exactly. It is written as ``shown``, where that is given."""
        kind, text = limits.kind, QuantityKinds.text
        if limits.capacity is None or value <= limits.capacity - limits.minimum:
            return None
        return (
            f"{what} is {shown or text(kind, value)}, more than the capacity {text(kind, limits.capacity)} less the "
            f"minimum {text(kind, limits.minimum)}: {never}"
        )

    @staticmethod
    def limits_contradictions(
        place: str, limits: QuantityLimits, at_least: Any, at_most: Any, chosen: Literal["left", "take", "put"] = "left",
        least_from: str = "", most_from: str = "",
    ) -> tuple[tuple[Literal["at_least", "at_most"], str], ...]:
        """Why no arc on the place named ``place``, of ``limits``, whose amount is chosen at each
        firing, may declare that it is from ``at_least``, ``None`` for 0, to ``at_most``, every
        reason in words with the limit at fault, the least where the two are crossed. ``chosen`` is what the arc does: it puts an amount ``"left"`` to the
        transition function, or it takes or puts a named one. Each limit is a number of the
        place's kind; the least is 0 or more; the most is above 0, more than the place's absolute
        tolerance and no more than the capacity less the minimum, since the place could never take or give
        more, and nor is a declared least that has no most beside it; and the least is no more
        than the most. Of a named amount ``at_most`` may be ``None``, no most. Of one left to the
        transition function a most is always declared, since a firing reserves room for it:
        ``"any"`` only where the place has no capacity. The numbers are compared exactly, as every
        figure declared is. ``least_from`` and ``most_from`` name the net parameter each was read
        from, ``""`` for none."""
        kind, text = limits.kind, QuantityKinds.text
        never = "no firing could take it" if chosen == "take" else "it would fit only while the place stands below its minimum"
        the_least, the_most = [
            f"the {name} from parameter {read!r}" if read else f"the {name}"
            for name, read in (("at_least", least_from), ("at_most", most_from))
        ]
        least = None if at_least is None else ArcAmounts._no_number(kind, at_least, the_least)
        if at_least is not None and least is None:
            if at_least < 0:
                least = f"{the_least} is {text(kind, at_least)}: an arc {'takes' if chosen == 'take' else 'puts'} 0 or more"
            elif at_most is None and not least_from:
                least = ArcAmounts._more_than_the_limits_leave(limits, at_least, the_least, never)
        most: Optional[str] = None
        if at_most == "any" and chosen == "left" and not most_from:
            most = None if limits.capacity is None else (
                f"the at_most is \"any\", and the place has a capacity of {text(kind, limits.capacity)}: a firing keeps "
                f"room for the most its transition function may give, so declare a number"
            )
        elif at_most is not None or chosen == "left":
            most = ArcAmounts._no_number(kind, at_most, the_most)
            if most is None and at_most <= 0:
                most = f"{the_most} is {text(kind, at_most)}: an arc's most is above 0"
            elif most is None and QuantityComparing.nothing(limits, at_most):
                most = QuantityComparing.nothing_words(place, at_most, limits.absolute_tolerance or 0, the_most)
            elif most is None:
                most = ArcAmounts._more_than_the_limits_leave(limits, at_most, the_most, never)
        found: list[tuple[Literal["at_least", "at_most"], str]] = []
        if least is not None:
            found.append(("at_least", least))
        if most is not None:
            found.append(("at_most", most))
        if not found and at_least is not None and at_most is not None and at_most != "any" and at_least > at_most:
            found.append((
                "at_least",
                f"{the_least} is {text(kind, at_least)}, above {the_most}{',' if most_from else ''} {text(kind, at_most)}",
            ))
        return tuple(found)

    @staticmethod
    def outside(
        limits: QuantityLimits, amount: Quantity, at_least: Quantity, at_most: Optional[Quantity],
    ) -> Optional[Literal["at_least", "at_most"]]:
        """Which limit of its arc ``amount`` passes, 0 or more, that a transition function gave
        at a place of ``limits``: less than ``at_least``, or more than ``at_most``, ``None`` for
        any; or ``None`` where it is within both. What is allowed goes by the amount and that
        limit alone, and helps an amount larger than it."""
        no_more = QuantityComparing.no_more
        if not no_more(limits, at_least, amount, (amount, at_least), amount):
            return "at_least"
        fits = at_most is None or no_more(limits, amount, at_most, (amount, at_most), amount)
        return None if fits else "at_most"

    @staticmethod
    def _of_the_number(place: str, limits: QuantityLimits, amount: Any, above_0: str) -> Optional[str]:
        """Why ``amount`` is the fixed amount of no arc on the place named ``place``, of
        ``limits``, whatever the arc does, in words: it is a number of the place's kind and no
        net parameter, above 0, for which ``above_0`` is the reason, and more than the place's
        absolute tolerance (``contradiction``)."""
        found = ArcAmounts._no_number(limits.kind, amount, "the amount")
        if found is not None:
            return found
        if amount <= 0:
            return f"the amount is {QuantityKinds.text(limits.kind, amount)}: {above_0}"
        return ArcAmounts.contradiction(place, limits, amount)

    @staticmethod
    def _no_number(kind: QuantityKind, value: Any, what: str) -> Optional[str]:
        """Why ``value``, which an arc declares as ``what``, is no number of ``kind``."""
        if isinstance(value, Parameter):
            return f"{what} is the net parameter {value.name!r}: an arc declares a number of its own"
        return QuantityKinds.contradiction(kind, value, what)

    @staticmethod
    def _above_the_capacity(limits: QuantityLimits, value: Quantity, what: str, never: str) -> Optional[str]:
        """Why ``value``, declared as ``what``, that has to be present, never is, compared
        exactly."""
        if limits.capacity is None or value <= limits.capacity:
            return None
        text = functools.partial(QuantityKinds.text, limits.kind)
        return f"{what} is {text(value)}, more than the capacity {text(limits.capacity)}: {never}"

    @staticmethod
    def read_contradiction(place: str, limits: QuantityLimits, amount: Any) -> Optional[str]:
        """Why no arc that reads the place named ``place``, of ``limits``, may declare the fixed
        ``amount``, in words, or ``None`` where one may: as ``declared_contradiction``, but it is
        no more than the capacity, whatever the minimum."""
        return ArcAmounts._of_the_number(place, limits, amount, "an arc reads more than 0") or (
            ArcAmounts._above_the_capacity(limits, amount, "the amount", "no firing could read it")
        )

    @staticmethod
    def inhibitor_contradiction(place: str, limits: QuantityLimits, amount: Any) -> Optional[str]:
        """Why no inhibitor arc on the place named ``place``, of ``limits``, may declare the
        fixed ``amount``, in words, or ``None`` where one may. It is not judged against the
        limits."""
        return ArcAmounts._of_the_number(place, limits, amount, "an inhibitor arc's amount is above 0")

    @staticmethod
    def least_contradiction(limits: QuantityLimits, at_least: Any) -> Optional[str]:
        """Why no survey arc on a place of ``limits`` may declare ``at_least``, in words, or
        ``None`` where one may: a number of the place's kind, 0 or below included, and no more
        than the capacity. It is a threshold and no amount moved, so it may be no more than the
        absolute tolerance."""
        return ArcAmounts._no_number(limits.kind, at_least, "the at_least") or (
            ArcAmounts._above_the_capacity(limits, at_least, "the at_least", "no firing could survey it")
        )

    @staticmethod
    def leaves_too_little(
        limits: QuantityLimits, take: Optional[Quantity], read: Optional[Quantity], at_least: Optional[Quantity],
    ) -> Optional[Literal["read", "survey"]]:
        """Which arc of a transition that takes ``take`` from a place of ``limits``, reads
        ``read`` there and surveys at least ``at_least``, each a number it may declare alone or
        ``None``, no firing could satisfy beside the others, even with the place full: the read,
        for which the take leaves too little, or the survey, for which both do. Subtracted as a
        firing is judged (``QuantityJudging``) and compared exactly."""
        if limits.capacity is None:
            return None
        if take is not None and read is not None and take > QuantityKinds.step(limits.kind, limits.capacity - read):
            return "read"
        if at_least is None or at_least <= ArcAmounts.most_left(limits, take, read):
            return None
        return "survey"

    @staticmethod
    def most_left(limits: QuantityLimits, take: Optional[Quantity], read: Optional[Quantity]) -> Quantity:
        """The most a survey arc hands beside its firing's own ``take`` and ``read``: what they
        leave of a full place."""
        full = QuantityLevels.standing(limits, QuantityLevels.top(limits))
        return QuantityJudging.surveyed(full, take, read)

    @staticmethod
    def move_nothing(moved: Iterable[tuple[QuantityLimits, Quantity]]) -> bool:
        """Whether a firing that takes and puts the amounts ``moved``, each with the limits of
        its place, moves no amount: each is nothing at its own place
        (``QuantityComparing.nothing``). One that is more
        moves, and the others then move with it as given. What a firing reads it does not
        move. Whoever asks looks at the firing's tokens, at what is left to its
        transition function, and at what is too small to change its place's number, which moves
        nothing either (``QuantityComparing.too_small``)."""
        return all(QuantityComparing.nothing(limits, amount) for limits, amount in moved)


class BatchAmountsAt(BaseModel):
    """What the arcs of a batch transition move at one place: its ``standing`` before any arc
    of the firing; the fixed amounts one time ``take``s and ``put``s there; and what acts
    once for the whole firing, its ``read`` and a survey's ``at_least``. Each is ``None``
    where there is no such arc. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    standing: QuantityStanding
    take: Optional[Quantity] = None
    put: Optional[Quantity] = None
    read: Optional[Quantity] = None
    at_least: Optional[Quantity] = None


class BatchAmounts:
    """Functions of the amounts of a batch firing, which moves ``times`` times what its arcs
    declare."""

    @staticmethod
    def of_times(times: int, amount: Quantity) -> Quantity:
        """What ``times`` times ``amount`` comes to, one multiplication: a whole number exactly,
        whatever its size, and a real rounded once, so not what as many additions give: an infinity
        where it is past the range, also for so many ``times`` that no float holds them."""
        try:
            return times * amount
        except OverflowError:
            exact = times * Fraction(amount)
            return float(exact) if exact <= Fraction(sys.float_info.max) else math.inf

    @staticmethod
    def fits(place: BatchAmountsAt, times: int) -> bool:
        """Whether a firing of ``times`` times fits at ``place``. Its whole take is judged as one
        take and its whole put as one put beside that take, and what is allowed helps neither
        unless one time's amount, or what one time adds beyond its take, is larger than it; its
        read is made once, and its survey is handed what every time leaves."""
        def whole(amount: Optional[Quantity]) -> Optional[Quantity]:
            return None if amount is None else BatchAmounts.of_times(times, amount)

        standing, take, put = place.standing, whole(place.take), whole(place.put)
        if take is not None and QuantityJudging.take(standing, take, place.read, one_time=place.take):
            return False
        if place.read is not None and QuantityJudging.read(standing, place.read):
            return False
        if QuantityJudging.survey(standing, place.at_least, take, place.read):
            return False
        if put is None or place.put is None:
            return True
        one_time = QuantityJudging.beyond(standing.limits.kind, place.put, place.take)
        return not QuantityJudging.put(standing, put, take, one_time)

    @staticmethod
    def most_times(places: tuple[BatchAmountsAt, ...], limit: int, least: int = 1) -> int:
        """The most times, up to ``limit``, what the transition's other arcs and its own bounds
        allow, for which the whole firing fits at every one of ``places``, 0 where not even
        once does. It is worked out from what stands there, and never by asking of one number of
        times after another.

        At a place that is taken from or put into, not both, a firing of more times never fits
        where one of fewer does not, and at one of whole numbers nothing is rounded. There the
        most is what a division gives, put right by the numbers beside it (``_most``).

        At a real place that is both, rounding is no part of what fits, since what it leaves of
        an amount is that amount there, but for a figure within rounding of where the difference
        allowed ends, and where what one time adds is no larger than that difference: one number of
        times may then miss and a larger one fit. So the range from 0 to ``limit`` is halved until
        one number is left: the middle, the higher of two, is kept where it fits, and it and all
        above it are dropped where it does not. A second library so comes to the same number. The
        answer always fits, and may be less than the most, but is at least ``least``, the fewest times of the batch, where that fits."""
        fits = BatchAmounts.fits
        rounds = [
            place.take is not None and place.put is not None and place.standing.limits.kind == "real" for place in places
        ]
        rounded = [place for place, is_ in zip(places, rounds) if is_]
        # What is taken from such a place bounds the times as at any other.
        most = BatchAmounts._most(
            [place.model_copy(update={"put": None}) if is_ else place for place, is_ in zip(places, rounds)], limit,
        )
        if not rounded:
            return most
        low, high = 0, limit
        while low < high:
            middle = high - (high - low) // 2
            if middle <= most and all(fits(place, middle) for place in rounded):
                low = middle
            else:
                high = middle - 1
        return least if low < least <= most and all(fits(place, least) for place in rounded) else low

    @staticmethod
    def _most(places: Iterable[BatchAmountsAt], limit: int) -> int:
        """``most_times`` at ``places`` where a firing of more times never fits where one of fewer
        does not. The smallest number that a division gives (``_about``) is tried, and the one
        above it or below it: past 2**53, where a real holds no longer every whole number, the
        division may be further out, and the step to the next number tried is then doubled each
        time and what is left halved."""
        judged = tuple(places)

        def fits(times: int) -> bool:
            return all(BatchAmounts.fits(place, times) for place in judged)

        if limit < 1 or not fits(1):
            return 0
        about = max(min([limit, *(BatchAmounts._about(place, limit) for place in judged)]), 1)
        low, high, step = 1, limit + 1, 1  # ``low`` fits, and ``high`` does not or is past the limit
        if about == 1 or fits(about):
            low = about
            while low + 1 < high:
                above = min(low + step, limit)
                if not fits(above):
                    high = above
                    break
                low, step = above, step * 2
        else:
            high = about
            while low < high - step:
                if fits(high - step):
                    low = high - step
                    break
                high, step = high - step, step * 2
        while low + 1 < high:
            middle = (low + high) // 2
            if fits(middle):
                low = middle
            else:
                high = middle
        return low

    @staticmethod
    def _about(place: BatchAmountsAt, limit: int) -> int:
        """About the most times, up to ``limit``, that a firing fits at ``place``: what each limit
        leaves there, and the difference allowed besides where it helps, divided by what one time takes
        from it, the smallest."""
        standing, take, put = place.standing, place.take, place.put
        zero = QuantityKinds.zero(standing.limits.kind)
        # What is left, what one time takes of it, the limit it is left by and the amount judged.
        ratios: list[tuple[Quantity, Quantity, Quantity, Quantity]] = []
        if take is not None:
            floors = [floor for floor in (standing.limits.minimum, standing.reading, place.read) if floor is not None]
            ratios.append((QuantityLevels.above(standing, max(floors)), take, max(floors), take))
            if place.at_least is not None:
                over = QuantityJudging.surveyed(standing, None, place.read) - place.at_least
                ratios.append((over, take, place.at_least, place.at_least))
        if put is not None and put > (take or zero):
            beyond = put - (take or zero)
            ratios.append((QuantityLevels.room(standing), beyond, standing.limits.capacity or zero, beyond))
            if take is not None:  # the whole put is within the range, which the room holds a put alone to
                ratios.append((QuantityKinds.highest(standing.limits.kind), put, zero, put))
        found = [limit]
        for left, each, by, amount in ratios:
            if standing.limits.kind == "whole":
                found.append(int(left // each))
            else:
                numbers = (left, standing.amount, standing.out, standing.coming, by)
                allowed = QuantityComparing.allowed(standing.limits, numbers)
                times = (left + (allowed if amount > allowed else zero)) / each
                found.append(limit if times >= limit else int(times))
        return min(found)


class NamedAmountAt(BaseModel):
    """A place at which arcs of one transition name one amount: its ``standing`` as the
    transition's own fixed amounts there leave it (``QuantityLevels.as_own_arcs_leave``), but
    for a ``fixed_take`` beside a put that names it, given here and still in the standing; and
    whether an arc that ``takes`` and one that ``puts`` name it there. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    standing: QuantityStanding
    takes: bool = False
    puts: bool = False
    fixed_take: Optional[Quantity] = None


class NamedAmounts:
    """Functions of "as much as fits", the standard binding function that gives a named
    amount."""

    @staticmethod
    def contradiction(places: tuple[NamedAmountAt, ...], least: Any = 0, most: Any = None) -> Optional[str]:
        """The first contradiction in what "as much as fits" is given, in words, or ``None``.
        The places its arcs reach are of one kind. Its least, 0 or more, and its most, above
        0, are numbers of that kind, the least no more than the most. No most is needed where
        a place bounds the amount: one it is taken from, or one with a capacity that it is
        put into and not taken from."""
        if not any(place.takes or place.puts for place in places):
            return "as much as fits is given no arc that names its amount"
        kinds = {place.standing.limits.kind for place in places}
        if len(kinds) > 1:
            return "as much as fits is given a whole place and a real one for one amount"
        kind = kinds.pop()
        found = QuantityKinds.contradiction(kind, least, "the least of as much as fits")
        if found is None and most is not None:
            found = QuantityKinds.contradiction(kind, most, "the most of as much as fits")
        if found is not None:
            return found
        text = QuantityKinds.text
        if least < 0:
            return f"the least of as much as fits is {text(kind, least)}: it is 0 or more"
        if most is None:
            bounded = any(place.takes or (place.puts and place.standing.limits.capacity is not None) for place in places)
            return None if bounded else "as much as fits is given no most, and no place bounds its amount"
        if most <= 0:
            return f"the most of as much as fits is {text(kind, most)}: it is above 0"
        if least > most:
            return f"the least of as much as fits, {text(kind, least)}, is above its most, {text(kind, most)}"
        return None

    @staticmethod
    def as_much_as_fits(
        places: tuple[NamedAmountAt, ...], least: Quantity = 0, most: Optional[Quantity] = None,
    ) -> Optional[Quantity]:
        """The largest amount that fits at every arc naming it, a put beside a take by what it adds
        beyond that take, up to its ``most``, or ``None``, that nothing can move, where that is
        below its ``least``. An arc that takes bounds it by what is available, and one that puts by
        the room, with its firing's fixed take there (``_most_put``); one that puts back into a place
        the amount is taken from sets no bound, since the put less the take is 0. Where the smallest
        bound is still held back beside a fixed take, what it adds there too small to change the
        number, it is that take, the largest of several, asked again until every put beside one fits.
        Where what is then left is too small to change the number of any place with no fixed take, the
        answer is 0, and with a least above 0 nothing can move. A fixed put beside a named take may still not
        fit, and is judged as every amount is. The least is judged at the place whose figure bounds
        the amount, the first where two bound it alike, as a take or a put of the least is judged
        there, and the answer is that figure itself. What contradicts itself is a ``ValueError``
        (``contradiction``)."""
        found = NamedAmounts.contradiction(places, least, most)
        if found is not None:
            raise ValueError(found)
        kind = places[0].standing.limits.kind
        bounds: list[tuple[Quantity, Optional[NamedAmountAt]]] = []
        for place in places:
            if place.takes:
                bounds.append((QuantityLevels.available(place.standing), place))
            elif place.puts:
                bounds.append((NamedAmounts._most_put(place), place))
        if most is not None:
            bounds.append((QuantityKinds.settled(kind, most), None))
        fits, by = min(bounds, key=lambda bound: bound[0])
        beside = [(place, place.fixed_take) for place in places if place.fixed_take is not None]
        while held := [(take, place) for place, take in beside if QuantityJudging.put(place.standing, fits, take)]:
            fits, by = max(held, key=lambda bound: bound[0])
        if any(
            QuantityComparing.too_small(place.standing.number, -fits if place.takes else fits)
            for place in places if (place.takes or place.puts) and place.fixed_take is None
        ):
            return QuantityKinds.zero(kind) if least <= 0 else None
        if least <= fits or by is None:
            return fits
        if by.takes:
            judged = QuantityJudging.take(by.standing, least)
        else:
            judged = QuantityJudging.put(by.standing, least, by.fixed_take)
        return None if judged else fits

    @staticmethod
    def _most_put(place: NamedAmountAt) -> Quantity:
        """The most that may be put at ``place``: the room and the ``fixed_take`` there, one
        addition, or the number a step below that where, less the take, it is more than the room; or
        the take alone where that is still held back, what it adds too small to change the number."""
        kind, room, take = place.standing.limits.kind, QuantityLevels.room(place.standing), place.fixed_take
        if take is None:
            return room
        most = QuantityKinds.within(kind, room + take)
        if kind != "whole" and most - take > room:
            most = math.nextafter(most, 0.0)
        return take if QuantityJudging.put(place.standing, most, take) else most


class QuantityRefusal(BaseModel):
    """One reason a write is refused: ``reason``, its code; ``asked``, the figure that
    does not fit; and ``had``, the figure it was compared with, each as the function of
    ``QuantityWrites`` that answers it says. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    reason: Literal["within_tolerance", "place_full", "below_minimum", "amount_being_read"]
    asked: Quantity
    had: Quantity


class QuantityWrite(BaseModel):
    """The outcome of a write from outside: ``number``, what the place then keeps, or
    ``None`` where the write is refused whole; and ``refused``, every reason it is, those
    of the place's own limits first. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    number: Optional[Quantity]
    refused: tuple[QuantityRefusal, ...] = ()


class QuantityNumbers:
    """Functions of the number a place keeps, as landed work leaves it."""

    @staticmethod
    def at_rest(
        limits: QuantityLimits, number: Quantity, summed: tuple[Quantity, ...], moves: tuple[Quantity, ...] = (),
        taken_from: bool = False,
    ) -> Quantity:
        """``number``, a sum of the numbers ``summed``, the first of them the one the place kept, or
        one a set gives, that ends at the place's number, within the place's limits: one that has
        passed a limit is at the limit. It is lifted to the minimum only where an amount was
        ``taken_from`` the place, since a place may stand below its minimum. At a real place what
        then ends the same amount as the minimum, or as the capacity, on either side, is at that
        limit: what is allowed goes by the numbers summed and that limit. But it is so only where
        each of ``moves``, what is added there, below 0 for what is taken, none for a set, moved the
        number towards that limit and is more than what is allowed, so that no amount is lost at a
        limit again and again; and what is the same amount as both limits only where it has passed
        one, and then at that one. What ends elsewhere is not rounded."""
        minimum, capacity = limits.minimum, limits.capacity
        capped = min(number, QuantityLevels.top(limits))
        kept = max(capped, minimum) if taken_from else QuantityKinds.within(limits.kind, capped)
        if limits.kind == "whole" or kept == minimum or kept == capacity:
            return kept
        near = [
            limit for limit in ((minimum,) if capacity is None else (minimum, capacity))
            if QuantityComparing.same(limits, kept, limit, (*summed, limit))
        ]
        if not near or (len(near) == 2 and kept > minimum):
            return kept  # elsewhere, or the same amount as both and past neither
        limit = near[0]  # of two the minimum, which a number still below it has passed
        allowed, first = QuantityComparing.allowed(limits, (*summed, limit)), summed[0]
        towards = [move > allowed if first < limit else first > limit and -move > allowed for move in moves]
        return limit if all(towards) else kept

    @staticmethod
    def landed(
        limits: QuantityLimits, number: Quantity, hold: QuantityHold, put: Optional[Quantity] = None,
    ) -> Quantity:
        """The number once the firing of ``hold`` lands and gives ``put`` there: less its take
        and then plus the put. What it took before a set is no longer in the number, so it only
        adds its put. A firing that puts back what it took, or more by too little to change the
        number (``QuantityComparing.too_small``), or moves nothing, one that only reads there for
        one, does not touch it."""
        kind = limits.kind
        zero = QuantityKinds.zero(kind)
        take = zero if hold.before_set else hold.take
        put = zero if put is None else put
        beyond = QuantityJudging.beyond(kind, put, take)
        if take == put or (beyond > 0 and QuantityComparing.too_small(number, beyond)):
            return number
        left = QuantityKinds.step(kind, number - take)
        return QuantityNumbers.at_rest(limits, left + put, (number, take, put), (beyond,), take > 0)

    @staticmethod
    def failed(limits: QuantityLimits, number: Quantity, hold: QuantityHold) -> Quantity:
        """The number once the firing of ``hold`` fails: untouched, but for what it took before
        a set, which comes back, added."""
        if not hold.before_set or not hold.take:
            return number
        return QuantityNumbers.at_rest(limits, number + hold.take, (number, hold.take), (hold.take,))

    @staticmethod
    def saved(limits: QuantityLimits, number: Quantity, holds: Iterable[QuantityHold]) -> Quantity:
        """The number a save writes: the number, with the total of what was taken before a set
        added, and so the exact number where there was no set. Each amount it adds is what one
        firing had taken."""
        before = [hold for hold in holds if hold.before_set and hold.take]
        if not before:
            return number
        totals = QuantityHolds.totals(limits.kind, before)
        whole = number + totals.out
        if QuantityKinds.passed(limits.kind, whole):
            whole = QuantityKinds.doubled(number / 2 + QuantityHolds.halves(totals).out)
        return QuantityNumbers.at_rest(limits, whole, (number, totals.out), tuple(hold.take for hold in before))


class QuantityWrites:
    """Functions of a write from outside, each given the number the place keeps and what
    firings hold there. A write is refused whole, every reason told, or answers the number
    after it."""

    @staticmethod
    def contradiction(kind: QuantityKind, amount: Any) -> Optional[str]:
        """Why ``amount`` cannot be added or removed, in words, or ``None`` where it can be: a
        number of the place's kind, above 0."""
        found = QuantityKinds.contradiction(kind, amount)
        if found is None and amount <= 0:
            found = f"the amount is {QuantityKinds.text(kind, amount)}: an amount added or removed is above 0"
        return found

    @staticmethod
    def added(
        limits: QuantityLimits, number: Quantity, holds: Iterable[QuantityHold], amount: Quantity,
    ) -> QuantityWrite:
        """Adds ``amount``: ``within_tolerance`` where it is nothing there (``_nothing_there``),
        and ``place_full`` where it is more than the room, judged as a put is."""
        nothing = QuantityWrites._nothing_there(limits, number, amount, amount)
        if nothing is not None:
            return nothing
        held_back = QuantityJudging.put(QuantityLevels.standing(limits, number, holds), amount)
        if held_back:
            return QuantityWrites._refused(
                [QuantityRefusal(reason="place_full", asked=held.asked, had=held.had) for held in held_back],
            )
        return QuantityWrite(number=QuantityNumbers.at_rest(limits, number + amount, (number, amount), (amount,)))

    @staticmethod
    def removed(
        limits: QuantityLimits, number: Quantity, holds: Iterable[QuantityHold], amount: Quantity,
    ) -> QuantityWrite:
        """Removes ``amount``: ``within_tolerance`` where it is nothing there
        (``_nothing_there``), ``below_minimum`` where it is more than what is present above the minimum,
        and ``amount_being_read`` where it is more than what is present above the most that is
        being read."""
        nothing = QuantityWrites._nothing_there(limits, number, amount, -amount)
        if nothing is not None:
            return nothing
        reasons: dict[str, Any] = {"minimum": "below_minimum", "read": "amount_being_read"}
        held_back = QuantityJudging.take(QuantityLevels.standing(limits, number, holds), amount)
        if held_back:
            return QuantityWrites._refused([
                QuantityRefusal(reason=reasons[held.by], asked=held.asked, had=held.had) for held in held_back
            ])
        return QuantityWrite(
            number=QuantityNumbers.at_rest(limits, number - amount, (number, amount), (-amount,), taken_from=True),
        )

    @staticmethod
    def set_to(
        limits: QuantityLimits, number: Quantity, holds: Iterable[QuantityHold], value: Quantity,
    ) -> QuantityWrite:
        """Makes what is present ``value``, the number the place then keeps, or the limit it is
        the same amount as (``QuantityNumbers.at_rest``), what firings had taken staying
        out beside it (``QuantityHolds.as_a_set_leaves``). ``place_full`` where
        ``value``, plus what is out, plus what is coming, added in that order, passes the
        capacity: that sum was asked. ``below_minimum`` where ``value`` is less than is present,
        compared exactly, so that a place below its minimum is not set down a little at a time,
        and less than the minimum. ``amount_being_read`` while any firing reads the place. A
        ``value`` that is the same amount as what is present is set like any other: it says what
        is there, and is no amount moved."""
        standing = QuantityLevels.standing(limits, number, holds)
        minimum, top = limits.minimum, QuantityLevels.top(limits)
        whole = QuantityLevels.comes_to(standing, value)
        added = (value, standing.out, standing.coming, 0 if limits.capacity is None else limits.capacity)
        refused = []
        if not QuantityComparing.no_more(limits, whole, top, added):
            refused.append(QuantityRefusal(reason="place_full", asked=QuantityKinds.within(limits.kind, whole), had=top))
        if value < standing.amount and QuantityComparing.less(limits, value, minimum, (value, minimum)):
            refused.append(QuantityRefusal(reason="below_minimum", asked=value, had=minimum))
        if standing.reading is not None:
            refused.append(QuantityRefusal(reason="amount_being_read", asked=value, had=standing.reading))
        if refused:
            return QuantityWrites._refused(refused)
        return QuantityWrite(number=QuantityNumbers.at_rest(limits, value, (value,)))

    @staticmethod
    def _nothing_there(limits: QuantityLimits, number: Quantity, amount: Quantity, change: Quantity) -> Optional[QuantityWrite]:
        """The refusal of an ``amount`` added or removed that is nothing at a place of ``limits``
        that keeps ``number``, to which it adds ``change``; ``None`` where it is something. It is no
        more than the place's absolute tolerance, whatever stands there, and ``had`` is that
        tolerance (``QuantityComparing.nothing_words``); or it is too small to change the
        number, and ``had`` is that number (``QuantityComparing.too_small_words``). It has no
        other reason."""
        if limits.absolute_tolerance and QuantityComparing.nothing(limits, amount):
            had: Quantity = limits.absolute_tolerance
        elif QuantityComparing.too_small(number, change):
            had = number
        else:
            return None
        return QuantityWrites._refused([QuantityRefusal(reason="within_tolerance", asked=amount, had=had)])

    @staticmethod
    def _refused(reasons: list[QuantityRefusal]) -> QuantityWrite:
        return QuantityWrite(number=None, refused=tuple(reasons))
