"""The runner's state machine: one net and the nets inside its tokens, the
protocol's bookkeeping, no I/O.

``Owner`` turns each request, each transition function's return and each abandoned function's
return into the lines the protocol says to write, in order, as plain dicts. It
writes nothing, and reads time only from the clock of the loaded net, made from
``load``'s ``clock`` on the source of real time the net's factory gave it, or the
one the owner is given (``real_time``), so every behaviour can be tested by feeding
it inputs, moving that source by hand (``ManualTime``), and reading what comes out. It mirrors the Rust
runner's ``Owner`` (petritype-rs DESIGN §19.3). It predicts and folds nothing: the
library records both moments of every firing, ``Launched`` and ``Landed`` or
``Failed``, each with the firing's id, a reserved firing's ``Reserved`` before its
``Launched``, and the owner tells what it recorded.

The owner launches with the library's calls: ``fire``, ``step`` and ``launch``,
which launches a firing reserved (``NetOperations``). Each answers at launch, in
whichever net its firing is, so that no request waits while a transition function
runs. Each states no thread limit and is judged by the one in force in the net's tree, which ``load``
states as it builds the net (``ThreadLimits.set``). It holds any number of firings
in flight. While any is in flight it hands the caller one wake, a ``Launch`` in
``Outgoing.launches``: a coroutine that waits, changing nothing, until a call on the
loaded net has something to land (``NetOperations.until_returned``), and resolves to a
``Landing`` the caller passes back through ``completed``, which catches up the loaded
net: it lands what has returned in every net of its tree, then launches the tries due
there, the earliest due first (``NetOperations.catch_up``). A function abandoned
at a time-out or a cancellation is handed out likewise (``Outgoing.returning``), its
return passed back through ``function_returned``, where a call on the net tells it.
Every request is handled when it arrives, a read included, once what has returned by then
has landed as its wake would land it (``Owner._land_first``), so that an answer and the
lines around it do not depend on which came first; what else a request's own call ends, a
firing out of time or the try of one that is due, it tells itself. A ``reset`` or ``load``
then cancels what is in flight (``NetOperations.cancel_in_flight``).

A started net fires one transition at a time, each turn the net's choice, the next
launched once the run's own last firing has ended, and no later try of a firing of the net,
or of one the run launched in a net inside, is in flight: at its landing, or through the
caller's queue (a ``Landing`` with no firing) when it ended within the turn, so that
requests are served between turns. It stops for its own firing's failure, a failing
choice or a refusal of the whole net, and at rest with nothing in flight, as the
library's run does (``_at_rest``): given ``until`` on a clock that stands still it
advances the clock to each instant something is due by then and goes on, and stops at
``until``; without, it stops waiting for the clock, or a ``"24/7"`` net idles. With
nothing to fire and something in flight it waits for a landing. On a clock that moves a
running net is woken by one timer at the earliest instant something comes due in its
tree, a recheck or ``until`` (``_hand_out``), and the next turn launches what came due.
``advance`` and ``set_clock_rate`` move the clock (``NetOperations.advance``,
``set_clock_rate``) and tell ``clock``, then ``enabled``.

Nested nets (PROTOCOL.md §12)
-----------------------------
The owner serves a tree of nets: the outer net the host loaded
and, inside the tokens of its ``nested`` places, inner nets at any depth, each
addressed by a ``path`` or a ``nested_id`` and each with its own
``marking_stamp``, ``enabled`` record, topology and log view. One ``_NetRecord``
per net holds what the protocol keeps about it, built when the owner first
knows of the net: at the load for the nets the factory seeded, at the ``inject``
that carried its token, at the landing of the firing that produced it, which
is when its ``enabled`` baseline is taken. The outer one is ``_Loaded.outer`` and every
method below takes the net it acts on. A firing may be in any net: ``fire``
naming none and a run's turn make one deep step of the loaded net (§12.3), as the
library takes it. An inner net's notifications go out wrapped in
``nested`` with the inner stamp inside and the loaded net's on the
wrapper; the engine delivers inner events to the outer log already wrapped as
``Nested`` records with the path as it stood. A net that a token a firing took or read carries
directly is told who holds it on its own stream, ``held``, at each moment of that firing: an observer
of the loaded net works the line out as the moment happens (``_observe``), since a batch's lines are
written after the moments they tell, and ``_flush`` writes it after that moment's line. ``enabled``
is compared for each net a batch may have changed, found by what changed it (``_reached``).

A path is a list of steps on the wire (§12.1), one per level from the loaded net
down, and inside the owner a tuple of ``wire.PathStep``s: a request's path is checked by
``Paths.parse`` and resolved one step at a time (``_descend``), and the
library's own path, a tuple of its ``PathStep``s with the token id an integer,
becomes the wire's through ``Paths.of_steps``. Progress is per net (§5.4): each
net counts the firings of its own transitions under their own names, and the
outer net's progress says nothing of the firings inside it.

Subnet places (PROTOCOL.md §12.7)
---------------------------------
A place may hold a net of its own, a subnet, reached through
its port places. A subnet is one more inner net in the owner's records, with a
``_NetRecord`` built at the load or reset that builds it and kept until the next,
whose path ends in the step ``{place}``; that record knows the net around it
(``_NetRecord.parent``) and the subnet place it stands in (``_NetRecord.subnet_place``). A
net names its own places by name and the ports of its subnet places by the
library's ``Port`` pair, which every per-place table of a ``_NetRecord`` is keyed by
(``place_nodes``, ``type_names``, ``serializable``, ``nested_places``, a
capture's views); a port's node is its subnet's own place, the one list of
tokens both nets read, and its filter, ids and visible set are the subnet's
(``_owner_of``). A change of a port place is in the markings of two nets, so
the state notification that tells it raises the stamp of the net across the
port as well and carries that stamp (``_cross``), and the net across it has
its ``enabled`` compared too, a net's before the nets inside it.

Reads
-----
A transition function is handed copies of the tokens it takes or reads, unless they
are frozen, and the marking changes only on the owner's turn, at a launch or a
landing, so every read is answered at once, from the live marking at the stamp it
stands at. A taken token is in no place, so ``get_token`` for it answers
``unknown_token``, and a path through it names no net; the nets it carries, held by
its firing, are reached by ``nested_id`` (``_held_nets``), as they stood at the
launch, since a transition function's writes land with its firing. What a state tells
of firings, the firings in flight, the tokens they hold, the nets they hold, what
outranks and why a function was abandoned, is the library's reading
(``NetOperations``), passed on as it is.
"""

from __future__ import annotations

import asyncio
import functools
import inspect
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import takewhile
from types import MappingProxyType
from typing import Any, Awaitable, Callable, Coroutine, Mapping, Optional, Sequence, Union, get_args

from pydantic import TypeAdapter

from petritype.core import events as core_events
from petritype.core.characters import Characters, JsonWords
from petritype.core.clock import LAST_WORDS, Clock, ClockStates, RealTime
from petritype.core.events import CarriedPlace, LaunchedToken, LeftBehind, PlaceKey, Port
from petritype.core.finite_numbers import FiniteNumbers
from petritype.core.firings import _Flight, _OwnChange, Firing, Flights, Launching
from petritype.core.net_components import (
    Containment,
    _NETS_BY_ID,
    _Change,
    _KeptKeys,
    _KeyFailure,
    KeptAnswers,
    AbandonedFunction,
    AbandonedFunctions,
    AmountBeingReadError,
    BeingReadError,
    BelowMinimumError,
    CarrierBusyError,
    ClockNotSimulatedError,
    Counts,
    DueFirstError,
    EncapsulatedNets,
    EncapsulatedNetError,
    FiringCounts,
    FiringIds,
    HeldBack,
    HeldByFiringError,
    HeldTokens,
    InFlightError,
    KeyFailedError,
    NetInTwoPlacesError,
    NoSuchTokenError,
    ParamNotSerializableError,
    ParamTypeMismatchError,
    _ParamUnfitForArc,
    PetritypeError,
    ReachWithoutMostError,
    TypeMismatchError,
    Net,
    NetEvents,
    NetHeldError,
    NetOperations,
    NetClocks,
    NetParams,
    NotDueError,
    NotEnabledError,
    NotReservedError,
    FiringInFlight,
    FiringReserved,
    PlaceFullError,
    PlaceLimits,
    QuantitativePlace,
    QuantitativePlaceError,
    Holder,
    ThreadLimits,
    Transition,
    Place,
    MapPlaceNames,
    NestedNets,
    OutrankedError,
    Outranker,
    TransitionStatus,
    TransitionStatuses,
    SubnetPlace,
    TimedTransitions,
    ThreadLimit,
    NetTimeDeadlines,
    Retries,
    TokenIds,
    TokensBeingReadError,
    FunctionStillRunningError,
    ThreadUnavailableError,
    TransitionFailedError,
    UnfitAmountError,
    UnknownTransitionError,
    WaitingForThreadError,
    WithinToleranceError,
    _AmountArcs,
    _LaterWords,
    _QuantitativePlaces,
    _Refusals,
    _RunWatch,
    _place_words,
    Within,
)
from petritype.core.keys import Filtering, Keys, Query
from petritype.core.net_keys import NetKeys
from petritype.core.quantities import WrittenAmounts
from petritype.core.outside_writes import OutsideWrite, OutsideWrites
from petritype.core.serialisation import JsonForm
from petritype.core.waiting import (
    ClockWaiting, EndReason, Outstanding, WaitedFor, Waiting, WaitingHolder, WaitingToken, Waits,
)
from petritype.runner import protocol as wire
from petritype.runner.protocol import ErrorCode, Lines, Malformed, ProtocolError, Request, Requests
from petritype.runner.registry import NetEntries, NetEntry, Registry
from petritype.runner.translate import (
    JSON_SCALARS, Amounts, ConnectionFilter, Controls, Fills, Labels, LaunchValues, NetNames, Paths, Places, Serializable,
    StrictJson, Tokens, Topologies, TypeNames, WireFilters, WireTimes,
)
from petritype.runtime import (
    AddAmount, Cancel, Command, Extend, Fire, Launch as LaunchCommand, Remove, RemoveAmount, Replace, RunContext, Runner, SetAmount,
    SetParam, SetTokens,
    SwitchOff, SwitchOn, _asked, by_control,
)


# How many entries ``get_log`` keeps (PROTOCOL.md §8).
LOG_CAPACITY = 1000
# ``get_state``'s and ``get_place_tokens``'s default page, and the largest.
DEFAULT_TOKEN_LIMIT = 200
MAX_TOKEN_LIMIT = 1000

METHODS = frozenset({
    "describe", "load", "get_state", "get_place_tokens", "get_token", "fire", "step", "launch", "cancel", "start",
    "stop",
    "reset", "inject", "switch_on", "switch_off", "set_param", "get_log", "shutdown",
    "query", "distinct", "set_filter", "press", "advance", "set_clock_rate", "remove_amount", "set_amount",
})

# Methods that act on the outer net alone (§12.3); a ``path`` or ``nested_id`` on them is refused.
OUTER_ONLY = frozenset({
    "switch_on", "switch_off", "set_param", "start", "stop", "reset", "fire", "step", "press", "advance",
    "set_clock_rate",
})

# The driving requests, those that change the net or whether it runs, which a viewer may number (§6.7).
DRIVING = frozenset({
    "load", "reset", "start", "stop", "fire", "step", "launch", "cancel", "inject", "switch_on", "switch_off",
    "set_param", "press", "advance", "set_clock_rate", "remove_amount", "set_amount",
})
# The longest ``viewer`` and the highest ``request_number``, the last whole number every JSON reader keeps
# exactly; and of how many viewers, the last to have a request applied, the numbers are kept (§6.7).
LONGEST_VIEWER = 100
HIGHEST_REQUEST_NUMBER = 2**53 - 1
VIEWERS_KEPT = 1000

# The highest a page's bounds and ``load``'s ``threads`` may be (PROTOCOL.md §6): what 64 bits hold.
LARGEST_COUNT = 2**64 - 1

# A refused write's reason, by the library's error, as the wire codes it (§3): each kind before the one it is of.
WRITE_REFUSALS: tuple[tuple[Union[type, tuple[type, ...]], ErrorCode], ...] = (
    (EncapsulatedNetError, ErrorCode.ENCAPSULATED_NET),
    (InFlightError, ErrorCode.CARRIER_BUSY),
    (BeingReadError, ErrorCode.TOKENS_BEING_READ),
    (AmountBeingReadError, ErrorCode.AMOUNT_BEING_READ),
    (HeldByFiringError, ErrorCode.HELD_BY_FIRING),
    (PlaceFullError, ErrorCode.PLACE_FULL),
    (BelowMinimumError, ErrorCode.BELOW_MINIMUM),
    (WithinToleranceError, ErrorCode.WITHIN_TOLERANCE),
    (QuantitativePlaceError, ErrorCode.QUANTITATIVE_PLACE),
    (NoSuchTokenError, ErrorCode.UNKNOWN_TOKEN),
    (
        (ParamTypeMismatchError, ParamNotSerializableError, _ParamUnfitForArc, UnfitAmountError),
        ErrorCode.INVALID_PARAMS,
    ),
    ((TypeMismatchError, KeyFailedError, NetInTwoPlacesError, ReachWithoutMostError), ErrorCode.INVALID_TOKEN),
)

# A launch's refusal, by the library's error, as the wire codes it (§3), in the library's order.
REFUSALS: tuple[tuple[type, ErrorCode], ...] = (
    (HeldByFiringError, ErrorCode.HELD_BY_FIRING),
    (UnknownTransitionError, ErrorCode.UNKNOWN_TRANSITION),
    (FunctionStillRunningError, ErrorCode.FUNCTION_STILL_RUNNING),
    (NetHeldError, ErrorCode.NET_HELD),
    (NotReservedError, ErrorCode.NOT_RESERVED),
    (NotEnabledError, ErrorCode.NOT_ENABLED),
    (NotDueError, ErrorCode.NOT_DUE),
    (OutrankedError, ErrorCode.OUTRANKED),
    (TokensBeingReadError, ErrorCode.TOKENS_BEING_READ),
    (AmountBeingReadError, ErrorCode.AMOUNT_BEING_READ),
    (CarrierBusyError, ErrorCode.CARRIER_BUSY),
    (WaitingForThreadError, ErrorCode.WAITING_FOR_THREAD),
    (ThreadUnavailableError, ErrorCode.THREAD_UNAVAILABLE),
)

_log = logging.getLogger(__name__)

CONTINUOUS_MODE = "24/7"


# --- what goes out -------------------------------------------------------------------------


@dataclass(frozen=True)
class Landing:
    """What a ``Launch`` coroutine resolves to, for ``Owner.completed``: the generation
    it belongs to and the wake that ended, when a call on the net has something to
    land; no wake for a run's next turn."""

    generation: int
    wake: Optional[asyncio.Future] = None


@dataclass
class Launch:
    """A wait for the caller to run as a task: await ``coroutine`` and hand the
    ``Landing`` it returns to ``Owner.completed``. The wake at a transition
    function's return, or a run's next turn."""

    coroutine: Coroutine[Any, Any, Landing]


@dataclass(frozen=True)
class Returned:
    """What a ``Returning`` coroutine resolves to: a function the engine abandoned
    returned. Handed back through ``Owner.function_returned``."""

    firing: int
    transition: str


@dataclass
class Outgoing:
    """What one call to the owner produced: ``lines`` to write in order,
    ``launches`` to run, the wake at a transition function's return when a firing
    is in flight and none is out, and one for a run's next turn, ``returning``, a
    coroutine for each function abandoned in this call, which the caller awaits (as
    a task) and whose ``Returned`` it passes back through
    ``Owner.function_returned``, and ``exit`` once ``shutdown`` was answered."""

    lines: list[dict] = field(default_factory=list)
    launches: list[Launch] = field(default_factory=list)
    returning: list[Coroutine[Any, Any, Returned]] = field(default_factory=list)
    exit: bool = False


# --- what the owner keeps ------------------------------------------------------------------


@dataclass
class _PlaceView:
    """One place as of a capture. ``nested`` places render each token's ``nets`` under ``prefix``, the path of the net the
    place belongs to (empty for the loaded net); ``place`` is the node itself, for the keys it derives;
    ``filter`` and ``params`` the connection's projection (§13.4), under which
    only the kept tokens are listed and ``matching`` counts them. A port seen
    from the net around its subnet is viewed as its subnet's place: ``name`` is
    its own name, and ``prefix``, ``filter`` and ``params`` are the subnet's.
    ``net`` and ``key`` are the net the place is listed in and its name for the place,
    a port by its pair, of which a token's ``held_by`` is asked (§5.3), ``loaded``
    the loaded net, whose firings it names without a nested id, and ``keys`` the keys
    the place keeps for each token, index for index (``Keys.kept_at``). ``stamp_of``
    gives the ``marking_stamp`` of a net a token carries, by its id (``Owner._stamp_of``)."""

    name: str
    type_name: str
    ids: list[int]
    tokens: list[Any]
    stamp_of: Callable[[int], int]
    nested: bool = False
    prefix: tuple[wire.PathStep, ...] = ()
    place: Optional[Place] = None
    filter: Optional[ConnectionFilter] = None
    params: dict = field(default_factory=dict)
    net: Optional[Net] = None
    key: Optional[PlaceKey] = None
    loaded: Optional[Net] = None
    keys: list[Optional[dict]] = field(default_factory=list)
    piece: int = 0  # the piece of work that reads the place, for the library's keys
    _kept: Optional[list[int]] = None

    @property
    def count(self) -> int:
        return len(self.tokens)

    def kept(self) -> list[int]:
        """The indices the filter keeps (every index without a filter)."""
        if self._kept is None:
            if self.filter is None or self.place is None:
                self._kept = list(range(min(len(self.ids), len(self.tokens))))
            else:
                self._kept = [
                    index for index in range(min(len(self.ids), len(self.tokens)))
                    if self.filter.keeps(self.place, self.tokens[index], self.params, kept=self.kept_keys(index), piece=self.piece)
                ]
        return self._kept

    @property
    def matching(self) -> Optional[int]:
        return len(self.kept()) if self.filter is not None else None

    def keeps(self, index: int) -> bool:
        return self.filter is None or index in self.kept()

    def kept_keys(self, index: int) -> Optional[dict]:
        """The keys the place keeps for its token at ``index`` (``Keys.kept_at``)."""
        return self.keys[index] if index < len(self.keys) else None

    def entry(self, index: int) -> wire.Token:
        return self.render(self.ids[index], self.tokens[index], self.kept_keys(index))

    def render(self, token_id: int, token: Any, kept: Optional[dict] = None) -> wire.Token:
        """A token of the place as the state lists it, with the firings that hold it,
        of either net at a port, named as seen from ``loaded``, the loaded net; its
        keys ``kept``, those it rests with or was taken with, when given."""
        nets = Tokens.nets(token, self.prefix, self.name, token_id, self.stamp_of) if self.nested else None
        keys = Tokens.keys(self.net, self.place, token, kept, self.piece) if self.place is not None and self.net is not None else None
        held = (
            _holders(NetOperations.token_held_by(self.net, self.key, token_id), self.loaded)
            if self.net is not None and self.key is not None else None
        )
        return Tokens.entry(token_id, token, self.type_name, nets=nets, keys=keys, held_by=held)

    def entries(self, offset: int, limit: int) -> list[wire.Token]:
        """A page of the kept tokens (all of them without a filter)."""
        return [self.entry(index) for index in self.kept()[offset:offset + limit]]

    def total(self) -> int:
        """What a page is relative to: the kept tokens under a filter, else all."""
        return len(self.kept()) if self.filter is not None else self.count


@dataclass
class _Snapshot:
    """A net's marking as of one stamp. ``places`` is keyed as the net names
    its places, a port by its ``Port`` pair, in declaration order with a subnet
    place's ports at its position; ``subnets`` holds each subnet place's entry."""

    marking_stamp: int
    transitions: dict[str, wire.TransitionState]
    places: dict[PlaceKey, _PlaceView]
    progress: wire.Progress
    subnets: dict[str, wire.SubnetEntry] = field(default_factory=dict)


@dataclass
class _NetRecord:
    """One net, outer or inner, and what the protocol keeps about it. The outer
    net's ``nested_id`` is ``None``. Per-place tables are keyed as the net names
    its places: its own by name, the ports of its subnet places by ``Port``. A
    subnet knows the net around it, ``parent``, and its ``subnet_place`` there."""

    net: Net
    ctx: RunContext
    topology: wire.Topology
    type_names: dict[PlaceKey, str]
    serializable: dict[PlaceKey, bool]
    nested_places: set[PlaceKey]
    place_nodes: dict
    marking_stamp: int
    # Where each transition stood when ``enabled`` last told it, or at the baseline.
    last_enabled: dict[str, TransitionStatus]
    nested_id: Optional[int] = None
    parent: Optional["_NetRecord"] = None
    subnet_place: Optional[str] = None
    # The transitions that waited for a thread when ``enabled`` last told them.
    last_waiting: set[str] = field(default_factory=set)
    # Why a place's limit held each transition back when ``enabled`` last told it, by name.
    last_held_back: dict[str, wire.HeldBack] = field(default_factory=dict)
    last_inside: dict[str, wire.WorkInside] = field(default_factory=dict)
    last_failures: dict[str, wire.FailureInside] = field(default_factory=dict)
    # The last path this inner net was found at, for a line about it once it is in no token any more.
    last_path: tuple[wire.PathStep, ...] = ()
    last_progress_at: Optional[datetime] = None
    # The connection's projection of this net (§13.4), and the ids it has been shown.
    filter: Optional[ConnectionFilter] = None
    visible: set[int] = field(default_factory=set)
    net_keys: dict[int, dict[str, bool]] = field(default_factory=dict)  # the library's keys of each token, as last looked at
    # What each firing in flight in this net listed under the filter in its
    # ``launched``, by firing, which its ``failed`` lists too (§13.4).
    launched_shown: dict[int, set[tuple[PlaceKey, int]]] = field(default_factory=dict)

    @property
    def is_outer(self) -> bool:
        return self.nested_id is None


@dataclass
class _Flying:
    """A firing in flight, from the flush that told its ``launched`` to the one that
    tells its ``landed`` or ``failed``, or a firing reserved, from its ``reserved`` to
    its ``launched`` or ``failed``: the nested id of the net it is in (``None`` for
    the outer), its id, transition and the time of its launch (``Launched.launched_at``),
    or of its reservation, and the real time passed then on the source of its net's
    clock (``RealTime.elapsed``), for how long a firing that fails took, and what it
    took, for its log entry, with its ``due_at``, ``deadline_at`` and ``times``; and the
    net it is in, for its landing (``None`` when the owner does not know the net)."""

    net_id: Optional[int]
    firing: int
    transition: str
    launched_at: datetime
    elapsed: float
    consumed: list[core_events.ArcToken] = field(default_factory=list)
    net: Optional[Net] = None
    # When a firing of a timed transition was due, its net-time deadline, and how many
    # times a batch firing does its transition, as its ``reserved`` and ``launched``
    # told them, for its log entry.
    due_at: Optional[datetime] = None
    deadline_at: Optional[datetime] = None
    times: Optional[int] = None
    # The places of its own net where it reserved room, as its ``reserved`` or
    # ``launched`` told them: freed as it ends, a change of each that is a port (§12.7).
    room: tuple[PlaceKey, ...] = ()
    # The places of its own net where it read a token, as its ``reserved`` or ``launched``
    # told them: who holds each changes with the firing, a change of each that is a port.
    read: tuple[PlaceKey, ...] = ()


@dataclass(frozen=True)
class _Holding:
    """A net that a token a firing took or read carries directly (PROTOCOL.md §12.3):
    the net, the token's place as the firing's net names it, the token's id, the net's
    name in the token, whether the firing took the token, and the places of the net where
    the firing reserved room."""

    net: Net
    place: PlaceKey
    token: int
    name: str
    took: bool
    room: tuple[str, ...] = ()


@dataclass(frozen=True)
class _HeldNote:
    """A ``held`` line (§7.1), worked out at the moment it tells (``Owner._observe``)
    and written as its moment's line is (``Owner._flush``): the net, its path then, who
    holds it then, and the places whose ``coming`` changed, with their values then."""

    net: Net
    path: tuple[wire.PathStep, ...]
    held_by: list[wire.HeldBy]
    places: Optional[list[wire.HeldPlace]]


@dataclass(frozen=True)
class _AsPlaced:
    """A token as a ``landed``, ``added`` or ``mutated`` tells it (§7.1): its label, its
    fill and its keys, ``None`` where it has none."""

    label: str
    fill: Optional[str]
    keys: Optional[dict]


@dataclass(frozen=True)
class _AtEvent:
    """What an event's line tells, read at the moment of the event (``Owner._observe``)
    and told as the line is written (``Owner._flush``), by which time the call that made
    the event may have taken a token it placed again, replaced it or moved it: each token
    a ``landed``, ``added`` or ``mutated`` names, as it stood (``_AsPlaced``), and
    whether the connection's filter keeps it as it stood, where a filter covers its net
    (``Owner._judged``); and the tokens a ``reserved`` or ``launched`` took or read, where
    it holds room in, or was held back by, a place of a net one of them carries, which
    names that net (``Owner._named``). Each by place and id. And whether the transition of
    a firing that ended has no transition function, so that no time was spent in one (§7.1)."""

    placed: dict[tuple[PlaceKey, int], _AsPlaced] = field(default_factory=dict)
    kept: dict[tuple[PlaceKey, int], bool] = field(default_factory=dict)
    values: dict[tuple[PlaceKey, int], Any] = field(default_factory=dict)
    no_function: bool = False


@dataclass
class _Pending:
    """An answer to a ``fire``, ``step`` or ``launch`` with ``wait``, which waits until each
    of its firings in flight has ended; with the
    firings it reserved, which no answer waits for, the net inside a ``launch``
    addressed, which the answer names, and the keys that failed as one of its firings
    ended (``Owner._to_answers``), which make it ``key_failed``."""

    request_id: str
    entries: list[tuple[tuple[Optional[int], int], wire.FiringEntry]]
    reserved: list[wire.FiringEntry] = field(default_factory=list)
    record: Optional[_NetRecord] = None
    keys_failed: list[_KeyFailure] = field(default_factory=list)


@dataclass(frozen=True)
class Beat:
    """What a ``heartbeat`` tells (PROTOCOL.md §7.2), the library's reading of the
    loaded net's tree (``NetOperations.in_flight_summary``), the one a state reads: the
    firings in flight, the abandoned functions that make it refuse launches, the
    firing in flight launched earliest, with the ``path`` and ``nested_id`` of its net
    when that is a net inside, and the firings reserved. A value, so the heartbeat
    thread can keep it."""

    in_flight: int = 0
    abandoned: int = 0
    longest: Optional[wire.Longest] = None
    reserved: int = 0
    between_tries: int = 0


@dataclass
class _Entry:
    """A log entry and the nested ids from the outer net down to the net it was
    in (empty for the outer net), for ``get_log`` with a path."""

    line: wire.LogEntry
    chain: tuple[int, ...]


@dataclass
class _Loaded:
    """One generation of one net, the inner nets seen so far, and what the
    protocol keeps about them."""

    entry: NetEntry
    params: dict
    outer: _NetRecord
    inner: dict[int, _NetRecord] = field(default_factory=dict)
    # The nets that left their place and are at rest in none, by ``net_id``: held by a firing, until it lets go of
    # them (``Owner._know_moved``).
    away: dict[int, Net] = field(default_factory=dict)
    # The controls of this generation, ``{name: ControlSpec}`` (the entry's, resolved at the build).
    controls: dict = field(default_factory=dict)
    # The thread limit ``load`` stated, which a ``reset`` states again; ``None`` where it stated none.
    threads: Optional[int] = None
    # The clock ``load`` chose, which a ``reset`` makes again as it was loaded.
    clock: Clock = field(default_factory=Clock.real)
    running: bool = False
    # The firings in flight, by ``(nested id or None, firing)``, in the order told.
    flying: dict[tuple[Optional[int], int], _Flying] = field(default_factory=dict)
    # The firings reserved, likewise, each with what it took and when it was reserved.
    reserved: dict[tuple[Optional[int], int], _Flying] = field(default_factory=dict)
    # The firings between tries, likewise, from a ``try_failed`` to the next ``try_launched``.
    between: dict[tuple[Optional[int], int], _Flying] = field(default_factory=dict)
    # The answers that wait for their firings, and how each firing ended as its line told it.
    pending: list[_Pending] = field(default_factory=list)
    ends: dict[tuple[Optional[int], int], dict] = field(default_factory=dict)
    # The future that ends the wake handed out early, while one is out (``Launch``).
    wake: Optional[asyncio.Future] = None
    # The instant, on the net's clock in milliseconds, that wake is handed out for, a
    # due instant, a recheck, a try or ``until``, ``None`` for none (``_hand_out``); and
    # the last such instant a wake came at, since one comes once for each.
    wake_at: Optional[int] = None
    timed_at: Optional[int] = None
    # What the net's clock read as the call going on, or the last, began: a try due by then
    # was looked for in it, and one that came due since may not have been (``_tries_timer``);
    # and whether that call, a request, launched or cancelled a firing, or changed the net,
    # or met a failure that stops the run, which may have let go since of what held back a
    # try due before.
    looked_at: Optional[int] = None
    let_go: bool = False
    # What the request going on, one that launches or cancels, changes itself, beside what it
    # finds to land or to try, for the keys that failed in it (``_request_keys``); ``None``
    # for any other call, which lands nothing.
    own: Optional[_OwnChange] = None
    # The instant a run goes until (``start``'s ``until``), in milliseconds on the net's
    # clock, while one is running; and, on a clock that moves, once the run's turn at
    # ``until``, its last, launched something, the nets whose choice that turn began,
    # whose answers the run's end reads (``_drive``, ``_ends_at_until``).
    until: Optional[int] = None
    until_turn: Optional[list[Net]] = None
    # Whether the clock came to ``until`` while a firing held the run, which then launches
    # nothing more and stops once its own firing has ended (``_look_at_until``); and
    # whether a try due was held back so, or came due only after ``until``, for the runner
    # to launch once the run has stopped (``_after``).
    over: bool = False
    tries_held: bool = False
    # The run's own last firing, and whether its next turn has been handed out.
    run_firing: Optional[Firing] = None
    # Those the run launched in the nets inside, until each has ended: a later try of one holds the run too.
    run_inside: list[Firing] = field(default_factory=list)
    turn_due: bool = False
    # Whether the run's last turn fired nothing and went on to a turn more (``_a_turn_more``).
    went_on: bool = False
    # The firings that failed in the tree while the net ran, a cancelled one left out, in
    # the order told, until the call that saw them settles (``_settle``); and what tells
    # them, watching the net for this generation (``Flights.watch``).
    failures: list[Firing] = field(default_factory=list)
    told: Optional[_RunWatch] = None
    # The keys that failed as the run, or what a wake or a request landed while it ran,
    # changed a net a token carries, until the call that met them settles (``_settle``):
    # they stop the run, ``key_failed`` (``Owner._stop_keys``).
    keys_failed: list[_KeyFailure] = field(default_factory=list)
    # The try due that a wake, or a turn's catch-up, could launch no thread for, until the
    # call that met it settles (``_settle``): the answer that waits for its firing tells
    # it, and it stops the run, or else a notification tells it.
    no_thread: Optional[ThreadUnavailableError] = None
    # The same of a try a request's call found due, which that request's answer tells
    # (``_launching``): so does the answer that waits for its firing.
    no_thread_answered: Optional[ThreadUnavailableError] = None
    # The threads in use, and whether the system refuses a thread, as ``enabled`` last
    # told them (§7.2).
    last_in_use: list[tuple[int, int]] = field(default_factory=list)
    last_refused: bool = False
    # The firings ended abandoned, by ``(nested id or None, firing)``, until their
    # functions are told returned: what they hold changes then (§12.7).
    keeping: dict[tuple[Optional[int], int], _Flying] = field(default_factory=dict)
    # The nets each firing holds through a token it took or read, by the ``net_id`` of the
    # firing's net and the firing's id, from its take until it lets them go (``_Holding``).
    holding: dict[tuple[int, int], list[_Holding]] = field(default_factory=dict)
    # Those of them that are between tries, as the events have told so far.
    holding_between_tries: set[tuple[int, int]] = field(default_factory=set)
    # The places of the subnets that the abandoned function of a firing keeps, by the same key, until it returns.
    kept_subnets: dict[tuple[int, int], tuple[str, ...]] = field(default_factory=dict)
    # The ``held`` lines of each event, by the event's ``id``, kept with the event until
    # the batch that holds it is written (``_observe``, ``_flush``).
    held_notes: dict[int, tuple[Any, list[_HeldNote]]] = field(default_factory=dict)
    # What the line of each event of a batch tells, read at the event (``_AtEvent``), by
    # the event's ``id``, kept with the event until the batch that holds it is written
    # (``_observe``, ``_flush``).
    at_events: dict[int, tuple[Any, _AtEvent]] = field(default_factory=dict)
    # The observer that works the ``held`` lines out, and what each line tells, as their
    # moments happen.
    observation: Any = None
    log: deque = field(default_factory=lambda: deque(maxlen=LOG_CAPACITY))
    log_seq: int = 0
    idle: bool = False


# --- the owner -----------------------------------------------------------------------------


class Owner:
    """The runner's state machine (see the module docstring). Feed it requests with
    ``handle``, the ``Landing`` of each ``Launch`` with ``completed`` and the returns
    of abandoned functions with ``function_returned``; write the ``lines`` each
    returns, run its ``launches`` and ``returning`` as tasks, stop on ``exit``.
    ``real_time``, when given, is the source of real time of every clock it gives a
    net it loads; otherwise a loaded net's clock reads the source its factory gave
    it (``NetOperations.set_clock``), the machine's unless it gave one."""

    def __init__(self, registry: Registry, real_time: Optional[RealTime] = None):
        self.registry = registry
        self.real_time = real_time
        # Loads and resets so far: 0 until the first load.
        self.generation = 0
        # The outer net's stamp carries across load and reset (PROTOCOL.md §4).
        self._carried_stamp = 0
        # How often ``running`` has changed, which goes on across load and reset too
        # (``_set_running``).
        self.running_stamp = 0
        self._loaded: Optional[_Loaded] = None
        # The abandoned functions whose return the caller has been handed to await
        # (``Outgoing.returning``), each with the generation it was abandoned in,
        # until each is told returned.
        self._watching: list[tuple[AbandonedFunction, int]] = []
        # The highest ``request_number`` applied from each viewer, the viewer whose request
        # was applied last at the end, kept across load and reset (``_judge_number``).
        self._numbers: dict[str, int] = {}

    # --- read-only views for the io layer ---

    @property
    def marking_stamp(self) -> int:
        return self._loaded.outer.marking_stamp if self._loaded is not None else self._carried_stamp

    @property
    def running(self) -> bool:
        return self._loaded is not None and self._loaded.running

    def _run_told(self) -> dict:
        """``running`` and ``running_stamp`` as a line or a result carries them (PROTOCOL.md §4)."""
        return {"running": self.running, "running_stamp": self.running_stamp}

    def _result(self, request_id: str, result: dict, out: Outgoing) -> None:
        """Answer with ``result``, built as a plain dict, and what ``_run_told`` gives, which
        every result but those of ``describe`` and ``shutdown`` carries (PROTOCOL.md §6)."""
        out.lines.append(Lines.result(request_id, {**result, **self._run_told()}))

    def _set_running(self, running: bool) -> None:
        """Say whether the loaded net runs, the one writer of ``_Loaded.running``:
        ``running_stamp`` rises by one where that changes, whatever changed it, and
        stays where it does not, at a ``stop`` of a net at rest say."""
        if self._loaded.running != running:
            self._loaded.running = running
            self.running_stamp += 1

    @property
    def loaded(self) -> bool:
        return self._loaded is not None

    @property
    def airborne(self) -> bool:
        """Whether a firing is in flight anywhere in the loaded net, as its lines told it."""
        return self._loaded is not None and bool(self._loaded.flying)

    @property
    def beat(self) -> Optional[Beat]:
        """What a ``heartbeat`` tells now (``Beat``), ``None`` with no net loaded."""
        loaded = self._loaded
        if loaded is None:
            return None
        summary = NetOperations.in_flight_summary(loaded.outer.net)
        found = summary.longest
        if found is None:
            return Beat(
                summary.in_flight, summary.abandoned, reserved=summary.reserved, between_tries=summary.between_tries,
            )
        inner = found.net is not loaded.outer.net
        return Beat(summary.in_flight, summary.abandoned, wire.Longest(
            firing=found.firing, transition=found.transition, launched_at=_iso(found.launched_at),
            path=list(Paths.of_steps(found.path)) if inner else None,
            nested_id=str(found.net.net_id) if inner else None, cancel_asked=found.cancel_asked or None,
        ), reserved=summary.reserved, between_tries=summary.between_tries)

    def describe(self) -> dict:
        return self.registry.describe().wire()

    # --- inputs ---

    async def handle(self, request: Union[dict, Request, Malformed]) -> Outgoing:
        """One request (a decoded JSON object, or one already parsed), served once what
        has returned has landed (``_land_first``)."""
        out = Outgoing()
        parsed = Requests.parse(request) if isinstance(request, dict) else request
        if isinstance(parsed, Malformed):
            out.lines.append(Lines.error(parsed.id, ErrorCode.INVALID_PARAMS, parsed.message))
            return out
        self._begins()
        self._look_at_until()
        await self._land_first(out)
        if await self._serve(parsed, out):
            return out
        await self._after(out)
        return out

    async def completed(self, landing: Landing) -> Outgoing:
        """The wake ended, a call on the net having something to land: catch up the
        loaded net's tree (``_catch_up``), answer what waited, and keep a running net
        going. A ``Landing`` with no wake is a run's next
        turn, taken once what has returned has landed (``_land_first``); one of a wake no
        longer out changes nothing."""
        out = Outgoing()
        loaded = self._loaded
        if loaded is None or landing.generation != self.generation:
            return out  # of a generation a load or a reset has replaced
        self._begins()
        if landing.wake is None:
            loaded.turn_due = False
            self._look_at_until()
            await self._land_first(out)
        else:
            if landing.wake is not loaded.wake:
                return out  # handed back already, or another handed out in its place
            self._wake_came()
            self._look_at_until()
            await self._catch_up(out)
        await self._after(out)
        return out

    async def function_returned(self, returned: Returned) -> Outgoing:
        """A function the engine abandoned returned: unless an input since has told it, the
        runner catches up the loaded
        net (``_land_first``), which tells the return, its ``function_returned`` written by
        the net its firing was in, and launches a try the function held, due in any net
        of the tree; and the net, free to launch once every abandoned function has
        returned, keeps going."""
        out = Outgoing()
        if self._loaded is None:
            return out
        self._begins()
        self._look_at_until()
        await self._land_first(out)
        await self._after(out)
        return out

    async def _land_first(self, out: Outgoing) -> None:
        """What every input but a wake does before anything of its own: where a function
        has returned and no input has landed it (``Flights.any_returned``), do what its
        wake would, as if that had come first. What has returned lands, each key is asked,
        the changes are told, the answers they complete are written, and a running net
        stops on what failed (``_catch_up``, ``_settle``). The wake out has then come. A
        run's next turn is left to the end of the input, so that a ``stop`` is heard
        before the net fires again."""
        loaded = self._loaded
        if loaded is None or not Flights.any_returned(loaded.outer.net):
            return
        if loaded.wake is not None:
            if not loaded.wake.done():
                loaded.wake.set_result(None)  # what it hands back changes nothing (``completed``)
            self._wake_came()
        await self._catch_up(out, telling=True)
        await self._settle(out)

    def _wake_came(self) -> None:
        """The wake handed out has come, and with it the instant it was handed out for, if
        the clock reads it."""
        loaded = self._loaded
        if loaded.wake_at is not None and ClockStates.reading(loaded.outer.net._clock) >= loaded.wake_at:
            loaded.timed_at = loaded.wake_at
        loaded.wake = loaded.wake_at = None

    async def _catch_up(self, out: Outgoing, *, telling: bool = False) -> None:
        """Catch up the loaded net (``NetOperations.catch_up``) where a net of its tree
        has a firing in flight or between tries, or one a cancel left there to end
        (``_left_timer``), or ``telling``, to tell a return: in
        every net of the tree, from the loaded net down, it tells every return, lands
        what has returned and fails what is out of time, then launches the tries due,
        the earliest due first, then from the loaded net down, then the lower firing
        id; tell each. A key that fails as what lands changes a net a token carries
        (``_KeptKeys.collected``) is told as no request made the change (``_keys_met``),
        and a try the machine gives no thread for as the call settles (``_settle``). For a
        run past its ``until`` no try launches, or, at the run's last wake, only one that
        was due by then (``_goes_on``)."""
        loaded = self._loaded
        at_until = self._until_reached() and not loaded.over
        goes_on = self._goes_on(at_until)
        with _KeptKeys.collected() as change:
            if telling or any(
                flying.net is not None for flying in (*loaded.flying.values(), *loaded.between.values())
            ) or self._left_timer() is not None:
                try:
                    await Launching.catch_up(loaded.outer.net, goes_on)
                except ThreadUnavailableError as error:
                    loaded.no_thread = error
                except Exception:  # an observer of the program's; the call is whole
                    _log.exception("catching up a net raised")
        events = self._flush(out)
        if goes_on is not None and not at_until and _launches_in(events) and self._until_passed():
            loaded.over = loaded.tries_held = True  # an inline try ran as ``until`` passed
        self._keys_met(change.failures, events, out)

    def _begins(self) -> None:
        """A call begins: note what the net's clock reads (``_Loaded.looked_at``), and that it
        has launched and cancelled nothing yet."""
        loaded = self._loaded
        if loaded is not None:
            loaded.looked_at, loaded.let_go = ClockStates.reading(loaded.outer.net._clock), False
            loaded.own = None

    def _look_at_until(self) -> None:
        """As a call begins, before it lands anything: a run whose clock has passed its
        ``until`` with its own firing in flight, or with a firing whose function returned
        only then not landed yet, launches nothing more (``_Loaded.over``), as the
        library's run a firing held past its instant (``rules/time.md`` 21)."""
        loaded = self._loaded
        if loaded is None or loaded.over or not self._until_passed():
            return
        own = loaded.run_firing
        assert loaded.until is not None
        loaded.over = (own is not None and own.outcome is None and not own.between_tries) \
            or Flights.returned_after(loaded.outer.net, loaded.until)

    def _until_passed(self) -> bool:
        """Whether the clock of a running net given ``until``, one that moves, reads later
        than it."""
        loaded = self._loaded
        return self._until_reached() and ClockStates.reading(loaded.outer.net._clock) > loaded.until

    def _goes_on(self, at_until: bool) -> Optional[Callable[[int], bool]]:
        """What a running net asks before a try launches on its own, handed the instant it
        was due: whether nothing failed that ends the run (``_met_a_failure``), and its
        ``until``, if any, has not passed, or, ``at_until``, for a wake or a
        turn that begins once the clock reads it, the run's last, whether the try was due
        by then. A try held back by ``until`` is noted (``_Loaded.tries_held``); one a
        failure holds back is free to launch once the run has stopped, as in any net not
        running: by the next call that lands, which on a clock that moves the runner makes
        at once (``_Loaded.let_go``). ``None``, every try launching, for a net not running."""
        loaded = self._loaded
        until = loaded.until
        if not loaded.running:
            return None

        def goes_on(due: int) -> bool:
            if self._met_a_failure():
                loaded.let_go = True
                return False
            if until is None or (due <= until if at_until else not self._until_passed()):
                return True
            loaded.tries_held = True
            return False

        return goes_on

    def _met_a_failure(self) -> bool:
        """Whether a running net has met, in the call going on, a failure that ends its
        run (``_settle``), after which the run launches nothing (``rules/firing.md`` 4):
        a firing that failed, or a key that failed as the call changed a net a token
        carries, worked out now."""
        change = _KeptKeys._now()
        return bool(self._loaded.failures) or (change is not None and _KeptKeys.failed_so_far(change))

    async def _after(self, out: Outgoing) -> None:
        """What every call ends with: the answers that waited for what ended
        (``_settle``), a running net kept going (``_drive``), whose turn lands
        what has returned first, so the answers are looked at again, before its stop
        where it stops (``_answer_pending``); a try the run held back past its ``until``
        launched, once it has stopped, as a wake launches one of a net not running; and
        the waits
        handed out: the wake, and one for each function abandoned (``_hand_out``)."""
        await self._settle(out)
        await self._drive(out)
        await self._settle(out)
        loaded = self._loaded
        if loaded is not None and loaded.tries_held and not loaded.running:
            loaded.tries_held = False
            await self._catch_up(out)
            await self._settle(out)
        self._hand_out(out)

    def _hand_out(self, out: Outgoing) -> None:
        """The wake at a transition function's return, a ``Launch``, while a firing is
        in flight and none is out, and a ``returning`` for each function abandoned in
        the loaded net's tree that the caller does not await yet. One wake does for
        every firing: a transition function started while it is out has it look again,
        and it ends too at the earliest real-time limit or net-time deadline of a
        firing in flight. A net running on a clock that moves wakes too at the
        earliest instant in its tree that something comes due (``_timer``), once for
        each, so that its next turn launches it; a net not running, and a net on a
        clock that stands still, sets no such timer. A wake out that would come later
        than that instant, handed out before a ``start`` or a change brought it
        nearer, is ended and another handed out in its place."""
        loaded = self._loaded
        if loaded is None:
            return
        timers = (self._timer(), self._tries_timer(), self._left_timer())
        at = min((each for each in timers if each is not None), default=None)
        if loaded.wake is not None and at is not None and (loaded.wake_at is None or at < loaded.wake_at):
            if not loaded.wake.done():
                loaded.wake.set_result(None)  # what it hands back changes nothing (``completed``)
            loaded.wake = None
        if loaded.wake is None and (loaded.flying or at is not None):
            loaded.wake, loaded.wake_at = asyncio.get_running_loop().create_future(), at
            out.launches.append(Launch(_until_returned(loaded.outer.net, loaded.wake, self.generation, at)))
        self._watch(out)

    def _timer(self) -> Optional[int]:
        """The instant a running net on a clock that moves is next woken at, in
        milliseconds on its clock, later than the last it woke at (``_Loaded.timed_at``), or
        ``None``: the earliest of the due instants of the timed transitions waiting in
        its tree (``TimedTransitions.earliest``), the instants a transition that reads
        external state is asked again (``KeptAnswers.earliest``), and the run's
        ``until``. One timer for the earliest in the tree; none for a net not running
        or on a clock that stands still, which only ``advance`` moves, nor once the
        clock reads ``until``, where the run stops as its turn ends (``_drive``)."""
        loaded = self._loaded
        net = loaded.outer.net
        if not loaded.running or ClockStates.stands_still(net._clock) or self._until_reached():
            return None
        after = loaded.timed_at
        found = TimedTransitions.earliest(net, after=-1 if after is None else after)
        wakes = [
            *(() if found is None else (found.at,)),
            *(at for at in (KeptAnswers.earliest(net, after=after), loaded.until) if at is not None
              and (after is None or at > after)),
        ]
        return min(wakes, default=None)

    def _tries_timer(self) -> Optional[int]:
        """The instant a net on a clock that moves is next woken at for a firing
        between tries, running or not, in milliseconds on its clock: the earliest next
        try or deadline of one, so that a call lands and launches it (``Retries``);
        ``None`` for none, and on a clock that stands still, which only ``advance``
        moves. One due already as this call began, held up, wakes nothing. One that came due
        since, which the call did not look for again, wakes at once, and so does one, a
        try or a deadline in a net a firing held, that was held up and is not once a
        request has launched or cancelled a firing, or switched its transition on, or
        shortened its wait (``_apply``), or once a failure that held it back has stopped
        the run (``_goes_on``). One whose wait failed when a parameter changed fails at
        the next call that lands, its transition switched on or off, and wakes at once,
        in a net a firing holds once that lets go."""
        loaded = self._loaded
        net = loaded.outer.net
        if not loaded.between or ClockStates.stands_still(net._clock):
            return None
        looked = loaded.looked_at if loaded.looked_at is not None else ClockStates.reading(net._clock)
        wakes: list[int] = []
        for flying in loaded.between.values():
            if flying.net is None:
                continue
            for flight in Flights.between_tries(flying.net):
                if flight.handle.id != flying.firing:
                    continue
                if flight.firing_ids.wait_failure is not None:
                    if HeldTokens.held_still(flying.net) is None:
                        wakes.append(looked)
                    continue
                due, deadline = Retries.due_at(flying.net, flight), NetTimeDeadlines.due_at(flight)
                wakes += [at for at in (due, deadline) if at is not None and at > looked]
                if loaded.let_go and due is not None and due <= looked \
                        and not AbandonedFunctions.in_tree(flying.net, sweep=False) and not Flights._held(flying.net) \
                        and ThreadLimits.fits_function(ThreadLimits.of_net(flying.net), flight.transition):
                    wakes.append(due)
                if loaded.let_go and deadline is not None and deadline <= looked \
                        and HeldTokens.held_still(flying.net) is None:
                    wakes.append(deadline)
        return min(wakes, default=None)

    def _left_timer(self) -> Optional[int]:
        """The instant a net on a clock that moves is next woken at for a firing, reserved
        or between tries, that a cancel had asked and left (``_Flight.left``), one the
        program made on the runner's net: at once, so that a call lands and ends it, in a
        net a firing holds once that lets go; ``None`` for none, and on a clock that stands
        still."""
        loaded = self._loaded
        net = loaded.outer.net
        if ClockStates.stands_still(net._clock) or not KeptAnswers.has_firings(net):
            return None
        if any(
            flight.left and HeldTokens.held_still(each) is None
            for each in KeptAnswers.with_firings(net) for flight in each._live.values()
        ):
            return loaded.looked_at if loaded.looked_at is not None else ClockStates.reading(net._clock)
        return None

    def _watch(self, out: Outgoing) -> None:
        """Hand the caller a ``returning`` for each function abandoned in the loaded
        net's tree that it does not await yet (``AbandonedFunctions``), kept with the
        generation it was abandoned in."""
        self._watching = [(record, generation) for record, generation in self._watching if not record.told]
        for record in AbandonedFunctions.in_tree(self._loaded.outer.net, sweep=False):
            if not any(record is watched for watched, _generation in self._watching):
                self._watching.append((record, self.generation))
                out.returning.append(_returning(record))

    def _generation_of(self, record: AbandonedFunction) -> Optional[int]:
        """The generation an abandoned function's firing was of, when it is an earlier
        one than the loaded net's (§6.3); ``None`` for the loaded net's own."""
        for watched, generation in self._watching:
            if watched is record:
                return generation if generation != self.generation else None
        return None

    # --- dispatch ---

    async def _serve(self, request: Request, out: Outgoing) -> bool:
        """Answer one request. True when it was ``shutdown``. A request on the loaded
        net is one change (``_KeptKeys.collected``): where a key of a token whose net it
        changed fails, the change stands, its lines are written as usual, and the key is
        told as ``_request_keys`` says, by its answer where the change was its own. A ``load`` and a ``reset`` run a factory, whose
        calls are a program's own, each raising what fails in it. A driving request with a number is judged by it before anything
        else it asks (``_judge_number``), and takes it once it is applied: answered with a
        result, now or as its firings end, or with an error that leaves its change or a
        launch standing (``ProtocolError.applied``, ``_left_standing``, ``_take_number``)."""
        request_id, method, params = request.id, request.method, request.params
        if method not in METHODS:
            out.lines.append(Lines.error(request_id, ErrorCode.UNKNOWN_METHOD, f"no such method: {method!r}"))
            return False
        if not isinstance(params, dict):
            out.lines.append(Lines.error(request_id, ErrorCode.INVALID_PARAMS, "params must be an object"))
            return False
        change = None
        number: Optional[tuple[str, int]] = None
        applied = True
        before = self._standing()
        try:
            if ("request_number" in params or "viewer" in params) and method in DRIVING:
                number = self._judge_number(params)
            if method == "describe":
                out.lines.append(Lines.result(request_id, self.describe()))
            elif method == "shutdown":
                out.lines.append(Lines.result(request_id, {"status": "ok"}))
                out.exit = True
                return True
            elif method == "load":
                await self._load(request_id, params, out)
            elif self._loaded is None:
                raise ProtocolError(ErrorCode.NOT_LOADED, f"{method} needs a loaded net")
            elif method in OUTER_ONLY and ("path" in params or "nested_id" in params):
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{method} acts on the outer net: no path or nested_id")
            elif method == "reset":  # a factory's net, whose calls are the program's own
                await self._reset(request_id, params, out)
            else:
                with _KeptKeys.collected() as change:
                    done = getattr(self, f"_{method}")(request_id, params, out)
                    if inspect.isawaitable(done):
                        await done
                self._request_keys(request_id, change.failures, out)
        except ProtocolError as error:
            self._unanswered(request_id, change, out)
            applied = error.applied or error.code is ErrorCode.INTERNAL and self._left_standing(before, out)
            out.lines.append(Lines.error(request_id, error.code, error.message, error.data))
        except Exception as error:  # the owner must survive anything a handler meets
            self._unanswered(request_id, change, out)
            applied = self._left_standing(before, out)
            out.lines.append(Lines.error(
                request_id, ErrorCode.INTERNAL, f"{type(error).__name__}: {self._said(error)}",
            ))
        if number is not None and applied:
            self._take_number(*number)
        return False

    def _standing(self) -> tuple:
        """What a request changes, to be compared before and after it (``_left_standing``):
        the generation, how often ``running`` has changed, the loaded net's count of
        changes, in it or a net inside it (``Net._gen``), and where its clock was last put
        and at what rate, which a clock's own movement leaves as they are."""
        if self._loaded is None:
            return (self.generation,)
        net = self._loaded.outer.net
        return self.generation, self.running_stamp, net._gen, net._clock.base, net._clock.rate

    def _left_standing(self, before: tuple, out: Outgoing) -> bool:
        """Whether a request answered ``internal`` left a change standing, ``before`` what
        ``_standing`` gave as it came: an observer the program attached with
        ``stop_on_failure`` raised as it was told of the change, say. The change's lines
        are then written, before the answer."""
        if self._standing() == before:
            return False
        try:
            self._flush(out)
        except Exception:  # what broke the request may break the telling too
            _log.exception("telling what a request changed raised")
        return True

    def _judge_number(self, params: dict) -> tuple[str, int]:
        """The ``viewer`` and ``request_number`` of a driving request that carries either
        (PROTOCOL.md §6.7): ``invalid_params`` for one without the other or a value of
        another kind, a number with a fraction written among them, and ``overtaken`` for a
        number at or below the highest applied from that viewer, its ``data`` saying which
        that is and whether the net runs."""
        if "viewer" not in params or "request_number" not in params:
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS, 'a request carries "viewer" and "request_number" together, or neither',
            )
        viewer, number = params["viewer"], params["request_number"]
        if not isinstance(viewer, str) or not 1 <= len(viewer) <= LONGEST_VIEWER:
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS, f'"viewer" must be a string of 1 to {LONGEST_VIEWER} characters',
            )
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= HIGHEST_REQUEST_NUMBER:
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS,
                f'"request_number" must be a whole number from 1 to {HIGHEST_REQUEST_NUMBER}, not {JsonWords.of(number)}',
            )
        last_applied = self._numbers.get(viewer, 0)
        if number <= last_applied:
            raise ProtocolError(
                ErrorCode.OVERTAKEN,
                f"request {number} of viewer {viewer!r} is overtaken: its request {last_applied} is applied already",
                {"last_applied": last_applied, **self._run_told()},
            )
        return viewer, number

    def _take_number(self, viewer: str, number: int) -> None:
        """A request of ``viewer`` numbered ``number`` was applied: the highest from it. A
        viewer is forgotten once ``VIEWERS_KEPT`` others have had one applied since."""
        self._numbers.pop(viewer, None)
        self._numbers[viewer] = number
        if len(self._numbers) > VIEWERS_KEPT:
            del self._numbers[next(iter(self._numbers))]

    def _key_failed(self, request_id: str, failures: list[_KeyFailure], out: Outgoing) -> None:
        """A request whose change stood though a key of a token whose net it changed
        could not be worked out again (§13.1): ``key_failed`` in place of the answer
        it had, or waited to have, its ``data`` naming the innermost key that failed,
        its place, the net that place is in where that is not the loaded
        net, and the token (``_key_data``), its message that key's error and each
        other after it (``_key_words``)."""
        answer = self._key_answer(request_id, failures)
        loaded = self._loaded
        loaded.pending = [pending for pending in loaded.pending if pending.request_id != request_id]
        at = _answer_at(request_id, out)
        out.lines[at:at + 1] = [answer]

    def _key_answer(self, request_id: str, failures: list[_KeyFailure]) -> dict:
        """The answer ``key_failed`` (§13.1), its ``data`` naming the innermost key that
        failed (``_KeptKeys.innermost_first``, ``_key_data``), its message that key's
        error and each other after it (``_key_words``)."""
        failures = _KeptKeys.innermost_first(failures)
        return Lines.error(request_id, ErrorCode.KEY_FAILED, self._key_words(failures), self._key_data(failures[0]))

    def _key_words(self, failures: list[_KeyFailure], typed: bool = True) -> str:
        """The first key's error as an error answer words it, ``"TypeName: message"``,
        or as a stop does, its message alone where not ``typed``, then each other
        key's, as the library notes it (``_KeptKeys.said``)."""
        first, *others = failures
        words = self._words(first.error) if typed else self._said(first.error)
        for other in others:
            words += f"; {self._read_out(_KeptKeys.said(other.error))}"
        return words

    def _key_data(self, failure: _KeyFailure) -> dict:
        """The key that failed, its place and the token, with the ``path`` and
        ``nested_id`` of the net the place is in where that is not the loaded net."""
        data: dict = {"key": failure.key, "place": failure.place.name}
        if failure.token_id is not None:
            data["token"] = str(failure.token_id)
        net = None if failure.place._net is None else _NETS_BY_ID.get(failure.place._net)
        if net is not None and net is not self._loaded.outer.net:
            record = self._net_by_id(net.net_id)
            if record is not None:
                data["path"] = Paths.to_wire(self._path_of(record))
            data["nested_id"] = str(net.net_id)
        return data

    def _keys_met(self, failures: list[_KeyFailure], events: list, out: Outgoing) -> None:
        """Keys that failed in a change no request made, a wake's or a run's turn, or as a
        ``reset`` or a ``load`` ended what was in flight (``_cancel_in_flight``),
        ``events`` its events as written (``_flush``). Each is told by the answer that
        waits for a firing whose end it was (``_to_answers``); while the net runs, all
        stop it, ``key_failed`` (``_settle``, ``_stop_keys``); otherwise they stop
        nothing (``_unstopped``)."""
        if not failures:
            return
        loaded = self._loaded
        self._to_answers(failures, _ended_in(events))
        if loaded.running:
            loaded.keys_failed.extend(failures)
            return
        self._unstopped(failures, out)

    def _unstopped(self, failures: list[_KeyFailure], out: Outgoing) -> None:
        """Keys that failed in a change no request made and that stop nothing, the net
        not running or its run stopped by another failure, or in one a request does not
        answer for (``_request_keys``): logged (``_log_keys``), and
        those no answer that waits tells (``_to_answers``) told by a ``key_failed``
        notification after the change's own lines (``_tell_keys``)."""
        answered = [failure for pending in self._loaded.pending for failure in pending.keys_failed]
        self._log_keys(failures)
        self._tell_keys([failure for failure in failures if all(failure is not each for each in answered)], out)

    def _request_keys(
        self, request_id: str, failures: list[_KeyFailure], out: Outgoing, *, refused: bool = False,
    ) -> None:
        """Keys that failed in the change of a request, each told by the answer that waits
        for the firing whose end it was (``_to_answers``), if any. The request's own answer
        tells those its own change failed (``_key_failed``), unless it is ``refused``, answered
        with an error of its own. One that failed as the request's call ended a firing it only
        found (``Launching.found_key``, ``Launching.own_key``) stops a running net
        as the call settles, as at a wake (``_keys_met``, ``_settle``),
        unless a firing that failed there stops it. Any that neither tells is told before the
        request's answer (``_unstopped``). What had returned as the request came has landed
        (``_land_first``), so that a call that launches or cancels finds only a firing out of
        time, a try that is due and a function that has returned since."""
        if not failures:
            return
        self._to_answers(failures, self._ended())
        loaded, own = self._loaded, self._loaded.own
        stopping = []
        if own is not None and loaded.running and not loaded.failures:
            stopping = [each for each in failures if Launching.found_key(own, each)]
            loaded.keys_failed.extend(stopping)
        answered = [] if refused else [each for each in failures if own is None or Launching.own_key(own, each)]
        others = [each for each in failures if all(each is not told for told in (*answered, *stopping))]
        if others:
            telling = Outgoing()
            self._unstopped(others, telling)
            at = _answer_at(request_id, out)
            out.lines[at:at] = telling.lines
        if answered:
            self._key_failed(request_id, answered, out)

    def _ended(self) -> set[tuple[Optional[int], int]]:
        """The firings the request going on ended, as its lines told them
        (``_Loaded.ends``), and those of a ``step`` an answer waits for that ended before
        it, which are the loaded net's own, carried by no token."""
        return {key for key, end in self._loaded.ends.items() if end}

    def _to_answers(self, failures: list[_KeyFailure], ended: set[tuple[Optional[int], int]]) -> None:
        """Keep each of ``failures`` that an answer that waits tells on that answer: the
        first, in the order asked, that waits for one of the firings ``ended``, those the
        change ended (``_ended_in``), in a net the failing key's token carries, at any
        depth (``_carries``), since that end changed the net. Such an answer is
        ``key_failed`` once each of its firings has ended (``_settle``)."""
        loaded = self._loaded
        for failure in failures:
            for pending in loaded.pending:
                if any(
                    key in ended and _carries(failure, loaded.outer.net if key[0] is None else _NETS_BY_ID.get(key[0]))
                    for key, _entry in pending.entries
                ):
                    pending.keys_failed.append(failure)
                    break

    def _tell_keys(self, failures: list[_KeyFailure], out: Outgoing) -> None:
        """Keys that failed where no answer and no stop tells them: a ``key_failed``
        notification (§7.2), its ``data`` as the answer ``key_failed`` names the
        innermost (``_key_data``), its ``error_type`` and ``message`` as a stop gives
        them (``_key_words``)."""
        if not failures:
            return
        failures = _KeptKeys.innermost_first(failures)
        out.lines.append(wire.KeyFailed(
            data=self._key_data(failures[0]), error_type=type(failures[0].error).__name__,
            message=self._key_words(failures, typed=False),
            marking_stamp=self.marking_stamp, **self._run_told(),
        ).line())

    def _unanswered(self, request_id: str, change: Optional[_Change], out: Outgoing) -> None:
        """Keys that failed in the change of a request answered with an error of its
        own, told after the change's own lines (``_flush``, ``_request_keys``)."""
        if change is None or not change.failures:
            return
        self._flush(out)
        self._request_keys(request_id, change.failures, out, refused=True)

    def _log_keys(self, failures: list[_KeyFailure]) -> None:
        """Keys that failed where nothing answers for them, at warning level."""
        if not failures:
            return
        _log.warning(
            "a change to a net a token carries stands, but the keys of the token could not be worked out again, and "
            "it rests without keys: %s", self._key_words(failures),
        )

    # --- load and reset ---

    async def _load(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``load {net, params?, threads?, clock?}``: ``threads``, the thread limit every
        launch on the net is judged by, a whole number of 1 or more, stated as the net
        is built (``_build``), 16 being in force when it is left out; ``clock``, the
        clock the net and every net inside it go by, real when left out (§6.2,
        ``_clock``)."""
        if "net" not in params and any(key in params for key in ("module", "function", "factory_params")):
            module = _string(params, "module")
            function = _string(params, "function")
            raw = _object(params, "factory_params")
            entry = self.registry.resolve_v0(module, function)
        else:
            name = _string(params, "net")
            entry = self.registry.get(name)
            if entry is None:
                raise ProtocolError(ErrorCode.UNKNOWN_NET, f"no net named {name!r}")
            raw = _object(params, "params")
        threads = _threads(params)
        clock = _clock(params, self.real_time)
        kwargs = NetEntries.bind(entry, raw)
        out.lines.append(wire.LoadProgress(
            step="build", message=f"building {entry.name}",
            marking_stamp=self.marking_stamp, **self._run_told(),
        ).line())
        await self._build(entry, raw, kwargs, "load", threads, clock, out)
        self._result(request_id, {
            "status": "loaded", "generation": self.generation, "marking_stamp": self.marking_stamp,
        }, out)

    async def _reset(self, request_id: str, params: dict, out: Outgoing) -> None:
        loaded = self._loaded
        kwargs = NetEntries.bind(loaded.entry, loaded.params)
        await self._build(loaded.entry, loaded.params, kwargs, "reset", loaded.threads, loaded.clock, out)
        self._result(request_id, {
            "status": "reset", "generation": self.generation, "marking_stamp": self.marking_stamp,
        }, out)

    async def _build(
        self, entry: NetEntry, raw: dict, kwargs: dict, reason: str, threads: Optional[int], clock: Clock,
        out: Outgoing,
    ) -> None:
        """Run the factory and install its net as the next generation, going by a
        clock made afresh from ``clock`` (``NetOperations.set_clock``), with ``threads``
        stated as the thread limit of its tree where given (``ThreadLimits.set``), so
        that it is in force before anything launches, writing
        ``reloaded``, every firing in flight in the net it replaces cancelled first
        (``_cancel_in_flight``). On failure raise ``load_failed``, or
        ``invalid_params`` where the factory's net has a firing reserved, in
        flight or between tries, which no clock is given to, and keep the previous net,
        its firings untouched. Refused, nothing changed, from inside an observer of that net."""
        if self._loaded is not None:
            EncapsulatedNets.ensure_not_told(self._loaded.outer.net, f"a {reason}")
        try:
            net = entry.factory(**kwargs)
        except Exception as error:
            raise ProtocolError(ErrorCode.LOAD_FAILED, f"{type(error).__name__}: {self._said(error)}") from error
        if not isinstance(net, Net):
            raise ProtocolError(
                ErrorCode.LOAD_FAILED,
                f"factory {entry.name!r} returned {type(net).__name__}, not a Net",
            )
        try:
            NetParams._declare(net, entry.factory)
        except ValueError as error:
            raise ProtocolError(ErrorCode.LOAD_FAILED, f"{type(error).__name__}: {self._said(error)}") from error
        try:
            NetOperations.set_clock(net, clock)
        except HeldByFiringError as error:
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS,
                f"the clock cannot be given to the net factory {entry.name!r} built: a firing of the net is reserved, "
                f"in flight or between tries{self._not_at_rest(net)}, and a clock is given only to a net at rest",
            ) from error
        except Exception as error:
            raise ProtocolError(ErrorCode.LOAD_FAILED, f"{type(error).__name__}: {self._said(error)}") from error
        try:
            if threads is not None:
                ThreadLimits.set(net, threads)
            outer = self._new_net(net, self.marking_stamp)
            # What the entry declares beside the net: its controls and place styles (§5.1).
            controls = NetEntries.controls(entry)
            Topologies.declare(outer.topology, Controls.wire(controls, net), entry.place_styles)
        except Exception as error:
            raise ProtocolError(ErrorCode.LOAD_FAILED, f"{type(error).__name__}: {self._said(error)}") from error
        if self._loaded is not None:
            await self._cancel_in_flight(out)
            outer.marking_stamp = self.marking_stamp
        if reason == "reset" and self._loaded is not None:
            # The net built afresh at a reset goes on numbering its firings where the
            # old one stopped: a firing's id is never used twice in one net.
            FiringIds.carry_over(self._loaded.outer.net, net)
        if self._loaded is not None:
            # Neither a reset nor a load lifts the refusal to launch while a function
            # abandoned in the old net has not returned: the new net is held by it.
            AbandonedFunctions._carry_over(self._loaded.outer.net, net)
        # A new generation starts from its built marking: whatever the factory did
        # on the way is part of it, so nothing recorded so far is reported.
        net.record_events = True
        net.drain_events()
        self._carried_stamp = outer.marking_stamp
        if self._loaded is not None:
            NetOperations.unobserve(self._loaded.outer.net, self._loaded.observation)
            if self._loaded.told is not None:
                Flights.unwatch(self._loaded.outer.net, self._loaded.told)
        self._loaded = _Loaded(
            entry=entry, params=raw, outer=outer, controls=controls, threads=threads, clock=clock,
        )
        # A failure anywhere in the tree while the net runs stops it (``_settle``).
        self._loaded.told = _RunWatch(failed=functools.partial(_failed_while_running, self._loaded))
        Flights.watch(net, self._loaded.told)
        # Who holds a net is worked out, and what a line tells is read, as each moment
        # happens: a batch's lines are written after the moments they tell (``_observe``).
        self._loaded.observation = NetOperations.observe(net, self._observe)
        self.generation += 1
        # Recorded silently: ``reloaded`` already means "refetch".
        outer.last_enabled = self._enablings(outer)
        outer.last_waiting = self._waiting_for_thread(outer, outer.last_enabled)
        outer.last_held_back = self._held_back(outer, outer.last_enabled)
        outer.last_inside = self._work_inside(outer, outer.last_enabled)
        outer.last_failures = self._failures_inside(outer, outer.last_enabled)
        # What is in use as the net is built: a function abandoned in the net it replaced counts until its return is told.
        built = self._threads_told()
        self._loaded.last_in_use, self._loaded.last_refused = built.in_use, built.refused is True
        # The inner nets the factory seeded, and every subnet, are known from the
        # load: their baselines too. Those that come later are noted as they do.
        self._know_new()
        Within.watch(net)
        out.lines.append(wire.Reloaded(
            generation=self.generation, reason=reason,
            marking_stamp=outer.marking_stamp, **self._run_told(),
        ).line())

    async def _cancel_in_flight(self, out: Outgoing) -> None:
        """Before a ``reset`` or ``load`` replaces the net: what has returned in it
        lands, and every firing still in flight is cancelled and told ``failed``, kind
        ``"cancelled"``, with its ``put_back`` (``NetOperations.cancel_in_flight``); a
        function of one that has not returned is abandoned, and the net built next launches
        nothing until it returns. One the cancel left in a net such a function keeps ends
        here too (``Flights.end_left``), since no call lands in this net again. The wake
        ends with the net. The run ends with it too, so its own firing stops nothing; the
        answers that waited are given as the cancellation leaves the net. A key that fails
        as their ends change a net a token carries is told as one a landing fails, by the
        answer that waited for the firing, else by a notification (``_keys_met``)."""
        loaded = self._loaded
        self._set_running(False)
        with _KeptKeys.collected() as change:
            try:
                try:
                    await NetOperations.cancel_in_flight(loaded.outer.net)
                finally:
                    Flights.end_left(loaded.outer.net)
            except Exception:  # an observer of the program's; each firing has ended
                _log.exception("cancelling the firings in flight raised")
        if loaded.wake is not None and not loaded.wake.done():
            loaded.wake.set_result(None)
        loaded.wake = None
        self._keys_met(change.failures, self._flush(out), out)
        loaded.run_firing = None
        await self._settle(out)
        self._watch(out)

    def _new_net(self, net: Net, marking_stamp: int, nested_id: Optional[int] = None) -> _NetRecord:
        """What the protocol keeps about a net, outer or inner, whose topology
        shows its ports whichever net it is. A synchronous transition function
        runs on a thread unless its transition declares it inline, so user code
        blocks the loop the owner is driven from only where the net says so."""
        topology = Topologies.of(net)
        # Every place the net's transitions reach, its subnets' ports by their pairs.
        place_nodes = MapPlaceNames.to_places(net)
        return _NetRecord(
            net=net,
            ctx=RunContext(net=net, inbox=asyncio.Queue(), strict=True),
            topology=topology,
            type_names={key: TypeNames.of(node.type) for key, node in place_nodes.items()},
            serializable={key: Serializable.place_type(node.type) for key, node in place_nodes.items()},
            nested_places={key for key, node in place_nodes.items() if node.nested},
            place_nodes=place_nodes,
            marking_stamp=marking_stamp,
            last_enabled={},
            nested_id=nested_id,
        )

    # --- addressing nets (§12.1) ---

    def _net_for(self, net: Net, path: tuple[wire.PathStep, ...] = ()) -> _NetRecord:
        """The ``_NetRecord`` of a net found inside the outer net, built on first sight;
        ``path`` is where it was found, kept as its last known path. A net whose
        path ends in a subnet step is a subnet: its record is linked to the net
        around it, which holds its subnet place for as long as both live."""
        loaded = self._loaded
        if net is loaded.outer.net:
            return loaded.outer
        record = loaded.inner.get(net.net_id)
        if record is None:
            path = path or self._way_to(net) or ()
            subnet = bool(path) and path[-1].token is None
            record = self._new_net(net, 0, nested_id=net.net_id)
            loaded.inner[net.net_id] = record
            if subnet:
                around = Containment.around(net)
                assert around is not None  # its subnet place is in one
                record.parent = self._net_for(around, path[:-1])
                record.subnet_place = path[-1].place
            record.last_enabled = self._enablings(record)
            record.last_waiting = self._waiting_for_thread(record, record.last_enabled)
            record.last_held_back = self._held_back(record, record.last_enabled)
            record.last_inside = self._work_inside(record, record.last_enabled)
            record.last_failures = self._failures_inside(record, record.last_enabled)
        if path:
            record.last_path = path
        return record

    def _way_to(self, net: Net) -> Optional[tuple[wire.PathStep, ...]]:
        """The path of ``net`` as the marking stands, one whose token a firing has, or a net
        inside one, by where that token was taken from (``Waits.way_down``); ``None`` where it
        is no net inside the loaded one."""
        steps = Waits.way_down(self._loaded.outer.net, net)
        return None if steps is None else Paths.of_steps(steps)

    def _subnet_of(self, record: _NetRecord, place: str) -> _NetRecord:
        """The record of the subnet that ``record``'s subnet place ``place`` holds."""
        net = record.net.subnet(place)
        if net is None:
            raise KeyError(f"no subnet place {place!r}")
        known = self._loaded.inner.get(net.net_id)
        if known is not None:
            return known
        return self._net_for(net, (*self._path_of(record), Paths.subnet_step(place)))

    def _owner_of(self, record: _NetRecord, key: PlaceKey) -> tuple[_NetRecord, str]:
        """The net whose own place ``key`` names, and its name there: ``record`` and
        the name for a place of its own; for a port, the subnet that holds it,
        whose ids, filter and keys the port has, and the port's own name."""
        if isinstance(key, Port):
            return self._subnet_of(record, key.place), key.port
        return record, key

    def _keeps(self, record: _NetRecord, key: PlaceKey, token: Any, kept: Optional[dict]) -> bool:
        """Whether the connection's filter lets a token of the place ``record``
        names ``key`` through, ``kept`` its keys (``_kept_for``, or those a firing
        took it with): a port is filtered in its subnet (§12.7)."""
        owner, own = self._owner_of(record, key)
        if owner.filter is None:
            return True
        return owner.filter.keeps(owner.place_nodes[own], token, owner.net.params, kept=kept, piece=owner.net._piece)

    def _kept_for(self, record: Optional[_NetRecord], key: PlaceKey, token: Any) -> Optional[dict]:
        """The keys a live token of the place ``record`` names ``key`` rests with
        (``Keys.kept_for``)."""
        node = record.place_nodes.get(key) if record is not None else None
        return Keys.kept_for(node, token) if node is not None else None

    def _place_key(self, record: _NetRecord, place: str, port: Optional[str], act: Optional[str] = None) -> PlaceKey:
        """The place a request names by ``place`` and ``port`` (§12.7): a place of
        ``record`` by its name, or a port of one of its subnet places by the pair. A
        subnet place named without a ``port`` is ``invalid_params``, since it holds
        no tokens of its own; a place the net does not have, a ``port`` its subnet
        place does not have, and a ``port`` beside a place that is not a subnet
        place are ``unknown_place``; and a quantitative place, asked for its tokens, is
        ``quantitative_place``, naming ``act``, what is asked, when given."""
        node = record.net.place_named(place)
        key = place if port is None else Port(place, port)
        if isinstance(record.net.place_named(key), QuantitativePlace):
            raise _of_tokens(key, None if act is None else f"{act} at {_place_words(key)}")
        if port is None:
            if isinstance(node, SubnetPlace):
                raise ProtocolError(
                    ErrorCode.INVALID_PARAMS,
                    f"{place!r} is a subnet place, which holds no tokens of its own: name one of its ports as "
                    f'"port"',
                )
            if place not in record.place_nodes:
                raise ProtocolError(ErrorCode.UNKNOWN_PLACE, f"no place named {place!r}")
            return place
        if node is None:
            raise ProtocolError(ErrorCode.UNKNOWN_PLACE, f"no place named {place!r}")
        if not isinstance(node, SubnetPlace):
            raise ProtocolError(ErrorCode.UNKNOWN_PLACE, f"{place!r} is not a subnet place, so it has no port {port!r}")
        key = Port(place, port)
        if key not in record.place_nodes:
            raise ProtocolError(ErrorCode.UNKNOWN_PLACE, f"subnet place {place!r} has no port {port!r}")
        return key

    def _place_names(self, record: _NetRecord) -> set[PlaceKey]:
        """What a filter's or ``distinct``'s ``places`` may name in ``record``: its
        places, subnet places among them, and the ports of its subnet places; a quantitative
        place is known, and refused as such (``_ensure_of_tokens``)."""
        return {*record.place_nodes, *(place.name for place in record.net.places), *_QuantitativePlaces.named(record.net)}

    @staticmethod
    def _ensure_of_tokens(record: _NetRecord, places: Optional[Sequence[PlaceKey]]) -> None:
        """Refuse with ``quantitative_place`` a request for tokens whose ``places`` name a
        quantitative one; one that names no place passes it by."""
        for key in places or ():
            if isinstance(record.net.place_named(key), QuantitativePlace):
                raise _of_tokens(key)

    def _know_new(self) -> None:
        """Take the ``enabled`` baseline of every inner net, at any depth, that the
        owner does not know yet (§7.2, §12.3): a net is known from when the runtime
        first knows of it, at the load for the nets the factory seeded, at the
        ``inject`` that carried its token, or at the landing of the outer firing that
        produced its token; no ``enabled`` is sent for the baseline itself, and the
        first ``nested`` ``enabled`` reports the first change from it. Every net,
        driven ones included."""
        loaded = self._loaded
        if NestedNets.any_nested(loaded.outer.net):
            self._know_inside(loaded.outer.net, ())

    def _know_inside(self, net: Net, path: tuple[wire.PathStep, ...]) -> None:
        """Take the baseline of each net inside ``net``, at ``path``, not known yet, in
        walk order."""
        for step, inner in NestedNets.walk(net):
            way = (*path, Paths.of_step(step))
            if inner.net_id not in self._loaded.inner:
                self._net_for(inner, way)
            self._know_inside(inner, way)

    def _know_moved(self, lives: Callable[[Net], bool]) -> None:
        """After a batch of events: know each net that came into the tree since the last
        (``_know_new``), and forget the record of each that is no longer live there
        (``lives``). Only the nets that came to rest or left their place since are looked
        at (``Within.moved``), each with those inside it, and those that had left before
        and lived on, held by a firing (``_Loaded.away``)."""
        loaded = self._loaded
        outer = loaded.outer.net
        moved = Within.moved(outer)
        if moved is not None:
            for net in moved:
                loaded.away[net.net_id] = net
            came: list[tuple[tuple, tuple[wire.PathStep, ...], Net]] = []
            for net in list(loaded.away.values()):
                found = NestedNets.find(outer, net.net_id)
                if found is not None:
                    came.append((Within.order(outer, net), Paths.of_steps(found[0]), net))
                    del loaded.away[net.net_id]
            for _order, path, net in sorted(came, key=lambda entry: entry[0]):
                if net.net_id not in loaded.inner:
                    self._net_for(net, path)
                self._know_inside(net, path)
            for net in [each for left in loaded.away.values() for each in _tree_of(left)]:
                if lives(net):
                    loaded.away[net.net_id] = net
                else:
                    loaded.inner.pop(net.net_id, None)
                    loaded.away.pop(net.net_id, None)
        if moved is None or outer._check:
            known = set(loaded.inner)
            self._know_new()
            for net_id, record in list(loaded.inner.items()):
                if not lives(record.net):
                    del loaded.inner[net_id]
            if moved is not None:
                KeptAnswers.agrees(outer, "the nets the runner knows", known, set(loaded.inner))

    def _lives(self) -> Callable[[Net], bool]:
        """Whether a net is live in the loaded net's tree as it stands now: at rest there, at
        any depth, or in it a firing reserved, in flight or between tries, or held
        by one through a token it took (``_held_nets``); a net gone with its token is not.
        The nets firings hold are worked out once, when first needed."""
        loaded = self._loaded
        held: Optional[set[int]] = None

        def lives(net: Net) -> bool:
            nonlocal held
            if NestedNets.find(loaded.outer.net, net.net_id) is not None:
                return True
            if held is None:
                held = {
                    flying.net_id for flying in (*loaded.flying.values(), *loaded.reserved.values())
                    if flying.net_id is not None
                } | set(self._held_nets())
            return net.net_id in held

        return lives

    def _held_nets(self) -> dict[int, Net]:
        """The nets that rest in no place because a firing reserved, in flight or
        between tries took a token carrying them, at any depth, a net a firing of such a net took in turn
        among them, by ``net_id``: reached by ``nested_id``
        alone (§12.1), from the library's firings (``NetOperations._tokens_held``)."""
        found: dict[int, Net] = {}
        stack: list[Net] = []
        for net in Flights.tree(self._loaded.outer.net):
            for _firing, token, value in NetOperations._tokens_held(net):
                if token.does == "take" and NestedNets.holds_nets(value):
                    try:
                        stack.extend(NestedNets.of(value).values())
                    except TypeError:
                        continue
        while stack:
            net = stack.pop()
            if net.net_id in found:
                continue
            found[net.net_id] = net
            stack.extend(inner for _step, inner in KeptAnswers.inside(net))
        return found

    def _find(self, net_id: int) -> Optional[_NetRecord]:
        """The record of the live inner net with this id: one a place holds, at any
        depth, or one a firing reserved, in flight or between tries holds through a token
        it took (``_held_nets``);
        ``None`` for an id that names no live net."""
        loaded = self._loaded
        found = NestedNets.find(loaded.outer.net, net_id)
        if found is not None:
            return self._net_for(found[1], Paths.of_steps(found[0]))
        held = self._held_nets().get(net_id)
        return self._net_for(held) if held is not None else None

    def _net_by_id(self, net_id: Optional[int]) -> Optional[_NetRecord]:
        """The net with this id if it is the outer one, already known, or live
        somewhere inside; ``None`` for an id that names no net any more."""
        loaded = self._loaded
        if net_id is None:
            return loaded.outer
        known = loaded.inner.get(net_id)
        if known is not None:
            return known
        return self._find(net_id)

    def _target(self, params: dict) -> _NetRecord:
        """The net a request addresses: the outer net, or the inner net its
        ``path`` or ``nested_id`` names. A path of the wrong shape is
        ``invalid_params`` (``Paths.parse``), the empty path the loaded net, and a
        path or id that names no live net ``unknown_net``, a path's error naming
        the step that failed by its index from 0. A path names a net as the marking
        stands, so one through a token a firing took names none; the nets it carries
        are reached by ``nested_id`` (``_find``)."""
        loaded = self._loaded
        has_path, has_id = "path" in params, "nested_id" in params
        if has_path and has_id:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, "give a path or a nested_id, not both")
        if has_id:
            spelt = _string(params, "nested_id")
            net_id = _token_id(spelt)
            record = self._find(net_id) if net_id is not None else None
            if record is None:
                raise ProtocolError(ErrorCode.UNKNOWN_NET, f"no live inner net {spelt!r}")
            return record
        if has_path:
            steps = Paths.parse(params["path"])
            net = loaded.outer.net
            for index, step in enumerate(steps):
                try:
                    net = _descend(net, step)
                except LookupError as error:
                    raise ProtocolError(ErrorCode.UNKNOWN_NET, f"step {index} of the path: {error}") from error
            return self._net_for(net, steps)
        return loaded.outer

    def _path_of(self, record: _NetRecord) -> tuple[wire.PathStep, ...]:
        """The path of a net as the marking stands (``_way_to``), its last known path where
        it is in no token any more; the empty path for the loaded net."""
        if record.is_outer:
            return ()
        way = self._way_to(record.net)
        if way is not None:
            record.last_path = way
        return record.last_path

    def _net_name(self, record: _NetRecord) -> str:
        """The name a state names: the loaded net's for the outer net, the net's
        name within its token for an inner one, and its subnet place's for a
        subnet (§12.3)."""
        if record.is_outer:
            return self._loaded.entry.name
        if record.subnet_place is not None:
            return record.subnet_place
        return (record.last_path[-1].net or "") if record.last_path else ""

    def _wire_name(self, net: Net, around: bool) -> tuple[str, str]:
        """A net as the runner's text names it (PROTOCOL.md §3, ``NetNames``): the
        loaded net by the name ``load`` gave it, a net inside it that the owner
        knows or finds by its nested id (``NetNames.inner``), and any other net as
        one that is not loaded. Asked while a firing lands, before the owner forgets the nets
        it no longer holds, so a net the firing held is still named by its id."""
        loaded = self._loaded
        if loaded is None:
            return NetNames.not_loaded(net, around)
        if net is loaded.outer.net:
            return NetNames.loaded(loaded.entry.name)
        known = loaded.inner.get(net.net_id)
        if known is None or known.net is not net:
            found = NestedNets.find(loaded.outer.net, net.net_id)
            if found is None or found[1] is not net:
                return NetNames.not_loaded(net, around)
        return NetNames.inner(net)

    def _not_at_rest(self, net: Net) -> str:
        """The first firing that keeps ``net``, one a factory built, from being given a
        clock (``NetClocks``), said in brackets: its transition, what its firings are and,
        in a net inside, that net and the first step of the way down to it, with the net
        that step leads to where the way is longer, each named as the runner names a net."""
        found = NetClocks._first_firing(net)
        if found is None:  # a function that ran on a thread has returned since
            return ""
        where, transition, reserved = found
        said = f"transition {transition!r} {Retries.waiting_words(where, transition) if reserved else 'is in flight'}"
        path = Waits.path(net, where)
        if path:
            first = path[0]
            said += f" in {self._net_named(where)}"
            below = list(takewhile(lambda each: each is not net, Containment.noted_around(where)))
            if below:
                said += f", a net inside {self._net_named(below[-1])}"
            said += f", the subnet of place {first.place!r}" if first.is_subnet \
                else f", which token {first.token} at place {first.place!r} carries"
        return f" ({said})"

    def _net_named(self, net: Net) -> str:
        """A net as the runner's text first names it (``_wire_name``)."""
        return self._wire_name(net, False)[0]

    def _said(self, error: BaseException, act: Optional[str] = None) -> str:
        """An error's message as the runner's text gives it: a refusal of the
        library's names each net as ``_wire_name`` does, where the library gives a
        template or ``#`` and a net id, and says ``act`` for what was refused when
        given; so does an error of the program's that quotes one, linked to it or by its
        words alone (``_read_out``)."""
        return self._read_out(NetNames.said(error, self._wire_name, act))

    def _read_out(self, text: str) -> str:
        """``text``, words that may be the program's, with each net they name by the
        library's id as ``_wire_name`` names it (``NetNames.read_out``)."""
        return NetNames.read_out(text, self._name_of_id)

    def _name_of_id(self, net_id: int) -> tuple[str, str]:
        """``_wire_name`` of the net whose ``net_id`` is ``net_id``: the loaded net, one
        inside it that the owner knows or finds, or else one that is not loaded."""
        loaded = self._loaded
        if loaded is None:
            return NetNames.unknown(net_id)
        if loaded.outer.net.net_id == net_id:
            return self._wire_name(loaded.outer.net, False)
        known = loaded.inner.get(net_id)
        found = (None, known.net) if known is not None else NestedNets.find(loaded.outer.net, net_id)
        return NetNames.unknown(net_id) if found is None else self._wire_name(found[1], False)

    def _failure(
        self, event: Union[core_events.Failed, core_events.TryFailed, core_events.FunctionReturned], error: str,
    ) -> str:
        """``error``, what a failed firing, a failed try or an abandoned function's
        return tells, as the runner's text gives it: the refusal the library kept on
        the event named as ``_said`` names it, any other error in the library's words;
        for a firing or a try that failed twice, each of the two so (``_then``)."""
        refusal = _Refusals.kept_on(event)
        later = _Refusals.later_on(event) if not isinstance(event, core_events.FunctionReturned) else None
        first = self._read_out(error if later is None else later.first) if refusal is None else self._words(refusal)
        return first if later is None else self._then(first, later)

    def _then(self, first: str, later: _LaterWords) -> str:
        """``first``, a firing's first failure in the runner's words, then ``later``,
        what the library kept of the failure told after it, a refusal of the library's
        named as ``_said`` names it, and the try a failing wait followed as the
        runner's ``try_failed`` tells it, what failed after the try's first failure
        named so too (``NetEvents.then_words``)."""
        words = self._read_out(later.words) if later.refusal is None else self._words(later.refusal)
        if later.then is not None:
            words = self._then(words, later.then)
        return NetEvents.then_words(first, later.kind, words, tried=later.tried)

    def _words(self, error: BaseException) -> str:
        """``error`` as an event tells it, ``"TypeName: message"``, a refusal of the
        library's named as ``_said`` names it."""
        return f"{_Refusals.type_name(error)}: {self._said(error)}"

    def _addressed(self, record: _NetRecord, model: wire.Wire) -> wire.Wire:
        """``path`` and ``nested_id`` on a result about an inner net."""
        if not record.is_outer:
            model.path = list(self._path_of(record))
            model.nested_id = str(record.nested_id)
        return model

    # --- reads ---

    def _get_state(self, request_id: str, params: dict, out: Outgoing) -> None:
        limit = _page_limit(params, "token_limit")
        record = self._target(params)
        snapshot = self._capture(record)
        around: list[Net] = []  # the net of the firing that has the thread this one waits for

        def marking_of(view: _PlaceView) -> wire.PlaceMarking:
            # What a place with a capacity holds (§5.3); no other place's is worked out.
            holding = PlaceLimits.holding(view.net, view.key) if view.place.capacity is not None else None
            return wire.PlaceMarking(
                count=view.count, matching=view.matching,
                out=holding.out if holding is not None else None,
                coming=holding.coming if holding is not None else None,
                tokens=view.entries(0, limit),
            )

        def at_port(name: str, port: Union[Place, QuantitativePlace]) -> Union[wire.PlaceMarking, wire.Level]:
            if isinstance(port, QuantitativePlace):
                return Amounts.level(_QuantitativePlaces.level(port))
            return marking_of(snapshot.places[Port(name, port.name)])

        places: dict[str, Union[wire.PlaceMarking, wire.SubnetMarking, wire.Level]] = {}
        for place in record.net.places:
            if isinstance(place, QuantitativePlace):
                places[place.name] = Amounts.level(_QuantitativePlaces.level(place))
            elif isinstance(place, SubnetPlace):
                # The place holds no tokens of its own: its subnet, and its ports (§12.7).
                places[place.name] = wire.SubnetMarking(
                    subnet=snapshot.subnets[place.name],
                    ports={port.name: at_port(place.name, port) for port in place.ports},
                )
            else:
                places[place.name] = marking_of(snapshot.places[place.name])
        state = wire.State(
            protocol_version=wire.PROTOCOL_VERSION,
            runtime=wire.RUNTIME,
            net=self._net_name(record),
            generation=self.generation if record.is_outer else 1,
            marking_stamp=snapshot.marking_stamp,
            **self._run_told(),
            clock=_clock_reading(record.net, self._next_due()),
            topology=record.topology,
            transitions=snapshot.transitions,
            marking=wire.Marking(places=places),
            progress=snapshot.progress,
            abandoned=[
                wire.AbandonedFiring(
                    firing=found.firing, transition=found.transition, kind=found.kind,
                    launched_at=_iso(
                        found.launched_at if found.launched_at is not None else ClockStates.now(record.net._clock)
                    ),
                    generation=self._generation_of(found),
                )
                for found in AbandonedFunctions.of(record.net)
            ],
            threads=self._threads_told(),
            template=record.net.template if not record.is_outer else None,
            held_by=self._held_by(record),
            # A reading of the same reading: the transition states began it in the net asked.
            waiting=self._waiting(record, Waits.now(
                record.net, begun=(record.net,), name=self._net_named, around=around,
            ), around),
        )
        out.lines.append(Lines.result(request_id, self._addressed(record, state)))

    def _waiting(
        self, record: _NetRecord, found: Optional[Waiting], around: Sequence[Net] = (),
    ) -> Optional[wire.Waiting]:
        """What the net of ``record`` waits for, ``found`` (``NetOperations.waiting``),
        as the wire carries it (§5): each ``path`` from the loaded net down, the net
        asked's own path before the library's, with the ``nested_id`` of the net it
        leads to, both absent for the loaded net; a holder the library finds no way
        down to, in the net around a subnet across one of its ports, by the subnet's
        path less its last step, and one that has the thread a net inside waits for, or holds the net asked, whose
        net ``around`` holds, by the way to that net; an instant as the wire writes one,
        and a token's id as a string."""
        if found is None:
            return None
        where = self._leads_to(record)
        path, nested_id = where(found.path)
        said = wire.Waiting(kind=found.kind, words=found.words, path=path, nested_id=nested_id)
        if found.kind == "launch":
            said.firing, said.transition = found.firing, found.transition
            said.clock = self._waiting(record, found.clock, around)
        elif found.kind == "clock":
            said.at, said.what, said.transition = _iso(found.at), found.what, found.transition
            said.firing, said.switched_off = found.firing, found.switched_off
            if found.holder is not None:
                said.holder = self._waiting_holder(found.holder, where, around)
        elif found.kind == "switch":
            said.firing, said.transition = found.firing, found.transition
        elif found.kind == "thread":
            said.firing, said.transition = found.firing, found.transition
            said.holder = self._waiting_holder(found.holder, where, around)
        else:
            if found.kind == "free_token":
                said.transition, said.use = found.transition, found.use
                if found.amount is not None:
                    said.amount = wire.WaitingAmount(**_where(found.amount.place), amount=found.amount.amount)
            if found.token is not None:  # else an amount is waited for, or the net asked itself is held
                said.token = _waiting_token(found.token)
            said.holder = self._waiting_holder(found.holder, where, around)
        return said

    def _one_waited_for(self, found: WaitedFor) -> wire.WaitedFor:
        """One thing that a run of the loaded net that stopped waits for, as the wire carries it
        (§6.3), its ``path`` and those of its holders from the loaded net down, as the library
        gives them."""
        where = self._leads_to(self._loaded.outer)
        path, nested_id = where(found.path)
        return wire.WaitedFor(
            kind=found.kind, words=found.words, path=path, nested_id=nested_id, transition=found.transition,
            firing=found.firing, at=_maybe_iso(found.at), what=found.what,
            held_back_by=[
                wire.HeldBackBy(
                    kind=by.kind, holder=None if by.holder is None else self._waiting_holder(by.holder, where),
                    next_try_at=_maybe_iso(by.next_try_at), why=by.why,
                    outranked_by=None if by.outranker is None else _outranker(by.outranker),
                    token=None if by.token is None else _waiting_token(by.token),
                    amount=None if by.amount is None
                    else wire.WaitingAmount(**_where(by.amount.place), amount=by.amount.amount),
                    use=by.use,
                )
                for by in found.held_back_by
            ] or None,
        )

    def _leads_to(
        self, record: _NetRecord,
    ) -> Callable[[Optional[tuple]], tuple[Optional[list[wire.PathStep]], Optional[str]]]:
        """Where a way down from the net of ``record`` leads, as the wire says it: the path
        from the loaded net and the nested id of the net there (``_waiting``)."""
        prefix = self._path_of(record)

        def where(steps: Optional[tuple]) -> tuple[Optional[list[wire.PathStep]], Optional[str]]:
            if steps is None:  # the net around the net asked, across one of its ports
                around = Containment.around(record.net)
                if around is None or around is self._loaded.outer.net or not prefix:
                    return None, None
                return list(prefix[:-1]), str(around.net_id)
            path = (*prefix, *Paths.of_steps(steps))
            if not path:
                return None, None
            net = Containment.at(record.net, steps)
            return list(path), None if net is None else str(net.net_id)

        return where

    def _work_inside(self, record: _NetRecord, statuses: dict[str, TransitionStatus]) -> dict[str, wire.WorkInside]:
        """The work inside a token that each transition of ``record`` with no binding waits
        for, by name (``TransitionStatus.waiting_for_work_inside``), its token and its firing
        as a waiting answer names them (``_waiting``)."""
        found = {name: status.waiting_for_work_inside for name, status in statuses.items()}
        if not any(found.values()):
            return {}
        where = self._leads_to(record)
        return {
            name: wire.WorkInside(
                arc=work.arc, token=_waiting_token(work.token), holder=self._waiting_holder(work.holder, where),
            )
            for name, work in found.items() if work is not None
        }

    def _failures_inside(self, record: _NetRecord, statuses: dict[str, TransitionStatus]) -> dict[str, wire.FailureInside]:
        """The function that failed in a net inside, for which a filter of each transition of
        ``record`` with no binding refused a token, by name (``TransitionStatus.failure_inside``)."""
        found = {name: status.failure_inside for name, status in statuses.items() if status.failure_inside is not None}
        if not found:
            return {}
        where = self._leads_to(record)
        told: dict[str, wire.FailureInside] = {}
        for name, failure in found.items():
            path, nested_id = where(failure.path)
            told[name] = wire.FailureInside(
                key=failure.key, **_where(failure.place), token=None if failure.token is None else str(failure.token), path=path, nested_id=nested_id,
                transition=failure.transition,
                criterion=None if failure.criterion is None else wire.CriterionPlace(**_where(failure.criterion)), error_type=type(failure.error).__name__, message=self._said(failure.error),
            )
        return told

    def _waiting_holder(
        self, holder: WaitingHolder, where: Callable[[Optional[tuple]], tuple[Optional[list[wire.PathStep]], Optional[str]]],
        around: Sequence[Net] = (),
    ) -> wire.WaitingHolder:
        """The firing a waiting answer names, its net by ``where`` its path leads
        (``_waiting``), or, for one the library finds no way down to, the way from the
        loaded net to the net ``around`` holds, where it holds one."""
        path, nested_id = where(holder.path)
        if holder.path is None and around:
            [whose] = around
            inner = whose is not self._loaded.outer.net
            path = list(Paths.of_steps(Waits.path(self._loaded.outer.net, whose))) if inner else None
            nested_id = str(whose.net_id) if inner else None
        return wire.WaitingHolder(
            firing=holder.firing, transition=holder.transition, path=path, nested_id=nested_id, state=holder.state,
            cancel_asked=holder.cancel_asked or None,
        )

    def _held_by(self, record: _NetRecord) -> Optional[list[wire.HeldBy]]:
        """The firings that hold an inner net through a token that carries it directly
        (``_direct_holders``), in the order of holders, each with the nested id of the
        net it is a firing of unless that is the loaded net; ``None`` for a net no firing
        holds so, a net deeper inside a held net among them (§12.3)."""
        if record.is_outer:
            return None
        return _holders(_direct_holders(record.net), self._loaded.outer.net)

    def _get_place_tokens(self, request_id: str, params: dict, out: Outgoing) -> None:
        place = _string(params, "place")
        port = _optional_string(params, "port")
        offset = _count(params, "offset") or 0
        limit = _page_limit(params, "limit")
        record = self._target(params)
        key = self._place_key(record, place, port)
        view = self._view(record, key)
        tokens = view.entries(offset, limit)
        out.lines.append(Lines.result(request_id, self._addressed(record, wire.PlaceTokens(
            place=place, port=port, marking_stamp=record.marking_stamp, **self._run_told(),
            count=view.count, matching=view.matching,
            offset=offset, limit=limit, tokens=tokens, has_more=offset + len(tokens) < view.total(),
        ))))

    def _get_token(self, request_id: str, params: dict, out: Outgoing) -> None:
        wanted = _string(params, "id")
        token_id = _token_id(wanted)
        record = self._target(params)
        found = None
        if token_id is not None:
            found = TokenIds.locate(record.net, token_id)
        # A port's tokens carry their subnet's ids, so only the net's own places
        # are searched (``_find``, ``TokenIds.locate``): one is read through its subnet.
        if found is None or not self._keeps(record, found[0], found[1], self._kept_for(record, found[0], found[1])):
            raise ProtocolError(ErrorCode.UNKNOWN_TOKEN, f"no live token {wanted!r}")
        place, token = found
        common = {
            "id": wanted, "place": place, "type_name": type(token).__name__, "marking_stamp": record.marking_stamp,
            **self._run_told(),
        }
        if place in record.nested_places:
            common["nets"] = Tokens.nets(token, self._path_of(record), place, token_id, self._stamp_of)
        held = (
            _holders(NetOperations.token_held_by(record.net, place, token_id), self._loaded.outer.net)
            if token_id is not None else None
        )
        if held:
            common["held_by"] = held
        value = None
        if record.serializable[place]:
            written = _as_json(token, wanted, place, record.place_nodes[place].type)
            if written is not _MISSING:  # else a token of a serializable type that will not dump: show its text
                value = wire.TokenValue(kind="json", value=written, **common)
        if value is None:
            value = wire.TokenValue(kind="text", text=_repr(token), **common)
        out.lines.append(Lines.result(request_id, self._addressed(record, value)))

    def _get_log(self, request_id: str, params: dict, out: Outgoing) -> None:
        after = _count(params, "after") or 0
        limit = _count(params, "limit")
        limit = LOG_CAPACITY if limit is None else max(1, min(limit, LOG_CAPACITY))
        record = self._target(params)
        entries = [
            entry.line for entry in self._loaded.log
            if entry.line.seq > after and (record.is_outer or record.nested_id in entry.chain)
        ][:limit]
        self._result(request_id, {"entries": [entry.wire() for entry in entries]}, out)

    def _query(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``query`` (§13.3): the tokens a filter keeps, from the same marking
        ``get_state`` reads, in place order then token order, a subnet place's
        ports at its position. Without a ``filter``, ``places`` or ``prefix`` each
        place is projected by its connection filter, a port by its subnet's
        (§12.7); with any of them the request's own apply alone, to every place
        they cover, ports included."""
        limit = _page_limit(params, "token_limit")
        record = self._target(params)
        chosen = self._filter_of(record, params)
        snapshot = self._capture(record)
        matches: list[dict] = []
        for key, view in snapshot.places.items():
            if chosen is not None and not chosen.covers(key):
                continue
            place = record.place_nodes[key]
            for index in range(min(len(view.ids), len(view.tokens))):
                token = view.tokens[index]
                if chosen is not None:
                    if not chosen.keeps(place, token, record.net.params, key, view.kept_keys(index), view.piece):
                        continue
                elif not view.keeps(index):
                    continue
                if len(matches) < limit:
                    where, port = Places.split(key)
                    match: dict = {"place": where}
                    if port is not None:
                        match["port"] = port
                    match["token"] = view.entry(index).wire()
                    if record.serializable[key]:
                        written = _as_json(token, match["token"]["id"], key, place.type)
                        if written is not _MISSING:
                            match["json"] = written
                    matches.append(match)
                else:
                    matches.append(None)  # counted, not listed
        out.lines.append(Lines.result(request_id, wire.QueryResult(
            marking_stamp=snapshot.marking_stamp, **self._run_told(), count=len(matches),
            matches=[match for match in matches if match is not None],
        )))

    def _distinct(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``distinct`` (§13.3): the values of a key in order of first appearance."""
        key = _string(params, "key")
        if Characters.holds_half_a_character(key):  # the answer tells the key
            raise ProtocolError(ErrorCode.INVALID_PARAMS, 'the text at "/params/key" holds half a character')
        record = self._target(params)
        places = params.get("places")
        if places is not None:
            # A place by name or a port by {"place", "port"}; a subnet place named
            # alone selects nothing, since it holds no tokens (§12.7).
            places = WireFilters.places(places, self._place_names(record), '"places"')
            self._ensure_of_tokens(record, places)
        values = Query.distinct(record.net, key, places)
        out.lines.append(Lines.result(request_id, wire.DistinctResult(
            marking_stamp=record.marking_stamp, **self._run_told(), key=key, values=values,
        )))

    def _set_filter(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``set_filter`` (§13.4): the connection's projection of one net, by
        ``filter``, ``places`` and ``prefix``; without any of them it is cleared."""
        record = self._target(params)
        record.filter = self._filter_of(record, params)
        self._sync_visible(record)
        self._result(request_id, {"marking_stamp": record.marking_stamp}, out)

    def _filter_of(self, record: _NetRecord, params: dict) -> Optional[ConnectionFilter]:
        """A request's ``filter``, ``places`` and ``prefix`` for ``record``
        (``WireFilters.connection_filter``), or ``None`` for none of them; refused
        with ``invalid_params`` when the filter cannot be asked of a place it
        covers that declares the keys it names (``Filtering.unfit``): ``equal``,
        ``not_equal`` or ``one_of`` on a number with a fraction, an order
        comparison on true or false, a value of another kind, a parameter the net
        does not have."""
        chosen = WireFilters.connection_filter(params, self._place_names(record))
        if chosen is not None:
            self._ensure_of_tokens(record, chosen.places)
        if chosen is None or chosen.filter is None:
            return chosen
        for key, place in record.place_nodes.items():
            if chosen.covers(key) and Filtering.declared_by(chosen.filter, place):
                why = Filtering.unfit(chosen.filter, Filtering.kinds(place), record.net.params, Places.words(key))
                if why is not None:
                    raise ProtocolError(ErrorCode.INVALID_PARAMS, why)
        return chosen

    def _sync_visible(self, record: _NetRecord, out: Optional[Outgoing] = None) -> None:
        """Recompute the ids of the live tokens the connection's filter keeps.
        With ``out``, announce the difference from what the connection was shown:
        ``added`` for a token now kept that it did not have, ``removed`` for one
        it had that is kept no more. The token events of a batch keep ``visible``
        in step as they go, so what is left here is what no token event told of:
        a net parameter a filter names has changed (§13.4). A token one of the library's keys of
        which, that the filter names, has turned is not told of: no line tells of that. Only the
        net's own places, its ports among them: a subnet's ports are its subnet's to project."""
        if record.filter is None:
            record.visible, record.net_keys = set(), {}
            return
        visible: dict[int, tuple[str, Any]] = {}
        named = () if record.filter.filter is None else record.filter.filter.net_keys
        net_keys: dict[int, dict[str, bool]] = {}
        turned: set[int] = set()
        for place in record.net.places:
            if not isinstance(place, Place) or not record.filter.covers(place.name):
                continue
            ids = place.token_ids
            for index, token in enumerate(place.tokens):
                if index < len(ids) and record.filter.keeps(
                    place, token, record.net.params, kept=Keys.kept_at(place, index, token), piece=record.net._piece,
                ):
                    visible[ids[index]] = (place.name, token)
                if named and place.nested and index < len(ids):
                    token_id = ids[index]
                    net_keys[token_id] = NetKeys.values(named, place, token, record.net._piece)
                    if record.net_keys.get(token_id, net_keys[token_id]) != net_keys[token_id]:
                        turned.add(token_id)
        if out is not None:
            stamp = {"marking_stamp": record.marking_stamp, **self._run_told()}
            for token_id in sorted(record.visible - set(visible) - turned):
                found = TokenIds.locate(record.net, token_id)
                if found is not None:  # still live, just no longer kept
                    self._emit(record, wire.Removed(place=found[0], id=str(token_id), **stamp), out, (found[0],))
            for token_id in sorted(set(visible) - record.visible - turned):
                place_name, token = visible[token_id]
                self._emit(record, self._added(record, place_name, token_id, token, stamp), out, (place_name,))
        record.visible, record.net_keys = set(visible), net_keys

    def _stamp_of(self, net_id: int) -> int:
        """The ``marking_stamp`` a net a token carries stands at, by its id: 0, where each
        starts, for one the owner has no record of yet (``_net_for``)."""
        record = self._loaded.inner.get(net_id)
        return record.marking_stamp if record is not None else 0

    def _view(self, record: _NetRecord, key: PlaceKey, piece: Optional[int] = None) -> _PlaceView:
        """The place ``record`` names ``key`` as it stands, seen as its owner sees it:
        a port as a place of its subnet (``_owner_of``). ``piece`` is the piece of work that
        reads it, or without one it is read by itself."""
        place = record.place_nodes[key]
        owner, own = self._owner_of(record, key)
        nested = own in owner.nested_places
        tokens = list(place.tokens)
        return _PlaceView(
            name=own,
            type_name=owner.type_names[own],
            ids=list(place.token_ids),
            tokens=tokens,
            stamp_of=self._stamp_of,
            keys=[Keys.kept_at(place, index, token) for index, token in enumerate(tokens)] if place.keys else [],
            nested=nested,
            prefix=self._path_of(owner) if nested else (),
            place=place,
            filter=owner.filter,
            params=dict(owner.net.params),
            net=record.net,
            key=key,
            loaded=self._loaded.outer.net,
            piece=NetKeys.new_piece() if piece is None else piece,
        )

    def _subnet_entry(self, record: _NetRecord, place: SubnetPlace, views: dict[PlaceKey, _PlaceView]) -> wire.SubnetEntry:
        """A subnet place's ``subnet`` entry (§12.7). ``count`` is the tokens in the
        subnet's own places, its ports counted as ``views`` show them, so that a
        snapshot's count agrees with its ports."""
        subnet = self._subnet_of(record, place.name)
        inside = sum(len(node.tokens) for node in subnet.net.places if isinstance(node, Place) and not node.port)
        at_ports = sum(views[Port(place.name, port.name)].count for port in place.ports if isinstance(port, Place))
        return wire.SubnetEntry(
            nested_id=str(subnet.nested_id), path=list(self._path_of(subnet)), template=subnet.net.template,
            marking_stamp=subnet.marking_stamp, count=inside + at_ports,
        )

    def _capture(self, record: _NetRecord) -> _Snapshot:
        """The marking, transition states and progress of ``record`` as of now.
        Progress counts the firings of the net's own transitions (§5.4,
        ``FiringCounts``)."""
        net = record.net
        transitions = self._transition_states(record)  # begins the piece of work, which the places are read in
        places = {key: self._view(record, key, net._piece) for key in record.place_nodes}
        return _Snapshot(
            marking_stamp=record.marking_stamp,
            transitions=transitions,
            places=places,
            progress=wire.Progress(
                counts=_wire_counts(FiringCounts.of_net(net)),
                last_landed=net.last_landed,
                last_progress_at=_iso(record.last_progress_at) if record.last_progress_at else None,
            ),
            subnets={
                place.name: self._subnet_entry(record, place, places)
                for place in net.places if isinstance(place, SubnetPlace)
            },
        )

    # --- transition states and selection ---

    def _enablings(self, record: _NetRecord) -> dict[str, TransitionStatus]:
        """The status of each transition of ``record`` as a state and ``enabled``
        show it (``TransitionStatuses.of_net``), by name in declaration order: a
        guard or a filter that raises shows it not enabled and ``enabling_failed``, a
        binding function that fails shows it not enabled and ``binding_failed``, and a
        priority function that raises leaves its priority out and shows it not
        firable and ``priority_failed``; the ``step`` that meets any of them is
        answered ``net_function_failed`` (§5.2)."""
        return TransitionStatuses._of_net(record.net)

    def _transition_states(self, record: _NetRecord) -> dict[str, wire.TransitionState]:
        net = record.net
        statuses = self._enablings(record)
        waiting = self._waiting_for_thread(record, statuses)
        flying: dict[str, list[wire.FiringInFlight]] = {}
        reserved: dict[str, list[wire.FiringReserved]] = {}
        views: dict[PlaceKey, _PlaceView] = {}
        for reservation in NetOperations.firings_reserved(net):
            room, left = self._holds(record, reservation)
            reserved.setdefault(reservation.transition, []).append(wire.FiringReserved(
                firing=reservation.firing, reserved_at=_iso(reservation.reserved_at),
                due_at=_maybe_iso(reservation.due_at), times=reservation.times,
                tokens=self._firing_tokens(record, reservation.tokens, reservation.values, reservation.keys, views),
                room_reserved=room, left_behind=left, amounts=_amounts_of(net, reservation.firing),
                cancel_asked=reservation.cancel_asked or None,
            ))
        for firing in NetOperations.firings_in_flight(net):
            flying.setdefault(firing.transition, []).append(self._in_flight(record, firing, views))
        between: dict[str, list[wire.FiringBetweenTries]] = {}
        for firing in NetOperations.firings_between_tries(net):
            entry = self._in_flight(record, firing, views)
            between.setdefault(firing.transition, []).append(wire.FiringBetweenTries(
                **entry.model_dump(exclude={"try_number"}), try_number=firing.try_number,
                next_try_at=_iso(firing.next_try_at),
            ))
        held_back = self._held_back(record, statuses)
        inside = self._work_inside(record, statuses)
        failures = self._failures_inside(record, statuses)
        return {
            transition.name: wire.TransitionState(
                switched_on=transition.name not in net.switched_off,
                enabled=status.enabling.enabled,
                enabling_degree=status.enabling.enabling_degree,
                waiting_for_free_token=status.enabling.waiting_for_free_token,
                firable=status.firable,
                waiting_for_thread=transition.name in waiting,
                reserved=reserved.get(transition.name, []),
                in_flight=flying.get(transition.name, []),
                between_tries=between.get(transition.name, []),
                counts=_wire_counts(FiringCounts.of_transition(net, transition.name)),
                priority=status.priority,
                outranked_by=_outranked_by(status),
                held_back=held_back.get(transition.name),
                waiting_for_work_inside=inside.get(transition.name),
                failure_inside=failures.get(transition.name),
                no_completion_criteria=_lacking(status),
                enabling_failed=True if status.enabling_failed else None,
                binding_failed=True if status.binding_failed else None,
                priority_failed=True if status.priority_failed else None,
                enabled_since=_maybe_iso(status.enabled_since),
                due=_maybe_iso(status.due),
                timing_failed=True if status.timing_failed else None,
            )
            for transition, status in zip(net.transitions, statuses.values())
        }

    def _in_flight(
        self, record: _NetRecord, firing: FiringInFlight, views: dict[PlaceKey, _PlaceView],
    ) -> wire.FiringInFlight:
        """A firing in flight as a transition's state lists it (§5.2): each token it
        took or reads with the arc, the place and what the arc does, and the token's
        entry as its place would list it (``views``, by place, filled as needed),
        projected by the connection's filter (§13.4), and the room it holds and what
        it left behind (``_holds``)."""
        room, left = self._holds(record, firing)
        return wire.FiringInFlight(
            firing=firing.firing, launched_at=_iso(firing.launched_at),
            due_at=_maybe_iso(firing.due_at), deadline_at=_maybe_iso(firing.deadline_at), times=firing.times,
            tokens=self._firing_tokens(record, firing.tokens, firing.values, firing.keys, views),
            room_reserved=room, left_behind=left, amounts=_amounts_of(record.net, firing.firing),
            try_number=firing.try_number if firing.try_number > 1 else None,
            cancel_asked=firing.cancel_asked or None,
        )

    # --- what places' limits hold ---

    def _holds(
        self, record: _NetRecord, firing: Union[FiringInFlight, FiringReserved],
    ) -> tuple[Optional[list[wire.RoomReserved]], Optional[list[wire.LeftBehind]]]:
        """A firing's ``room_reserved`` and ``left_behind`` as its state entry tells
        them (§5.2), each ``None`` when empty, a place of a net its tokens carry named
        by that net's nested id, read from the tokens the firing holds."""
        if not firing.room_reserved and not firing.left_behind:
            return None, None
        values = {(token.place, token.id): value for token, value in zip(firing.tokens, firing.values)}
        return (
            self._room_reserved(record, firing.room_reserved, values),
            self._left_behind(record, firing.left_behind, values),
        )

    def _room_reserved(
        self, record: _NetRecord, room: tuple[tuple[Union[PlaceKey, CarriedPlace], int], ...], values: dict,
    ) -> Optional[list[wire.RoomReserved]]:
        """``room_reserved`` (§5.2, §7.1): each place, named as ``_named`` names it, and
        the room; ``None`` for none."""
        found = []
        for place, amount in room:
            named = self._named(record, place, values)
            if named is not None:
                found.append(wire.RoomReserved(**named, room=amount))
        return found or None

    def _left_behind(
        self, record: _NetRecord, left: tuple[LeftBehind, ...], values: dict,
    ) -> Optional[list[wire.LeftBehind]]:
        """``left_behind`` (§5.2, §7.1): each arc, how many it left, the place, named
        as ``_named`` names it, and the limit; ``None`` for none."""
        found = []
        for entry in left:
            named = self._named(record, entry.place, values)
            if named is not None:
                found.append(wire.LeftBehind(arc=entry.arc, left=entry.left, **named, limit=entry.limit))
        return found or None

    def _named(self, record: _NetRecord, place: Union[PlaceKey, CarriedPlace], values: dict) -> Optional[dict]:
        """A place a firing of ``record`` holds room in, or was held back by, as the
        wire names it (§5.2): a place of its own net as an arc names its place, and a
        place of a net a token carries by that net's ``nested_id`` and the place's
        name there. The net is found in the token ``values`` holds, by place and id,
        a token the firing took; or, for a token in its place, in the marking. ``None``,
        logged, for a net found in neither, which the wire cannot name."""
        if not isinstance(place, CarriedPlace):
            return _where(place)
        path = place.path
        last = path[-1]
        key: PlaceKey = last.place if len(path) == 1 else Port(path[0].place, last.place)
        token = values.get((key, last.token), _MISSING)
        net: Optional[Net] = None
        if token is not _MISSING and NestedNets.holds_nets(token):
            net = NestedNets.of(token).get(last.net or "")
        if net is None:
            net = record.net
            try:
                for step in path:
                    net = _descend(net, Paths.of_step(step))
            except LookupError:
                _log.warning("no net to name for %r of a firing of %r", place, self._net_name(record))
                return None
        return {"place": place.place, "nested_id": str(net.net_id)}

    def _values_of(self, record: _NetRecord, firing: int) -> dict:
        """The tokens firing ``firing`` of ``record`` holds, by place and id, while it is
        reserved, in flight or between tries; none once it has ended."""
        return {
            (token.place, token.id): value
            for held_by, token, value in NetOperations._tokens_held(record.net) if held_by == firing
        }

    def _held_back(self, record: _NetRecord, statuses: dict[str, TransitionStatus]) -> dict[str, wire.HeldBack]:
        """Why a place's limit alone holds each transition of ``record`` that is not
        enabled back, by name, those it holds back alone: read from ``statuses``
        (``TransitionStatus.held_back``), which the one reading of a state worked
        out. A guard or a filter that raises shows nothing, as it shows the transition
        not enabled. At a quantitative place each tells its numbers and every further reason
        (``_held_back_at``)."""
        found: dict[str, wire.HeldBack] = {}
        for name, status in statuses.items():
            why = status.held_back
            if why is None:
                continue
            named = self._named(record, why.place, {})
            if named is not None:
                found[name] = self._held_back_at(record, why, named)
        return found

    @staticmethod
    def _held_back_at(record: _NetRecord, why: HeldBack, named: dict) -> wire.HeldBack:
        """One transition's ``held_back`` (§5.2), its place ``named``: the limit, the arc and the
        place, and at a quantitative place the numbers too, as the library compared them."""
        place = None if isinstance(why.place, CarriedPlace) else record.net.place_named(why.place)
        if not isinstance(place, QuantitativePlace):
            return wire.HeldBack(limit=why.limit, arc=why.arc, **named)

        def told(each: HeldBack) -> wire.HeldBack:
            asked, had = (
                None if number is None else WrittenAmounts.written(place.kind, number) for number in (each.asked, each.had)
            )
            return wire.HeldBack(
                limit=each.limit, arc=each.arc, **named, asked=asked, had=had,
                also=[told(further) for further in each.also] or None,
            )
        return told(why)

    def _firing_tokens(
        self, record: _NetRecord, launched: tuple[LaunchedToken, ...], values: tuple[Any, ...],
        keys: tuple[Optional[dict], ...], views: dict[PlaceKey, _PlaceView],
    ) -> list[wire.FiringToken]:
        """The tokens a firing reserved or in flight took or reads, as its state entry
        lists them (``_in_flight``), each with the keys it was taken with or rests with."""
        tokens: list[wire.FiringToken] = []
        for position, (token, value) in enumerate(zip(launched, values)):
            kept = keys[position] if position < len(keys) else None
            if not self._keeps(record, token.place, value, kept):
                continue
            view = views.get(token.place)
            if view is None:
                view = views[token.place] = self._view(record, token.place, record.net._piece)
            entry = view.render(token.id, value, kept)
            tokens.append(wire.FiringToken(
                arc=token.arc, **_where(token.place), does=token.does, **entry.model_dump(exclude_none=True),
            ))
        return tokens

    # --- the thread limit ---

    def _thread_limit_now(self) -> ThreadLimit:
        """The loaded net's thread limit and threads in use as the wire tells them: the
        limit in force in its tree, which ``load`` stated, the library's count over
        it and every net inside it, which changes only at moments the lines tell, a
        launch, a landing, a failure and a try's failure, and whether the system
        refuses a thread there (``ThreadLimits.of_net``)."""
        return ThreadLimits.of_net(self._loaded.outer.net)

    def _threads_told(self) -> wire.ThreadLimit:
        """``threads`` as a state and an ``enabled`` carry it (§5), from one reading
        (``_thread_limit_now``): the limit in force in the loaded net's tree; the
        threads in use, ``(per_thread, count)`` pairs in ascending ``per_thread``, each
        count above 0; and ``refused``, true while the system refuses a thread in the
        tree, left out otherwise."""
        found = self._thread_limit_now()
        return wire.ThreadLimit(
            limit=found.limit, in_use=sorted(found.in_flight.items()), refused=True if found.refused else None,
        )

    def _waiting_for_thread(self, record: _NetRecord, statuses: dict[str, TransitionStatus]) -> set[str]:
        """The transitions of ``record`` that wait for a thread (§5.2): firable, their
        tokens free, and their transition function does not fit the thread limit
        (``ThreadLimits.fits``)."""
        thread_limit = self._thread_limit_now()
        return {
            transition.name for transition, status in zip(record.net.transitions, statuses.values())
            if status.firable and status.enabling.enabling_degree > 0
            and not ThreadLimits.fits(thread_limit, transition)
        }

    # --- launching ---

    def _ensure_launchable(self, act: str) -> None:
        """Refuse ``act``, a launch, with ``function_still_running`` while a function
        abandoned in the loaded net's tree has not been told returned
        (``AbandonedFunctions``): from its ``failed`` to its ``function_returned``."""
        found = AbandonedFunctions.in_tree(self._loaded.outer.net, sweep=False)
        if found:
            refusal = AbandonedFunctions._refusal(act, found, self._loaded.outer.net)
            raise ProtocolError(ErrorCode.FUNCTION_STILL_RUNNING, str(refusal))

    async def _launching(
        self, act: str, call: Callable[[_OwnChange], Awaitable[Any]], out: Outgoing, *, cancels: bool = False,
    ) -> Any:
        """Await ``call``, a launch, or with ``cancels`` a cancel, through the library,
        handed what gathers its own change (``_OwnChange``), and answer what refused it
        with its code (``REFUSALS``) and the library's words, ``act`` named as what was
        refused (a press, which the library refuses as a ``fire``), or with
        ``net_function_failed`` for any other error: a guard, a filter, a binding
        function, a priority, a timing or a selector that failed, or a copy of a token.
        The library refuses a call only before it has changed what it was asked to, so an
        error of a refusal's type met after that, an observer's say, is no refusal.
        Its words say what the call had done by then (``_done_by_then``); that, and what
        the call landed, are told before the error. The request is applied
        (``ProtocolError.applied``) where it had launched, reserved or cancelled a firing
        itself, or met a ``net_function_failed`` after any launch.
        A due try it was refused a thread for is told by the answer that waits for that
        try's firing too (``_Loaded.no_thread_answered``). A try due that the firing held
        back has a wake of its own to launch it (``_tries_timer``)."""
        own = self._loaded.own = _OwnChange()
        try:
            handles = await call(own)
            self._loaded.let_go = True
            return handles
        except Exception as error:
            launches = _launches_in(self._flush(out))
            if isinstance(error, ThreadUnavailableError) and error._firing is not None:
                self._loaded.no_thread_answered = error
            for kind, code in () if own.flights else REFUSALS:
                if isinstance(error, kind):
                    said = self._said(error)
                    named = getattr(error, "act", None)
                    if isinstance(named, str) and named != act and said.startswith(f"{named} is refused"):
                        said = act + said[len(named):]
                    raise ProtocolError(code, said) from error
            raise ProtocolError(
                ErrorCode.NET_FUNCTION_FAILED,
                f"{act} met an error {_done_by_then(launches, own, cancels)}: "
                f"{type(error).__name__}: {self._said(error)}",
                applied=launches > 0 or bool(own.flights),
            ) from error

    async def _fire(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``fire {transition?, wait?}`` (§6.3): the transition named, or the net's
        choice, one deep step, answered at launch (``_answer``)."""
        name = _optional_string(params, "transition")
        wait = _flag(params, "wait")
        net = self._loaded.outer.net
        if name is not None:
            handle = await self._launching(f"firing {name!r} by name", lambda own: Launching.fire(net, name, own=own), out)
        else:
            handle = await self._launching("a firing", lambda own: Launching.fire(net, None, own=own), out)
        self._flush(out)
        self._answer(request_id, [handle] if handle is not None else [], wait, out)

    async def _step(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``step {wait?}`` (§6.3): a maximal step of the loaded net's own transitions
        (``NetOperations.step``), answered at launch (``_answer``)."""
        wait = _flag(params, "wait")
        net = self._loaded.outer.net
        handles = await self._launching("a step", lambda own: Launching.step(net, own=own), out)
        self._flush(out)
        self._answer(request_id, handles, wait, out)

    async def _launch(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``launch {transition | firing, value?, wait?, path?, nested_id?}`` (§6.3): the
        oldest firing reserved of the transition named, or the reserved firing whose id
        is given, one of the two, launched with ``value``, ``null``, a boolean, a number
        or a string (``Launching.launch``), in the loaded net or the net inside it
        that ``path`` or ``nested_id`` names (``_target``), encapsulated or exposed. It is
        answered as a named ``fire`` is (``_answer``), and the answer names a net inside as
        ``inject``'s does, with its stamp. Judged in the loaded net's tree: its
        abandoned functions refuse it, and its thread limit bounds it.
        ``invalid_params`` for both or neither, or a value of another kind;
        ``unknown_net`` for an address that names no live net; ``held_by_firing`` for a
        net a firing holds; ``not_reserved`` when nothing named is reserved; the other
        refusals as ``fire``'s."""
        name = _optional_string(params, "transition")
        firing = _firing_id(params)
        if (name is None) == (firing is None):
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS, 'launch names a "transition" or a "firing": one of the two, not both',
            )
        try:
            value = Launching.checked_value(params.get("value"))
        except ValueError as error:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, str(error)) from error
        wait = _flag(params, "wait")
        record = self._target(params)
        _ensure_handed(record.net, name, firing, value)
        handle = await self._launching(
            Launching.act(name, firing),
            lambda own: Launching.launch(record.net, name, firing=firing, value=value, own=own), out,
        )
        self._flush(out)
        self._answer(request_id, [handle], wait, out, record)

    async def _cancel(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``cancel {transition | firing, path?, nested_id?}`` (§6.3): the oldest firing
        reserved of the transition named, or the reserved firing whose id is given, one
        of the two, fails as cancelled (``NetOperations.cancel``), in the loaded net or
        the net inside it that ``path`` or ``nested_id`` names (``_target``), answered as
        a ``launch`` is, the firing with its end. ``invalid_params`` for both or neither;
        ``unknown_net``, ``held_by_firing``, ``unknown_transition`` and ``not_reserved``
        as for ``launch``; nothing that keeps a transition function from starting refuses
        it."""
        name = _optional_string(params, "transition")
        firing = _firing_id(params)
        if (name is None) == (firing is None):
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS, 'cancel names a "transition" or a "firing": one of the two, not both',
            )
        record = self._target(params)
        handle = await self._launching(
            Launching.cancel_act(name, firing), lambda own: _cancelling(record.net, name, firing, own), out,
            cancels=True,
        )
        self._flush(out)
        self._answer(request_id, [handle], False, out, record)

    def _answer(
        self, request_id: str, handles: list[Firing], wait: bool, out: Outgoing, record: Optional[_NetRecord] = None,
    ) -> None:
        """The answer to ``fire``, ``step`` or ``launch``, written now with each firing
        that has ended carrying its end; or, with ``wait``, written once each of its
        firings has ended (``_settle``). A firing reserved is listed under ``reserved`` and waited for by
        no answer. ``record``, a net inside that a ``launch`` addressed, is the net its
        firing is in, which the answer names (``_launch_result``)."""
        inner = record if record is not None and not record.is_outer else None
        launched = [handle for handle in handles if not handle.reserved]
        reserved = [self._firing_entry(handle)[1] for handle in handles if handle.reserved]
        entries = [self._firing_entry(handle, inner) for handle in launched]
        if wait and any(handle.outcome is None for handle in launched):
            self._loaded.pending.append(_Pending(request_id, entries, reserved, inner))
            return
        out.lines.append(Lines.result(request_id, self._launch_result(entries, reserved, inner)))

    def _firing_entry(
        self, handle: Firing, record: Optional[_NetRecord] = None,
    ) -> tuple[tuple[Optional[int], int], wire.FiringEntry]:
        """A firing as an answer names it, keyed by its net's nested id and its id:
        ``path`` and ``nested_id`` for one in a net inside, that of ``record`` when
        given, the net a ``launch`` addressed, wherever the firing was reserved from."""
        if record is not None:
            return (record.nested_id, handle.id), wire.FiringEntry(
                firing=handle.id, transition=handle.transition, path=list(self._path_of(record)),
                nested_id=str(record.nested_id),
            )
        if not handle.path:
            return (None, handle.id), wire.FiringEntry(firing=handle.id, transition=handle.transition)
        net = NestedNets.resolve(self._loaded.outer.net, handle.path)
        return (net.net_id, handle.id), wire.FiringEntry(
            firing=handle.id, transition=handle.transition, path=list(Paths.of_steps(handle.path)),
            nested_id=str(net.net_id),
        )

    def _ended_entry(self, key: tuple[Optional[int], int], entry: wire.FiringEntry) -> wire.FiringEntry:
        """``entry`` with its firing's end, as its ``landed`` or ``failed`` told it,
        once one has, else as ``_asked_entry`` gives it."""
        ended = self._loaded.ends.get(key)
        return entry.model_copy(update=ended) if ended else self._asked_entry(entry)

    def _asked_entry(self, entry: wire.FiringEntry) -> wire.FiringEntry:
        """``entry``, saying ``cancel_asked`` where its firing is under way as the answer is
        written and its cancel was asked, by the program say."""
        record = self._net_by_id(None if entry.nested_id is None else int(entry.nested_id))
        flight = None if record is None else record.net._live.get(entry.firing)
        return entry.model_copy(update={"cancel_asked": True}) if flight is not None and flight.cancel_asked else entry

    def _launch_result(
        self, entries: list[tuple[tuple[Optional[int], int], wire.FiringEntry]],
        reserved: Optional[list[wire.FiringEntry]] = None, record: Optional[_NetRecord] = None,
    ) -> wire.LaunchResult:
        """The answer's result: about the loaded net, or about ``record``, the net inside
        a ``launch`` addressed, as ``inject``'s is, its stamp that net's own, with
        its ``path`` and ``nested_id`` (§12.3)."""
        result = wire.LaunchResult(
            firings=[self._ended_entry(key, entry) for key, entry in entries],
            reserved=[self._asked_entry(entry) for entry in reserved or ()] or None,
            marking_stamp=self.marking_stamp if record is None else record.marking_stamp,
            **self._run_told(),
        )
        return result if record is None else self._addressed(record, result)

    async def _settle(self, out: Outgoing) -> None:
        """What the firings that ended let go on: the answers whose firings have all
        ended (``_answer_pending``), while the net still runs; then a running net
        stopped by the first failure told in its tree while it ran, whoever launched
        and landed the firing, one cancelled as asked for or declared ending nothing
        (``_failed_while_running``), or else by a key that failed as its turn, or what a
        wake or a request landed, changed a net a token carries (``_keys_met``,
        ``_request_keys``, ``_stop_keys``). So the answer of
        a request whose firing failed comes before the ``execution_stopped`` that
        failure gives. A key that failed in the same call as a firing whose failure
        stops the run is told before those answers (``_unstopped``). A try the machine
        gave no thread for in the runner's own catch-up (``_Loaded.no_thread``) is
        answered ``thread_unavailable`` where an answer waits for its firing, which
        stays between tries, and stops a running net, as it ends the library's run: no
        other failure stops that net in the same call, since no try is launched after one
        (``_goes_on``), and what the call launched before is still to land. In a net not
        running, where no answer tells it, a notification does, before the other answers
        (``_tell_no_thread``). One that a request's call met
        (``_Loaded.no_thread_answered``) ends that call, not the run, and is told by the
        request's answer, before the one that waits for its firing."""
        loaded = self._loaded
        if loaded is None:
            return
        own = loaded.run_firing
        if own is not None and own.outcome is not None and not loaded.turn_due:
            loaded.run_firing = None
        failures, loaded.failures = loaded.failures, []
        keys, loaded.keys_failed = loaded.keys_failed, []
        no_thread, loaded.no_thread = loaded.no_thread, None
        answered, loaded.no_thread_answered = loaded.no_thread_answered, None
        stopped_by_keys = bool(keys) and loaded.running and not failures
        if keys and not stopped_by_keys:
            self._unstopped(keys, out)
        if no_thread is not None and not loaded.running and not self._waited_for(no_thread):
            self._tell_no_thread(no_thread, out)
        self._answer_pending(out, answered if no_thread is None else no_thread)
        if failures and loaded.running:
            first = failures[0].outcome
            self._stop_failed(first.error if first is not None else None, out)
        elif stopped_by_keys:
            self._stop_keys(keys, out)
        elif no_thread is not None and loaded.running:
            self._failed_choice(no_thread, out)

    def _waited_for(self, no_thread: ThreadUnavailableError) -> bool:
        """Whether an answer waits for the firing whose due try got no thread."""
        unlaunched = self._firing_of(no_thread)
        return any(key == unlaunched for pending in self._loaded.pending for key, _entry in pending.entries)

    def _tell_no_thread(self, error: ThreadUnavailableError, out: Outgoing) -> None:
        """A due try the machine gave no thread for, where no answer and no stop tells
        it: logged, and told by a ``thread_unavailable`` notification (§7.2), with the
        ``error_type`` and ``message`` a stop gives it, its firing and transition, and
        the ``path`` and ``nested_id`` of its net where that is a net inside."""
        net_id, firing = self._firing_of(error)
        record = self._net_by_id(net_id)
        inner = record is not None and not record.is_outer
        _log.warning("a try that came due did not launch: %s", self._said(error))
        out.lines.append(wire.ThreadUnavailable(
            error_type=type(error).__name__, message=self._said(error), firing=firing, transition=error.transition,
            path=list(self._path_of(record)) if inner else None, nested_id=None if net_id is None else str(net_id),
            marking_stamp=self.marking_stamp, **self._run_told(),
        ).line())

    def _answer_pending(self, out: Outgoing, no_thread: Optional[ThreadUnavailableError] = None) -> None:
        """Write each answer whose firings have all ended, in the order asked,
        ``key_failed`` where a key failed as one of them ended (``_to_answers``), or
        ``thread_unavailable`` where it waits for the firing whose due try got no
        thread, ``no_thread``. Called as a call settles
        (``_settle``), and before a turn's stop is written, whatever stops it
        (``_stopped``, ``_failed_choice``), so that every answer what the turn landed
        completes comes before it (§6.3)."""
        loaded = self._loaded
        unlaunched = None if no_thread is None else self._firing_of(no_thread)
        if loaded.pending:
            waiting: list[_Pending] = []
            for pending in loaded.pending:
                if no_thread is not None and any(key == unlaunched for key, _entry in pending.entries):
                    out.lines.append(Lines.error(
                        pending.request_id, ErrorCode.THREAD_UNAVAILABLE, self._said(no_thread),
                    ))
                elif not all(
                    key in loaded.ends and not self._try_waits_for_a_thread(key) for key, _entry in pending.entries
                ):
                    waiting.append(pending)
                elif pending.keys_failed:
                    out.lines.append(self._key_answer(pending.request_id, pending.keys_failed))
                else:
                    out.lines.append(Lines.result(
                        pending.request_id, self._launch_result(pending.entries, pending.reserved, pending.record),
                    ))
            loaded.pending = waiting
        wanted = {key for pending in loaded.pending for key, _entry in pending.entries}
        loaded.ends = {key: ended for key, ended in loaded.ends.items() if key in wanted}

    def _firing_of(self, error: ThreadUnavailableError) -> tuple[Optional[int], int]:
        """The firing whose due try the machine gave no thread for, as
        ``_Loaded.pending`` names it."""
        assert error._firing is not None, "a due try's refusal names its firing"
        net_id, firing = error._firing
        return None if net_id == self._loaded.outer.net.net_id else net_id, firing

    def _try_waits_for_a_thread(self, key: tuple[Optional[int], int]) -> bool:
        """Whether an answer that waits for the firing ``key``, between tries on a
        clock that stands still, waits on for it (``rules/firing.md`` 27): its try is
        due and waits for a thread alone (``Flights._waits_for_thread``), which a
        firing in flight in the tree may give back, as the library's wait waits."""
        loaded = self._loaded
        if loaded.ends.get(key) != {}:
            return False
        flying = loaded.between.get(key)
        net = None if flying is None else flying.net
        flight = None if net is None else net._live.get(key[1])
        if net is None or flight is None or flight.firing_ids.next_try_ms is None:
            return False
        at = Retries.due_at(net, flight)
        if at is None or at > ClockStates.reading(net._clock) or not Flights._waits_for_thread(net, flight):
            return False
        return any(
            each.started for inner in Flights.tree(Containment.outermost(net)) for each in inner._live.values()
        )

    def _stop_failed(self, error: Optional[BaseException], out: Outgoing) -> None:
        """A running net stops: ``execution_stopped``, ``transition_failed``, with the
        failure's type and words, the user's error behind a ``TransitionFailedError``,
        and what the library told after it, a failure that followed it in the same
        firing or the try a failing wait followed, after them (``_then``)."""
        self._set_running(False)
        cause = _cause(error) if error is not None else None
        message = self._said(cause) if cause is not None else None
        later = _Refusals.later_on(error) if isinstance(error, TransitionFailedError) else None
        if message is not None and later is not None:
            message = self._then(message, later)
        out.lines.append(wire.ExecutionStopped(
            reason="transition_failed",
            error_type=type(cause).__name__ if cause is not None else "Error",
            message=message,
            marking_stamp=self.marking_stamp, **self._run_told(),
        ).line())

    def _stop_keys(self, failures: list[_KeyFailure], out: Outgoing) -> None:
        """A running net stops on keys that failed as its turn or a landing changed a net
        a token carries (``_keys_met``, ``_request_keys``, §13.1): ``execution_stopped``,
        ``key_failed``, with the innermost key's error's type, the words of a stop (``_key_words``) and
        the ``data`` a ``key_failed`` answer carries (``_key_data``)."""
        failures = _KeptKeys.innermost_first(failures)
        self._set_running(False)
        out.lines.append(wire.ExecutionStopped(
            reason="key_failed", error_type=type(failures[0].error).__name__,
            message=self._key_words(failures, typed=False), data=self._key_data(failures[0]),
            marking_stamp=self.marking_stamp, **self._run_told(),
        ).line())

    def _start(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``start {until?}`` (§6.3): run the net, until ``stop`` or, given ``until``, an
        instant, until its clock reads ``until``. ``invalid_params`` for an ``until``
        that is no instant, one before the clock's reading, and one after the last
        instant a net's clock keeps; then ``function_still_running`` while an abandoned
        function runs whose transition is not switched off when it fails: the run waits
        for the others (``_drive``)."""
        loaded = self._loaded
        until: Optional[int] = None
        if params.get("until") is not None:
            instant = _instant(params["until"], "until")
            clock = loaded.outer.net._clock
            if ClockStates.after_the_last(instant):
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f"'until' is past {LAST_WORDS}, the last instant a net's clock keeps")
            until = ClockStates.exact_ms(instant)
            if until < ClockStates.reading(clock):
                raise ProtocolError(
                    ErrorCode.INVALID_PARAMS,
                    f"'until' is {_iso(instant)}, before the clock's reading, {_iso(ClockStates.now(clock))}; a clock "
                    f"never goes back",
                )
        found = AbandonedFunctions.in_tree(loaded.outer.net, sweep=False)
        blocking = [record for record in found if not Retries.waited_for(record)]
        if blocking:  # a run waits only for functions of transitions switched off when they fail
            refusal = AbandonedFunctions._refusal("a start", blocking, loaded.outer.net)
            raise ProtocolError(ErrorCode.FUNCTION_STILL_RUNNING, str(refusal))
        self._set_running(True)
        loaded.idle = False
        loaded.run_inside = []
        loaded.until = int(until) if until is not None else None
        loaded.until_turn = None
        loaded.over = False
        loaded.went_on = False
        self._result(request_id, {"status": "started", "marking_stamp": self.marking_stamp}, out)

    def _stop(self, request_id: str, params: dict, out: Outgoing) -> None:
        self._set_running(False)
        self._loaded.until = None
        self._loaded.until_turn = None
        self._result(request_id, {"status": "stopped", "marking_stamp": self.marking_stamp}, out)

    def _stopped(
        self, reasons: tuple[EndReason, ...], waits_for: tuple[WaitedFor, ...], out: Outgoing,
        found: Optional[Waiting] = None,
    ) -> None:
        """A running net stops on its own, at rest or at its ``until``:
        ``execution_stopped`` with why (``reasons``, the primary first, which gives its
        ``reason``) and everything it waits for, ``waits_for``; and ``waiting``, the one answer
        ``found``, with ``next_due`` where that is the clock; after the answers what its turn
        landed completes (``_answer_pending``)."""
        next_due = self._next_due() if isinstance(found, ClockWaiting) else None
        waiting = self._waiting(self._loaded.outer, found)
        named = [self._one_waited_for(each) for each in waits_for]
        self._answer_pending(out)
        loaded = self._loaded
        self._set_running(False)
        loaded.until = None
        loaded.until_turn = None
        out.lines.append(wire.ExecutionStopped(
            reason=_STOP_REASONS[reasons[0]], next_due=next_due, waiting=waiting, ended_because=reasons[0],
            reasons=list(reasons), waits_for=named or None, marking_stamp=self.marking_stamp, **self._run_told(),
        ).line())

    def _until_reached(self) -> bool:
        """Whether a running net given ``until`` on a clock that moves has come to it:
        the clock reads ``until`` or later (``_drive``)."""
        loaded = self._loaded
        clock = loaded.outer.net._clock
        return (
            loaded.until is not None and not ClockStates.stands_still(clock)
            and ClockStates.reading(clock) >= loaded.until
        )

    def _next_due(self) -> Optional[str]:
        """The earliest instant anything is due in the loaded net's tree, as the wire
        writes it, or ``None`` (``NetOperations.next_due``)."""
        return _maybe_iso(NetOperations.next_due(self._loaded.outer.net))

    def _shown(
        self, record: _NetRecord, pairs: list[tuple[PlaceKey, int]], judged: Optional[dict] = None,
    ) -> list[tuple[PlaceKey, int]]:
        """The ``(place, id)`` pairs of tokens the connection's filter keeps (all of
        them without a filter), a port's by its subnet's filter: as ``judged`` has it,
        the filter's judgement at the token's event (``_judged``), and otherwise live
        tokens as they stand."""
        kept = []
        for key, token_id in pairs:
            owner, _own = self._owner_of(record, key)
            if owner.filter is None:
                kept.append((key, token_id))
                continue
            if judged is not None and (key, token_id) in judged:
                if judged[(key, token_id)]:
                    kept.append((key, token_id))
                continue
            token = self._live(record, key, token_id)
            if token is not _MISSING and self._keeps(record, key, token, self._kept_for(record, key, token)):
                kept.append((key, token_id))
        return kept

    def _id_chain(self, steps: tuple[wire.PathStep, ...]) -> tuple[int, ...]:
        """The nested ids down a path, outermost first, for the log's filter."""
        chain = []
        net = self._loaded.outer.net
        for step in steps:
            try:
                net = _descend(net, step)
            except LookupError:
                break
            chain.append(net.net_id)
        return tuple(chain)

    async def _drive(self, out: Outgoing) -> None:
        """Keep a running net going, one transition at a time: once the run's own last
        firing has ended, its next turn, an unnamed ``fire``, which launches the tries due and
        chooses nothing while a later try of a firing of the net, whoever launched it, or of
        one the run launched in a net inside, is in flight (``Launching.fire``), after what has returned
        lands: a failure told in the tree then launches nothing, and the run stops as
        the call settles (``_settle``), as it does for a failure of its own inline
        firing. While a function abandoned in the tree runs, the run stops with
        ``function_still_running`` unless each such function's transition is switched
        off when it fails, when it waits for their return. One that ends within the
        turn (an inline transition function), landed or failed in a way that ends no
        run, has the next turn handed out through the caller's queue (``Launch`` of
        a ``Landing`` with no firing), so that requests are served between turns. A
        turn that reserves a firing hands out the next turn likewise: no turn waits on
        a reservation. With nothing to fire it waits for a landing while anything is
        in flight; and otherwise it is at rest (``_at_rest``), unless a turn more would
        launch what a hold its choice ended kept back, or what came due as it looked,
        when it takes that turn, once (``_a_turn_more``). On a clock that moves,
        the turn that begins once the clock reads the run's ``until``
        (``_until_reached``) is its last (``_Loaded.until_turn``), as the library's
        round at ``until`` is: it goes as any turn, landing, launching the tries due,
        failing what is out of time and firing what can, but for what came due only after
        ``until``, so that what is due by
        ``until`` happens on either kind of clock; the run stops (``_ends_at_until``)
        once that turn has ended, or at once where it fires nothing or waits for a
        function abandoned, what is in flight landing after. A run a firing held past
        ``until`` takes no such turn (``_Loaded.over``): it stops once its own firing has
        ended, launching nothing more. A choice that fails, or a
        refusal of the whole net, stops it, and so, as the call settles, does a key that
        fails as the turn's catch-up or its firing changes a net a token carries
        (``_keys_met``): the turn launches nothing more. A key that fails in a turn
        whose choice fails is told before the stop (``_unstopped``)."""
        loaded = self._loaded
        if loaded is None or not loaded.running or loaded.turn_due:
            return
        own = loaded.run_firing
        if own is not None:
            if own.outcome is None and not own.between_tries:
                return
            loaded.run_firing = None  # ended, or between tries, which holds the run no more than a reservation
        at_until = self._until_reached()
        if loaded.over or at_until and loaded.until_turn is not None:  # held past until, or its turn there has ended
            self._ends_at_until(out, loaded.until_turn or [])
            return
        net = loaded.outer.net
        begun: list[Net] = []  # the nets whose choice the turn begins, whose answers its rest reads
        changes: list[_Change] = []  # the turn's, whose keys a failure of the choice does not stop the run on
        try:
            with _KeptKeys.collected() as landing:
                changes.append(landing)
                await Launching.catch_up(net, self._goes_on(at_until))
            if landing.failures:
                self._keys_met(landing.failures, self._flush(out), out)
            if loaded.failures or loaded.keys_failed:
                self._flush(out)
                return
            if not at_until and self._until_passed():  # as an inline try ran, or as the turn looked
                loaded.over = _launches_in(self._flush(out)) > 0
                loaded.turn_due = True
                out.launches.append(Launch(_turn(self.generation)))
                return
            if Retries.ensure_run_may_launch(net, "a firing"):
                # Each function abandoned is of a transition switched off when it fails: the run
                # waits for its return (``function_returned``), which keeps it going.
                self._flush(out)
                if at_until:
                    self._ends_at_until(out, begun)
                return
            with _KeptKeys.collected() as turn:
                changes.append(turn)
                handle = await Launching.fire(
                    net, None, begun=begun, goes_on=self._goes_on(at_until),
                    chooses=lambda: not self._met_a_failure(),  # one it lands ends the run
                    due_by=loaded.until if at_until else None,  # what came due since is not the run's
                    launched_inside=loaded.run_inside,
                )
        except Exception as error:
            events = self._flush(out)
            keys = [failure for change in changes for failure in change.failures]
            if keys:
                self._to_answers(keys, _ended_in(events))
                self._unstopped(keys, out)
            if isinstance(error, ThreadUnavailableError) and error._firing is not None:
                loaded.no_thread = error  # a try's: the answer that waits for its firing comes before the stop
                return
            self._failed_choice(error, out)
            return
        went_on, loaded.went_on = loaded.went_on, False
        self._keys_met(turn.failures, self._flush(out), out)
        if loaded.keys_failed:
            return  # the run stops as the call settles, launching nothing more
        if handle is None and loaded.failures:
            return  # its fire landed a failure, and launched nothing after it: the run stops as the call settles
        if handle is None:
            if at_until:  # nothing more fires: what is in flight lands after the stop
                self._ends_at_until(out, begun)
            elif not loaded.flying:  # a landing may let something fire
                read = not went_on and self._reads_a_turn_more()
                try:
                    going_on = read and self._a_turn_more(begun)
                except Exception as error:  # what the next turn's choice would meet
                    self._failed_choice(error, out)
                    return
                if going_on:
                    loaded.went_on = loaded.turn_due = True
                    out.launches.append(Launch(_turn(self.generation)))
                    return
                self._at_rest(out, begun, read)
            return
        loaded.idle = False
        loaded.run_inside = [each for each in (*loaded.run_inside, handle) if each.path and not each.ended]
        loaded.until_turn = begun if at_until else None
        if handle.reserved or handle.between_tries:
            loaded.over = handle.between_tries and not at_until and self._until_passed()
            loaded.turn_due = True
            out.launches.append(Launch(_turn(self.generation)))
            return
        loaded.run_firing = handle
        outcome = handle.outcome
        if outcome is None:
            return
        loaded.over = not at_until and self._until_passed()  # its inline function ran as until passed
        if not outcome.landed and loaded.failures:  # else its failure switched it off, and ends no run
            loaded.run_firing = None  # told as it failed: the run stops as the call settles
            return
        loaded.turn_due = True
        out.launches.append(Launch(_turn(self.generation)))

    def _ends_at_until(self, out: Outgoing, begun: list[Net]) -> None:
        """A run on a clock that moves stops as its turn at ``until`` has ended (§6.3), or
        once its own firing, in flight as ``until`` passed, has, as the library's run does
        there, naming the first thing due by then that did not launch, with what it waits
        for and ``next_due``, as on a clock that stands still (``_at_rest``). Its instant is
        the primary reason. It is at rest too where nothing is waited for, nothing is in flight,
        and a turn more would launch nothing. Read on the turn's answers, the nets in ``begun`` asked
        nothing again. What a guard, a filter, a priority or a timing raises here stops
        it as a failed choice."""
        loaded = self._loaded
        net = loaded.outer.net
        assert loaded.until is not None
        try:
            Waits.begin(net, begun)
            launches = Waits.would_launch(net)
            more = launches or bool(loaded.flying)
            stuck = Waits.due_by(net, loaded.until, launches=more)
            found = None if stuck is None else Waits.first(net, stuck=stuck, name=self._net_named)
            waits_for = Outstanding.of(net, until=loaded.until, rechecks=not more, name=self._net_named)
            at_rest = not (more or waits_for) and Waits.first(net) is None
        except Exception as error:
            self._failed_choice(error, out)
            return
        self._stopped(_reached(waits_for, at_rest), waits_for, out, found)

    def _failed_choice(self, error: Exception, out: Outgoing) -> None:
        """A running net whose turn's choice failed, or met a refusal of the whole net,
        stops: ``execution_stopped``, ``"transition_failed"``, saying the error, after
        the answers what its turn landed completes (``_answer_pending``)."""
        self._answer_pending(out)
        loaded = self._loaded
        self._set_running(False)
        loaded.until = None
        loaded.until_turn = None
        out.lines.append(wire.ExecutionStopped(
            reason="transition_failed", error_type=type(error).__name__, message=self._said(error),
            marking_stamp=self.marking_stamp, **self._run_told(),
        ).line())

    def _reads_a_turn_more(self) -> bool:
        """Whether a turn that fired nothing reads whether a turn more would launch
        something (``_a_turn_more``): where the loaded net holds nets, since only a net
        that holds nets holds one still, and its tree is not kept quiet, where a step
        launches nothing, or, on a clock that moves, a firing in its tree is between
        tries, which a tree kept quiet can hold; and where it holds none, on a clock
        that moves, where a transition of it declares a timing or tries more than once.
        On a clock that moves such a transition, or a try, can come due as the turn
        looks, after its choice and the tries due were read."""
        net = self._loaded.outer.net
        index = net._index
        moves = not ClockStates.stands_still(net._clock)
        if index is None or index.holds_nets:
            return not KeptAnswers.quiet(net) or moves and KeptAnswers.tree(net).between
        return (bool(index.timings) or index.tries_again) and moves

    def _a_turn_more(self, begun: list[Net]) -> bool:
        """Whether a running net whose turn fired nothing, with nothing in flight, takes
        a turn more, as the library's run takes a round more: where a turn more would
        launch something (``Waits.would_launch``), the turn's choice having ended a
        hold (``rules/nets-inside-nets.md`` 21) that kept a net from launching, or
        something having come due as the turn looked, so that the run stops only once
        nothing it can launch remains (``rules/firing.md`` 4).
        Read in a reading begun here of every net of the tree but those whose choice
        the turn began (``begun``), which its rest then reads (``_at_rest``); never in
        the turn after one that went on so, which stops the run where it too fires
        nothing, so that a reading the next choice did not bear out cannot keep it
        going (``_drive``). What a guard, a filter, a priority or a timing raises
        here is raised, as the next turn's choice would meet it."""
        net = self._loaded.outer.net
        Waits.begin(net, begun)
        return Waits.would_launch(net)

    def _at_rest(self, out: Outgoing, begun: list[Net], read: bool = False) -> None:
        """A running net with nothing to fire and nothing in flight (§6.3), as the
        library's run at rest, on the answers of the turn that found nothing to fire:
        that turn began the choices of the nets in ``begun``, which are asked nothing
        again, and with ``read`` the reading of every other net of the tree began
        already (``_a_turn_more``). Given ``until``, on a clock that stands still it
        advances the clock to the next instant anything is due at or before ``until``
        and takes its next turn, each advance told by ``clock`` first, and with
        nothing more due by then advances it to ``until`` and stops there; on a clock that moves it waits for the timer
        (``_hand_out``), at ``until`` at the latest; something due by ``until`` that the
        run cannot bring about ends it there, a ``"24/7"`` net too, as the library's run
        ends. Otherwise it
        is at rest as the library's run says (``Waits.at_rest``): on a clock that moves
        a net that waits for the clock, a reservation beside it or not, waits for the
        timer; else a ``"24/7"`` net idles, ``idle`` once per spell, carrying
        ``next_due`` and what it waits for, and any other stops, ``"waiting"`` with
        what it waits for, and ``next_due`` where that is the clock, or
        ``"no_enabled_transitions"`` where nothing waits."""
        loaded = self._loaded
        net = loaded.outer.net
        clock = net._clock
        still = ClockStates.stands_still(clock)
        stuck = None
        if loaded.until is not None:
            if not still:
                return
            reading = ClockStates.reading(clock)
            found = KeptAnswers.due(net)
            if found is not None and reading < found.at <= loaded.until \
                    and (found.kind != "deadline" or Retries.waits_between(found)):
                self._run_advances(found.at, out)
                return
            if found is None or found.at > loaded.until:
                until = loaded.until
                if reading < until:
                    self._run_advances(until, out, turn=False)
                if not read:
                    Waits.begin(net, begun)
                waits_for = Outstanding.of(net, until=until, name=self._net_named)
                self._stopped(_reached(waits_for, not waits_for and Waits.first(net) is None), waits_for, out)
                return
            stuck = found  # due by ``until`` and not brought about by the run: it ends where the clock got to
        if not still and TimedTransitions.earliest(net, after=ClockStates.reading(clock), driven=True) is not None:
            return  # as the library's run sleeps, asking nothing again
        if read:
            found_waiting = Waits.first(net, stuck=stuck, name=self._net_named)
        else:
            found_waiting = Waits.at_rest(net, stuck=stuck, begun=begun, name=self._net_named)
        if loaded.entry.mode == CONTINUOUS_MODE and stuck is None:
            if not loaded.idle:
                loaded.idle = True
                waiting = self._waiting(loaded.outer, found_waiting)
                out.lines.append(wire.Idle(
                    idle_since=_iso(ClockStates.now(clock)), next_due=self._next_due(), waiting=waiting,
                    marking_stamp=self.marking_stamp, **self._run_told(),
                ).line())
        elif found_waiting is None:
            self._stopped(("at_rest",), (), out)
        else:
            waits_for = Outstanding.of(net, until=loaded.until, stuck=stuck, name=self._net_named)
            at_until = loaded.until is not None and ClockStates.reading(clock) >= loaded.until
            self._stopped(_reached(waits_for, False) if at_until else ("waiting",), waits_for, out, found_waiting)

    def _run_advances(self, at: int, out: Outgoing, turn: bool = True) -> None:
        """A run moves the clock that stands still to ``at``, in milliseconds on it, as
        an ``advance`` would, and tells it (``_tell_clock``); with ``turn``, its next
        turn is handed out."""
        loaded = self._loaded
        reading = NetOperations.advance(loaded.outer.net, to=ClockStates.instant(at))
        self._tell_clock(reading, out)
        if turn:
            loaded.turn_due = True
            out.launches.append(Launch(_turn(self.generation)))

    # --- input ---

    def _inject(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``inject {place, port?, token}``: a port by its pair on the net around
        its subnet, which tells the change, or by its own name on the subnet,
        which does (§12.7); the port's subnet mints the id either way. The runner
        is outside every net, so an encapsulated net takes the token only at one of its
        ports and refuses any other place, a port pair of one of its subnet places
        included, with ``encapsulated_net`` (§12.7); nothing is added. A net inside an
        encapsulated net takes no token from the runner at all, by ``path`` or by
        ``nested_id``, an encapsulated net shielding the nets inside it: every net
        around the one addressed must be declared exposed. A place that has no room for
        the token refuses it with ``place_full``, and a net a firing holds
        (``NetOperations.net_held_by``) with ``held_by_firing``. Every reason that holds is
        told, the first leading: a token that does not decode, the net's definition, the
        place's room, what a firing holds (§3, §6.4).

        ``inject {place, port?, amount}`` adds an amount to a quantitative place (``_write_amount``)."""
        place = _string(params, "place")
        port = _optional_string(params, "port")
        if "token" not in params and self._holds_an_amount(params):
            return self._write_amount(request_id, params, "an inject", AddAmount, "injected", out)
        if "token" not in params:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, 'inject needs a "token"')
        record = self._target(params)
        key = self._place_key(record, place, port, "an inject")
        node = record.place_nodes[key]
        if not record.serializable[key]:
            raise ProtocolError(
                ErrorCode.NOT_SERIALIZABLE,
                f"{'' if isinstance(key, Port) else 'place '}{Places.words(key)} ({record.type_names[key]}) has no JSON form",
            )
        try:
            token = Serializable.decode(node.type, params["token"])
        except ValueError as error:
            refusal = _unread(record.net, key, node, params["token"], f"not a {record.type_names[key]}: {self._said(error)}")
            refused = self._write_refused(refusal, f"an inject at {_place_words(key)}")
            assert refused is not None
            raise refused from error
        try:
            self._apply(record, Extend(place=key, tokens=[token]))
        except PetritypeError as error:
            # The command the inject is applied as names itself; the answer names the request, its
            # place where the library's words for an encapsulated net do not.
            act = "an inject" if isinstance(error, EncapsulatedNetError) else f"an inject at {_place_words(key)}"
            refused = self._write_refused(error, act)
            if refused is None:
                raise
            raise refused from error
        events = self._flush(out)
        added = next((
            e for e in _events_in(events, record) if isinstance(e, core_events.Added) and e.place == key
        ), None)
        if added is None:
            raise ProtocolError(ErrorCode.INTERNAL, "the token was added without an event")
        self._written(request_id, record, {"status": "injected", "id": str(added.token_id)}, out)

    def _written(self, request_id: str, record: _NetRecord, done: dict, out: Outgoing) -> None:
        """The answer to a write from outside that was ``done`` in the net of ``record``, with that
        net's own stamp, and its ``path`` and ``nested_id`` when it is a net inside (§12.3)."""
        done["marking_stamp"] = record.marking_stamp
        if not record.is_outer:
            done["path"] = Paths.to_wire(self._path_of(record))
            done["nested_id"] = str(record.nested_id)
        self._result(request_id, done, out)

    def _holds_an_amount(self, params: dict) -> bool:
        """Whether the net ``params`` address has a quantitative place, so that an ``inject``
        without a token may be of an amount."""
        try:
            return bool(_QuantitativePlaces.named(self._target(params).net))
        except ProtocolError:
            return False

    def _remove_amount(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``remove_amount {place, port?, amount}`` (§6.4): take an amount from a quantitative place."""
        self._write_amount(request_id, params, "a remove_amount", RemoveAmount, "removed", out)

    def _set_amount(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``set_amount {place, port?, amount}`` (§6.4): make what is present there the number given."""
        self._write_amount(request_id, params, "a set_amount", SetAmount, "set", out)

    def _write_amount(
        self, request_id: str, params: dict, name: str, command: type[Union[AddAmount, RemoveAmount, SetAmount]], done: str,
        out: Outgoing,
    ) -> None:
        """Write the number of a quantitative place from outside every net, by ``command``: at the
        places where ``inject`` puts a token and no other, whole or refused whole, every reason told
        in the order of §3. ``name`` is the request in a few words, and ``done`` its status.
        ``invalid_params`` for a place of tokens, for no ``amount``, and for one that is no number the
        place takes."""
        place = _string(params, "place")
        port = _optional_string(params, "port")
        record = self._target(params)
        key: PlaceKey = place if port is None else Port(place, port)
        node = record.net.place_named(key)
        act = f"{name} at {_place_words(key)}"
        if not isinstance(node, QuantitativePlace):
            self._place_key(record, place, port)  # no place, or a subnet place named alone
            what = ', and an inject there needs a "token"' if command is AddAmount else ""
            raise ProtocolError(ErrorCode.INVALID_PARAMS, str(_QuantitativePlaces.of_tokens(key, act, what)))
        if "amount" not in params:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, f'{act} needs an "amount"')
        try:
            self._apply(record, command(place=key, amount=WrittenAmounts.read(node.kind, params["amount"])))
        except PetritypeError as error:
            refused = self._write_refused(error, name if isinstance(error, EncapsulatedNetError) else act)
            if refused is None:
                raise
            raise refused from error
        self._flush(out)
        self._written(request_id, record, {"status": done}, out)

    async def _press(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``press {control, value?}`` (§6.6): run one of the net's declared controls.
        The control is looked up (``unknown_control``) and the value checked by its
        kind (``Controls.value``, ``invalid_params``); its function gives the command,
        handed the net when it takes it, asked as a guard is (``_asked``), so that it
        changes no net. ``None`` answers ``nothing``. A function that raises, a refused
        change it asked of a net included, and one that returns no command are
        ``internal``. A
        ``Fire`` is a ``fire`` of the transition it names (``NetOperations.fire``),
        answered at launch with the firing, under ``reserved`` for a transition that
        waits for its launch, or refused with the reason it cannot
        launch, as ``fire`` is; it takes no turn. A ``Launch`` is a ``launch`` (``NetOperations.launch``), and a ``Cancel``
        a ``cancel`` (``NetOperations.cancel``), answered and refused likewise, the
        firing a cancel failed under ``firings`` with its end. Any other command goes
        through the engine's command path (``_apply``) as from inside the net, applied
        whole with its events out as an ``inject``'s are, or refused whole with the code
        the same refusal has elsewhere (``_ensure_command``, ``_refused_command``). A
        refusal names the press."""
        loaded = self._loaded
        name = _string(params, "control")
        spec = loaded.controls.get(name)
        if spec is None:
            raise ProtocolError(ErrorCode.UNKNOWN_CONTROL, f"no control named {name!r}")
        value = Controls.value(spec, params)
        outer = loaded.outer
        try:
            command = _asked(spec, value, outer.net)
        except Exception as error:
            raise ProtocolError(
                ErrorCode.INTERNAL, f"control {name!r} raised {type(error).__name__}: {self._said(error)}",
            ) from error
        if command is None:
            self._nothing(request_id, f"{name} has nothing to do", out)
            return
        if not isinstance(command, get_args(Command)):
            raise ProtocolError(ErrorCode.INTERNAL, f"control {name!r} gave {command!r}, which is no command")
        if isinstance(command, (Fire, LaunchCommand, Cancel)):
            if isinstance(command, Fire):
                transition = command.transition

                def call(own: _OwnChange) -> Awaitable[Optional[Firing]]:
                    return Launching.fire(outer.net, transition, own=own)
            elif isinstance(command, Cancel):
                cancel = command

                def call(own: _OwnChange) -> Awaitable[Optional[Firing]]:
                    return _cancelling(outer.net, cancel.transition, cancel.firing, own)
            else:
                launch = command
                _ensure_handed(outer.net, launch.transition, launch.firing, launch.value)

                def call(own: _OwnChange) -> Awaitable[Optional[Firing]]:
                    return Launching.launch(
                        outer.net, launch.transition, firing=launch.firing, value=launch.value, own=own,
                    )
            handle = await self._launching(f"a press of {name!r}", call, out, cancels=isinstance(command, Cancel))
            self._flush(out)
            key, entry = self._firing_entry(handle)
            if handle.reserved:
                result = wire.PressResult(
                    status="pressed", firings=[], reserved=[self._asked_entry(entry)], marking_stamp=self.marking_stamp,
                    **self._run_told(),
                )
            else:
                result = wire.PressResult(
                    status="pressed", firings=[self._ended_entry(key, entry)], marking_stamp=self.marking_stamp,
                    **self._run_told(),
                )
            out.lines.append(Lines.result(request_id, result))
            return
        act = f"a press of {name!r}"
        self._ensure_command(outer, command, act)
        try:
            # A control is the net's own, so what it gives is applied as from inside the net.
            self._apply(outer, by_control(command))
        except Exception as error:
            refused = self._refused_command(command, act, error)
            if refused is None:
                raise
            raise refused from error
        self._flush(out)
        out.lines.append(Lines.result(request_id, wire.PressResult(
            status="pressed", marking_stamp=self.marking_stamp, **self._run_told(),
        )))

    @staticmethod
    def _ensure_command(record: _NetRecord, command: Command, act: str) -> None:
        """The first checks the engine makes of a control's command, answered as the
        requests that name the same things answer them (§6.6): a place the net does not
        have, a port no subnet place of it has included, ``unknown_place``, and a subnet
        place named alone ``invalid_params``, as for an ``inject``; a transition it does
        not have ``unknown_transition``; a parameter it does not declare
        ``invalid_params``, as for ``set_param``. A command of a shape the engine takes
        in no case, tokens that are no list or a token named by what is no id, is the
        control's own error: ``internal``."""
        if isinstance(command, (Extend, SetTokens, Remove, Replace, AddAmount, RemoveAmount, SetAmount)):
            key = command.place
            if key in _QuantitativePlaces.named(record.net):
                return  # the engine judges a command for tokens there, and one for an amount
            if key not in record.place_nodes:
                if isinstance(key, str) and isinstance(record.net.place_named(key), SubnetPlace):
                    raise ProtocolError(
                        ErrorCode.INVALID_PARAMS,
                        f"{act} is refused: {key!r} is a subnet place, which holds no tokens of its own: name one "
                        f"of its ports",
                    )
                where = _place_words(key) if isinstance(key, (str, Port)) else f"place {key!r}"
                raise ProtocolError(ErrorCode.UNKNOWN_PLACE, f"{act} is refused: the net has no {where}")
            if isinstance(command, (AddAmount, RemoveAmount, SetAmount)):
                raise ProtocolError(ErrorCode.INVALID_PARAMS, str(_QuantitativePlaces.of_tokens(key, act)))
            if isinstance(command, (Extend, SetTokens)):
                if not isinstance(command.tokens, list):
                    raise ProtocolError(
                        ErrorCode.INTERNAL, f"{act} is refused: {type(command).__name__}.tokens is a list, not "
                        f"{command.tokens!r}",
                    )
            elif isinstance(command.token, bool) or not isinstance(command.token, int):
                raise ProtocolError(
                    ErrorCode.INTERNAL, f"{act} is refused: a {type(command).__name__} names its token by its id, a "
                    f"whole number, not {command.token!r}",
                )
        elif isinstance(command, (SwitchOn, SwitchOff)):
            if record.net.transition_named(command.transition) is None:
                raise ProtocolError(ErrorCode.UNKNOWN_TRANSITION, str(UnknownTransitionError(command.transition, act)))
        elif isinstance(command, SetParam) and command.param not in record.net.params:
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS, f"{act} is refused: the net declares no parameter {command.param!r}",
            )

    def _refused_command(self, command: Command, act: str, error: Exception) -> Optional[ProtocolError]:
        """What a press answers for a control's command the engine refused, nothing
        changed, by the code the same refusal has elsewhere (§3, §6.6): a place's
        capacity ``place_full`` and its minimum ``below_minimum``; a token a firing reads
        ``tokens_being_read``, one whose net has a firing reserved or in flight
        ``carrier_busy``, and a net a firing holds ``held_by_firing``; a token the
        place does not hold ``unknown_token``; a token not of the place's type
        ``invalid_token``, and a value not of a parameter's kind ``invalid_params``.
        ``None`` for any other error, which is ``internal``."""
        # The library's act names the place, where what holds the place's token or net is told.
        placed = isinstance(error, HeldByFiringError) and isinstance(
            command, (Extend, SetTokens, Remove, Replace, AddAmount, RemoveAmount, SetAmount),
        )
        return self._write_refused(error, f"{act} at {_place_words(command.place)}" if placed else act)

    def _write_refused(self, error: Exception, act: str) -> Optional[ProtocolError]:
        """What a request whose write the library refused answers: the code of the reason
        that leads (``_write_code``) and the library's words, naming ``act``, the request,
        for what was refused; ``None`` for an error that is no refusal of a write. Where
        the write is refused for other reasons too (``PetritypeError.also``), the ``data``
        tells each, its code and its words, which the message says after its own (§3)."""
        code = _write_code(error)
        if code is None:
            return None
        return ProtocolError(code, self._said(error, act), self._other_reasons(error))

    def _other_reasons(self, error: Exception) -> Optional[dict]:
        """The ``data`` that tells the reasons ``error`` refuses for beside its own
        (``PetritypeError.also``), each its code and its words; ``None`` where there is none."""
        others = [
            wire.OtherReason(
                code=ErrorCode.DUE_FIRST if isinstance(each, DueFirstError) else _write_code(each) or ErrorCode.INTERNAL,
                message=self._read_out(NetNames.reason(each, self._wire_name)),
            )
            for each in (error.also if isinstance(error, PetritypeError) else ())
        ]
        return wire.RefusedWrite(also=others).wire() if others else None

    def _nothing(self, request_id: str, reason: str, out: Outgoing) -> None:
        out.lines.append(Lines.result(request_id, wire.PressResult(
            status="nothing", reason=reason, marking_stamp=self.marking_stamp, **self._run_told(),
        )))

    def _switch_on(self, request_id: str, params: dict, out: Outgoing) -> None:
        self._switch(SwitchOn, request_id, params, out)

    def _switch_off(self, request_id: str, params: dict, out: Outgoing) -> None:
        self._switch(SwitchOff, request_id, params, out)

    def _switch(self, command, request_id: str, params: dict, out: Outgoing) -> None:
        transition = _string(params, "transition")
        self._transition(transition)
        self._apply(self._loaded.outer, command(transition=transition))
        self._flush(out)
        self._result(request_id, {"marking_stamp": self.marking_stamp}, out)

    def _set_param(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``set_param``: one of the net's own parameters (``net.params``), through
        ``SetParam``, which must be declared and keeps its kind (``invalid_params``
        otherwise, §6.4, ``NetParams._kept_kind``) and decodes by its declared type
        (``_net_param_value``), and with which each arc that reads a limit from it still has
        one. A request
        that names a ``transition`` is refused ``invalid_params``: a transition's
        constants are fixed when the net is built."""
        if "transition" in params:
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS,
                'set_param takes no "transition": a transition\'s constant is fixed when the net is built; a value '
                "that changes on a running net is a net parameter",
            )
        param = _string(params, "param")
        if "value" not in params:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, 'set_param needs a "value"')
        outer = self._loaded.outer
        if param not in outer.net.params:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, f"the net declares no parameter {param!r}")
        value = self._net_param_value(*outer.net._param_kinds[param], param, params["value"])
        try:
            value = NetParams._kept_kind(outer.net, param, value)
        except TypeError as error:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, str(error)) from error
        try:
            self._apply(outer, SetParam(param=param, value=value))
        except (ParamNotSerializableError, _ParamUnfitForArc) as error:
            refused = self._write_refused(error, error.act or f"setting parameter {param!r}")
            assert refused is not None
            raise refused from error
        self._flush(out)
        self._result(request_id, {"marking_stamp": self.marking_stamp}, out)

    def _advance(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``advance {to?, by?}``: move the loaded net's simulated clock forward, to the
        instant ``to``, by ``by`` seconds, or, given neither, to the next time anything
        is due in its tree (``NetOperations.advance``); answer ``{now}``, its new
        reading, after telling ``clock``. It fires nothing. ``invalid_params`` for both,
        a ``to`` that is no instant (one before 1970 among them) and a ``by`` that is
        no finite number of seconds; then, in the library's order:
        ``clock_not_simulated`` on a real clock; ``invalid_params`` for an instant
        before the reading or a negative ``by``; ``due_first`` on a clock that stands
        still, while something due has not happened or past the next time something
        is due, its message naming what is due, its net and when, its ``data`` each other
        thing it would pass (§6.3); and
        ``invalid_params`` for nothing due when given neither."""
        if "to" in params and "by" in params:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, "advance takes an instant 'to' or a length 'by', not both")
        to = _instant(params["to"], "to") if "to" in params else None
        by: Optional[timedelta] = None
        if "by" in params:
            seconds = params["by"]
            # A negative length is the library's to refuse, after a real clock (``NetOperations.advance``).
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not FiniteNumbers.fits(seconds):
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f"'by' is a number of seconds, 0 or more, not {JsonWords.of(seconds)}")
            try:
                by = timedelta(seconds=seconds)
            except OverflowError as error:
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f"'by' is too long: {seconds!r} seconds") from error
        try:
            reading = NetOperations.advance(self._loaded.outer.net, to=to, by=by)
        except ClockNotSimulatedError as error:
            raise ProtocolError(ErrorCode.CLOCK_NOT_SIMULATED, str(error)) from error
        except DueFirstError as error:
            raise ProtocolError(ErrorCode.DUE_FIRST, self._said(error), self._other_reasons(error)) from error
        except ValueError as error:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, str(error)) from error
        self._tell_clock(reading, out)
        self._result(request_id, {"now": _iso(reading)}, out)

    def _set_clock_rate(self, request_id: str, params: dict, out: Outgoing) -> None:
        """``set_clock_rate {rate}``: set the rate of the loaded net's simulated clock, a
        finite number, 0 or more (``NetOperations.set_clock_rate``); answer ``{now,
        rate}`` after telling ``clock``. ``invalid_params`` for a rate that is no
        number; then, as the library refuses in order, ``clock_not_simulated`` on a
        real clock and ``invalid_params`` for a number that is no rate (§6.3)."""
        rate = params.get("rate")
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            raise ProtocolError(ErrorCode.INVALID_PARAMS, "set_clock_rate needs a 'rate', a number")
        net = self._loaded.outer.net
        try:
            NetOperations.set_clock_rate(net, rate)
        except ClockNotSimulatedError as error:
            raise ProtocolError(ErrorCode.CLOCK_NOT_SIMULATED, str(error)) from error
        except ValueError as error:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, str(error)) from error
        reading = ClockStates.now(net._clock)
        self._tell_clock(reading, out)
        self._result(request_id, {"now": _iso(reading), "rate": _number(rate)}, out)

    def _tell_clock(self, reading: datetime, out: Outgoing) -> None:
        """After the loaded net's clock was moved or its rate set, look at every net
        of the tree once, as a reading does, which asks each transition that reads
        external state again; then tell ``clock`` with ``next_due`` as it stands after
        that look (§7.2), then ``enabled`` for each net whose transitions now stand
        otherwise, the loaded net's first, a net's before those inside it (§6.3)."""
        loaded = self._loaded
        looked = Outgoing()
        self._report_enabled(loaded.outer, looked)
        for inner in sorted(loaded.inner.values(), key=lambda record: len(self._path_of(record))):
            self._report_enabled(inner, looked)
        out.lines.append(wire.ClockChanged(
            now=_iso(reading), rate=_number(loaded.outer.net._clock.rate), next_due=self._next_due(),
            marking_stamp=self.marking_stamp, **self._run_told(),
        ).line())
        out.lines.extend(looked.lines)

    def _net_param_value(self, kind: type, nothing: bool, param: str, value: Any) -> Any:
        """A net parameter decodes by its declared type (§6.4):
        the annotation of the factory parameter of the same name, validated
        strictly (``NetEntries.decode``), so ``destination: str | None = None``
        takes a string or ``null`` in either order and refuses a number. A
        parameter the factory does not annotate decodes by its kind, ``kind`` and
        whether ``None`` serves, the type of the value it was built with: one of the
        four scalars is validated strictly against it, and anything else as a load
        decodes it (``JsonForm._as_param``). A length is a number of seconds and an
        instant an instant's text as the wire writes it, by the annotation or by
        ``kind`` (``WireTimes``)."""
        spec = next((spec for spec in self._loaded.entry.params if spec.name == param), None)
        if spec is not None and NetEntries.adapter(spec) is not None:
            return NetEntries.decode(spec, value)
        if issubclass(kind, timedelta):
            return WireTimes.length(value, repr(param))
        if issubclass(kind, datetime):
            return WireTimes.instant(value, repr(param))
        if kind in JSON_SCALARS:
            try:
                return StrictJson.validate(TypeAdapter(kind), value)
            except ValueError as error:
                raise ProtocolError(
                    ErrorCode.INVALID_PARAMS,
                    f"{param!r} must be {kind.__name__}: {StrictJson.message(error)}",
                ) from error
        return JsonForm._as_param(kind, nothing, value)

    def _transition(self, name: str) -> Transition:
        for transition in self._loaded.outer.net.transitions:
            if transition.name == name:
                return transition
        raise ProtocolError(ErrorCode.UNKNOWN_TRANSITION, f"no transition named {name!r}")

    def _apply(self, record: _NetRecord, command) -> None:
        """Through the engine's command path: the net's inbox, drained at once. A switch may
        let go of a try that came due while it was off, and a parameter its wait names make
        one due in the past (``_Loaded.let_go``). An error met once the command was applied,
        an observer's, is no refusal of it, whatever its type: ``internal``."""
        self._loaded.let_go = True
        record.ctx.inbox.put_nowait(command)
        before = record.net._gen
        try:
            Runner.drain_inbox(record.ctx)
        except Exception as error:
            if record.net._gen == before:
                raise
            raise ProtocolError(ErrorCode.INTERNAL, self._words(error)) from error

    # --- events ---

    def _flush(self, out: Outgoing) -> list:
        """Drain the outer net's events (inner nets' included, wrapped as
        ``Nested``) and write one notification per event, each state
        notification raising its net's ``marking_stamp`` by one, keeping the
        firings in flight as their lines tell them (``_note``), what each line tells as
        it stood at its event (``_observe``), each followed by the
        ``held`` lines its moment has (``_observe``, ``_tell_held``); then ``enabled``
        for each net whose transitions' entries or, for the loaded net, the threads in
        use moved (``_report_enabled``, ``_reached``), but a net gone with its token
        (``_lives``), and the baselines of the nets that came into the tree
        (``_know_moved``). A change of a port place raises the stamp
        of the net across the port too (``_cross``); a net's ``enabled`` comes before
        those of the nets inside it (§12.4, §12.7). With no event, the loaded net's
        ``enabled`` is told where the system began or ended a refusal of a thread,
        which a launch that launched nothing can begin (``_refusal_moved``). Returns the
        events."""
        loaded = self._loaded
        outer = loaded.outer
        # A command refused changed nothing, and has no line: a request's is its answer (``_apply``).
        events = [
            event for event in outer.net.drain_events()
            if not isinstance(event.event if isinstance(event, core_events.Nested) else event, core_events.CommandRefused)
        ]
        notes, loaded.held_notes = loaded.held_notes, {}
        at_events, loaded.at_events = loaded.at_events, {}
        touched: list[_NetRecord] = []

        def touch(record: _NetRecord) -> None:
            if record is not outer and record not in touched:
                touched.append(record)

        for event in events:
            if isinstance(event, core_events.Nested):
                said = event.event
                inner = self._net_by_id(event.nested_id)
                path = Paths.of_steps(event.path)
                if inner is not None:
                    inner.last_path = path
                at = _at_event(at_events, said)
                notification = self._notification(inner, said, at)
                if inner is not None:
                    if notification.moves_stamp:
                        inner.marking_stamp += 1
                        for across in self._cross(inner, notification, self._changes(event.nested_id, said)):
                            touch(across)
                    notification.marking_stamp = inner.marking_stamp
                    touch(inner)
                self._note(inner, event.nested_id, path, said, notification, at)
                # The wrapper carries the loaded net's stamp, moved when the event
                # changed one of its port places.
                out.lines.append(wire.NestedEvent(
                    path=list(path), nested_id=str(event.nested_id), event=notification.line(),
                    marking_stamp=outer.marking_stamp, **self._run_told(),
                ).line())
            else:
                said = event
                at = _at_event(at_events, event)
                notification = self._notification(outer, event, at)
                if notification.moves_stamp:
                    outer.marking_stamp += 1
                    notification.marking_stamp = outer.marking_stamp
                    for across in self._cross(outer, notification, self._changes(None, event)):
                        touch(across)
                self._note(outer, None, (), event, notification, at)
                out.lines.append(notification.line())
            moment = notes.pop(id(said), None)
            if moment is not None and moment[0] is said:
                for held in moment[1]:
                    touch(self._tell_held(held, out))
        if events:
            # Nothing is told of a net gone with its token (§12.6): a firing that consumed
            # it may have cancelled what was reserved there earlier in the batch.
            lives = self._lives()
            touched = [record for record in touched if lives(record.net)]
            # Shallower nets first, so a net's lines precede those of the nets inside it.
            placed = sorted(((record, self._path_of(record)) for record in touched), key=lambda entry: len(entry[1]))
            for record in (outer, *(record for record, _path in placed)):
                if record.filter is not None:
                    self._sync_visible(record, out)
            reached = self._reached(placed)
            self._report_enabled(outer, out)
            for inner in reached:
                self._report_enabled(inner, out)
            # The nets inside the tokens that arrived are known from here (§12.3).
            self._know_moved(lives)
        elif self._refusal_moved():
            self._report_enabled(outer, out)
        return events

    def _refusal_moved(self) -> bool:
        """Whether the system began or ended a refusal of a thread in the loaded net's
        tree since ``enabled`` last told ``threads`` (§5, §7.2). It begins at a launch
        the system refuses a thread while a call counts, which may be all a call does:
        a step or an unnamed fire that launches nothing, a fire or a launch by name
        refused ``waiting_for_thread``, and a try due that waits."""
        return self._thread_limit_now().refused != self._loaded.last_refused

    def _tell_held(self, note: _HeldNote, out: Outgoing) -> _NetRecord:
        """The ``held`` line of ``note`` on the stream of the net it names, wrapped in
        ``nested`` at the path the net had at its moment, raising that net's stamp by
        one (§7.1, §12.3). Returns the net's record."""
        loaded = self._loaded
        record = self._net_for(note.net, note.path)
        record.marking_stamp += 1
        line = wire.Held(
            held_by=note.held_by, places=note.places, marking_stamp=record.marking_stamp, **self._run_told(),
        ).line()
        out.lines.append(wire.NestedEvent(
            path=list(note.path), nested_id=str(record.nested_id), event=line,
            marking_stamp=loaded.outer.marking_stamp, **self._run_told(),
        ).line())
        return record

    def _reached(self, touched: list[tuple[_NetRecord, tuple[wire.PathStep, ...]]]) -> list[_NetRecord]:
        """The inner nets whose ``enabled`` a batch may change, found by what changed
        them (§7.2): each net it touched, with its events, a port's change across or a
        ``held`` line, given with its path, shallower first; and each net around one of
        those, whose transitions may read what is inside. A change of the threads in
        use alone reaches no net inside: the loaded net's ``threads`` tells it, and a
        net's ``waiting_for_thread`` is right as of its last ``enabled`` (§4). Shallower
        nets first, so a net's ``enabled`` precedes those of the nets inside it; among
        nets of one depth, the touched ones first."""
        found: dict[int, tuple[_NetRecord, int]] = {}
        for record, path in touched:
            found.setdefault(id(record), (record, len(path)))
        for _record, path in touched:
            for depth, around in enumerate(self._around(path), start=1):
                found.setdefault(id(around), (around, depth))
        found.pop(id(self._loaded.outer), None)
        return [record for record, _depth in sorted(found.values(), key=lambda entry: entry[1])]

    def _around(self, steps: tuple[wire.PathStep, ...]) -> list[_NetRecord]:
        """The inner nets around the net at ``steps``, from the one inside the loaded
        net down to the one that net is in; as far as the path resolves."""
        found: list[_NetRecord] = []
        net = self._loaded.outer.net
        for index, step in enumerate(steps[:-1]):
            try:
                net = _descend(net, step)
            except LookupError:
                break
            found.append(self._net_for(net, steps[:index + 1]))
        return found

    def _changes(self, net_id: Optional[int], event) -> tuple[PlaceKey, ...]:
        """The places of its own net that a state notification of ``event`` changes,
        keyed as the net names them, for the ports among them (``_cross``): the tokens
        it moved (``_changed_by``), the room it reserved or freed (``_room_changed``)
        and the tokens whose holders it changed (``_holders_changed``)."""
        return (*_changed_by(event), *self._room_changed(net_id, event), *self._holders_changed(net_id, event))

    def _holders_changed(self, net_id: Optional[int], event) -> tuple[PlaceKey, ...]:
        """The places of its own net where a firing changes who holds a token it does
        not move (§12.7): where it reads, at its ``reserved`` or ``launched``, at the
        launch of its reservation, and at its ``landed`` or ``failed``, unless its
        function runs on, abandoned; and, at that function's ``function_returned``,
        every place where it read or took a token, which it kept until then."""
        loaded = self._loaded
        if isinstance(event, (core_events.Reserved, core_events.Launched)) and event.tokens is not None:
            return tuple(token.place for token in event.tokens if token.does == "read")
        if isinstance(event, core_events.Launched):
            reserved = loaded.reserved.get((net_id, event.firing))
            return reserved.read if reserved is not None else ()
        if isinstance(event, (core_events.Landed, core_events.Failed)):
            if isinstance(event, core_events.Failed) and event.abandoned:
                return ()
            key = (net_id, event.firing)
            flying = loaded.flying.get(key) or loaded.reserved.get(key)
            return flying.read if flying is not None else ()
        if isinstance(event, core_events.FunctionReturned):
            kept = loaded.keeping.get((net_id, event.firing))
            return (*kept.read, *(token.place for token in kept.consumed)) if kept is not None else ()
        return ()

    # --- the nets a firing holds (§12.3) ---

    def _observe(self, event, path: tuple, net: Net) -> None:
        """The library's call at each event of the loaded net's tree, as it happens
        (``NetOperations.observe``): at each moment of a firing that holds nets through
        the tokens it took or read, the ``held`` line of each net such a token carries
        directly, as that net stands then (``_HeldNote``), for ``_flush`` to write after
        the moment's own line. A firing's ``reserved``, or its ``launched`` with tokens,
        holds them (``_holdings``); the launch of its reservation drops ``reserved``
        from its holders; its ``landed`` or ``failed`` lets them go, with the room it
        held, unless its function runs on, abandoned, when only the room comes back and
        the function's ``function_returned`` lets them go. If the firing was between tries, a line is told
        for every net, since the firing is between tries no more. The ``function_returned`` of a firing that
        is between tries tells nothing: the firing itself holds the nets still. Nothing is told of a net gone
        with its token. A subnet that the firing read whole is told so from the moment its function is
        abandoned until that returns (``WholeSubnets.kept``). And at each event, what its line tells as it stands then
        (``_note_at_event``)."""
        self._note_at_event(event, net)
        if not isinstance(event, _MOMENTS):
            return
        loaded = self._loaded
        key = (net.net_id, event.firing)
        if isinstance(event, (core_events.Reserved, core_events.Launched)) and event.tokens is not None:
            holdings = self._holdings(net, event)
            if not holdings:
                return
            loaded.holding[key] = holdings
            notes = [self._held_note(holding.net, _held_at(holding, path), holding.room) for holding in holdings]
        else:
            holdings, waiting = loaded.holding.get(key, []), loaded.holding_between_tries
            if isinstance(event, (core_events.Launched, core_events.TryFailed, core_events.TryLaunched)):
                # Who holds the net changes, how is told apart (§12.3); the room it holds does not.
                notes = [self._held_note(holding.net, _held_at(holding, path), ()) for holding in holdings]
                if holdings and isinstance(event, core_events.TryFailed):
                    waiting.add(key)
                else:
                    waiting.discard(key)
            elif isinstance(event, core_events.Failed) and event.abandoned:
                notes = [
                    self._held_note(holding.net, _held_at(holding, path), holding.room) for holding in holdings
                    if holding.room or key in waiting
                ]
                waiting.discard(key)
            elif isinstance(event, core_events.FunctionReturned) and key in waiting:
                notes = []
            else:
                waiting.discard(key)
                loaded.holding.pop(key, None)
                returned = isinstance(event, core_events.FunctionReturned)
                notes = []
                for holding in holdings:
                    where = self._let_go_at(net, path, event, holding)
                    if where is not None:
                        notes.append(self._held_note(holding.net, where, () if returned else holding.room))
            notes += self._kept_notes(event, path, net)
        if notes:
            loaded.held_notes[id(event)] = (event, notes)

    def _kept_notes(self, event, path: tuple, net: Net) -> list[_HeldNote]:
        """The ``held`` line of each subnet of ``net`` that the firing of ``event`` read whole, where its function
        has now been abandoned, or, abandoned before, has returned."""
        kept, key = self._loaded.kept_subnets, (net.net_id, event.firing)
        if isinstance(event, (core_events.TryFailed, core_events.Failed)) and event.abandoned:
            places = tuple([place for place, names in KeptAnswers.index(net).read_whole.items() if event.transition in names])
            if places:
                kept[key] = places
        else:
            places = kept.pop(key, ()) if isinstance(event, core_events.FunctionReturned) else ()
        return [
            self._held_note(subnet, (*Paths.of_steps(path), Paths.subnet_step(place)), ())
            for place in places if (subnet := net.subnet(place)) is not None
        ]

    def _note_at_event(self, event, net: Net) -> None:
        """What the line of ``event``, an event of ``net``, tells, read as ``net`` stands
        at it (``_AtEvent``), for ``_flush`` to tell it by: each token a ``Landed``,
        ``Added`` or ``Mutated`` names, and the tokens a ``Reserved`` or ``Launched`` took
        or read where it names a place of a net one of them carries; and that a firing which
        ended had no transition function. Nothing for any other event."""
        at: Optional[_AtEvent] = None
        if isinstance(event, (core_events.Landed, core_events.Failed)) and self._runs_nothing(net, event.transition):
            at = _AtEvent(no_function=True)  # it produced no token
        elif isinstance(event, (core_events.Landed, core_events.Added, core_events.Mutated)):
            if isinstance(event, core_events.Landed):
                pairs = [(token.place, token.id) for token in event.produced]
            else:
                pairs = [(event.place, event.token_id)]
            placed: dict[tuple[PlaceKey, int], _AsPlaced] = {}
            kept: dict[tuple[PlaceKey, int], bool] = {}
            for key, token_id in pairs:
                node = net.place_named(key)
                if not isinstance(node, Place):
                    continue
                token = _resting(node, token_id)
                if token is _MISSING:
                    continue
                keys = Keys.kept_for(node, token)
                placed[(key, token_id)] = _AsPlaced(
                    Labels.of(token), Fills.of(token), Tokens.keys(net, node, token, keys),
                )
                verdict = self._judged(net, key, token, keys)
                if verdict is not None:
                    kept[(key, token_id)] = verdict
            at = _AtEvent(placed=placed, kept=kept) if placed else None
        elif isinstance(event, (core_events.Reserved, core_events.Launched)) and any(
            isinstance(place, CarriedPlace)
            for place in (*(place for place, _room in event.room_reserved), *(left.place for left in event.left_behind))
        ):
            at = _AtEvent(values=_firing_values(net, event.firing))
        if at is not None:
            self._loaded.at_events[id(event)] = (event, at)

    @staticmethod
    def _runs_nothing(net: Net, transition: str) -> bool:
        """Whether the transition of ``net`` with this name has no transition function."""
        declared = net.transition_named(transition)
        return declared is not None and declared.function is None

    def _judged(self, net: Net, key: PlaceKey, token: Any, kept: Optional[dict]) -> Optional[bool]:
        """Whether the connection's filter keeps ``token``, resting in the place ``key``
        of ``net`` with its keys ``kept``, as ``_keeps`` judges it: a port by its
        subnet's filter (§12.7, §13.4). ``None`` where no filter covers the place, or
        where the judgement raises, which is then made as the line is written. Asked at
        the token's event (``_note_at_event``), it makes no record of a net."""
        loaded = self._loaded
        if isinstance(key, Port):
            subnet = net.subnet(key.place)
            owner = loaded.inner.get(subnet.net_id) if subnet is not None else None
            own = key.port
        else:
            owner = loaded.outer if net is loaded.outer.net else loaded.inner.get(net.net_id)
            own = key
        if owner is None or owner.filter is None:
            return None
        try:
            return owner.filter.keeps(owner.place_nodes[own], token, owner.net.params, kept=kept, piece=owner.net._piece)
        except Exception:
            return None

    def _holdings(self, net: Net, event) -> list[_Holding]:
        """The nets that the tokens a firing of ``net`` took or read, as its ``Reserved``
        or ``Launched`` lists them, carry directly, in the order of its tokens and of
        the nets in a token (``_Holding``), each with the places where the firing reserved
        room in it."""
        carrying = [token for token in event.tokens if net.place(token.place).nested]
        # The firing's own flight, at its moment: one look, not a list of every firing.
        by_token = _firing_values(net, event.firing) if carrying else {}
        if not by_token:
            return []
        rooms = [_carried_key(place) + (place.place,) for place, _room in event.room_reserved
                 if isinstance(place, CarriedPlace)]
        holdings: list[_Holding] = []
        for token in carrying:
            value = by_token.get((token.place, token.id), _MISSING)
            if value is _MISSING or not NestedNets.holds_nets(value):
                continue
            for name, carried in NestedNets.of(value).items():
                room = tuple(dict.fromkeys(
                    place for (key, token_id, holder, place) in rooms if (key, token_id, holder) == (token.place, token.id, name)
                ))
                holdings.append(_Holding(carried, token.place, token.id, name, token.does == "take", room))
        return holdings

    def _let_go_at(self, net: Net, path: tuple, event, holding: _Holding) -> Optional[tuple[wire.PathStep, ...]]:
        """Where the net ``holding`` names is once ``event``, the end of the firing of
        ``net`` that held it, is applied: a token read, or taken and put back, or kept by
        an abandoned function, stands where it stood; one taken and passed on stands
        where the firing put it, or wherever the net now is; ``None`` for a net gone
        with its token."""
        if not holding.took or not isinstance(event, core_events.Landed):
            return _held_at(holding, path)
        for produced in event.produced:
            for name, carried in _carried_by(net, produced.place, produced.id):
                if carried is holding.net:
                    return (*Paths.of_steps(path), *_token_steps(produced.place, produced.id, name))
        found = NestedNets.find(self._loaded.outer.net, holding.net.net_id)
        return Paths.of_steps(found[0]) if found is not None else None

    def _held_note(self, net: Net, path: tuple[wire.PathStep, ...], room: tuple[str, ...]) -> _HeldNote:
        """The ``held`` line of ``net`` as it stands now (§7.1): who holds it
        (``_direct_holders``), ``[]`` for none, and the ``coming`` of each place of
        ``room``."""
        return _HeldNote(
            net, path, _holders(_direct_holders(net), self._loaded.outer.net) or [],
            [wire.HeldPlace(place=place, coming=PlaceLimits.holding(net, place).coming) for place in room] or None,
        )

    def _room_changed(self, net_id: Optional[int], event) -> tuple[PlaceKey, ...]:
        """The places of its own net where a firing's ``reserved`` or ``launched``
        reserves room, or where its ``landed`` or ``failed`` frees the room it held
        (``_Flying.room``): room at a port is a change of the port place in both nets
        (§12.7). A place of a net a token carries is that net's, not a change here."""
        if isinstance(event, (core_events.Reserved, core_events.Launched)):
            return tuple(place for place, _room in event.room_reserved if not isinstance(place, CarriedPlace))
        if isinstance(event, (core_events.Landed, core_events.Failed)):
            key = (net_id, event.firing)
            flying = self._loaded.flying.get(key) or self._loaded.reserved.get(key)
            return flying.room if flying is not None else ()
        return ()

    def _note(
        self, record: Optional[_NetRecord], net_id: Optional[int], path: tuple[wire.PathStep, ...], event,
        notification: wire.Notification, at: Optional[_AtEvent],
    ) -> None:
        """Keep a firing as its lines tell it: from its ``launched``, what it took and
        read, the time and its net (``_Flying``); at its ``landed`` or ``failed``, its
        log entry, its time 0 where ``at`` says that no transition function ran, progress
        and its end for the answers that wait for it (``_Loaded.ends``), and, for a firing
        whose function runs on, what it took and read until that function's
        ``function_returned`` (``_Loaded.keeping``)."""
        loaded = self._loaded
        clock = (record.net if record is not None else loaded.outer.net)._clock
        if isinstance(event, core_events.Reserved):
            loaded.reserved[(net_id, event.firing)] = _Flying(
                net_id, event.firing, event.transition, event.reserved_at, clock.source.elapsed(),
                consumed=_taken(event.tokens),
                net=record.net if record is not None else None,
                due_at=event.due_at,
                times=event.times,
                room=self._room_changed(net_id, event),
                read=_read(event.tokens),
            )
            return
        if isinstance(event, core_events.Launched):
            reserved = loaded.reserved.pop((net_id, event.firing), None)
            flying = _Flying(
                net_id, event.firing, event.transition, event.launched_at, clock.source.elapsed(),
                consumed=(
                    _taken(event.tokens) if event.tokens is not None
                    else reserved.consumed if reserved is not None else []
                ),
                net=record.net if record is not None else None,
                due_at=event.due_at, deadline_at=event.deadline_at,
                times=event.times if event.tokens is not None else reserved.times if reserved is not None else None,
                room=(
                    self._room_changed(net_id, event) if event.tokens is not None
                    else reserved.room if reserved is not None else ()
                ),
                read=_read(event.tokens) if event.tokens is not None else reserved.read if reserved is not None else (),
            )
            loaded.flying[(net_id, event.firing)] = flying
            return
        if isinstance(event, core_events.FunctionReturned):
            loaded.keeping.pop((net_id, event.firing), None)
            return
        if isinstance(event, core_events.TryFailed):
            key = (net_id, event.firing)
            flying = loaded.flying.pop(key, None)
            if flying is not None:
                loaded.between[key] = flying
            if ClockStates.stands_still(clock) and key not in loaded.ends:
                loaded.ends[key] = {}  # an answer that waits for it is written with it between tries (§6.3)
            return
        if isinstance(event, core_events.TryLaunched):
            key = (net_id, event.firing)
            loaded.idle = False  # a try launched ends an idle spell, as a firing a turn launches does
            flying = loaded.between.pop(key, None)
            if flying is not None:
                loaded.flying[key] = flying
            if loaded.ends.get(key) == {}:
                del loaded.ends[key]
            return
        if not isinstance(event, (core_events.Landed, core_events.Failed)):
            return
        key = (net_id, event.firing)
        flying = loaded.flying.pop(key, None)
        if flying is None:
            flying = loaded.between.pop(key, None)  # it failed between tries
        if flying is None:
            flying = loaded.reserved.pop(key, None)  # a reservation ended without a launch
        if flying is not None and isinstance(event, core_events.Failed) and event.abandoned:
            loaded.keeping[key] = flying  # what it holds changes again at its function's return
        landed = isinstance(event, core_events.Landed)
        started = flying.launched_at if flying is not None else ClockStates.now(clock)
        nothing_ran = at is not None and at.no_function
        took = 0.0 if flying is None or nothing_ran else max(0.0, (clock.source.elapsed() - flying.elapsed) * 1000.0)
        if landed:
            assert isinstance(notification, wire.Landed)
            loaded.ends[key] = {
                "status": "landed", "produced": notification.produced, "amounts": notification.amounts,
                "note": notification.note,
            }
            if record is not None:
                # Progress is per net (§5.4): the net that fired counts it, and no net
                # around it does (the engine's ``FiringCounts`` and ``last_landed`` of that net).
                record.last_progress_at = ClockStates.now(clock)
        else:
            assert isinstance(notification, wire.Failed)
            loaded.ends[key] = {"status": "failed", "kind": notification.kind, "error": notification.error}
        inner = net_id is not None
        loaded.log_seq += 1
        loaded.log.append(_Entry(wire.LogEntry(
            seq=loaded.log_seq,
            firing=event.firing,
            transition=event.transition,
            started_at=_iso(started),
            due_at=_maybe_iso(flying.due_at) if flying is not None else None,
            deadline_at=_maybe_iso(flying.deadline_at) if flying is not None else None,
            times=flying.times if flying is not None else None,
            duration_ms=notification.duration_ms if isinstance(notification, wire.Landed) else took,
            outcome="landed" if landed else "failed",
            consumed=_log_tokens(flying.consumed if flying is not None else []),
            produced=_log_tokens(event.produced) if isinstance(event, core_events.Landed) else [],
            amounts=Amounts.moved(event.amounts),
            note=event.note if isinstance(event, core_events.Landed) else None,
            error=notification.error if isinstance(notification, wire.Failed) else None,
            path=list(path) if inner else None,
            nested_id=str(net_id) if inner else None,
        ), self._id_chain(path) if inner else ()))

    def _cross(self, record: _NetRecord, notification: wire.Notification, changed) -> list[_NetRecord]:
        """A state notification of ``record`` that changed the places ``changed``
        (keyed as ``record`` names them), whose own stamp the caller has raised: a
        port place is in the markings of two nets, so for each port it changed the
        stamp of the net across the port rises by one too, and the notification
        carries it (§12.7). A port of one of ``record``'s subnet places, named by its
        pair, moves that subnet, given as ``subnet_marking_stamps``; a port place
        of ``record``'s own, when ``record`` is a subnet, moves the net around it, given
        as ``outer_marking_stamp``. Each net moves once per notification, however
        many of its tokens changed. Returns the nets moved, the net around first."""
        across: list[_NetRecord] = []
        stamps: dict[str, int] = {}
        outer_stamp: Optional[int] = None
        for key in changed:
            if isinstance(key, Port):
                if key.place not in stamps:
                    subnet = self._subnet_of(record, key.place)
                    subnet.marking_stamp += 1
                    stamps[key.place] = subnet.marking_stamp
                    across.append(subnet)
            elif outer_stamp is None and record.parent is not None:
                node = record.net.place_named(key)
                if isinstance(node, (Place, QuantitativePlace)) and node.port:
                    record.parent.marking_stamp += 1
                    outer_stamp = record.parent.marking_stamp
                    across.insert(0, record.parent)
        if stamps:
            notification.subnet_marking_stamps = stamps
        if outer_stamp is not None:
            notification.outer_marking_stamp = outer_stamp
        return across

    def _report_enabled(self, record: _NetRecord, out: Outgoing) -> None:
        """``enabled`` for ``record`` when a transition's entry, its enabling degree,
        its waiting for a free token, whether it is firable, whether it waits for a
        thread, what outranks it, why a place's limit holds it back, what work inside a
        token it waits for, which function that failed in a net inside made its filter refuse a
        token, which token its filter refused for want of completion criteria, whether its guard
        or a filter failed, whether its binding function failed, whether its priority
        function failed, since when it has been enabled, when it is due or whether its
        timing failed, changed since
        the last one told, or the baseline (§7.2): those
        transitions alone, in declaration order; and, for the loaded net, the
        ``threads`` when the threads in use, or whether the system refuses a thread,
        changed since the last one told, then ``transitions`` perhaps ``{}``."""
        now = self._enablings(record)
        waiting = self._waiting_for_thread(record, now)
        held_back = self._held_back(record, now)
        inside = self._work_inside(record, now)
        failures = self._failures_inside(record, now)
        changed = {
            name: wire.EnablingEntry(
                enabling_degree=status.enabling.enabling_degree,
                waiting_for_free_token=status.enabling.waiting_for_free_token,
                firable=status.firable,
                waiting_for_thread=name in waiting,
                outranked_by=_outranked_by(status),
                held_back=held_back.get(name),
                waiting_for_work_inside=inside.get(name),
                failure_inside=failures.get(name),
                no_completion_criteria=_lacking(status),
                enabling_failed=True if status.enabling_failed else None,
                binding_failed=True if status.binding_failed else None,
                priority_failed=True if status.priority_failed else None,
                enabled_since=_maybe_iso(status.enabled_since),
                due=_maybe_iso(status.due),
                timing_failed=True if status.timing_failed else None,
            )
            for name, status in now.items()
            if (_told(status, name in waiting), held_back.get(name), inside.get(name), failures.get(name))
            != (
                _told(record.last_enabled.get(name, TransitionStatus()), name in record.last_waiting),
                record.last_held_back.get(name), record.last_inside.get(name), record.last_failures.get(name),
            )
        }
        record.last_enabled, record.last_waiting, record.last_held_back = now, waiting, held_back
        record.last_inside, record.last_failures = inside, failures
        threads: Optional[wire.ThreadLimit] = None
        if record.is_outer:
            loaded = self._loaded
            found = self._threads_told()
            if (found.in_use, found.refused is True) != (loaded.last_in_use, loaded.last_refused):
                loaded.last_in_use, loaded.last_refused = found.in_use, found.refused is True
                threads = found
        if changed or threads is not None:
            self._emit(record, wire.Enabled(
                transitions=changed, threads=threads,
                marking_stamp=record.marking_stamp, **self._run_told(),
            ), out)

    def _emit(self, record: _NetRecord, notification: wire.Notification, out: Outgoing, changed=()) -> None:
        """Write a notification of ``record``, raising its stamp if the
        notification moves one, and the stamps across the ports among the
        places ``changed`` (``_cross``), wrapped in ``nested`` for an inner net."""
        if notification.moves_stamp:
            record.marking_stamp += 1
            notification.marking_stamp = record.marking_stamp
            self._cross(record, notification, changed)
        out.lines.append(self._wrap(record, notification.line()))

    def _wrap(self, record: _NetRecord, line: dict) -> dict:
        """An inner net's line inside a ``nested`` wrapper; an outer net's as is."""
        if record.is_outer:
            return line
        loaded = self._loaded
        return wire.NestedEvent(
            path=list(self._path_of(record)), nested_id=str(record.nested_id), event=line,
            marking_stamp=loaded.outer.marking_stamp, **self._run_told(),
        ).line()

    def _notification(
        self, record: Optional[_NetRecord], event, at: Optional[_AtEvent] = None,
    ) -> wire.Notification:
        """One event as its notification, stamped with the net's current stamp
        (the caller raises it for a state notification). ``record`` is ``None`` for
        an inner net that no longer exists, whose tokens cannot be read now. What
        ``at`` read at the event is told as it read it (``_note_at_event``), and
        anything else as it stands now. A
        place the event names by a ``Port`` pair is told with ``port`` beside
        ``place``, and a port's token is projected by its subnet's filter and
        counted in its subnet's visible set (§12.7)."""
        placed = at.placed if at is not None else {}
        judged = at.kept if at is not None else {}
        stamp = {
            "marking_stamp": record.marking_stamp if record is not None else 0, **self._run_told(),
        }

        def owner(key: PlaceKey) -> _NetRecord:
            return self._owner_of(record, key)[0]

        if isinstance(event, (core_events.Launched, core_events.Reserved)) and event.tokens is not None:
            # The tokens the connection was shown (§13.4), a port's by its subnet's
            # filter: a taken token is in no place now, so the projection is what
            # the connection was told of it.
            shown = [
                token for token in event.tokens
                if record is None or owner(token.place).filter is None or token.id in owner(token.place).visible
            ]
            if record is not None:
                record.launched_shown[event.firing] = {
                    (token.place, token.id) for token in shown if token.does == "take"
                }
                for token in event.tokens:
                    if token.does == "take":
                        owner(token.place).visible.discard(token.id)
            tokens = [
                wire.LaunchedToken(arc=token.arc, **_where(token.place), id=str(token.id), does=token.does)
                for token in shown
            ]
            room = left = None
            if record is not None and (event.room_reserved or event.left_behind):
                values = at.values if at is not None else self._values_of(record, event.firing)
                room = self._room_reserved(record, event.room_reserved, values)
                left = self._left_behind(record, event.left_behind, values)
            if isinstance(event, core_events.Reserved):
                return wire.Reserved(
                    firing=event.firing, transition=event.transition, reserved_at=_iso(event.reserved_at),
                    due_at=_maybe_iso(event.due_at), times=event.times, tokens=tokens, room_reserved=room,
                    left_behind=left, amounts=Amounts.now(event.amounts), **stamp,
                )
            return wire.Launched(
                firing=event.firing, transition=event.transition, launched_at=_iso(event.launched_at),
                due_at=_maybe_iso(event.due_at), deadline_at=_maybe_iso(event.deadline_at), times=event.times,
                tokens=tokens, room_reserved=room, left_behind=left, amounts=Amounts.now(event.amounts),
                launch_value=LaunchValues.to_wire(event.launch_value), **stamp,
            )
        if isinstance(event, core_events.Launched):
            # A firing that was reserved: its ``reserved`` told its tokens and its times.
            return wire.Launched(
                firing=event.firing, transition=event.transition, launched_at=_iso(event.launched_at),
                due_at=_maybe_iso(event.due_at), deadline_at=_maybe_iso(event.deadline_at),
                launch_value=LaunchValues.to_wire(event.launch_value), **stamp,
            )
        if isinstance(event, core_events.Landed):
            produced = list(event.produced)
            if record is not None:
                record.launched_shown.pop(event.firing, None)
                kept = set(self._shown(record, [(token.place, token.id) for token in produced], judged))
                produced = [token for token in produced if (token.place, token.id) in kept]
                for token in produced:
                    if owner(token.place).filter is not None:
                        owner(token.place).visible.add(token.id)
            return wire.Landed(
                firing=event.firing, transition=event.transition,
                produced=[self._produced(record, token, placed.get((token.place, token.id))) for token in produced],
                amounts=Amounts.now(event.amounts),
                duration_ms=0.0 if at is not None and at.no_function else event.duration_ms,
                note=event.note,
                **stamp,
            )
        if isinstance(event, core_events.Failed):
            put_back = list(event.put_back)
            if record is not None:
                # Projected as its ``launched`` was: the tokens it showed (§13.4).
                shown_taken = record.launched_shown.pop(event.firing, set())
                put_back = [token for token in put_back
                            if owner(token.place).filter is None or (token.place, token.id) in shown_taken]
                # Back where they were, ids and all: shown again, and no ``added`` for them.
                for token in put_back:
                    if owner(token.place).filter is not None:
                        owner(token.place).visible.add(token.id)
            return wire.Failed(
                firing=event.firing, transition=event.transition, kind=event.kind,
                error=self._failure(event, event.error),
                put_back=[wire.PutBackToken(arc=token.arc, **_where(token.place), id=str(token.id)) for token in put_back],
                amounts=Amounts.now(event.amounts),
                abandoned=True if event.abandoned else None,
                **stamp,
            )
        if isinstance(event, core_events.Added):
            token = self._live(record, event.place, event.token_id)
            if record is not None and owner(event.place).filter is not None:
                if not self._kept_now(record, event.place, event.token_id, token, judged):
                    return wire.Hidden(kind="added", **_where(event.place), **stamp)
                owner(event.place).visible.add(event.token_id)
            return self._added(
                record, event.place, event.token_id, token, stamp, event.firing,
                placed.get((event.place, event.token_id)),
            )
        if isinstance(event, core_events.Mutated):
            token = self._live(record, event.place, event.token_id)
            as_placed = placed.get((event.place, event.token_id))
            if record is not None and owner(event.place).filter is not None:
                # A token that comes into view is told added, one that leaves it
                # removed, one out of view before and after hidden (§13.4).
                seen = event.token_id in owner(event.place).visible
                if not self._kept_now(record, event.place, event.token_id, token, judged):
                    owner(event.place).visible.discard(event.token_id)
                    if seen:
                        return wire.Removed(**_where(event.place), id=str(event.token_id), **stamp)
                    return wire.Hidden(kind="mutated", **_where(event.place), **stamp)
                owner(event.place).visible.add(event.token_id)
                if not seen:
                    return self._added(record, event.place, event.token_id, token, stamp, as_placed=as_placed)
            if as_placed is not None:
                label, keys = as_placed.label, as_placed.keys
            else:
                entry = Tokens.entry(event.token_id, token, "") if token is not _MISSING else None
                label, keys = entry.label if entry else None, self._keys(record, event.place, token)
            return wire.Mutated(
                **_where(event.place), id=str(event.token_id), label=label, keys=keys, firing=event.firing, **stamp,
            )
        if isinstance(event, core_events.Removed):
            if record is not None and owner(event.place).filter is not None:
                if event.token_id not in owner(event.place).visible:
                    return wire.Hidden(kind="removed", **_where(event.place), **stamp)
                owner(event.place).visible.discard(event.token_id)
            return wire.Removed(**_where(event.place), id=str(event.token_id), firing=event.firing, **stamp)
        if isinstance(event, (core_events.AmountAdded, core_events.AmountRemoved)):
            return Amounts.written(event, stamp)
        if isinstance(event, core_events.Switched):
            return wire.Switched(transition=event.transition, switched_on=event.switched_on, **stamp)
        if isinstance(event, core_events.ParamChanged):
            return wire.ParamChanged(param=event.param, **stamp)
        if isinstance(event, core_events.TryFailed):
            return wire.TryFailed(
                firing=event.firing, transition=event.transition, try_number=event.try_number, kind=event.kind,
                error=self._failure(event, event.error), next_try_at=_iso(event.next_try_at),
                abandoned=True if event.abandoned else None, **stamp,
            )
        if isinstance(event, core_events.TryLaunched):
            return wire.TryLaunched(
                firing=event.firing, transition=event.transition, try_number=event.try_number,
                launched_at=_iso(event.launched_at), **stamp,
            )
        if isinstance(event, core_events.FunctionReturned):
            generation = next((
                self._generation_of(watched) for watched, _generation in self._watching
                if record is not None and watched.net is record.net
                and watched.firing == event.firing and watched.transition == event.transition
            ), None)
            return wire.FunctionReturned(
                firing=event.firing, transition=event.transition, generation=generation,
                error=None if event.error is None else self._failure(event, event.error), **stamp,
            )
        # Resynced, or an event this runner does not know: the marking moved in a
        # way it cannot describe.
        generation = self.generation if record is None or record.is_outer else 1
        return wire.Reloaded(generation=generation, reason="resync", **stamp)

    def _kept_now(self, record: _NetRecord, key: PlaceKey, token_id: int, token: Any, judged: dict) -> bool:
        """Whether the connection's filter keeps the token ``token_id`` of the place
        ``key`` that an ``added`` or ``mutated`` names: as it judged the token at its
        event (``_judged``), or else ``token`` as it stands, if it stands anywhere."""
        if (key, token_id) in judged:
            return judged[(key, token_id)]
        return token is not _MISSING and self._keeps(record, key, token, self._kept_for(record, key, token))

    def _added(
        self, record: Optional[_NetRecord], place: PlaceKey, token_id: int, token: Any, stamp: dict,
        firing: Optional[int] = None, as_placed: Optional[_AsPlaced] = None,
    ) -> wire.Added:
        """An ``added`` of ``token``, told as ``as_placed`` has it when given (``_note_at_event``)."""
        if as_placed is not None:
            return wire.Added(
                **_where(place), id=str(token_id), label=as_placed.label, fill=as_placed.fill, keys=as_placed.keys,
                firing=firing, **stamp,
            )
        entry = Tokens.entry(token_id, token, "") if token is not _MISSING else None
        return wire.Added(
            **_where(place), id=str(token_id),
            label=entry.label if entry else "", fill=entry.fill if entry else None,
            keys=self._keys(record, place, token), firing=firing, **stamp,
        )

    def _keys(self, record: Optional[_NetRecord], place: PlaceKey, token: Any) -> Optional[dict]:
        """A live token's keys when its place declares some."""
        if record is None or token is _MISSING:
            return None
        node = record.place_nodes.get(place)
        return Tokens.keys(record.net, node, token, Keys.kept_for(node, token)) if node is not None else None

    def _produced(
        self, record: Optional[_NetRecord], produced: core_events.ArcToken, as_placed: Optional[_AsPlaced] = None,
    ) -> wire.ProducedToken:
        """A ``landed.produced`` entry, told as ``as_placed`` has the token when given
        (``_note_at_event``), else as it stands now."""
        name, port = Places.split(produced.place)
        if as_placed is not None:
            return wire.ProducedToken(
                arc=produced.arc, place=name, port=port, id=str(produced.id),
                label=as_placed.label, fill=as_placed.fill, keys=as_placed.keys,
            )
        token = self._live(record, produced.place, produced.id)
        if token is _MISSING:
            return wire.ProducedToken(arc=produced.arc, place=name, port=port, id=str(produced.id), label="")
        return Tokens.produced(
            produced.arc, produced.place, produced.id, token, keys=self._keys(record, produced.place, token),
        )

    def _live(self, record: Optional[_NetRecord], place: PlaceKey, token_id: int) -> Any:
        node = record.place_nodes.get(place) if record is not None else None
        return _resting(node, token_id) if node is not None else _MISSING


def _as_json(token: Any, token_id: str, place: PlaceKey, place_type: Any) -> Any:
    """``token`` of ``place``, a place of ``place_type``, as an answer gives its value, ``_MISSING`` where it has no JSON
    form; ``internal`` naming it where it holds half a character, which no landing judges."""
    try:
        return Tokens.json_value(token, place_type)
    except Exception as error:
        if Characters.half_behind(error):
            raise ProtocolError(
                ErrorCode.INTERNAL, f"token {token_id!r} of {_place_words(place)} will not encode as JSON: {error}",
            ) from error
        return _MISSING


# --- the coroutines handed out ---


async def _until_returned(net: Net, ended: asyncio.Future, generation: int, recheck: Optional[int] = None) -> Landing:
    """Wait, changing nothing, until a call on ``net`` has something to land
    (``NetOperations.until_returned``), the net's clock reads ``recheck``
    (``ClockStates.until_reading``: a clock that stands still comes to it only when
    moved), or the owner ends the wait (``ended``, at a ``reset`` or ``load``), for the
    owner to land on its own turn."""
    wake = asyncio.ensure_future(Flights.until_returned(net, recheck=False))
    timer = None if recheck is None else asyncio.ensure_future(ClockStates.until_reading(net._clock, recheck))
    try:
        await asyncio.wait(
            {wake, ended} if timer is None else {wake, ended, timer}, return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        if not wake.done():
            wake.cancel()
        if timer is not None and not timer.done():
            timer.cancel()
    if wake.done():
        wake.result()  # what the wait raised goes on out
    return Landing(generation, ended)


async def _turn(generation: int) -> Landing:
    """A run's next turn, through the caller's queue."""
    return Landing(generation)


async def _returning(record: AbandonedFunction) -> Returned:
    """Wait for an abandoned function to return, and say so."""
    await AbandonedFunctions.returned(record)
    return Returned(record.firing, record.transition)


# --- helpers -------------------------------------------------------------------------------


_MISSING = object()


def _resting(node: Place, token_id: int) -> Any:
    """The token ``token_id`` of the place ``node``, or ``_MISSING`` where it is not there."""
    ids = node.token_ids
    for index in range(len(ids) - 1, -1, -1):  # new tokens are at the back
        if ids[index] == token_id:
            return node.tokens[index] if index < len(node.tokens) else _MISSING
    return _MISSING


def _at_event(notes: dict[int, tuple[Any, _AtEvent]], event) -> Optional[_AtEvent]:
    """What a batch's ``notes`` read at ``event`` (``_note_at_event``), ``None`` where
    they read nothing."""
    note = notes.get(id(event))
    return note[1] if note is not None and note[0] is event else None


def _firing_values(net: Net, firing: int) -> dict[tuple[PlaceKey, int], Any]:
    """The tokens firing ``firing`` of ``net``, reserved or in flight, took or read, by
    place and id; none once it has ended."""
    flight = net._live.get(firing)
    if flight is None:
        return {}
    values, _keys = NetOperations._values(net, flight.firing_ids, with_keys=False)
    return {(token.place, token.id): value for token, value in zip(flight.firing_ids.tokens, values)}


def _holders(holders: tuple[Holder, ...], loaded: Optional[Net]) -> Optional[list[wire.HeldBy]]:
    """The firings that hold a token or a net as the wire names them (§5.3, §12.3),
    the library's reading (``NetOperations.token_held_by``, ``net_held_by``): each with
    the nested id of the net it is a firing of unless that is the loaded net
    ``loaded``, ``reserved`` while it is reserved, ``between_tries`` while it is between
    tries, and ``cancel_asked`` once its cancel was asked; ``None`` for none."""
    return [
        wire.HeldBy(
            firing=holder.firing, transition=holder.transition,
            nested_id=None if holder.net is loaded else str(holder.net.net_id),
            reserved=True if holder.reserved else None,
            between_tries=True if holder.between_tries else None,
            cancel_asked=True if holder.cancel_asked else None,
        )
        for holder in holders
    ] or None


def _amounts_of(net: Net, firing: int) -> Optional[list[wire.FiringAmount]]:
    """What firing ``firing`` of ``net``, reserved, in flight or between tries, moves and reads
    at quantitative places, as its entry in a state lists it (§5.2); ``None`` for nothing."""
    flight = net._live.get(firing)
    amounts = None if flight is None else flight.firing_ids.amounts
    return None if amounts is None else Amounts.moved(_AmountArcs.told(amounts))


def _of_tokens(key: PlaceKey, act: Optional[str] = None) -> ProtocolError:
    """The refusal of ``act``, on tokens at the quantitative place ``key``, or, without it, of a
    request for the tokens there (§3)."""
    return ProtocolError(
        ErrorCode.QUANTITATIVE_PLACE,
        str(QuantitativePlaceError(key, f"asking for the tokens of {_place_words(key)}" if act is None else act)),
    )


def _outranked_by(status: TransitionStatus) -> Optional[wire.OutrankedBy]:
    """What outranks a transition as the wire tells it (§5.2, §7.2), the library's
    reading (``TransitionStatus.outranked_by``)."""
    found = status.outranked_by
    if found is None:
        return None
    return _outranker(found)


def _outranker(found: Outranker) -> wire.OutrankedBy:
    """What outranks a transition, as the wire carries it (§5.2)."""
    return wire.OutrankedBy(transition=found.transition, priority=found.priority, firing=found.firing)


# The ``reason`` an ``execution_stopped`` gives (§7.2), by the primary reason the run ended for.
_STOP_REASONS: Mapping[EndReason, str] = MappingProxyType({
    "instant_reached": "until_reached", "waiting": "waiting", "at_rest": "no_enabled_transitions",
})


def _reached(waits_for: tuple[WaitedFor, ...], at_rest: bool) -> tuple[EndReason, ...]:
    """Why a run ended that reached its ``until``, waiting for ``waits_for`` or ``at_rest``."""
    return ("instant_reached", "waiting") if waits_for else ("instant_reached", "at_rest") if at_rest \
        else ("instant_reached",)


def _waiting_token(token: WaitingToken) -> wire.WaitingToken:
    """A token a waiting answer or a status names, as the wire carries it (§5)."""
    return wire.WaitingToken(**_where(token.place), id=None if token.id is None else str(token.id))


def _told(status: TransitionStatus, waiting_for_thread: bool) -> tuple:
    """What ``enabled`` tells of a transition (§7.2): its enabling degree, whether it
    waits for a free token, whether it is firable, whether it waits for a thread, what
    outranks it, which token its filter refused for want of completion criteria, whether its guard or
    a filter failed, whether its binding function
    failed, whether its priority function failed, since when it has been enabled,
    when it is due and whether its timing failed."""
    return (
        status.enabling.enabling_degree, status.enabling.waiting_for_free_token, status.firable,
        waiting_for_thread, status.outranked_by, status.no_completion_criteria, status.enabling_failed, status.binding_failed,
        status.priority_failed, status.enabled_since, status.due, status.timing_failed,
    )


def _lacking(status: TransitionStatus) -> Optional[wire.WaitingToken]:
    """The token whose nets declare no completion criteria, as a transition's entry tells it (§5.2)."""
    token = status.no_completion_criteria
    return None if token is None else _waiting_token(token)


def _wire_counts(counts: Counts) -> wire.Counts:
    """The library's four counts as the wire tells them (§5.2, §5.4)."""
    return wire.Counts(
        reserved=counts.reserved, launched=counts.launched, landed=counts.landed, failed=counts.failed,
    )


def _failed_while_running(loaded: _Loaded, flight: _Flight, cancelled: bool) -> None:
    """A firing failed in the tree of ``loaded``'s net (``Flights.watch``): kept, while
    the net runs and unless it was ``cancelled`` as asked for or declared, to stop the
    run (``Owner._settle``)."""
    if loaded.running and not cancelled:
        loaded.failures.append(flight.handle)


def _answer_at(request_id: str, out: Outgoing) -> int:
    """Where the answer to ``request_id`` stands in ``out``'s lines, or their end where it is
    not written."""
    return next((at for at, line in enumerate(out.lines) if line.get("id") == request_id), len(out.lines))


def _ended_in(events: list) -> set[tuple[Optional[int], int]]:
    """The firings whose landing or failure ``events``, a batch as ``Owner._flush``
    drains it, tell, keyed as an answer that waits keys them: the nested id of a net
    inside, ``None`` for the loaded net, and the firing's id."""
    ended: set[tuple[Optional[int], int]] = set()
    for event in events:
        if isinstance(event, core_events.Nested):
            if isinstance(event.event, (core_events.Landed, core_events.Failed)):
                ended.add((event.nested_id, event.event.firing))
        elif isinstance(event, (core_events.Landed, core_events.Failed)):
            ended.add((None, event.firing))
    return ended


def _launches_in(events: list) -> int:
    """How many launches ``events``, a batch as ``Owner._flush`` drains it, tell, in the
    loaded net and the nets inside it: each firing's, and each later try's."""
    return sum(
        isinstance(event.event if isinstance(event, core_events.Nested) else event,
                   (core_events.Launched, core_events.TryLaunched))
        for event in events
    )


async def _cancelling(net: Net, transition: Optional[str], firing: Optional[int], own: _OwnChange) -> Firing:
    """``NetOperations.cancel`` within the change of a request, ``own`` gathering what it
    changes itself."""
    with Flights.handing_back() as handed:
        return await Launching.cancel(net, transition, firing=firing, handed=handed, own=own)


def _done_by_then(launches: int, own: _OwnChange, cancels: bool) -> str:
    """What a request that met an error had done, as its answer says it (§6.3): ``before
    any launch``, or after how many ``launches``, a later try's counted
    (``_launches_in``), and reservations, or after the cancel it asked for."""
    reservations = 0 if cancels else sum(flight.handle.reserved for flight in own.flights)
    done = [
        f"{count} {word}{ending if count > 1 else ''}"
        for count, word, ending in ((launches, "launch", "es"), (reservations, "reservation", "s")) if count
    ]
    if cancels and own.flights:
        done.append("the cancel")
    return f"after {' and '.join(done)}" if done else "before any launch"


def _carries(failure: _KeyFailure, net: Optional[Net]) -> bool:
    """Whether the token whose key ``failure`` names, resting in its place, carries
    ``net`` or a net ``net`` is inside, at any depth, so that a change in ``net``
    changed a net it carries."""
    place = failure.place
    if net is None or failure.token_id is None or failure.token_id not in place._token_ids:
        return False
    carried = Containment.carried(place._tokens[place._token_ids.index(failure.token_id)])
    seen: set[int] = set()
    each: Optional[Net] = net
    while each is not None and id(each) not in seen:
        if any(each is inner for inner in carried):
            return True
        seen.add(id(each))
        each = Containment.around(each)
    return False


def _cause(error: BaseException) -> BaseException:
    """The user's exception behind a ``TransitionFailedError``."""
    if isinstance(error, TransitionFailedError) and error.__cause__ is not None:
        return error.__cause__
    return error


def _descend(net: Net, step: wire.PathStep) -> Net:
    """The net one step of a path below ``net`` (§12.1), or ``LookupError``
    saying why the step names none. A step of the form ``{place, token, net}``
    names the net ``net`` in the token ``token`` of the nested place ``place``; a
    step of the form ``{place}`` names the subnet of the subnet place ``place``.
    Names are compared exactly as given."""
    place = net.place_named(step.place)
    if place is None:
        raise LookupError(f"no place named {step.place!r}")
    if step.token is None:
        if not isinstance(place, SubnetPlace):
            raise LookupError(f"place {step.place!r} is not a subnet place")
        return place.subnet
    if isinstance(place, SubnetPlace):
        raise LookupError(f"place {step.place!r} is a subnet place, whose step names the place alone")
    if not isinstance(place, Place) or not place.nested:
        raise LookupError(f"place {step.place!r} holds no nets")
    token_id = _token_id(step.token)
    found = [] if token_id is None else list(Within.resting(place, (token_id,)))
    if not found:
        raise LookupError(f"no token {step.token!r} in {step.place!r}")
    nets = NestedNets.of(found[0][1])
    if step.net not in nets:
        raise LookupError(f"token {step.token!r} in {step.place!r} holds no net named {step.net!r}")
    return nets[step.net]


def _ensure_handed(net: Net, transition: Optional[str], firing: Optional[int], value: Any) -> None:
    """Refuse with ``invalid_params`` a launch that hands a value to a firing with no transition
    function to hand it to (``Launching.ensure_handed``)."""
    try:
        Launching.ensure_handed(net, transition, firing, value)
    except ValueError as error:
        raise ProtocolError(ErrorCode.INVALID_PARAMS, str(error)) from error


def _unread(net: Net, key: PlaceKey, place: Place, given: Any, why: str) -> PetritypeError:
    """The refusal of an ``inject`` of ``given`` at ``key`` of ``net``, which does not decode
    to a token of ``place``, ``why`` saying so, telling every other reason the write would
    be refused for (``OutsideWrites``)."""
    unread = TypeMismatchError(key, place.type, type(given), why)
    act = f"an Extend at {_place_words(key)}"
    found, _keys = OutsideWrites.reasons(OutsideWrite(net, place, key, "an Extend", act, unread=[unread]))
    return OutsideWrites.refusal(net, found)


def _write_code(error: Exception) -> Optional[ErrorCode]:
    """The code a refused write is answered with for the reason ``error`` (§3), or
    ``None`` for an error that is no refusal of a write. A token that may not arrive, since an
    arc reaches a quantitative place of a net it carries, is an ``invalid_token``."""
    if isinstance(error, QuantitativePlaceError) and error._arrives:
        return ErrorCode.INVALID_TOKEN
    return next((code for refusal, code in WRITE_REFUSALS if isinstance(error, refusal)), None)


def _where(key: PlaceKey) -> dict:
    """The fields that name a place in an object (§7.1, §12.7): ``place``, and
    ``port`` beside it for a port of one of the net's subnet places."""
    place, port = Places.split(key)
    return {"place": place} if port is None else {"place": place, "port": port}


# The moments of a firing at which who holds a net it took or read may change (``Owner._observe``).
_MOMENTS = (
    core_events.Reserved, core_events.Launched, core_events.Landed, core_events.Failed, core_events.FunctionReturned,
    core_events.TryFailed, core_events.TryLaunched,
)


def _direct_holders(net: Net) -> tuple[Holder, ...]:
    """The firings that hold ``net`` through a token that carries it directly, in the
    order holders are listed (``HeldTokens.net_holds``): a net deeper inside a held
    net is held because a net around it is, and names none (§12.3)."""
    return tuple(
        HeldTokens.holder(hold.side, hold.transition, hold.firing_ids)
        for hold in HeldTokens.net_holds(net) if hold.own and hold.firing_ids.firing is not None
    )


def _held_at(holding: _Holding, around: tuple) -> tuple[wire.PathStep, ...]:
    """The path of the net ``holding`` names while the firing holds it: where its token stands, or
    stood when taken, ``around`` the library's path of the firing's net as that stands now."""
    return (*Paths.of_steps(around), *_token_steps(holding.place, holding.token, holding.name))


def _token_steps(key: PlaceKey, token_id: int, name: str) -> tuple[wire.PathStep, ...]:
    """The steps of a path from a net to the net ``name`` that its token ``token_id``
    carries at ``key``: one step, or, at a port of a subnet place, the subnet's step
    first (§12.1)."""
    place, port = Places.split(key)
    if port is None:
        return (Paths.step(place, token_id, name),)
    return (Paths.subnet_step(place), Paths.step(port, token_id, name))


def _carried_key(place: CarriedPlace) -> tuple[PlaceKey, Optional[int], str]:
    """The token a place of a carried net is reached through, as the firing's net
    names its place, its id, and the net's name in it."""
    last = place.path[-1]
    key: PlaceKey = last.place if len(place.path) == 1 else Port(place.path[0].place, last.place)
    return key, last.token, last.net or ""


def _carried_by(net: Net, key: PlaceKey, token_id: int) -> list[tuple[str, Net]]:
    """The nets the token ``token_id`` at ``key`` of ``net`` carries, by name; none
    for a place that holds no nets or a token not there."""
    node = net.place(key)
    if not node.nested:
        return []
    ids = node.token_ids
    if token_id not in ids:
        return []
    token = node.tokens[ids.index(token_id)]
    return list(NestedNets.of(token).items()) if NestedNets.holds_nets(token) else []


def _read(tokens) -> tuple[PlaceKey, ...]:
    """The places a firing read tokens from, as its ``reserved`` or ``launched`` lists them."""
    return tuple(token.place for token in tokens or () if token.does == "read")


def _changed_by(event) -> tuple[PlaceKey, ...]:
    """The places a state notification made of ``event`` changes, keyed as the
    event's net names them: a ``Reserved``, or a ``Launched`` that tells its tokens, the
    places it took from (a read changes nothing; a reserved firing's launch nothing);
    a ``Landed`` the places it produced into; a ``Failed`` the places it
    put back what it took into; an ``Added``, ``Removed`` or ``Mutated`` its place, and so an
    ``AmountAdded`` or ``AmountRemoved``. Each moment of a firing changes too the level of every
    quantitative place it tells an amount of, one it only reads there included."""
    if isinstance(event, (core_events.Launched, core_events.Reserved)):
        return (
            *(token.place for token in event.tokens or () if token.does == "take"), *(each.place for each in event.amounts),
        )
    if isinstance(event, (core_events.Landed, core_events.Failed)):
        moved = event.produced if isinstance(event, core_events.Landed) else event.put_back
        return (*(token.place for token in moved), *(each.place for each in event.amounts))
    if isinstance(event, (
        core_events.Added, core_events.Removed, core_events.Mutated, core_events.AmountAdded, core_events.AmountRemoved,
    )):
        return (event.place,)
    return ()


def _events_in(events: list, record: _NetRecord):
    """The events of ``record`` among a drained batch: the outer net's own records,
    or the records wrapped for the inner net."""
    if record.is_outer:
        return [e for e in events if not isinstance(e, core_events.Nested)]
    return [e.event for e in events if isinstance(e, core_events.Nested) and e.nested_id == record.nested_id]


def _tree_of(net: Net) -> list[Net]:
    """``net`` and every net inside it, at any depth, those a firing in it took with
    their tokens among them (``KeptAnswers.inside``)."""
    found = {id(net): net}
    stack = [net]
    while stack:
        for _step, inner in KeptAnswers.inside(stack.pop()):
            if id(inner) not in found:
                found[id(inner)] = inner
                stack.append(inner)
    return list(found.values())


def _repr(token: Any) -> str:
    try:
        return repr(token)
    except Exception as error:
        return f"<{type(token).__name__}: repr raised {type(error).__name__}>"


def _taken(tokens) -> list[core_events.ArcToken]:
    """The tokens a firing took, of those its ``Reserved`` or ``Launched`` tells,
    each with its arc, for its log entry."""
    return [core_events.ArcToken(token.arc, token.place, token.id) for token in tokens if token.does == "take"]


def _log_tokens(tokens) -> list[wire.LogToken]:
    """Tokens a firing took or placed as a log entry lists them (§8): each with its
    arc, its place, ``port`` beside it for a port (§12.7), and its id."""
    return [wire.LogToken(arc=token.arc, **_where(token.place), id=str(token.id)) for token in tokens]


def _iso(moment: datetime) -> str:
    """ISO 8601 in UTC with milliseconds and ``Z`` (``WireTimes.iso``)."""
    return WireTimes.iso(moment)


def _instant(value: Any, key: str) -> datetime:
    """An instant a request gives under ``key`` (``WireTimes.instant``)."""
    return WireTimes.instant(value, repr(key))


def _rate(value: Any, key: str) -> float:
    """A clock's rate a request gives: a finite number, 0 or more."""
    try:
        return ClockStates.rate(value)
    except ValueError as error:
        raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{key!r}: {error}") from error


def _clock(params: dict, source: Optional[RealTime]) -> Clock:
    """``load``'s ``clock``: ``{"kind": "real"}``, or ``{"kind": "simulated", "start":
    <instant>, "rate"?: <number>}``, its rate 0 when absent; real when left out. A
    key it does not know is ignored and a ``null`` counts as absent (§2). Anything
    else is ``invalid_params``. Every clock names ``source`` as its source of real
    time, or none when it is ``None``."""
    value = params.get("clock")
    if value is None:
        return Clock.real(source)
    if not isinstance(value, dict):
        raise ProtocolError(ErrorCode.INVALID_PARAMS, "'clock' must be an object")
    value = {key: item for key, item in value.items() if item is not None}
    kind = value.get("kind")
    if kind == "real":
        if "start" in value or "rate" in value:
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS, "a real clock follows the time of day: it takes no 'start' and no 'rate'",
            )
        return Clock.real(source)
    if kind == "simulated":
        start = _instant(value.get("start"), "clock.start")
        rate = _rate(value["rate"], "clock.rate") if "rate" in value else 0.0
        return Clock.simulated(start, rate, source)
    raise ProtocolError(ErrorCode.INVALID_PARAMS, f"a clock's 'kind' is \"real\" or \"simulated\", not {JsonWords.of(kind)}")


def _number(value: float) -> Union[int, float]:
    """A number as the wire writes it, a whole one without a fraction."""
    return int(value) if float(value).is_integer() else value


def _clock_reading(net: Net, next_due: Optional[str] = None) -> wire.ClockReading:
    """The clock ``net`` goes by, as a state tells it (§5), with ``next_due``, the
    earliest instant anything is due in the loaded net's tree, when there is one."""
    state = net._clock
    now = _iso(ClockStates.now(state))
    if not state.simulated:
        return wire.ClockReading(kind="real", now=now, next_due=next_due)
    return wire.ClockReading(kind="simulated", now=now, rate=_number(state.rate), next_due=next_due)


def _maybe_iso(moment: Optional[datetime]) -> Optional[str]:
    """An instant as the wire writes it, or ``None`` for none."""
    return None if moment is None else _iso(moment)


def _token_id(text: str) -> Optional[int]:
    """A protocol id as the net's integer, or ``None`` if it is not one (only
    the canonical decimal spelling names a token)."""
    if not text.isdecimal() or not text.isascii():
        return None
    try:
        number = int(text)
    except ValueError:  # longer than Python turns into a number, so nothing has it
        return None
    return number if str(number) == text else None


def _string(params: dict, key: str) -> str:
    value = params.get(key)
    if not isinstance(value, str):
        raise ProtocolError(ErrorCode.INVALID_PARAMS, f"needs a string {key!r}")
    return value


def _optional_string(params: dict, key: str) -> Optional[str]:
    """A string field a request may leave out (``None`` then); anything else is
    ``invalid_params``."""
    if key not in params:
        return None
    return _string(params, key)


def _object(params: dict, key: str) -> dict:
    value = params.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{key!r} must be an object")
    return value


def _count(params: dict, key: str) -> Optional[int]:
    """A whole number a request may leave out, 0 or more and no more than 64 bits hold
    (``LARGEST_COUNT``), or ``None``; anything else is ``invalid_params``."""
    value = params.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{key!r} must be a non-negative integer")
    if value > LARGEST_COUNT:
        raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{key!r} must be a non-negative integer, {LARGEST_COUNT} or less")
    return value


def _firing_id(params: dict) -> Optional[int]:
    """The ``firing`` a ``launch`` or a ``cancel`` may name: a firing's id, a whole number of
    1 or more that 64 bits hold, or ``None`` when left out; anything else is ``invalid_params``."""
    value = params.get("firing")
    if value is None:
        return None
    whole = isinstance(value, int) and not isinstance(value, bool)
    if not whole or value < 1:
        kind = "a whole number of 1 or more" if whole else "a whole number"
        raise ProtocolError(ErrorCode.INVALID_PARAMS, f'"firing" is a firing\'s id, {kind}, not {JsonWords.of(value)}')
    return _count(params, "firing")


def _flag(params: dict, key: str) -> bool:
    """A boolean field a request may leave out, ``false`` then; ``null`` counts as
    absent (§2), anything else is ``invalid_params``."""
    value = params.get(key)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{key!r} must be true or false")
    return value


def _threads(params: dict) -> Optional[int]:
    """``load``'s ``threads``, the thread limit to state: a whole number of 1 or more
    that 64 bits hold, or ``None`` when left out, which states none, so that 16 is in force
    (``ThreadLimits.available``); anything else is ``invalid_params``."""
    value = params.get("threads")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= LARGEST_COUNT:
        past = isinstance(value, int) and value > LARGEST_COUNT
        raise ProtocolError(
            ErrorCode.INVALID_PARAMS,
            f'"threads" must be a whole number of {f"{LARGEST_COUNT} or less" if past else "1 or more"}, how many threads the net\'s transition functions may '
            f"use at once, not {JsonWords.of(value)}",
        )
    return value


def _page_limit(params: dict, key: str) -> int:
    value = _count(params, key)
    return DEFAULT_TOKEN_LIMIT if value is None else max(1, min(value, MAX_TOKEN_LIMIT))
