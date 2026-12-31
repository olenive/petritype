"""A net's firings between their two moments, and the calls that launch and land them:
``fire``, ``step``, ``wait`` and ``catch_up``, with ``until_returned``, a wake at a
transition function's return, and ``cancel_in_flight`` (``NetOperations``).

A firing has two moments, its launch and its landing (or failure). ``fire`` and ``step``
return at launch and hand back each firing as a ``Firing``. The net changes only
inside a call the program makes on it: a transition function's result, once it returns,
waits with the net and is landed by the next call on that net that lands (``wait``,
``catch_up``, another ``fire`` or ``step``, ``cancel_in_flight``, or a run), which lands
what has returned before it does anything else. A landing judges once, as it begins, which
functions have returned, in every net of its tree: one that returns while it goes on is
landed by the next (``Flights._returned_since``). No thread of the library's own lands
anything; ``until_returned`` only wakes the program. A transition function on a thread
hands its result to the net, not to an event loop, so a program may ``fire`` under one
``asyncio.run`` and ``wait`` under another; an async one is a task on the loop that was
running at its launch, and a firing whose loop closes first is cancelled, its tokens
back. A real-time limit that passes is noticed at the next such call, which fails the
firing as timed out; a transition function that asks its firing whether it was
abandoned reads it from the clock, on time (``FiringInfo.abandoned``).

The net keeps each firing in flight (``Net._live``) until it lands or fails, and nothing
after: the outcome lives with the ``Firing`` the program was handed.

**A firing reserved.** A firing of a transition that waits for its launch
(``Transition.waits_for_launch``) is chosen as any firing is, by ``fire``, ``step``, a
run, a ``Fire`` or a deep step, and asked everything a launch asks, but is reserved:
its tokens are taken and held as a launch holds them, its id given and ``Reserved``
told, and nothing of the launch happens: no thread is taken, no real-time limit starts, no
parameter is read and its transition function does not start. It waits on the net
(``Net._live``) until ``launch`` launches it, the oldest of its transition first or by its
id, while its transition is switched on, or a cancel ends it (``cancel``,
``cancel_in_flight``), switched on or off. A reservation is a state of rest: it is
not in flight, holds no lower priority back, is no firing a wait waits on, and leaves
the nets its net is inside at rest; it counts against its transition's
auto-concurrency and holds what it took and reads as a firing in flight does.

**Tries.** A firing of a transition with more than one try whose try fails, its function
failing or past its real-time limit, waits between tries (``Retries``): kept on the net
as a reservation is, ``firing_ids.next_try_ms`` set, holding its tokens and room. Every
call that lands launches the tries due in every net of its tree once it has landed, the
earliest due first (``launch_due``), and a wait waits through them on a clock that moves.

**The thread limit** applies to every way of launching (``ThreadLimits``): a net never
has more threads in use than the limit, whoever launched their firings. The threads in
use are a fact about the net, its calls on threads and those of every net inside it,
each ``1 / per_thread`` from the launch of its try until its firing lands or fails or its
try fails; each launching call is judged against the limit it states, ``threads``, or
the one in force, 16 where none was ever stated. A ``step`` launches what fits, an
unnamed ``fire`` passes over what does not fit, as a run does, and a named ``fire`` that
does not fit is refused (``WaitingForThreadError``).

**Refusals.** A named ``fire`` that cannot launch is refused with the first of these that
applies, and nothing changes: ``UnknownTransitionError``, ``FunctionStillRunningError``,
``NetHeldError``, ``NotEnabledError``, ``OutrankedError``, ``TokensBeingReadError`` or
``CarrierBusyError``, ``WaitingForThreadError``. An unnamed ``fire``, a ``step`` and a run
are refused only for the two that stop the whole net: an abandoned function that has not
returned and the net held still.
"""

from __future__ import annotations

import asyncio
import contextvars
import datetime
import functools
import logging
import math
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Iterator, Literal, NoReturn, Optional, Sequence, Union, cast

from pydantic import BaseModel, ConfigDict

from petritype.core.characters import Characters, JsonWords
from petritype.core.clock import ClockState, ClockStates, RealTime
from petritype.core.events import ArcToken, InnerFiring, LaunchValue, PathStep, TryFailed, TryLaunched
from petritype.core.net_components import (
    _ACTIVE_FIRING_IDS,
    AbandonedFunctions,
    CarrierBusyError,
    Containment,
    EnablingDegrees,
    EncapsulatedNets,
    Firable,
    FiringTokenIds,
    HeldTokens,
    KeptAnswers,
    LaterFailure,
    Member,
    NestedNets,
    Net,
    NetEvents,
    NetOperations,
    NetTimeDeadlines,
    NotEnabledError,
    OutrankedError,
    PlaceLimits,
    RealTimeLimits,
    ResultsByArc,
    Retries,
    Selection,
    Stage1Binding,
    SubnetInUseError,
    ThreadLimit,
    ThreadLimits,
    ThreadUnavailableError,
    TimedOutError,
    TimedTransitions,
    TokensBeingReadError,
    Transition,
    TransitionFailedError,
    UnknownTransitionError,
    Visit,
    WaitingForThreadError,
    WholeSubnets,
    WorkInsideTokens,
    _AmountArcs,
    _FailedTry,
    _FunctionFailed,
    _FunctionThread,
    _KeptKeys,
    _KeyFailure,
    _Refusals,
    _RunWatch,
    _Running,
    _Writers,
)

FailureKind = Literal[
    "transition_function", "placement_function", "net_function", "token_copy", "parameter_copy", "result",
    "timed_out", "deadline_passed", "cancelled",
]

_log = logging.getLogger(__name__)


class FiringOutcome(BaseModel):
    """How a firing ended (``Firing.outcome``): ``landed``, with what it
    ``produced``, each token with the output arc it went along, its place and its id,
    in the order deposited, and ``note``, the note its transition function handed back
    (``FiringInfo.note``), ``None`` when it set none; or failed, with ``kind``,
    ``"transition_function"``, ``"placement_function"``, ``"net_function"``,
    ``"token_copy"``, ``"parameter_copy"`` (which a Python net never tells),
    ``"result"``, ``"timed_out"``, ``"deadline_passed"`` or ``"cancelled"`` as its
    ``Failed`` says, and ``error``, the ``TransitionFailedError`` it failed with, which
    names the tokens put back and has the error met as its cause, and no note. A frozen
    value."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    landed: bool
    produced: tuple[ArcToken, ...] = ()
    note: Optional[str] = None
    kind: Optional[FailureKind] = None
    error: Optional[TransitionFailedError] = None


class Firing:
    """What ``fire`` and ``step`` hand back for one firing, read-only:
    its ``id`` in the net it fired in (``FiringIds``); its ``transition``'s name there;
    ``due_at``, the due instant a firing of a timed transition was chosen for;
    ``deadline_at``, its net-time deadline once it has launched; ``path``, the way down to that net from the net the call was made on, ``()`` for
    that net's own (``PathStep``); and its ``outcome`` once it has ended, ``None``
    while it is in flight. ``wait`` and ``catch_up`` take and hand back the same
    values. The net keeps nothing for a firing that has ended: a program that drops
    the handle leaves nothing behind."""

    __slots__ = (
        "_id", "_transition", "_path", "_outcome", "_flight", "_reserved_at", "_due_at", "_deadline_at", "_tries",
        "_handed_back", "__weakref__",
    )

    def __init__(
        self, firing: int, transition: str, flight: Optional["_Flight"],
        reserved_at: Optional[datetime.datetime] = None, due_at: Optional[datetime.datetime] = None,
        deadline_at: Optional[datetime.datetime] = None,
    ) -> None:
        object.__setattr__(self, "_id", firing)
        object.__setattr__(self, "_transition", transition)
        object.__setattr__(self, "_path", ())
        object.__setattr__(self, "_outcome", None)
        object.__setattr__(self, "_flight", flight)
        object.__setattr__(self, "_reserved_at", reserved_at)
        object.__setattr__(self, "_due_at", due_at)
        object.__setattr__(self, "_deadline_at", deadline_at)
        object.__setattr__(self, "_tries", 1)
        # Whether a cancel or a catch-up hands it back as ended (``Flights.hand_back``).
        object.__setattr__(self, "_handed_back", False)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("a Firing is read-only")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("a Firing is read-only")

    @property
    def id(self) -> int:
        """The firing's id in the net it fired in."""
        return self._id

    @property
    def transition(self) -> str:
        """The name of the firing's transition, in the net it fired in."""
        return self._transition

    @property
    def path(self) -> tuple[PathStep, ...]:
        """The way down to the net the firing is in, ``()`` for the net the call was made on."""
        return self._path

    @property
    def outcome(self) -> Optional[FiringOutcome]:
        """How the firing ended, or ``None`` while it is reserved, in flight or between tries."""
        return self._outcome

    @property
    def reserved(self) -> bool:
        """Whether the firing is reserved and waits for its launch (``launch``)."""
        flight = self._flight
        return flight is not None and flight.reserved and flight.firing_ids.next_try_ms is None

    @property
    def between_tries(self) -> bool:
        """Whether the firing waits between tries, a try failed and another to follow
        once it is due (``Transition.tries``, ``Retries``)."""
        flight = self._flight
        return flight is not None and flight.firing_ids.next_try_ms is not None

    @property
    def cancel_asked(self) -> bool:
        """Whether the firing's cancel was asked and it has not ended yet: it ends as
        cancelled, whichever call lands it, and launches no further try. One reserved or
        between tries in a net a firing holds waits so until the first call that lands once
        the net is let go (``cancel_in_flight``)."""
        flight = self._flight
        return flight is not None and flight.cancel_asked

    @property
    def try_number(self) -> int:
        """The number of the firing's try, 1 for its first: the one in flight, the
        last made while it is between tries, and its last once it has ended."""
        flight = self._flight
        return flight.firing_ids.try_number if flight is not None else self._tries

    @property
    def next_try_at(self) -> Optional[datetime.datetime]:
        """While the firing is between tries, the instant on its net's clock its next
        try is due; ``None`` otherwise."""
        flight = self._flight
        return flight.firing_ids.next_try_at if flight is not None else None

    @property
    def reserved_at(self) -> Optional[datetime.datetime]:
        """When the firing was reserved, on its net's clock, for a firing of a
        transition that waits for its launch; ``None`` for one launched as it was
        chosen."""
        return self._reserved_at

    @property
    def due_at(self) -> Optional[datetime.datetime]:
        """The due instant, on its net's clock, a firing of a timed transition was
        chosen for (``Transition.timing``); ``None`` for an untimed one."""
        return self._due_at

    @property
    def deadline_at(self) -> Optional[datetime.datetime]:
        """The instant on its net's clock by which the firing must have landed, worked
        out at its launch (``Transition.net_time_deadline``); ``None`` for a transition
        that declares none, for a firing reserved and not yet launched, and where the
        deadline function failed."""
        return self._deadline_at

    @property
    def ended(self) -> bool:
        """Whether the firing has landed or failed."""
        return self._outcome is not None

    def __repr__(self) -> str:
        where = f", path={self._path!r}" if self._path else ""
        if self._outcome is None:
            state = "reserved" if self.reserved else "between tries" if self.between_tries else "in flight"
        elif self._outcome.landed:
            state = "landed"
        else:
            state = f"failed ({self._outcome.kind})"
        return f"Firing(id={self._id}, transition={self._transition!r}{where}, {state})"


def _below(handle: Firing, step: PathStep) -> Firing:
    """``handle``, its path one step longer: as the net above the one it fired in names it."""
    object.__setattr__(handle, "_path", (step, *handle._path))
    return handle


# What a transition function came to: whether it returned, what it returned or raised, when it ended
# and how long it took in milliseconds, both read from the source of real time its
# firing's limit is counted on (``RealTimeLimits.elapsed``).
_Done = tuple[bool, Any, float, float]


@dataclass(eq=False)
class _Flight:
    """A firing reserved or in flight (``Flights``), kept on its net (``Net._live``)
    until it lands or fails: the net, the transition, its ids, what its transition
    function is handed, the net's places, the thread the function runs on until it is
    handed it, its ``Firing``, the task of an async function and the loop that runs it,
    whether the function has started, what it came to (``done``, set by whoever sees it
    end), the reading of its net's clock as it ended (``returned_at``) and its return's
    number among those of its tree (``nth_return``, ``ClockState.returns``), by which a
    landing leaves what returns while it goes on for the next, 0 for what no function on a
    thread or async returned, such as an inline one's or a limit's error; whether it
    counts against the thread limit, what an observer raised when told of
    its reservation or launch, whether it is reserved, waiting for its launch
    (``Flights._launch_reserved``), or between tries (``Retries``), as a firing
    reserved is, ``firing_ids.next_try_ms`` set; whether a cancel of it was asked for
    or declared (``drop``, ``cancel``): its failure as cancelled then ends no run; how
    a cancel asked of it ends it, whichever call lands it (``cancel``,
    ``Flights.ask_cancel``); whether that cancel left it in
    a net a firing held, to end at the first call that lands once that lets go
    or where the cancel was interrupted (``left``, ``Flights._ended_waiting``); whether the library cancelled its async function's task,
    not yet ended, as the firing's limit had passed or its cancel was asked
    (``stopped``), so that a cancellation the task then ends with is no failure of the
    function's own; whether what it came to is its last failure whatever tries remain
    (``last``):
    a deadline passed or a wait that failed while it was between tries; the
    failure its function came to as the firing was failed for time, told after that
    (``later``, ``_end_overdue``); and, while it is between tries, the try it last
    failed, as its ``TryFailed`` told it (``tried``), told after a deadline, a cancel or
    a token's copy that ends it there."""

    net: Net
    transition: Transition
    firing_ids: FiringTokenIds
    arguments: dict
    place_nodes: dict
    thread: Optional[_FunctionThread]
    handle: Firing
    task: Optional[asyncio.Future] = None
    loop: Optional[asyncio.AbstractEventLoop] = None
    started: bool = False
    started_at: float = 0.0
    done: Optional[_Done] = None
    returned_at: Optional[int] = None
    nth_return: int = 0
    counted: bool = False
    observer_error: Optional[Exception] = None
    reserved: bool = False
    last: bool = False
    later: Optional[LaterFailure] = None
    tried: Optional[_FailedTry] = None
    cancel: Optional[bool] = None
    left: bool = False
    stopped: bool = False

    @property
    def cancel_asked(self) -> bool:
        """Whether its cancel was asked (``Flights.ask_cancel``) and it has not ended."""
        return self.cancel is not None

    @property
    def cancelling(self) -> bool:
        """Whether a cancel of the firing was asked for or declared
        (``FiringTokenIds.cancelling``): from then its function is refused every change
        to a net, as an abandoned function is (``AbandonedFunctions.abandoned_as``)."""
        return self.firing_ids.cancelling

    @cancelling.setter
    def cancelling(self, value: bool) -> None:
        running = self.firing_ids.running
        # Under the lock a write of its function is recorded under (``CarriedWrites._record``).
        with running.lock if running is not None else nullcontext():
            self.firing_ids.cancelling = value


class _Waiter:
    """A wait at a transition function's return on a net
    (``Flights.until_returned``), kept in its ``Net._wakes``: the loop it waits on,
    the future a launch in the net or a net inside it sets so that the wait looks
    again (``Flights._look_again``), and whether a firing there that lets go of what
    it held sets it too (``let_go``, ``Flights._let_go_of_nets``). A run's is kept by the
    clock its net, ``run``, goes by as well (``ClockState.asleep``), and a firing that comes
    to hold that net sets it (``Flights._holds_now``), and, where the run would choose
    something as it wakes (``chooses``), any change in its tree (``KeptAnswers.wake_runs``)."""

    __slots__ = ("loop", "relook", "let_go", "run", "chooses")

    def __init__(
        self, loop: asyncio.AbstractEventLoop, let_go: bool = False, run: Optional[Net] = None, chooses: bool = False,
    ) -> None:
        self.loop = loop
        self.let_go = let_go
        self.run = run
        self.chooses = chooses
        self.relook: asyncio.Future = loop.create_future()


class Flights:
    """Functions over a net's firings in flight: launch, start, notice, land, wait."""

    @staticmethod
    def _launch(
        net: Net,
        transition: Transition,
        maps: tuple[dict, dict, dict],
        binding: Stage1Binding,
        priority: Optional[float] = None,
        thread_limit: Optional[ThreadLimit] = None,
    ) -> _Flight:
        """Launch a firing of ``transition`` with ``binding``: have the thread its
        transition function runs on (``ThreadLimits``), take its tokens, giving it
        its id and recording ``Launched`` (``stage_1_extract_argument_tokens_from_places``),
        hold what it reads (``HeldTokens``), keep it on the net in flight and count its
        function in the threads in use, then tell its launch. Its function is not
        started (``start``). Raises as the take does, before anything is taken: a guard,
        a filter or a copy that raises, or no thread to be had
        (``ThreadUnavailableError``, ``thread_limit`` marked refused first when a
        transition function of the net is on a thread). An async transition function
        needs a running event loop, refused with ``RuntimeError`` before anything is
        taken.

        A transition that waits for its launch is reserved instead (``_reserve``)."""
        if transition.waits_for_launch:
            return Flights._reserve(net, transition, maps, binding, priority)
        with TimedTransitions.event():
            return Flights._launch_now(net, transition, maps, binding, priority, thread_limit)

    @staticmethod
    def _launch_now(
        net: Net,
        transition: Transition,
        maps: tuple[dict, dict, dict],
        binding: Stage1Binding,
        priority: Optional[float],
        thread_limit: Optional[ThreadLimit],
    ) -> _Flight:
        """``_launch`` of a transition that does not wait for its launch, within one
        event (``TimedTransitions.event``)."""
        place_nodes, incoming, read = maps
        Flights._ensure_loop(transition)
        if priority is None:
            priority = Firable.priority(net, transition, binding)
        thread = ThreadLimits.make_sure(transition, thread_limit, net)
        firing_ids = FiringTokenIds(
            priority=priority, net=net, transition=transition.name, within=_ACTIVE_FIRING_IDS.get(),
            due_at=TimedTransitions.due_at(net, transition),
        )
        try:
            arguments = NetOperations._stage_1_extract_argument_tokens_from_places(
                transition=transition,
                transition_names_to_incoming_arcs=incoming,
                place_names_to_nodes=place_nodes,
                transition_names_to_read_arcs=read,
                firing_ids=firing_ids,
                net_params=net.params,
                binding=binding,
                net=net,
            )
        except BaseException:
            ThreadLimits.let_go(thread)
            raise
        if firing_ids.read:
            HeldTokens._hold(net, transition.name, firing_ids)
        firing = firing_ids.firing
        assert firing is not None
        flight = _Flight(
            net, transition, firing_ids, arguments, place_nodes, thread,
            Firing(firing, transition.name, None, due_at=firing_ids.due_at, deadline_at=firing_ids.deadline_at),
        )
        object.__setattr__(flight.handle, "_flight", flight)
        net._live[firing] = flight
        # In flight before its launch is told: a fresh set, so a reader on another thread sees a whole value.
        _Writers.field(net, "in_flight", net.in_flight | {transition.name})
        if net._clock.asleep:
            Flights._holds_now(flight)
        if ThreadLimits.needs_one(transition):
            flight.counted = True
            ThreadLimits.took(thread_limit, transition)
        TimedTransitions.chosen(net, transition)
        flight.observer_error = NetEvents.tell_reserved_or_launched(net, firing_ids)
        return flight

    @staticmethod
    def _ensure_loop(transition: Transition) -> None:
        """Refuse with ``RuntimeError`` the launch of an async transition function while
        no event loop runs: it is a task on the loop running at its launch."""
        if not transition._is_async:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            raise RuntimeError(
                f"transition {transition.name!r} did not launch: its transition function is a coroutine function, "
                f"which runs as a task on the event loop running at its launch, and none is running; launch it from a "
                f"coroutine"
            ) from None

    @staticmethod
    def _reserve(
        net: Net,
        transition: Transition,
        maps: tuple[dict, dict, dict],
        binding: Stage1Binding,
        priority: Optional[float] = None,
    ) -> _Flight:
        """Reserve a firing of ``transition``, which waits for its launch, with
        ``binding``: take its tokens as a launch takes them, giving it its id and
        recording ``Reserved`` (``stage_1_extract_argument_tokens_from_places``), hold
        what it reads (``HeldTokens``) and keep it on the net, reserved, then tell its
        reservation. Its priority is worked out now and holds lower transitions back
        from its launch. No thread is taken, no real-time limit starts and its transition
        function does not start (``launch``). Raises as the take does, before anything is
        taken."""
        with TimedTransitions.event():
            return Flights._reserve_now(net, transition, maps, binding, priority)

    @staticmethod
    def _reserve_now(
        net: Net,
        transition: Transition,
        maps: tuple[dict, dict, dict],
        binding: Stage1Binding,
        priority: Optional[float],
    ) -> _Flight:
        """``_reserve`` within one event (``TimedTransitions.event``)."""
        place_nodes, incoming, read = maps
        if priority is None:
            priority = Firable.priority(net, transition, binding)
        firing_ids = FiringTokenIds(
            priority=priority, net=net, transition=transition.name, within=_ACTIVE_FIRING_IDS.get(),
            due_at=TimedTransitions.due_at(net, transition),
        )
        arguments = NetOperations._stage_1_extract_argument_tokens_from_places(
            transition=transition,
            transition_names_to_incoming_arcs=incoming,
            place_names_to_nodes=place_nodes,
            transition_names_to_read_arcs=read,
            firing_ids=firing_ids,
            net_params=net.params,
            binding=binding,
            net=net,
            reserve=True,
        )
        HeldTokens._hold(net, transition.name, firing_ids)
        firing = firing_ids.firing
        assert firing is not None
        flight = _Flight(
            net, transition, firing_ids, arguments, place_nodes, None,
            Firing(firing, transition.name, None, firing_ids.reserved_at, firing_ids.due_at), reserved=True,
        )
        object.__setattr__(flight.handle, "_flight", flight)
        net._live[firing] = flight
        if net._clock.asleep:
            Flights._holds_now(flight)
        KeptAnswers.changed(net)
        TimedTransitions.chosen(net, transition)
        flight.observer_error = NetEvents.tell_reserved_or_launched(net, firing_ids)
        return flight

    @staticmethod
    def _launch_reserved(flight: _Flight, thread_limit: Optional[ThreadLimit], value: LaunchValue) -> None:
        """Launch a reserved firing, handing it ``value``: take the thread its transition
        function runs on (``ThreadLimits``), start its real-time limit
        (``RealTimeLimits``), record ``Launched``, put it in flight and count its function
        in the threads in use, then tell its launch. Its function is not started
        (``start``). Raises, the reservation left standing, for an async transition
        function with no running event loop (``RuntimeError``) and for no thread to be had
        (``ThreadUnavailableError``)."""
        with TimedTransitions.event():
            Flights._launch_reserved_now(flight, thread_limit, value)

    @staticmethod
    def _launch_reserved_now(flight: _Flight, thread_limit: Optional[ThreadLimit], value: LaunchValue) -> None:
        """``_launch_reserved`` within one event (``TimedTransitions.event``)."""
        net, transition, firing_ids = flight.net, flight.transition, flight.firing_ids
        Flights._ensure_loop(transition)
        flight.thread = ThreadLimits.make_sure(transition, thread_limit, net, firing_ids)
        flight.reserved = False
        firing_ids.launch_value = value
        firing_ids.launched_at = ClockStates.now(net._clock)
        RealTimeLimits.start(net, transition, firing_ids)
        NetTimeDeadlines.start(net, transition, firing_ids)
        object.__setattr__(flight.handle, "_deadline_at", firing_ids.deadline_at)
        NetEvents._record_launch(net, transition, firing_ids)
        # In flight before its launch is told: a fresh set, so a reader on another thread sees a whole value.
        _Writers.field(net, "in_flight", net.in_flight | {transition.name})
        if ThreadLimits.needs_one(transition):
            flight.counted = True
            ThreadLimits.took(thread_limit, transition)
        flight.observer_error = NetEvents.tell_reserved_or_launched(net, firing_ids)

    @staticmethod
    def _at_once(flight: _Flight) -> bool:
        """Whether a call that launches ``flight`` lands it before it returns: an inline
        transition function, which ran as it launched, a transition with none, and a firing whose net-time
        deadline could not be worked out, or was its launch, which failed before its
        function started (``start``)."""
        return flight.transition.inline or flight.transition.function is None or flight.firing_ids.deadline_failure is not None

    @staticmethod
    def reserved(net: Net) -> list[_Flight]:
        """The firings of ``net`` reserved, in the order reserved: a firing between
        tries is not among them (``between_tries``)."""
        return [flight for flight in net._live.values() if flight.reserved and flight.firing_ids.next_try_ms is None]

    @staticmethod
    def between_tries(net: Net) -> list[_Flight]:
        """The firings of ``net`` between tries (``Retries``), in the order first launched."""
        return [flight for flight in net._live.values() if flight.firing_ids.next_try_ms is not None]

    @staticmethod
    def in_flight(net: Net) -> list[_Flight]:
        """The firings of ``net`` in flight, launched and not ended, in the order taken."""
        return [flight for flight in net._live.values() if not flight.reserved]

    @staticmethod
    def tries_again(net: Net) -> bool:
        """Whether a firing of ``net`` itself is in flight on a try after its first."""
        return any(flight.firing_ids.try_number > 1 for flight in net._live.values() if not flight.reserved)

    @staticmethod
    def flying_inside(net: Net, firings: Iterable[Firing]) -> list[_Flight]:
        """Of ``firings``, those in flight in a net that is inside ``net`` now: neither one
        that has ended or is between tries, nor one whose net has left."""
        flights = [flight for each in firings if (flight := each._flight) is not None and flight.started]
        found = []
        for flight in flights:
            around = Containment.around(flight.net)
            while around is not None and around is not net:
                around = Containment.around(around)
            if around is net:
                found.append(flight)
        return found

    @staticmethod
    def returned_after(net: Net, instant: int) -> bool:
        """Whether a firing in flight in ``net`` or a net inside it, not landed yet, has a
        transition function that returned once the net's clock read later than
        ``instant``, in milliseconds: it was in flight as the clock came to it."""
        return any(
            flight.returned_at is not None and flight.returned_at > instant
            for each in KeptAnswers.with_firings(net) for flight in each._live.values() if flight.done is not None
        )

    @staticmethod
    def start(flight: _Flight) -> None:
        """Start the transition function of a firing ``launch`` launched: an inline one
        runs here and now, on the caller's thread, its limits judged as it lands, at once,
        as a firing of a transition with none has nothing to run and lands at once,
        and one that raises what no firing catches has its firing ended before the error
        goes on (``_end_and_raise``); an async one as a task on the running loop; any
        other on its thread. Those two
        begin a moment later, and one whose firing has ended, or run out of time, by then
        is never called (``_Running.begin``); one on a thread counts as begun all the
        same, and is abandoned. Its placement function, if any, is asked in the same
        place, right after the transition function returns without failing
        (``ResultsByArc.placed``). What it comes to is kept on the flight (``done``) for a
        call to land. An observer that raised when told of the launch does not stop it:
        the launch is whole, and the caller raises its error once the function has
        started. A reserved firing's function starts after its launch (``launch``). A
        firing whose net-time deadline could not be worked out at its launch
        (``NetTimeDeadlines``) fails here, its function not started, of kind
        ``"net_function"``, and one whose deadline was its launch as past it; either
        lands at once (``_at_once``)."""
        if flight.started or flight.reserved:
            return
        flight.started = True
        transition, firing_ids, net = flight.transition, flight.firing_ids, flight.net
        flight.started_at = RealTimeLimits.elapsed(firing_ids)
        if firing_ids.deadline_failure is not None:
            # Its deadline failed, or was its launch: it fails with that error, its function never started.
            flight.done = (False, firing_ids.deadline_failure, flight.started_at, 0.0)
            return
        if transition.inline or transition.function is None:
            # One reading of real time as it returns or raises: its end, and how long it took.
            try:
                result = NetOperations._call_inline(transition, flight.arguments, net.params, firing_ids)
                ended = RealTimeLimits.elapsed(firing_ids)
                came: _Done = (True, result, ended, (ended - flight.started_at) * 1000.0)
            except BaseException as error:
                ended = RealTimeLimits.elapsed(firing_ids)
                came = (False, error, ended, (ended - flight.started_at) * 1000.0)
            flight.done, flight.returned_at = came, ClockStates.reading(net._clock)
            if not came[0] and not isinstance(came[1], Exception):
                Flights._end_and_raise(flight, came[1])
            return
        kwargs = NetOperations._handed(transition, flight.arguments, net.params, firing_ids)
        is_async = transition._is_async
        running = _Running(on_thread=not is_async, per_thread=transition.per_thread)
        firing_ids.running = running
        Flights._look_again(net)
        active = _ACTIVE_FIRING_IDS.set(firing_ids)
        try:
            if is_async:
                loop = asyncio.get_running_loop()
                flight.loop = loop
                task = loop.create_task(Flights._call_async(running, firing_ids, transition, kwargs))
                flight.task = running.task = task
                task.add_done_callback(lambda finished: Flights._task_ended(flight, finished, running))
                return
            context = contextvars.copy_context()
        finally:
            _ACTIVE_FIRING_IDS.reset(active)
        function = transition.function
        assert function is not None

        def call() -> Any:
            return ResultsByArc.placed(transition, function(**kwargs))

        def run() -> None:
            if not running.begin(firing_ids):
                return  # its firing ended, or ran out of time, first: it is never called, and the thread lets go
            started = RealTimeLimits.elapsed(firing_ids)
            try:
                result = context.run(call)
                ended = RealTimeLimits.elapsed(firing_ids)
                outcome: _Done = (True, result, ended, (ended - started) * 1000.0)
            except BaseException as error:
                ended = RealTimeLimits.elapsed(firing_ids)
                _Refusals.note_met(error, firing_ids)
                outcome = (False, error, ended, (ended - started) * 1000.0)
            Flights._returned(flight, outcome, running)

        thread = flight.thread
        assert thread is not None
        flight.thread = None
        ThreadLimits.hand(thread, run)

    @staticmethod
    def _end_and_raise(flight: _Flight, error: BaseException) -> NoReturn:
        """An inline transition function, or its placement function, raised what no
        firing catches (``SystemExit``, ``KeyboardInterrupt``, a cancellation): its
        firing ends here, as a landing ends one whose function on a thread raised it
        (``_land``), its tokens back and ``Failed`` told, whatever tries remain; then the
        error goes on out of the call, which the program must see. What an observer
        raised as its launch, or its try's, was told, which the call would have raised
        once the launch was whole (``observer_error``), is noted on it first, then what
        one raised as the failure was told (``NetEvents.one_change``)."""
        launch_error, flight.observer_error = flight.observer_error, None
        if launch_error is not None:
            NetEvents.note_observer(error, launch_error)
        with NetEvents.one_change():
            Flights._land(flight)
            raise error

    @staticmethod
    async def _call_async(
        running: _Running, firing_ids: FiringTokenIds, transition: Transition, kwargs: dict[str, Any],
    ) -> Any:
        """An async transition function as its task runs it: called at the task's first
        step, unless its firing ended or ran out of time first (``_Running.begin``), when
        it never is. Its placement function, if any, is asked in the task as it returns
        (``ResultsByArc.placed``). As the two return or raise, the task takes the
        readings its end is judged by (``_Running.ended``), as a thread does for a
        function on it: the loop may run the task's done callback much later
        (``_task_ended``); and it keeps the cancellation that ended it, in its own words
        (``_Running.cancellation``)."""
        if not running.begin(firing_ids):
            raise asyncio.CancelledError("its firing ended, or ran out of time, before its transition function began")
        try:
            assert transition.function is not None
            return ResultsByArc.placed(transition, await transition.function(**kwargs))
        except asyncio.CancelledError as cancellation:
            running.cancellation = cancellation
            raise
        except BaseException as error:
            _Refusals.note_met(error, firing_ids)
            raise
        finally:
            net = firing_ids.net
            clock = None if net is None else net._clock  # the same while the firing is in flight (``NetClocks``)
            running.ended = (
                RealTimeLimits.elapsed(firing_ids), None if clock is None else ClockStates.reading(clock),
            )
            if clock is not None:
                with clock.lock:
                    clock.returns += 1
                    running.nth_return = clock.returns

    @staticmethod
    def _look_again(net: Net) -> None:
        """A transition function of ``net`` starts on a thread or as a task, or a firing
        of it that a run watches fails (``_told_failed``): every wait at a transition
        function's return on the net, or on a net its note says it is inside, looks
        again (``until_returned``), so that its return ends the wait too."""
        for each in (net, *Containment.noted_around(net)):
            for waiter in each._wakes:
                _Running.wake(waiter.loop, waiter.relook)

    @staticmethod
    def _let_go_of_nets(net: Net) -> None:
        """A firing of ``net``, one of whose places holds nets, has ended and let go of
        what it held: a run waiting for a net to be let go of looks again
        (``_Waiter.let_go``), kept on ``net`` or on a net its note says it is inside."""
        for each in (net, *Containment.noted_around(net)):
            for waiter in each._wakes:
                if waiter.let_go:
                    _Running.wake(waiter.loop, waiter.relook)

    @staticmethod
    def _holds_now(flight: _Flight) -> None:
        """``flight`` has just taken its tokens, reserved or launched: each run asleep in a
        net it holds by them, or at a port (``holding``), looks again, so that it wakes for
        the firing's next try and its deadline too (``rules/time.md`` 21). The runs of its
        tree are those asleep on its clock (``ClockState.asleep``)."""
        for waiter in flight.net._clock.asleep:
            if any(each is flight for each in Flights.holding(waiter.run)):
                _Running.wake(waiter.loop, waiter.relook)

    @staticmethod
    def holding(net: Net) -> list[_Flight]:
        """The firings, reserved, between tries or in flight, that hold ``net`` from
        around it: those that took or read a token carrying it, or a net it is inside
        (``HeldTokens.net_holds``), and those with an arc on a port of a subnet it is or is
        inside (``NestedNets.holding_subnet``). None for an abandoned function's, which has
        ended."""
        found = [
            flight for hold in HeldTokens.net_holds(net)
            if hold.firing_ids.firing is not None and (flight := hold.side._live.get(hold.firing_ids.firing)) is not None
        ]
        for around, place, *_first in EncapsulatedNets._held_at_ports(net):
            for _transition, _state, firing in NestedNets.holding_subnet(around, place):
                flight = None if firing is None else around._live.get(firing)
                if flight is not None and all(flight is not other for other in found):
                    found.append(flight)
        return found

    @staticmethod
    def _letting_go(net: Net) -> list[_Flight]:
        """Of the firings in flight that hold ``net`` from around it (``holding``), those that
        can land now: one whose own net another firing holds with a token lands only once
        that one has let go (``HeldTokens.lands_nothing``)."""
        return [flight for flight in Flights.holding(net) if flight.started and not HeldTokens.lands_nothing(flight.net)]

    @staticmethod
    async def until_let_go(net: Net) -> None:
        """Land, in the tree ``net`` is in, what has returned (``land_tree``) until no
        firing, nor its abandoned function, holds ``net`` with a token, so that what is in
        flight there can land (``HeldTokens.lands_nothing``), blocked meanwhile until a
        firing that holds it comes to something, or passes a limit, or such a function
        returns."""
        while True:
            EncapsulatedNets.ensure_not_told(net, "a wait")
            await Flights.land_tree(net)
            if not HeldTokens.lands_nothing(net):
                return
            keeping = HeldTokens.keeping(net)
            returned = [asyncio.ensure_future(AbandonedFunctions._until_one_returns(keeping))] if keeping else []
            try:
                await Flights.until_any_returns_or_starts(
                    Containment.outermost(net), Flights._letting_go(net), returned, let_go=True,
                )
            finally:
                for each in returned:
                    each.cancel()

    @staticmethod
    def _returned(
        flight: _Flight, outcome: _Done, running: Optional[_Running] = None, reading: Optional[int] = None,
    ) -> None:
        """A transition function on a thread, or an async one, ended with ``outcome``:
        kept on the flight with the reading of its net's clock (``returned_at``),
        ``reading`` where its task took it as it ended, else taken now, and its return's
        number (``nth_return``), its task's too for an async one, which has none where its
        task never called it or its loop has closed, unless
        the firing already ended (out of time or past its deadline, cancelled), the
        function was never called (``_Running.begin``) or was abandoned, its try over,
        then whoever waits is woken. Kept, it is marked returned under the same lock,
        so that a firing ended meanwhile finds it returned with what it came to and
        abandons nothing (``AbandonedFunctions._let_go``). What an abandoned one raised
        is kept for its ``FunctionReturned`` and logged (``AbandonedFunctions._raised``).
        ``running`` is the function's own, the firing's now unless given: a later try
        has one of its own. Called on the function's own thread, or on the loop for a
        task."""
        if running is None:
            running = flight.firing_ids.running
        assert running is not None
        if reading is None:
            reading = ClockStates.reading(flight.net._clock)
        record, raised = None, None
        with running.lock:
            first = not running.returned
            if flight.done is None and running.begun is not False and running.abandoned is None \
                    and flight.firing_ids.running is running:
                flight.returned_at = reading
                if running.on_thread:
                    clock = flight.net._clock  # the same while the firing is in flight
                    with clock.lock:
                        # Kept before the count says so: a landing that reads the count finds all it counts.
                        flight.nth_return = clock.returns + 1
                        flight.done = outcome
                        clock.returns += 1
                else:
                    flight.nth_return = running.nth_return
                    flight.done = outcome
                running.returned = True  # with what it came to; ``finish`` wakes whoever waits
            elif first and running.abandoned is not None and not outcome[0]:
                record = running.abandoned
                raised = AbandonedFunctions._raised(record, outcome[1], running.on_thread)
        if record is not None and raised is not None:
            AbandonedFunctions._log_raised(record, raised)
        if first:
            running.finish()

    @staticmethod
    def _task_ended(flight: _Flight, task: asyncio.Future, running: Optional[_Running] = None) -> None:
        """The task of an async transition function has ended: what it came to is kept
        (``_returned``), judged by the readings the task took as the function ended
        (``_Running.ended``), whenever this is called, its done callback or a call that
        finds the task done first; taken now for a task that never called it. A task
        cancelled came to its cancellation in its own words, where it has any
        (``_cancellation``)."""
        if running is None:
            running = flight.firing_ids.running
        readings = None if running is None else running.ended
        if readings is None:
            readings = (RealTimeLimits.elapsed(flight.firing_ids), ClockStates.reading(flight.net._clock))
        ended, reading = readings
        took = (ended - flight.started_at) * 1000.0
        if task.cancelled():
            outcome: _Done = (False, Flights._cancellation(task, running), ended, took)
        else:
            error = task.exception()
            if error is not None:
                outcome = (False, error, ended, took)
            else:
                outcome = (True, task.result(), ended, took)
        Flights._returned(flight, outcome, running, reading)

    @staticmethod
    def _cancellation(task: asyncio.Future, running: Optional[_Running]) -> asyncio.CancelledError:
        """The cancellation a cancelled task came to, in its own words where it has any:
        what the function raised, or the program's ``cancel(msg)``, as it went out of the
        function (``_Running.cancellation``), else as the task holds it, for one
        cancelled before its first step (the task gives its own only on its first
        reading); ``"the transition function's task was cancelled"`` for one with
        none."""
        cancellation = None if running is None else running.cancellation
        if cancellation is None:
            try:
                task.result()
            except asyncio.CancelledError as held:
                cancellation = held
        if cancellation is None or not cancellation.args:
            return asyncio.CancelledError("the transition function's task was cancelled")
        return cancellation

    @staticmethod
    def _log_stopped(flight: _Flight, error: BaseException, kind: str) -> None:
        """Log at warning level, with its traceback, what an async transition function
        raised other than its cancellation as the library stopped it, its firing out of
        time (``kind``) or cancelled: it is told after the firing's failure
        (``later``), and logged as an abandoned function's late error is
        (``AbandonedFunctions._log_raised``), why in the same words
        (``AbandonedFunctions.why``). It was stopped, not abandoned: nothing of it runs
        on."""
        _log.warning(
            "the function of firing %d of transition %r of %s, stopped when %s, raised as it stopped, and nothing it "
            "did lands: %s",
            flight.handle.id, flight.transition.name, _Refusals.library_words(EncapsulatedNets.label(flight.net))[0],
            AbandonedFunctions.why(kind), NetEvents.error_words(error), exc_info=error,
        )

    # --- what has ended ---

    @staticmethod
    def _check_task(flight: _Flight) -> None:
        """An async transition function whose task has ended, its own call to say so
        not yet come: what it came to is kept now (``_task_ended``), so that every call
        finds it ended as soon as it has, whenever the loop runs that call's look."""
        task = flight.task
        if flight.done is None and flight.started and task is not None and task.done():
            Flights._task_ended(flight, task)

    @staticmethod
    def _check_loop(flight: _Flight) -> None:
        """An async transition function whose task has ended (``_check_task``), or whose
        loop has closed before its task ended: the firing is cancelled."""
        Flights._check_task(flight)
        task, loop = flight.task, flight.loop
        if flight.done is not None or task is None or loop is None or task.done() or not loop.is_closed():
            return
        ended = RealTimeLimits.elapsed(flight.firing_ids)
        Flights._returned(flight, (
            False, asyncio.CancelledError("the event loop its transition function ran on closed before it returned"),
            ended, (ended - flight.started_at) * 1000.0,
        ))

    @staticmethod
    @contextmanager
    def handing_back() -> Iterator[list[Firing]]:
        """The firings a cancel or a catch-up hands back, as it gathers them
        (``hand_back``); let go of where the call raises instead, so that a cancel that
        asked the cancel of one hands it back."""
        handed: list[Firing] = []
        try:
            yield handed
        except BaseException:
            for firing in handed:
                object.__setattr__(firing, "_handed_back", False)
            raise

    @staticmethod
    def hand_back(firings: Iterable[Firing], handed: Optional[list[Firing]]) -> None:
        """The call gathering ``handed`` hands back each of ``firings``: one that has
        ended marked at once, before any other call has a turn, so that no other cancel
        hands it back too; one a cancel left (``_Flight.left``) not, since it has yet to
        end. Nothing where the call hands back none, ``None``."""
        if handed is None:
            return
        for firing in firings:
            object.__setattr__(firing, "_handed_back", firing.ended)
            handed.append(firing)

    @staticmethod
    async def notice(
        net: Net, began: int, handed: Optional[list[Firing]] = None, turns: Optional[list[_Flight]] = None,
    ) -> list[Firing]:
        """Tell each function abandoned in ``net``'s tree that had returned as the landing
        began (``AbandonedFunctions.notice``; ``began`` is as for ``land_net``), then fail each firing of ``net`` in flight whose
        real-time limit has passed, as timed out (``RealTimeLimits``), or whose net-time
        deadline the clock reads, as past it (``NetTimeDeadlines``), where both have the
        one first found (``_overdue``): a transition function on a thread that has not
        returned is abandoned (``AbandonedFunctions``); an async one is cancelled and
        given one turn of the loop to stop, and abandoned if it has not. And a firing
        whose async transition function's loop has closed is cancelled. A firing whose
        cancel was asked ends at its limit as that cancel ends it (``end_cancelled``), one
        that a cancel left ends once no firing holds the net (``_ended_waiting``), and each
        is given here, in the order launched, ``handed`` as for ``land_net``. Each of the
        others lands, failed, with what has returned, in the order launched
        (``_land_returned``). In a net a firing, or its abandoned function, holds with a
        token none fails until that lets go (``HeldTokens.lands_nothing``). ``turns``, given, has each firing appended whose async
        function was stopped, which may give another call its turn."""
        ended: list[Firing] = []
        AbandonedFunctions.notice(net, began)
        for flight in list(net._live.values()):
            Flights._check_loop(flight)
            if flight.left and Flights._ended_waiting(flight):
                Flights.hand_back([flight.handle], handed)
                ended.append(flight.handle)
            if flight.done is not None or not flight.started:
                continue
            kind = Flights._overdue(flight)
            if kind is not None and HeldTokens.lands_nothing(net):
                continue
            if kind is not None and flight.cancel is not None:
                firing = Flights.end_cancelled(flight)  # its cancel was asked first, and ends it
                Flights.hand_back([firing], handed)
                ended.append(firing)
            elif kind is not None:
                if turns is not None and flight.task is not None:
                    turns.append(flight)
                await Flights._end_overdue(flight, kind)
        return ended

    @staticmethod
    async def land_net(
        net: Net, began: int, handed: Optional[list[Firing]] = None, turns: Optional[list[_Flight]] = None,
    ) -> list[Firing]:
        """Fail what is out of time in ``net`` and land what had come to something as the
        landing began (``notice``, ``_land_returned``), ``began`` the count of returns its
        tree's clock read then (``ClockState.returns``), one for every net of the landing: every firing that ended, one whose cancel another
        call asked among them, in the order launched. A call that hands them back gives
        ``handed``, where it gathers them (``hand_back``); ``turns`` is as for ``notice``."""
        cancelled = await Flights.notice(net, began, handed, turns)
        ended = Flights._land_returned(net, began)
        Flights.hand_back(ended, handed)
        return sorted([*cancelled, *ended], key=lambda firing: firing.id) if cancelled else ended

    @staticmethod
    def _overdue(flight: _Flight) -> Optional[Literal["timed_out", "deadline_passed"]]:
        """Which limit of a firing in flight has passed, or ``None``: the one first found
        passed, by its function's start, a write it made or a call, the real-time limit
        where both were, kept (``AbandonedFunctions.ran_out``)."""
        return AbandonedFunctions.ran_out(flight.firing_ids)

    @staticmethod
    async def _end_overdue(flight: _Flight, kind: Literal["timed_out", "deadline_passed"]) -> None:
        """End a firing whose limit ``kind`` has passed, its function abandoned or, async,
        cancelled; it lands, failed, with what has returned. Where a function on a thread
        ended after the call found it running, before it read the time, say, the firing is
        left to land as one whose function has ended does (``_land``): in time where it
        ended before the limit (``rules/time.md`` 17). A failure its function came
        to meanwhile, an async one's as it stopped or one on a thread that ended before
        it could be abandoned, what no firing catches (``SystemExit``, say) among them
        (``_function_failed``), is told after the limit (``later``) and is the limit
        error's cause, the limit saying the latter failed late, and an async one's is
        logged at warning level, with its traceback (``_log_stopped``). An async one
        whose task ended before the call looked, its own call to say so not yet come,
        has ended, as ``stop`` finds such a task: what it came to is kept
        (``_task_ended``), nothing is abandoned, and the firing lands as one whose
        function has ended does, judged by the readings its task took as the function
        ended (``_land``): in time where it ended before the limit, else the limit, then
        its failure, a cancellation the library did not ask of it included. So does one
        the program had cancelled, once it has had the turn that cancel needs
        (``_let_the_programs_cancel_end``), before the library cancels it. One another
        call ended, or whose try it failed, while its task was given its turn is left as
        that call left it."""
        firing_ids = flight.firing_ids
        task, running = flight.task, firing_ids.running
        if task is None and running is not None:
            with running.lock:
                if flight.done is not None:
                    return  # it ended first: late, the caller lands it; in time, the next landing does
        if task is not None and task.done() and flight.done is None:
            Flights._task_ended(flight, task)
            if flight.done is not None:
                return
        if task is not None and await Flights._let_the_programs_cancel_end([flight]):
            if flight.task is not task or flight.handle.ended or firing_ids.timed_out or firing_ids.deadline_passed:
                return  # another call ended it, or failed its try, meanwhile
            if flight.done is not None:
                return
        cancelled = False
        if task is not None and not task.done():
            first, flight.stopped = not flight.stopped, True
            task.cancel()
            try:
                running_loop: Optional[asyncio.AbstractEventLoop] = asyncio.get_running_loop()
            except RuntimeError:
                running_loop = None
            if running_loop is flight.loop:
                await asyncio.wait({task}, timeout=0)
                if flight.task is not task or flight.handle.ended or firing_ids.timed_out or firing_ids.deadline_passed:
                    # Another call ended it, or failed its try, meanwhile, telling what its function came to.
                    raised = None if not first or not task.done() or task.cancelled() else task.exception()
                    if raised is not None:
                        Flights._log_stopped(flight, Flights._failure_of(raised)[0], kind)
                    return
            cancelled = task.done()
            if cancelled:
                Flights._task_ended(flight, task)
        Flights._past_its_limit(flight, kind, cancelled)

    @staticmethod
    def _past_its_limit(
        flight: _Flight, kind: Literal["timed_out", "deadline_passed"], cancelled: bool = False,
    ) -> None:
        """Keep the error of the limit ``kind``, which ``flight`` has passed, as what its
        function came to (``_Flight.done``), for its landing to fail it with
        (``_end_overdue``); ``cancelled``, its async function was stopped and has ended."""
        transition, firing_ids, net = flight.transition, flight.firing_ids, flight.net
        task, running = flight.task, firing_ids.running
        error = (
            NetOperations._timed_out(transition, firing_ids, net, cancelled=cancelled) if kind == "timed_out"
            else NetOperations._deadline_passed(transition, firing_ids, net, cancelled=cancelled)
        )
        ended = RealTimeLimits.elapsed(firing_ids)
        duration_ms = (ended - flight.started_at) * 1000.0
        if running is None:
            flight.done = (False, error, ended, duration_ms)
            return
        with running.lock:
            # What its function came to first, under the lock it ends under, is told after the limit.
            done = flight.done
            flight.later = None if done is None or done[0] else Flights._function_failed(flight, done[1])
            if flight.later is not None and not cancelled:
                error = NetOperations._failed_late(error, firing_ids)  # it raised before the call could abandon it
            flight.done = (False, error, ended, duration_ms)
            flight.nth_return = 0  # the limit's now, for the landing under way to fail it by
        if flight.later is not None:
            error.__cause__ = flight.later.error  # as for a function that ended past its limit (``_land``)
        if task is not None and task.done() and not task.cancelled():
            task.exception()  # retrieved: told after the limit, if an error of its own
        if cancelled and flight.later is not None:
            Flights._log_stopped(flight, flight.later.error, kind)

    @staticmethod
    async def _let_the_programs_cancel_end(flights: Sequence[_Flight]) -> bool:
        """Give one turn of the loop to the task of each of ``flights`` that the program has
        cancelled and that has not ended, before the library cancels it: a second cancel
        would take the place of the first, and its words be lost. What each came to is
        kept (``_task_ended``), a cancellation the library did not ask of it. One that
        goes on, having gone on from that cancel, is left running. Whether any was given
        a turn."""
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        ending = [
            (flight, flight.task) for flight in flights
            if flight.task is not None and flight.loop is running_loop and flight.done is None and not flight.stopped
            and not flight.task.done() and flight.task.cancelling()
        ]
        if not ending:
            return False
        await asyncio.wait([task for _flight, task in ending], timeout=0)
        for flight, task in ending:
            if flight.task is task and task.done() and flight.done is None:
                Flights._task_ended(flight, task)
        return True

    @staticmethod
    async def land_tree(
        net: Net, handed: Optional[list[Firing]] = None, act: Optional[str] = None,
    ) -> list[Firing]:
        """What a call on ``net`` that can launch does first, before it judges its
        thread limit and launches the tries due (``launch_due``): judge which functions have
        returned, once for the whole landing, and, in the tree ``net`` is in, tell every return of an abandoned
        function (``AbandonedFunctions.notice``), then, from the outermost net down, a
        net before the nets inside it (``to_land``), in each net with a firing fail what is
        out of time and land what had come to something as the landing began
        (``land_net``); what returns while it goes on is the next landing's. So no result that has come back holds a thread when the
        call judges. The events of the nets inside are gathered into the outermost
        net's log (``NestedNets.drain``). The firings of ``net`` that ended, in order;
        ``handed`` is as for ``land_net``. ``act``, given, is what the call then does in
        ``net``: where the landing gave another call a turn, in which a firing may have
        come to hold ``net``, it is refused as before the landing
        (``EncapsulatedNets.ensure_not_driven``)."""
        outermost = Containment.outermost(net)
        private = outermost.__pydantic_private__  # read so, since every call that lands comes here
        assert private is not None
        began = private["_clock"].returns
        AbandonedFunctions.notice(outermost, began)
        ended: list[Firing] = []
        turns: list[_Flight] = []
        for each in Flights.to_land(outermost):
            landed = await Flights.land_net(each, began, handed if each is net else None, turns)
            if each is net:
                ended = landed
        NestedNets.drain(outermost)
        if act is not None and turns:
            EncapsulatedNets.ensure_not_driven(net, act)
        return ended

    @staticmethod
    def _returned_since(flight: _Flight, began: int) -> bool:
        """Whether the function of ``flight``, which has come to something, returned while the
        landing that read ``began`` returns as it began goes on, so that the next one lands
        it (``rules/firing.md`` 2). Not where its firing is out of time, which the landing
        fails whether or not its function has returned meanwhile."""
        return flight.nth_return > began and not NetTimeDeadlines._out_of_time(flight)

    @staticmethod
    def _still_to_land(flight: _Flight) -> bool:
        """Whether the transition function of ``flight``, which a caller waited for
        (``function_ended``), has come to something that no call has landed since: any
        call that lands may land it meanwhile, anywhere in its tree (``land_tree``), or
        record its try's failure. Not while a firing, or its abandoned function, holds its
        net with a token (``HeldTokens.lands_nothing``)."""
        return flight.started and flight.done is not None and flight.net._live.get(flight.handle.id) is flight \
            and (flight.net._inside is None or not HeldTokens.lands_nothing(flight.net))

    @staticmethod
    def _land_returned(net: Net, began: int) -> list[Firing]:
        """Land every firing of ``net`` whose transition function had come to
        something as the landing ``began`` (``land_net``), or which is out of time, in the order launched (``land``), and hand back the handles of
        those that ended. None in a net a firing, or its abandoned function, holds with a
        token (``HeldTokens.lands_nothing``)."""
        ended: list[Firing] = []
        for flight in list(net._live.values()):
            Flights._check_loop(flight)
            if not flight.started or flight.done is None:
                continue
            if flight.nth_return > began and Flights._returned_since(flight, began):
                continue
            if net._inside is not None and HeldTokens.lands_nothing(net):
                break
            handle = Flights.land(flight)
            if handle.ended:
                ended.append(handle)
        return ended

    @staticmethod
    def land(flight: _Flight) -> Firing:
        """Land a firing whose transition function has come to something: one whose
        cancel was asked ends as that cancel ends it, whoever lands it
        (``end_cancelled``). Otherwise its outputs
        deposited and ``Landed`` recorded (``deposit_and_record``), or, when it raised,
        ended past its limit, was cancelled, did what the rule on encapsulated nets
        refuses or its result cannot be placed, its tokens put back and ``Failed``
        recorded; a refusal its function met and went on from fails it first, and what
        the function came to after is told after it (``_after_refusal``). A function
        ended past its limit by the readings taken as it ended, the real-time limit's
        (``NetOperations._ended_late``) or the net's clock's (``NetTimeDeadlines.late``),
        fails as the limit says, whatever it came to, and a failure of its own is told
        after the limit and is the limit error's cause, the limit saying it failed late,
        as when a call finds the firing out of time first (``_end_overdue``); so is what
        no firing catches (``SystemExit``, say), and an async one's cancellation the
        library did not ask of its task, each of which alone fails it as cancelled. After a
        limit or a cancel, a refusal its function met and went on from is told in place
        of that, the earlier of the two (``_refused``). A failed try is tried again only
        where each failure it tells would be alone (``Retries.tried_again``), and never
        once its function raised what no firing catches or was cancelled so. Either way
        it leaves the net's firings in flight, and its outcome is set on its handle,
        which is handed back. An observer that raises as it is told is raised once the
        landing is whole (``NetEvents.one_change``)."""
        if flight.cancel is not None:
            return Flights.end_cancelled(flight)
        with NetEvents.one_change():
            return Flights._land(flight)

    @staticmethod
    def _land(flight: _Flight) -> Firing:
        net, transition, firing_ids = flight.net, flight.transition, flight.firing_ids
        done = flight.done
        assert done is not None
        ok, value, _ended, duration_ms = done
        failure, function = (None, "transition_function") if ok else Flights._failure_of(value)
        own = failure
        then = None if ok else Flights._function_failed(flight, value)
        stopped = failure is not None and Flights._stopped_as_asked(flight, failure)
        # Ended between tries, by a deadline, the try it last failed follows.
        later: Optional[LaterFailure | _FailedTry] = flight.later if flight.tried is None else flight.tried
        # What no firing catches ends it whatever tries remain, also told after a limit.
        halted = (Flights._cancelled(own) and not stopped) or (flight.later is not None and Flights._cancelled(flight.later.error))
        limited = firing_ids.timed_out or firing_ids.deadline_passed
        if not limited and (ok or then is not None or stopped):
            late = Flights._ended_past(flight, then)
            if late is not None:
                failure, later = late, then
        place_nodes = flight.place_nodes
        outcome: FiringOutcome
        found = EncapsulatedNets.release(firing_ids)
        if found is not None:
            if limited or failure is not own or Flights._cancelled(failure):
                later = Flights._refused(flight, found)
            elif ok or then is not None:
                failure, function, later = Flights._after_refusal(flight, found, then, value)
        if isinstance(failure, Exception) and not isinstance(failure, asyncio.CancelledError) \
                and not flight.cancelling and not flight.last and not halted:
            kind = NetTimeDeadlines.kind(firing_ids, function)
            tries = Retries.tries_of(net, transition)
            if Retries.tried_again(kind, firing_ids, tries, None if later is None else later.kind):
                wait_failure = Flights._try_failed(flight, failure, kind, later)
                if wait_failure is None:
                    if NetTimeDeadlines.passed(firing_ids):
                        return Flights._end_between(
                            flight, NetOperations._deadline_passed(transition, firing_ids, net, between=True),
                            after_its_try=True,
                        )
                    return flight.handle
                # The wait failed: the firing fails with its error, then the try it followed, as told alone.
                failure, function, later = wait_failure, "net_function", Flights._the_try(kind, failure, later)
        # Out of flight before it is told landed or failed.
        Flights._out_of_flight(flight)
        try:
            if isinstance(failure, asyncio.CancelledError):
                NetOperations._drop_firing(transition.name, firing_ids, place_nodes, net, failure, later=later)
                outcome = Flights._failed(transition, firing_ids, failure, "cancelled", later)
            elif failure is not None:
                if not isinstance(failure, Exception):
                    # A transition function that raised what no firing catches (``SystemExit``, say)
                    # fails as cancelled.
                    NetOperations._drop_firing(transition.name, firing_ids, place_nodes, net, failure, later=later)
                    outcome = Flights._failed(transition, firing_ids, failure, "cancelled", later)
                else:
                    kind = NetTimeDeadlines.kind(firing_ids, function)
                    try:
                        NetOperations._handle_failed_firing(
                            transition, failure, place_nodes, firing_ids, kind, net, later,
                        )
                    except TransitionFailedError as error:
                        outcome = FiringOutcome.model_construct(landed=False, produced=(), kind=kind, error=error)
            else:
                try:
                    NetOperations._deposit_and_record(
                        net=net, transition=transition, result=value, place_names_to_nodes=place_nodes,
                        firing_ids=firing_ids, duration_ms=duration_ms,
                    )
                except TransitionFailedError as error:
                    outcome = FiringOutcome.model_construct(landed=False, produced=(), kind="result", error=error)
                else:
                    outcome = FiringOutcome.model_construct(
                        landed=True, produced=tuple(firing_ids.produced), note=firing_ids.note, kind=None,
                        error=None,
                    )
        finally:
            Flights.let_go(flight)
        object.__setattr__(flight.handle, "_outcome", outcome)
        if not outcome.landed:
            Flights._told_failed(flight, Flights._switched_off(flight, outcome))
        return flight.handle

    @staticmethod
    def _switched_off(flight: _Flight, outcome: FiringOutcome) -> bool:
        """A firing failed as ``outcome`` says: where its transition is switched off
        when one fails (``Retries.switched_off_when_failed``) and it was not cancelled,
        it is switched off now, told as any switch is, after its failure. Whether it
        was, so that the failure ends no run."""
        net, transition = flight.net, flight.transition
        if outcome.kind == "cancelled" or not Retries.switched_off_when_failed(net, transition):
            return False
        NetOperations._switch(net, transition.name, False)
        return True

    # --- tries ---

    @staticmethod
    def _try_failed(
        flight: _Flight, failure: Exception, kind: FailureKind, later: Optional[LaterFailure] = None,
    ) -> Optional[Exception]:
        """A try of ``flight`` failed as ``kind`` with ``failure``, ``later`` told after
        it, and another follows
        (``Retries``): nothing it produced or wrote is kept, its thread and its share
        of the thread limit are let go and it holds back nothing of lower priority, but its
        tokens, its room and what it reads stay its own, and the nets its tokens carry
        are held again as a reservation holds them. Its wait is asked when the next try
        is due, from the clock's reading now; it waits between tries, told
        ``TryFailed``, and keeps the try as that told it (``tried``), for a deadline, a
        cancel or a token's copy that ends it there to tell after them. Its function, if it has not
        returned, was abandoned as its firing ran out of time (``AbandonedFunctions``). A
        wait that fails leaves it in flight and is handed back, for the firing to fail
        with its error, as ``"net_function"``, and the try after it, as ``TryFailed``
        would have told it (``_FailedTry``)."""
        net, transition, firing_ids = flight.net, flight.transition, flight.firing_ids
        start = ClockStates.reading(net._clock)
        try:
            at = Retries.next_try(net, transition, start, firing_ids.try_number)
        except Exception as error:
            error.__context__ = failure
            firing_ids.timed_out = False  # it fails for its wait, not as timed out
            return error
        abandoned = HeldTokens.keeps(firing_ids)
        firing = flight.handle.id
        # Out of flight, keeping what it holds (``PlaceLimits``, ``HeldTokens``).
        net._flights.pop(firing, None)
        flight.reserved = True
        _Writers.field(net, "in_flight", {each.transition.name for each in net._live.values() if not each.reserved})
        ThreadLimits.let_go(flight.thread)
        flight.thread = None
        if flight.counted:
            flight.counted = False
            ThreadLimits._refused(net, False)
        firing_ids.writes = []
        firing_ids.write_events = []
        firing_ids.produced = []
        firing_ids.note = None
        firing_ids.refusal = None
        firing_ids.refusal_kind = "transition_function"
        firing_ids.reaching = []
        EncapsulatedNets.lend(firing_ids, firing_ids.lent, transition.name)
        if not abandoned:
            firing_ids.ended = False
            firing_ids.running = None
        firing_ids.timed_out = False
        firing_ids.ran_out = None
        firing_ids.deadline = None  # no real-time limit runs between tries
        firing_ids.try_failed_at = start
        firing_ids.next_try_ms = at
        firing_ids.next_try_at = ClockStates.instant(at)
        flight.started = False
        flight.done = None
        flight.later = None
        flight.tried = Flights._the_try(kind, failure, later)
        flight.returned_at = None
        flight.nth_return = 0
        flight.stopped = False
        flight.task = None
        flight.loop = None
        flight.observer_error = None
        KeptAnswers.changed(net)
        if NetEvents.observed(net):
            if NetEvents.keeping(net):
                NestedNets.drain(net)
            NetEvents.tell(net, _Refusals.keep_later_on(_Refusals.keep_on(TryFailed(
                firing=firing, transition=transition.name, try_number=firing_ids.try_number,
                kind=Flights._try_kind(kind), error=NetEvents.error_words(failure, later), next_try_at=firing_ids.next_try_at, abandoned=abandoned,
            ), _Refusals.twin(failure)), failure, later))
        Flights._look_again(net)
        return None

    @staticmethod
    def _the_try(kind: FailureKind, failure: BaseException, later: Optional[LaterFailure | _FailedTry]) -> _FailedTry:
        """A try that failed as ``kind`` with ``failure``, ``later`` failing after it in
        the try, as its ``TryFailed`` tells it, or would: told after what then ends the
        firing, a failing wait, a deadline, a cancel or a token's copy (``_FailedTry``)."""
        in_try = later if isinstance(later, LaterFailure) else None
        return _FailedTry(LaterFailure(Flights._try_kind(kind), failure, in_try))

    @staticmethod
    def _launch_try(flight: _Flight, thread_limit: Optional[ThreadLimit]) -> Optional[Exception]:
        """Launch the next try of ``flight``, between tries: the thread its transition
        function runs on taken (``ThreadLimits``), its tokens handed afresh as the
        first try had them (``NetOperations._handed_again``), its real-time limit started
        anew, in flight again holding lower transitions back, its function counted in the
        threads in use, told ``TryLaunched``, and its function started (``start``). Its deadline
        is the one worked out at its first launch. Raises, nothing changed, for an async
        transition function with no running event loop and for no thread to be had
        (``ThreadUnavailableError``). A copy of a token that raises fails the firing here,
        whatever tries remain, of kind ``"token_copy"``, its tokens back, the try never
        launched, and the try it last failed told after it (``tried``): the caller finds
        it ended. An observer that raised when told of the
        launch does not stop it, as at a first launch: its error is handed back, for the
        caller to raise once the launch is whole (``NetEvents.tell_launched``), or noted
        on what no firing catches that its inline function raises (``_end_and_raise``)."""
        net, transition, firing_ids = flight.net, flight.transition, flight.firing_ids
        Flights._ensure_loop(transition)
        flight.thread = ThreadLimits.make_sure(transition, thread_limit, net, firing_ids)
        try:
            arguments = NetOperations._handed_again(net, transition, firing_ids)
        except Exception as error:
            ThreadLimits.let_go(flight.thread)
            flight.thread = None
            Flights._end_between(flight, _FunctionFailed(error, "token_copy"), after_its_try=True)
            return None
        observer_error: Optional[Exception] = None
        with TimedTransitions.event():
            firing_ids.try_number += 1
            firing_ids.next_try_ms = None
            firing_ids.next_try_at = None
            firing_ids.try_failed_at = None
            firing_ids.wait_failure = None
            firing_ids.held_by = None
            firing_ids.ended = False
            firing_ids.running = None
            flight.arguments = arguments
            flight.reserved = False
            flight.tried = None
            launched_at = ClockStates.now(net._clock)
            RealTimeLimits.start(net, transition, firing_ids)
            net._flights[flight.handle.id] = (transition.name, firing_ids.priority)
            _Writers.field(net, "in_flight", net.in_flight | {transition.name})
            if ThreadLimits.needs_one(transition):
                flight.counted = True
                ThreadLimits.took(thread_limit, transition)
            KeptAnswers.changed(net)
            if NetEvents.observed(net):
                observer_error = NetEvents.tell_launched(net, TryLaunched(
                    firing=flight.handle.id, transition=transition.name, try_number=firing_ids.try_number,
                    launched_at=launched_at,
                ))
        # Kept while its function starts, to be noted on what no firing catches should an inline one raise it.
        flight.observer_error = observer_error
        Flights.start(flight)
        flight.observer_error = None
        return observer_error

    @staticmethod
    def _end_between(flight: _Flight, error: BaseException, *, after_its_try: bool = False) -> Firing:
        """Fail ``flight``, between tries, with ``error``, its last failure whatever
        tries remain (``last``): a deadline that passed, or a wait that failed when a
        parameter changed, or a copy of a token as its next try launched. It lands,
        failed, as a try in flight would; ``after_its_try``, the try it last failed
        is told after ``error`` (``tried``), as after a failing wait."""
        if not after_its_try:
            flight.tried = None
        firing_ids = flight.firing_ids
        firing_ids.next_try_ms = None
        firing_ids.next_try_at = None
        flight.reserved = False
        flight.started = True
        flight.last = True
        flight.done = (False, error, RealTimeLimits.elapsed(firing_ids), 0.0)
        return Flights.land(flight)

    @staticmethod
    def _fails_between_tries(flight: _Flight) -> bool:
        """Whether ``flight`` is between tries and has failed there: its deadline has
        passed, or its wait failed when a parameter changed (``rules/time.md`` 23)."""
        firing_ids = flight.firing_ids
        return firing_ids.next_try_ms is not None and (
            firing_ids.wait_failure is not None or NetTimeDeadlines.passed(firing_ids)
        )

    @staticmethod
    def _ended_waiting(flight: _Flight, held_too: bool = False) -> bool:
        """End ``flight`` where a cancel left it (``_Flight.left``), as that cancel ends
        it, or where it has failed between tries (``_fails_between_tries``), by its
        deadline first, whether or not its transition is switched on; in a net a firing
        holds with a token, once that lets go, unless ``held_too`` (``end_left``). Whether
        it ended."""
        net, firing_ids = flight.net, flight.firing_ids
        if not (flight.left or Flights._fails_between_tries(flight)) \
                or not held_too and (HeldTokens.held_still(net) is not None or WholeSubnets.is_read(net)):
            return False
        if flight.left:
            Flights.end_cancelled(flight)
        elif NetTimeDeadlines.passed(firing_ids):
            error = NetOperations._deadline_passed(flight.transition, firing_ids, net, between=True)
            Flights._end_between(flight, error, after_its_try=True)
        else:
            assert firing_ids.wait_failure is not None
            Flights._end_between(flight, _FunctionFailed(firing_ids.wait_failure, "net_function"))
        return True

    @staticmethod
    def _ends_before_a_cancel(flight: _Flight) -> bool:
        """Whether ``flight`` had come to its end before a cancel of everything asks its own,
        and nothing could land it: its net held by a firing's token, or an abandoned
        function's (``HeldTokens.lands_nothing``), while its function returned, or it passed
        a limit. That cancel does not ask it: it lands, or fails by the limit, once the net
        is let go (``rules/firing.md`` 23)."""
        if not flight.started or flight.cancel is not None or not HeldTokens.lands_nothing(flight.net):
            return False
        Flights._check_task(flight)
        return flight.done is not None or Flights._overdue(flight) is not None

    @staticmethod
    async def _end_unasked(flight: _Flight, handed: list[Firing]) -> None:
        """Land ``flight``, whose cancel was not asked since it had come to its end in a net
        then held (``_ends_before_a_cancel``), or fail it by its limit, unless that net is
        held yet, into ``handed`` (``hand_back``). Where only its try has failed and another
        would follow, its cancel is asked, for the caller to end it by."""
        if flight.handle.ended or HeldTokens.lands_nothing(flight.net):
            return
        kind = None if flight.done is not None else Flights._overdue(flight)
        if kind is not None:
            await Flights._end_overdue(flight, kind)
        if flight.done is None or flight.handle.ended:
            return
        if Flights.land(flight).ended:
            Flights.hand_back([flight.handle], handed)
        else:
            Flights.ask_cancel(flight)

    @staticmethod
    def _end_waiting(net: Net, handed: Optional[list[Firing]]) -> None:
        """End each firing of ``net`` that has failed between tries or that a cancel left
        (``_ended_waiting``), as a call that lands does (``launch_due_in``), into
        ``handed`` (``hand_back``): for a cancel, which launches no try."""
        for flight in Flights._may_end_waiting(net):
            if Flights._ended_waiting(flight):
                Flights.hand_back([flight.handle], handed)

    @staticmethod
    def launch_due(
        net: Net,
        thread_limit: Optional[ThreadLimit] = None,
        *,
        ended: Optional[list[Firing]] = None,
        into: Optional[list[_Flight]] = None,
        goes_on: Optional[Callable[[int], bool]] = None,
        until_none_due: bool = False,
    ) -> list[_Flight]:
        """What a call on ``net`` that lands does once it has landed and failed and
        before it chooses anything new: launch the tries due in every net of the tree
        ``net`` is in, the nets around it and the nets inside (``launch_due_in``), the
        events of the nets inside gathered into the outermost net's log as each try
        moves (``NestedNets.drain``), so that the log keeps them in the order they
        happened. ``ended``, given, has the firings of ``net`` that ended here appended,
        in order; those of the other nets are told to their nets' observers and logs.
        ``into``, given, has the firing of each try appended as the try launches, once
        however often it is tried, and ``goes_on`` and ``until_none_due`` are as for
        ``launch_due_in``."""
        outermost = Containment.outermost(net)
        return Flights.launch_due_in(
            lambda: Flights.tree(outermost), thread_limit, ended=ended, own=net,
            after=lambda: NestedNets.drain(outermost), into=into, goes_on=goes_on, until_none_due=until_none_due,
        )

    @staticmethod
    def try_again(
        flight: _Flight, thread_limit: ThreadLimit, into: Optional[list[_Flight]] = None,
        goes_on: Optional[Callable[[int], bool]] = None,
    ) -> None:
        """A call that launched ``flight``, a firing whose function is inline, has landed
        it: where its try failed and its next is due at once (``Retries.at_once``), run
        that, and so on until it ends or a wait follows a try, looking for no other try
        due (``launch_due_in``)."""
        if Retries.at_once(flight):
            Flights.launch_due_in(lambda: [flight.net], thread_limit, into=into, goes_on=goes_on, again=flight)

    @staticmethod
    def launch_due_in(
        walk: Callable[[], Sequence[Net]],
        thread_limit: Optional[ThreadLimit] = None,
        *,
        ended: Optional[list[Firing]] = None,
        own: Optional[Net] = None,
        after: Optional[Callable[[], None]] = None,
        into: Optional[list[_Flight]] = None,
        goes_on: Optional[Callable[[int], bool]] = None,
        again: Optional[_Flight] = None,
        until_none_due: bool = False,
    ) -> list[_Flight]:
        """Launch each try that is due in the nets ``walk`` gives, in the order the
        tree is walked (``tree``), one clock for them all (``Retries``): the earliest
        due first, then from the outermost net down, a net before the nets inside it,
        then the lower firing id. A try waits, due, while its transition is switched
        off, while a function abandoned in its tree runs, while its net is held still
        (at a port, by a carrier's firing, or for a waiting transition), and while its
        transition function does not fit ``thread_limit``, that of the tree the nets are
        in at the limit in force there unless given (``ThreadLimits.of_net``), its count
        read from the tree again first, so that what the caller landed before has given
        its share back (``ThreadLimits._recount``), a try the machine gives no thread
        for while a call counts among them; a try after it in that order may
        launch meanwhile. A firing whose deadline the clock reads fails as past it, in
        every net before any try launches, but in a net a firing, or its abandoned
        function, holds with a token (``HeldTokens.held_still``), where nothing fails until
        that lets go (``rules/nets-inside-nets.md`` 20); so does one whose wait failed when a
        parameter changed, with its error, and one a cancel left there (``_Flight.left``) ends as
        cancelled; and one a copy of whose tokens raises as its try
        launches (``_launch_try``) fails then. An inline try lands here, and where it failed
        and its next is due at once (``Retries.at_once``), that one goes next, before any
        other. Once a try has landed or failed here the nets are walked and the order
        judged afresh, since what it gave back may let a try before it launch; but what
        came due since the call first looked, by the clock's reading then, waits for the
        next call that lands, a deadline that passed too, but for one of a firing whose
        try was due. With ``until_none_due``, of a run about to choose, it looks again, by the
        clock's reading then, each time what it found has gone, until none it finds launches. ``again``, given, is a firing whose inline try the caller landed,
        failed, its next due at once: that alone is tried. A firing whose cancel was asked
        is passed over (``_waiting_for_a_try``). ``after`` is called once each firing has
        ended here or each try has launched, an inline one landed: what it raises ends the
        call, nothing more launched. ``goes_on``, given, is asked before each try that
        would launch, handed the instant it was due: once it says no, none does, as past a
        run's instant (``rules/time.md`` 21); what is out of time fails all the same.
        Hands back the tries launched whose transition functions run on; ``into``, given,
        has the firing of each try that launches appended as it does, an inline one too
        and none twice, so that a caller that fails meanwhile has them; when ``ended`` is
        given, appends every firing that ended here, in order, or those of ``own`` alone
        where given. What an observer attached with ``stop_on_failure`` raised as a try's
        launch was told is raised once that launch is whole, an inline try landed, and no
        other try launches."""
        launched: list[_Flight] = []

        def moved(flight: _Flight) -> None:
            nonlocal went
            went = True
            if ended is not None and flight.handle.ended and (own is None or flight.net is own):
                ended.append(flight.handle)
            if after is not None:
                after()

        alone = again is not None
        looked: Optional[int] = None  # the clock's reading as this call looked for what is due
        went = False  # a firing ended or a try launched since then

        def due_at(net: Net, flight: _Flight) -> Optional[int]:
            """The instant the next try of ``flight`` was due, where it was as this call looked
            or is due at once after one that failed here."""
            at = Retries.due_at(net, flight)
            return at if at is not None and (flight is again or looked is not None and at <= looked) else None

        def found(net: Net, flight: _Flight) -> bool:
            """Whether a cancel left ``flight``, or it had failed between tries as this call looked,
            by its deadline or its wait, its net held then and let go since, or its next try is one
            this call launches."""
            firing_ids = flight.firing_ids
            failed = firing_ids.next_try_ms if firing_ids.wait_failure is not None else None
            return looked is not None and (
                flight.left or any(at is not None and at <= looked for at in (firing_ids.deadline_ms, failed))
            ) or due_at(net, flight) is not None

        while True:
            nets = list(walk())
            first = looked is None and not alone
            if first and nets:
                looked = ClockStates.reading(nets[0]._clock)
            let_go = False
            for net in nets:
                for flight in Flights._may_end_waiting(net):
                    if (first or found(net, flight)) and Flights._ended_waiting(flight):
                        let_go = let_go or bool(flight.firing_ids.lent)
                        moved(flight)
            if let_go:
                continue  # the nets its tokens carry are walked now, and what waits there may end
            due: list[tuple[bool, int, int, int, _Flight]] = []
            for at_walk, net in enumerate(nets):
                due.extend(
                    (flight is not again, at, at_walk, flight.handle.id, flight)
                    for flight in Flights._waiting_for_a_try(net) if (at := due_at(net, flight)) is not None
                )
            due.sort(key=lambda entry: entry[:4])
            recounted = False
            for _others, at, _at_walk, _firing, flight in due:
                net = flight.net
                if Flights._ended_waiting(flight):  # its wait failed as an observer was told something here
                    moved(flight)
                    break
                if Flights._held(net):
                    continue
                if thread_limit is None:
                    thread_limit = ThreadLimits.of_net(net if own is None else own)
                elif not recounted:
                    ThreadLimits._recount(thread_limit)  # what the call landed before, or the last round, gave back
                recounted = True
                if not ThreadLimits.fits_function(thread_limit, flight.transition):
                    continue
                if goes_on is not None and not goes_on(at):
                    return launched
                try:
                    observer_error = Flights._launch_try(flight, thread_limit)
                except ThreadUnavailableError:
                    if not thread_limit.refused:
                        raise
                    ThreadLimits._refused(net, True)
                    continue  # it waits, as each that needs a thread now does; one that needs none launches
                if into is not None and flight.handle.outcome is None and not any(each is flight for each in into):
                    into.append(flight)
                if flight.handle.outcome is None and Flights._at_once(flight):
                    with NetEvents.after_launch(observer_error):
                        Flights.land(flight)
                elif flight.handle.outcome is None:
                    launched.append(flight)
                # Else it failed as its try launched, a copy of a token raising.
                moved(flight)
                if observer_error is not None:
                    raise observer_error
                if not launched or launched[-1] is not flight:
                    again = flight if Retries.at_once(flight) else None
                    break  # it landed or failed: what it gave back is judged afresh
            else:
                if not (until_none_due and went):
                    return launched
                looked, went = None, False  # what came due meanwhile goes too

    @staticmethod
    def _waiting_for_a_try(net: Net) -> list[_Flight]:
        """The firings of ``net`` between tries that wait for their next try: one whose
        cancel was asked launches none, and ends as that cancel ends it (``ask_cancel``)."""
        return [flight for flight in Flights.between_tries(net) if not flight.cancel_asked]

    @staticmethod
    def end_left(net: Net) -> None:
        """End what a cancel of all under way in ``net`` left in the nets an abandoned
        function keeps, each firing whose cancel it asked and each that had failed between
        tries before (``_ended_waiting``), and each whose function had returned, as cancelled,
        or that had passed a limit, by that (``_ends_before_a_cancel``): for a net no later
        call lands in, as the protocol runner's at a ``reset`` or a ``load``."""
        with NetEvents.one_change():
            for each in KeptAnswers.with_firings(net):
                for flight in Flights._may_end_waiting(each):
                    Flights._ended_waiting(flight, held_too=True)
                for flight in [flight for flight in each._live.values() if Flights._ends_before_a_cancel(flight)]:
                    kind = None if flight.done is not None else Flights._overdue(flight)
                    if kind is not None:
                        Flights._past_its_limit(flight, kind)
                    assert flight.done is not None
                    in_time = kind is None and not NetOperations._ended_late(flight.firing_ids, flight.done[2]) \
                        and not NetTimeDeadlines.late(flight.firing_ids, flight.returned_at)
                    Flights.drop(flight, cancelled=in_time)
            NestedNets.drain(net)

    @staticmethod
    def _may_end_waiting(net: Net) -> list[_Flight]:
        """The firings of ``net`` that a call that lands may end though none of their
        functions runs (``_ended_waiting``): those that wait for their next try
        (``_waiting_for_a_try``) and those a cancel left (``_Flight.left``), in the order
        reserved or launched."""
        return [
            flight for flight in net._live.values()
            if flight.left or flight.cancel is None and flight.firing_ids.next_try_ms is not None
        ]

    @staticmethod
    def _held(net: Net) -> bool:
        """Whether nothing may launch in ``net`` now, a try due included
        (``launch_due``): a function abandoned in its tree runs (rule 19), or the net is
        held still, at a port, by a carrier's firing, or for a waiting transition."""
        return bool(
            AbandonedFunctions.in_tree(net)
            or Firable.holding_it(net) is not None
            or EncapsulatedNets.held_at_a_port(net) is not None
            or HeldTokens.held_still(net) is not None
        )

    @staticmethod
    def _failure_of(
        value: BaseException,
    ) -> tuple[BaseException, Literal["transition_function", "placement_function", "net_function", "token_copy"]]:
        """What a firing came to that failed, ``value``, as the error it fails with and
        the kind of what raised it, should no limit or cancel have ended it: its
        transition function's, unless it stands for another's (``_FunctionFailed``) or
        is what no firing catches raised by its placement function
        (``ResultsByArc.raised_by_placement``)."""
        if isinstance(value, _FunctionFailed):
            return value.error, value.kind
        if ResultsByArc.raised_by_placement(value):
            return value, "placement_function"
        return value, "transition_function"

    @staticmethod
    def _try_kind(kind: FailureKind) -> Literal["timed_out", "placement_function", "transition_function"]:
        """The kind a try that failed as ``kind`` is told with (``TryFailed``), and
        after a wait that then failed (``_FailedTry``)."""
        if kind == "timed_out" or kind == "placement_function":
            return kind
        return "transition_function"

    @staticmethod
    def _ended_past(flight: _Flight, own: Optional[LaterFailure]) -> Optional[Exception]:
        """The limit the function of ``flight`` ended past, by the readings taken as it
        ended (``done``, ``returned_at``), the real-time limit's
        (``NetOperations._ended_late``), else the net's clock's (``NetTimeDeadlines.late``):
        it had not returned by then. Where it ended past both, the one first found
        passed (``AbandonedFunctions.ran_out``), as a write it made past it was refused
        for. The error its firing fails with, marked so, its cause ``own``, the
        function's own failure where it failed (``_function_failed``), and saying its
        function was stopped where the library stopped it, as the call that stopped it
        says (``_end_overdue``); ``None`` for a function that ended in time."""
        net, transition, firing_ids = flight.net, flight.transition, flight.firing_ids
        assert flight.done is not None
        raised, stopped = own is not None, flight.stopped
        late = NetOperations._ended_late(firing_ids, flight.done[2])
        past_deadline = NetTimeDeadlines.late(firing_ids, flight.returned_at)
        failure: Exception
        if past_deadline and (not late or firing_ids.ran_out == "deadline_passed"):
            failure = NetOperations._deadline_passed(transition, firing_ids, net, cancelled=stopped, raised=raised)
        elif late:
            failure = NetOperations._timed_out(transition, firing_ids, net, cancelled=stopped, raised=raised)
        else:
            return None
        failure.__cause__ = None if own is None else own.error
        return failure

    @staticmethod
    def _stopped_as_asked(flight: _Flight, error: BaseException) -> bool:
        """Whether ``error``, what the function of ``flight`` came to, is the
        cancellation the library asked of its task as it stopped it (``stopped``), which
        is no failure of the function's own. The program's cancel of the task is one,
        and so is a cancellation the function raised itself, the library not having
        stopped it."""
        return flight.stopped and isinstance(error, asyncio.CancelledError)

    @staticmethod
    def _function_failed(flight: _Flight, value: BaseException) -> Optional[LaterFailure]:
        """``value``, what the function of ``flight`` came to that failed, as its
        transition function's or its placement function's own failure
        (``LaterFailure``): what no firing catches (``SystemExit``, say) among them,
        and a cancellation, the program's cancel of its task and its loop's closing
        included. ``None`` for the library's own stopping of it (``_stopped_as_asked``),
        and for a failure of a function the net is given or of a copy of a token."""
        error, function = Flights._failure_of(value)
        if Flights._stopped_as_asked(flight, error):
            return None
        if function == "transition_function" or function == "placement_function":
            return LaterFailure(function, error)
        return None

    @staticmethod
    def _after_refusal(
        flight: _Flight, found: Exception, then: Optional[LaterFailure], result: Any,
    ) -> tuple[Exception, Literal["transition_function", "placement_function"], Optional[LaterFailure]]:
        """A firing whose function met a refusal it keeps, ``found``, and went on
        (``EncapsulatedNets``): it fails with the refusal, the first failure in time, of
        the kind of the function that met it (``FiringTokenIds.refusal_kind``). What
        the function came to after is told after it: its own failure or its placement
        function's, ``then``, unless that passes the refusal on (``_passes_on``), when it
        failed once; or, where it returned, ``result`` if it could not have been placed
        (``NetOperations._unplaced``). The refusal, its kind and what follows it."""
        firing_ids = flight.firing_ids
        kind = Flights._refusal_kind(firing_ids, found)
        if then is None:
            unplaced = NetOperations._unplaced(flight.net, flight.transition, result, flight.place_nodes, firing_ids)
            return found, kind, None if unplaced is None else LaterFailure("result", unplaced)
        return found, kind, None if Flights._passes_on(then.error, found) else then

    @staticmethod
    def _refusal_kind(
        firing_ids: FiringTokenIds, found: Exception,
    ) -> Literal["transition_function", "placement_function"]:
        """The kind of the function that met ``found``, a refusal its firing keeps
        (``FiringTokenIds.refusal_kind``): its transition function's for a refusal found
        on a hold."""
        return firing_ids.refusal_kind if found is firing_ids.refusal else "transition_function"

    @staticmethod
    def _refused(flight: _Flight, found: Exception) -> LaterFailure:
        """A refusal the function of ``flight`` met and went on from, ``found``, as a
        failure told after another, of the kind of the function that met it
        (``_refusal_kind``): after the limit or the cancel that ended the firing, in
        place of a failure of the function's own, which came after it."""
        return LaterFailure(Flights._refusal_kind(flight.firing_ids, found), found)

    @staticmethod
    def _cancelled(failure: Optional[BaseException]) -> bool:
        """Whether what a firing came to, ``failure``, fails it as cancelled: a
        cancellation, or what no firing catches (``SystemExit``, say)."""
        return failure is not None and (
            not isinstance(failure, Exception) or isinstance(failure, asyncio.CancelledError)
        )

    @staticmethod
    def _passes_on(error: BaseException, refusal: BaseException) -> bool:
        """Whether ``error``, what a function raised, passes on ``refusal``, the refusal
        its firing keeps: is it, or was raised from it or while handling it, at any
        remove, along the chain a traceback shows (``__cause__``, else ``__context__``
        unless suppressed), no other refusal the function met coming first
        (``_Refusals.was_met``), which is a failure of its own. By identity, never by
        the words."""
        seen: set[int] = set()
        cause: Optional[BaseException] = error
        while cause is not None and id(cause) not in seen:
            if cause is refusal:
                return True
            if _Refusals.was_met(cause):
                return False
            seen.add(id(cause))
            cause = cause.__cause__ if cause.__cause__ is not None \
                else None if cause.__suppress_context__ else cause.__context__
        return False

    @staticmethod
    def _failed(
        transition: Transition, firing_ids: FiringTokenIds, cause: BaseException, kind: FailureKind,
        later: Optional[LaterFailure | _FailedTry] = None,
    ) -> FiringOutcome:
        """The outcome of a firing that failed as ``kind`` with ``cause``, ``later`` told
        after it: a failure that followed it, or the try it last failed
        (``_FailedTry``), whose failure is its error's ``later``."""
        error = TransitionFailedError(
            transition.name, NetOperations.taken_by_arc(transition, firing_ids),
            later=later.failure if isinstance(later, _FailedTry) else later,
        )
        error.__cause__ = cause
        return FiringOutcome.model_construct(
            landed=False, produced=(), kind=kind, error=_Refusals.keep_later_on(error, cause, later),
        )

    @staticmethod
    def _out_of_flight(flight: _Flight) -> None:
        """The firing leaves the net's firings in flight, and ``in_flight`` no longer
        names it unless another firing of its transition is in flight; what it held
        in places with a capacity is free again (``PlaceLimits``), before its outputs
        land or its tokens go back. A key that failed as a read worked it out while the
        firing held its token is told to the call that ends the firing
        (``_KeptKeys.told``)."""
        net = flight.net
        firing = flight.handle.id
        if flight.firing_ids.keys_failed:
            _KeptKeys.told(flight.firing_ids)
        PlaceLimits._release(flight.firing_ids)
        live = net._live
        if live.get(firing) is flight:
            if flight.firing_ids.lent:
                NetTimeDeadlines.let_go(net, flight.transition.name, flight.firing_ids)
            del live[firing]
            # A fresh set, so a reader on another thread sees a whole value.
            _Writers.field(net, "in_flight", {each.transition.name for each in live.values() if not each.reserved})

    @staticmethod
    def let_go(flight: _Flight) -> None:
        """What a firing held until it ended: its place among the net's firings in
        flight, the tokens it read, the thread its transition function would have run
        on, and its share of the thread limit, which a function abandoned
        on a thread keeps until its return is told (``ThreadLimits.in_flight_of``)."""
        net = flight.net
        Flights._out_of_flight(flight)
        HeldTokens._let_go(net, flight.firing_ids)
        ThreadLimits.let_go(flight.thread)
        flight.thread = None
        if flight.counted:
            # A thread the system refused is asked for again.
            flight.counted = False
            ThreadLimits._refused(net, False)
        flight.firing_ids.next_try_ms = None
        flight.firing_ids.next_try_at = None
        object.__setattr__(flight.handle, "_tries", flight.firing_ids.try_number)
        object.__setattr__(flight.handle, "_flight", None)
        index = net._index
        if index is None or index.holds_nets:
            Flights._let_go_of_nets(net)

    @staticmethod
    def ask_cancel(flight: _Flight, *, keeps_first: bool = False) -> None:
        """A cancel of ``flight`` is asked: from now its function is refused every
        change to a net (``cancelling``), and whichever call lands it ends it as the
        cancel does (``land``, ``end_cancelled``), kept on it (``cancel``): as cancelled
        whatever its function comes to, a failure of its own told after the cancel; or,
        ``keeps_first``, a run's cancel, which lands nothing first, by the failure its
        function had come to before the cancel was asked, which came first."""
        task, running = flight.task, flight.firing_ids.running
        # Under the lock its function's return takes (``_returned``), so that it came to something before or after.
        with running.lock if running is not None else nullcontext():
            before = flight.done is not None or (task is not None and task.done())
            flight.firing_ids.cancelling = True
        flight.cancel = not (keeps_first and before)

    @staticmethod
    def end_cancelled(flight: _Flight) -> Firing:
        """End ``flight``, whose cancel was asked, as that cancel ends it
        (``ask_cancel``, ``drop``)."""
        assert flight.cancel is not None
        return Flights.drop(flight, cancelled=flight.cancel)

    @staticmethod
    def drop(flight: _Flight, error: Optional[BaseException] = None, *, cancelled: bool = False) -> Firing:
        """End a firing that will not land (a run that is cancelled lets go of it): an
        async transition function's task that has ended is found so first
        (``_check_task``), one still running is cancelled, one that has not returned is
        abandoned, every token it took goes back and ``Failed`` is recorded, of kind
        ``"cancelled"``, or, unless ``cancelled``, of the kind of a failure it had come to
        before it was let go of, after a refusal its function met as a landing tells it
        (``_after_refusal``), a cancellation it came to, its task cancelled by the
        program, say, and what no firing catches (``SystemExit``, say) leading in their
        own words as they do there, and as the limit a function that ended past it says, then a
        failure of its own or a refusal it met, as a landing tells that too
        (``_ended_past``). Cancelled, a failure its function came to meanwhile is told
        after the cancel (``later``), or, where its function met a refusal and went on,
        that refusal, the earlier of the two (``_refused``), as after a limit; either way
        that failure is the cancel error's cause, as it is a limit error's, an async
        function's cancellation the library did not ask of its task, the program's or
        its own, among them. The cancel's words say that nothing runs on where the
        library stopped an async function and did not abandon it (``_became``). A firing
        between tries is told by the cancel, then the try it last failed (``tried``),
        as after a failing wait. Whether the
        function is abandoned is settled before what it came to is read, under the lock
        its return takes (``AbandonedFunctions._let_go``): one that ends after is
        abandoned, and its error is told on its return (``FunctionReturned``). An
        observer that raises as it is told is raised once the firing has ended. Its
        cancel was asked for (``cancelling``)."""
        flight.cancelling = True
        with NetEvents.one_change():
            return Flights._drop(flight, error, cancelled=cancelled)

    @staticmethod
    def _drop(flight: _Flight, error: Optional[BaseException] = None, *, cancelled: bool = False) -> Firing:
        net, transition, firing_ids = flight.net, flight.transition, flight.firing_ids
        Flights._check_task(flight)
        task = flight.task
        if task is not None and not task.done() and not getattr(task, "cancelling", lambda: 0)():
            task.cancel()
        # Abandoned, or found returned, first: what it came to is read once the two are settled.
        abandoned = AbandonedFunctions._let_go(net, transition.name, firing_ids) is not None
        done = flight.done
        failure, function = (
            Flights._failure_of(done[1]) if not cancelled and done is not None and not done[0]
            else (None, "transition_function")
        )
        limited = firing_ids.timed_out or firing_ids.deadline_passed
        # Between tries, the try it last failed follows the cancel (``tried``).
        later: Optional[LaterFailure | _FailedTry] = flight.later if failure is not None else flight.tried
        if not cancelled and done is not None and not limited:
            then = None if done[0] else Flights._function_failed(flight, done[1])
            if done[0] or then is not None or Flights._stopped_as_asked(flight, done[1]):
                late = Flights._ended_past(flight, then)
                if late is not None:
                    failure, later, limited = late, then, True
        own = None
        if cancelled and done is not None and not done[0] and not limited:
            own = later = Flights._function_failed(flight, done[1])
        found = EncapsulatedNets.release(firing_ids)
        if found is not None:
            then = None if failure is None or done is None or limited or Flights._cancelled(failure) \
                else Flights._function_failed(flight, done[1])
            if then is not None:
                failure, function, later = Flights._after_refusal(flight, found, then, None)
            elif failure is None or limited or Flights._cancelled(failure):
                later = Flights._refused(flight, found)
        Flights._out_of_flight(flight)
        try:
            if isinstance(failure, Exception) and not isinstance(failure, asyncio.CancelledError):
                kind = NetTimeDeadlines.kind(firing_ids, function)
                NetOperations._drop_firing(
                    transition.name, firing_ids, flight.place_nodes, net, failure, kind, later,
                )
                outcome = Flights._failed(transition, firing_ids, failure, kind, later)
            elif failure is not None:
                # Its own cancellation, its task's or its loop's, or what no firing catches (``SystemExit``,
                # say), in its own words, as a landing tells it.
                NetOperations._drop_firing(transition.name, firing_ids, flight.place_nodes, net, failure, later=later)
                outcome = Flights._failed(transition, firing_ids, failure, "cancelled", later)
            else:
                # The library's own cancel, in the same words on its ``Failed`` and as its outcome's cause.
                cancel = NetOperations._cancel(error, None if abandoned else Flights._became(flight))
                NetOperations._drop_firing(transition.name, firing_ids, flight.place_nodes, net, cancel, later=later)
                if own is not None:
                    # Its own failure is the cause, also where a refused write is told in its place.
                    cancel.__cause__ = own.error
                outcome = Flights._failed(transition, firing_ids, cancel, "cancelled", later)
        finally:
            Flights.let_go(flight)
        object.__setattr__(flight.handle, "_outcome", outcome)
        Flights._told_failed(flight, Flights._switched_off(flight, outcome))
        return flight.handle

    @staticmethod
    def _became(flight: _Flight) -> Optional[str]:
        """What became of the async function the library stopped as it cancels
        ``flight``, not abandoned, so that none of its code can run any more, in the
        words a limit says it (``TimedOutError.still``): stopped, or never begun.
        ``None`` for a firing with no such function, or whose function ended before the
        library stopped it."""
        if flight.task is None or not flight.stopped and flight.done is not None:
            return None
        return TimedOutError.still(False, cancelled=True, begun=NetOperations._begun(flight.firing_ids))

    # --- the runs a failure ends ---

    @staticmethod
    def watch(net: Net, watch: _RunWatch) -> None:
        """Tell ``watch`` of ``net`` and every net inside it, at any depth, from now
        until ``unwatch``, whoever acts there: each count of a firing's moment as it
        moves, reserved, launched, landed or failed (``FiringCounts``), and the
        ``_Flight`` of each firing that fails, a cancelled one included, as its outcome
        is set, in the order the failures are told, with whether it was cancelled as
        asked for or declared (``cancelling``), which ends no run. A firing whose
        transition function itself ended as cancelled, or whose event loop closed, was
        cancelled at no one's asking. For a run, which counts what happens in its tree
        and which a failure there ends (``Runner.run``, the protocol runner's
        ``start``)."""
        net._runs = [*net._runs, watch]

    @staticmethod
    def unwatch(net: Net, watch: _RunWatch) -> None:
        """Stop telling ``watch`` (``watch``)."""
        net._runs = [each for each in net._runs if each is not watch]

    @staticmethod
    def _told_failed(flight: _Flight, switched_off: bool = False) -> None:
        """A firing failed: each run watching its net or a net it is inside now, at any
        depth (``Containment.watching``), is told (``watch``), and each wait at a
        return there looks again (``_look_again``), so that a run waiting, and a wait for
        the firing's end on another task (``until_ended``), see the failure at once,
        whoever failed it, another call's cancel included. A failure that switched its
        transition off (``switched_off``) ends no run, as a cancel asked for does not."""
        watches = Containment.watching(flight.net)
        outcome = flight.handle.outcome
        asked = (flight.cancelling and outcome is not None and outcome.kind == "cancelled") or switched_off
        for watch in watches:
            watch.failed(flight, asked)
        Flights._look_again(flight.net)

    # --- waiting ---

    @staticmethod
    async def until_any_returns(flights: Sequence[_Flight], also: Sequence[asyncio.Future] = ()) -> None:
        """Block until one of ``flights`` has a transition function that came to
        something, one of ``also`` is done, or the earliest real-time limit among
        ``flights`` passes on the source of real time it is counted on
        (``RealTimeLimits``), or the clock of their net reads the earliest net-time
        deadline among them (``NetTimeDeadlines``). No polling: a transition function
        on a thread wakes this loop when it returns, a source moved by hand
        (``ManualTime``) when it is moved, and a clock that stands still when it is
        advanced."""
        loop = asyncio.get_running_loop()
        woken: asyncio.Future = loop.create_future()
        registered: list[_Running] = []
        deadlines: dict[int, tuple[RealTime, float]] = {}
        dues: dict[int, tuple[ClockState, int]] = {}
        timers: list[asyncio.Future] = []
        try:
            for flight in flights:
                Flights._check_loop(flight)
                if flight.done is not None:
                    return
                if not flight.started:
                    continue
                running = flight.firing_ids.running
                if running is not None:
                    if not running.wake_on(loop, woken):
                        if flight.done is not None:
                            return
                    else:
                        registered.append(running)
                if RealTimeLimits.past(flight.firing_ids) or NetTimeDeadlines.passed(flight.firing_ids):
                    return
                Flights._fold(deadlines, flight.firing_ids)
                Flights._fold_due(dues, flight.firing_ids)
            if not registered and not deadlines and not also:
                return  # nothing that could end the wait: no transition function of these runs
            timers = Flights._timers(deadlines, dues)
            await asyncio.wait({woken, *also, *timers}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for running in registered:
                with running.lock:
                    running.wakers = [each for each in running.wakers if each[1] is not woken]
            for timer in timers:
                timer.cancel()
            if not woken.done():
                woken.cancel()

    @staticmethod
    async def until_any_returns_or_starts(
        net: Net, flights: Sequence[_Flight], also: Sequence[asyncio.Future] = (), *, let_go: bool = False,
        run: Optional[Net] = None, chooses: bool = False,
    ) -> None:
        """``until_any_returns``, ended too as a transition function starts on a thread or
        as a task in ``net`` or a net inside it (``_look_again``), so that a firing
        launched there while the wait goes on, by whoever launched it, is waited for from
        then on: the caller looks again. With ``let_go``, ended too as a firing there ends
        and lets go of a net it held (``_let_go_of_nets``); with ``run``, the net a run that
        waits goes in, as a firing around comes to hold that net (``_holds_now``), and, where that
        run ``chooses``, as anything changes in its tree (``KeptAnswers.wake_runs``). The wait is
        kept on the net (``Net._wakes``), and a run's on its clock, while it lasts."""
        waiter = _Waiter(asyncio.get_running_loop(), let_go, run, chooses)
        net._wakes = [*net._wakes, waiter]
        clock = None if run is None else run._clock
        if clock is not None:
            clock.asleep = [*clock.asleep, waiter]
        try:
            await Flights.until_any_returns(flights, [*also, waiter.relook])
        finally:
            net._wakes = [each for each in net._wakes if each is not waiter]
            if clock is not None:
                clock.asleep = [each for each in clock.asleep if each is not waiter]
            if not waiter.relook.done():
                waiter.relook.cancel()

    @staticmethod
    def _fold(deadlines: dict[int, tuple[RealTime, float]], firing_ids: FiringTokenIds) -> None:
        """Keep in ``deadlines``, by the source of real time it is counted on, the
        earliest deadline of a firing's real-time limit (``RealTimeLimits``)."""
        source, deadline = firing_ids.source, firing_ids.deadline
        if source is None or deadline is None:
            return
        kept = deadlines.get(id(source))
        if kept is None or deadline < kept[1]:
            deadlines[id(source)] = (source, deadline)

    @staticmethod
    def _fold_due(dues: dict[int, tuple[ClockState, int]], firing_ids: FiringTokenIds) -> None:
        """Keep in ``dues``, by the clock its net goes by, the earliest net-time deadline
        of a firing (``NetTimeDeadlines``)."""
        at, net = firing_ids.deadline_ms, firing_ids.net
        if at is None or net is None:
            return
        clock = net._clock
        kept = dues.get(id(clock))
        if kept is None or at < kept[1]:
            dues[id(clock)] = (clock, at)

    @staticmethod
    def _timers(
        deadlines: dict[int, tuple[RealTime, float]], dues: Optional[dict[int, tuple[ClockState, int]]] = None,
    ) -> list[asyncio.Future]:
        """A wait for each source in ``deadlines`` until it reads its earliest
        deadline or more, as ``RealTimeLimits.past`` fails a firing
        (``ClockStates.until_elapsed``), and for each clock in ``dues`` until it reads
        its earliest net-time deadline or later, as ``NetTimeDeadlines.passed`` fails
        one (``ClockStates.until_reading``)."""
        return [
            *(asyncio.ensure_future(ClockStates.until_elapsed(source, at)) for source, at in deadlines.values()),
            *(asyncio.ensure_future(ClockStates.until_reading(clock, at)) for clock, at in (dues or {}).values()),
        ]

    @staticmethod
    async def until_ended(net: Net, flights: Sequence[_Flight], into: Optional[list[_Flight]] = None) -> None:
        """Land what has returned in the tree ``net`` is in (and fail what is out of
        time, ``land_tree``), and launch each try that is due in every net of it
        (``launch_due``), until every one of ``flights`` has ended, a reserved one left
        out: no wait waits on a reservation. One between tries is waited for until its
        next try is due, launched and ended, on a clock that moves, read before the tries
        due launch, so that a try that comes due as the wait looks is waited for; on a
        clock that stands still, which only an advance moves, the wait ends with it
        between tries, as it does while its try is held up and nothing it waits for can
        end. A try due that waits only for a thread (``_waits_for_thread``),
        on either clock, is waited for until the threads in use leave room for it,
        or, where the system refused a thread, a try on a thread ends: the wait wakes as
        a firing in flight anywhere in the tree comes to something, or at the earliest
        of their limits, and lands it at its next look. The wait looks again too as a
        firing of the net fails, so that one another call cancels answers at once
        (``_told_failed``). A try due that a function
        abandoned in the tree holds up ends the wait with ``FunctionStillRunningError``,
        or, where each such function's transition is switched off when it fails, is
        waited for until they have returned (``Retries.ensure_run_may_launch``).

        Each of ``flights`` may be of any net of the tree ``net`` is in, wherever there its
        net now is: a net with a firing under way moves within its tree and does not leave
        it. While a firing, or its abandoned function, holds that net with
        a token, one in flight there lands only once that has let go, which the wait waits
        for. On a clock that moves it waits so too for a try due in a net that firings in
        flight hold, with a token or at a port (``_let_go_in_time``). ``into`` is as for
        ``launch_due``."""
        while True:
            EncapsulatedNets.ensure_not_told(net, "a wait")
            await Flights.land_tree(net)
            # Read before the tries due launch: a try that comes due after it is ahead, and waited for.
            reading = ClockStates.reading(net._clock)
            Flights.launch_due(net, into=into)
            pending = [
                flight for flight in flights
                if flight.handle.outcome is None and (not flight.reserved or flight.firing_ids.next_try_ms is not None)
            ]
            if not pending:
                return
            flying = [flight for flight in pending if not flight.reserved]
            held = [
                flight for flight in pending
                if flight.reserved and (at := Retries.due_at(flight.net, flight)) is not None and at <= reading
            ]
            # A try due that an abandoned function holds: the wait ends with the error, or waits for the return of
            # functions whose transitions are switched off when they fail, as a run does. Nothing is started yet.
            waited = Retries.ensure_run_may_launch(net, f"a wait for firing {held[0].handle.id}") \
                if held and AbandonedFunctions.in_tree(net) else []
            stands_still = ClockStates.stands_still(net._clock)
            # The nets in which a firing waited for goes on only once a firing, or its abandoned function, lets go.
            kept = {id(flight.net): flight.net for flight in flying if HeldTokens.lands_nothing(flight.net)}
            if not stands_still:
                kept.update((id(flight.net), flight.net) for flight in held if Flights._let_go_in_time(flight.net))
            timers: list[asyncio.Future] = []
            if not stands_still:
                ahead = [
                    at for flight in pending if flight.reserved
                    for at in (Retries.due_at(flight.net, flight), NetTimeDeadlines.due_at(flight))
                    if at is not None and at > reading
                ]
                if ahead:
                    timers.append(asyncio.ensure_future(ClockStates.until_reading(net._clock, min(ahead))))
            waited = [*waited, *(
                record for each in kept.values() for record in HeldTokens.keeping(each)
                if all(record is not other for other in waited)
            )]
            also = [asyncio.ensure_future(AbandonedFunctions._until_one_returns(waited))] if waited else []
            nets = {id(each): each for each in (net, *(flight.net for flight in pending))}
            watched = [
                flight for each in nets.values() if not HeldTokens.lands_nothing(each) for flight in each._live.values()
            ]
            watched += [flight for each in kept.values() for flight in Flights._letting_go(each)]
            # A try due that waits for a thread waits for what holds one, anywhere in the tree: a firing in
            # flight, since an abandoned function is ``waited``. With none, nothing could give a thread back.
            thread = not waited and any(Flights._waits_for_thread(flight.net, flight) for flight in held)
            if thread:
                watched = [
                    flight for each in Flights.tree(Containment.outermost(net)) if not HeldTokens.lands_nothing(each)
                    for flight in each._live.values()
                ]
                thread = any(flight.started for flight in watched)
            if not flying and not timers and not also and not thread and not kept:
                return
            try:
                # Woken too as a firing of these nets fails, another call's cancel say (``_told_failed``).
                await Flights.until_any_returns_or_starts(
                    net if len(nets) == 1 and not kept else Containment.outermost(net), watched, [*timers, *also],
                    let_go=bool(kept),
                )
            finally:
                for each in (*timers, *also):
                    each.cancel()

    @staticmethod
    def _ensure_reached(net: Net, flights: Sequence[_Flight]) -> None:
        """Refuse a wait asked of ``net`` for one of ``flights``, none of which has ended,
        whose net is not in the tree ``net`` is in: no call on ``net`` lands it."""
        for flight in flights:
            if flight.net is net or Containment.outermost(flight.net) is Containment.outermost(net):
                continue
            raise ValueError(
                f"a wait on {_Refusals.library_name(net)} cannot reach firing {flight.handle.id} of transition "
                f"{flight.transition.name!r}: its net is in another tree; wait for it on a net of that tree"
            )

    @staticmethod
    def _let_go_in_time(net: Net) -> bool:
        """Whether something holds ``net``, with a token or at a port, and lets go of it by
        itself: every firing that does is in flight, or its abandoned function has still to
        return. One that is reserved or between tries need not."""
        holding = Flights.holding(net)
        return bool(holding or HeldTokens.lands_nothing(net)) and all(flight.started for flight in holding)

    @staticmethod
    def _waits_for_thread(net: Net, flight: _Flight) -> bool:
        """Whether the try of ``flight``, due, its transition switched on
        (``Retries.due_at``), waits for a thread alone: nothing holds ``net``
        (``_held``), and its transition function does not fit the thread limit of the
        tree ``net`` is in (``ThreadLimits.of_net``), as ``launch_due`` found it."""
        return not Flights._held(net) and not ThreadLimits.fits_function(
            ThreadLimits.of_net(net), flight.transition,
        )

    @staticmethod
    async def function_ended(flight: _Flight) -> None:
        """Wait, without landing, until the transition function of ``flight`` has come to
        something, failing it at its real-time limit or its net-time deadline, or there
        ending it as its cancel does where one was asked (``end_cancelled``); at once for
        a reserved firing, on which no wait waits. One that has come to something, or passed
        a limit, while a firing, or its abandoned function, holds its net with a token is
        landed with what that waits for once it has let go (``until_let_go``). A
        cancellation of the wait drops the firing as cancelled (``drop``), or leaves it to end
        so where its net is held (``leave_cancelled``), and goes on."""
        net = flight.net
        try:
            while not flight.reserved:
                Flights._check_loop(flight)
                if flight.done is not None or Flights._overdue(flight) is not None:
                    if flight.handle.outcome is None and HeldTokens.lands_nothing(net):
                        await Flights.until_let_go(net)
                        continue
                if flight.done is not None:
                    break
                kind = Flights._overdue(flight)
                if kind is not None and flight.cancel is not None:
                    Flights.end_cancelled(flight)  # its cancel was asked first, and ends it
                    break
                if kind is not None:
                    await Flights._end_overdue(flight, kind)
                    break
                await Flights.until_any_returns([flight])
        except asyncio.CancelledError:
            if flight.handle.outcome is None:
                # Its function, if it has not returned, is let go of (``AbandonedFunctions``): a task that has
                # ended has returned.
                Flights._check_task(flight)
                if HeldTokens.lands_nothing(net):
                    Flights.ask_cancel(flight, keeps_first=True)
                    Flights.leave_cancelled(flight)
                else:
                    AbandonedFunctions._let_go(net, flight.transition.name, flight.firing_ids)
                    Flights.drop(flight)
            raise

    @staticmethod
    def leave_cancelled(flight: _Flight) -> None:
        """Leave ``flight``, whose cancel was asked (``ask_cancel``), in a net where nothing
        fails now (``HeldTokens.lands_nothing``): it ends as that cancel ends it at the
        first call that lands once the net is let go (``_Flight.left``, ``_ended_waiting``).
        The task of an async function is cancelled now."""
        if flight.task is not None and not flight.task.done() and not flight.stopped:
            flight.stopped = True
            flight.task.cancel()
        flight.left = True

    # --- the whole tree: a wake at a transition function's return, and cancelling what is in flight ---

    @staticmethod
    def nothing_to_land(net: Net) -> bool:
        """Whether a call that lands has nothing to do in the tree ``net`` is in,
        known without walking it: the net is alone in its tree (``Containment.alone``),
        with no firing in flight, reserved or between tries (``_live``, written as each
        is launched or reserved and as it ends), and no function abandoned
        (``AbandonedFunctions``). Nothing there can land, fail, be told returned or
        launch a try."""
        return not net._live and not net._abandoned and not net._elsewhere and Containment.alone(net)

    @staticmethod
    def _entered(net: Net) -> bool:
        """Whether a firing is in flight or reserved in ``net`` or a net inside it, as
        what it keeps of itself says (``KeptAnswers.tree``)."""
        tree = KeptAnswers.tree(net)
        return tree.in_flight or tree.reserved

    @staticmethod
    def tree(net: Net, abandoned: bool = False) -> list[Net]:
        """``net`` and every net inside it, at any depth, a subnet or a net a token in
        a place carries, in which or below which a firing is in flight, or with
        ``abandoned`` a function abandoned there runs on: a net before the nets inside
        it, each level in walk order (``KeptAnswers.with_flights``). The others are
        not looked into."""
        return KeptAnswers.with_flights(net, abandoned)

    @staticmethod
    def to_land(net: Net) -> Iterable[Net]:
        """The nets of ``tree``, as a call that lands goes over them: each given before the
        nets inside it are looked for (``KeptAnswers.depth_first_afresh``), so that a net
        whose token a landing let go of, moved or put back, is landed in by the same call."""
        index = net._index
        if index is None or not index.holds_nets:
            return KeptAnswers.with_flights(net)  # at no further call
        return KeptAnswers.depth_first_afresh(net, Flights._entered)

    @staticmethod
    def _to_land(flight: _Flight) -> bool:
        """Whether a call that lands has something to do for ``flight``: its transition
        function has come to something, an async one's task ended included, its
        real-time limit has passed or the clock reads its net-time deadline, or the loop
        of an async one has closed. Changes nothing but keeping the limit it finds passed
        (``_overdue``)."""
        return flight.done is not None or Flights._overdue(flight) is not None or Flights._task_over(flight)

    @staticmethod
    def _task_over(flight: _Flight) -> bool:
        """Whether the task of an async transition function has ended, or the loop it runs
        on has closed."""
        task, loop = flight.task, flight.loop
        return task is not None and (task.done() or (loop is not None and loop.is_closed()))

    @staticmethod
    def any_returned(net: Net) -> bool:
        """Whether a transition function of a firing in flight in ``net``'s tree has come to
        something no call has landed, an async one's task ended included, or a function
        abandoned there has returned and is not yet told. A limit that has passed is no
        return, and neither is one in a net where nothing lands (``HeldTokens.lands_nothing``).
        Changes nothing, and walks no tree in which no function runs."""
        kept = KeptAnswers.tree(net)
        if not (kept.in_flight or kept.abandoned):
            return False
        for each in Flights.tree(net, abandoned=True):
            if any(
                flight.started and (flight.done is not None or Flights._task_over(flight))
                for flight in each._live.values()
            ) and not HeldTokens.lands_nothing(each) or any(
                not record.told and AbandonedFunctions._has_returned(record)
                for record in AbandonedFunctions._holding(each)
            ):
                return True
        return False

    @staticmethod
    async def until_returned(net: Net, recheck: bool = True) -> None:
        """``NetOperations.until_returned``: block, landing nothing and changing
        nothing, until a firing in flight in ``net``'s tree (``tree``) has something to
        land (``_to_land``), at once if one has, or a function abandoned there has
        returned and is not yet told (``AbandonedFunctions.notice``), at once if one
        has, woken as it returns when it ran under the running loop; or a transition that
        reads external state is due to be asked again (``KeptAnswers.earliest``). The wait is kept on the
        net (``Net._wakes``), so that a transition function started in the tree while it
        waits has it look again (``_look_again``). No polling: a transition function's
        return wakes it (``_Running``), the earliest real-time limit on its source
        (``ClockStates.until_elapsed``), and the earliest net-time deadline and the
        recheck when the net's clock reads its instant (``ClockStates.until_reading``):
        a clock that stands still comes to it only when moved. A function in a net where
        nothing lands (``HeldTokens.lands_nothing``) wakes it no more than its limits do;
        where that is ``net`` itself, the firings that hold it do, or their abandoned
        functions. Without ``recheck`` it
        waits for a firing or an abandoned function alone."""
        loop = asyncio.get_running_loop()
        waiter = _Waiter(loop)
        net._wakes = [*net._wakes, waiter]
        try:
            while True:
                relook = waiter.relook
                returned: asyncio.Future = loop.create_future()
                wake = functools.partial(Flights._end_wait, returned)
                registered: list[_Running] = []
                told: list[asyncio.Future] = []
                deadlines: dict[int, tuple[RealTime, float]] = {}
                dues: dict[int, tuple[ClockState, int]] = {}
                timers: list[asyncio.Future] = []
                try:
                    until = KeptAnswers.earliest(net) if recheck else None
                    clock = net._clock
                    if until is not None and ClockStates.reading(clock) >= until:
                        return  # a recheck is due: a call asks again
                    looked_in = Flights.tree(net, abandoned=True)
                    flights = [
                        flight for each in looked_in if each._live and not HeldTokens.lands_nothing(each)
                        for flight in list(each._live.values())
                    ]
                    if HeldTokens.lands_nothing(net):
                        # What lands there waits for the firings that hold the net, or their abandoned functions.
                        flights += Flights._letting_go(net)
                        looked_in += [record.net for record in HeldTokens.keeping(net)]
                    for flight in flights:
                        if not flight.started:
                            continue
                        if Flights._to_land(flight):
                            return
                        running = flight.firing_ids.running
                        if running is not None:
                            if running.wake_on(loop, returned):
                                registered.append(running)
                            elif flight.done is not None:
                                return  # it returned as it was looked at
                        Flights._fold(deadlines, flight.firing_ids)
                        Flights._fold_due(dues, flight.firing_ids)
                    for each in looked_in:
                        for record in AbandonedFunctions._holding(each):
                            if record.told:
                                continue
                            if AbandonedFunctions._has_returned(record):
                                return  # a call tells its return
                            future = record._future
                            if future is None or record.loop is not loop:
                                continue  # it wakes no wait on this loop: the next call tells it
                            future.add_done_callback(wake)
                            told.append(future)
                    timers = Flights._timers(deadlines, dues)
                    if until is not None:
                        timers.append(asyncio.ensure_future(ClockStates.until_reading(clock, until)))
                    await asyncio.wait({returned, relook, *timers}, return_when=asyncio.FIRST_COMPLETED)
                    if returned.done() or (until is not None and ClockStates.reading(clock) >= until):
                        return
                finally:
                    for timer in timers:
                        timer.cancel()
                    for running in registered:
                        with running.lock:
                            running.wakers = [each for each in running.wakers if each[1] is not returned]
                    for future in told:
                        future.remove_done_callback(wake)
                    if not returned.done():
                        returned.cancel()
                    if not relook.done():
                        relook.cancel()
                # Before the next look, so that a start during it is not missed.
                waiter.relook = loop.create_future()
        finally:
            net._wakes = [each for each in net._wakes if each is not waiter]

    @staticmethod
    def _end_wait(wait: asyncio.Future, _told: asyncio.Future) -> None:
        """An abandoned function returned: the wait at a return ends."""
        if not wait.done():
            wait.set_result(None)

    @staticmethod
    async def cancel(flights: Sequence[_Flight], handed: list[Firing]) -> None:
        """End each of ``flights`` still in flight as cancelled, in the order given: an
        async transition function's task is cancelled and given one turn of the loop to
        stop; one that has not returned is abandoned (``AbandonedFunctions``); its tokens
        go back and ``Failed`` is recorded (``drop``), of kind ``"cancelled"`` whatever the
        function came to meanwhile, whichever call lands it (``ask_cancel``), a failure of
        its told after the cancel and the cancel error's cause and, for an async one that
        raised as it stopped, logged at warning level, with its traceback
        (``_log_stopped``). A task that ended before the cancel reached it, cancelled by the
        program or by its function, is told after the cancel in its own words, as any
        failure of its is. Those it ended go in ``handed`` (``hand_back``). One in a net held by its token (``HeldTokens.held_still``), by an
        abandoned function or by a firing another call launched as these stopped, is left
        (``_Flight.left``), its cancel asked, for the first call that lands once that lets
        go (``rules/nets-inside-nets.md`` 20).
        ``flights`` are of one net."""
        pending = [flight for flight in flights if flight.handle.outcome is None]
        for flight in pending:
            Flights.ask_cancel(flight)  # whoever lands it while its task stops ends it so
        await Flights.stop(pending)
        held = bool(pending) and HeldTokens.held_still(pending[0].net) is not None
        for flight in pending:
            if flight.handle.outcome is not None:
                continue
            if held:
                Flights.leave_cancelled(flight)
                continue
            # A task that ended before the cancel reached it, cancelled by the program or by itself, keeps its
            # words, told after the cancel.
            Flights.hand_back([Flights.end_cancelled(flight)], handed)

    @staticmethod
    async def _end_asked(flights: Sequence[_Flight], handed: list[Firing]) -> None:
        """End each of ``flights``, those of one net under way as a cancel asked, as
        cancelled (``cancel``); one whose cancel was not asked, since it had failed between
        tries, returned or passed a limit in a net then held, by that failure
        (``_ended_waiting``) or as it lands (``_end_unasked``), unless its net is held yet."""
        for flight in flights:
            if flight.cancel is not None:
                continue
            if flight.started:
                await Flights._end_unasked(flight, handed)
            elif Flights._ended_waiting(flight):
                Flights.hand_back([flight.handle], handed)
        await Flights.cancel([flight for flight in flights if flight.cancel is not None], handed)

    @staticmethod
    async def stop(flights: Sequence[_Flight]) -> None:
        """Cancel the task of each of ``flights`` whose async transition function still
        runs, for a cancel of its firing, and give them one turn of the loop to stop: what
        each of ``flights`` whose task is done came to is kept (``_task_ended``), a task
        that ended before the cancel and whose own call to say so has not yet come
        included, so that its firing is not taken for one that runs on; and what a
        function raised other than its cancellation as it stopped is logged at warning
        level, with its traceback (``_log_stopped``). How each firing then ends was
        settled as its cancel was asked (``ask_cancel``). A task the program had cancelled
        has its turn first (``_let_the_programs_cancel_end``)."""
        if flights:
            await Flights._let_the_programs_cancel_end(flights)
        stopping = [flight for flight in flights if flight.task is not None and not flight.task.done()]
        tasks = [flight.task for flight in stopping if flight.task is not None]
        for flight in stopping:
            flight.stopped = True
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=0)
        for flight in flights:
            if flight.task is not None and flight.task.done() and flight.done is None:
                Flights._task_ended(flight, flight.task)
        for flight in stopping:
            done = flight.done
            raised = None if done is None or done[0] else Flights._function_failed(flight, done[1])
            if raised is not None:
                Flights._log_stopped(flight, raised.error, "cancelled")


@dataclass
class _OwnChange:
    """What a call that launches or cancels changes itself, beside what it finds to land
    and the tries it finds due (``Launching``), gathered as it goes, so that the caller
    has it where the call then fails: ``flights``, the firings it launched, reserved or
    cancelled; and ``found``, the count of changes (``Net._changes``), as its own part began,
    of each net carried by a token with keys that what it found had changed, by the net's
    ``id`` (``Launching._own_begins``), ``None`` where the call failed before that. For the
    protocol runner, which answers a request by it."""

    flights: list[_Flight] = field(default_factory=list)
    found: Optional[dict[int, int]] = None


class Launching:
    """The calls that launch: a firing by name, the net's choice, a maximal step."""

    # --- refusals ---

    @staticmethod
    def none_abandoned(net: Net, act: str, thread_limit: ThreadLimit) -> None:
        """Refuse ``act`` while a function abandoned in the tree has not returned
        (``AbandonedFunctions.ensure_none``), which first tells each that has; then
        read ``thread_limit``'s count again (``ThreadLimits._recount``), so that the
        share a return told here gave back is free for what the call judges next. The
        call read its threads in use before, and the function may have returned since,
        whenever it did."""
        AbandonedFunctions.ensure_none(net, act)
        ThreadLimits._recount(thread_limit)

    @staticmethod
    def held(net: Net, act: str) -> None:
        """Refuse ``act`` with ``NetHeldError`` while the net is held still (``Firable._hold``)."""
        found = Firable.holding_it(net)
        if found is not None:
            transition, around = found
            raise _Refusals.net_held(act, transition, around)

    @staticmethod
    def named(
        net: Net,
        name: str,
        thread_limit: ThreadLimit,
        act: str,
        *,
        before_launch: Optional[Callable[[Net, Transition], None]] = None,
    ) -> _Flight:
        """Launch the transition named ``name``, chosen by no selector, and start its
        transition function, or refuse with the first reason that applies (``Flights``
        module docstring); nothing changes on a refusal. It asks its own transition and,
        of the others, only those whose priority could be above its own
        (``Firable._outranking``): a guard, a filter, a binding function, a priority or
        a timing of one of them that raises as it is asked raises as it is, and any
        other is not asked. ``before_launch`` is handed the net and the transition once
        it would launch or reserve (a run's fuse)."""
        transition = net.transition_named(name) if isinstance(name, str) else None
        if transition is None:
            raise UnknownTransitionError(name, act)
        Launching.none_abandoned(net, act, thread_limit)
        Launching.held(net, act)
        maps = NetOperations.maps(net)
        if transition.name in net.switched_off:
            raise NotEnabledError(transition.name, act, "switched off", switched_on=False)
        if EnablingDegrees.room(net, transition) <= 0:
            raise NotEnabledError(
                transition.name, act, f"its auto-concurrency, {transition.auto_concurrency}, is reached",
                auto_concurrency=transition.auto_concurrency,
            )
        KeptAnswers.begin(net)
        answer = KeptAnswers.answer(net, transition, maps)
        binding, launchable = answer.binding, answer.launchable
        if binding is None:
            raise Launching._not_enabled(net, transition, act, maps)
        TimedTransitions.ensure_due(net, transition, act)
        if answer.failure is not None:
            raise answer.failure
        priority = answer.priority
        assert priority is not None
        outranker = Firable._outranking(net, transition, priority, maps)
        if outranker is not None:
            raise OutrankedError(transition.name, act, Firable._outranked_words(outranker), outranker)
        if not launchable:
            Launching._ensure_free(net, transition, binding, act)
        if not ThreadLimits.fits(thread_limit, transition):
            raise WaitingForThreadError(
                transition.name, act, thread_limit.limit, ThreadLimits.in_use(thread_limit), thread_limit.refused,
                thread_limit.in_flight,
            )
        if before_launch is not None:
            before_launch(net, transition)
        NestedNets.drain(net)
        try:
            flight = Flights._launch(net, transition, maps, binding, priority, thread_limit)
        except ThreadUnavailableError:
            if not thread_limit.refused:
                raise
            ThreadLimits._refused(net, True)
            raise WaitingForThreadError(
                transition.name, act, thread_limit.limit, ThreadLimits.in_use(thread_limit), True,
                thread_limit.in_flight,
            ) from None
        Flights.start(flight)
        return flight

    # --- a launch of a firing reserved ---

    @staticmethod
    def checked_value(value: Any) -> LaunchValue:
        """``value`` as a launch hands it to a firing: ``None``, ``True`` or ``False``, a
        finite number or a text of whole characters; anything else is refused with ``ValueError``."""
        half = Characters.shown_half(value)
        if half is not None:
            raise ValueError(f"a launch hands its firing {half}")
        if value is None or isinstance(value, (bool, str, int)):
            return value
        if isinstance(value, float) and math.isfinite(value):
            return value
        raise ValueError(
            f"a launch hands its firing nothing, true or false, a finite number or a text, not {JsonWords.of(value)}"
        )

    @staticmethod
    def ensure_handed(net: Net, transition: Optional[str], firing: Optional[int], value: LaunchValue) -> None:
        """Refuse with ``ValueError`` a ``value`` given to a launch of a firing reserved, named
        as a launch names one, whose transition has no transition function to hand it to. A
        name of nothing reserved is left to the launch."""
        if value is None:
            return
        if transition is not None:
            named = net.transition_named(transition) if isinstance(transition, str) else None
        else:
            flight = net._live.get(firing) if isinstance(firing, int) and not isinstance(firing, bool) else None
            named = None if flight is None else flight.transition
        if named is not None and named.function is None:
            raise ValueError(
                f"{Launching.act(transition, firing)} hands a value, and transition {named.name!r} has no transition "
                f"function to hand it to: launch it with no value"
            )

    @staticmethod
    def act(transition: Optional[str], firing: Optional[int]) -> str:
        """What a launch is, in a few words, as its refusals name it."""
        return f"launching {transition!r}" if transition is not None else f"launching firing {firing}"

    @staticmethod
    def reservation(
        net: Net,
        transition: Optional[str],
        firing: Optional[int],
        thread_limit: ThreadLimit,
        act: str,
        value: LaunchValue = None,
        *,
        before_launch: Optional[Callable[[Net, Transition], None]] = None,
    ) -> _Flight:
        """Launch the oldest firing reserved of the transition named ``transition``, or
        the reserved firing whose id is ``firing``, handing it ``value``, and start its
        transition function; or refuse with the first reason that applies, and the
        reservation stands: ``UnknownTransitionError``, ``FunctionStillRunningError``
        (for a function abandoned in the tree ``net`` is in), ``NetHeldError``, ``NotReservedError``, ``NotEnabledError`` while its
        transition is switched off, ``WaitingForThreadError``. ``before_launch`` is
        handed the net and the transition once it would launch (a run's fuse)."""
        named = Launching._named(net, transition, act)
        Launching.none_abandoned(net, act, thread_limit)
        Launching.held(net, act)
        flight = Launching._reserved(net, named, firing, act)
        chosen = flight.transition
        if chosen.name in net.switched_off:
            raise NotEnabledError(
                chosen.name, act, f"switched off; its firing {flight.handle.id} stays reserved", switched_on=False,
                firing=flight.handle.id,
            )
        if not ThreadLimits.fits_function(thread_limit, chosen):
            raise WaitingForThreadError(
                chosen.name, act, thread_limit.limit, ThreadLimits.in_use(thread_limit), thread_limit.refused,
                thread_limit.in_flight,
            )
        if before_launch is not None:
            before_launch(net, chosen)
        NestedNets.drain(net)
        try:
            Flights._launch_reserved(flight, thread_limit, value)
        except ThreadUnavailableError:
            if not thread_limit.refused:
                raise
            ThreadLimits._refused(net, True)
            raise WaitingForThreadError(
                chosen.name, act, thread_limit.limit, ThreadLimits.in_use(thread_limit), True,
                thread_limit.in_flight,
            ) from None
        Flights.start(flight)
        return flight

    @staticmethod
    def _named(net: Net, transition: Optional[str], act: str) -> Optional[Transition]:
        """The transition a launch or a cancel names, ``None`` when it names a firing;
        ``UnknownTransitionError`` for a name the net has no transition by."""
        if transition is None:
            return None
        named = net.transition_named(transition) if isinstance(transition, str) else None
        if named is None:
            raise UnknownTransitionError(transition, act)
        return named

    @staticmethod
    def _reserved(
        net: Net, named: Optional[Transition], firing: Optional[int], act: str, *, cancel: bool = False,
    ) -> _Flight:
        """The firing reserved a launch or a cancel names: the oldest of ``named``, or
        the one whose id is ``firing``; ``NotReservedError`` when ``named`` does not wait
        for its launch or has nothing reserved, or the firing is not reserved. A firing
        between tries is passed by when a transition is named, and named by its id is
        cancelled, never launched (``Retries``). One a cancel left (``_Flight.left``) waits
        for no launch."""
        if named is not None:
            if not named.waits_for_launch:
                raise _Refusals.not_reserved(net, act, transition=named.name, waits=False, cancel=cancel)
            flight = next(
                (each for each in Flights.reserved(net) if each.transition is named and (cancel or not each.left)), None,
            )
            if flight is None:
                raise _Refusals.not_reserved(net, act, transition=named.name, cancel=cancel)
            return flight
        found = net._live.get(firing) if isinstance(firing, int) and not isinstance(firing, bool) else None
        if found is None or not found.reserved or found.left and not cancel:
            raise _Refusals.not_reserved(net, act, firing=firing, cancel=cancel)
        if found.firing_ids.next_try_ms is not None and not cancel:
            raise _Refusals.not_reserved(net, act, firing=firing, between=found.firing_ids.next_try_at)
        return found

    # --- a cancel of a firing reserved ---

    @staticmethod
    def cancel_act(transition: Optional[str], firing: Optional[int]) -> str:
        """What a cancel is, in a few words, as its refusals name it."""
        return f"cancelling {transition!r}" if transition is not None else f"cancelling firing {firing}"

    @staticmethod
    def cancellation(
        net: Net, transition: Optional[str], firing: Optional[int], act: str, own: Optional[_OwnChange] = None,
    ) -> Firing:
        """Fail as cancelled the oldest firing reserved of the transition named
        ``transition``, or the reserved firing whose id is ``firing``, as
        ``cancel_in_flight`` fails each reservation (``Flights.drop``), switched on or
        off, and hand back its handle; or refuse with the first reason that applies,
        and nothing changes: ``UnknownTransitionError``, ``NotReservedError``. Nothing
        that keeps a transition function from starting refuses it. ``own``, given, has the
        firing once it has ended, an observer raising as it is told or not."""
        named = Launching._named(net, transition, act)
        flight = Launching._reserved(net, named, firing, act, cancel=True)
        NestedNets.drain(net)
        try:
            return Flights.drop(flight, cancelled=True)
        finally:
            if own is not None and flight.handle.ended:
                own.flights.append(flight)

    @staticmethod
    async def cancel(
        net: Net, transition: Optional[str] = None, *, firing: Optional[int] = None,
        handed: Optional[list[Firing]] = None, own: Optional[_OwnChange] = None,
    ) -> Firing:
        """``NetOperations.cancel``; ``handed`` is as for ``Flights.land_net``, and ``own``,
        given, gathers what the call changes itself."""
        if (transition is None) == (firing is None):
            raise TypeError("a cancel names a transition or a firing: one of the two, not both and not neither")
        act = Launching.cancel_act(transition, firing)
        EncapsulatedNets.ensure_not_driven(net, act)
        await Flights.land_tree(net, act=act)
        launched: list[_Flight] = []
        try:
            Flights.launch_due(net, into=launched)
            if own is not None:
                Launching._own_begins(own)
            cancelled = Launching.cancellation(net, transition, firing, act, own)
        except Exception as error:
            Launching._land_launched(net, launched, error)
            raise
        Flights.hand_back([cancelled], handed)
        return cancelled

    @staticmethod
    def _not_enabled(net: Net, transition: Transition, act: str, maps: tuple[dict, dict, dict]) -> NotEnabledError:
        """The refusal of ``act``, a firing of ``transition``, which has no binding:
        why a place's limit holds it back (``PlaceLimits.why_held_back``), a place of a
        net a token carries named as a caller names that net (``_Refusals.naming``), else the
        work inside a token it waits for (``WorkInsideTokens``), or else ``no binding``. The
        function that failed in a net inside, on account of which it has none, is told after
        any of these, and is the refusal's cause (``FailureInside``), and then the token whose
        nets declare no completion criteria."""
        from petritype.core.net_keys import Reads  # the module is loaded after this one
        why = KeptAnswers.why(net, transition, maps)
        answer = KeptAnswers.answer(net, transition, maps)
        work = WorkInsideTokens.waited_for(net, transition, answer) if why is None else None
        failure = WorkInsideTokens.failure(net, transition, answer)
        lacking = WorkInsideTokens.without_criteria(net, transition, answer)

        def said(name: Callable[[Net], str]) -> str:
            reason = "no binding"
            if why is not None:
                reason = PlaceLimits._words(why, name)
            elif work is not None:
                reason = WorkInsideTokens.words(net, transition, work, name)
            also = [*([] if failure is None else [Reads.words(failure)]), *([] if lacking is None else [Reads.absent_words(lacking)])]
            return "; ".join([reason, *also])

        refused = NotEnabledError(
            transition.name, act, said(_Refusals.library_name),
            held_back=None if why is None else PlaceLimits._told(why), waiting_for_work_inside=work, failure_inside=failure,
            no_completion_criteria=lacking,
        )
        if work is not None or (why is not None and why.net is not None):
            _Refusals.naming(refused, lambda name: _Refusals.not_enabled_words(act, transition.name, said(name)))
        return refused

    @staticmethod
    def _ensure_free(net: Net, transition: Transition, binding: Stage1Binding, act: str) -> None:
        """Refuse a transition that waits for a free token, naming the firing that holds
        it; where no token at its places is in use any more, freed since the
        transition was worked out, which another thread alone brings about, it is
        refused as not enabled, and the next call works it out again."""
        found = HeldTokens.in_use(net, transition, binding)
        if found is None:
            raise NotEnabledError(transition.name, act, "no binding")
        if found.amount is not None:
            raise _AmountArcs.refused(transition, found, act)
        if found.subnet:
            place, who_of = cast(str, found.place), found.who_of
            said = WholeSubnets.said(transition, place, found.use)
            in_use = SubnetInUseError(
                transition.name, act, place, found.holder, found.busy if found.carrier else found.firing, said, found.who, found.why,
                found.between_tries,
            )
            if who_of is not None:
                _Refusals.naming(in_use, lambda name: _Refusals.subnet_in_use_words(act, said, who_of(name), found.why))
            raise in_use
        if found.carrier:
            refusal: Exception = CarrierBusyError(
                transition.name, act, found.holder, found.who, found.why, found.state == "reserved",
                found.state == "between_tries", found.busy,
            )
        else:
            refusal = TokensBeingReadError(
                transition.name, act, found.holder, found.firing, found.who, found.why, found.between_tries,
            )
        who_of = found.who_of
        if who_of is not None:
            _Refusals.naming(
                refusal, lambda name: _Refusals.free_token_words(act, transition.name, who_of(name), found.why),
            )
        raise refusal

    # --- the net's choice ---

    @staticmethod
    async def choice(
        net: Net,
        thread_limit: ThreadLimit,
        *,
        before_launch: Optional[Callable[[Net, Transition], None]] = None,
        begun: Optional[list[Net]] = None,
        into: Optional[list[_Flight]] = None,
        goes_on: Optional[Callable[[int], bool]] = None,
        due_by: Optional[int] = None,
        in_a_run: bool = False,
        again: Optional[Sequence[Union[Member, Visit]]] = None,
        passed_over: Optional[list[Union[Member, Visit]]] = None,
    ) -> Optional[_Flight | Firing]:
        """One deep step of ``net``: the members of its round in turn, from where the round
        resumes (``NestedNets.round_of``), until one launches: the turns ahead of its own, its own
        selector's choice among what it offers (``Firable.offer``), then the turns behind, each
        net inside by its own round. Where the net offers nothing, that offer can still end a hold:
        the nets ahead, at any depth, that were passed over as held, and are held no more, have their
        turns before those behind (``Visit``). Those that a net further out holds still are handed on in
        ``passed_over``, given, for its offer; and with ``again`` the step comes to those turns alone, the
        others having launched nothing. What a fire
        that names no transition does, and a sequential run each round; a concurrent run
        launches otherwise (``petritype.runtime``). A turn
        inside launches there and hands back the firing's handle, its path the way down: its
        function is started and not waited for, and it has landed or failed, or is between
        tries, only when its function is inline. The net's own choice is launched and its
        function started, the flight handed back. A transition whose transition function does not fit the
        thread limit waits for a thread, not offered; a thread the system refuses with a
        transition function of the net on a thread is the same, the choice made again
        with the cursors put back. ``None`` when nothing could launch. Each net whose
        choice it begins is noted in ``begun`` where given (``KeptAnswers.begin``).
        ``before_launch`` is handed the net and the transition chosen, in whichever net
        of the step, once the selector has chosen it and before it launches or is
        reserved (a run's fuse). ``into``, given, has a firing launched in a net inside
        appended as it launches, so that a call that then fails has it (``_member``), and the
        net's own only where the check for nets to hold still after it fails (``own_choice``).
        ``goes_on``, given, is asked before a try due at once after an inline firing
        inside failed launches (``Flights.launch_due_in``). With ``due_by``, the instant
        of a run whose last round this is, a timed transition due after it is not
        offered, in any net, though the clock reads later (``Firable._offer``).

        What an observer attached with ``stop_on_failure`` raised as it was told of a
        launch or a reservation inside goes on out of the call once that is whole, the
        firing's function started and not waited for; one landed within the call whatever
        it is told, an inline one, lands first, and its tries due at once run, but for a
        choice ``in_a_run``, which lands what is in flight as it ends. One raised for the
        net's own choice is on the flight handed back (``observer_error``)."""
        NestedNets.drain(net)
        since = net._gen
        rest = again
        if again is None:
            deep = NestedNets.any_nested(net)
            ahead: list[Union[Member, Visit]] = []
            if deep:
                found = await Launching.turn(net, NestedNets.turns(net, "ahead"), thread_limit,
                                             passed_over=ahead, before_launch=before_launch, begun=begun,
                                             into=into, goes_on=goes_on, due_by=due_by, in_a_run=in_a_run)
                if found is not None:
                    return found
            own = Launching.own_choice(
                net, thread_limit, before_launch=before_launch, begun=begun, due_by=due_by, into=into,
            )
            if own is not None:
                return own
            rest = [*ahead, *NestedNets.turns(net, "behind")] if deep else ()
        if rest:
            found = await Launching.turn(net, rest, thread_limit, passed_over=passed_over,
                                         before_launch=before_launch, begun=begun,
                                         into=into, goes_on=goes_on, due_by=due_by, in_a_run=in_a_run)
            if found is not None:
                return found
        KeptAnswers.settle(net, since)
        return None

    @staticmethod
    def own_choice(
        net: Net,
        thread_limit: ThreadLimit,
        *,
        before_launch: Optional[Callable[[Net, Transition], None]] = None,
        begun: Optional[list[Net]] = None,
        due_by: Optional[int] = None,
        into: Optional[list[_Flight]] = None,
    ) -> Optional[_Flight]:
        """The net's own turn: its selector's choice among the transitions it offers,
        launched with its transition function started, its round resuming after it;
        ``None`` when it offers nothing. A net held still makes no choice. ``net`` is
        noted in ``begun`` as its choice begins (``KeptAnswers.begin``); one noted there
        already, whose reading a run's fuse check began just before, goes on with that
        reading, one piece of work, asking nothing again. ``due_by`` is as for ``choice``.
        What the net holds still is brought up to date at the offer and once the firing is
        launched or reserved (``Firable._hold``, ``_hold_after``), but where the call fails. What a
        function raises in the second goes on, the firing in ``into``, given, for the call to
        land."""
        if Firable.holding_it(net) is not None:
            return None
        maps = NetOperations.maps(net)
        if begun is None or not any(each is net for each in begun):
            KeptAnswers.begin(net, begun)
        while True:
            offer = Firable._offer(net, maps, thread_limit=thread_limit, due_by=due_by)
            index = net._index
            holds_nets = index is None or index.holds_nets  # else it can hold none still, and does no work for it
            if holds_nets:  # what it offers holds nothing from here on, so its end need not know of it
                Firable._hold(net, offer)
            if not offer.offered:
                return None
            cursors = (net._last_pick, net._last_turn)
            transition = Selection.pick(net, offer.offered)
            if before_launch is not None:
                before_launch(net, transition)
            NestedNets.took_own_turn(net)
            try:
                flight = Flights._launch(
                    net, transition, maps, offer.bindings[transition.name], offer.level, thread_limit,
                )
            except ThreadUnavailableError:
                # The choice is put back, so that it is the next one offered.
                net._last_pick, net._last_turn = cursors
                if not thread_limit.refused:
                    raise
                ThreadLimits._refused(net, True)
                continue
            Flights.start(flight)
            if holds_nets and flight.observer_error is None:  # else the call raises it
                try:
                    Firable._hold_after(net, maps, thread_limit, due_by)
                except BaseException:
                    if into is not None:
                        into.append(flight)
                    raise
            return flight

    @staticmethod
    async def turn(
        net: Net,
        visits: Sequence[Union[Member, Visit]],
        thread_limit: ThreadLimit,
        *,
        passed_over: Optional[list[Union[Member, Visit]]] = None,
        before_launch: Optional[Callable[[Net, Transition], None]] = None,
        begun: Optional[list[Net]] = None,
        into: Optional[list[_Flight]] = None,
        goes_on: Optional[Callable[[int], bool]] = None,
        due_by: Optional[int] = None,
        in_a_run: bool = False,
    ) -> Optional[Firing]:
        """One firing among the turns of ``visits`` to members of ``net``'s round, in their order
        (``NestedNets.turns``): the first whose deep step launches. One that is held still
        (``Firable.held_by``) is passed over, asked nothing. It joins ``passed_over`` where given, and so does
        a member that launched nothing and passed over such a net inside it, for those turns (``Visit``). Its
        transition function is not waited for (``choice``). The round
        resumes after the member, a failed firing as well, and the member's events are
        gathered into ``net``'s log. Its handle is handed back, its path the way down from
        ``net``. What no firing catches, which an inline function raises once its firing has
        failed (``Flights._end_and_raise``), goes on out of the call, the turn taken and
        the events gathered; and so does what an observer raised as it was told of the firing
        (``choice``). Each net whose
        choice it begins is noted in ``begun`` where given, and ``into``, ``goes_on``,
        ``due_by`` and ``in_a_run`` are as for ``choice``."""
        launched: list[_Flight] = [] if into is None else into
        still = Firable.held_by(net)
        for visit in visits:
            member, again = (visit, None) if isinstance(visit, Member) else (visit.member, visit.again)
            if KeptAnswers.quiet(member.net):
                continue
            if member.net.net_id in still:
                if passed_over is not None:
                    passed_over.append(visit)
                continue
            before = len(launched)
            inside: list[Union[Member, Visit]] = []
            try:
                found = await Launching._member(member, again, thread_limit, before_launch=before_launch, begun=begun,
                                                into=launched, goes_on=goes_on, due_by=due_by, in_a_run=in_a_run,
                                                passed_over=inside)
            except BaseException as error:
                if isinstance(error, Exception) and len(launched) == before:
                    raise
                # It launched a firing, as whose telling an observer raised, after which the check for nets
                # to hold still failed, or whose inline function raised what no firing catches: it was the
                # member's turn.
                NestedNets.took_turn(net, member)
                NestedNets.drain(net)
                raise
            if found is None:
                if inside and passed_over is not None:
                    passed_over.append(Visit(member, tuple(inside)))
                continue
            NestedNets.took_turn(net, member)
            NestedNets.drain(net)
            return _below(found, member.step)
        return None

    @staticmethod
    async def _member(
        member: Member,
        again: Optional[Sequence[Union[Member, Visit]]],
        thread_limit: ThreadLimit,
        *,
        before_launch: Optional[Callable[[Net, Transition], None]],
        begun: Optional[list[Net]],
        into: list[_Flight],
        goes_on: Optional[Callable[[int], bool]],
        due_by: Optional[int],
        in_a_run: bool,
        passed_over: list[Union[Member, Visit]],
    ) -> Optional[Firing]:
        found = await Launching.choice(
            member.net, thread_limit, before_launch=before_launch, begun=begun, into=into, goes_on=goes_on,
            due_by=due_by, in_a_run=in_a_run, again=again, passed_over=passed_over,
        )
        if found is None or isinstance(found, Firing):
            return found
        flight = found
        into.append(flight)
        observer_error = flight.observer_error
        if observer_error is not None:
            # As for the net's own choice: a call lands first what it lands before it returns, a run as it ends.
            if Flights._at_once(flight) and not flight.reserved and not in_a_run:
                with NetEvents.after_launch(observer_error):
                    Flights.land(flight)
                    Flights.try_again(flight, thread_limit, into, goes_on)
            raise observer_error
        if Flights._at_once(flight) and not flight.reserved:
            Flights.land(flight)
            Flights.try_again(flight, thread_limit, into, goes_on)
        return flight.handle

    # --- a maximal step ---

    @staticmethod
    def maximal_step(
        net: Net,
        thread_limit: ThreadLimit,
        *,
        before_launch: Optional[Callable[[Net, Transition], None]] = None,
        after_launch: Optional[Callable[[_Flight], None]] = None,
        timed_chosen: frozenset[str] = frozenset(),
        begun: Optional[list[Net]] = None,
        goes_on: Optional[Callable[[], bool]] = None,
        due_by: Optional[int] = None,
        in_a_run: bool = False,
    ) -> list[_Flight]:
        """Launch one step of the net, the literature's maximal step, honouring
        priority, the net's selector or tie-break, its switches, auto-concurrency, its
        guards and the thread limit, and hand back the
        firings launched, in launch order, each transition function started. Nothing
        in the nets inside.

        The step is judged on the marking before it: only the transitions firable when it
        starts that can launch then (``Firable.offer``), at the priority level fixed then,
        may launch in it. Timed ones launch in the order they came due, one that waits keeping
        those due later off the offer while it is firable, each once in the
        step, though a timing that answers its own start, a delay of 0, is due again at
        once (``TimedTransitions``); ``timed_chosen`` names those a run's round chose in
        an earlier step, which this one passes over. They are handed to the net's
        selector in declaration order (``Selection.pick``), the one chosen is launched
        (``before_launch`` handed the net and it first, a run's fuse), and the net chooses again
        among those of them that can still launch, until none can, its selector asked again
        only where those have changed. A transition may be
        picked again while its auto-concurrency allows; a priority function is asked
        again of its next binding, which launches only at the step's level. A launch
        never lets another transition into the same step. An inline transition function
        runs as it launches, and nothing lands here.

        After a launch a designer's function is asked only of a member that could launch still
        (``_offered_after``): a transition that waits, that is timed and has launched, or that
        has no thread launches nothing more in the step, so that a function of it which fails
        fails no step but the next. A member
        launches only while its transition function fits the thread limit
        (``ThreadLimits.fits``); one that does not, as the step starts or after a
        launch, waits for a thread and leaves the step. A thread the system refuses while
        a transition function of the net is on one is a wait for every member whose
        function needs one, the tie-break's cursor put back; with none on a thread it is
        ``ThreadUnavailableError``, raised unless the step launched something already,
        which it keeps and hands back. A net held still makes no step. ``net`` is noted
        in ``begun`` as its step begins (``KeptAnswers.begin``). ``goes_on``, given, is
        asked before each launch, and the step ends once it says no; ``due_by`` is as for
        ``choice``. A step of a run's round, ``in_a_run``, that launches or reserves something
        is the net's own turn in its round, however it ends; one the program asks for takes no
        turn (``NestedNets``).

        What the net holds still is brought up to date as the step makes its first offer
        (``Firable._hold``) and as it ends, if it launched something, before anything lands
        (``Firable._hold_after``), one that ``goes_on`` or a refused thread ends among them. A
        function that fails in the second fails the step there, though it has launched all it
        could. A step that fails leaves the holds as they were at its first offer."""
        if Firable.holding_it(net) is not None:
            return []
        maps = NetOperations.maps(net)
        KeptAnswers.begin(net, begun)
        offer = Firable._offer(net, maps, thread_limit=thread_limit, due_by=due_by)
        index = net._index
        holds_nets = index is None or index.holds_nets  # else it can hold none still, and does no work for it
        candidates = [transition for transition in offer.offered if transition.name not in timed_chosen]
        if holds_nets:
            Firable._hold(net, offer, {transition.name for transition in candidates})
        level = offer.level
        # What the step may launch still: what could launch as it began and has not had its turn.
        members = [
            transition for transition in net.transitions
            if (transition.name in offer.bindings or transition.name in offer.due_later) and transition.name not in timed_chosen
        ]
        timed = [(each, offer.due_at[each.name]) for each in net.transitions if each.name in offer.due_at] if offer.due_at else []
        bindings = offer.bindings
        offered: set[str] = set()  # to the selector, by name
        launched: list[_Flight] = []
        try:
            while candidates and (goes_on is None or goes_on()):
                last_pick = net._last_pick
                if holds_nets:
                    offered.update([each.name for each in candidates])
                chosen = Selection.pick(net, candidates)
                if before_launch is not None:
                    before_launch(net, chosen)
                try:
                    flight = Flights._launch(net, chosen, maps, bindings[chosen.name], level, thread_limit)
                except ThreadUnavailableError:
                    net._last_pick = last_pick
                    if not thread_limit.refused:
                        if launched:
                            break
                        raise
                    ThreadLimits._refused(net, True)
                    candidates = [each for each in candidates if ThreadLimits.fits(thread_limit, each)]
                    continue
                launched.append(flight)
                if chosen.timing is not None:
                    members = [each for each in members if each is not chosen]
                    timed = [(each, due) for each, due in timed if each is not chosen]
                Flights.start(flight)
                if after_launch is not None:
                    after_launch(flight)
                candidates, bindings = Launching._offered_after(net, members, timed, maps, level, thread_limit, due_by)
            if holds_nets and launched:
                Firable._hold_after(net, maps, thread_limit, due_by, offered)
        finally:
            if in_a_run and launched:
                NestedNets.took_own_turn(net)
        return launched

    @staticmethod
    def _offered_after(
        net: Net, members: Sequence[Transition], timed: Sequence[tuple[Transition, int]], maps: tuple[dict, dict, dict],
        level: Optional[float], thread_limit: ThreadLimit, due_by: Optional[int],
    ) -> tuple[list[Transition], dict[str, Stage1Binding]]:
        """What a step offers after a launch: those of ``members`` that can launch now, in
        declared order, each with the binding it launches with, by name. One that has no
        thread is asked nothing; the others are searched for a binding, by the answer the net
        keeps, worked out again only where the launch reached (``KeptAnswers``); and only one
        that can launch is asked its priority, which must be ``level``, and whether it is due.
        Of the timed ones those that came due first are offered (``TimedTransitions``).

        ``timed`` are the timed transitions that were firable as the step began and have not
        launched in it, each with the instant it had come due. One of them that waits, came due
        before those that can launch and is firable still keeps them off the offer. Whether it is
        firable still is asked only where one that came due later can launch."""
        able: list[tuple[Transition, Optional[int]]] = []
        bindings: dict[str, Stage1Binding] = {}
        for transition in members:
            if not ThreadLimits.fits(thread_limit, transition):
                continue
            answer = KeptAnswers.answer(net, transition, maps, ranked=False)
            if not answer.launchable:
                continue
            assert answer.binding is not None
            clocked = transition.timing is not None
            if clocked or answer.priority is None:
                if Firable._counted(net, transition, maps, raises=True, due_by=due_by) != level:
                    continue
            elif answer.priority != level:
                continue
            able.append((transition, net._timed[transition.name].due if clocked else None))
            bindings[transition.name] = answer.binding
        earliest = min((due for _transition, due in able if due is not None), default=None)
        for transition, due in timed:
            # One due no earlier as the step began is passed over: its start can only have been set later since.
            if earliest is None:
                break
            if due < earliest and Firable._counted(net, transition, maps, raises=True, due_by=due_by) == level:
                noted = net._timed[transition.name].due
                assert noted is not None
                earliest = min(earliest, noted)
        return [transition for transition, due in able if due is None or due == earliest], bindings

    # --- the calls a program makes ---

    @staticmethod
    def _own_begins(own: _OwnChange) -> None:
        """A call has landed what it found and launched the tries due, and changes from now
        on what it was asked to: note the nets of each token whose keys are to be worked
        out again by now, or failed as a read worked them out (``_OwnChange.found``)."""
        change = _KeptKeys._now()
        if change is None:
            return
        carried = [failure.carried for failure in change.failures]
        for place, net in change.carriers.values():
            tokens = (Containment.carried(token) for token in place._tokens)
            carried.append(next((tuple(nets) for nets in tokens if any(each is net for each in nets)), (net,)))
        own.found = {id(net): net._changes for nets in carried for net in nets}

    @staticmethod
    def found_key(own: _OwnChange, failure: _KeyFailure) -> bool:
        """Whether what a call found to land, or to try, had changed a net the token whose
        key failed carries, or a net inside one (``_OwnChange.found``)."""
        return own.found is None or any(id(net) in own.found for net in failure.carried)

    @staticmethod
    def own_key(own: _OwnChange, failure: _KeyFailure) -> bool:
        """Whether a call changed itself a net the token whose key failed carries, or a net
        inside one, whose change counts in it: whether one has changed since its own part
        began (``_OwnChange.found``), or what it found had changed none."""
        if not Launching.found_key(own, failure):
            return True
        return own.found is not None and any(own.found.get(id(net)) != net._changes for net in failure.carried)

    @staticmethod
    def thread_limit(net: Net, threads: Optional[int]) -> ThreadLimit:
        """The thread limit a launching call on ``net`` judges by, that of the tree
        ``net`` is in (``ThreadLimits.of_net``): the one it states, kept by the
        tree's outermost net as the one in force in the whole tree until another is
        stated; or, stating none, the one in force, 16 where none was ever stated
        (``ThreadLimits.available``), which it leaves in force."""
        return ThreadLimits.of_net(net, None if threads is None else ThreadLimits._state(net, threads))

    @staticmethod
    def _land_launched(net: Net, launched: Sequence[_Flight], error: BaseException) -> None:
        """Before ``error`` goes on out of a call on ``net`` that launches, land
        each firing in ``launched``, those the call launched or tried again, in launch
        order, whose
        transition function had returned as this began and that no call has landed
        (``Flights._still_to_land``): an inline one, and one on a thread or async that
        has. It waits for no function still running and launches nothing more, as a
        run's round that meets a failure. Each firing the call launched that failed, as
        it landed here or before, is noted on ``error``, in launch order, with where its net is
        from ``net`` unless it is ``net``'s own (``Containment.where``) and its cause beside it, as a run notes one, so that the caller, who gets no handle, sees both;
        then what an observer raised as one landed (``NetEvents.note_raised``), the
        landing whole;
        a key that a landing's change fails is noted on it as the call's change ends
        (``_KeptKeys.change``). The events of the nets inside are gathered into the
        outermost net's log."""
        from petritype.core.waiting import Waits
        observers_raised: list[Exception] = []
        began = net._clock.returns
        for flight in launched:
            if not Flights._still_to_land(flight) or Flights._returned_since(flight, began) or EncapsulatedNets.told(net):
                continue  # refused within a call to an observer, it lands nothing there
            try:
                Flights.land(flight)
            except Exception as raised:  # an observer's, the landing whole
                observers_raised.append(raised)
        for flight in launched:
            outcome = flight.handle.outcome
            if outcome is not None and outcome.error is not None:
                where = "" if flight.net is net else Containment.where(Waits.way_down(net, flight.net))
                error.add_note(
                    f"petritype: {flight.transition.name!r}{where}, which the call launched, failed too: "
                    f"{NetEvents._with_cause(outcome.error)}"
                )
        for raised in observers_raised:
            NetEvents.note_raised(error, raised)
        NestedNets.drain(Containment.outermost(net))

    @staticmethod
    async def fire(
        net: Net, transition: Optional[str] = None, *, wait: bool = False, threads: Optional[int] = None,
        begun: Optional[list[Net]] = None, goes_on: Optional[Callable[[int], bool]] = None,
        chooses: Optional[Callable[[], bool]] = None, due_by: Optional[int] = None, own: Optional[_OwnChange] = None,
        launched_inside: Sequence[Firing] = (),
    ) -> Optional[Firing]:
        """``NetOperations.fire``. An unnamed fire notes in ``begun`` each net
        whose choice it begins, where given. ``goes_on``, given, is asked before each
        try launches (``Flights.launch_due_in``), and
        ``chooses``, given, once what has returned has landed, before a due try launches
        and before an unnamed fire chooses: nothing launches once it says no; such a fire is a
        started net's turn, and so launches every try that comes due before it chooses, and
        chooses nothing while a later try of a firing of ``net`` is in flight (``Flights.tries_again``), or one of
        ``launched_inside``, the firings the run itself launched in the nets inside. ``due_by``
        is as for ``choice``. ``own``, given, gathers what the call changes itself."""
        def may_try(due: int) -> bool:
            return (chooses is None or chooses()) and (goes_on is None or goes_on(due))

        act = "a firing" if transition is None else f"firing {transition!r} by name"
        EncapsulatedNets.ensure_not_driven(net, act)
        await Flights.land_tree(net, act=act)
        tried: list[_Flight] = []
        launched: list[_Flight] = [] if own is None else own.flights
        handle: Optional[Firing] = None
        try:
            thread_limit = Launching.thread_limit(net, threads)
            Flights.launch_due(net, thread_limit, into=tried, goes_on=may_try, until_none_due=chooses is not None)
            if own is not None:
                Launching._own_begins(own)
            flight: Optional[_Flight] = None
            if transition is not None:
                flight = Launching.named(net, transition, thread_limit, act)
            else:
                if chooses is not None and (
                    Flights.tries_again(net) or (launched_inside and Flights.flying_inside(net, launched_inside))
                    or not chooses()
                ):
                    return None
                Launching.none_abandoned(net, act, thread_limit)
                Launching.held(net, act)
                found = await Launching.choice(
                    net, thread_limit, begun=[] if begun is None else begun, into=launched, goes_on=goes_on,
                    due_by=due_by,
                )
                if found is None:
                    return None
                if isinstance(found, Firing):
                    handle = found  # in a net inside, landed already where its function is inline (``_member``)
                else:
                    flight = found
            if flight is not None:
                handle = flight.handle
                launched.append(flight)
                observer_error = flight.observer_error
                if Flights._at_once(flight) and not flight.reserved:
                    with NetEvents.after_launch(observer_error):
                        Flights.land(flight)
                        Flights.try_again(flight, thread_limit, launched, goes_on)
                if observer_error is not None:
                    raise observer_error
        except Exception as error:
            Launching._land_launched(net, [*tried, *launched], error)
            raise
        if wait and handle is not None and handle._flight is not None:
            await Launching._until_launched_ended(net, [handle._flight], tried, launched)
        return handle

    @staticmethod
    async def _until_launched_ended(
        net: Net, flights: Sequence[_Flight], tried: list[_Flight], launched: Sequence[_Flight],
    ) -> None:
        """What a call on ``net`` that launched ``flights`` waits for where it was asked to
        (``Flights.until_ended``). Where that fails, an observer raising as it is told say,
        the call fails as it does before it waits: what it ``launched``, and the firings
        whose tries it launched, ``tried``, land where their functions have returned, and
        those that failed are noted on its error (``_land_launched``)."""
        try:
            await Flights.until_ended(net, flights, tried)
        except Exception as error:
            Launching._land_launched(net, [*tried, *(each for each in launched if each not in tried)], error)
            raise

    @staticmethod
    async def launch(
        net: Net,
        transition: Optional[str] = None,
        *,
        firing: Optional[int] = None,
        value: LaunchValue = None,
        wait: bool = False,
        threads: Optional[int] = None,
        own: Optional[_OwnChange] = None,
    ) -> Firing:
        """``NetOperations.launch``; ``own``, given, gathers what the call changes itself."""
        if (transition is None) == (firing is None):
            raise TypeError("a launch names a transition or a firing: one of the two, not both and not neither")
        value = Launching.checked_value(value)
        Launching.ensure_handed(net, transition, firing, value)
        act = Launching.act(transition, firing)
        EncapsulatedNets.ensure_not_driven(net, act)
        await Flights.land_tree(net, act=act)
        tried: list[_Flight] = []
        launched: list[_Flight] = [] if own is None else own.flights
        try:
            thread_limit = Launching.thread_limit(net, threads)
            Flights.launch_due(net, thread_limit, into=tried)
            if own is not None:
                Launching._own_begins(own)
            flight = Launching.reservation(net, transition, firing, thread_limit, act, value)
            launched.append(flight)
            observer_error = flight.observer_error
            if Flights._at_once(flight):
                with NetEvents.after_launch(observer_error):
                    Flights.land(flight)
                    Flights.try_again(flight, thread_limit, launched)
            if observer_error is not None:
                raise observer_error
        except Exception as error:
            Launching._land_launched(net, [*tried, *launched], error)
            raise
        if wait:
            await Launching._until_launched_ended(net, [flight], tried, launched)
        return flight.handle

    @staticmethod
    async def step(
        net: Net, *, wait: bool = False, threads: Optional[int] = None, own: Optional[_OwnChange] = None,
    ) -> list[Firing]:
        """``NetOperations.step``. Where it fails, an error a designer's function or an
        observer raised, or what no firing catches raised by an inline function of the
        step, its firing ended (``Flights._end_and_raise``), what the step launched
        whose function has returned lands before the error leaves the call
        (``_land_launched``). ``own``, given, gathers what the call changes itself."""
        act = "a step"
        EncapsulatedNets.ensure_not_driven(net, act)
        await Flights.land_tree(net, act=act)
        raised: list[Exception] = []
        tried: list[_Flight] = []
        so_far: list[_Flight] = [] if own is None else own.flights

        def after(flight: _Flight) -> None:
            so_far.append(flight)
            if flight.observer_error is not None:
                raised.append(flight.observer_error)
                raise _StepStopped()

        try:
            thread_limit = Launching.thread_limit(net, threads)
            Flights.launch_due(net, thread_limit, into=tried)
            if own is not None:
                Launching._own_begins(own)
            Launching.none_abandoned(net, act, thread_limit)
            Launching.held(net, act)
            NestedNets.drain(net)
            try:
                launched = Launching.maximal_step(net, thread_limit, after_launch=after)
            except _StepStopped:
                raise raised[0] from None
            for flight in launched:
                if Flights._at_once(flight) and flight.handle.outcome is None and not flight.reserved:
                    Flights.land(flight)
            for flight in launched:
                if Flights._at_once(flight):
                    Flights.try_again(flight, thread_limit, so_far)
        except BaseException as error:
            Launching._land_launched(net, [*tried, *so_far], error)
            raise
        if wait:
            await Launching._until_launched_ended(net, launched, tried, so_far)
        return [flight.handle for flight in launched]

    @staticmethod
    async def wait(net: Net, firings: Sequence[Firing]) -> list[Optional[FiringOutcome]]:
        """``NetOperations.wait``."""
        flights: list[_Flight] = []
        for handle in firings:
            if not isinstance(handle, Firing):
                raise TypeError(f"wait takes the firings fire and step handed back, not {handle!r}")
            flight = handle._flight
            if flight is None:
                continue
            flights.append(flight)
        Flights._ensure_reached(net, flights)
        if any(not flight.reserved or flight.firing_ids.next_try_ms is not None for flight in flights):
            EncapsulatedNets.ensure_not_driven(net, "a wait", landing=True)
            launched: list[_Flight] = []
            try:
                await Flights.until_ended(net, flights, launched)
            except Exception as error:
                Launching._land_launched(net, launched, error)
                raise
        return [handle.outcome for handle in firings]

    @staticmethod
    async def catch_up(
        net: Net, goes_on: Optional[Callable[[int], bool]] = None, *, handed: Optional[list[Firing]] = None,
    ) -> list[Firing]:
        """``NetOperations.catch_up``: with nothing reserved or in flight anywhere in the
        tree, only the returns of abandoned functions are told. ``goes_on``, given, is
        asked before each try due launches (``Flights.launch_due_in``); ``handed`` is as for
        ``Flights.land_net``. Refused as a fire is while a firing has or reads the token that
        carries the net, or its abandoned function keeps it, or a firing holds the net at a
        port (``EncapsulatedNets.ensure_not_driven``)."""
        EncapsulatedNets.ensure_not_told(net, "a catch-up")
        EncapsulatedNets.ensure_not_driven(net, "a catch-up")
        if not Flights._entered(Containment.outermost(net)):
            AbandonedFunctions.notice(net)
            return []
        ended = await Flights.land_tree(net, handed)
        launched: list[_Flight] = []
        try:
            Flights.launch_due(net, ended=ended, into=launched, goes_on=goes_on)
        except Exception as error:
            Launching._land_launched(net, launched, error)
            raise
        return ended

    @staticmethod
    async def until_returned(net: Net) -> None:
        """``NetOperations.until_returned``."""
        await Flights.until_returned(net)

    @staticmethod
    async def cancel_in_flight(net: Net, handed: list[Firing]) -> list[Firing]:
        """``NetOperations.cancel_in_flight``: refused as a fire of ``net`` is where a firing or
        an abandoned function holds it. What had returned as the cancel began in each net of the tree
        ``net`` is in lands first, from the outermost down, and what is out of time
        fails, and what failed between tries, or a cancel left, ends (``_end_waiting``), but in a
        net a firing holds with a token, where it lands or fails once the cancel, or a later
        call, has ended that firing; no try launches, in any net of the tree. The
        landing may give another call a turn, so ``net`` is refused then where a firing
        holds it by now, as before the landing. Then the
        cancel of every other firing under way in ``net`` and the nets inside it, those a firing's tokens carry
        among them (``KeptAnswers.with_firings``), is asked
        (``Flights.ask_cancel``), so that none of them lands, or has a change taken,
        while the cancel gives another its turn to stop; then each is cancelled
        (``Flights.cancel``), all in one change (``NetEvents.one_change``), and no other:
        a firing another call launches in such a turn stays, in whichever net it is; one
        in a net that firing, or an abandoned function, holds is left, its cancel asked, for
        a later call to end (``_Flight.left``), and so is each reserved or between tries it
        had asked where the cancel is interrupted, its own task cancelled in such a turn. A
        net's own firings are cancelled before the nets inside it are looked for
        (``KeptAnswers.depth_first_afresh``): a token a cancelled firing took is back
        in its place by then, so a firing reserved in a net it carries is found, and
        cancelled after it; those of a net another call moves or takes meanwhile, where the
        walk does not find it, come last.
        Hands back every firing of these nets it ended, and every one whose cancel it asked,
        one it left among them (``_Flight.left``), but one another call ended that a cancel
        or a catch-up hands back (``Flights.hand_back``): those landed or failed before the
        cancel first, net by net, then those cancelled; ``handed`` gathers them. What ended in another net of
        the tree is told to that net's observers and log. The events of the nets inside
        are gathered into the outermost net's log after the landing and after the
        cancel, so that its record keeps them in the order they happened
        (``NestedNets.drain``). With nothing under way in the tree, only the returns of
        abandoned functions are told, as by a catch-up."""
        act = "a cancellation"
        EncapsulatedNets.ensure_not_told(net, act)
        EncapsulatedNets.ensure_not_driven(net, act)
        outermost = Containment.outermost(net)
        if not any(each._live for each in Flights.tree(outermost)):
            AbandonedFunctions.notice(net)
            return []
        ended: list[Firing] = []
        cancelled: list[_Flight] = []
        with NetEvents.one_change():
            began = outermost._clock.returns
            # A net is looked for once the net around it has landed, which may let go of it.
            for each in KeptAnswers.depth_first_afresh(outermost, Flights._entered):
                # Handed back where it ended in ``net`` or a net inside it.
                mine = handed if each is net or any(around is net for around in Containment.noted_around(each)) else None
                before = len(handed)
                await Flights.land_net(each, began, mine)
                Flights._end_waiting(each, mine)
                ended.extend(sorted(handed[before:], key=lambda firing: firing.id))
            NestedNets.drain(outermost)
            EncapsulatedNets.ensure_not_driven(net, act)
            looked_in = KeptAnswers.with_firings(net)
            asked = {id(each): list(each._live.values()) for each in looked_in}
            under_way = [flight for flights in asked.values() for flight in flights]
            for flight in under_way:
                # One that failed between tries, returned or passed a limit is still here where its net is held: it
                # fails, or lands, once that is let go.
                if not Flights._fails_between_tries(flight) and not Flights._ends_before_a_cancel(flight):
                    Flights.ask_cancel(flight)
            try:
                # A net whose firings another call ends meanwhile keeps its place in the order.
                for each in KeptAnswers.depth_first_afresh(
                    net, lambda inner: id(inner) in asked or Flights._entered(inner), looked_in,
                ):
                    flights = asked.pop(id(each), [])
                    cancelled.extend(flights)
                    await Flights._end_asked(flights, handed)
                for flights in asked.values():
                    # Their net has left the tree since, all of them ended, or is where the walk did not find it: moved by
                    # another call to where it had been, or taken by a firing one launched.
                    cancelled.extend(flights)
                    await Flights._end_asked(flights, handed)
            except BaseException:
                # Interrupted, its own task cancelled in a turn it gave: the next call that lands ends the rest.
                for flight in under_way:
                    if flight.cancel is not None and flight.reserved:
                        flight.left = True
                raise
            NestedNets.drain(outermost)
        Flights.hand_back(
            [
                flight.handle for flight in cancelled
                if (flight.handle.ended or flight.left) and not flight.handle._handed_back
            ], handed,
        )
        mine = {id(firing) for firing in handed}
        return [*ended, *(flight.handle for flight in cancelled if id(flight.handle) in mine)]


class _StepStopped(Exception):
    """An observer raised at a step's launch: the step goes no further."""


def inner_firing(handle: Firing) -> str | InnerFiring:
    """A handle as the old one-at-a-time step named what it fired: the transition's
    name for the net's own, an ``InnerFiring`` for one inside."""
    if not handle.path:
        return handle.transition
    return InnerFiring(handle.path, handle.transition)


__all__ = ["Firing", "FiringOutcome", "Flights", "Launching", "inner_firing"]
