"""Timings: when a timed transition is due.

A transition may declare a **timing** (``Transition.timing``), a ``Timing`` made by
``Timings``. A transition without one is untimed. The engine notes, after every
event of its net, whether each timed transition is enabled; its **start** is the
reading of the net's clock when it was noted enabled, set again each time it is
chosen to fire, and cleared when it is noted not enabled. Its timing is handed the
start and answers the instant it is **due**: a timed transition is firable once it
is enabled, the clock reads its due instant or later, and nothing of higher
priority in its net is firable or in flight
(``petritype.core.net_components.TimedTransitions``).

A timing is declared as a guard and a priority function are: a standard one that
carries its arguments, or a designer's function by its name.

- ``Timings.after(length)``: due at the start plus ``length``, 0 or more.
- ``Timings.every(length, anchor=...)``: due at the first point strictly after
  the start on the grid of instants a whole number of ``length`` from ``anchor``,
  1970-01-01T00:00:00Z unless given; ``length`` above 0.
- ``Timings.daily_at(time, utc_offset)``: due at the first instant strictly after
  the start at which the time of day, at that fixed offset from UTC, is ``time``,
  the text ``HH:MM`` or ``HH:MM:SS``; the offset is the text ``+HH:MM`` or
  ``-HH:MM`` and is always given. No time zone names and no time zone data: a
  schedule that follows a zone's summer time is a timing the designer writes.
- ``Timings.function(call)``: the designer's, handed the start, an aware UTC
  datetime, as its first argument and the net's parameters its other arguments
  name, answering an aware datetime.

An argument of a standard timing may be a net parameter (``Parameter``), read as
it stands when the due instant is worked out and checked then. A timing reads no
token, place or clock, keeps nothing between calls and gives the same answer for
the same start and parameters. A due instant is a whole millisecond of the net's
clock: an answer between two is taken as the later, and one before the start
means due at the start.

The same functions declare a firing's **net-time deadline**
(``Transition.net_time_deadline``): handed the instant of a firing's launch, they
answer the instant by which it must have landed
(``petritype.core.net_components.NetTimeDeadlines``).

A **wait between tries** (``Transition.wait_between_tries``) is handed the instant a
try was found failed, as its start, and the number of that try, 1 for the first, and
answers the instant the next try is due
(``petritype.core.net_components.Retries``). ``after``, ``every`` and ``daily_at``
may be one and ignore the number. Two are a wait's alone, refused as a timing or a
deadline:

- ``Timings.doubling(length)``: due at the start plus ``length`` times 2 to the
  power of the number less 1, so 1 s, 2 s, 4 s ... for a second; ``length`` above 0.
- ``Timings.wait_function(call)``: the designer's, handed the start and the number
  as its first two arguments and the net's parameters its others name.
"""

from __future__ import annotations

import datetime
import inspect
import re
from typing import Any, Callable, Mapping, Optional, Union

from pydantic import BaseModel, ConfigDict, PrivateAttr

from petritype.core.characters import Characters, JsonWords
from petritype.core.clock import EPOCH, LAST_WORDS, ClockStates, _LAST_MS, _instant
from petritype.core.filters import TIMINGS, Parameter, _listed, _named, unfit_name


__all__ = ["Timing", "Timings"]

# The standard timings, by the name ``Timing.function`` gives them.
STANDARD_TIMINGS = TIMINGS

# What each standard timing takes beside its function: the arguments it needs, and
# those it may be given.
TAKES: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "after": (frozenset({"length"}), frozenset()),
    "every": (frozenset({"length"}), frozenset({"anchor"})),
    "daily_at": (frozenset({"time", "utc_offset"}), frozenset()),
    "doubling": (frozenset({"length"}), frozenset()),
}
# The standard timings a wait between tries may be, and those only a wait may be.
WAITS_ONLY = frozenset({"doubling"})
_ARGUMENTS = ("length", "anchor", "time", "utc_offset")

_MICROSECONDS_A_DAY = 86_400_000_000
# The digits 0 to 9 alone: ``\d`` takes those of every script.
_TIME_OF_DAY = re.compile(r"([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?")
_UTC_OFFSET = re.compile(r"([+-])([0-9]{2}):([0-9]{2})")

Length = Union[datetime.timedelta, Parameter]
Instant = Union[datetime.datetime, Parameter]
Text = Union[str, Parameter]


# The units a drawing writes a length in, largest first, each in microseconds.
_UNITS = (("d", 86_400_000_000), ("h", 3_600_000_000), ("min", 60_000_000), ("s", 1_000_000), ("ms", 1_000))


def _microseconds(length: datetime.timedelta) -> int:
    """A length as whole microseconds, its exact value."""
    return length // datetime.timedelta(microseconds=1)


def _instant_microseconds(instant: datetime.datetime) -> int:
    """An aware datetime as whole microseconds since the Unix epoch, its exact value."""
    return (instant - EPOCH) // datetime.timedelta(microseconds=1)


def _up_to_ms(microseconds: int) -> int:
    """Whole microseconds since the epoch as the whole millisecond at or after them."""
    return -((-microseconds) // 1000)


def _kept(due: int, said: str) -> int:
    """``due``, whole milliseconds since the epoch, where the net's clock can keep it;
    ``ValueError`` naming ``said``, what answered it, for an instant after the last."""
    if due > _LAST_MS:
        raise ValueError(f"{said} is due after {LAST_WORDS}, the last instant a net's clock keeps")
    return due


def _checked_length(value: Any, what: str, zero: bool) -> datetime.timedelta:
    """``value`` as the length of a timing: a ``timedelta`` of 0 or more where
    ``zero``, else above 0. ``TypeError`` for anything else, ``ValueError`` for one too short."""
    if not isinstance(value, datetime.timedelta):
        raise TypeError(f"{what} is a timedelta, not {type(value).__name__}")
    if value < datetime.timedelta(0) or (not zero and value == datetime.timedelta(0)):
        bound = "0 or more" if zero else "above 0"
        raise ValueError(f"{what} is {value.total_seconds():g} seconds; it is {bound}")
    return value


def _checked_time(value: Any, what: str) -> int:
    """``value`` as a time of day, the text ``HH:MM`` or ``HH:MM:SS``, in microseconds
    since midnight."""
    if not isinstance(value, str):
        raise TypeError(f"{what} is the text HH:MM or HH:MM:SS, not {type(value).__name__}")
    found = _TIME_OF_DAY.fullmatch(value)
    hours, minutes, seconds = (int(part) if part is not None else 0 for part in found.groups()) if found else (99, 0, 0)
    if not found or hours > 23 or minutes > 59 or seconds > 59:
        raise ValueError(f"{what} is the text HH:MM or HH:MM:SS, a time of day from 00:00 to 23:59:59, not {JsonWords.of(value)}")
    return ((hours * 60 + minutes) * 60 + seconds) * 1_000_000


def _checked_offset(value: Any, what: str) -> int:
    """``value`` as an offset from UTC, the text ``+HH:MM`` or ``-HH:MM``, in
    microseconds east of UTC."""
    if not isinstance(value, str):
        raise TypeError(f"{what} is the text +HH:MM or -HH:MM, not {type(value).__name__}")
    found = _UTC_OFFSET.fullmatch(value)
    if not found or int(found.group(2)) > 23 or int(found.group(3)) > 59:
        raise ValueError(
            f"{what} is the text +HH:MM or -HH:MM, an offset from UTC of less than a day, not {JsonWords.of(value)}; a time "
            f"zone's name is no offset"
        )
    sign = -1 if found.group(1) == "-" else 1
    return sign * (int(found.group(2)) * 60 + int(found.group(3))) * 60 * 1_000_000


def _timing_asks(call: Callable[..., Any], function: str, wait: bool = False) -> tuple[str, ...]:
    """The net parameters a designer's timing asks for: the names of its arguments
    after the first, which is handed the start, or for a ``wait`` between tries after
    the first two, the second handed the number of the try. ``TypeError`` for a
    function whose arguments cannot be read, one with too few, a first argument (and
    a wait's second) that cannot be given in place, and another that cannot be given
    by name."""
    try:
        parameters = list(inspect.signature(call).parameters.values())
    except (TypeError, ValueError):
        raise TypeError(f"the timing {function!r} has arguments that cannot be read") from None
    in_place = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    handed = 2 if wait else 1
    if len(parameters) < handed or any(parameter.kind not in in_place for parameter in parameters[:handed]):
        if wait:
            raise TypeError(
                f"the wait between tries {function!r} takes, as its first two arguments, the instant the try was "
                f"found failed and the number of that try, 1 for the first"
            )
        raise TypeError(
            f"the timing {function!r} takes, as its first argument, the instant it works from: when its transition "
            f"became enabled, or, as a net-time deadline, when its firing launched"
        )
    names = []
    for parameter in parameters[handed:]:
        if parameter.kind not in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY):
            raise TypeError(
                f"the timing {function!r} has the argument {parameter.name!r}, which cannot be given by name; each "
                f"argument after the {'first two' if wait else 'first'} names a parameter of the net it asks for"
            )
        names.append(parameter.name)
    return tuple(names)


class Timing(BaseModel):
    """A transition's timing, made by ``Timings``: ``function`` names it, ``after``,
    ``every``, ``daily_at`` or ``doubling`` for a standard one, which carries its
    arguments (``length``, ``anchor``, ``time``, ``utc_offset``, each a value or a
    ``Parameter``), or the designer's name, with ``call`` the function, and
    ``takes_try_number`` for a designer's wait between tries, handed the number of
    the try beside the start (``Timings.wait_function``). Frozen.

    However it is built, a timing fits its function, as its maker makes it: a
    standard one has the arguments it needs and no other, each that is no parameter
    checked as its maker checks it, and a designer's is its function alone. Anything
    else is refused with ``TypeError`` or ``ValueError``."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    function: str
    length: Optional[Length] = None
    anchor: Optional[Instant] = None
    time: Optional[Text] = None
    utc_offset: Optional[Text] = None
    call: Optional[Callable[..., Any]] = None
    takes_try_number: bool = False

    # The parameters it asks for, read once.
    _asks: tuple[str, ...] = PrivateAttr(default=())

    def model_post_init(self, context: Any) -> None:
        why = (
            Characters.unfit_name(self.function, "a timing's function") if self.call is None
            else unfit_name(self.function, "timing", timing=True)
        )
        if why is not None:
            raise ValueError(why)
        given = {name for name in _ARGUMENTS if getattr(self, name) is not None}
        if self.takes_try_number and self.call is None:
            raise ValueError(f"only a designer's wait between tries takes the number of the try, not {self.function!r}")
        if self.call is not None:
            if given:
                raise ValueError(f"a designer's timing {self.function!r} is its function alone, with no {_listed(given)}")
            self._asks = _timing_asks(self.call, self.function, wait=self.takes_try_number)
            return
        self._check_standard(given)
        self._asks = tuple(
            argument.name for argument in (self.length, self.anchor, self.time, self.utc_offset)
            if isinstance(argument, Parameter)
        )

    def _check_standard(self, given: set[str]) -> None:
        """Refuse a standard timing whose arguments do not fit its function, and a
        function that is no standard timing's given no function to call."""
        if self.function not in TAKES:
            raise ValueError(f"{self.function!r} is no standard timing, and a designer's timing is given its function")
        needs, may = TAKES[self.function]
        said = f"timing {self.function!r}"
        if given - needs - may:
            raise ValueError(f"{said} has no {_listed(given - needs - may)}")
        if needs - given:
            raise ValueError(f"{said} needs its {_listed(needs - given)}")
        if self.length is not None and not isinstance(self.length, Parameter):
            _checked_length(self.length, f"the length of {said}", zero=self.function == "after")
        if self.anchor is not None and not isinstance(self.anchor, Parameter):
            _instant(self.anchor, f"the anchor of {said}")
        if self.time is not None and not isinstance(self.time, Parameter):
            _checked_time(self.time, f"the time of {said}")
        if self.utc_offset is not None and not isinstance(self.utc_offset, Parameter):
            _checked_offset(self.utc_offset, f"the offset from UTC of {said}")

    @property
    def asks(self) -> tuple[str, ...]:
        """The parameters of the net it asks for, by name."""
        return self._asks

    @property
    def wait_only(self) -> bool:
        """Whether it may be a wait between tries alone, never a timing or a
        net-time deadline: ``doubling``, and a designer's that takes the number of the
        try."""
        return self.function in WAITS_ONLY or self.takes_try_number

    @property
    def may_wait(self) -> bool:
        """Whether it may be a wait between tries: a standard timing, or a designer's
        that takes the number of the try (``Timings.wait_function``)."""
        return self.call is None or self.takes_try_number

    def wait_words(self) -> str:
        """The timing as a wait between tries, as the drawing writes it: ``at once``
        for after nothing, ``waits 30s``, ``waits 1s doubling``, ``waits until every
        5min``, ``waits until daily at 08:00 +01:00``, and ``waits`` and a designer's
        by its function's name; a net parameter in angle brackets, ``waits <pause>``."""
        if self.function == "after":
            if isinstance(self.length, datetime.timedelta) and self.length == datetime.timedelta(0):
                return "at once"
            return "waits " + self.words().removeprefix("after ")
        if self.function == "doubling":
            return f"waits {self.words().removeprefix('doubling from ')} doubling"
        if self.function in ("every", "daily_at"):
            return f"waits until {self.words()}"
        return f"waits {self.function}"

    def words(self) -> str:
        """The timing as the drawing writes it: ``after 30s``, ``every 5min``,
        ``every 5min from 2026-12-12T09:00:07.000Z``, ``daily at 08:00 +01:00``, a
        net parameter in angle brackets, ``after <grace>``, and a designer's timing by
        its function's name."""
        def said(argument: Any) -> str:
            if isinstance(argument, Parameter):
                return f"<{argument.name}>"
            if isinstance(argument, datetime.timedelta):
                return Timings.length_words(argument)
            if isinstance(argument, datetime.datetime):
                return ClockStates.words(argument)
            return str(argument)

        if self.function == "after":
            return f"after {said(self.length)}"
        if self.function == "every":
            anchor = "" if self.anchor is None else f" from {said(self.anchor)}"
            return f"every {said(self.length)}{anchor}"
        if self.function == "daily_at":
            return f"daily at {said(self.time)} {said(self.utc_offset)}"
        if self.function == "doubling":
            return f"doubling from {said(self.length)}"
        return self.function


class Timings:
    """The constructors of a transition's timing (``Timing``)::

        Transition("Ping", ping, timing=Timings.every(timedelta(seconds=10)), inputs=[...])
        Transition("Report", report, timing=Timings.daily_at("08:00", "+01:00"), inputs=[...])
        Transition("Chase", chase, timing=Timings.after(Parameter("grace")), inputs=[...])
        Transition("Open", open_, timing=Timings.function(next_opening), inputs=[...])

    A bad argument is refused where the timing is declared, with ``TypeError`` or
    ``ValueError``; a parameter's value is checked when it is read, and a value
    that is no such argument fails the timing (``TransitionStatus.timing_failed``).
    ``Timings.length_words`` writes a length as a drawing does: ``5min``."""

    @staticmethod
    def after(length: Length) -> Timing:
        """Due at the start plus ``length``, a ``timedelta`` of 0 or more, or a parameter."""
        if not isinstance(length, Parameter):
            _checked_length(length, "the length of Timings.after", zero=True)
        return Timing(function="after", length=length)

    @staticmethod
    def every(length: Length, anchor: Optional[Instant] = None) -> Timing:
        """Due at the first point strictly after the start on the grid of instants a
        whole number of ``length``, a ``timedelta`` above 0, from ``anchor``, an aware
        datetime, before it and after it; 1970-01-01T00:00:00Z unless given. Either
        may be a parameter."""
        if not isinstance(length, Parameter):
            _checked_length(length, "the length of Timings.every", zero=False)
        if anchor is not None and not isinstance(anchor, Parameter):
            anchor = _instant(anchor, "the anchor of Timings.every")
        return Timing(function="every", length=length, anchor=anchor)

    @staticmethod
    def daily_at(time: Text, utc_offset: Text) -> Timing:
        """Due at the first instant strictly after the start at which the time of
        day, at the offset ``utc_offset`` from UTC, the text ``+HH:MM`` or
        ``-HH:MM``, is ``time``, the text ``HH:MM`` or ``HH:MM:SS``. Either may be a
        parameter."""
        if not isinstance(time, Parameter):
            _checked_time(time, "the time of Timings.daily_at")
        if not isinstance(utc_offset, Parameter):
            _checked_offset(utc_offset, "the offset from UTC of Timings.daily_at")
        return Timing(function="daily_at", time=time, utc_offset=utc_offset)

    @staticmethod
    def function(call: Callable[..., Any], *, name: Optional[str] = None) -> Timing:
        """A designer's timing: ``call`` is handed, as its first argument, the start,
        an aware UTC datetime, and by keyword each parameter of the net its other
        arguments name, checked when the net is built; it answers the instant its
        transition is due, an aware datetime. Never the net, a token or the clock.
        Anything else answered, and raising, fail the timing. It goes by its own
        name, or by ``name`` for a lambda, a partial or a callable object, never a
        standard filter's, guard's or timing's, and is asked as a question, which
        changes no net."""
        return Timing(function=_named(call, name, "Timings.function", timing=True), call=call)

    @staticmethod
    def doubling(length: Length) -> Timing:
        """A wait between tries alone (``Transition.wait_between_tries``): due at the
        start plus ``length``, a ``timedelta`` above 0 or a parameter, times 2 to the
        power of the number of the try that failed less 1: ``length`` after the
        first, twice it after the second, and so on, with no upper bound and nothing
        random. Refused as a transition's timing or net-time deadline."""
        if not isinstance(length, Parameter):
            _checked_length(length, "the length of Timings.doubling", zero=False)
        return Timing(function="doubling", length=length)

    @staticmethod
    def wait_function(call: Callable[..., Any], *, name: Optional[str] = None) -> Timing:
        """A designer's wait between tries (``Transition.wait_between_tries``):
        ``call`` is handed, as its first two arguments, the instant the try was found
        failed, an aware UTC datetime, and the number of that try, 1 for the first,
        and by keyword each parameter of the net its other arguments name; it answers
        the instant the next try is due, an aware datetime. Named as
        ``Timings.function`` names a timing, and asked as a question. Refused as a
        transition's timing or net-time deadline."""
        return Timing(
            function=_named(call, name, "Timings.wait_function", timing=True), call=call, takes_try_number=True,
        )

    @staticmethod
    def length_words(length: datetime.timedelta) -> str:
        """A length of time as a drawing writes it, in the largest of ``d``, ``h``,
        ``min``, ``s`` and ``ms`` in which it is a whole number: ``2h``, ``5min``,
        ``90s``, ``1500ms``; zero as ``0s``; one that is no whole number of
        milliseconds in milliseconds with their fraction, ``0.5ms``. A timing's
        words, a recheck's and the drawing all write a length with it. ``TypeError``
        for anything but a ``timedelta``, ``ValueError`` for one below 0."""
        microseconds = _microseconds(_checked_length(length, "a length to write", zero=True))
        if microseconds == 0:
            return "0s"
        for unit, size in _UNITS:
            if microseconds % size == 0:
                return f"{microseconds // size}{unit}"
        whole, part = divmod(microseconds, 1000)
        return f"{whole}.{part:03d}".rstrip("0") + "ms"

    # --- working out the due instant ---

    @staticmethod
    def standard_due(
        timing: Timing, start: int, params: Mapping[str, Any], owner: str, what: str = "timing",
        try_number: Optional[int] = None,
    ) -> int:
        """The due instant of a standard ``timing`` for ``start``, both whole
        milliseconds since the Unix epoch on the net's clock, each parameter it names
        read from ``params`` and checked: ``TypeError`` or ``ValueError`` naming
        ``owner``'s timing, or what else ``what`` names (``"net-time deadline"``), for
        a value that is no such argument. ``try_number`` is the number of the try that
        failed, for a wait between tries, which ``doubling`` alone reads."""
        def read(argument: Any) -> Any:
            return params[argument.name] if isinstance(argument, Parameter) else argument

        said = f"the {what} of transition {owner!r}"
        start_us = start * 1000
        if timing.function == "after":
            length = _checked_length(read(timing.length), f"the length of {said}", zero=True)
            return _kept(_up_to_ms(start_us + _microseconds(length)), said)
        if timing.function == "doubling":
            if try_number is None:
                raise ValueError(f"{said} is 'doubling', which only a wait between tries may be")
            length = _checked_length(read(timing.length), f"the length of {said}", zero=False)
            return _kept(_up_to_ms(start_us + (_microseconds(length) << (try_number - 1))), said)
        if timing.function == "every":
            length_us = _microseconds(_checked_length(read(timing.length), f"the length of {said}", zero=False))
            anchor = read(timing.anchor)
            anchor_us = 0 if anchor is None else _instant_microseconds(_instant(anchor, f"the anchor of {said}"))
        else:
            length_us = _MICROSECONDS_A_DAY
            time = _checked_time(read(timing.time), f"the time of {said}")
            offset = _checked_offset(read(timing.utc_offset), f"the offset from UTC of {said}")
            anchor_us = time - offset
        steps = (start_us - anchor_us) // length_us + 1
        return _kept(_up_to_ms(anchor_us + steps * length_us), said)

    @staticmethod
    def answered_due(answer: Any, start: int, owner: str, function: str, what: str = "timing") -> int:
        """A designer's answer as a due instant for ``start``, whole milliseconds:
        an aware datetime, a part of a millisecond taken as the next one and an
        instant before the start taken as the start. ``ValueError`` naming the
        transition's timing, or what else ``what`` names, for anything else, ``None``
        included, and for an instant after the last a net's clock keeps."""
        said = f"the {what} of transition {owner!r}, {function!r}, answered {answer!r}"
        if not isinstance(answer, datetime.datetime) or answer.tzinfo is None or answer.utcoffset() is None:
            answers = (
                "the instant its transition is due" if what == "timing"
                else "the instant its next try is due" if what == "wait between tries"
                else "the instant by which its firing must have landed"
            )
            raise ValueError(f"{said}; a {what} answers {answers}, an aware datetime")
        due = max(start, _up_to_ms(_instant_microseconds(answer.astimezone(datetime.timezone.utc))))
        return _kept(due, f"{said}, which")
