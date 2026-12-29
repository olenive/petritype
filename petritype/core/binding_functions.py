"""The binding function: a designer's function on a transition that says what a
firing takes, before it starts (``Transition.binding_function``).

A transition's arcs declare the limits, and its binding function chooses within
them. It decides each input arc that takes it asks for as ``Candidates``: it is
handed every free token the arc's filter accepts that no arc the engine picks chose,
oldest first, with the level of the arc's place (``Level``), and answers the tokens
the arc takes, all it chooses for an arc of all and exactly the arc's number for an
arc of a number. The engine still picks the tokens of every other arc by its
search, and hands the function those it names, as a guard is handed them; an output
arc it names hands the level of its place, and a parameter its value. It answers a
dict of the tokens each arc it decides takes, by arc name, or ``None`` where nothing
can move. The engine judges that answer against every limit, the arcs' own
(``InputArc.at_least``, ``at_most``) and their places', and never cuts it: a designer who
wants it cut says so, ``BindingFunctions.cut_to_limits``.

Where arcs at quantitative places name their amounts, it gives each of these in the same
answer, handed an ``AmountArc`` for each arc there that it names.

Three standard binding functions decide arcs of all alone, choosing among their
free tokens, oldest first: ``BindingFunctions.as_much_as_fits``,
``.declaration_order`` and ``.even_shares``; the first may give a named amount instead.

What a net may declare is checked when it is built
(``NetCheck.ensure_binding_functions_are_sound``); how the function is asked is
``petritype.core.net_components.Bindings``.
"""

import inspect
import typing
from collections.abc import Iterable, Iterator, Sequence
from typing import Any, Callable, ClassVar, Generic, Mapping, Never, Optional, Self, overload

from pydantic import BaseModel, ConfigDict, Field, ModelWrapValidatorHandler, PrivateAttr, ValidationError, model_validator
from pydantic_core import InitErrorDetails

from petritype.core.filters import BINDING_FUNCTIONS, _asked, _named, unfit_name
from petritype.core.quantities import Quantity, QuantityKind, QuantityKinds, QuantityPlaces


__all__ = ["AmountArc", "BindingFunction", "BindingFunctions", "Candidates", "Level"]

# The key of the validation context through which ``BindingFunctions`` makes a
# standard binding function, which has no function to call: none is made otherwise.
_STANDARD = "petritype standard binding function"

if typing.TYPE_CHECKING:
    # The default is for a type checker, and from typing_extensions, which pydantic
    # requires: Python's typing has one from 3.13 on. When run, ``Level.__class_getitem__`` gives it.
    from typing_extensions import TypeVar
    _Q = TypeVar("_Q", bound=Quantity, default=int, covariant=True)
else:
    _Q = typing.TypeVar("_Q", bound=Quantity, covariant=True)


# What stands for a figure of a level that is left out until it is filled in.
_LEFT_OUT: Any = None


class Level(BaseModel, Generic[_Q]):
    """The level of a place, in numbers of one kind: ``Level[int]``, which plain ``Level``
    is too, in whole numbers, those of tokens at a token place; at a quantitative place
    (``QuantitativePlace``) that or ``Level[float]``, in reals, as the place's kind is. Its
    figures:

    - ``amount``, what is present;
    - ``out``, what firings reserved, in flight or between tries took from it;
    - ``coming``, the room firings reserved there beyond what they took from it, 0 at a
      place without a capacity;
    - ``minimum`` and ``capacity``, the place's own, the capacity ``None`` for none;
    - ``available``, what is present above the larger of the minimum and ``reading``;
    - ``room``, the capacity less what is present, out and coming, in that order,
      ``None`` without a capacity;
    - ``reading``, the most that is being read there, ``None`` where nothing is, and
      always at a token place, whose tokens in use are left out one by one;
    - ``absolute_tolerance`` and ``relative_tolerance``, the place's own: two amounts there
      that differ by no more than the first, plus the second times the largest number their
      comparison uses, are the same amount, for an amount asked that is larger than that
      (``QuantityComparing``). Both ``None`` in whole
      numbers. The other figures are the exact ones, not widened by them.

    ``amount``, ``minimum`` and ``capacity`` may be below 0, at a quantitative place; no
    other figure may. Minus zero is kept as zero.

    A binding function is handed it as the arcs the engine picks leave the place: what
    they take gone from ``amount``, the room it held given back, and the room the
    transition's output arcs of a fixed number reserve there counted as ``coming``. So
    ``available`` is the most the function may take there, and it may send there
    ``room`` and as many more as it takes from there itself. A frozen value.

    A designer may make one to test a binding function without a net, ``Level(...)`` in
    whole numbers and ``Level[float](...)`` in reals. Only ``amount`` is required. A figure
    left out is as at a place that declares nothing and that no firing touches, and
    ``available`` and ``room`` are then worked out from the others. A syrup tank that holds
    1.5 litres of at most 2.0, keeps 0.5 and is measured to 0.01::

        syrup = Level[float](amount=1.5, minimum=0.5, capacity=2.0, absolute_tolerance=0.01)
        assert (syrup.available, syrup.room) == (1.0, 0.5)

    Figures of the other kind, or that no place could have together, are refused with
    pydantic's ``ValidationError``, a ``ValueError``, telling every contradiction
    (``_Levels.contradictions``). One worked out is never refused."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    # The kind of its figures.
    _kind: ClassVar[QuantityKind] = "whole"

    # A figure left out is filled in before any is validated (``_Levels.filled_in``): the
    # defaults tell a type checker that it may be, and stand only in a level that is refused.
    amount: _Q
    out: _Q = Field(default=_LEFT_OUT)
    coming: _Q = Field(default=_LEFT_OUT)
    minimum: _Q = Field(default=_LEFT_OUT)
    capacity: Optional[_Q] = None
    available: _Q = Field(default=_LEFT_OUT)
    room: Optional[_Q] = None
    reading: Optional[_Q] = None
    absolute_tolerance: Optional[_Q] = None
    relative_tolerance: Optional[_Q] = None

    @model_validator(mode="wrap")
    @classmethod
    def _fills_in_what_is_left_out_and_tells_every_contradiction(
        cls, stated: Any, made: ModelWrapValidatorHandler[Self],
    ) -> Self:
        if not isinstance(stated, dict):  # a level already made, judged as it stands
            level = made(stated)
            found = _Levels.contradictions(level._kind, dict(level))
            if found:
                raise ValueError("; also, ".join(found))
            return level
        by_hand = {name: figure for name, figure in stated.items() if name != "room" or figure is not None}
        found = _Levels.contradictions(cls._kind, by_hand)
        refusal = ValueError("; also, ".join(found))
        try:
            level = made(_Levels.filled_in(cls._kind, by_hand))
        except ValidationError as error:
            if not found:
                raise
            told = InitErrorDetails(type="value_error", loc=(), input=stated, ctx={"error": refusal})
            before = typing.cast(list[InitErrorDetails], error.errors(include_url=False))
            raise ValidationError.from_exception_data(error.title, [*before, told]) from None
        if found:
            raise refusal
        return level

    if not typing.TYPE_CHECKING:
        def __class_getitem__(cls, figure: Any) -> Any:
            """``Level[int]`` is ``Level`` itself, and ``Level[float]`` its one subclass of
            reals. A type variable, ``Any`` or ``int | float`` gives a class to annotate a
            helper for either with; any other class is refused with ``TypeError``."""
            if figure is int:
                return Level
            if figure is float:
                return _RealLevel
            if isinstance(figure, type) and figure is not Any:
                raise TypeError(
                    f"there is no Level[{figure.__name__}]: a level is in whole numbers, Level[int] or plain Level, or "
                    f"in reals, Level[float]"
                )
            return super().__class_getitem__(figure)


class _RealLevel(Level):
    """What ``Level[float]`` is when run: a level in reals."""

    model_config = ConfigDict(title="Level[float]")
    _kind: ClassVar[QuantityKind] = "real"

    def __repr_name__(self) -> str:
        return "Level[float]"


_RealLevel.__name__ = "Level[float]"  # as a message and a drawing spell the type


class AmountArc(BaseModel, Generic[_Q]):
    """What a function is handed for an input arc on a quantitative place that it names: a
    guard, a priority function and the transition function alike. ``arc_amount`` is the arc's
    own number: what it takes or reads, or, of a survey, what is present once the transition's
    own take and read there have gone. ``level`` is the ``Level`` of its place, as the
    transition's own arcs there leave it: what they take gone from ``level.amount``, the room
    that held given back, what they put counted as ``coming`` and what they read among what is
    being read. ``at_least`` and ``at_most`` are the arc's own limits, the least and the most
    one firing moves through it: 0 and ``None`` where it declares none, a net parameter as it
    stands. So a guard that lets a pump run only while
    its tank keeps half::

        def half_full(water: AmountArc[float]) -> bool:
            assert water.level.capacity is not None
            return water.level.amount >= water.level.capacity / 2

    A transition function is handed the level as it stood at its firing's first moment, a
    copy: the place may have moved on by the time a long function reads it.

    A binding function is handed one for each arc there that it names, an output arc too. An
    amount that is not settled yet is ``None`` as ``arc_amount``: one it gives itself, or one left
    to the transition function. The level then leaves that out, so ``level.available`` is the
    most a take may be and ``level.room`` the most a put may be::

        def drain(water: AmountArc[float]) -> dict[str, float]:
            most = water.level.available
            return {"extent": most if water.at_most is None else min(most, water.at_most)}

    ``AmountArc[int]``, which plain ``AmountArc`` is too, is of a place of whole numbers, and
    ``AmountArc[float]`` of one of reals. A frozen value. One made by hand, to test a function
    without a net, is refused with pydantic's ``ValidationError`` where its amount and its level
    are not of its kind::

        half_full(AmountArc[float](arc_amount=0.5, level=Level[float](amount=1.5, capacity=2.0)))"""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    # The kind of its place.
    _kind: ClassVar[QuantityKind] = "whole"

    # The defaults tell a type checker what may be left out. The least is filled in as 0 of its kind.
    arc_amount: _Q = Field(default=_LEFT_OUT)
    level: Level[_Q]
    at_least: _Q = Field(default=_LEFT_OUT)
    at_most: Optional[_Q] = None

    @model_validator(mode="before")
    @classmethod
    def _fills_in_the_least(cls, stated: Any) -> Any:
        return {"at_least": QuantityKinds.zero(cls._kind), **stated} if isinstance(stated, dict) else stated

    @model_validator(mode="after")
    def _is_of_one_kind(self) -> Self:
        kind = self._kind
        said = f"an AmountArc[{'float' if kind == 'real' else 'int'}]"
        found = []
        for what, number in (("amount", self.arc_amount), ("at_least", self.at_least), ("at_most", self.at_most)):
            if number is None:
                continue
            unfit = QuantityKinds.contradiction(kind, number, f"the arc's {what}")
            if unfit is None and kind == "real" and not isinstance(number, float):
                unfit = f"the arc's {what} is {number!r}, an int, not a real, which is a float"
            if unfit is not None:
                found.append(f"{said} says that {unfit}")
        if self.level._kind != kind:
            given, right = ("Level[int]", "Level[float]") if kind == "real" else ("Level[float]", "Level[int]")
            found.append(f"{said} is given a {given}: its level is a {right}")
        if found:
            raise ValueError("; also, ".join(found))
        return self

    if not typing.TYPE_CHECKING:
        def __class_getitem__(cls, figure: Any) -> Any:
            """``AmountArc[int]`` is ``AmountArc`` itself and ``AmountArc[float]`` its one
            subclass of reals, as ``Level``'s are (``Level.__class_getitem__``)."""
            if figure is int:
                return AmountArc
            if figure is float:
                return _RealAmountArc
            if isinstance(figure, type) and figure is not Any:
                raise TypeError(
                    f"there is no AmountArc[{figure.__name__}]: an arc's amount is a whole number, AmountArc[int] or "
                    f"plain AmountArc, or a real, AmountArc[float]"
                )
            return super().__class_getitem__(figure)


class _RealAmountArc(AmountArc):
    """What ``AmountArc[float]`` is when run: of a place of reals."""

    model_config = ConfigDict(title="AmountArc[float]")
    _kind: ClassVar[QuantityKind] = "real"

    def __repr_name__(self) -> str:
        return "AmountArc[float]"


_RealAmountArc.__name__ = "AmountArc[float]"


class _Levels:
    """Functions of a place's level (``Level``)."""

    @staticmethod
    def without_minus_zero(kind: QuantityKind, stated: Mapping[str, Any]) -> dict[str, Any]:
        """The figures ``stated`` for a level of ``kind``, a real minus zero as zero, as a place
        keeps it (``QuantityKinds.settled``), and every other figure as given."""
        return {
            name: 0.0 if kind == "real" and isinstance(figure, float) and figure == 0 else figure
            for name, figure in stated.items()
        }

    @staticmethod
    def filled_in(kind: QuantityKind, stated: Mapping[str, Any]) -> dict[str, Any]:
        """The figures ``stated`` for a level of ``kind`` made by hand, with those left out:
        nothing out or coming, a minimum of 0, no capacity and no read, and the tolerances of a
        place that declares none (``QuantityPlaces.tolerances``), also for one given as ``None``; then
        ``available`` and ``room``, worked out from the others. Either stays left out where a
        figure it follows from is no number of ``kind``, for which the level is refused."""
        zero = QuantityKinds.zero(kind)
        figures = {"out": zero, "coming": zero, "minimum": zero, **_Levels.without_minus_zero(kind, stated)}
        amount, out, coming, minimum = (
            _Levels._number(kind, figures.get(name)) for name in ("amount", "out", "coming", "minimum")
        )
        reading = minimum if figures.get("reading") is None else _Levels._number(kind, figures["reading"])
        if "available" not in figures and None not in (amount, minimum, reading):
            figures["available"] = QuantityKinds.above(kind, amount, max(minimum, reading))
        capacity = _Levels._number(kind, figures.get("capacity"))
        if "room" not in figures and None not in (capacity, amount, out, coming):
            figures["room"] = QuantityKinds.room(kind, capacity, amount, out, coming)
        for name, tolerance in QuantityPlaces.tolerances(kind).items():
            if figures.get(name) is None:
                figures[name] = tolerance
        return {**dict.fromkeys(("capacity", "room", "reading")), **figures}

    @staticmethod
    def _number(kind: QuantityKind, figure: Any) -> Optional[Quantity]:
        """``figure`` as a plain number of ``kind``, or ``None`` where it is none, one past
        the range among them."""
        plain = int if kind == "whole" else float
        if isinstance(figure, bool) or not isinstance(figure, plain):
            return None
        return plain(figure) if QuantityKinds.lowest(kind) <= figure <= QuantityKinds.highest(kind) else None

    @staticmethod
    def contradictions(kind: QuantityKind, stated: Mapping[str, Any]) -> tuple[str, ...]:
        """Everything that contradicts itself among the figures ``stated`` for a level of
        ``kind``, each in words, none for a level a place could have. First the figures
        refused for themselves (``_refused_alone``), then, in this order: a capacity below the
        minimum; more present than the capacity, or else, in whole numbers, more present and
        out; anything coming without a capacity; a tolerance no place could declare, or
        two that no place of these limits could have; ``available`` other than what is present above the larger of the
        minimum and what is being read, 0 where that is less; and ``room`` other than the
        capacity less what is present, out and coming, 0 where that is less, ``None`` without
        a capacity. What is coming may be more than there is room for: it counts the most the
        transition's own output arcs may send there. In reals what is present and out may add
        up to a rounding step past the capacity, so that sum is not judged.

        A figure refused for itself, or that pydantic refuses, judges no other, and nor does
        one left out beside a name no level has, which may be that figure's, mistyped. One
        that only disagrees with another judges the rest. A reason that would follow from one
        told is left out: that present and out are over a capacity the present alone is over,
        and that the tolerances do not fit between limits that contradict each other."""
        stated = _Levels.without_minus_zero(kind, stated)
        refused = _Levels._refused_alone(kind, stated)
        found, fit = list(refused.values()), _Levels._fit_to_judge(kind, stated, refused)

        def known(*names: str) -> bool:
            return all(name in fit for name in names)

        amount, out, coming, minimum, capacity, available, room, reading, absolute, relative = (
            fit.get(name) for name, _ in _FIGURES
        )
        limits: Optional[tuple[Any, Any]] = None
        if known("minimum", "capacity") and capacity is not None:
            if capacity < minimum:
                found.append(f"a level of capacity {capacity} and minimum {minimum}: no minimum is above the capacity")
            else:
                limits = (minimum, capacity)
        if known("amount") and capacity is not None:
            if amount > capacity:
                found.append(f"a level of {amount} present is over its capacity of {capacity}")
            elif kind == "whole" and known("out") and amount + out > capacity:
                found.append(
                    f"a level of {amount} present and {out} out is over its capacity of {capacity}: a place holds both "
                    f"within it"
                )
        if known("capacity") and capacity is None and coming:
            found.append(f"a level without a capacity has {coming} coming: room is reserved under a capacity alone")
        unfit = [
            why for name, tolerance in (("absolute_tolerance", absolute), ("relative_tolerance", relative))
            if tolerance is not None
            and (why := QuantityPlaces.tolerance_contradiction(kind, name, tolerance)) is not None
        ]
        if not unfit and limits is not None and absolute is not None and relative is not None:
            why = QuantityPlaces.tolerances_contradiction(*limits, absolute, relative)
            unfit = [] if why is None else [why]
        found += [f"a level says that {why}" for why in unfit]
        if known("available", "amount", "minimum", "reading"):
            left = QuantityKinds.above(kind, amount, minimum if reading is None else max(minimum, reading))
            if available != left:
                if reading is None:
                    has, floor = f"{amount} present and minimum {minimum}", "minimum"
                else:
                    has = f"{amount} present, minimum {minimum} and {reading} being read"
                    floor = "minimum and what is being read"
                found.append(
                    f"a level of {has} has {left} available, what is present above its {floor}, not {available}"
                )
        if known("room", "capacity") and capacity is None and room is not None:
            found.append(f"a level without a capacity has a room of {room}: room is under a capacity alone")
        if known("room", "amount", "out", "coming") and capacity is not None:
            left = QuantityKinds.room(kind, capacity, amount, out, coming)
            # What is out or coming is handed as the end of the range where it is more, and the
            # room is then less than these figures leave. A tolerance may let a take bring what is
            # present at a real place below the range, and the room is then more.
            less = QuantityKinds.highest(kind) in (out, coming)
            more = kind == "real" and amount == QuantityKinds.lowest(kind)
            if room is None or (room > left and not more) or (room < left and not less):
                found.append(
                    f"a level has a room of {left}, its capacity less what is present, out and coming, not "
                    f"{'none' if room is None else room}"
                )
        return tuple(found)

    @staticmethod
    def _fit_to_judge(kind: QuantityKind, stated: Mapping[str, Any], refused: Mapping[str, str]) -> dict[str, Any]:
        """The figures that others may be judged by, by name: those ``stated`` that are
        numbers of ``kind`` and not ``refused``, or ``None`` where a level may have that; and
        those left out, as ``filled_in`` gives them, but for ``available`` and ``room``, and
        for all of them where a name stated is none of a level's."""
        names = [name for name, _ in _FIGURES]
        fit: dict[str, Any] = {}
        if all(name in names for name in stated):
            fit = {name: QuantityKinds.zero(kind) for name in ("out", "coming", "minimum")}
            fit.update(capacity=None, reading=None, **QuantityPlaces.tolerances(kind))
        for name in names:
            if name not in stated:
                continue
            if stated[name] is None and name in _TOLERANCES:
                continue  # as one left out
            number = _Levels._number(kind, stated[name])
            none = stated[name] is None and name in ("capacity", "room", "reading")
            if name not in refused and (number is not None or none):
                fit[name] = number
            else:
                fit.pop(name, None)
        return fit

    @staticmethod
    def _refused_alone(kind: QuantityKind, stated: Mapping[str, Any]) -> dict[str, str]:
        """The figures ``stated`` that are none of a level of ``kind``, whatever the others
        are, by name, each with why, in words: what is present, of the other kind than the
        level, which is then told of every other figure of that kind as well; a tolerance in
        whole numbers; then, in the order of the figures, one of the other kind, one past the
        range of its kind, or one below 0 that may not be. A figure that is no number at all
        is left to pydantic, which refuses it."""
        numbers = {
            name: stated[name] for name, _ in _FIGURES
            if isinstance(stated.get(name), (int, float)) and not isinstance(stated[name], bool)
        }
        other = {name for name, figure in numbers.items() if isinstance(figure, int) != (kind == "whole")}
        refused: dict[str, str] = {}
        if "amount" in other:
            amount = _Levels._shown(numbers["amount"])
            refused["amount"] = (
                f"a Level[int], as a plain Level is, says that what is present is {amount}: its figures are all whole "
                f"numbers, each an int; a level in reals is a Level[float]"
                if kind == "whole" else
                f"a Level[float] says that what is present is {amount}: its figures are all reals, each a float; a level "
                f"in whole numbers is a Level[int]"
            )
            numbers = {name: figure for name, figure in numbers.items() if name not in other}
        for name in _TOLERANCES if kind == "whole" else ():
            if name in numbers:
                called = "an absolute tolerance" if name == "absolute_tolerance" else "a relative tolerance"
                tolerance = _Levels._shown(numbers.pop(name))
                refused[name] = f"a level in whole numbers has {called} of {tolerance}: only one in reals may have one"
        for name, words in _FIGURES:
            if name not in numbers:
                continue
            figure = numbers[name]
            if name in other:
                of = "" if "amount" in refused or "amount" not in numbers else f" of {numbers['amount']} present"
                refused[name] = (
                    f"a level{of} says that {words} is {_Levels._shown(figure)}: its figures are of one kind, all whole "
                    f"numbers, each an int, or all reals, each a float"
                )
            elif _Levels._number(kind, figure) is None:
                refused[name] = f"a level says that {QuantityKinds.contradiction(kind, figure, words)}"
            elif figure < 0 and name not in ("amount", "minimum", "capacity"):
                refused[name] = (
                    f"a level says that {words} is {figure}: only what is present, the minimum and the capacity may be "
                    f"below 0"
                )
        return refused

    @staticmethod
    def _shown(figure: Quantity) -> str:
        """``figure`` as a message writes it, an ``int`` too long to write out by its size."""
        return QuantityKinds._shown(figure) if isinstance(figure, int) else str(figure)


# Each figure of a level, and what a message calls it.
_FIGURES = (
    ("amount", "what is present"), ("out", "what is out"), ("coming", "what is coming"), ("minimum", "the minimum"),
    ("capacity", "the capacity"), ("available", "what is available"), ("room", "the room"),
    ("reading", "what is being read"),
    ("absolute_tolerance", "the absolute tolerance"), ("relative_tolerance", "the relative tolerance"),
)
_TOLERANCES = ("absolute_tolerance", "relative_tolerance")


class Candidates[T](Sequence[T]):
    """What a binding function is handed for an arc it decides: every free token the
    arc's filter accepts, which no arc the engine picks chose, oldest first, and, as
    ``level``, the level of the arc's place (``Level``), and the arc's own limits, the fewest
    and the most tokens one firing moves through it: ``at_least``, 0 where it declares none,
    and ``at_most``, ``None`` where it declares none, a net parameter as it stands. An arc of a
    number declares neither, since it takes exactly its number. So one function may serve arcs with different limits:
    ``cases[:cases.at_most]``. A sequence that cannot be changed; the tokens are the tokens themselves, as a guard is handed them, so
    changing one is bad practice and at the designer's own risk, which a frozen token
    type rules out.

    An argument annotated ``Candidates[T]``, for the place's ``T``, is how a binding
    function asks to decide an arc that takes, of all or of a number::

        def fill(boxes: Candidates[Box], shelf: Level) -> Optional[dict[str, list[Box]]]:
            return {"boxes": list(boxes)[:shelf.room]} if shelf.room else None
    """

    __slots__ = ("_tokens", "_level", "_at_least", "_at_most")

    def __init__(self, tokens: Iterable[T], level: Level, *, at_least: int = 0, at_most: Optional[int] = None) -> None:
        self._tokens: tuple[T, ...] = tuple(tokens)
        self._level = level
        self._at_least = at_least
        self._at_most = at_most

    @property
    def level(self) -> Level:
        """The level of the arc's place, as the arcs the engine picks leave it."""
        return self._level

    @property
    def at_least(self) -> int:
        """The fewest tokens one firing moves through the arc: an answer of fewer moves
        nothing."""
        return self._at_least

    @property
    def at_most(self) -> Optional[int]:
        """The most tokens one firing moves through the arc, ``None`` for no most: an answer
        of more holds the transition back."""
        return self._at_most

    def _compared_as(self) -> tuple:
        return (self._tokens, self._level, self._at_least, self._at_most)

    @overload
    def __getitem__(self, index: int) -> T: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[T]: ...

    def __getitem__(self, index: Any) -> Any:
        return self._tokens[index]

    def __len__(self) -> int:
        return len(self._tokens)

    def __iter__(self) -> Iterator[T]:
        return iter(self._tokens)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Candidates) and self._compared_as() == other._compared_as()

    def __hash__(self) -> int:
        return hash(self._compared_as())

    def __repr__(self) -> str:
        limits = f"at_least={self._at_least!r}, at_most={self._at_most!r}"
        return f"Candidates({list(self._tokens)!r}, level={self._level!r}, {limits})"


class BindingFunction(BaseModel):
    """A transition's binding function: a designer's, made by
    ``BindingFunctions.function``, whose ``call`` is the function, or by
    ``BindingFunctions.cut_to_limits``, whose ``function`` is ``"cut_to_limits"`` and whose
    ``cuts`` is the name of the designer's function, ``call``, whose answer is cut; or a standard one,
    made by ``BindingFunctions.as_much_as_fits``, ``.declaration_order`` or
    ``.even_shares``, whose ``call`` is ``None``, worked out by the library.
    ``function`` names it, as the drawing and the wire do. A standard one's members,
    as the wire lists them: ``arcs``, the arcs of all ``declaration_order`` and
    ``even_shares`` name, as named, none meaning every one of the transition's; and
    ``arc`` of ``as_much_as_fits``. A designer's has none of them. Frozen,
    so each is read only; which arcs it decides is ``BindingFunctions.arcs_of``."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, arbitrary_types_allowed=True)

    function: str
    call: Optional[Callable[..., Any]] = None
    arcs: tuple[str, ...] = ()
    arc: Optional[str] = None
    cuts: Optional[str] = None

    # The name of the function that is asked, which a message names: a designer's whose answer
    # is cut goes by its own. The arguments it asks for, read once; and those it asks for as candidates, read
    # from its type hints when a net is first built with it (``BindingFunctions._decides``),
    # with the kind of each level it asks for, by argument.
    _own_name: str = PrivateAttr(default="")
    _asks: tuple[str, ...] = PrivateAttr(default=())
    _decides: Optional[frozenset[str]] = PrivateAttr(default=None)
    _level_kinds: dict[str, QuantityKind] = PrivateAttr(default_factory=dict)

    def model_post_init(self, context: Any) -> None:
        self._own_name = self.function if self.cuts is None else self.cuts
        if self.call is None:
            standard = context.get(_STANDARD) if isinstance(context, dict) else None
            if standard is None or self.function not in BINDING_FUNCTIONS:
                raise ValueError(
                    f"the binding function {self.function!r} has no function to call: a designer's is made by "
                    f"BindingFunctions.function(f), and a standard one by BindingFunctions.as_much_as_fits, "
                    f".declaration_order or .even_shares"
                )
            return
        if self.cuts is not None and self.function != "cut_to_limits":
            raise ValueError(
                f"the binding function {self.function!r} cuts no other: one that cuts a designer's answer is made by "
                f"BindingFunctions.cut_to_limits"
            )
        why = unfit_name(self._own_name, "binding function", binding=True)
        if why is not None:
            raise ValueError(why)
        if self.arcs or self.arc is not None:
            raise ValueError(
                f"the binding function {self._own_name!r} is a designer's, which names no arcs and no arc: they are a "
                f"standard binding function's, made by BindingFunctions.as_much_as_fits, .declaration_order or "
                f".even_shares"
            )
        self._asks = _asked(self.call, self._own_name, "binding function")

    @property
    def asks(self) -> tuple[str, ...]:
        """What it asks for, by name: a designer's, the input arcs, output arcs and
        parameters its arguments name, in their order; a standard one nothing."""
        return self._asks

    def _compared_as(self) -> tuple:
        return (self.function, self.call, self.arcs, self.arc, self.cuts)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, BindingFunction) and self._compared_as() == other._compared_as()

    def __hash__(self) -> int:
        return hash(self._compared_as())

    def __repr_args__(self):
        yield "function", self.function
        if self.call is not None:
            yield "call", self.call
        for name, value in (("arcs", self.arcs), ("arc", self.arc), ("cuts", self.cuts)):
            if value is not None and value != ():
                yield name, value


class BindingFunctions:
    """The constructors of a transition's binding function (``BindingFunction``),
    given by keyword alone::

        Transition("Merge", merge, binding_function=BindingFunctions.function(share_room), inputs=[...])
        Transition("Merge", merge, binding_function=BindingFunctions.even_shares(), inputs=[...])

    a designer's (``function``), one that cuts a designer's answer down to the arcs' limits
    (``cut_to_limits``) and the three that decide alone (``as_much_as_fits``,
    ``declaration_order``, ``even_shares``); and the reading of what it asks for, when
    a net is built with it.

    A standard binding function that decides alone decides arcs of all, never an arc of a
    number, keeps to each arc's ``at_least`` and ``at_most``, and chooses among their candidates, the free tokens, oldest first: it never waits
    for a token in use. What fits is what the engine accepts, each place's minimum
    and the room in each place with a capacity that output arcs following an arc it
    decides feed, beside what the transition's other arcs take there; an arc of all
    it leaves to the default counts there at its least. Its answer is judged as a
    designer's is, and fits by its making."""

    @staticmethod
    def function(call: Callable[..., Any], *, name: Optional[str] = None) -> BindingFunction:
        """A designer's binding function: ``call`` names, as its arguments, the input
        arcs of its transition, its output arcs and the parameters of the net it asks
        for, and each argument carries a type hint, read when the net is built. An
        input arc that takes whose argument is annotated ``Candidates[T]`` is one it
        decides: it is handed that arc's ``Candidates`` and answers the tokens the arc
        takes, exactly its number on an arc of a number. With fewer candidates than
        that number, or than an arc of all's ``at_least``, it is not asked and that
        choice has no binding, whether or not tokens in use would make up the number.
        An input arc the engine picks hands what it hands a guard, one token or a list,
        oldest first; an output arc hands the ``Level`` of its place; a parameter its
        value. It answers a dict, by the name of each arc it decides, of the tokens that
        arc takes, some of those it was handed, each once, or ``None`` where nothing can
        move. Where its transition's arcs name amounts at quantitative places,
        ``Arcs.take(..., amount="extent")``, the dict has each of these too, by its name. An
        input or output arc there hands an ``AmountArc``: its place's level and its limits. The
        answer is judged, never cut: fewer for an arc than its ``at_least`` is no
        binding, and more than its ``at_most``, both of which its ``Candidates`` tell, holds the
        transition back by that limit. It goes by its own name, or by ``name`` for one without a name of its own,
        which names one function in its net, among its filters, guards, priorities,
        selector, timings, deadlines, waits between tries, placement functions and
        binding functions; a lambda, a partial or a callable object carries no type
        hint the library reads, so it is wrapped in a function defined with ``def``. It is asked as a question,
        which changes no net, answers at once, and gives the same answer for the same
        inputs."""
        return BindingFunction(function=_named(call, name, "BindingFunctions.function", binding=True), call=call)

    @staticmethod
    def cut_to_limits(call: Callable[..., Any], *, name: Optional[str] = None) -> BindingFunction:
        """The standard binding function that asks a designer's, ``call``, given as to
        ``function``, and cuts its answer down to the ``at_most`` of each arc it decides,
        keeping the first tokens of the answer in the order ``call`` gave them. So a function
        that orders all it is handed, best first, need not look at the limits::

            def heaviest_first(cases: Candidates[Case]) -> dict[str, list[Case]]:
                return {"cases": sorted(cases, key=lambda case: -case.weight)}

            Transition("Load", load, binding_function=BindingFunctions.cut_to_limits(heaviest_first),
                       inputs=[Arcs.take("cases", "Shelf", list_of="all", at_most=5)], ...)

        ``call`` is asked once, as it would be alone, and its whole answer is judged as such an
        answer is before it is cut. Fewer for an arc than its ``at_least`` still means that
        nothing can move, and so does ``None``; the places' limits are judged on what is
        left. An amount it gives is cut down to the smallest ``at_most`` of the arcs that name it."""
        named = _named(call, name, "BindingFunctions.cut_to_limits", binding=True)
        return BindingFunction(function="cut_to_limits", call=call, cuts=named)

    @staticmethod
    def as_much_as_fits(name: str, **bounds: Never) -> BindingFunction:
        """The standard binding function that decides one arc of all, the input arc
        ``name``: it takes the most there that fits within the arc's own limits, oldest
        first, and says nothing can move where that is below its ``at_least``. Every other
        arc of all of its transition takes the default, after it. Free tokens only: it takes
        what the default takes, but never waits for a token in use.

        Or ``name`` is that of the one amount its transition's arcs name, at quantitative places
        (``Arcs.take(..., amount="extent")``): it gives the largest that fits at every arc that
        names it, no more than any of their ``at_most``, and says nothing can move where that is
        below an ``at_least``. A net in which nothing bounds the amount, or whose transition names
        another beside it, is refused when it is built.

        It has no limits of its own: ``bounds`` is there to refuse those it once had, ``least`` and ``most``."""
        made_by = "BindingFunctions.as_much_as_fits"
        if not isinstance(name, str) or not name:
            raise (ValueError if isinstance(name, str) else TypeError)(
                f"{made_by} takes the name of the arc of all it decides, a string of one character or more, not "
                f"{name!r}"
            )
        old = [each for each in ("least", "most") if each in bounds]
        if old:
            raise TypeError(
                f"{made_by} has no {' and no '.join(old)} of its own: declare the limits on the arc, "
                f"Arcs.take({name!r}, ..., list_of=\"all\", at_least=1, at_most=4)"
            )
        for other in bounds:
            raise TypeError(f"{made_by} takes no keyword {other!r}: it takes the name of the arc it decides alone")
        return BindingFunction.model_validate({"function": "as_much_as_fits", "arc": name}, context={_STANDARD: True})

    @staticmethod
    def declaration_order(*arcs: str) -> BindingFunction:
        """The standard binding function that decides the input arcs of all named,
        every one of its transition's where none is named: in the order the transition
        declares them, whatever the order they are named in, each takes as much as
        fits up to its ``at_most``, oldest first, leaving each later one its least. Nothing can move where
        one cannot take its least."""
        named = BindingFunctions._arcs_named(arcs, "BindingFunctions.declaration_order")
        return BindingFunction.model_validate(
            {"function": "declaration_order", "arcs": named}, context={_STANDARD: True},
        )

    @staticmethod
    def even_shares(*arcs: str) -> BindingFunction:
        """The standard binding function that decides the input arcs of all named,
        every one of its transition's where none is named: each first gets its least,
        then what room is left is dealt one token at a time, in the order the
        transition declares them, to each arc that can take more, its ``at_most`` not reached, until none can,
        each arc's tokens oldest first. Nothing can move where the leasts do not
        fit."""
        named = BindingFunctions._arcs_named(arcs, "BindingFunctions.even_shares")
        return BindingFunction.model_validate(
            {"function": "even_shares", "arcs": named}, context={_STANDARD: True},
        )

    @staticmethod
    def _arcs_named(arcs: tuple[Any, ...], made_by: str) -> tuple[str, ...]:
        """``arcs``, the names given to ``made_by``, each refused unless it is a name,
        and a name given twice."""
        for at, arc in enumerate(arcs):
            if not isinstance(arc, str) or not arc:
                raise (ValueError if isinstance(arc, str) else TypeError)(
                    f"{made_by} takes the names of the arcs of all it decides, each a string of one character or "
                    f"more, not {arc!r}"
                )
            if arc in arcs[:at]:
                raise ValueError(f"{made_by} names the arc {arc!r} twice; it names each arc it decides once")
        return tuple(arcs)

    @staticmethod
    def _names(binding_function: BindingFunction) -> tuple[str, ...]:
        """The arcs a standard binding function names, as named, the one arc of
        ``as_much_as_fits`` among them."""
        return binding_function.arcs if binding_function.arc is None else (binding_function.arc,)

    @staticmethod
    def _hints(binding_function: BindingFunction, said: str) -> dict[str, Any]:
        """The type hint of each argument of ``binding_function``, by its name, ``said``
        naming the function in a refusal. ``ValueError`` for a ``functools.partial`` or
        a callable object, whose hints the library does not read; for hints that
        cannot be read; and for an argument that carries none."""
        call = binding_function.call
        assert call is not None
        if not (inspect.isfunction(call) or inspect.ismethod(call)):
            raise ValueError(
                f"{said} is a functools.partial or a callable object, whose arguments carry no type hint the library "
                f"reads; each argument of a binding function carries a type hint, which says whether the function "
                f"decides that arc. Wrap it in a function defined with def, each argument with its hint"
            )
        try:
            hints = typing.get_type_hints(call, include_extras=True)
        except Exception as error:
            raise ValueError(
                f"the type hints of {said} cannot be read: {type(error).__name__}: {error}. Each argument of a binding "
                f"function carries a type hint the library reads, which says whether the function decides that arc"
            ) from None
        for name in binding_function.asks:
            if name not in hints:
                raise ValueError(
                    f"argument {name!r} of {said} carries no type hint; each argument of a binding function carries "
                    f"one, read when the net is built: Candidates[T] for an arc the function decides, the "
                    f"arc's own type for an arc the engine picks, Level for an output arc, the parameter's type for a "
                    f"parameter"
                )
        return {name: hints[name] for name in binding_function.asks}

    @staticmethod
    def _looked_through(hint: Any) -> Any:
        """``hint``, an argument's type hint, without the type aliases and ``Annotated``
        around it."""
        while True:
            if isinstance(hint, typing.TypeAliasType):
                hint = hint.__value__
            elif typing.get_origin(hint) is typing.Annotated:
                hint = typing.get_args(hint)[0]
            else:
                return hint

    @staticmethod
    def _asks_for_candidates(hint: Any) -> bool:
        """Whether ``hint``, an argument's type hint, is ``Candidates``, given its
        type or not (``_looked_through``)."""
        hint = BindingFunctions._looked_through(hint)
        return hint is Candidates or typing.get_origin(hint) is Candidates

    @staticmethod
    def _level_kind(hint: Any) -> Optional[QuantityKind]:
        """The kind of level ``hint``, an argument's type hint, asks for: ``"whole"`` for
        ``Level`` and ``Level[int]``, ``"real"`` for ``Level[float]`` (``_looked_through``);
        ``None`` for any other hint, one for a level of either kind among them."""
        hint = BindingFunctions._looked_through(hint)
        return hint._kind if hint is Level or hint is _RealLevel else None

    @staticmethod
    def _amount_arc_kind(hint: Any) -> Optional[QuantityKind]:
        """The kind of ``AmountArc`` ``hint``, an argument's type hint, asks for, as
        ``_level_kind`` says that of a level; ``None`` for any other hint."""
        hint = BindingFunctions._looked_through(hint)
        return hint._kind if hint is AmountArc or hint is _RealAmountArc else None

    @staticmethod
    def _is_amount_arc(hint: Any) -> bool:
        """Whether ``hint``, an argument's type hint, is an ``AmountArc`` of either kind."""
        hint = BindingFunctions._looked_through(hint)
        return isinstance(hint, type) and issubclass(hint, AmountArc)

    @staticmethod
    def arcs_of(transition: Any) -> tuple[str, ...]:
        """The input arcs of ``transition`` its binding function decides, whose tokens
        it chooses, by name, in the order the transition declares them; none without
        one. A designer's decides each it asks for as ``Candidates``, read from its
        type hints, which a net that is built has read; a standard one the arcs of
        all it names, every one of the transition's where it names none. The wire
        marks each ``chosen_by``, and the drawing writes ``chosen`` at each."""
        binding_function = transition.binding_function
        if binding_function is None:
            return ()
        if binding_function.call is None:
            named = BindingFunctions._names(binding_function)
            return tuple(
                arc.name for arc in transition.inputs
                if ((arc.name in named) if named else (arc.does == "take" and arc.list_of == "all"))
            )
        decides = BindingFunctions._decides(
            binding_function, f"the binding function {binding_function._own_name!r} of transition {transition.name!r}",
        )
        return tuple(arc.name for arc in transition.inputs if arc.name in decides)

    @staticmethod
    def _decides(binding_function: BindingFunction, said: str) -> frozenset[str]:
        """The arguments of ``binding_function`` annotated ``Candidates``: the arcs it
        decides, by name. Read from its type hints once (``_hints``), when a net is
        first built with it, and kept with it, as the kinds of the levels it asks for are
        (``_level_kinds``); ``said`` names it in a refusal."""
        assert binding_function.call is not None, "a standard binding function's arcs are its transition's"
        found = binding_function._decides
        if found is None:
            hints = BindingFunctions._hints(binding_function, said)
            found = frozenset(name for name, hint in hints.items() if BindingFunctions._asks_for_candidates(hint))
            kinds = {name: BindingFunctions._level_kind(hint) for name, hint in hints.items()}
            binding_function._level_kinds = {name: kind for name, kind in kinds.items() if kind is not None}
            binding_function._decides = found
        return found
