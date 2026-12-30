"""A net's clock, and the source of real time it reads.

A tree of nets has one clock: real, following the time of day, or simulated, with a
start, a rate and ``advance`` (``Clock``). A clock reads real time from a source
handed in with it (``RealTime``, the machine's unless another is given;
``ManualTime``, moved by hand, for a test). Every instant a net tells is read from
its clock, a whole millisecond; the real-time limit, a transition function's
duration and the pace of a run are read from the clock's source. The outermost net
holds the clock's state (``ClockState``) and every net inside it shares it
(``net_components.NetClocks``); the functions here read it, move it and wait on it
(``ClockStates``). Nothing here is global: a source and a clock are values handed
in.
"""

from __future__ import annotations

import asyncio
import datetime
import math
import threading
import time
import weakref
from dataclasses import dataclass, field
from fractions import Fraction
from typing import TYPE_CHECKING, Any, Callable, Literal, Optional

from pydantic import BaseModel, ConfigDict, PrivateAttr, field_validator, model_validator

from petritype.core.characters import JsonWords
from petritype.core.finite_numbers import FiniteNumbers

UTC = datetime.timezone.utc
EPOCH = datetime.datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = datetime.timedelta(microseconds=1)
# The last instant a net's clock keeps, 9999-12-31T23:59:59.999Z, in whole milliseconds
# since the Unix epoch: an instant on the wire has a year of four digits.
_LAST_MS = (datetime.datetime(9999, 12, 31, 23, 59, 59, 999000, tzinfo=UTC) - EPOCH) // datetime.timedelta(milliseconds=1)
LAST_WORDS = "9999-12-31T23:59:59.999Z"
# A length in seconds is a float, and a decimal fraction can be a hair off the whole
# millisecond it means (0.29 s is 289.99999999999997 ms): a length forgives this much
# before it takes a millisecond up.
_SLACK_MS = 1e-6
# The largest denominator of a fraction a rate is read as (``ClockStates.pace``).
_PACE_DENOMINATOR = 10**6

# A wait's wake: called, from any thread, when what the wait watches moves.
Wake = Callable[[], None]


def _instant(value: Any, what: str) -> datetime.datetime:
    """``value`` as an aware UTC datetime: an aware ``datetime`` is taken in UTC; a
    naive one, which names no instant, and anything else are refused."""
    if not isinstance(value, datetime.datetime):
        raise TypeError(f"{what} is an aware datetime, not {type(value).__name__}")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{what} is an aware datetime: {value!r} names no time zone, so it names no instant")
    return value.astimezone(UTC)


def _length(value: Any, what: str) -> datetime.timedelta:
    """``value`` as a length of time: a ``timedelta`` of zero or more."""
    if not isinstance(value, datetime.timedelta):
        raise TypeError(f"{what} is a timedelta, not {type(value).__name__}")
    if value < datetime.timedelta(0):
        raise ValueError(f"{what} is {value.total_seconds():g} seconds; a length of time is not negative")
    return value


class RealTime(BaseModel):
    """A source of real time: the time of day (``time_of_day``) and how much real
    time has elapsed (``elapsed``), which never goes back. ``RealTime()`` is the
    machine's, every clock's unless another is handed in. A source is handed in and
    shared, never copied: a copy of a net or of a clock reads the same source, so a
    copy of a source is the source itself. A frozen value."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    def time_of_day(self) -> datetime.datetime:
        """The time of day, an aware UTC datetime."""
        return datetime.datetime.now(UTC)

    def elapsed(self) -> float:
        """The seconds of real time passed since an origin of the source's own."""
        return time.monotonic()

    def _moves_by_itself(self) -> bool:
        """Whether the source moves with no one moving it, so that a wait on it
        sleeps; a source that does not wakes its waits when it is moved."""
        return True

    def _listen(self, wake: Wake) -> None:
        """Call ``wake`` whenever the source is moved by hand; the machine's never is."""

    def _forget(self, wake: Wake) -> None:
        """Call ``wake`` no more."""

    def __copy__(self) -> "RealTime":
        return self

    def __deepcopy__(self, memo: Optional[dict] = None) -> "RealTime":
        return self


class ManualTime(RealTime):
    """A source of real time a test moves by hand: made with a time of day to start
    at (``start``, an aware datetime), with no time passed, and moved on by
    ``move_on``, which moves both readings on by the length given. It never moves by
    itself, so a wait for a time on it sleeps no real time of its own: it wakes when
    the source is moved. Its time of day holds at the last instant a ``datetime``
    holds. Safe to move from any thread."""

    start: datetime.datetime
    _moved: datetime.timedelta = PrivateAttr(default_factory=datetime.timedelta)
    _lock: threading.Lock = PrivateAttr(default_factory=threading.Lock)
    _wakes: list[Wake] = PrivateAttr(default_factory=list)

    if TYPE_CHECKING:
        def __init__(self, start: datetime.datetime) -> None: ...
    else:
        def __init__(self, start: Any = None, **kwargs: Any) -> None:
            super().__init__(start=kwargs.pop("start", start), **kwargs)

    @field_validator("start", mode="before")
    @classmethod
    def _an_instant(cls, value: Any) -> datetime.datetime:
        return _instant(value, "the start of a ManualTime")

    def time_of_day(self) -> datetime.datetime:
        with self._lock:
            try:
                return self.start + self._moved
            except OverflowError:
                return datetime.datetime.max.replace(tzinfo=UTC)

    def elapsed(self) -> float:
        with self._lock:
            return self._moved.total_seconds()

    def move_on(self, length: datetime.timedelta) -> None:
        """Move both readings on by ``length``, a ``timedelta`` of zero or more, and
        wake every wait on the source, which looks again."""
        length = _length(length, "the length a ManualTime moves on")
        with self._lock:
            self._moved += length
            wakes = list(self._wakes)
        for wake in wakes:
            wake()

    def _moves_by_itself(self) -> bool:
        return False

    def _listen(self, wake: Wake) -> None:
        with self._lock:
            self._wakes = [*self._wakes, wake]

    def _forget(self, wake: Wake) -> None:
        with self._lock:
            self._wakes = [each for each in self._wakes if each is not wake]

    def __getstate__(self) -> dict[Any, Any]:
        """A pickle keeps the start and the time moved, not the lock or the waits."""
        state = super().__getstate__()
        state["__pydantic_private__"] = {"_moved": self._moved}
        return state

    def __setstate__(self, state: Any) -> None:
        super().__setstate__(state)
        private = {"_moved": datetime.timedelta(), **(self.__pydantic_private__ or {})}
        object.__setattr__(self, "__pydantic_private__", {**private, "_lock": threading.Lock(), "_wakes": []})


class Clock(BaseModel):
    """The clock a net and every net inside it go by, chosen when the outermost net
    is built (``NetOperations.build(..., clock=...)``) or given to it later
    (``NetOperations.set_clock``): a setting, a plain value; the net holds the
    clock's state, so two nets built from one setting have two clocks.

    - ``Clock.real()`` follows the time of day of its source. It is every net's
      clock unless another is chosen.
    - ``Clock.simulated(start, rate=0)`` starts at ``start``, an aware datetime, and
      runs at ``rate``, a finite number, 0 or more: at 0 it stands still and moves
      only by ``NetOperations.advance`` and a run given an instant, at 1 it runs at the speed of real time, at
      60 an hour a minute. ``NetOperations.set_clock_rate`` changes the rate.

    A simulated clock starts no earlier than 1970-01-01T00:00:00Z and no later than
    9999-12-31T23:59:59.999Z, the last instant a net's clock keeps. Either may name
    its source of real time (``source``); a clock that names none reads the
    machine's (``RealTime``) when a net is built with it, and, given to a net that
    has a clock (``NetOperations.set_clock``), the source of the clock it replaces.
    A reading is a whole millisecond and never goes back (``NetOperations.now``); a
    clock that moves holds at the last instant and reads no later. A frozen value."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["real", "simulated"] = "real"
    start: Optional[datetime.datetime] = None
    rate: float = 0.0
    source: Optional[RealTime] = None

    @field_validator("start", mode="before")
    @classmethod
    def _an_instant(cls, value: Any) -> Optional[datetime.datetime]:
        return None if value is None else _instant(value, "the start of a simulated clock")

    @field_validator("rate", mode="before")
    @classmethod
    def _a_rate(cls, value: Any) -> float:
        return ClockStates.rate(value)

    @model_validator(mode="after")
    def _whole(self) -> "Clock":
        if self.kind == "real" and (self.start is not None or self.rate != 0):
            raise ValueError("a real clock follows the time of day of its source: it has no start and no rate")
        if self.kind == "simulated" and self.start is None:
            raise ValueError("a simulated clock starts at an instant: give it a start")
        if self.start is not None and self.start < EPOCH:
            raise ValueError(
                f"a simulated clock starts no earlier than 1970-01-01T00:00:00Z, not at {self.start.isoformat()}"
            )
        if self.start is not None and ClockStates.after_the_last(self.start):
            raise ValueError(
                f"a simulated clock starts no later than {LAST_WORDS}, the last instant a net's clock keeps, not at "
                f"{self.start.isoformat()}"
            )
        return self

    @staticmethod
    def real(source: Optional[RealTime] = None) -> "Clock":
        """The real clock, following the time of day of ``source`` (see ``source``)."""
        return Clock(kind="real", source=source)

    @staticmethod
    def simulated(start: datetime.datetime, rate: float = 0, source: Optional[RealTime] = None) -> "Clock":
        """A simulated clock starting at ``start`` and running at ``rate``, reading real
        time from ``source`` (see ``source``)."""
        return Clock(kind="simulated", start=start, rate=rate, source=source)


class HorizonForRunsInside(BaseModel):
    """How far a run until an instant that is asked of a net inside another may move a
    clock that stands still, the horizon, which the outermost net sets (``rules/time.md``
    25): as the net is built (``NetOperations.build(..., horizon_for_runs_inside=...)``)
    or later (``NetOperations.set_horizon_for_runs_inside``).

    - ``HorizonForRunsInside.to_any_instant()``: as far as the run was asked to go. It is
      every net's unless another is chosen.
    - ``HorizonForRunsInside.up_to(instant)``: no further than ``instant``, an aware
      datetime, one between two milliseconds taken down to the one before.
    - ``HorizonForRunsInside.not_at_all()``: such a run does what is due at the clock's
      reading, and moves nothing. A horizon at or before the reading means the same.

    It bears on no advance and on no run of the outermost net. A frozen value."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["to_any_instant", "up_to", "not_at_all"] = "to_any_instant"
    instant: Optional[datetime.datetime] = None

    @field_validator("instant", mode="before")
    @classmethod
    def _an_instant(cls, value: Any) -> Optional[datetime.datetime]:
        if value is not None and not isinstance(value, datetime.datetime):
            raise ValueError(f"the instant of a horizon is an aware datetime, not {type(value).__name__}")
        return None if value is None else _instant(value, "the instant of a horizon")

    @model_validator(mode="after")
    def _whole(self) -> "HorizonForRunsInside":
        if self.kind == "up_to" and self.instant is None:
            raise ValueError("a horizon up to an instant names one: give it the instant")
        if self.kind != "up_to" and self.instant is not None:
            raise ValueError(f"a horizon {self.kind.replace('_', ' ')} has no instant")
        return self

    @staticmethod
    def to_any_instant() -> "HorizonForRunsInside":
        """The run's own instant is its only limit."""
        return HorizonForRunsInside(kind="to_any_instant")

    @staticmethod
    def up_to(instant: datetime.datetime) -> "HorizonForRunsInside":
        """No further than ``instant``."""
        return HorizonForRunsInside(kind="up_to", instant=instant)

    @staticmethod
    def not_at_all() -> "HorizonForRunsInside":
        """Such a run moves no clock."""
        return HorizonForRunsInside(kind="not_at_all")


@dataclass(eq=False)
class ClockState:
    """The clock of a tree of nets as it stands, held by the outermost net and shared
    by every net inside it (``net_components.NetClocks``): whether it is simulated,
    its source and its rate; for a simulated clock the number its rate is (``pace``),
    its exact reading, in milliseconds since the Unix epoch, at its last change
    (``base``), and its source's ``elapsed`` then, in whole microseconds
    (``base_elapsed``), so that its reading is the exact sum of what it was advanced
    and what each rate gave, however often either changed; the last reading told (``told``),
    below which no reading goes; the outermost net it belongs to (``owner``, a weak
    reference) and the nets that took it on as they entered that net's tree, by
    ``net_id`` (``members``); the wakes of the waits on it, each called when it is
    moved, its rate set or it is replaced; the runs asleep in a net that goes by it
    (``asleep``, ``firings._Waiter``), found there by a firing that comes to hold the net and by a change in its tree;
    how many transition functions of its nets, on a thread or async, have returned so far (``returns``): each
    return is counted under ``lock``, its number kept with what the function came to, and a landing reads the
    count as it begins, so that a higher number is a return while it goes on (``firings.Flights._returned_since``);
    and whether a new clock has replaced it
    (``replaced``), which ends every wait on it. A deep copy is a clock of its own
    that starts as a copy of this one (``ClockStates.copy``); a pickle keeps the
    reading and the rate."""

    simulated: bool
    source: RealTime
    rate: float = 0.0
    pace: Fraction = Fraction(0)
    base: Fraction = Fraction(0)
    base_elapsed: int = 0
    told: int = 0
    owner: Optional[weakref.ref] = None
    members: weakref.WeakValueDictionary = field(default_factory=weakref.WeakValueDictionary)
    wakes: list[Wake] = field(default_factory=list)
    asleep: list[Any] = field(default_factory=list)
    returns: int = 0
    replaced: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __deepcopy__(self, memo: Optional[dict] = None) -> "ClockState":
        return ClockStates.copy(self)

    def __getstate__(self) -> dict[str, Any]:
        with self.lock:
            exact = ClockStates.exact(self)
        return {"simulated": self.simulated, "source": self.source, "rate": self.rate, "base": exact,
                "told": self.told}

    def __setstate__(self, state: dict[str, Any]) -> None:
        fresh = ClockState(
            simulated=state["simulated"], source=state["source"], rate=state["rate"], base=state["base"],
            pace=ClockStates.pace(state["rate"]), base_elapsed=ClockStates.elapsed_us(state["source"]),
            told=state["told"],
        )
        self.__dict__.update(fresh.__dict__)


class ClockStates:
    """Functions that read, move and wait on the state of a clock (``ClockState``).
    An instant inside is a number of milliseconds since the Unix epoch: exact, a
    ``Fraction``, where the clock works it out, and whole, an int, where it is told."""

    # --- making and copying ---

    @staticmethod
    def made(setting: Clock, source: RealTime) -> ClockState:
        """The state of a clock made from ``setting``, at its start, reading the source
        ``setting`` names, or ``source`` when it names none."""
        if setting.source is not None:
            source = setting.source
        if setting.kind == "real":
            state = ClockState(simulated=False, source=source)
        else:
            assert setting.start is not None
            state = ClockState(
                simulated=True, source=source, rate=setting.rate,
                pace=ClockStates.pace(setting.rate), base=ClockStates.exact_ms(setting.start),
                base_elapsed=ClockStates.elapsed_us(source),
            )
        state.told = math.floor(ClockStates.exact(state))
        return state

    @staticmethod
    def real() -> ClockState:
        """The real clock on the machine's source: a net's until another is chosen."""
        state = ClockState(simulated=False, source=RealTime())
        state.told = math.floor(ClockStates.exact(state))
        return state

    @staticmethod
    def copy(state: ClockState) -> ClockState:
        """A clock of its own that starts as a copy of ``state``: the same kind,
        reading, rate and source, with no owner, no members and no waits."""
        with state.lock:
            exact = ClockStates.exact(state)
            return ClockState(
                simulated=state.simulated, source=state.source, rate=state.rate,
                pace=state.pace, base=exact, base_elapsed=ClockStates.elapsed_us(state.source), told=state.told,
            )

    # --- reading ---

    @staticmethod
    def exact(state: ClockState) -> Fraction:
        """The clock's reading as worked out, unheld, in exact milliseconds: a clock
        that moves holds at the last instant it keeps (``_LAST_MS``)."""
        if not state.simulated:
            exact = ClockStates.exact_ms(state.source.time_of_day())
        elif not state.pace:
            exact = state.base
        else:
            passed = ClockStates.elapsed_us(state.source) - state.base_elapsed
            exact = state.base + Fraction(state.pace.numerator * passed, state.pace.denominator * 1000)
        return min(exact, Fraction(_LAST_MS))

    @staticmethod
    def elapsed_us(source: RealTime) -> int:
        """What ``source`` reads as ``elapsed``, in whole microseconds, which it counts
        exactly however long it has run."""
        return round(source.elapsed() * 1_000_000)

    @staticmethod
    def reading(state: ClockState) -> int:
        """The clock's reading, a whole millisecond: one between two is taken down to
        the one before, and a reading never goes below the last told (the machine's
        time of day set back holds it until the machine passes it again)."""
        with state.lock:
            if state.simulated:
                now = math.floor(ClockStates.exact(state))
            else:  # the same, without the fractions
                now = (state.source.time_of_day() - EPOCH) // _MICROSECOND // 1000
            if now > state.told:
                state.told = now
            return state.told

    @staticmethod
    def now(state: ClockState) -> datetime.datetime:
        """The clock's reading as an aware UTC datetime."""
        return ClockStates.instant(ClockStates.reading(state))

    @staticmethod
    def instant(ms: int) -> datetime.datetime:
        """A whole millisecond since the Unix epoch as an aware UTC datetime."""
        return EPOCH + datetime.timedelta(milliseconds=ms)

    @staticmethod
    def words(instant: datetime.datetime) -> str:
        """An instant as the wire writes it, ISO 8601 in UTC with milliseconds:
        ``2026-12-12T09:00:00.000Z``."""
        return instant.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{instant.microsecond // 1000:03d}Z"

    @staticmethod
    def after_the_last(instant: datetime.datetime) -> bool:
        """Whether an aware datetime is after 9999-12-31T23:59:59.999Z, the last instant
        a net's clock keeps, a part of a millisecond counted."""
        return (instant - EPOCH) // _MICROSECOND > _LAST_MS * 1000

    @staticmethod
    def exact_ms(instant: datetime.datetime) -> Fraction:
        """An aware datetime as exact milliseconds since the Unix epoch."""
        return ClockStates.length_ms(instant - EPOCH)

    @staticmethod
    def length_ms(length: datetime.timedelta) -> Fraction:
        """A length of time as exact milliseconds."""
        return Fraction(length // _MICROSECOND, 1000)

    @staticmethod
    def ceil_ms(seconds: float) -> int:
        """A length in seconds as whole milliseconds, a part of one taken as the next
        one, never the one before, so that nothing worked out from it is early."""
        return math.ceil(seconds * 1000.0 - _SLACK_MS)

    @staticmethod
    def rate(value: Any) -> float:
        """``value`` as a clock's rate: a finite number, 0 or more; anything else,
        ``True`` and ``False`` included, is refused with ``ValueError``."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"a clock's rate is a number, 0 or more, not {JsonWords.of(value)}")
        if not FiniteNumbers.fits(value) or value < 0:
            raise ValueError(f"a clock's rate is a finite number, 0 or more, not {value!r}")
        return float(value)

    @staticmethod
    def pace(rate: float) -> Fraction:
        """The number a rate, a float, stands for: the fraction of a small denominator
        it is the nearest float to, ``1/3`` for ``1 / 3``, or else the decimal it is
        written as, ``0.1234567``."""
        fraction = Fraction(rate).limit_denominator(_PACE_DENOMINATOR)
        return fraction if float(fraction) == rate else Fraction(repr(rate))

    @staticmethod
    def stands_still(state: ClockState) -> bool:
        """Whether the clock stands still: a simulated clock at rate 0."""
        return state.simulated and state.rate == 0

    # --- moving ---

    @staticmethod
    def advance(state: ClockState, to: Fraction) -> int:
        """Move a simulated clock forward to ``to``, exact milliseconds, and hand back
        its reading; a ``to`` it has passed moves it nowhere. The caller has checked
        what may be refused. Wakes every wait on the clock."""
        with state.lock:
            exact = ClockStates.exact(state)
            state.base = max(to, exact)
            state.base_elapsed = ClockStates.elapsed_us(state.source)
            state.told = max(state.told, math.floor(state.base))
            told = state.told
        ClockStates._wake(state)
        return told

    @staticmethod
    def set_rate(state: ClockState, rate: float) -> None:
        """Set a simulated clock's rate, its reading the same just before and just
        after. Wakes every wait on the clock."""
        with state.lock:
            state.base = ClockStates.exact(state)
            state.base_elapsed = ClockStates.elapsed_us(state.source)
            state.rate, state.pace = rate, ClockStates.pace(rate)
        ClockStates._wake(state)

    @staticmethod
    def replace(state: ClockState) -> None:
        """``state`` is replaced by a new clock (``NetClocks.choose``): every wait on it
        ends, and looks again on the clock its net goes by now."""
        with state.lock:
            state.replaced = True
        ClockStates._wake(state)

    # --- waiting ---

    @staticmethod
    def listen(state: ClockState, wake: Wake) -> None:
        """Call ``wake`` when the clock is moved or its rate set, or its source is moved by hand."""
        with state.lock:
            state.wakes = [*state.wakes, wake]
        state.source._listen(wake)

    @staticmethod
    def forget(state: ClockState, wake: Wake) -> None:
        with state.lock:
            state.wakes = [each for each in state.wakes if each is not wake]
        state.source._forget(wake)

    @staticmethod
    def _wake(state: ClockState) -> None:
        for wake in state.wakes:
            wake()

    @staticmethod
    def _waker(loop: asyncio.AbstractEventLoop, woken: asyncio.Future) -> Wake:
        """A wake, safe from any thread, that ends ``woken`` on ``loop``."""

        def end() -> None:
            if not woken.done():
                woken.set_result(None)

        def wake() -> None:
            try:
                loop.call_soon_threadsafe(end)
            except RuntimeError:
                pass  # the loop has closed: nothing waits on it any more

        return wake

    @staticmethod
    def real_seconds_to(state: ClockState, at: int) -> Optional[float]:
        """The seconds of real time until the clock reads ``at``, as it moves now,
        worked out from its unheld reading; ``None`` for a clock that stands still,
        which no time brings there."""
        with state.lock:
            exact = ClockStates.exact(state)
        left = float((at - exact) / 1000)
        if not state.simulated:
            return max(0.0, left)
        if state.rate == 0:
            return None
        return max(0.0, left / state.rate)

    @staticmethod
    async def until_reading(state: ClockState, at: int, while_it_moves: bool = False) -> None:
        """Wait until the clock reads ``at`` or later, or until it is replaced by a new
        clock (``replace``): for the real time that takes as the clock moves now,
        looking again whenever it is moved, its rate set or its source moved by hand.
        A clock that stands still is waited on with no timer and no polling, and a
        source moved by hand with no real sleep. With ``while_it_moves`` the wait ends too
        as the clock is brought to a stand."""
        loop = asyncio.get_running_loop()
        while True:
            woken: asyncio.Future = loop.create_future()
            wake = ClockStates._waker(loop, woken)
            ClockStates.listen(state, wake)
            try:
                if state.replaced or ClockStates.reading(state) >= at or while_it_moves and ClockStates.stands_still(state):
                    return
                seconds = ClockStates.real_seconds_to(state, at)
                if seconds is not None and state.source._moves_by_itself():
                    await asyncio.wait({woken}, timeout=seconds)
                else:
                    await woken
            finally:
                ClockStates.forget(state, wake)
                if not woken.done():
                    woken.cancel()

    @staticmethod
    async def until_elapsed(source: RealTime, elapsed: float) -> None:
        """Wait until ``source`` reads ``elapsed`` or more (``RealTime.elapsed``): a
        sleep on a source that moves by itself, and on one moved by hand a wait that
        looks again each time it is moved, with no real sleep."""
        loop = asyncio.get_running_loop()
        while True:
            left = elapsed - source.elapsed()
            if left <= 0:
                return
            if source._moves_by_itself():
                await asyncio.sleep(left)
                continue
            woken: asyncio.Future = loop.create_future()
            wake = ClockStates._waker(loop, woken)
            source._listen(wake)
            try:
                if elapsed - source.elapsed() <= 0:
                    return
                await woken
            finally:
                source._forget(wake)
                if not woken.done():
                    woken.cancel()
