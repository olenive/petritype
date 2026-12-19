from bisect import bisect_left
from contextlib import contextmanager
import contextvars
from copy import deepcopy
import dataclasses
from dataclasses import dataclass, field
import datetime
from decimal import Decimal
from enum import Enum
from fractions import Fraction
from typing import TypeAliasType
from types import UnionType
import typing
from typing import TYPE_CHECKING, AbstractSet, Annotated, Awaitable, Callable, ClassVar, Iterable, Iterator, Literal, Mapping, NamedTuple, NoReturn, Optional, Self, Sequence, Union, Any, cast, get_type_hints, get_origin, get_args
from uuid import UUID
from pydantic import (
    BaseModel, ConfigDict, Field, GetCoreSchemaHandler, GetPydanticSchema, NonNegativeInt, PrivateAttr, StrictBool, StrictInt,
    ValidationInfo, field_validator, model_serializer, model_validator,
)
from pydantic_core import core_schema
import asyncio
import builtins
import inspect
import itertools
import logging
import math
import numbers
import queue
import sys
import threading
import weakref

from petritype.core.async_functions import AsyncFunctions
from petritype.core.clock import EPOCH, LAST_WORDS, Clock, ClockState, ClockStates, RealTime, _LAST_MS, _instant, _length
from petritype.core.data_structures import ArgumentName, PlaceNodeName
from petritype.core.events import (
    Added, ArcToken, CarriedPlace, Event, Failed, FunctionReturned, InnerFiring, Landed, Launched, LaunchedToken, LaunchValue,
    LeftBehind, Nested, Mutated, ParamChanged, PathStep, PlaceKey, PlaceTokenId, Port, Removed, Reserved, Resynced,
    Switched,
)
from petritype.core.filters import Filter, Guard, GuardParts, KeyValue
from petritype.core.priorities import Priority, Selector
from petritype.core.timings import Timing, Timings
from petritype.core.pass_on import PassOn
from petritype.core.results import Placement, PlacementFunction, Placements, Results
from petritype.core.shared import Shared
from petritype.core.type_comparisons import CompareTypes
from petritype.core.type_names import TypeNames
from petritype.helpers.structures import SafeMerge

if TYPE_CHECKING:
    from petritype.core.firings import Firing, FiringOutcome



type TransitionName = str

# The protocol method a token type implements to hold inner nets (``NestedNets``).
NESTED_NETS_METHOD = "__petritype_nets__"

# The library's own real-time limit on a firing, in seconds (``RealTimeLimits``).
DEFAULT_REAL_TIME_LIMIT = 300.0
# The wait between tries of a transition and a net that declare none (``Retries``): a frozen value.
DEFAULT_WAIT_BETWEEN_TRIES = Timings.doubling(datetime.timedelta(seconds=1))

# The argument by which a body asks for its firing (``FiringInfo``).
FIRING_ARGUMENT = "firing"

# Every net built in this process gets the next id: the stable identity of an
# inner net across the moves of the token that holds it (``Net.net_id``).
_net_ids = itertools.count(1)

# Every live net by its ``net_id``, so that a net can say which net it is inside by
# id alone (``Net._inside``, ``Containment``): nothing is kept alive, no
# net refers to the one around it, and a net pickles and copies as before.
_NETS_BY_ID: "weakref.WeakValueDictionary[int, Net]" = weakref.WeakValueDictionary()
# What is kept of a token's keys (``_KeptKeys``): each net the token carries itself with its
# count of changes (``Net._gen``) when the keys were worked out; the keys with those counts,
# or ``None`` for none kept; and an entry of ``Place._keys``, the token beside them.
_Carried = tuple[tuple["Net", int], ...]
_Kept = Optional[tuple[dict[str, KeyValue], _Carried]]
_Entry = tuple[Any, Optional[dict[str, KeyValue]], _Carried]

# How the nets in a place take their turns beside the net around them, one rule per
# place that holds nets (``Place.stepping``, ``NestedNets``): the nets fire
# until they are at rest before the net around them (``"inner_first"``, the default),
# in turn with it (``"take_turns"``), only once it and its turn-takers have nothing to
# fire (``"outer_first"``), or only when the program steps them (``"passive"``).
# The names are the protocol's (PROTOCOL.md §12.3).
Stepping = Literal["inner_first", "take_turns", "outer_first", "passive"]

# The types whose values never change, so that a body is handed such a token itself
# (``Copies``): exactly these, a subclass being free to carry attributes of its own,
# and ``Shared``, which holds what the designer has said a body leaves unchanged.
_FROZEN_TYPES: frozenset[type] = frozenset({
    type(None), bool, int, float, complex, str, bytes, Decimal, Fraction, UUID,
    datetime.date, datetime.datetime, datetime.time, datetime.timedelta, datetime.timezone,
    Shared,
})

# What every refusal of a write at a private place says, so that it says how to put it right.
_PUT_IT_RIGHT = "start the net with the token in its definition, mark the place as a port, or declare the net exposed"

# Why a body that holds a net may not move its tie-break cursor without firing it.
_CURSOR_WHY = (
    "its tie-break cursor moves only as the net chooses a firing of its own, and the tie-break stays with the "
    "program and the runner. Step the net to have it choose and fire, or leave the choice to the program."
)

# Why a body may not fire or step a net it took or read with its token.
_DRIVEN_WHY = (
    "a net a token carries fires on its own turn, never inside a firing of the net around it, so that a failed "
    "firing leaves nothing behind in it. Let the net fire on its turn, and take what a body needs from one of "
    "its ports once it is at rest."
)

# Why no one but its firing changes, or runs, a net whose token a firing has or reads.
_HELD_REASON = (
    "a firing holds the token it reads, shared, and the token it takes, alone, until it lands, so that what it "
    "read or took is still true when it lands"
)

# Why no one but its reader removes or replaces a token a firing reads.
_READ_TOKEN_WHY = (
    "a firing holds the token it reads, shared, until it lands, so that what it read is still true when it "
    "lands, and only a firing that has a token alone takes it. Make the change once that firing has landed."
)

# Why no one changes a token that the abandoned function of a firing that ran out of time, or was
# cancelled, was handed.
_ABANDONED_REASON = (
    "a firing that ran out of time or was cancelled keeps every token it was handed in use, those put back "
    "included, while its function runs on, abandoned"
)
_ABANDONED_TOKEN_WHY = f"{_ABANDONED_REASON}. Make the change once the function has returned."

# Why a control's function changes no net (``Questions``).
_CONTROL_ASKED_WHY = (
    "a control's function reads the net and changes nothing: it gives one command, which the net applies whole "
    "or refuses whole. Give the change as the command the function returns."
)

# Why a placement function reads and changes no net (``ResultsByArc.placed``).
_PLACEMENT_WHY = (
    "a placement function is handed what the body returned and nothing else: it reads no net and "
    "changes none. Read or change a net in the body, through what it is handed, and return what the routing needs."
)

# Why a transition is not fired by name while a token it would take is read.
_TAKER_WHY = (
    "a firing that takes a token needs it alone, and one being read is held, shared, until its firing lands. "
    "Fire it again once that firing has landed."
)

# Why a reset arc whose filter is handed the tokens waits while one it may not take is in use; followed
# by when to fire it again.
_HANDED_WHY = "its filter is handed every token the other arcs leave, none in use, so it waits while one is"

# Why no arc takes or reads a token whose net, at any depth, has a firing in flight.
_BUSY_WHY = (
    "every arc passes over a token whose net, at any depth, has a firing in flight, so that the firing lands in "
    "a net no firing of the net around it has. Fire it again once that firing has landed."
)

# Why an arc that takes, does not pass on every token it takes and does not cancel what is
# reserved, takes no token whose net, at any depth, has a firing reserved.
_RESERVED_WHY = (
    "an arc that takes passes over a token whose net, at any depth, has a firing reserved, unless every token the "
    "arc takes is passed on, so that the firing lands in the tree it began in, or the arc declares that it "
    "cancels what is reserved. Fire it again once that firing has landed or has been cancelled."
)

# Why a body's writes are judged against a place's minimum only as its firing lands.
_BODY_MINIMUM_WHY = (
    "A body's removal is checked against the minimum as its firing lands, so a body that removes puts others "
    "there before it returns"
)

# Why a load waits while a firing it would land under is reserved: a reservation ends at
# its launch or a cancel.
_RESERVED_LOAD_WHY = "loading replaces the tokens of every place. Cancel the firing, or load once it has landed."

# Why a body may not write into a net it only read with its token.
_READ_WHY = (
    "a body that reads a token only reads the net it carries, writing nothing there, at a port or elsewhere. Take "
    "the token, with the port in the arc's reaches, to write at a port."
)

# Why a body changes no net of its tree but those its firing took.
_TREE_WHY = (
    "a body changes no net of the tree its own net is in, nor of the tree of a body whose call launched its "
    "firing, but a net a token its firing took carries, where what it writes lands with the firing. So a net "
    "changes only inside the program's own calls, the order of events does not depend on timing, and the drawing "
    "shows every way a transition reaches a net. Hand the result on through an output arc, or through a port of "
    "a net the firing takes."
)

# Why a body reads no net of its tree but those its firing carries.
_CARRIED_WHY = (
    "a body reads only the nets of its tree that its firing carries, a net a token it took or read carries and "
    "the nets inside it: it is handed its tokens through its arcs, its parameters by name and its firing by "
    "`firing`. So the drawing shows every way a transition reaches a net, and what a body sees does not depend "
    "on timing. Hand the body what it needs through an arc that takes or reads a token, a parameter of its "
    "net, or its `firing`."
)

def _ensure_named(name: Any, what: str) -> None:
    """Refuse with ``ValueError`` an empty name: ``what`` is the
    thing named, for the message. A name may hold any character, and at least one."""
    if name == "":
        raise ValueError(f"{what} is named by the empty string; a name holds at least one character")


def _frozen_words(transition: Any, attribute: str, act: str) -> str:
    """Why ``attribute`` of ``transition`` cannot be ``act`` (``"set on it"``), and
    what to do instead (``Transition``)."""
    return (
        f"transition {transition.__dict__.get('name')!r} cannot be changed once built, so {attribute!r} cannot be "
        f"{act}: build a new transition with the change, and a new net with it"
    )


# The fields of a net fixed when it is built, each with why (``Net.__setattr__``).
_SETTLES_A_CONFLICT = "how a net settles a conflict is fixed when it is built, as its topology sends it and its drawing shows it"
_FIXED_AT_BUILD: dict[str, str] = {
    "tie_break": _SETTLES_A_CONFLICT,
    "transition_selector": _SETTLES_A_CONFLICT,
    "places": "a net's places are fixed when it is built, as the engine indexes them and its topology sends them",
    "transitions": "a net's transitions are fixed when it is built, as the engine indexes them and its topology "
                   "sends them",
    "real_time_limit": "a net's definition is fixed when it is built",
    "tries": "a net's definition is fixed when it is built",
    "wait_between_tries": "a net's definition is fixed when it is built",
    "switched_off_when_failed": "a net's definition is fixed when it is built",
    "exposed": "whether a net is exposed is part of its definition, fixed when it is built",
    "template": "the template that built a net is part of its definition, fixed when it is built",
}


def _in_flight_words(act: str) -> str:
    return (
        f"a net's firings in flight change only as they launch and end, so {act}: launch one with "
        f"NetOperations.fire or step, and land it with wait or catch_up"
    )


def _token_id_words(act: str) -> str:
    return f"a net mints the id of each token as it enters, so {act}: put tokens with NestedNets.put"


def _last_landed_words(act: str) -> str:
    return f"a net notes the transition that landed last as each firing lands, so {act}"


def _net_id_words(act: str) -> str:
    return f"a net's id is minted when it is built or copied, so {act}: a copy (copy.deepcopy(net)) has an id of its own"


def _switches_words(act: str) -> str:
    """Why a net's switches refuse ``act``, and the library's calls that change them."""
    return (
        f"a net's switches change only through the library, so {act}: NetOperations.switch_on(net, transition) "
        f"and switch_off, or the runtime's SwitchOn and SwitchOff"
    )


# The fields of a net only the library changes, each with the words of its refusal
# (``Net.__setattr__``, ``_Writers``).
_CHANGED_BY_THE_LIBRARY: dict[str, Callable[[str], str]] = {
    "params": lambda act: _params_words(act), "switched_off": _switches_words, "in_flight": _in_flight_words,
    "next_token_id": _token_id_words, "last_landed": _last_landed_words, "net_id": _net_id_words,
}


def _fixed_at_build_words(attribute: str, act: str) -> str:
    """Why ``attribute`` of a net cannot be ``act``, and what to do instead."""
    given = "nodes" if attribute in ("places", "transitions") else f"..., {attribute}=..."
    return (
        f"{_FIXED_AT_BUILD[attribute]}, so {attribute!r} cannot be {act}: build a new net with it, "
        f"NetOperations.build({given})"
    )


# Identifies the firing currently executing a transition body (propagated across
# async awaits and thread-pool offload) so ``EncapsulatedNets.note`` scopes refusals to
# the offending body rather than tainting concurrent peers holding the same net.
_ACTIVE_FIRING_IDS: contextvars.ContextVar[Optional["FiringTokenIds"]] = contextvars.ContextVar(
    "_petritype_active_firing_ids", default=None,
)

# What the observers told of the change being made raised, kept until the change is
# whole (``NetEvents.one_change``); ``None`` outside such a change.
_TELLING: contextvars.ContextVar[Optional[list[Exception]]] = contextvars.ContextVar(
    "_petritype_telling", default=None,
)

# The question the library is asking in this context, if any: a guard, a priority, a
# key function or a transition selector that it has called and that has not returned
# yet (``Questions``), or a placement function, asked the same way
# (``ResultsByArc.placed``).
_ASKED: contextvars.ContextVar[Optional["_Asked"]] = contextvars.ContextVar("_petritype_asked", default=None)

# The nets an event being made has changed, whose timed transitions are noted once it
# is whole (``TimedTransitions.event``); ``None`` outside one.
_EVENT: contextvars.ContextVar[Optional[list["Net"]]] = contextvars.ContextVar("_petritype_event", default=None)

_TYPE_HINTS_CACHE: "weakref.WeakKeyDictionary[Any, tuple[Any, dict[str, Any]]]" = weakref.WeakKeyDictionary()

_log = logging.getLogger(__name__)


def _function_type_hints(fn: Any) -> dict[str, Any]:
    """Cached ``get_type_hints(fn)`` with safe fallback to ``__annotations__``.

    Keyed weakly by ``fn`` and validated against ``__annotations__`` identity so
    callables can be garbage-collected and rare runtime annotation mutations are
    never stale. A body with no hints to read, a ``functools.partial`` or an
    object with ``__call__``, gives none on every Python: ``get_type_hints``
    raises ``TypeError`` for one before 3.14 and returns ``{}`` from 3.14 on.
    """
    annotations = getattr(fn, "__annotations__", None)
    try:
        cached = _TYPE_HINTS_CACHE.get(fn)
    except TypeError:
        cached = None
    if cached is not None and cached[0] is annotations:
        return cached[1]
    try:
        hints = get_type_hints(fn)
    except Exception:
        hints = annotations if isinstance(annotations, dict) else {}
    try:
        _TYPE_HINTS_CACHE[fn] = (annotations, hints)
    except TypeError:
        pass
    return hints


class PetritypeError(Exception):
    """Base class for all Petritype library errors.

    Specific error subclasses also inherit from their standard Python exception
    type (``ValueError`` or ``RuntimeError``) for backwards compatibility.
    """


class EncapsulatedNetError(PetritypeError, ValueError):
    """A write from outside an encapsulated net at a place that is not one of its ports
    (``EncapsulatedNets``); every net is encapsulated unless its definition declares it exposed.
    Putting, taking or replacing tokens there through the library's own functions
    (``NestedNets.put``, ``NestedNets.take``), the runtime's ``Extend`` and
    ``SetTokens``, or the runner's ``inject``; a write at the port of one of its
    subnet places, which is never one of its own ports; or, found when a body
    returns, a body's own edit of such a place's list.

    A body writes only in the net its own token carries: at any
    place of a net inside it, exposed or not, it is refused
    (``deeper``). At a place of the net it carries that its arc's reach does not name,
    a port of an encapsulated net or any place of an exposed one, it is refused with
    ``UndeclaredReachError``. So a drawing of the net shows every way a body reaches into a net.
    Any other net of its own tree a body does not change at all (``ReadOnlyError``), so
    this rule judges a body's write into a net its firing took, or into a net of another tree.

    The program and the runner are refused at every place of a net inside an
    encapsulated net, its ports included (``around``): a subnet of it or a net
    one of its tokens carries, at any depth. So the drawing of an encapsulated net shows
    every way a token comes into it from outside, the nets inside it included.

    Attributes:
        net: The net, by the template that built it, or ``#`` and its ``net_id``
            when no template did.
        place: The place, as the write named it (a ``Port`` pair for a port of a
            subnet place).
        act: What was refused, in a few words (``"a put"``, ``"an inject"``).
        deeper: True when the place is in a net inside the net the body's token
            carries, ``net`` that inner net and ``place`` its place there.
        around: When the program or the runner wrote at a net inside an encapsulated net,
            that encapsulated net, named as ``net`` is; ``None`` otherwise. ``place`` is
            then ``None`` for the loading of a marking or a saved form, which
            writes every place.
    """

    # The nets the message names, the net and the net around it, kept by the refusals
    # the library raises (``_Refusals``) for the protocol runner to name its own way.
    _nets: tuple = ()

    def __init__(
        self, net: str, place: Any, act: str, deeper: bool = False, around: Optional[str] = None,
    ):
        self.net = net
        self.place = place
        self.act = act
        self.deeper = deeper
        self.around = around
        super().__init__(_Refusals.encapsulated_net_words(
            _Refusals.library_words(net), place, act, deeper,
            None if around is None else _Refusals.library_words(around),
        ))


class UndeclaredReachError(PetritypeError, ValueError):
    """A body's change to a place of a net its token carries that the reach of the
    arc which took the token does not name (``InputArc.reaches``, ``Arcs.reach``):
    a put, a take or a removal through ``NestedNets``, or the runtime's ``Extend``
    or ``SetTokens``, at a port of an encapsulated net or at any place of an exposed
    one (``EncapsulatedNets.ensure_tokens``). It fails the firing, even if the body
    caught it, as a body's refused write does. So the arc's reach, which the
    drawing shows, names every place its body changes.

    Attributes:
        net: The net the token carries, as for ``EncapsulatedNetError``.
        place: The place, by its name in that net.
        act: What was refused, in a few words (``"a put"``).
        transition: The transition whose firing's body made the change.
        arc: The input arc that took the token, whose reach does not name the place.
    """

    _nets: tuple = ()  # as for ``EncapsulatedNetError``

    def __init__(self, net: str, place: Any, act: str, transition: str, arc: str):
        self.net = net
        self.place = place
        self.act = act
        self.transition = transition
        self.arc = arc
        super().__init__(_Refusals.undeclared_reach_words(_Refusals.library_words(net)[0], place, act, transition, arc))


class HeldByBodyError(PetritypeError, ValueError):
    """A body of the net around a net asked to work one of its knobs, or to fire
    one of its transitions by name, while it held the net (``EncapsulatedNets``):
    setting a parameter (``NetParams.set``, ``NestedNets.set_param``), the
    runtime's ``SetParam``, ``SwitchOn``, ``SwitchOff`` and ``Fire``,
    ``NetOperations.switch_on`` and ``switch_off``, or, found when the body returns,
    a change it made past the library to a parameter's value, a stepping rule or a
    transition (``EncapsulatedNets.record``). Refused on every net a body holds, exposed or encapsulated. Also a
    body's whole-state act (``NetJson.import_marking``, ``NetJson.load_into``) on a
    net it holds or a net inside one. The program, its drivers and the runner keep
    all of them on every net. A body of the same tree meets ``ReadOnlyError`` first on
    every net it does not hold (``EncapsulatedNets.ensure_body_may_change``).

    A body is also refused three acts on a net it holds or a net
    inside one: draining its events (``drain_events``), moving its tie-break cursor
    without firing it (``default_transition_selector`` called directly,
    ``forget_cursors``), and a control of it (``apply_control``, a command marked
    ``by_control``). And a load is refused to everyone while a firing of the net or
    of a net inside it is reserved or in flight (``holder`` ``"in_flight"``), since
    the firing lands in the marking loaded (one of the net around a subnet on one of
    its ports holds the subnet still: ``SubnetHeldError``);
    so is a take, a removal, a replacement or a set of a place's tokens that would send
    away a token whose net has one, in it or in a net inside it, since the firing
    lands in the tree it began in (``NetClocks.ensure_may_leave``), a body's take or
    removal from a net it holds included, which fails its firing. The
    program, its drivers and a body of another tree are refused a control of a net
    while a body holds it, until the firing lands (``EncapsulatedNets.ensure_press``).

    A body that took or read the token that carries a net is
    refused a firing, a step or a turn of it, or of a net inside it
    (``EncapsulatedNets.ensure_not_driven``), and a body that only read the token
    any write there (``EncapsulatedNets.ensure_not_read``). And while a firing reads a
    token, until it lands (``HeldTokens``), the program, its drivers and a body of
    another tree are refused its removal or replacement, a write into or a run of a net it
    carries, or of a net inside one, the same while a body has such a token taken;
    ``holder`` is ``"other"``, and the message names the firing by its id and
    transition, every firing that holds such a net (``NetOperations.net_held_by``),
    a firing of the net around a subnet at a port among them. A firing by name of a
    transition that fits only tokens being read is ``TokensBeingReadError``.

    Attributes:
        net: The net, as for ``EncapsulatedNetError``.
        act: What was refused, in a few words (``"setting parameter 'speed'"``).
        holder: ``"body"``, ``"inside"``, ``"other"`` (``EncapsulatedNets.standing``), or
            ``"in_flight"`` for an act under a firing reserved or in flight.
    """

    _nets: tuple = ()  # as for ``EncapsulatedNetError``
    # Who holds the net, as a function of how a net is named, when the words name one
    # (``_Refusals.held_by_body``).
    _who_of: Optional[Callable[[Callable[["Net"], str]], str]] = None
    # A refusal to remove or replace a token a firing reads, or an abandoned function
    # keeps (``HeldTokens.ensure_free``), which the wire answers ``tokens_being_read``.
    _token_in_use: bool = False
    # A refusal to send away a token whose net has a firing reserved or in flight
    # (``NetClocks.ensure_may_leave``), which the wire answers ``carrier_busy``.
    _carrier_busy: bool = False

    def __init__(
        self, net: str, act: str, holder: str = "body", whole_state: bool = False,
        why: Optional[str] = None, who: Optional[str] = None,
    ):
        self.net = net
        self.act = act
        self.holder = holder
        self.whole_state = whole_state
        self._why = why
        self._who = who
        super().__init__(_Refusals.held_by_body_words(
            _Refusals.library_words(net)[0], act, holder, whole_state, why, who,
        ))


class OutrankedError(PetritypeError, ValueError):
    """A firing by name, or a control's press, of a transition that is enabled but
    not firable: a transition of higher priority in its net is
    firable or has a firing in flight (``Firable``). ``NetOperations.fire`` naming it,
    the runtime's ``Fire`` and the protocol runner's ``press`` refuse it; on the wire
    its code is ``outranked``.

    Attributes:
        transition: The transition named.
        act: What was refused, in a few words (``"firing 'Turn Green' by name"``).
        why: What outranks it, in words.
    """

    def __init__(self, transition: str, act: str, why: str):
        self.transition = transition
        self.act = act
        self.why = why
        super().__init__(
            f"{act} is refused: transition {transition!r} is outranked, since {why}; a priority holds the "
            f"transitions of lower priority in its net back"
        )


class UnknownTransitionError(PetritypeError, LookupError):
    """A ``fire`` naming a transition the net does not have (``NetOperations.fire``,
    the runtime's ``Fire``). Nothing changed.

    Attributes:
        transition: The name given.
        act: What was refused, in a few words.
    """

    def __init__(self, transition: str, act: str):
        self.transition = transition
        self.act = act
        super().__init__(f"{act} is refused: the net has no transition {transition!r}")


class NetHeldError(PetritypeError, RuntimeError):
    """A launch in a net held still (``Firable``): a firable transition of a net
    around it waits for a token in use, and the token that carries this net, or a net
    it is inside, is of its binding or one a reset arc's filter over all would be
    handed; so it launches nothing until that transition has its turn, is no longer
    firable or waits only for firings reserved. A ``fire`` or a ``step`` of the net,
    and a run of it as it starts, are refused. Nothing changed.

    Attributes:
        act: What was refused, in a few words.
        transition: The transition of the net around that waits.
        around: That net, by the template that built it, or ``#`` and its ``net_id``.
    """

    _nets: tuple = ()  # the net around, kept so that the protocol runner names it as it addresses it

    def __init__(self, act: str, transition: str, around: str):
        self.act = act
        self.transition = transition
        self.around = around
        super().__init__(_Refusals.net_held_words(act, transition, _Refusals.library_words(around)[0]))


class NotEnabledError(PetritypeError, ValueError):
    """A ``fire`` naming a transition that is not enabled. ``why``
    says which, where one reason is plain: ``"switched off"``, ``"its
    auto-concurrency, N, is reached"``, a place's limit that holds it back
    (``PlaceLimits.why_held_back``), ``"no room in place 'Out': ..."`` or
    ``"place 'Stock' keeps 2: ..."``, or ``"no binding"``, which a shortage of
    tokens is told as even where a limit holds it back too. Nothing changed.

    Attributes:
        transition: The transition named.
        act: What was refused, in a few words.
        why: Why it is not enabled, in a few words, or ``None``.
    """

    def __init__(self, transition: str, act: str, why: Optional[str] = None):
        self.transition = transition
        self.act = act
        self.why = why
        reason = "" if why is None else f": {why}"
        super().__init__(f"{act} is refused: transition {transition!r} is not enabled{reason}")


class PlaceFullError(PetritypeError, ValueError):
    """A write from outside a firing that would take a place over its capacity
    (``Place.capacity``), counted as the place counts what it holds
    (``PlaceLimits``): a put, an ``Extend`` or an inject, a ``SetTokens``, a load,
    or a body's write into a net its token carries, which fails its firing.
    Refused whole: nothing changed.

    Attributes:
        act: What was refused, in a few words.
        place: The place, as the write named it (a ``Port`` pair for a port).
        capacity: The place's capacity.
        held: What it holds now: the tokens present, and what firings reserved or
            in flight hold there.
        present: The tokens present.
        adding: How many the write would add.
    """

    def __init__(self, act: str, place: Any, capacity: int, held: int, present: int, adding: int):
        self.act = act
        self.place = place
        self.capacity = capacity
        self.held = held
        self.present = present
        self.adding = adding
        firings = held - present
        by_firings = "" if firings <= 0 else f", {firings} of them held by firings reserved or in flight"
        super().__init__(
            f"{act} is refused: {_place_words(place)} has a capacity of {capacity} and holds {held}{by_firings}, "
            f"so it has room for {max(capacity - held, 0)} and not for {adding}"
        )


class BelowMinimumError(PetritypeError, ValueError):
    """A write from outside a firing that would leave fewer tokens in a place than
    before and fewer than its minimum (``Place.minimum``): a removal, a take, a
    ``SetTokens`` that clears or replaces its tokens; or the writes of a body into a
    net its token carries, judged on the whole as its firing lands, which fail the
    firing. Refused whole: nothing changed.

    Attributes:
        act: What was refused, in a few words.
        place: The place, as the write named it (a ``Port`` pair for a port).
        minimum: The place's minimum.
        present: The tokens present.
        left: How many the write would leave.
        why: What follows, for a body's writes: when they are judged.
    """

    def __init__(self, act: str, place: Any, minimum: int, present: int, left: int, why: Optional[str] = None):
        self.act = act
        self.place = place
        self.minimum = minimum
        self.present = present
        self.left = left
        self.why = why
        super().__init__(
            f"{act} is refused: {_place_words(place)} keeps {minimum}, and it would be left with {left} of the "
            f"{present} present" + ("" if why is None else f". {why}")
        )


class NotDueError(PetritypeError, ValueError):
    """A firing by name, or a control's press, of a timed transition
    (``Transition.timing``) that is enabled and not yet due: the clock its net goes
    by has not reached the instant its timing answered (``TimedTransitions``).
    Refused after a transition that is not enabled and before one that is
    outranked. Nothing changed.

    Attributes:
        act: What was refused, in a few words.
        net: The net, by the template that built it, or ``#`` and its ``net_id``.
        transition: The transition named.
        due: The instant it is due, on the net's clock.
    """

    _nets: tuple = ()  # the net, kept so that the protocol runner names it as it addresses it

    def __init__(self, act: str, net: str, transition: str, due: datetime.datetime):
        self.act = act
        self.net = net
        self.transition = transition
        self.due = due
        super().__init__(
            f"{act} is refused: transition {transition!r} of {_Refusals.library_words(net)[0]} is not yet due; it "
            f"is due at {ClockStates.words(due)}"
        )


class TokensBeingReadError(PetritypeError, ValueError):
    """A ``fire`` naming a transition that is enabled and firable but waits for a
    free token: each binding it has takes a token that a firing in
    flight reads, or that the abandoned function of a failed firing was handed
    (``HeldTokens``); for a reset arc whose filter is handed the tokens, any token
    the other arcs leave counts. Readers share, takers are alone. It names the
    first token in use (``HeldTokens.in_use``). Nothing changed.

    Attributes:
        transition: The transition named.
        act: What was refused, in a few words.
        holder: The transition of the firing that holds the token.
        firing: That firing's id.
    """

    def __init__(self, transition: str, act: str, holder: str, firing: Optional[int], who: str, why: str):
        self.transition = transition
        self.act = act
        self.holder = holder
        self.firing = firing
        super().__init__(f"{act} is refused: transition {transition!r} waits for a free token: {who}, and {why}")


class CarrierBusyError(PetritypeError, ValueError):
    """A ``fire`` naming a transition that is enabled and firable but waits for a
    free token: each binding it has takes or reads a token that
    carries a net with a firing in flight, at any depth, or takes one that carries a
    net with a firing reserved, at any depth, by an arc that does not pass on every
    token it takes (``HeldTokens``); for a reset arc whose filter is handed the
    tokens, any token the other arcs leave counts, and so does one at its places
    left out of what a filter over all is handed, where that changes its answer. It
    names the first token in use (``HeldTokens.in_use``). Nothing changed.

    Attributes:
        transition: The transition named.
        act: What was refused, in a few words.
        holder: The transition of the firing in flight, or reserved, in the carried net.
    """

    def __init__(self, transition: str, act: str, holder: str, who: str, why: str):
        self.transition = transition
        self.act = act
        self.holder = holder
        super().__init__(f"{act} is refused: transition {transition!r} waits for a free token: {who}, and {why}")


class WaitingForThreadError(PetritypeError, RuntimeError):
    """A ``fire`` naming a transition whose body needs a thread when the net's
    capacity in threads is reached (``BodyThreads``), or when the
    system refused a thread while a body of the net was in flight. Nothing changed;
    asked again once a body has returned, it may launch.

    Attributes:
        transition: The transition named.
        act: What was refused, in a few words.
        cap: The capacity in threads the call stated.
        in_use: The capacity its bodies in flight on threads use, exactly.
    """

    def __init__(self, transition: str, act: str, cap: int, in_use: Fraction, refused: bool = False):
        self.transition = transition
        self.act = act
        self.cap = cap
        self.in_use = in_use
        said = f"{in_use.numerator}" if in_use.denominator == 1 else f"{in_use.numerator}/{in_use.denominator}"
        how = (
            "the system refused a thread while a body of the net is in flight on one"
            if refused else f"{said} of the cap of {cap} threads is in use"
        )
        super().__init__(
            f"{act} is refused: transition {transition!r} waits for a thread, since {how}; a body that returns "
            f"frees its share"
        )


class NotReservedError(PetritypeError, LookupError):
    """A launch or a cancel (``NetOperations.launch`` and ``cancel``, the runtime's
    ``Launch`` and ``Cancel``, a ``launch`` or ``cancel`` control's press) naming a
    transition that has no firing reserved or does not wait for its launch
    (``Transition.waits_for_launch``), or a firing that is not reserved: none has that
    id, or it has launched or ended, or is between tries (``Retries``), which
    launches when its next try is due. Nothing changed; on the wire its code is
    ``not_reserved``.

    Attributes:
        act: What was refused, in a few words (``"launching 'Approve'"``).
        net: The net, by the template that built it, or ``#`` and its ``net_id``.
        transition: The transition named, ``None`` when a firing was named.
        firing: The firing named, ``None`` when a transition was named.
        waits: Whether the transition named waits for its launch; ``True`` when a
            firing was named.
        cancel: Whether a cancel was refused, rather than a launch.
    """

    _nets: tuple = ()  # the net, kept so that the protocol runner names it as it addresses it

    def __init__(
        self, act: str, net: str, transition: Optional[str] = None, firing: Optional[int] = None, waits: bool = True,
        cancel: bool = False, *, _between: Optional[datetime.datetime] = None,
    ):
        self.act = act
        self.net = net
        self.transition = transition
        self.firing = firing
        self.waits = waits
        self.cancel = cancel
        # The instant the next try of the firing named is due, where it is between tries.
        self._between = _between
        super().__init__(
            _Refusals.not_reserved_words(
                act, _Refusals.library_words(net)[0], transition, firing, waits, cancel, _between,
            ),
        )


class ClockNotSimulatedError(PetritypeError, RuntimeError):
    """A move of a real clock (``NetOperations.advance``) or a change of its rate
    (``NetOperations.set_clock_rate``): a real clock follows the time of day of its
    source, and only a simulated clock (``Clock.simulated``) is moved or has a rate.
    Nothing changed; on the wire its code is ``clock_not_simulated``.

    Attributes:
        act: What was refused, in a few words (``"advancing the clock"``).
    """

    def __init__(self, act: str):
        self.act = act
        super().__init__(
            f"{act} is refused: the clock is real, following the time of day of its source; only a simulated "
            f"clock is moved and has a rate"
        )


class DueFirstError(PetritypeError, RuntimeError):
    """``NetOperations.advance`` on a clock that stands still (a simulated clock at rate
    0) while something due has not happened, or past the next time something is due:
    on a clock that stands still nothing is late, so the clock goes no further than
    the next due time, and on from there once what is due there has happened. What
    can be due, in the net or any net inside it, is a timed transition
    (``Transition.timing``), which has happened once it has been chosen to fire or
    has stopped being enabled; the recheck of a transition that reads external
    state (``ExternalState.recheck_every``), which happens when the transition is
    asked again, at its net's next choice or reading; and the net-time deadline of a
    firing in flight (``Transition.net_time_deadline``), which has happened once the
    firing has landed or failed. Nothing changed; on the wire its code is
    ``due_first``.

    Attributes:
        act: What was refused, in a few words.
        net: The net it is due in, by the template that built it, or ``#`` and its
            ``net_id``.
        transition: The transition that is due to fire or to be asked again.
        due: The instant it is due, on the net's clock.

    Its message says whether the clock reads that instant already.
    """

    _nets: tuple = ()  # the net, kept so that the protocol runner names it as it addresses it

    def __init__(
        self, act: str, net: str, transition: str, due: datetime.datetime, *, _reached: bool = False,
        _what: Literal["due", "recheck", "deadline", "try"] = "recheck", _firing: Optional[int] = None,
    ):
        self.act = act
        self.net = net
        self.transition = transition
        self.due = due
        # Whether the clock reads ``due`` already, what is due not yet happened, or
        # ``due`` comes before the instant asked; and what is due, a timed transition's
        # firing, a recheck or the net-time deadline of firing ``_firing``: the message
        # says which.
        self._reached = _reached
        self._what = _what
        self._firing = _firing
        super().__init__(
            _Refusals.due_first_words(act, _Refusals.library_words(net)[0], transition, due, _reached, _what, _firing)
        )


class ReadOnlyError(PetritypeError, RuntimeError):
    """A guard, a priority, a key function, a transition selector or a control's
    function asked to change a net (``Questions``): to put, take or replace tokens, to
    set a parameter, or to load a marking or a saved form. The library calls these to
    decide what fires, so each answers a question and changes no net, its own or any
    other, exposed or encapsulated, at a port or anywhere else. Whatever the library
    was doing when it asked fails with this error, also when the function caught it.

    A placement function is refused the same, with a reason of its own: it
    is handed what the body returned and nothing else, and its firing fails as for a
    body that raised (``ResultsByArc.placed``).

    A body is refused the same, and any other act that changes a net
    (``EncapsulatedNets.ensure_body_may_change``): every act once its firing has ended
    without landing, its function abandoned (``AbandonedFunctions``); and every act on
    a net of the tree its own net is in but a net a token its firing took carries, its
    firing failing with this error, also when the body caught it. A body hands a result
    on through an output arc, or a port of a net its firing took. Reading such a net
    is refused it too, with ``NotCarriedError``.

    Attributes:
        asked: The function that was running, in a few words (``"the guard of
            transition 'Board'"``, ``"the body of transition 'Board'"``).
        net: The net, as for ``EncapsulatedNetError``.
        act: What was refused, in a few words (``"a put at place 'Door'"``).
    """

    _nets: tuple = ()  # as for ``EncapsulatedNetError``

    def __init__(self, asked: str, net: str, act: str, why: Optional[str] = None):
        self.asked = asked
        self.net = net
        self.act = act
        self._why = why
        super().__init__(_Refusals.read_only_words(asked, _Refusals.library_words(net)[0], act, why))


class NotCarriedError(PetritypeError, RuntimeError):
    """A body asked to read a net of the tree its own net is in, or of the tree of a
    body whose call launched its firing, that its firing does not carry
    (``EncapsulatedNets.ensure_body_may_read``). A body reads only a net a token its
    firing took or read carries, a net inside one, and a net of another tree: one it
    built, or one no place holds. It is handed its tokens through its arcs, its
    parameters by name and its firing by ``firing``. Its firing fails with this
    error, also when the body caught it, as for a change it may not make
    (``ReadOnlyError``).

    Every reading the library offers as a function or a method is judged: the marking
    and a place's tokens, what is enabled and why not, firings in flight and holders,
    counts, outranking, events, a saved form, a copy or a drawing of the net, a
    search of the nets inside. Python cannot refuse a plain attribute of a net object
    (``net.places``, ``net.params``), nor judge a thread the body starts itself, which
    carries no record of the firing.

    A placement function reads no net at all, a net in what the body
    returned included, and is refused every such reading with this error, a reason of
    its own given (``ResultsByArc.placed``).

    Attributes:
        asked: The function that asked, in a few words (``"the body of transition
            'Board'"``, ``"the placement function of transition 'Board'"``).
        net: The net, as for ``EncapsulatedNetError``.
        act: What was refused, in a few words (``"reading the marking"``).
    """

    _nets: tuple = ()  # as for ``EncapsulatedNetError``

    def __init__(self, asked: str, net: str, act: str, why: Optional[str] = None):
        self.asked = asked
        self.net = net
        self.act = act
        self._why = why
        super().__init__(_Refusals.not_carried_words(asked, _Refusals.library_words(net)[0], act, why))


class _Refusals:
    """The refusals that name a net (``EncapsulatedNetError``, ``UndeclaredReachError``,
    ``HeldByBodyError``, ``ReadOnlyError``, ``NotCarriedError``) and their sentences, with each net named as
    the caller names it. The library names a net ``net`` and its label
    (``EncapsulatedNets.label``). The protocol runner names it as its requests address
    it, through ``words``, from the nets a refusal keeps when the library raises it
    (``encapsulated_net``, ``undeclared_reach``, ``held_by_body``, ``read_only``, ``not_carried``), and keeps
    on the ``Failed`` of a firing it failed (``keep_on``). One sentence serves both, so
    the two cannot drift apart."""

    @staticmethod
    def encapsulated_net(
        net: "Net", place: Any, act: str, deeper: bool = False, around: Optional["Net"] = None,
    ) -> EncapsulatedNetError:
        """The ``EncapsulatedNetError`` the rule raises, keeping the net and the net around it."""
        refusal = EncapsulatedNetError(
            EncapsulatedNets.label(net), place, act, deeper, None if around is None else EncapsulatedNets.label(around),
        )
        refusal._nets = (net, around)
        return refusal

    @staticmethod
    def undeclared_reach(net: "Net", place: Any, act: str, transition: str, arc: str) -> UndeclaredReachError:
        """The ``UndeclaredReachError`` a body meets, keeping the net."""
        refusal = UndeclaredReachError(EncapsulatedNets.label(net), place, act, transition, arc)
        refusal._nets = (net,)
        return refusal

    @staticmethod
    def undeclared_reach_words(net: str, place: Any, act: str, transition: str, arc: str) -> str:
        """``UndeclaredReachError``'s sentence, ``net`` as first named, with the
        entry to name: the place alone for a put, which lets the body put any number
        there, and with what the body removes for a change that removes."""
        if act in ("a take", "a removal", "a Remove"):
            entry = f"Arcs.reach({place!r}, removes_at_most=\"any\")"
        elif act in ("a SetTokens", "a replacement", "a Replace"):
            entry = f"Arcs.reach({place!r}, at_most=\"any\", removes_at_most=\"any\")"
        else:
            entry = repr(place)
        return (
            f"{act} at {_place_words(place)} of {net} is refused: input arc {arc!r} of transition {transition!r}, "
            f"which hands the body this net, does not name the place in its reaches, and a body changes only the "
            f"places its arc reaches. Name it in the arc's reaches, reaches=({entry},), beside any it names already."
        )

    @staticmethod
    def held_by_body(
        net: "Net", act: str, holder: str = "body", whole_state: bool = False,
        why: Optional[str] = None, who: Union[None, str, Callable[[Callable[["Net"], str]], str]] = None,
    ) -> HeldByBodyError:
        """The ``HeldByBodyError`` the rule raises, keeping the net, and ``who`` when it
        is a function of how a net is named, so that a caller names the nets it names
        as it names them (``words``)."""
        named = who(lambda each: _Refusals.library_words(EncapsulatedNets.label(each))[0]) if callable(who) else who
        refusal = HeldByBodyError(EncapsulatedNets.label(net), act, holder, whole_state, why, named)
        refusal._nets = (net,)
        if callable(who):
            refusal._who_of = who
        return refusal

    @staticmethod
    def read_only(asked: str, net: "Net", act: str, why: Optional[str] = None) -> ReadOnlyError:
        """The ``ReadOnlyError`` a question or a body meets, keeping the net."""
        refusal = ReadOnlyError(asked, EncapsulatedNets.label(net), act, why)
        refusal._nets = (net,)
        return refusal

    @staticmethod
    def not_carried(asked: str, net: "Net", act: str, why: Optional[str] = None) -> NotCarriedError:
        """The ``NotCarriedError`` a body or a placement function meets,
        keeping the net."""
        refusal = NotCarriedError(asked, EncapsulatedNets.label(net), act, why)
        refusal._nets = (net,)
        return refusal

    @staticmethod
    def not_reserved(
        net: "Net", act: str, transition: Optional[str] = None, firing: Optional[int] = None, waits: bool = True,
        cancel: bool = False, between: Optional[datetime.datetime] = None,
    ) -> "NotReservedError":
        """The ``NotReservedError`` a launch or a cancel meets, keeping the net; ``between``
        the instant the next try of a firing between tries is due."""
        refusal = NotReservedError(act, EncapsulatedNets.label(net), transition, firing, waits, cancel, _between=between)
        refusal._nets = (net,)
        return refusal

    @staticmethod
    def net_held(act: str, transition: str, around: "Net") -> "NetHeldError":
        """The ``NetHeldError`` a launch in a net held still meets, keeping the net around."""
        refusal = NetHeldError(act, transition, EncapsulatedNets.label(around))
        refusal._nets = (around,)
        return refusal

    @staticmethod
    def subnet_held_words(
        act: Optional[str], net: str, place: str, transition: str, reserved: bool, inside: bool,
    ) -> str:
        """``SubnetHeldError``'s sentence: ``act`` on ``net``, named as first named,
        refused since the subnet of ``place``, the net or one it is ``inside``, is
        held still; the bare reason without an ``act``."""
        state = "has a firing reserved" if reserved else "is in flight"
        held = (
            f"the subnet of {place!r}{', which it is inside,' if inside else ''} is held still while "
            f"{transition!r}, which has an arc on one of its ports, {state}"
        )
        return held if act is None else f"{act} on {net} is refused: {held}"

    @staticmethod
    def subnet_held(
        net: "Net", act: str, place: str, transition: str, reserved: bool, inside: bool,
    ) -> "SubnetHeldError":
        """The ``SubnetHeldError`` the rule raises, keeping the net."""
        refusal = SubnetHeldError(place, transition, reserved, act, EncapsulatedNets.label(net), inside)
        refusal._nets = (net,)
        return refusal

    @staticmethod
    def net_held_words(act: str, transition: str, around: str) -> str:
        """``NetHeldError``'s sentence, the net ``around`` named as first named."""
        return (
            f"{act} is refused: the net is held still, since transition {transition!r} of {around} is firable "
            f"and waits; it launches nothing until that transition has its turn in its net, is no longer firable "
            f"or waits only for firings reserved"
        )

    @staticmethod
    def not_reserved_words(
        act: str, net: str, transition: Optional[str], firing: Optional[int], waits: bool, cancel: bool = False,
        between: Optional[datetime.datetime] = None,
    ) -> str:
        """``NotReservedError``'s sentence, ``net`` named as first named."""
        does = "a cancel cancels a firing that waits for its launch" if cancel else (
            "a launch launches a firing that waits for it"
        )
        if transition is None and between is not None:
            return (
                f"{act} is refused: firing {firing} of {net} is between tries, its next try due at "
                f"{ClockStates.words(between)}; it launches then, not on request"
            )
        if transition is None:
            return f"{act} is refused: firing {firing} of {net} is not reserved; {does}"
        if not waits:
            return (
                f"{act} is refused: transition {transition!r} of {net} does not wait for its launch; its firings "
                f"launch as they are chosen"
            )
        return f"{act} is refused: transition {transition!r} of {net} has no firing reserved; {does}"

    @staticmethod
    def due_first(
        net: "Net", act: str, transition: str, due: datetime.datetime, reached: bool,
        what: Literal["due", "recheck", "deadline", "try"] = "recheck", firing: Optional[int] = None,
    ) -> "DueFirstError":
        """The ``DueFirstError`` an ``advance`` meets, keeping the net the transition is due in."""
        refusal = DueFirstError(
            act, EncapsulatedNets.label(net), transition, due, _reached=reached, _what=what, _firing=firing,
        )
        refusal._nets = (net,)
        return refusal

    @staticmethod
    def due_first_words(
        act: str, net: str, transition: str, due: datetime.datetime, reached: bool,
        what: Literal["due", "recheck", "deadline", "try"] = "recheck", firing: Optional[int] = None,
    ) -> str:
        """``DueFirstError``'s sentence, ``net`` named as first named."""
        when = ClockStates.words(due)
        if what == "try":
            whose = f"the clock stands still and firing {firing} of transition {transition!r} of {net} is due to try again"
            if reached:
                return (
                    f"{act} is refused: {whose} at {when}, the clock's reading, and has not; a catch-up, a wait, a "
                    f"step or a fire of the net launches its try"
                )
            return f"{act} is refused: {whose} at {when}, before that; advance to {when} first"
        if what == "deadline":
            whose = f"the clock stands still and firing {firing} of transition {transition!r} of {net} must land by"
            if reached:
                return (
                    f"{act} is refused: {whose} {when}, the clock's reading, and has not ended; a catch-up, a wait, a "
                    f"step or a fire of the net ends it"
                )
            return f"{act} is refused: {whose} {when}, before that; advance to {when} first"
        fires = what == "due"
        doing = "to fire" if fires else "to be asked again"
        if reached:
            done = "been chosen" if fires else "been"
            return (
                f"{act} is refused: the clock stands still and transition {transition!r} of {net} is due {doing} at "
                f"{when}, the clock's reading, and has not {done}; step or fire the net first"
            )
        return (
            f"{act} is refused: the clock stands still and transition {transition!r} of {net} is due {doing} at "
            f"{when}, before that; advance to {when} first, and step or fire the net"
        )

    @staticmethod
    def keeping(error: BaseException) -> bool:
        """Whether ``error`` is a refusal the library raised, which keeps its nets."""
        return (
            isinstance(error, (EncapsulatedNetError, UndeclaredReachError, HeldByBodyError, ReadOnlyError, NotCarriedError))
            and bool(error._nets)
        )

    @staticmethod
    def keep_on(failed: Failed, exception: BaseException) -> Failed:
        """``failed``, keeping the refusal ``exception`` when it is one the library
        raised: a twin of it, made anew, so that no traceback of the body is kept
        with the event. A private attribute, no field (``Failed``)."""
        if not _Refusals.keeping(exception):
            return failed
        if isinstance(exception, EncapsulatedNetError):
            net, around = exception._nets
            twin = _Refusals.encapsulated_net(net, exception.place, exception.act, exception.deeper, around)
        elif isinstance(exception, UndeclaredReachError):
            twin = _Refusals.undeclared_reach(
                exception._nets[0], exception.place, exception.act, exception.transition, exception.arc,
            )
        elif isinstance(exception, SubnetHeldError):
            twin = _Refusals.subnet_held(
                exception._nets[0], exception.act, exception.place, exception.transition_name, exception.reserved,
                exception._inside,
            )
        elif isinstance(exception, HeldByBodyError):
            twin = _Refusals.held_by_body(
                exception._nets[0], exception.act, exception.holder, exception.whole_state, exception._why,
                exception._who if exception._who_of is None else exception._who_of,
            )
        elif isinstance(exception, NotCarriedError):
            twin = _Refusals.not_carried(exception.asked, exception._nets[0], exception.act, exception._why)
        else:
            twin = _Refusals.read_only(exception.asked, exception._nets[0], exception.act, exception._why)
        object.__setattr__(failed, "_refusal", twin)
        return failed

    @staticmethod
    def kept_on(failed: Failed) -> Optional[PetritypeError]:
        """The refusal ``keep_on`` kept on ``failed``, if any."""
        return getattr(failed, "_refusal", None)

    @staticmethod
    def library_words(label: str) -> tuple[str, str]:
        """A net as the library's message names it, first and again after that."""
        return f"net {label!r}", repr(label)

    @staticmethod
    def encapsulated_net_words(
        net: tuple[str, str], place: Any, act: str, deeper: bool, around: Optional[tuple[str, str]],
    ) -> str:
        """``EncapsulatedNetError``'s sentence, ``net`` and ``around`` each named as first
        named and as named again after that."""
        first, again = net
        if around is not None and place is None:
            return (
                f"{act} into {first} is refused: the net is inside {around[0]}, which is encapsulated, and "
                f"loading replaces the tokens of every place of {again}, so from outside {around[1]} it is "
                f"not done. Load {around[1]} as a whole, which loads the nets inside it, or declare {around[1]} exposed."
            )
        if around is not None:
            return (
                f"{act} at {_place_words(place)} of {first} is refused: the net is inside {around[0]}, "
                f"which is encapsulated, so from outside {around[1]} nothing inside it is written. Put the token at a "
                f"port of {around[1]} and let one of its transitions carry it in, or declare {around[1]} exposed."
            )
        if deeper:
            return (
                f"{act} at {_place_words(place)} of {first} is refused: the net is inside the net the body's "
                f"token carries, and a body writes only in the net its own token carries, exposed or not. Put "
                f"the token at a place of that net, and let a transition of that net move it on."
            )
        return (
            f"{act} at {_place_words(place)} of {first} is refused: the net is encapsulated, so from outside "
            f"it only its ports may be written. To make it land, {_PUT_IT_RIGHT}."
        )

    @staticmethod
    def held_by_body_words(
        net: str, act: str, holder: str, whole_state: bool, why: Optional[str], who: Optional[str],
    ) -> str:
        """``HeldByBodyError``'s sentence, ``net`` as named."""
        if who is None:
            who = {
                "body": "a body of the net around it holds the net",
                "inside": "the net is inside a net that the running body holds",
                "other": "a body holds the net until its firing lands",
                "in_flight": "a firing is in flight there until it lands",
            }[holder]
        if why is not None:
            what = why
        elif whole_state:
            what = (
                "loading replaces the tokens of every place, so it stays with the program and the runner, "
                "between firings. Load the net before the firing or after it has landed."
            )
        else:
            what = (
                "its parameters, switches, tie-break, stepping rules, selector and firing by name stay with "
                "the program and the runner. Make the change from the program or the runner, between "
                "firings, or give the net a transition of its own that makes it."
            )
        return f"{act} on {net} is refused: {who}, and {what}"

    @staticmethod
    def read_only_words(asked: str, net: str, act: str, why: Optional[str] = None) -> str:
        """``ReadOnlyError``'s sentence, ``net`` as named; ``why`` in place of a
        question's reason."""
        if why is not None:
            return f"{act} on {net} is refused: {asked} asked for it, and {why}"
        return (
            f"{act} on {net} is refused: {asked} asked for it, and a guard, a priority, a timing, a key "
            f"function and a selector change no net. The library calls them to decide what fires and when, and "
            f"what it decides must still hold when it acts. Make the change in a transition's body, or from the "
            f"program between firings."
        )

    @staticmethod
    def not_carried_words(asked: str, net: str, act: str, why: Optional[str] = None) -> str:
        """``NotCarriedError``'s sentence, ``net`` as named; ``why`` in place of a
        body's reason."""
        return f"{act} of {net} is refused: {asked} asked for it, and {_CARRIED_WHY if why is None else why}"

    @staticmethod
    def words(
        error: BaseException, name: Callable[["Net", bool], tuple[str, str]], act: Optional[str] = None,
    ) -> Optional[str]:
        """The message of ``error`` with each net it names named by ``name``, and with
        ``act`` for what was refused when given; ``None`` unless ``error`` is a
        refusal the library raised, which keeps its nets. ``name(net, around)``
        gives the net as first named and as named again after that, ``around`` true
        for the encapsulated net around the one refused."""
        if isinstance(error, SubnetHeldError) and error._nets:
            return _Refusals.subnet_held_words(
                error.act if act is None else act, name(error._nets[0], False)[0], error.place, error.transition_name,
                error.reserved, error._inside,
            )
        if isinstance(error, NetHeldError) and error._nets:
            return _Refusals.net_held_words(
                error.act if act is None else act, error.transition, name(error._nets[0], False)[0],
            )
        if isinstance(error, DueFirstError) and error._nets:
            return _Refusals.due_first_words(
                error.act if act is None else act, name(error._nets[0], False)[0], error.transition, error.due,
                error._reached, error._what, error._firing,
            )
        if isinstance(error, NotDueError) and error._nets:
            return (
                f"{error.act if act is None else act} is refused: transition {error.transition!r} of "
                f"{name(error._nets[0], False)[0]} is not yet due; it is due at {ClockStates.words(error.due)}"
            )
        if isinstance(error, NotReservedError) and error._nets:
            return _Refusals.not_reserved_words(
                error.act if act is None else act, name(error._nets[0], False)[0], error.transition, error.firing,
                error.waits, error.cancel, error._between,
            )
        if not _Refusals.keeping(error):
            return None
        act = error.act if act is None else act
        if isinstance(error, EncapsulatedNetError):
            net, around = error._nets
            return _Refusals.encapsulated_net_words(
                name(net, False), error.place, act, error.deeper, None if around is None else name(around, True),
            )
        first = name(error._nets[0], False)[0]
        if isinstance(error, UndeclaredReachError):
            return _Refusals.undeclared_reach_words(first, error.place, act, error.transition, error.arc)
        if isinstance(error, HeldByBodyError):
            who = error._who if error._who_of is None else error._who_of(lambda each: name(each, False)[0])
            return _Refusals.held_by_body_words(first, act, error.holder, error.whole_state, error._why, who)
        if isinstance(error, NotCarriedError):
            return _Refusals.not_carried_words(error.asked, first, act, error._why)
        return _Refusals.read_only_words(error.asked, first, act, error._why)


class TransitionFailedError(PetritypeError, RuntimeError):
    """A firing failed: as it launched, in its body, or as it landed, its result
    given by output arc name included (``ResultsByArc``).

    Attributes:
        transition_name: Name of the transition whose firing failed.
        consumed: The tokens the firing took, keyed by argument name: the tokens
            themselves, which are back in their places, each where it was among the
            others by order of arrival.

    The original exception is chained as __cause__. A firing that fails as it lands
    (an output that does not fit its place by its type, the nets a place of nets
    needs or its keys, or a result that cannot be given by output arc name)
    raises this too, with ``landing`` the error it met, which the
    message names; nothing it would have produced lands.

    The body was handed copies of what it took unless their type is frozen
    (``Copies``), so a change it made to a copy before failing is not in the place,
    and what it wrote into a net it took with its token lands only with the firing
    (``BodyWrites``). Putting the tokens back undoes nothing
    else the body did outside the net, a file it wrote say.
    """

    def __init__(self, transition_name: str, consumed: dict, *, landing: Optional[BaseException] = None):
        self.transition_name = transition_name
        self.consumed = consumed
        how = "" if landing is None else (
            f" as it landed ({type(landing).__name__}: {landing}); nothing it produced was deposited, and"
        )
        super().__init__(
            f"Firing of transition '{transition_name}' failed{how or ';'} the tokens it took are back in their "
            f"places. Consumed arguments: {sorted(consumed)}."
        )


class SubnetHeldError(HeldByBodyError, RuntimeError):
    """A subnet, or a net inside one at any depth, is held still while a firing of
    the net around the subnet, reserved or in flight, has an arc other than an
    inhibitor arc on one of its ports (``NestedNets.held_subnets``): from outside,
    through any handle, it is refused a fire, a step, a run, a launch, a cancel, a
    write (at its port through the net around included), a setting, a clock act, a
    control's press, a load and a scope (``NestedNets.subnet_scope``), nothing
    changed, until that firing ends (``EncapsulatedNets.ensure_not_held_at_a_port``).
    A ``HeldByBodyError``, holder ``"other"``, which the wire answers
    ``held_by_firing``.

    Attributes:
        place: The subnet place, of the net around the subnet.
        transition_name: The first transition, in declaration order, with an arc
            other than an inhibitor arc on one of the subnet's ports and a firing in
            flight, else the first with one reserved.
        reserved: Whether that transition's firing is only reserved.
    """

    def __init__(
        self, place: str, transition_name: str, reserved: bool = False, act: Optional[str] = None,
        net: Optional[str] = None, inside: bool = False,
    ):
        self.place = place
        self.transition_name = transition_name
        self.reserved = reserved
        self.net = net or ""
        self.act = act or ""
        self.holder = "other"
        self.whole_state = False
        self._why = None
        self._who = None
        self._inside = inside
        Exception.__init__(self, _Refusals.subnet_held_words(
            act, _Refusals.library_words(net)[0] if net is not None else "", place, transition_name, reserved, inside,
        ))


class TimedOutError(PetritypeError, TimeoutError):
    """A firing ran past its transition's real-time limit (``RealTimeLimits``): the
    cause of the ``TransitionFailedError`` its failure raises, and the error its
    ``Failed``, of kind ``"timed_out"``, names.

    Attributes:
        transition_name: The transition whose firing ran out of time.
        firing: The firing's id.
        limit: The limit, in seconds of real time from the launch.
        abandoned: True when the function still ran and the engine let go of it
            (``AbandonedFunctions``); False when nothing runs on: it returned late,
            an async body was cancelled, or the body had not begun and never runs.
        begun: False when the body had not begun as its firing ended, so it never
            runs (``_Running.begin``); True otherwise, as for an inline body.
    """

    def __init__(
        self, transition_name: str, firing: Optional[int], limit: float, abandoned: bool, cancelled: bool = False,
        begun: bool = True,
    ):
        self.transition_name = transition_name
        self.firing = firing
        self.limit = limit
        self.abandoned = abandoned
        self.begun = begun
        super().__init__(
            f"firing {firing} of transition {transition_name!r} ran past its real_time_limit of {limit:g} s: "
            f"{TimedOutError.still(abandoned, cancelled, begun)}"
        )

    @staticmethod
    def still(abandoned: bool, cancelled: bool, begun: bool = True) -> str:
        """What became of the function of a firing that ran out of time or past its
        deadline, in words."""
        if abandoned:
            return "its function still runs, abandoned, and no net launches beside it until it returns"
        if not begun:
            return "its body had not begun, and never runs"
        if cancelled:
            return "its body was cancelled"
        return "it ended late, and its result is refused"


class DeadlinePassedError(PetritypeError, TimeoutError):
    """A firing had not landed when its net's clock read its net-time deadline
    (``Transition.net_time_deadline``, ``NetTimeDeadlines``): the cause of the
    ``TransitionFailedError`` its failure raises, and the error its ``Failed``, of
    kind ``"deadline_passed"``, names.

    Attributes:
        transition_name: The transition whose firing passed its deadline.
        firing: The firing's id.
        deadline_at: The deadline, on the net's clock.
        abandoned: As for ``TimedOutError``.
        begun: As for ``TimedOutError``; False too where the deadline was the launch.

    Its message says what became of the function, and that it never started where
    the deadline was the launch.
    """

    def __init__(
        self, transition_name: str, firing: Optional[int], deadline_at: datetime.datetime, abandoned: bool,
        cancelled: bool = False, begun: bool = True, *, _started: bool = True,
    ):
        self.transition_name = transition_name
        self.firing = firing
        self.deadline_at = deadline_at
        self.abandoned = abandoned
        self.begun = begun and _started
        still = TimedOutError.still(abandoned, cancelled, begun) if _started else (
            "its deadline was its launch, so its body never started"
        )
        super().__init__(
            f"firing {firing} of transition {transition_name!r} had not landed by its net-time deadline, "
            f"{ClockStates.words(deadline_at)}: {still}"
        )


class FunctionStillRunningError(PetritypeError, RuntimeError):
    """A launch refused while a function the engine abandoned still runs
    (``AbandonedFunctions``): the function of a firing that ran past its real-time
    limit or its net-time deadline, or of a cancelled firing, on a thread that cannot be stopped. Every way of
    launching is refused, in the net the program holds and every net inside it,
    wherever the abandoned firing's transition sits: a firing, a step, a run, the
    runtime's ``Fire``, and the protocol runner's ``step``, ``start`` and a press that
    fires (``function_still_running``). Reading and saving are not.

    Attributes:
        act: What was refused, in a few words (``"a step"``).
        firings: The abandoned functions, each as ``(transition, firing)``.
    """

    def __init__(self, act: str, firings: tuple[tuple[str, int], ...]):
        self.act = act
        self.firings = firings
        named = ", ".join(f"firing {firing} of transition {transition!r}" for transition, firing in firings)
        super().__init__(
            f"{act} is refused: the function of {named}, which the engine abandoned when the firing failed, still "
            f"runs, and neither its net, the nets around it nor the nets inside them launch anything until it returns"
        )


class ThreadUnavailableError(PetritypeError, RuntimeError):
    """A launch refused because no thread could be had for its body.
    A synchronous body runs on a thread unless its transition is
    declared inline, and the thread is had before the firing takes any token
    (``BodyThreads``): a thread the library cannot start refuses the launch. It is an
    error before launch: no token is taken, no firing is recorded, no firing id is
    spent, and a run stops on it. The body is never run inline in its place. Every
    way of launching: a firing, a step, a run, the runtime's ``Fire``, and the
    protocol runner's ``step`` and a press that fires, answered
    ``thread_unavailable``, and a started net, which stops. The error met is the
    cause.

    Attributes:
        transition: The transition whose launch was refused.
    """

    def __init__(self, transition: str, error: BaseException):
        self.transition = transition
        super().__init__(
            f"transition {transition!r} did not launch: no thread could be had for its body "
            f"({type(error).__name__}: {error}), so nothing was taken and no firing was recorded; a body runs on a "
            f"thread of its own unless its transition is declared inline"
        )


class PositionalArgsBaseModel(BaseModel):
    """Base class that allows positional arguments for Pydantic models. A field
    named in ``_keyword_only`` is given by keyword alone: positional arguments
    fill the other fields in order, so adding such a field to a class moves no
    positional argument of its subclasses.

    A type checker does not see this ``__init__``: pydantic tells it that a
    model's constructor takes every field by keyword alone. So each subclass
    declares, under ``if TYPE_CHECKING:``, the constructor it has at runtime:
    its fields in order, then those in ``_keyword_only`` after a ``*``, with
    their defaults (``...`` for a default factory). A subclass with no fields
    of its own declares one too, since a checker makes one for every model
    class. ``tests/test_typed_constructors.py`` keeps each declaration equal to
    the class's fields."""

    _keyword_only: ClassVar[frozenset[str]] = frozenset()

    def __init__(self, *args, **kwargs):
        field_names = [name for name in self.__class__.model_fields if name not in self._keyword_only]
        if len(args) > len(field_names):
            raise TypeError(
                f"{self.__class__.__name__}() takes at most {len(field_names)} positional arguments "
                f"({len(args)} given)"
            )
        # Map positional arguments to field names
        for field_name, arg in zip(field_names, args):
            if field_name in kwargs:
                raise TypeError(
                    f"{self.__class__.__name__}() got multiple values for argument {field_name!r}"
                )
            kwargs[field_name] = arg

        super().__init__(**kwargs)

    model_config = {
        "extra": "forbid"
    }


# The four kinds of key, each by the Python type of its values: a string, a whole
# number, true or false, or a number with a fraction (``Key``).
KeyKind = Union[type[str], type[int], type[bool], type[float]]
KEY_KINDS: tuple[type, ...] = (str, int, bool, float)
_KIND_WORDS = {str: "a string", int: "a whole number", bool: "true or false", float: "a number with a fraction"}


class Key(PositionalArgsBaseModel):
    """A key worked out from each token by a function, with its kind declared
    outright: ``keys={"table": Key(lambda order: order.table, kind=int)}`` on a
    ``Place``. The kind is one of four: ``str``, a string; ``int``, a whole number;
    ``bool``, true or false; ``float``, a number with a fraction.

    A place states a key this way only where nothing else says its kind: a key
    named by a field of the token's type takes the field's annotation
    (``keys=("table",)``), and a function given alone its return annotation
    (``keys={"table": table_of}`` with ``def table_of(order: Order) -> int``).
    A key whose kind cannot be known is refused when the place is built.

    ``optional`` declares a key that may be absent: its function gives ``None``
    for a token that has no value for it. An ``Optional`` field or return
    annotation says the same. Any other key always has a value. A missing key is
    equal to nothing and has no order (``petritype.core.filters``), is left off the
    token's keys, and is no value ``distinct`` lists.

    A value of another kind fails the firing that lands the token, or refuses the
    inject (``petritype.core.keys.Keys``); an ``int`` is taken as its ``float`` for
    a number with a fraction, which must be finite. A key with a fraction is
    compared by order only: a filter that asks for equality is refused on it."""

    _keyword_only: ClassVar[frozenset[str]] = frozenset({"optional"})

    function: Callable[[Any], Any]
    kind: KeyKind
    optional: bool = False

    if TYPE_CHECKING:
        # The constructor as it is at runtime (PositionalArgsBaseModel).
        def __init__(self, function: Callable[[Any], Any], kind: KeyKind, *, optional: bool = False) -> None: ...

    @model_validator(mode="after")
    def _one_of_four(self) -> "Key":
        if self.kind not in KEY_KINDS:
            raise TypeError(f"a key's kind is str, int, bool or float, not {_spelt(self.kind)}")
        return self


def _unwrapped(annotation: Any) -> Any:
    """``annotation`` through ``Annotated``, a ``NewType`` and a type alias."""
    while True:
        if isinstance(annotation, TypeAliasType):
            annotation = annotation.__value__
        elif get_origin(annotation) is Annotated:
            annotation = get_args(annotation)[0]
        elif hasattr(annotation, "__supertype__"):
            annotation = annotation.__supertype__
        else:
            return annotation


def _kind_of(annotation: Any) -> tuple[Optional[type], bool]:
    """The kind of key an annotation says, or ``None``, and whether the key may be
    absent: ``str``, ``int``, ``bool`` or ``float``, through ``Annotated``, a
    ``NewType``, a type alias and a ``Literal`` whose values share one of those
    types; and through ``Optional[...]`` (``X | None``), which says the key may be
    absent. A union of two kinds says none."""
    annotation = _unwrapped(annotation)
    optional = False
    if get_origin(annotation) in (Union, UnionType):
        members = [member for member in get_args(annotation) if member is not type(None)]
        if len(members) != 1 or len(members) == len(get_args(annotation)):
            return None, False
        annotation, optional = _unwrapped(members[0]), True
    if get_origin(annotation) is Literal:
        kinds = {type(value) for value in get_args(annotation) if value is not None}
        optional = optional or None in get_args(annotation)
        kind = kinds.pop() if len(kinds) == 1 and next(iter(kinds)) in KEY_KINDS else None
        return kind, optional
    return (annotation, optional) if annotation in KEY_KINDS else (None, False)


def _declared_keys(keys: Any, token_type: Any, place: Any) -> dict[str, Key]:
    """A place's ``keys`` as given, a sequence of field names or a dict of name to
    function or ``Key``, as the dict of ``Key`` the place keeps, each with its
    kind. ``ValueError`` for a key whose kind cannot be known, and for a field
    named twice: a filter asks for a key by name."""
    if not isinstance(keys, dict):
        if isinstance(keys, str) or not all(isinstance(name, str) for name in keys):
            raise TypeError("keys is a dict of name to function or Key, or a sequence of field names")
        names = list(keys)
        twice = next((name for index, name in enumerate(names) if name in names[:index]), None)
        if twice is not None:
            raise ValueError(
                f"place {place!r} declares the key {twice!r} twice; a filter asks for a key by name, so each key of "
                f"a place has a name of its own"
            )
        keys = {name: name for name in names}
    declared: dict[str, Key] = {}
    for name, given in keys.items():
        _ensure_named(name, f"a key of place {place!r}")
        if isinstance(given, Key):
            declared[name] = given
            continue
        if isinstance(given, str):
            try:
                hints = get_type_hints(token_type) if isinstance(token_type, type) else {}
            except Exception:
                hints = {}
            kind, optional = _kind_of(hints[name]) if name in hints else (None, False)
            why = (
                f"{_spelt(token_type)} declares no field {name!r} with a type" if name not in hints
                else f"its field's annotation {_spelt(hints[name])} is none of str, int, bool and float, or one of "
                f"them or None"
            )
            function: Callable[[Any], Any] = _attribute(name)
        elif callable(given):
            returns = _function_type_hints(given).get("return")
            kind, optional = _kind_of(returns)
            why = (
                "its function has no return annotation" if returns is None
                else f"its function's return annotation {_spelt(returns)} is none of str, int, bool and float, or "
                f"one of them or None"
            )
            function = given
        else:
            raise TypeError(f"key {name!r} of place {place!r} is given {type(given).__name__}; a key is a function or a Key")
        if kind is None:
            raise ValueError(
                f"the kind of key {name!r} of place {place!r} cannot be known: {why}. "
                f"Declare it outright, Key(function, kind), with kind str, int, bool or float"
            )
        declared[name] = Key(function, kind, optional=optional)
    return declared


def _tokens_words(place: Optional[str], act: str) -> str:
    """Why the tokens of ``place`` refuse ``act``, and the library's calls that
    change them (``ReadOnlyTokens``)."""
    return (
        f"the tokens of place {place!r} change only through the library, which checks each token as it enters, so "
        f"{act}: NestedNets.put, take, remove and replace, the runtime's Extend and SetTokens, or a load "
        f"(import_marking)"
    )


# What of a place, and of a subnet place, is fixed when it is built: what the engine
# relies on, and the group, which the net's groups and its drawing read
# (``Place.__setattr__``, ``SubnetPlace.__setattr__``).
_PLACE_FIXED = frozenset({"name", "type", "nested", "keys", "port", "capacity", "minimum", "group"})
_SUBNET_PLACE_FIXED = frozenset({"name", "subnet", "group"})


def _place_fixed_words(kind: str, place: Any, attribute: str, act: str) -> str:
    """Why ``attribute`` of ``place``, a ``kind``, cannot be ``act``, and what to
    do instead."""
    return (
        f"{kind} {place.__dict__.get('name')!r} is fixed once built, so {attribute!r} cannot be {act}: build a new "
        f"{kind} with the change, and a new net with it"
    )


def _stepping_changed(place: Any) -> None:
    """A place's stepping rule was assigned: which nets a deep step of its net enters
    may have changed (``KeptAnswers.unsettle``)."""
    owner = None if place._net is None else _NETS_BY_ID.get(place._net)
    if owner is not None:
        KeptAnswers.unsettle(owner)


def _owned_words(kind: str, place: Any, owner: int) -> str:
    """Why ``place``, a ``kind`` of the net ``owner`` names, is refused to another net."""
    net = _NETS_BY_ID.get(owner)
    label = f"#{owner}" if net is None or net.template is None else net.template
    return (
        f"{kind} {place.name!r} belongs to net {label!r}: a place belongs to one net, so a net is built from "
        f"places of its own. Build a new place, or a copy of this one (place.model_copy())"
    )


class ReadOnlyTokens(Sequence[Any]):
    """A place's tokens as a program reads them, ``place.tokens``: a read-only
    sequence over the place's own list, oldest first, which follows the place as
    it changes. It reads as a list does (an index, a slice, which is a new list,
    ``len``, iteration, ``in``, ``index``, ``count``), prints as one, and is equal
    to a list or a tuple of the same tokens in the same order.

    Every change through it, an item or a slice assigned or deleted, ``append``,
    ``extend``, ``insert``, ``pop``, ``remove``, ``clear``, ``sort``, ``reverse``,
    ``+=`` and ``*=``, is refused with ``TypeError`` naming the library's calls,
    and assigning ``place.tokens`` with ``AttributeError`` (``Place``). Only the
    library's writers change the list (``_Writers``). A token object changed in
    place, its own fields set, is not seen: a token is changed by replacing it
    through the library."""

    __slots__ = ("_list", "_place")

    def __init__(self, tokens: Iterable[Any] = (), place: Optional[str] = None) -> None:
        self._list: list[Any] = list(tokens)
        self._place = place

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> core_schema.CoreSchema:
        return cls.schema_for(handler)

    @classmethod
    def schema_for(cls, handler: Any = None) -> core_schema.CoreSchema:
        """Given as a list, or any sequence that is not a string, and copied, so that
        the place's list is its own; written as a list."""
        return core_schema.no_info_plain_validator_function(
            cls._given, serialization=core_schema.plain_serializer_function_ser_schema(list),
        )

    @classmethod
    def _given(cls, tokens: Any) -> "ReadOnlyTokens":
        if isinstance(tokens, (str, bytes, bytearray, Mapping)) or not isinstance(tokens, Iterable):
            raise ValueError(f"a place's tokens are given as a list, not {type(tokens).__name__}")
        return cls(tokens._list if isinstance(tokens, ReadOnlyTokens) else tokens)

    @typing.overload
    def __getitem__(self, index: int) -> Any: ...

    @typing.overload
    def __getitem__(self, index: slice) -> list[Any]: ...

    def __getitem__(self, index: Union[int, slice]) -> Any:
        return self._list[index]

    def __len__(self) -> int:
        return len(self._list)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._list)

    def __reversed__(self) -> Iterator[Any]:
        return reversed(self._list)

    def __contains__(self, token: object) -> bool:
        return token in self._list

    def index(self, token: Any, start: int = 0, stop: int = sys.maxsize) -> int:
        return self._list.index(token, start, stop)

    def count(self, token: Any) -> int:
        return self._list.count(token)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, ReadOnlyTokens):
            return self._list == other._list
        if isinstance(other, (list, tuple)):
            return len(self._list) == len(other) and all(a == b for a, b in zip(self._list, other))
        return NotImplemented

    __hash__ = None  # type: ignore[assignment]  # it follows a list that changes

    def __repr__(self) -> str:
        return repr(self._list)

    def __reduce__(self) -> tuple[Any, ...]:
        return ReadOnlyTokens, (self._list, self._place)

    def _refused(self, act: str) -> NoReturn:
        raise TypeError(_tokens_words(self._place, act))

    def __setitem__(self, index: Any, value: Any) -> NoReturn:
        self._refused("none can be set by index")

    def __delitem__(self, index: Any) -> NoReturn:
        self._refused("none can be deleted by index")

    def __iadd__(self, other: Any) -> NoReturn:
        self._refused("none can be added with +=")

    def __imul__(self, other: Any) -> NoReturn:
        self._refused("they cannot be repeated with *=")

    def append(self, token: Any) -> NoReturn:
        self._refused("none can be appended")

    def extend(self, tokens: Any) -> NoReturn:
        self._refused("none can be appended")

    def insert(self, index: Any, token: Any) -> NoReturn:
        self._refused("none can be inserted")

    def pop(self, index: Any = -1) -> NoReturn:
        self._refused("none can be popped")

    def remove(self, token: Any) -> NoReturn:
        self._refused("none can be removed")

    def clear(self) -> NoReturn:
        self._refused("they cannot be cleared")

    def sort(self, *args: Any, **kwargs: Any) -> NoReturn:
        self._refused("they cannot be sorted")

    def reverse(self) -> NoReturn:
        self._refused("they cannot be reversed")


class Place(PositionalArgsBaseModel):
    """A place: a typed list of tokens, kept in the order they arrived.

    ``tokens`` is given as a list, checked against the place's type, and read as
    a ``ReadOnlyTokens``: a program changes a place's tokens only through the
    library, which checks each token where it enters (``NestedNets.put``,
    ``NestedNets.take``, the runtime's ``Extend`` and ``SetTokens``, a load).
    Assigning ``tokens`` raises ``AttributeError``, and so does assigning what the
    engine relies on, its ``name``, ``type``, ``nested``, ``keys``, ``port``,
    ``capacity`` and ``minimum``. A place belongs to the one net built with it; another net built with it is
    refused. A copy of a place (``model_copy``, ``copy.copy``) belongs to no net and
    has a list of its own, of the same tokens; ``model_copy(update=...)`` builds a
    new place through every check.

    ``nested`` declares that its tokens hold inner nets (``NestedNets``): every
    token must be a ``Net`` or implement ``__petritype_nets__``, which
    is checked when tokens are seeded, deposited or injected. The engine then runs
    the inner nets as part of running the outer one, in the order the place's
    ``stepping`` rule gives (``Stepping``): ``"inner_first"`` (the default)
    before the outer net's own transitions, ``"take_turns"`` in turn with them,
    ``"outer_first"`` once the outer net has nothing to fire, and ``"passive"``
    never, so that only the program steps them. A place that
    holds no nets has no rule: its ``stepping`` is ``None``, and giving it one is
    an error. The rule is part of the net's definition, not saved with it; it
    may be changed by assigning ``stepping``, from the next deep step on.

    ``keys`` declares the keys the place works out from each token
    (``petritype.core.keys``): a sequence of field names of the token's type, each
    read with ``getattr`` and of its field's kind, or a dict of key name to a
    function, of its return annotation's kind, or to a ``Key``, which declares its
    kind outright; an ``Optional`` annotation declares a key that may be absent.
    It is kept as the dict of ``Key``. A key is a string, a whole number, true or
    false, or a number with a fraction; it is what a filter compares and what the
    wire carries as a token's ``keys``. The tokens a place is built
    with are checked against their keys' kinds, as a firing's and an inject's are.

    ``port`` marks the place as a port of its net: when the net is the subnet of
    a subnet place (``SubnetPlace``), the net around it reaches this place,
    and no other, by the pair ``Port(subnet place, name)``. The place stays the
    net's own, with its one list of tokens and its ids, minted by this net,
    whichever net looks at it. A port is an ordinary place or a nested one; its
    keys and its stepping rule are this net's to declare.

    ``group`` names the group the place is in, or is ``None`` for none
    (``Net.groups``): a label on parts of a net that only drawings
    read. It changes nothing about how the net runs, and nothing about the
    place's own name. A port's group is a group of its own net, the subnet.

    ``capacity`` and ``minimum``, given by keyword, are the place's limits
    (``PlaceLimits``), whole numbers fixed with its definition: the most tokens
    it may hold, 1 or more, ``None`` for no limit; and how many a token leaving
    it must leave behind, 0 unless given and never above the capacity. Its
    tokens as built are within the capacity, and may be fewer than the minimum:
    the place then only fills until it reaches it. A port declares its limits in
    the net that owns it.
    """
    _keyword_only: ClassVar[frozenset[str]] = frozenset({"capacity", "minimum"})

    name: PlaceNodeName
    type: Any  # Temporarily accept any value
    # Declared a ``Sequence``, so that a type checker flags an edit before it runs; held as
    # a ``ReadOnlyTokens``.
    tokens: Annotated[Sequence[Any], GetPydanticSchema(lambda _, handler: ReadOnlyTokens.schema_for(handler))] = Field(
        default_factory=ReadOnlyTokens,
    )
    nested: bool = False
    stepping: Optional[Stepping] = None
    keys: Optional[dict[str, Key]] = None
    port: bool = False
    group: Optional[str] = None
    capacity: Optional[StrictInt] = None
    minimum: StrictInt = 0

    if TYPE_CHECKING:
        # The constructor as it is at runtime (PositionalArgsBaseModel); ``keys`` also
        # takes the field names and the bare functions that ``_keys_with_kinds`` turns
        # into the dict of ``Key``.
        def __init__(
            self,
            name: PlaceNodeName,
            type: Any,
            tokens: Iterable[Any] = ...,
            nested: bool = False,
            stepping: Optional[Stepping] = None,
            keys: Optional[Union[dict[str, Union[Key, Callable[[Any], Any]]], list[str], tuple[str, ...]]] = None,
            port: bool = False,
            group: Optional[str] = None,
            *,
            capacity: Optional[StrictInt] = None,
            minimum: StrictInt = 0,
        ) -> None: ...

    @model_validator(mode="before")
    @classmethod
    def _keys_with_kinds(cls, values):
        """The keys as given become the dict of ``Key``, each with its kind
        (``_declared_keys``)."""
        if isinstance(values, dict) and values.get("keys") is not None:
            values = {**values, "keys": _declared_keys(values["keys"], values.get("type"), values.get("name"))}
        return values
    # Stable ids of the tokens, parallel to ``tokens`` (same length, same order). Assigned
    # by the net that holds the place (``TokenIds``); empty until then.
    _token_ids: list[int] = PrivateAttr(default_factory=list)
    # When each token arrived, parallel to ``tokens``: stamps from ``_arrived``, the
    # place's own counter, rising with arrival (``TokenIds``). A token passed on keeps
    # its id and arrives anew, so only these say where a token taken by a failed
    # firing goes back.
    _arrivals: list[int] = PrivateAttr(default_factory=list)
    _arrived: int = PrivateAttr(default=0)
    # The ``net_id`` of the net the place belongs to, from that net's build on; None
    # for a place no net was built with. A copy belongs to none.
    _net: Optional[int] = PrivateAttr(default=None)
    # What the firings reserved or in flight hold in a place with a capacity
    # (``PlaceLimits``): the tokens they took from it, and the room they reserved
    # for tokens coming beyond those. Kept in memory only: a copy and a pickle hold
    # no firing, so they start at nought.
    _out: int = PrivateAttr(default=0)
    _coming: int = PrivateAttr(default=0)
    # Each token's keys, parallel to ``tokens``, as ``(token, keys, carried)``: worked out
    # as it landed, or at a read since, with the count of changes of each net it carries
    # then, which marks them stale once one moves (``_KeptKeys``); ``None`` for none kept,
    # worked out at the next read (``Keys.kept_at``). Empty for a place that declares no
    # key. A copy and a pickle keep them with their tokens.
    _keys: list[_Entry] = PrivateAttr(default_factory=list)

    @property
    def token_ids(self) -> tuple[int, ...]:
        """Read-only view of the ids of ``tokens``, index for index; empty for a
        place that belongs to no ``Net``."""
        return tuple(self._token_ids)

    @property
    def _tokens(self) -> list[Any]:
        """The place's own list of tokens, which only the library's writers change
        (``_Writers``) and the engine reads."""
        return typing.cast(ReadOnlyTokens, self.tokens)._list

    def __setattr__(self, name: str, value: Any) -> None:
        """Assigning ``tokens`` raises ``AttributeError``: a place's tokens change
        only through the library (``ReadOnlyTokens``). So does assigning what the
        engine relies on, fixed when the place is built: its ``name``, ``type``,
        ``nested``, ``keys``, ``port``, ``capacity``, ``minimum`` and ``group``."""
        if name == "tokens":
            raise AttributeError(_tokens_words(self.__dict__.get("name"), "'tokens' cannot be assigned"))
        if name in _PLACE_FIXED:
            raise AttributeError(_place_fixed_words("place", self, name, "set on it"))
        super().__setattr__(name, value)
        if name == "stepping":
            _stepping_changed(self)

    def __delattr__(self, name: str) -> None:
        if name == "tokens":
            raise AttributeError(_tokens_words(self.__dict__.get("name"), "'tokens' cannot be deleted"))
        if name in _PLACE_FIXED:
            raise AttributeError(_place_fixed_words("place", self, name, "deleted from it"))
        super().__delattr__(name)

    def __copy__(self) -> Self:
        """A copy with a list of its own, of the same tokens, and their ids,
        belonging to no net."""
        copy = super().__copy__()
        object.__setattr__(copy, "tokens", ReadOnlyTokens(self._tokens, self.name))
        copy._token_ids = list(self._token_ids)
        copy._arrivals = list(self._arrivals)
        copy._keys = list(self._keys)
        copy._net = None
        PlaceLimits._forget(copy)
        return copy

    def __deepcopy__(self, memo: Optional[dict[int, Any]] = None) -> Self:
        """A deep copy belongs to no net; the copy of a net claims its own (``Net``).
        Its tokens' keys are copies of theirs, each beside its token's copy."""
        copy = super().__deepcopy__(memo)
        copy._net = None
        PlaceLimits._forget(copy)
        return copy

    def __setstate__(self, state: Any) -> None:
        super().__setstate__(state)
        self._net = None
        PlaceLimits._forget(self)

    def model_copy(self, *, update: Optional[Mapping[str, Any]] = None, deep: bool = False) -> Self:
        """A copy of the place, with a list of its own (``__copy__``); with ``update``,
        a new place built from its fields and the changes, through every check a
        place is built with, its tokens included."""
        if not update:
            return super().model_copy(deep=deep)
        fields = {name: self.__dict__[name] for name in self.model_fields_set}
        fields.update(update)
        changed = type(self)(**fields)
        return deepcopy(changed) if deep else changed

    @model_validator(mode="after")
    def validate_type_field(self):
        type_of_value = self.type

        if type_of_value is not None:
            part = CompareTypes.uncheckable_part(type_of_value)
            if part is not None:
                kind = CompareTypes.uncheckable_kind(part)
                spelt = _spelt(type_of_value) if part is type_of_value else (
                    f"{_spelt(type_of_value)}, which holds {_spelt(part)}"
                )
                said = f"Place {self.name!r} has type {spelt}, a {kind}"
                if kind == "type alias with type parameters":
                    raise ValueError(
                        f"{said}: every token is checked against its place's type, and the check reads through a "
                        f"type alias only when it has no type parameters. Write out the type it stands for, its "
                        f"parameters given"
                    )
                checked = "every token is checked against its place's type, and Python refuses an instance check"
                if kind == "NewType":
                    raise ValueError(
                        f"{said}: {checked} against a NewType. Use its supertype, {_spelt(part.__supertype__)}"
                    )
                if kind == "TypedDict":
                    raise ValueError(f"{said}: {checked} against a TypedDict. Use a pydantic model or a dataclass")
                raise ValueError(
                    f"{said} not marked @runtime_checkable: {checked} against such a Protocol. Mark "
                    f"{_spelt(get_origin(part) or part)} @runtime_checkable"
                )
            # A valid place type is a plain class, any subscripted generic or union (both the
            # typing.List[int] and builtin list[int] spellings, and both the Union[int, str] and
            # int | str spellings, all of which have a non-None origin), or a PEP 695 alias (a
            # bare alias has no origin, so it needs its own check). get_origin replaces earlier
            # isinstance checks against typing's private _GenericAlias / _UnionGenericAlias, which
            # are deprecated and removed in Python 3.17.
            if not (
                isinstance(type_of_value, type)
                or get_origin(type_of_value) is not None
                or isinstance(type_of_value, TypeAliasType)
            ):
                raise ValueError(
                    f"Expected type to be a class, a subscripted generic/union, or a type alias "
                    f"but got: {type_of_value} (type: {type(type_of_value)})"
                )
        else:
            raise NotImplementedError(
                "Unclear at the time of writing what it means for a place to have no type."
            )

        return self

    @model_validator(mode="after")
    def check_names(self):
        """No name of the place is empty: its own, its group's and each key's."""
        _ensure_named(self.name, "a place")
        _ensure_named(self.group, f"the group of place {self.name!r}")
        return self

    @model_validator(mode="after")
    def check_type_matches_tokens(self):
        if self.stepping is not None and not self.nested:
            raise ValueError(
                f"Place {self.name!r} holds no nets, so it has no stepping rule; stepping applies to a nested place."
            )
        if self.nested and self.stepping is None:
            self.stepping = "inner_first"
        self.tokens._place = self.name
        for token in self.tokens:
            NetCheck.ensure_not_a_result_form(token, self.name)
            if not CompareTypes.between_value_and_type(token, self.type):
                raise TypeError(
                    f"Expected token to be of type {self.type} in {self.name}, got {type(token)}."
                    f"\nToken: {token}"
                )
            if self.nested:
                NestedNets.ensure_nested_token(token, self)
        if self.keys:
            _KeptKeys.built(self)
        return self

    @model_validator(mode="after")
    def check_limits(self):
        """Its limits (``PlaceLimits``): a capacity of 1 or more, a minimum of 0 or
        more and no more than the capacity, and no more tokens than the capacity as
        it is built. Fewer than the minimum is allowed: the place then only fills."""
        said = f"place {self.name!r}"
        if self.capacity is not None and self.capacity < 1:
            raise ValueError(
                f"{said} has capacity {self.capacity}; a capacity is the most tokens a place may hold, 1 or more. "
                f"Leave it out for a place with no limit"
            )
        if self.minimum < 0:
            raise ValueError(f"{said} has minimum {self.minimum}; a minimum is a number of tokens, 0 or more")
        if self.capacity is not None and self.minimum > self.capacity:
            raise ValueError(
                f"{said} has minimum {self.minimum} above its capacity {self.capacity}; it could never keep that many"
            )
        if self.capacity is not None and len(self.tokens) > self.capacity:
            raise ValueError(
                f"{said} is built with {len(self.tokens)} tokens, over its capacity {self.capacity}; give it no more "
                f"than {self.capacity}"
            )
        return self

    @property
    def key_kinds(self) -> dict[str, builtins.type]:
        """Each key's kind, by name: ``str``, ``int``, ``bool`` or ``float``."""
        return {name: key.kind for name, key in (self.keys or {}).items()}


def _attribute(name: str) -> Callable[[Any], Any]:
    def extract(token: Any) -> Any:
        return getattr(token, name)
    extract.__name__ = f"attribute_{name}"
    return extract


class AsManyAs(BaseModel):
    """As many tokens as the input arc named ``arc``, of the same transition, took
    in the firing: an output arc's exact count or its most, made by
    ``Arcs.as_many_as``. The arc named takes: reading is not limited, so an arc
    that reads, or an inhibitor arc, cannot be named."""

    model_config = {"extra": "forbid", "frozen": True}

    arc: str

    @model_validator(mode="after")
    def _check_name(self) -> "AsManyAs":
        _ensure_named(self.arc, "the input arc of as_many_as")
        return self


# An output arc's exact count: a number, the arc weight, or as many as an input arc took.
OutputCount = Union[StrictInt, AsManyAs]

# An output arc's most: a number, any number, or as many as an input arc took.
OutputMost = Union[StrictInt, Literal["any"], AsManyAs]


class Reach(BaseModel):
    """A place of the nets an input arc's tokens carry that the arc's body changes:
    one entry of the arc's ``reaches``, made by ``Arcs.reach`` or given as the
    place's name alone. A body changes no place of a carried net that its arc's
    reach does not name: a put, a removal, a token moved in. An encapsulated net
    is reached only at its ports, an exposed one at any place; reading needs no
    reach. The entry states what the body puts there and what it removes, each for
    each net taken that has the place; either may be left out:

    - ``place``: the place's name in the carried net.
    - ``count``, ``at_least`` and ``at_most``: how many tokens the body puts there,
      as an output arc's exact count or range (``OutputArc``); a least with no most
      has any for its most.
    - ``passes_on``: the input arc whose tokens the body moves there (``PassOn``).
      With nothing else declared it puts exactly as many as that arc took, all of
      them passed on.
    - ``removes``, or ``removes_at_least`` and ``removes_at_most``: how many tokens
      the body removes there, in an input arc's words: an exact number, 1 or more,
      or a least, 0 unless given, and a most, 1 or more or ``"any"``, which a least
      alone has. A removal is a number or any, never as many as an arc took.

    An entry that states neither lets the body put any number of new tokens there,
    none included, and remove none. One that states a removal and no put puts
    nothing there; one that states no removal removes nothing there. Into a place
    with a capacity an entry that puts declares a most, a number or as many as an
    input arc took, and a firing reserves room as it takes the token for that most
    less the least it removes (``PlaceLimits``). ``Arcs.allows`` and
    ``Arcs.count_words`` read and write what it puts, ``Arcs.removals`` and
    ``Arcs.removal_words`` what it removes."""

    model_config = {"extra": "forbid", "frozen": True}

    place: str
    count: Optional[OutputCount] = None
    at_least: Optional[StrictInt] = None
    at_most: Optional[OutputMost] = None
    passes_on: Optional[str] = None
    # As many as an arc took is typed so that it is refused with what to write.
    removes: Optional[Union[StrictInt, AsManyAs]] = None
    removes_at_least: Optional[Union[StrictInt, AsManyAs]] = None
    removes_at_most: Optional[Union[StrictInt, Literal["any"], AsManyAs]] = None

    @model_validator(mode="after")
    def _sound(self) -> "Reach":
        """What one entry may declare of what it puts, as an output arc may but
        that a least needs no most, and of what it removes: refused here, with what
        to write instead. What needs its transition's input arcs is checked with
        them (``Transition.check_reach_counts``)."""
        _ensure_named(self.place, "a place an input arc reaches")
        said = f"the reach of {self.place!r}"
        if self.passes_on is not None:
            _ensure_named(self.passes_on, f"the input arc {said} passes on")
        if self.count is not None and (self.at_least is not None or self.at_most is not None):
            raise ValueError(
                f"{said} declares both a count and a range; a reach declares an exact count or a range, not both: "
                f"count=n alone, or at_least and at_most"
            )
        if isinstance(self.count, int) and self.count < 1:
            raise ValueError(
                f"{said} has count {self.count}; an exact count is 1 or more. For a body that puts nothing there, "
                f"declare what it removes and no put, removes=n; for one that may put none, a range, at_least=0 "
                f"and a most"
            )
        if self.at_most == 0:
            raise ValueError(
                f"{said} has at_most=0; a most for what the body puts is 1 or more. For a body that puts nothing "
                f"there and only removes, declare what it removes and no put: Arcs.reach({self.place!r}, "
                f"removes=n), or removes_at_least and removes_at_most"
            )
        if isinstance(self.at_most, int) and self.at_most < 1:
            raise ValueError(f"{said} has at_most={self.at_most}; a most is 1 or more")
        if self.at_least is not None and self.at_least < 0:
            raise ValueError(f"{said} has at_least={self.at_least}; a least is a number of tokens, 0 or more")
        if isinstance(self.at_most, int) and self.at_least is not None and self.at_least > self.at_most:
            raise ValueError(f"{said} has at_least={self.at_least} above at_most={self.at_most}")
        Reach._sound_removal(self, said)
        return self

    @staticmethod
    def _sound_removal(entry: "Reach", said: str) -> None:
        """What an entry may declare of what its body removes (``_sound``)."""
        for name, value in (
            ("removes", entry.removes), ("removes_at_least", entry.removes_at_least),
            ("removes_at_most", entry.removes_at_most),
        ):
            if isinstance(value, AsManyAs):
                raise ValueError(
                    f"{said} has {name}=Arcs.as_many_as({value.arc!r}); a removal is a number or any, never as many "
                    f"as an arc took: declare a number, or removes_at_most=\"any\""
                )
        if entry.removes is not None and (entry.removes_at_least is not None or entry.removes_at_most is not None):
            raise ValueError(
                f"{said} declares both removes and a range of removals; a reach removes an exact number or a range, "
                f"not both: removes=n alone, or removes_at_least and removes_at_most"
            )
        if isinstance(entry.removes, int) and entry.removes < 1:
            raise ValueError(
                f"{said} has removes={entry.removes}; an exact removal is 1 or more. For a body that removes "
                f"nothing there, declare no removal; for one that may remove none, removes_at_most=n"
            )
        if isinstance(entry.removes_at_most, int) and entry.removes_at_most < 1:
            raise ValueError(
                f"{said} has removes_at_most={entry.removes_at_most}; a most is 1 or more. For a body that removes "
                f"nothing there, declare no removal"
            )
        if isinstance(entry.removes_at_least, int) and entry.removes_at_least < 0:
            raise ValueError(
                f"{said} has removes_at_least={entry.removes_at_least}; a least is a number of tokens, 0 or more"
            )
        if (
            isinstance(entry.removes_at_most, int) and isinstance(entry.removes_at_least, int)
            and entry.removes_at_least > entry.removes_at_most
        ):
            raise ValueError(
                f"{said} has removes_at_least={entry.removes_at_least} above removes_at_most={entry.removes_at_most}"
            )

    def states_a_put(self) -> bool:
        """Whether the entry states what its body puts: a number, or passing on."""
        return any(value is not None for value in (self.count, self.at_least, self.at_most, self.passes_on))

    def states_a_removal(self) -> bool:
        """Whether the entry states what its body removes."""
        return any(value is not None for value in (self.removes, self.removes_at_least, self.removes_at_most))

    def declares_a_most(self) -> bool:
        """Whether the entry declares a most that is a number for what it puts: a
        number, or as many as an input arc took, passing on included; or no put,
        beside a removal, which puts nothing. Not any, nor a place's name alone."""
        if self.count is not None:
            return True
        if self.at_most is not None:
            return self.at_most != "any"
        if self.passes_on is not None:
            return True
        return not self.states_a_put() and self.states_a_removal()


# What an input arc does with the tokens it is given, in the definition's words.
InputDoes = Literal["take", "read", "inhibit"]

# How many tokens an arc that takes or reads hands its body as a list: a number, the
# arc weight, or every token.
ListOf = Union[StrictInt, Literal["all"]]


class InputArc(BaseModel):
    """An input arc of a transition, declared inside it (``Transition(...,
    inputs=[...])``) and made by ``Arcs``. The fields are the definition's:

    - ``name``: the body's argument, unique among the transition's inputs. An
      inhibitor arc's name is not an argument: the body is handed nothing by it.
    - ``place``: a place of the net by its name, or a port of one of its subnet
      places by the pair, ``Port("Level 3", "Lobby")``.
    - ``does``: ``"take"`` takes the tokens; ``"read"`` hands them over to look at
      and holds them, shared, until the firing lands; ``"inhibit"`` hands
      over nothing and enables its transition only while fewer than ``count``
      tokens its filter accepts are in the place.
    - ``list_of``, on an arc that takes or reads: a number, the arc weight, 1 or
      more, the oldest tokens its filter accepts; or ``"all"``, every token of the
      place its filter accepts. Either is handed as a list, oldest first, a 1
      included. ``None``, where none is declared, hands the body one token, the
      oldest its filter accepts, as itself.
    - ``count``, on an inhibitor arc alone: how many tokens hold its transition
      back, 1 where none is declared.
    - ``at_least``: with ``list_of="all"``, how many of those tokens must be
      present for the transition to be enabled, 0 or more.
    - ``filter``: which tokens the arc accepts, or, for an inhibitor arc, counts:
      a ``Filter`` made by ``Filters`` (``petritype.core.filters``), never a bare
      function, so that which form a function is is said where it is made. A
      filter over all (``Filters.over_all``) goes only on an arc that takes or
      reads all. ``None`` accepts any token.
    - ``reaches``: on an arc that takes, from a place whose tokens carry nets,
      every place of those nets its body changes, in order, each a ``Reach`` with
      what the body puts and removes there: at a port of an encapsulated net, at
      any place of an exposed one (``EncapsulatedNets.ensure_tokens``). Given as a tuple or a list of places'
      names and ``Reach`` entries (``Arcs.reach``), mixed, and kept as a tuple of
      ``Reach``; a bare string is refused, and so is a place named twice, and a
      reach on any arc that does not take, since only a body that took a token
      writes into its net.
    - ``cancels_reserved``: on an arc that takes, from a place whose tokens carry
      nets, that it cancels what is reserved in them (``CancelsReserved``): it is not
      held back by a firing reserved in a net a token it would take carries, at any
      depth, and as its firing lands every such firing in the nets of the tokens it
      took is cancelled, whether the token is consumed or passed on. Refused on any
      other arc, and on an arc whose place holds no nets when the net is built
      (``NetCheck.ensure_cancels_reserved_is_sound``).

    The names the literature gives follow from ``does`` and ``list_of``: an **arc**
    takes a number, a **reset arc** takes all, a **read arc** reads a number, a
    **survey arc** reads all, and an **inhibitor arc** inhibits. A reset or survey
    arc with ``at_least=n`` holds its transition back while fewer than n tokens
    its filter accepts are in its place; one with ``at_least=0`` never does, and
    may hand the body an empty list.

    A take or a read hands the body copies of the tokens unless they are frozen, a
    copy sharing the nets a token carries (``Copies``), so a change the body makes
    to what it is handed never reaches the place. What a body that took the token
    writes into its nets lands with its firing (``BodyWrites``), and a body that
    read it only reads them (``EncapsulatedNets.ensure_not_read``).

    The body's annotation of its argument agrees with ``list_of``, checked when the
    net is built: the place's type, or none, where none is declared; ``list[T]``
    for the place's ``T`` where one is. ``list_of`` is never read off the
    annotation. Whatever only counts tokens reads the arc weight
    (``Arcs.weight``), 1 where none is declared."""

    model_config = {"extra": "forbid", "frozen": True}

    name: ArgumentName
    place: PlaceKey
    does: InputDoes = "take"
    list_of: Optional[ListOf] = None
    # "all" is typed so that an inhibitor arc given it is refused with what to write.
    count: Optional[Union[StrictInt, Literal["all"]]] = None
    at_least: StrictInt = 0
    filter: Optional[Filter] = None
    reaches: tuple[Reach, ...] = ()
    cancels_reserved: StrictBool = False

    @field_validator("reaches", mode="before")
    @classmethod
    def _reach_entries(cls, value: Any) -> Any:
        """A tuple or a list of places' names and ``Reach`` entries, a name read as
        the entry that declares no number; anything else is left for the field's
        type to refuse, a bare string among them."""
        if isinstance(value, (tuple, list)):
            return tuple(Reach(place=each) if isinstance(each, str) else each for each in value)
        return value

    @model_validator(mode="before")
    @classmethod
    def _an_inhibitor_s_count(cls, data: Any) -> Any:
        """An inhibitor arc that declares no count has the count 1, so that it is the
        arc that declares 1."""
        if isinstance(data, dict) and data.get("does") == "inhibit" and data.get("count") is None:
            return {**data, "count": 1}
        return data

    @field_validator("filter", mode="before")
    @classmethod
    def _a_filter(cls, value: Any, info: ValidationInfo) -> Any:
        """A ``Filter`` or nothing: a bare function is refused with what to write."""
        if value is not None and not isinstance(value, Filter):
            said = f"the filter of input arc {info.data.get('name')!r} on {_named(info.data.get('place', '?'))}"
            if callable(value):
                raise TypeError(
                    f"{said} is a Filter made by Filters, not a bare function: Filters.function(f) for a function "
                    f"of one token, or Filters.over_all(f) for one of every token on an arc of list_of=\"all\""
                )
            raise TypeError(f"{said} is a Filter made by Filters, not {type(value).__name__}")
        return value

    @model_validator(mode="after")
    def _sound(self) -> "InputArc":
        """What one arc may declare: refused here, with what to write instead."""
        _ensure_named(self.name, f"an input arc on {_named(self.place)}")
        said = f"input arc {self.name!r} on {_named(self.place)}"
        if self.cancels_reserved and self.does != "take":
            raise ValueError(
                f"{NetCheck.arc_words(self)} on {_named(self.place)} declares cancels_reserved; only an arc that takes "
                f"consumes the tokens it is handed, so only it cancels the firings reserved in the nets they carry. "
                f"Take the token, Arcs.take(..., cancels_reserved=True), or leave the declaration out"
            )
        if self.does == "inhibit":
            InputArc._sound_inhibitor(self, said)
        elif self.count is not None:
            raise ValueError(
                f"{said} has count={self.count!r}, which only an inhibitor arc declares. An arc that takes or "
                f"reads declares list_of=n for a list of n tokens, list_of=\"all\" for every token, or neither for "
                f"one token"
            )
        elif self.list_of != "all":
            if self.list_of is not None and self.list_of < 1:
                raise ValueError(
                    f"{said} has list_of={self.list_of}; a list is of 1 token or more. Declare no list_of for "
                    f"one token"
                )
            if self.at_least != 0:
                raise ValueError(f"{said} has at_least={self.at_least}, which goes with list_of=\"all\"")
        elif self.at_least < 0:
            raise ValueError(f"{said} has at_least={self.at_least}; a least is a number of tokens, 0 or more")
        names = [reach.place for reach in self.reaches]
        if len(set(names)) < len(names):
            twice = next(name for name in names if names.count(name) > 1)
            raise ValueError(
                f"{said} reaches {twice!r} twice; a reach names each place once, with all it declares there"
            )
        if self.reaches and self.does == "read":
            raise ValueError(
                f"{NetCheck.arc_words(self)} on {_named(self.place)} reaches {names}; a body that reads a "
                f"token only reads the net it carries, so its arc reaches no port. Take the token, Arcs.take with "
                f"the reach, and pass it on back to its place with PassOn"
            )
        if self.filter is not None and self.filter.over is not None and self.list_of != "all":
            raise ValueError(
                f"{said} has the filter over all {self.filter.function!r}, which goes only on an arc that takes "
                f"or reads every token, list_of=\"all\": on an arc given a number of tokens it would let a newer "
                f"token hold back an older one. Give it list_of=\"all\", or a filter of one token, "
                f"Filters.function"
            )
        return self

    @staticmethod
    def _sound_inhibitor(arc: "InputArc", said: str) -> None:
        """What an inhibitor arc may declare: a count of 1 or more, a filter of one
        token, and nothing else."""
        said = "inhibitor " + said
        if arc.list_of is not None:
            raise ValueError(
                f"{said} has list_of={arc.list_of!r}; an inhibitor arc hands the body nothing. Its count says how "
                f"many tokens hold its transition back: declare count=n"
            )
        if arc.count == "all":
            raise ValueError(
                f"{said} has count=\"all\"; an inhibitor arc holds its transition back once count tokens are in "
                f"its place: declare a number, count=1 for while there is none"
            )
        assert arc.count is not None  # an inhibitor arc that declares none has 1 (_an_inhibitor_s_count)
        if arc.count < 1:
            raise ValueError(
                f"{said} has count {arc.count}; an inhibitor arc enables its transition while fewer than count "
                f"tokens are in its place, so its count is 1 or more: declare count=1 for while there is none"
            )
        if arc.at_least != 0:
            raise ValueError(
                f"{said} has at_least={arc.at_least}; an inhibitor arc has no least. Its count says how many "
                f"tokens hold its transition back: declare count={max(arc.at_least, 1)}"
            )
        if arc.reaches:
            raise ValueError(
                f"{said} reaches {[reach.place for reach in arc.reaches]}; an inhibitor arc hands the body nothing, "
                f"so it reaches no "
                f"port. Leave reaches out, or reach through an arc that takes"
            )
        if arc.filter is not None and arc.filter.over is not None:
            raise ValueError(
                f"{said} has the filter over all {arc.filter.function!r}; an inhibitor arc counts the tokens its "
                f"filter accepts one by one. Give it a filter of one token, Filters.function"
            )


class OutputArc(BaseModel):
    """An output arc of a transition, declared inside it (``Transition(...,
    outputs=[...])``) and made by ``Arcs.output``. The fields are the definition's:

    - ``name``: unique among the transition's outputs, names the body's result. A
      body gives its result along it by this name (``Results``), or by type, or
      through the transition's ``placement_function`` (``ResultsByArc``).
    - ``place``: a place's name or a port's ``Port`` pair, as for an input.
    - ``count``: how many tokens each firing produces along it, the arc weight: a
      number, 1 or more, or as many as an input arc took (``Arcs.as_many_as``).
    - ``at_least`` and ``at_most``: a range in place of a count, for a body that
      decides how many. The least is 0 unless given; the most is a number, 1 or
      more, ``"any"``, or as many as an input arc took.
    - ``passes_on``: the input arc whose tokens it passes on (``PassOn``). Every
      token along it is one that arc took, and no token is passed on along an arc
      that does not declare it. With nothing else declared it carries as many as
      that arc took; with a least alone, up to that many. Its ``as_many_as``
      names that arc and no other.

    An arc that declares none of these carries exactly one token for each firing.
    Into a place of lists, a list given along an arc of exactly 1 or 0 to 1 is one
    token, and along any other a list of tokens, each a list
    (``NetCheck.at_most_one_along``). What it declares is checked when its
    transition and its net are built, the body's return annotation included where
    it tells (``NetCheck``), and as each firing lands: a firing that produces along
    it a number it does not allow, or a token it does not declare, fails, its
    tokens put back. ``Arcs.allows`` reads the least and the most it allows, and
    ``Arcs.count_words`` writes them as the drawing does."""

    model_config = {"extra": "forbid", "frozen": True}

    name: str
    place: PlaceKey
    count: Optional[OutputCount] = None
    at_least: Optional[StrictInt] = None
    at_most: Optional[OutputMost] = None
    passes_on: Optional[str] = None

    @model_validator(mode="after")
    def _sound(self) -> "OutputArc":
        """What one output arc may declare: refused here, with what to write
        instead. What needs its transition's input arcs is checked with them
        (``Transition.check_output_counts``)."""
        _ensure_named(self.name, f"an output arc to {_named(self.place)}")
        said = f"output arc {self.name!r} to {_named(self.place)}"
        if self.passes_on is not None:
            _ensure_named(self.passes_on, f"the input arc {said} passes on")
        if self.count is not None and (self.at_least is not None or self.at_most is not None):
            raise ValueError(
                f"{said} declares both a count and a range; an arc declares an exact count or a range, not both: "
                f"count=n alone, or at_least and at_most"
            )
        if isinstance(self.count, int) and self.count < 1:
            raise ValueError(
                f"{said} has count {self.count}; an exact count is 1 or more. For an arc that may carry none, "
                f"declare a range: at_least=0 and a most"
            )
        if isinstance(self.at_most, int) and self.at_most < 1:
            raise ValueError(f"{said} has at_most={self.at_most}; a most is 1 or more")
        if self.at_least is not None and self.at_least < 0:
            raise ValueError(f"{said} has at_least={self.at_least}; a least is a number of tokens, 0 or more")
        if isinstance(self.at_most, int) and self.at_least is not None and self.at_least > self.at_most:
            raise ValueError(f"{said} has at_least={self.at_least} above at_most={self.at_most}")
        if self.at_least is not None and self.at_most is None and self.passes_on is None:
            raise ValueError(
                f"{said} has at_least={self.at_least} and no most; declare a most: a number, at_most=12, any, "
                f"at_most=\"any\", or as many as an input arc took, at_most=Arcs.as_many_as(\"arc\")"
            )
        return self


class Arcs:
    """The constructors of a transition's arcs, each with its name, its place and,
    by keyword, what else it declares (``InputArc``, ``OutputArc``)::

        Transition("Bill", bill,
                   inputs=[Arcs.take("order", "Orders", filter=Filters.equal("table", 3)),
                           Arcs.read("prices", "Prices", list_of="all"),
                           Arcs.inhibit("hold", "Holds")],
                   outputs=[Arcs.output("invoice", "Invoices")])"""

    @staticmethod
    def take(
        name: str,
        place: PlaceKey,
        *,
        list_of: Optional[Union[int, Literal["all"]]] = None,
        at_least: int = 0,
        filter: Optional[Filter] = None,
        reaches: Union[tuple[Union[str, Reach], ...], list[Union[str, Reach]]] = (),
        cancels_reserved: bool = False,
    ) -> InputArc:
        """An arc that takes: one token, the oldest its filter accepts; with
        ``list_of=n`` a list of the n oldest, a 1 included, and its transition
        waits for n; or with ``list_of="all"`` a list of every token its filter
        accepts, a reset arc, which with ``at_least=n`` waits for n. ``reaches``
        names every place of the nets its tokens carry that its body changes, by
        name or by ``Arcs.reach``. ``cancels_reserved=True``, at a place whose
        tokens carry nets, takes a token whose net has a firing reserved, and
        cancels every firing reserved in the nets of the tokens it took, at any
        depth, as its firing lands (``CancelsReserved``)."""
        return InputArc(
            name=name, place=place, does="take", list_of=list_of, at_least=at_least, filter=filter, reaches=reaches,
            cancels_reserved=cancels_reserved,
        )

    @staticmethod
    def read(
        name: str,
        place: PlaceKey,
        *,
        list_of: Optional[Union[int, Literal["all"]]] = None,
        at_least: int = 0,
        filter: Optional[Filter] = None,
    ) -> InputArc:
        """An arc that reads, leaving the tokens where they are: one token, a read
        arc; with ``list_of=n`` a list of the n oldest, a 1 included; or with
        ``list_of="all"`` a list of every token its filter accepts, a survey arc,
        which with ``at_least=n`` waits for n and with none needs none. It reaches
        no port of the nets its tokens carry: its body only reads them."""
        return InputArc(name=name, place=place, does="read", list_of=list_of, at_least=at_least, filter=filter)

    @staticmethod
    def inhibit(name: str, place: PlaceKey, *, count: int = 1, filter: Optional[Filter] = None) -> InputArc:
        """An inhibitor arc: its transition is enabled only while fewer than
        ``count`` tokens its filter accepts are in the place, so by default while
        there is none. It hands the body nothing, holds nothing and takes nothing,
        and may share its place with any other arc of its transition. Its name is
        no argument of the body: a body with an argument by that name is refused.
        A token out with a firing is not in its place and is not counted; a token
        being read is."""
        return InputArc(name=name, place=place, does="inhibit", count=count, filter=filter)

    @staticmethod
    def weight(arc: InputArc) -> Union[int, Literal["all"]]:
        """The arc weight of an input arc, which whatever only counts tokens reads:
        for an arc that takes or reads its ``list_of``, a number or ``"all"``, and 1
        where it declares none; for an inhibitor arc its count. Whether the body is
        handed a list is the declaration's, not the weight's
        (``NetCheck.hands_a_list``)."""
        if arc.does == "inhibit":
            return arc.count if arc.count is not None else 1
        return arc.list_of if arc.list_of is not None else 1

    @staticmethod
    def output(
        name: str,
        place: PlaceKey,
        *,
        count: Optional[Union[int, AsManyAs]] = None,
        at_least: Optional[int] = None,
        at_most: Optional[Union[int, Literal["any"], AsManyAs]] = None,
        passes_on: Optional[str] = None,
    ) -> OutputArc:
        """An output arc, along which a body gives its result by ``name``
        (``Results``): one token for each firing; with ``count=n`` exactly n, or
        ``count=Arcs.as_many_as("parcels")`` as many as that input arc took; or a
        range, ``at_least`` (0 unless given) to ``at_most``, a number, ``"any"``
        or as many as an input arc took. ``passes_on="parcels"`` declares that
        the arc passes on the tokens input arc ``parcels`` took, as many as it
        took unless a count or a range says otherwise (``OutputArc``)."""
        return OutputArc(
            name=name, place=place, count=count, at_least=at_least, at_most=at_most, passes_on=passes_on,
        )

    @staticmethod
    def reach(
        place: str,
        *,
        count: Optional[Union[int, AsManyAs]] = None,
        at_least: Optional[int] = None,
        at_most: Optional[Union[int, Literal["any"], AsManyAs]] = None,
        passes_on: Optional[str] = None,
        removes: Optional[int] = None,
        removes_at_least: Optional[int] = None,
        removes_at_most: Optional[Union[int, Literal["any"]]] = None,
    ) -> Reach:
        """An entry of an input arc's ``reaches``: the place of the nets its tokens
        carry named ``place``, which its body changes (``Reach``). What the body
        puts there is in an output arc's words: ``count=n``, or a range,
        ``at_least`` (0 unless given) to ``at_most``, and ``passes_on="bus"`` for
        the tokens input arc ``bus`` took, moved there. What it removes is in an
        input arc's words: ``removes=n``, or ``removes_at_least`` (0 unless given)
        to ``removes_at_most``, a number or ``"any"``. With none of these the body
        puts any number of new tokens there, none included, and removes none; with
        a removal and no put it puts none:
        ``Arcs.take("taxi", "Rank", reaches=[Arcs.reach("Driver", count=1, removes=1), "Log"])``."""
        return Reach(
            place=place, count=count, at_least=at_least, at_most=at_most, passes_on=passes_on, removes=removes,
            removes_at_least=removes_at_least, removes_at_most=removes_at_most,
        )

    @staticmethod
    def as_many_as(arc: str) -> AsManyAs:
        """As many tokens as the input arc named ``arc`` took in the firing, for an
        output arc's ``count`` or ``at_most``: ``Arcs.output("left", "Staging",
        at_most=Arcs.as_many_as("parcels"))``. The arc named is an input arc of
        the same transition that takes."""
        return AsManyAs(arc=arc)

    @staticmethod
    def counted_by(arc: Union[OutputArc, Reach]) -> Optional[str]:
        """The input arc whose take the number of tokens along ``arc``, an output
        arc or a reach entry, follows, by name: the one its count or its most names
        (``as_many_as``), or the one it passes on where it declares neither;
        ``None`` where its number is fixed or any."""
        if arc.count is not None:
            return arc.count.arc if isinstance(arc.count, AsManyAs) else None
        if arc.at_most is not None:
            return arc.at_most.arc if isinstance(arc.at_most, AsManyAs) else None
        return arc.passes_on

    @staticmethod
    def allows(
        arc: Union[OutputArc, Reach], took: Optional[int] = None, *, times: int = 1,
    ) -> tuple[int, Optional[int]]:
        """The least and the most tokens one firing may produce along ``arc``, or,
        for a reach entry, its body may put into the place for each net taken, the
        most ``None`` for any. ``took`` is how many tokens the input arc it is
        counted by (``counted_by``) took in the firing, needed only where there is
        one: ``ValueError`` without it. An output arc that declares nothing carries
        exactly 1; a reach entry that declares nothing allows any number, none
        included, one that states a removal and no put none, and a least alone has
        any for its most. For a batch firing of ``times`` times (``Batches``) every
        fixed number is multiplied by ``times``, and one that follows an input arc is
        what that arc took in the whole firing."""
        least, most = Arcs._allows(arc, took)
        if times == 1:
            return least, most
        follows = Arcs.counted_by(arc)

        def scaled(number: int, declared: Any) -> int:
            return number if isinstance(declared, AsManyAs) else number * times

        if arc.count is not None:
            return scaled(least, arc.count), scaled(least, arc.count)
        if arc.at_most is not None:
            return least * times, None if most is None else scaled(most, arc.at_most)
        if follows is not None:  # passes on, with or without a least of its own
            return (least if arc.at_least is None else least * times), most
        return least * times, None if most is None else most * times

    @staticmethod
    def _allows(arc: Union[OutputArc, Reach], took: Optional[int] = None) -> tuple[int, Optional[int]]:
        """``allows`` for one firing that does its transition once."""
        if isinstance(arc, Reach) and not arc.states_a_put() and arc.states_a_removal():
            return 0, 0
        named = Arcs.counted_by(arc)
        if named is None:
            took = 0  # read by nothing below
        elif took is None:
            said = f"output arc {arc.name!r}" if isinstance(arc, OutputArc) else f"the reach of {arc.place!r}"
            raise ValueError(
                f"{said} carries as many tokens as input arc {named!r} took, so what it allows "
                f"depends on how many that arc took: give took"
            )

        def number(value: Union[int, str, AsManyAs]) -> Optional[int]:
            if isinstance(value, AsManyAs):
                return took
            return None if value == "any" else int(value)

        if arc.count is not None:
            exact = took if isinstance(arc.count, AsManyAs) else arc.count
            return exact, exact
        if arc.at_most is not None:
            return (arc.at_least or 0), number(arc.at_most)
        if arc.passes_on is not None:
            return (took if arc.at_least is None else arc.at_least), took
        if isinstance(arc, Reach):
            return (arc.at_least or 0), None
        return 1, 1

    @staticmethod
    def count_words(arc: Union[OutputArc, Reach]) -> str:
        """How many tokens ``arc``, an output arc or a reach entry, carries for each
        firing, in the drawing's words: ``1`` for an output arc that declares
        nothing; ``3`` and ``as many as parcels`` for an exact count; ``0..1``,
        ``2..12``, ``1..any`` and ``0..as many as parcels`` for a range. An arc
        that passes on and declares no count or most carries ``as many as`` the
        arc it passes on. A reach entry that declares no number allows ``0..any``,
        one with a least alone ``2..any``, and one that states a removal and no put
        ``0``."""

        def words(value: Union[int, str, AsManyAs]) -> str:
            return f"as many as {value.arc}" if isinstance(value, AsManyAs) else str(value)

        if isinstance(arc, Reach) and not arc.states_a_put() and arc.states_a_removal():
            return "0"
        if arc.count is not None:
            return words(arc.count)
        if arc.at_most is not None:
            return f"{arc.at_least or 0}..{words(arc.at_most)}"
        if arc.passes_on is not None:
            most = f"as many as {arc.passes_on}"
            return most if arc.at_least is None else f"{arc.at_least}..{most}"
        if isinstance(arc, Reach):
            return f"{arc.at_least or 0}..any"
        return "1"

    @staticmethod
    def removals(entry: Reach) -> tuple[int, Optional[int]]:
        """The least and the most tokens the body may remove at the place of a reach
        entry, for each net taken, the most ``None`` for any: an exact number, or a
        range, a least 0 unless given and a least alone having any for its most;
        ``(0, 0)`` where the entry states no removal."""
        if isinstance(entry.removes, int):
            return entry.removes, entry.removes
        least = entry.removes_at_least if isinstance(entry.removes_at_least, int) else 0
        if isinstance(entry.removes_at_most, int):
            return least, entry.removes_at_most
        if entry.removes_at_most == "any" or entry.removes_at_least is not None:
            return least, None
        return 0, 0

    @staticmethod
    def removal_words(entry: Reach) -> str:
        """What a reach entry removes, in the drawing's words, as ``count_words``
        writes a number: ``1`` and ``3`` for an exact removal, ``0..2`` and
        ``1..any`` for a range, ``0`` where it states none."""
        least, most = Arcs.removals(entry)
        if isinstance(entry.removes, int) or not entry.states_a_removal():
            return str(least)
        return f"{least}..{'any' if most is None else most}"

    @staticmethod
    def in_order(transition: "Transition") -> tuple[Union[InputArc, OutputArc], ...]:
        """A transition's arcs in the order the topology and the drawing list them,
        as the Rust library does: its input arcs as declared, its inhibitor arcs
        after the others, then its outputs. The arcs that take stand in the order
        a firing names the tokens they took."""
        return (
            *(arc for arc in transition.inputs if arc.does != "inhibit"),
            *(arc for arc in transition.inputs if arc.does == "inhibit"),
            *transition.outputs,
        )


class ReadOnlyConstants(Mapping[str, Any]):
    """A transition's constants as the program sees them, ``Transition.kwargs``:
    read-only, as the transition is frozen. An assignment, a
    deletion, ``update``, ``clear``, ``pop``, ``popitem``, ``setdefault`` and ``|=``
    are refused with ``TypeError``, saying to build a new transition with the change.

    It keeps a private deep copy of the values it was built with, checked as plain
    data JSON can hold (``Constants``), so a change to what was given changes
    nothing here. A list or a dict read from it is a copy of its own: changing it
    changes neither what is kept nor what a firing is handed. A body is handed its
    own copy of each constant at each firing (``Constants.handed``), of the type
    declared, as it is handed copies of its tokens. Equal to any mapping with the
    same items."""

    __slots__ = ("_transition", "_values", "_flat")

    def __init__(self, values: Mapping[str, Any], transition: Optional[str] = None) -> None:
        for name, value in values.items():
            if type(name) is not str:
                raise ValueError(
                    f"transition {transition!r} has a constant named {name!r}, of type {type(name).__name__}; a "
                    f"constant is named by a string, the keyword its body is handed it by"
                )
            Constants.ensure_plain(transition, name, value)
        self._transition = transition
        self._values: dict[str, Any] = deepcopy(dict(values))
        self._flat = all(type(value) not in (list, dict) for value in self._values.values())

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> core_schema.CoreSchema:
        """Kept as it is by a model (``Transition`` builds it), and written as a dict."""
        return core_schema.is_instance_schema(
            cls, serialization=core_schema.plain_serializer_function_ser_schema(
                lambda constants: Constants.handed(constants),
            ),
        )

    def __getitem__(self, name: str) -> Any:
        value = self._values[name]
        return deepcopy(value) if type(value) in (list, dict) else value

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"ReadOnlyConstants({self._values!r})"

    def __setitem__(self, name: str, value: Any) -> NoReturn:
        raise TypeError(_constants_words(self._transition, f"{name!r} cannot be set"))

    def __delitem__(self, name: str) -> NoReturn:
        raise TypeError(_constants_words(self._transition, f"{name!r} cannot be deleted"))

    def __ior__(self, other: Any) -> NoReturn:
        raise TypeError(_constants_words(self._transition, "nothing can be merged into them"))

    def update(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise TypeError(_constants_words(self._transition, "they cannot be updated"))

    def clear(self) -> NoReturn:
        raise TypeError(_constants_words(self._transition, "they cannot be cleared"))

    def pop(self, name: str, *default: Any) -> NoReturn:
        raise TypeError(_constants_words(self._transition, f"{name!r} cannot be popped"))

    def popitem(self) -> NoReturn:
        raise TypeError(_constants_words(self._transition, "none of them can be popped"))

    def setdefault(self, name: str, default: Any = None) -> NoReturn:
        raise TypeError(_constants_words(self._transition, f"{name!r} cannot be set by default"))


def _params_words(act: str) -> str:
    """Why a net's parameters refuse ``act``, and the library's calls that set them
    (``ReadOnlyParams``)."""
    return (
        f"a net's parameters are declared when it is built and set only through the library, so {act}: "
        f"NetParams.set(net, name, value), or the runtime's SetParam"
    )


class ReadOnlyParams(Mapping[str, Any]):
    """A net's parameters as a program reads them, ``net.params``: a read-only
    mapping over the net's own dict, which follows the net as they are set, equal
    to any mapping with the same items. Setting one, deleting one, ``update``,
    ``clear``, ``pop``, ``popitem``, ``setdefault`` and ``|=`` are refused with
    ``TypeError``, and assigning ``net.params`` with ``AttributeError`` (``Net``):
    a parameter is set with ``NetParams.set``. A value is handed as it is, not
    copied: a change made inside one, a list appended to, is not seen, as a change
    inside a token is not."""

    __slots__ = ("_values",)

    def __init__(self, values: Optional[Mapping[str, Any]] = None) -> None:
        self._values: dict[str, Any] = dict(values or {})

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> core_schema.CoreSchema:
        return cls.schema_for(handler)

    @classmethod
    def schema_for(cls, handler: Any = None) -> core_schema.CoreSchema:
        """Given as a mapping and copied, so that the net's dict is its own; written
        as a dict."""
        return core_schema.no_info_plain_validator_function(
            cls._given, serialization=core_schema.plain_serializer_function_ser_schema(dict),
        )

    @classmethod
    def _given(cls, values: Any) -> "ReadOnlyParams":
        if not isinstance(values, Mapping):
            raise ValueError(f"a net's parameters are given as a dict, not {type(values).__name__}")
        return cls(values._values if isinstance(values, ReadOnlyParams) else values)

    def __getitem__(self, name: str) -> Any:
        return self._values[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __contains__(self, name: object) -> bool:
        return name in self._values

    def __repr__(self) -> str:
        return repr(self._values)

    def __reduce__(self) -> tuple[Any, ...]:
        return ReadOnlyParams, (self._values,)

    def __setitem__(self, name: str, value: Any) -> NoReturn:
        raise TypeError(_params_words(f"{name!r} cannot be set here"))

    def __delitem__(self, name: str) -> NoReturn:
        raise TypeError(_params_words(f"{name!r} cannot be deleted"))

    def __ior__(self, other: Any) -> NoReturn:
        raise TypeError(_params_words("nothing can be merged into them"))

    def update(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise TypeError(_params_words("they cannot be updated here"))

    def clear(self) -> NoReturn:
        raise TypeError(_params_words("they cannot be cleared"))

    def pop(self, name: str, *default: Any) -> NoReturn:
        raise TypeError(_params_words(f"{name!r} cannot be popped"))

    def popitem(self) -> NoReturn:
        raise TypeError(_params_words("none of them can be popped"))

    def setdefault(self, name: str, default: Any = None) -> NoReturn:
        raise TypeError(_params_words(f"{name!r} cannot be set by default"))


def _constants_words(transition: Optional[str], act: str) -> str:
    """Why the constants of ``transition`` refuse ``act``, and what to do instead
    (``ReadOnlyConstants``)."""
    return (
        f"the constants of transition {transition!r} are read-only once it is built, so {act}: build a new "
        f"transition with the change, and a new net with it"
    )


class ExternalState(BaseModel):
    """What a transition marked ``reads_external_state`` reads that its net does not
    hold, a clock for one (``Transition.reads_external_state``). A net keeps what it
    worked out for each transition between calls (``KeptAnswers``) and works it out
    again only where a change can reach; a marked transition is asked again at every
    choice and every reading instead. Both parts are optional:

    - ``what``: a short text saying what is read, drawn on the transition.
    - ``recheck_every``: a positive ``timedelta``, how long its answer holds,
      counted on the net's clock from the reading as it is asked for: a run that
      waits, with nothing else to wake it, wakes when it has passed and asks again,
      for state nobody signals; one past the last instant a net's clock keeps never
      comes. Without it the program wakes the run when the outside thing changes.
      Anything but a positive ``timedelta`` is refused when the transition is built.

    ``Transition("Open", open_door, guard=Guards.function(after_nine),
    reads_external_state=ExternalState(what="the clock",
    recheck_every=timedelta(minutes=1)))``. Where outside state can be made a
    parameter or a token, that is the better way: it is then drawn and followed
    exactly. A frozen value."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    what: Optional[str] = None
    # Checked when the transition is built (``Transition``), so the refusal names it.
    recheck_every: Any = None

    if TYPE_CHECKING:
        def __init__(self, *, what: Optional[str] = None, recheck_every: Optional[datetime.timedelta] = None) -> None: ...

    @property
    def seconds(self) -> Optional[float]:
        """``recheck_every`` in seconds, or ``None`` when it is not stated."""
        return None if self.recheck_every is None else self.recheck_every.total_seconds()

    def words(self) -> str:
        """The mark as the drawing writes it: ``reads external state``, then ``: what``
        and ``, rechecked every <interval>`` when stated, each alone or both:
        ``reads external state, rechecked every 1s``."""
        said = "reads external state"
        if self.what is not None:
            said += f": {self.what}"
        if self.recheck_every is not None:
            said += f", rechecked every {Timings.length_words(self.recheck_every)}"
        return said


class Transition(PositionalArgsBaseModel):
    """A transition that executes a function when fired, with its arcs.

    Attributes:
        name: Unique identifier for the transition
        function: The function to execute when this transition fires
        inputs, outputs: Its arcs (``InputArc``, ``OutputArc``, made by ``Arcs``), in
            order, given by keyword alone: ``Transition("Bill", bill,
            inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("invoice",
            "Invoices")])``. Each is named, the inputs by the body's arguments; a
            name given twice in one direction is refused. Kept as tuples.
        placement_function: Given by keyword alone. Optional function that is handed
            what the body returned, as its one argument and nothing else, and answers a
            ``Placement``: an ordered list of output arc names and tokens, the order in
            which the tokens land. A function goes by its own name; a lambda, a partial
            or a callable object is named by ``Placements.function(f, name=...)``, and
            the name names one function in the net. It runs with the body, where the
            body runs, under its real-time limit and its tries, and what it raises
            fails the firing as the body raising would; it reads no net and changes
            none (``ResultsByArc.placed``). Its answer is judged as the firing lands.
            Read once built as a ``PlacementFunction``. Drawn, and sent in the topology.
        kwargs: Optional constants handed to the body by keyword: plain data that JSON
            can hold (``Constants``), checked when the transition is built and kept
            read-only (``ReadOnlyConstants``). A body is handed its
            own copy of each at each firing.
        inline: Given by keyword alone. ``False`` (the default): a synchronous body
            runs on a thread the library starts for it, so the engine can fail it on
            time and the event loop stays free. ``True``: it
            runs on the engine's own thread, and its real-time limit is checked when it
            returns. An async body runs on the event loop and cannot be inline.
        real_time_limit: Given by keyword alone. The seconds of real time, from its
            launch, one firing may take (``RealTimeLimits``): a number above zero and
            finite. Left out, the net's. ``None`` given is refused: no firing is
            unlimited.
        auto_concurrency: Given by keyword alone. The most of its firings that may be
            in flight at once: a whole number, at least 1, 1 by default
            (``EnablingDegrees``). Above 1 no order is promised between its firings,
            and two of them may read one token. Anything else is refused when the
            transition is built.
        per_thread: Given by keyword alone. How many of its bodies are counted for
            each thread of a run's capacity, each running on a thread of its own: a
            whole number, at least 1, 1 by default, checked as ``auto_concurrency`` is. Each of its bodies in
            flight on a thread uses ``1 / per_thread`` of the run's capacity
            (``BodyThreads``), so ``per_thread=10`` suits a body that mostly waits on
            the world outside. An inline body and an async body use no thread, and
            declaring another number for one is refused when it is built.
        guard: Optional ``Guard`` made by ``Guards``, never a bare function: a
            condition on a choice of tokens for the input arcs, enforced in every
            execution mode. The transition is enabled when some choice its arcs
            accept passes it, and fires the first that does (``Bindings``). It is
            handed the tokens of the arcs it names and the parameters it asks for,
            never the net, and changes no net (``Questions``). The tokens are the
            tokens themselves, never copies: changing one in a guard is bad practice
            and at the designer's own risk, which a frozen token type rules out.
        priority: A finite number, 0 unless given, or a ``Priority`` made by
            ``Priorities.function``, never a bare function. It holds transitions of
            lower priority in the net back: a transition is firable only while no
            transition of higher priority is firable or has a firing in flight
            (``Firable``). A boolean, text, an infinity and NaN are refused when the
            transition is built.
        group: The name of the group the transition is in, or None for none
            (``Net.groups``). Only drawings read it: it changes nothing
            about firing, selection or the transition's own name.
        reads_external_state: Given by keyword alone. An ``ExternalState`` when its
            guard, a filter of its arcs or its priority reads something the net does
            not hold, a clock for one; ``None`` (the default) otherwise. A net keeps
            what it worked out for each transition between calls (``KeptAnswers``), so
            a guard, a filter and a priority depend only on the tokens they are
            handed and the parameters they name, unless the transition carries this
            mark; a key function depends only on its token. A marked transition is
            asked again at every choice and every reading. Drawn, and sent in the
            topology.
        waits_for_launch: Given by keyword alone. ``False`` (the default): a firing launches
            as it is chosen. ``True``: a firing chosen is reserved, its tokens taken and its
            body not started, and waits for a launch (``NetOperations.launch``, the
            runtime's ``Launch``, a ``launch`` control), which a switched-off transition
            refuses, or a cancel (``NetOperations.cancel``): at the launch, and only then, its
            thread is taken, its parameters read and its real-time limit started. A reservation is
            refused nothing for want of a thread, counts against the auto-concurrency, holds
            no lower priority back and has no real-time limit (``Flights``). Drawn, and sent
            in the topology.
        timing: Given by keyword alone. A ``Timing`` made by ``Timings``, never a bare
            function, or ``None`` (the default) for an untimed transition. A timed
            transition is due at the instant its timing answers for its start, the
            reading of the net's clock when it was noted enabled or last chosen, and
            firable only from then (``TimedTransitions``). Drawn.
        net_time_deadline: Given by keyword alone. A ``Timing`` made by ``Timings``,
            never a bare function, or ``None`` (the default) for none: handed the
            instant of each firing's launch, it answers the instant on the net's clock
            by which that firing must have landed, ``Timings.after(...)`` for "within"
            and ``Timings.daily_at(...)`` for "by" (``NetTimeDeadlines``). It applies
            beside the real-time limit, and the first reached ends the firing. Drawn.
        tries: Given by keyword alone. How many times a firing's function may be
            started: a whole number, 1 or more, or ``None`` (the default) for the
            net's (``Net.tries``). A firing whose function fails, or runs past its
            real-time limit, while tries remain keeps its tokens and its room and is
            tried again once its wait is over (``Retries``). Drawn, and sent in the
            topology.
        wait_between_tries: Given by keyword alone. A ``Timing`` made by ``Timings``
            that a wait may be (``after``, ``every``, ``daily_at``, ``doubling``, or
            ``Timings.wait_function``), handed the instant a try was found failed and
            its number, or ``None`` (the default) for the net's, else doubling from
            one second. Refused where the transition's tries come to 1. Drawn, and
            sent in the topology.
        switched_off_when_failed: Given by keyword alone. ``True`` switches the
            transition off when one of its firings fails, a cancel excepted, and
            the failure then ends no run; ``False`` does not; ``None`` (the
            default) takes the net's (``Net.switched_off_when_failed``). Drawn, and
            sent in the topology.
        batch, batch_at_least, batch_at_most: Given by keyword alone. ``batch=True``,
            or either bound alone, declares batch firing (``Batches``): one firing does
            its transition several times, its ``times``, as many as the search finds a
            binding with what the earlier times take set aside, from ``batch_at_least``
            (1 unless declared) up to ``batch_at_most`` (``None``, any, unless
            declared). Each bound is a whole number, 1 or more, never a net
            parameter; a least above the most, and a bound beside ``batch=False``, are
            refused. Read once built: ``batch`` is ``True`` on a batch transition and
            ``batch_at_least`` its least, ``None`` on any other. Every arc of it that
            takes declares a list of a number, and its body gives a list along every
            output arc. Drawn, and sent in the topology.

    A transition is frozen once built, as in the Rust library:
    setting or deleting any of its attributes raises ``AttributeError``, and its
    constants are read-only. A change is a new transition, built with its checks,
    and a new net built with it; ``model_copy(update=...)`` builds one so.
    """
    model_config = {"extra": "forbid", "frozen": True}
    # Not hashable, as before it was frozen: a hash of its fields would fail on a
    # transition with constants, which are a mapping.
    __hash__ = None  # type: ignore[assignment]

    _keyword_only: ClassVar[frozenset[str]] = frozenset(
        {
            "placement_function", "inputs", "outputs", "inline", "real_time_limit", "auto_concurrency", "per_thread",
            "reads_external_state", "waits_for_launch", "timing", "net_time_deadline", "tries",
            "wait_between_tries", "switched_off_when_failed", "batch", "batch_at_least", "batch_at_most",
        },
    )
    name: str
    function: Callable
    placement_function: Optional[PlacementFunction] = None
    kwargs: Optional[ReadOnlyConstants] = None
    guard: Optional[Guard] = None
    priority: Union[float, Priority] = 0.0
    group: Optional[str] = None
    inputs: tuple[InputArc, ...] = ()
    outputs: tuple[OutputArc, ...] = ()
    # Process-level parallelism is the function's own concern (bring your own process
    # pool inside the body): the engine never pickles a token.
    inline: bool = False
    real_time_limit: Optional[float] = None
    auto_concurrency: int = 1
    per_thread: int = 1
    reads_external_state: Optional[ExternalState] = None
    waits_for_launch: bool = False
    timing: Optional[Timing] = None
    net_time_deadline: Optional[Timing] = None
    tries: Optional[int] = None
    wait_between_tries: Optional[Timing] = None
    switched_off_when_failed: Optional[bool] = None
    batch: bool = False
    batch_at_least: Optional[int] = None
    batch_at_most: Optional[int] = None

    if TYPE_CHECKING:
        # The constructor as it is at runtime (PositionalArgsBaseModel).
        def __init__(
            self,
            name: str,
            function: Callable,
            kwargs: Optional[Mapping[str, Any]] = None,
            guard: Optional[Guard] = None,
            priority: Union[float, Priority] = 0.0,
            group: Optional[str] = None,
            *,
            placement_function: Optional[Union[Callable[[Any], Placement], PlacementFunction]] = None,
            inputs: Sequence[InputArc] = (),
            outputs: Sequence[OutputArc] = (),
            inline: bool = False,
            real_time_limit: Optional[float] = None,
            auto_concurrency: int = 1,
            per_thread: int = 1,
            reads_external_state: Optional[ExternalState] = None,
            waits_for_launch: bool = False,
            timing: Optional[Timing] = None,
            net_time_deadline: Optional[Timing] = None,
            tries: Optional[int] = None,
            wait_between_tries: Optional[Timing] = None,
            switched_off_when_failed: Optional[bool] = None,
            batch: bool = False,
            batch_at_least: Optional[int] = None,
            batch_at_most: Optional[int] = None,
        ) -> None: ...

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(_frozen_words(self, name, "set on it"))

    def __delattr__(self, name: str) -> None:
        raise AttributeError(_frozen_words(self, name, "deleted from it"))

    def model_copy(self, *, update: Optional[Mapping[str, Any]] = None, deep: bool = False) -> Self:
        """A copy of the transition; with ``update``, a new transition built from its
        fields and the changes, through every check a transition is built with: a change the
        constructor refuses is refused, a field it does not have included."""
        if not update:
            return super().model_copy(deep=deep)
        fields = {name: self.__dict__[name] for name in self.model_fields_set}
        fields.update(update)
        changed = type(self)(**fields)
        return deepcopy(changed) if deep else changed

    @field_validator("kwargs", mode="before")
    @classmethod
    def _constants(cls, value: Any, info: ValidationInfo) -> Any:
        """A mapping of names to plain data JSON can hold, kept read-only
        (``ReadOnlyConstants``); a transition's own read-only constants, given to
        another, are checked and kept afresh."""
        if value is None:
            return None
        name = info.data.get("name")
        if not isinstance(value, Mapping):
            raise ValueError(
                f"the constants of transition {name!r} are {_short_repr(value)}, of type {type(value).__name__}; "
                f"they are a dict of names to plain data JSON can hold"
            )
        return ReadOnlyConstants(value, name)

    @model_validator(mode="after")
    def check_names(self) -> "Transition":
        """No name of the transition is empty: its own, its group's and each of its
        keywords'. No name is given to two of its input arcs, or
        to two of its output arcs: a body's argument, and its result, is one."""
        _ensure_named(self.name, "a transition")
        _ensure_named(self.group, f"the group of transition {self.name!r}")
        for keyword in self.kwargs or ():
            _ensure_named(keyword, f"a keyword of transition {self.name!r}")
        for direction, arcs in (("input", self.inputs), ("output", self.outputs)):
            seen: set[str] = set()
            for arc in arcs:
                if arc.name in seen:
                    raise ValueError(
                        f"transition {self.name!r} has two {direction} arcs named {arc.name!r}; each of its "
                        f"{direction} arcs has a name of its own"
                    )
                seen.add(arc.name)
        if any(arc.name == FIRING_ARGUMENT for arc in self.inputs) or FIRING_ARGUMENT in (self.kwargs or {}):
            raise ValueError(
                f"transition {self.name!r} names an input arc or a constant {FIRING_ARGUMENT!r}, which is the "
                f"argument by which a body asks for its firing; name it otherwise"
            )
        return self

    @model_validator(mode="after")
    def check_output_counts(self) -> "Transition":
        """An output arc names, by ``as_many_as`` or ``passes_on``, only an input
        arc of the transition that takes. One that passes on the tokens of an arc
        follows no other arc's number with ``as_many_as``, and where that arc
        takes a number it declares no count, least or fixed most above that
        number, since it cannot pass on more than the arc took."""
        inputs = {arc.name: arc for arc in self.inputs}
        for arc in self.outputs:
            Transition._ensure_numbers_follow(
                arc, f"output arc {arc.name!r} of transition {self.name!r}", inputs, "an output arc", "arc",
            )
        return self

    @model_validator(mode="after")
    def check_reach_counts(self) -> "Transition":
        """A reach entry names, by ``as_many_as`` or ``passes_on``, only an input
        arc of the transition that takes, as an output arc does
        (``check_output_counts``); and one whose number follows an input arc, or
        that passes on, stands on an arc that takes exactly one token, since its
        numbers are for each net taken and as many as an arc took could not be met
        for each of several."""
        inputs = {arc.name: arc for arc in self.inputs}
        for arc in self.inputs:
            for reach in arc.reaches:
                said = f"the reach of {reach.place!r} on input arc {arc.name!r} of transition {self.name!r}"
                Transition._ensure_numbers_follow(reach, said, inputs, "a reach", "entry")
                follows = Arcs.counted_by(reach)
                if follows is not None and Arcs.weight(arc) != 1:
                    how = (
                        f"passes on the tokens of input arc {reach.passes_on!r}" if follows == reach.passes_on
                        else f"carries as many as input arc {follows!r} took"
                    )
                    takes = "every token" if arc.list_of == "all" else f"{arc.list_of} tokens"
                    raise ValueError(
                        f"{said} {how}, but input arc {arc.name!r} takes {takes}: a reach's numbers are for each "
                        f"net taken, and as many as an arc took for each of several nets could not be met. Take one "
                        f"token along {arc.name!r}, or declare a fixed number"
                    )
        return self

    @staticmethod
    def _ensure_numbers_follow(
        declared: Union[OutputArc, Reach], said: str, inputs: Mapping[str, InputArc], noun: str, kind: str,
    ) -> None:
        """What ``declared``, an output arc or a reach entry, named by ``said`` and
        called ``noun`` and its ``kind`` in the messages, may follow of ``inputs``,
        its transition's input arcs by name (``check_output_counts``)."""
        takers = [name for name, arc in inputs.items() if arc.does == "take"]
        named = [
            (value.arc, f"carries as many as input arc {value.arc!r} took")
            for value in (declared.count, declared.at_most) if isinstance(value, AsManyAs)
        ]
        if declared.passes_on is not None:
            named.append((declared.passes_on, f"passes on the tokens of input arc {declared.passes_on!r}"))
        for name, how in named:
            source = inputs.get(name)
            if source is None:
                raise ValueError(
                    f"{said} {how}, which is not an input arc of the transition; name one of its input arcs "
                    f"that take: {', '.join(repr(each) for each in takers) or 'it has none'}"
                )
            if source.does != "take":
                raise ValueError(
                    f"{said} {how}, but {NetCheck.arc_words(source)} does not take: {noun} names only an "
                    f"input arc that takes, since a token read stays in its place. Name an arc that takes"
                )
        for what, value in (("count", declared.count), ("at_most", declared.at_most)):
            if declared.passes_on is not None and isinstance(value, AsManyAs) and value.arc != declared.passes_on:
                raise ValueError(
                    f"{said} passes on the tokens of input arc {declared.passes_on!r}, but declares "
                    f"{what}=Arcs.as_many_as({value.arc!r}): a passed-on {kind}'s number can follow only the arc "
                    f"it passes on. Declare Arcs.as_many_as({declared.passes_on!r}) or a fixed number"
                )
        source = inputs.get(declared.passes_on) if declared.passes_on is not None else None
        if source is None:
            return
        took = Arcs.weight(source)
        if took == "all":
            return
        for what, value in (("count", declared.count), ("at_least", declared.at_least), ("at_most", declared.at_most)):
            if isinstance(value, int) and value > took:
                raise ValueError(
                    f"{said} passes on the tokens of input arc {source.name!r}, which takes {took}, "
                    f"but declares {what}={value}: it cannot pass on more than that arc took. Declare "
                    f"{took} or fewer, or leave the number out to pass on all it took"
                )

    @model_validator(mode="after")
    def check_how_it_runs(self) -> "Transition":
        """An async body runs on the event loop and cannot be declared inline:
        only a synchronous body is run on a thread or inline. A body that runs on
        no thread declares no ``per_thread`` but 1. An async generator function is
        no body (``AsyncFunctions``)."""
        if AsyncFunctions.is_async_generator(self.function):
            raise ValueError(
                f"transition {self.name!r} has the body {TypeNames.callable_name(self.function)!r}, an async "
                f"generator function, which gives a value at each step of its iteration; a body gives its one "
                f"result as it returns. Write it as a coroutine function, async def without yield, that returns it"
            )
        if self.inline and AsyncFunctions.is_async(self.function):
            raise ValueError(
                f"transition {self.name!r} declares its body inline, but the body is async: an async body runs on "
                f"the event loop, where its limit can be kept, and cannot be declared inline"
            )
        if self.per_thread != 1 and not BodyThreads.needs_one(self):
            how = "inline, on the engine's own thread" if self.inline else "async, on the event loop"
            raise ValueError(
                f"transition {self.name!r} declares per_thread={self.per_thread}, but its body runs {how}, using no "
                f"thread of a run and none of its capacity; per_thread says how many of its bodies are counted for "
                f"each thread of the run's capacity, so leave it out"
            )
        return self

    @field_validator("real_time_limit", mode="before")
    @classmethod
    def _a_real_time_limit(cls, value: Any, info: ValidationInfo) -> Any:
        """A limit given is a number above zero and finite (``RealTimeLimits``); one
        left out is the net's."""
        return RealTimeLimits.checked(value, f"transition {info.data.get('name')!r}")

    @field_validator("auto_concurrency", mode="before")
    @classmethod
    def _an_auto_concurrency(cls, value: Any, info: ValidationInfo) -> Any:
        """A whole number, at least 1: a boolean, a number of another type, ``None``
        and text are refused, as are 0 and below."""
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(
                f"the auto_concurrency of transition {info.data.get('name')!r} is {value!r}; it is a whole number, "
                f"at least 1: the most of its firings that may be in flight at once"
            )
        return value

    @field_validator("per_thread", mode="before")
    @classmethod
    def _a_per_thread(cls, value: Any, info: ValidationInfo) -> Any:
        """A whole number, at least 1, refused as ``auto_concurrency`` refuses."""
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(
                f"the per_thread of transition {info.data.get('name')!r} is {value!r}; it is a whole number, at "
                f"least 1: how many of its bodies are counted for each thread of the run's capacity, each running on a "
                f"thread of its own"
            )
        return value

    @field_validator("waits_for_launch", mode="before")
    @classmethod
    def _waits_for_launch(cls, value: Any, info: ValidationInfo) -> Any:
        """``True`` or ``False``: anything else, a number or text among them, is refused."""
        if not isinstance(value, bool):
            raise ValueError(
                f"the waits_for_launch of transition {info.data.get('name')!r} is {value!r}; it is True or False"
            )
        return value

    @field_validator("reads_external_state", mode="before")
    @classmethod
    def _an_external_state(cls, value: Any, info: ValidationInfo) -> Any:
        """An ``ExternalState`` or nothing, whose ``recheck_every``, when stated, is a
        ``timedelta`` above zero; anything else is refused naming the transition."""
        if value is None:
            return None
        name = info.data.get("name")
        if not isinstance(value, ExternalState):
            raise TypeError(
                f"the reads_external_state of transition {name!r} is an ExternalState, not {type(value).__name__}"
            )
        interval = value.recheck_every
        if interval is not None and (not isinstance(interval, datetime.timedelta) or interval <= datetime.timedelta(0)):
            raise ValueError(
                f"transition {name!r} reads external state rechecked every {interval!r}; recheck_every is a positive "
                f"length of time, a timedelta above zero"
            )
        return value

    @field_validator("tries", mode="before")
    @classmethod
    def _tries(cls, value: Any, info: ValidationInfo) -> Any:
        """A whole number, 1 or more, or nothing for the net's (``Retries.checked_tries``)."""
        return None if value is None else Retries.checked_tries(value, f"transition {info.data.get('name')!r}")

    @field_validator("wait_between_tries", mode="before")
    @classmethod
    def _a_wait(cls, value: Any, info: ValidationInfo) -> Any:
        """A ``Timing`` a wait may be, or nothing for the net's (``Retries.checked_wait``)."""
        return None if value is None else Retries.checked_wait(value, f"transition {info.data.get('name')!r}")

    @field_validator("switched_off_when_failed", mode="before")
    @classmethod
    def _switched_off_when_failed(cls, value: Any, info: ValidationInfo) -> Any:
        """``True``, ``False`` or nothing for the net's: anything else is refused."""
        if value is not None and not isinstance(value, bool):
            raise ValueError(
                f"the switched_off_when_failed of transition {info.data.get('name')!r} is {value!r}; it is True, "
                f"False or None for the net's"
            )
        return value

    @field_validator("batch", mode="before")
    @classmethod
    def _batch(cls, value: Any, info: ValidationInfo) -> Any:
        """``True`` or ``False``: anything else, a number or text among them, is refused."""
        if not isinstance(value, bool):
            raise ValueError(f"the batch of transition {info.data.get('name')!r} is {value!r}; it is True or False")
        return value

    @field_validator("batch_at_least", "batch_at_most", mode="before")
    @classmethod
    def _a_batch_bound(cls, value: Any, info: ValidationInfo) -> Any:
        """A whole number, 1 or more, or nothing: a boolean, a number of another type,
        text and a net parameter are refused, as are 0 and below."""
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            what = "the fewest" if info.field_name == "batch_at_least" else "the most"
            parameter = ", never a net parameter" if type(value).__name__ == "Parameter" else ""
            raise ValueError(
                f"the {info.field_name} of transition {info.data.get('name')!r} is {value!r}; it is a whole "
                f"number, 1 or more{parameter}: {what} times one batch firing does its transition"
            )
        return value

    @model_validator(mode="after")
    def check_batch(self) -> "Transition":
        """Batch firing (``Batches``): ``batch=True`` or either bound alone declares
        it, and a batch transition reads ``batch=True`` and its least, 1 unless
        declared. Refused: a least above the most, and a bound beside ``batch=False``.
        On a batch transition, refused too: an arc that takes all, a reach entry, an
        arc that takes a number and declares no list, and no arc that takes a number
        at all."""
        bounds = [
            f"{name}={getattr(self, name)}" for name in ("batch_at_least", "batch_at_most")
            if getattr(self, name) is not None
        ]
        if bounds and "batch" in self.model_fields_set and not self.batch:
            raise ValueError(
                f"transition {self.name!r} declares batch=False beside {' and '.join(bounds)}; a bound declares "
                f"batch firing, so leave batch out or declare it True"
            )
        least, most = self.batch_at_least, self.batch_at_most
        if least is not None and most is not None and least > most:
            raise ValueError(
                f"transition {self.name!r} declares batch_at_least={least} above batch_at_most={most}; the fewest "
                f"times one batch firing does its transition is no more than the most"
            )
        if not (self.batch or bounds):
            return self
        # Read once built: a batch transition says so, and its least is 1 unless declared.
        self.__dict__["batch"] = True
        if least is None:
            self.__dict__["batch_at_least"] = 1
        said = f"transition {self.name!r} fires in batches"
        for arc in self.inputs:
            if arc.does != "take":
                continue
            if arc.list_of == "all":
                raise ValueError(
                    f"{said}, but input arc {arc.name!r} takes all; a batch firing takes a number of tokens each "
                    f"time, so an arc of it that takes declares a number: list_of=n"
                )
            if arc.reaches:
                raise ValueError(
                    f"{said}, but input arc {arc.name!r} declares a reach; a batch transition declares no reach "
                    f"into the nets its tokens carry"
                )
            if arc.list_of is None:
                raise ValueError(
                    f"{said}, but input arc {arc.name!r} takes one token and declares no list; along an arc that "
                    f"takes, a batch firing hands its body a list of its times times the arc's weight, so the arc "
                    f"declares a list: list_of=1 for one token each time"
                )
        if not any(arc.does == "take" for arc in self.inputs):
            raise ValueError(
                f"{said}, but none of its input arcs takes a number of tokens; its times are counted in the tokens "
                f"each time takes, so one arc of it at least takes a number: Arcs.take(..., list_of=n)"
            )
        return self

    @field_validator("timing", "net_time_deadline", mode="before")
    @classmethod
    def _a_timing(cls, value: Any, info: ValidationInfo) -> Any:
        """A ``Timing`` or nothing: a bare function is refused with what to write, and
        a timing only a wait between tries may be (``Timing.wait_only``)."""
        if isinstance(value, Timing) and value.wait_only:
            said = "timing" if info.field_name == "timing" else "net-time deadline"
            raise ValueError(
                f"the {said} of transition {info.data.get('name')!r} is {value.function!r}, which only a wait between "
                f"tries may be, handed the number of the try that failed; a {said} is handed one instant"
            )
        if value is None or isinstance(value, Timing):
            return value
        timing = info.field_name == "timing"
        said = f"the {'timing' if timing else 'net-time deadline'} of transition {info.data.get('name')!r}"
        if callable(value):
            handed = "the instant its transition became enabled" if timing else "the instant of its firing's launch"
            raise TypeError(
                f"{said} is a Timing made by Timings, not a bare function: Timings.function(f) for a function handed "
                f"{handed} and the parameters its other arguments name"
            )
        raise TypeError(f"{said} is a Timing made by Timings (after, every, daily_at, function), not {type(value).__name__}")

    @field_validator("placement_function", mode="before")
    @classmethod
    def _a_placement_function(cls, value: Any, info: ValidationInfo) -> Any:
        """A ``PlacementFunction`` or nothing: a function given alone is named by its
        own name (``Placements.function``), and one without a name of its own, a
        lambda, a partial or a callable object, is refused with what to write."""
        if value is None or isinstance(value, PlacementFunction):
            return value
        said = f"the placement function of transition {info.data.get('name')!r}"
        if not callable(value):
            raise TypeError(f"{said} is a function, not {type(value).__name__}")
        own = getattr(value, "__name__", None)
        if not isinstance(own, str) or own == "<lambda>":
            raise ValueError(
                f"{said} is a lambda, a partial or a callable object, which has no name of its own: name it with "
                f"Placements.function(f, name=\"...\"), or define the function with def"
            )
        return Placements.function(cast(Callable[[Any], Placement], value))

    @field_validator("guard", mode="before")
    @classmethod
    def _a_guard(cls, value: Any, info: ValidationInfo) -> Any:
        """A ``Guard`` or nothing: a bare function is refused with what to write."""
        if value is not None and not isinstance(value, Guard):
            said = f"the guard of transition {info.data.get('name')!r}"
            if callable(value):
                raise TypeError(
                    f"{said} is a Guard made by Guards, not a bare function: Guards.function(f) for a function "
                    f"that names the input arcs and parameters it asks for as its arguments. A guard is handed "
                    f"those, never the net"
                )
            raise TypeError(f"{said} is a Guard made by Guards, not {type(value).__name__}")
        return value

    @field_validator("priority", mode="before")
    @classmethod
    def _a_priority(cls, value: Any, info: ValidationInfo) -> Any:
        """A finite number, kept as a float, or a ``Priority``: a boolean, text, an
        infinity, NaN, ``None`` and a bare function are refused."""
        if isinstance(value, Priority):
            return value
        said = f"the priority of transition {info.data.get('name')!r}"
        if callable(value):
            raise TypeError(
                f"{said} is a number or a Priority made by Priorities.function, not a bare function: "
                f"Priorities.function(f) for a function that names the input arcs and parameters it asks for as its "
                f"arguments. A priority is handed those, never the net"
            )
        number = Firable.number(value)
        if number is None:
            raise ValueError(
                f"{said} is {value!r}; it is a finite number, a whole number or one with a fraction (never true or "
                f"false), or a Priority made by Priorities.function. Left out, it is 0"
            )
        return number


class Net(BaseModel):
    """A Petri net that can be executed.

    Attributes:
        places: Collection of places that hold tokens
        transitions: Collection of transitions that transform tokens, each with
            its arcs (``Transition.inputs``, ``Transition.outputs``)
        last_landed: The name of the transition of this net whose firing landed
            most recently, in the order the net records its ``Landed``, or None
            before any landing. A failed firing leaves it as it was, and a firing
            inside a net within this one sets that net's, never this one's.
            Observers that must see every firing read the counts
            (``FiringCounts``) or the events instead.
        transition_selector: The net's one selector, a ``Selector`` made by
            ``Selectors.function`` and given when the net is built
            (``NetOperations.build``), or None. It chooses one of the transitions
            that are firable and can launch now, which share one priority, handed
            their names and the parameters it asks for, never the net
            (``Selection``). Without one, ``tie_break`` chooses.
        tie_break: Which of the transitions offered the net fires when it has no
            selector: those firable that can launch now, which share one priority.
            ``"first_declared"`` (default) prefers the first-defined one;
            ``"last_declared"`` prefers the last-defined one; ``"round_robin"``
            prefers the first one declared *after* the
            transition the tie-break chose last in this net (its cursor),
            wrapping to the first when none follows, and the first declared when
            there is no cursor yet (a fresh net, a copy, or one loaded from its saved
            form: the cursor is kept in memory only, never saved). With FIFO places the
            three give different schedules for a pipeline: first-declared processes
            it in batches (every token through stage one before any reaches stage
            two), last-declared lets each token flow through before the next
            enters, and round robin alternates the stages. Neither is more correct,
            so it is a setting, and the default keeps the original behaviour. The
            cursor is running state; a net's selector neither reads nor moves it.
            Each net, inner nets included, has its own setting and its own cursor.

        The tie-break and the selector are fixed when the net is built:
        assigning either raises ``AttributeError``. Its topology sends
        them (``tie_break``, and ``selector`` where it has one) and its drawing
        shows the one in force when it is not the default.
        real_time_limit: The seconds of real time a firing of any of its transitions
            may take, unless the transition declares its own (``RealTimeLimits``);
            five minutes unless the definition says otherwise.
        tries, wait_between_tries, switched_off_when_failed: What a firing of each of
            its transitions that declares none of its own does when it fails
            (``Retries``): 1 try, doubling from one second between tries, and not
            switched off, unless the definition says otherwise. A net inside takes
            nothing from the net around it.
        next_token_id: The id the next new token to enter a place will get. A
            token gets a stable integer id when it first enters a place of this net
            (seed tokens at construction, in place order, from 1; then deposits,
            ``Extend`` and ``SetTokens``), and no other token ever gets it. It keeps
            the id while it rests in a place, when a failed firing puts it back, and
            when a body passes it on (``PassOn``) to another place of this net; a token
            passed on into another net takes an id of that net. A place keeps its
            tokens in order of arrival, which a token passed on joins as the newest,
            or, passed on to the place it was taken from, where it stood, so ids
            need not rise along a place. Read them with ``place.token_ids``;
            find one with ``TokenIds.locate``.
        record_events: When True the engine and the runtime append event records
            (``petritype.core.events``) to the net, read with ``drain_events()``.
            Off by default, so a program that never drains does not grow a list
            for ever. Id bookkeeping happens either way. Inner nets (``NestedNets``)
            follow the outer net's setting, and their events are drained into
            the outer log wrapped as ``Nested`` records. It can be switched on and
            off at any time. A net that keeps no record, has no observer and is
            inside no net observed with ``inside`` makes no event
            (``NetEvents``, ``NetOperations.observe``).
        params: Net-level parameters by name, declared at construction (through
            ``build(params=...)``) and handed to the guards, priorities and
            selector that ask for them. A body receives a net parameter as a
            keyword argument when it declares a parameter of that name that no
            ``kwargs`` entry supplies; an input arc named as a parameter is refused
            when the net is built. Read as a ``ReadOnlyParams``; set one with
            ``NetParams.set``, which records ``ParamChanged``; the runtime's
            ``SetParam`` command and the protocol's ``set_param`` go through it.
            An inner net's parameters are the program's and the runner's to set
            (a capacity); a body of the net around it reads them and may not set
            them (``EncapsulatedNets``).
        net_id: This net's own id, minted from a counter shared by every net
            built in the process. It is what names an inner net stably across the
            moves of the token that holds it (``Nested.nested_id``): an outer token
            that is taken and put back gets a new token id, the net inside it keeps
            its ``net_id``. A copy of a net shares its id until re-minted.
        template: The name of the template (``Templates``) that built this net,
            if one did; what a saved nested token records so the net can be rebuilt.
        switched_off: The net's transition switches, a frozenset: a transition
            named here is switched off and not enabled. ``NetOperations.switch_on``
            and ``switch_off`` change it, and so do the runtime's ``SwitchOn`` and
            ``SwitchOff`` commands and the protocol runner's ``switch_on`` and
            ``switch_off``, through them; it is loaded from and saved as the
            ``switched_on`` map of the net's JSON form.
        exposed: Whether the net declares itself exposed, given in its
            definition (``build(exposed=True)``). Every other net is
            **encapsulated** (``is_encapsulated``): from outside it, tokens are put, taken and
            replaced only at its ports (``EncapsulatedNets``). An exposed net lets anyone
            outside write to any of its places; it exposes the places only, not the
            knobs, and not the nets inside it, each of which has its own rule: the
            program reaches a net inside an exposed net as that net's rule allows,
            and reaches nothing inside an encapsulated one. Part
            of the definition: a copy, a duplicate and a net restored from its template
            keep it, and a saved form does not mention it.

    Encapsulated nets (``EncapsulatedNets``): every net is encapsulated unless its definition declares
    it exposed. Outside a net are a body, guard or key function of a transition of the
    net around it, the program and its drivers, and the runner's requests; inside it
    are its own transitions, the handlers of its own controls, the tokens its
    definition starts it with, and the engine's own moves. An encapsulated net refuses a
    write from outside at a place that is not one of its ports with
    ``EncapsulatedNetError``, and a body writes only the places its arc names in
    ``reaches``, ports of an encapsulated net (``UndeclaredReachError``). A body of the net around a net cannot set its knobs, fire it by
    name, load a marking into it, drain its events, move its tie-break cursor or
    press its controls while it holds it (``HeldByBodyError``). A guard,
    a priority, a timing, a key function, a selector and a placement function change
    no net at all (``ReadOnlyError``, ``Questions``), and a placement function reads
    none either (``NotCarriedError``). Reading
    and stepping stay allowed to everyone, and the whole-state acts to the program.
    A place's tokens, ``params`` and ``switched_off`` are read-only to a program
    (``ReadOnlyTokens``, ``ReadOnlyParams``, a frozenset), so the rule holds through
    the library's own functions, the runtime's commands and the runner.

    JSON form: a net dumps (in JSON mode) as, and validates from, its saved form
    ``{template, marking, params, switched_on}`` (``petritype.core.serialisation``),
    so a pydantic token type with a ``Net`` field has the JSON form
    of a nested token (PROTOCOL.md §12.5) with no further work; validating one
    needs the template registered. A deep copy of a net is a new net with its
    own ``net_id``.

    Deep stepping: ``NetOperations.fire`` naming none (so the sequential ``Runner``
    and the protocol runner's ``step`` too) makes one deep step, which fires at most
    one transition in this net or in a net inside its
    tokens or its subnet places, in the order each such place's ``stepping`` rule
    gives (``NestedNets``, PROTOCOL.md §12.3).

    Subnet places: ``places`` may hold ``SubnetPlace`` entries beside the
    ``Place`` ones, each holding a net of its own for this net's whole
    life. This net's arcs reach a subnet through its port places only, named by
    ``Port(subnet place, port)``; ``place_named`` takes such a pair too, and
    ``subnet`` gives the net a subnet place holds.

    Groups: a place, a subnet place or a transition may name the group it is in
    (``group=``), and ``groups`` lists the net's groups in order. Only drawings
    read them.

    Clock: a net and every net inside it go by one clock (``Clock``), chosen when the
    outermost net is built and real unless said; every instant the net tells is read
    from it (``NetOperations.now``, ``NetClocks``).
    """
    places: Sequence[Union[Place, "SubnetPlace"]]
    transitions: Sequence[Transition]
    # The transition of this net whose firing landed most recently (``NetEvents._record_landed``),
    # or None before any landing, so a drawing can mark what just landed without inferring it
    # from token counts (ambiguous for self-loops). Neither a save nor a copy keeps it.
    last_landed: Optional[str] = None
    # Names of the transitions with a firing in flight: launched, its inputs taken, and not
    # yet landed or failed, each named once however many of its firings are in flight
    # (``FiringCounts.in_flight`` counts them, ``Flights``).
    # Writers always assign a fresh set, so a reader on another thread sees a whole value.
    # The renderer lights these "in flight" transitions distinctly.
    in_flight: set[str] = Field(default_factory=set)
    transition_selector: Optional[Selector] = None
    tie_break: Literal["first_declared", "last_declared", "round_robin"] = "first_declared"
    # The real-time limit of each of its transitions that declares none, in seconds
    # (``RealTimeLimits``); part of the definition, given by ``build(real_time_limit=...)``.
    real_time_limit: float = DEFAULT_REAL_TIME_LIMIT
    # What a firing of each of its transitions that declares none does when it fails
    # (``Retries``): its tries, the wait between them, and whether its transition is
    # switched off; part of the definition, given by ``build(...)``.
    tries: int = 1
    wait_between_tries: Optional[Timing] = None
    switched_off_when_failed: bool = False
    # Monotonic token-id counter; see the class docstring. Never reset except by
    # constructing a new net.
    next_token_id: int = 1
    record_events: bool = False
    # Declared a ``Mapping``, so that a type checker flags an edit before it runs; held as
    # a ``ReadOnlyParams``.
    params: Annotated[Mapping[str, Any], GetPydanticSchema(lambda _, handler: ReadOnlyParams.schema_for(handler))] = Field(
        default_factory=ReadOnlyParams,
    )
    net_id: int = 0
    template: Optional[str] = None
    switched_off: frozenset[str] = Field(default_factory=frozenset)
    exposed: bool = False
    # Event records waiting to be drained; never dumped with the model.
    _events: list[Event] = PrivateAttr(default_factory=list)
    # The events kept for the nets around, while one of them keeps its record, until the
    # net around gathers them into its own (``NestedNets.drain``): apart
    # from this net's own record, which its own switch keeps.
    _lifting: list[Event] = PrivateAttr(default_factory=list)
    # The program's observers of this net (``NetOperations.observe``), in the order
    # attached; every change assigns a fresh list, so a call in progress goes on with the
    # list it began with. Kept in memory only: neither saved, copied nor pickled.
    _observers: list["Observation"] = PrivateAttr(default_factory=list)
    # The id the next firing of this net will get (``FiringIds``): from 1, on through a
    # reset of the protocol runner, which carries it over. Kept in memory only: a
    # restored, copied or unpickled net counts from 1.
    _next_firing_id: int = PrivateAttr(default=1)
    # The four counts of each transition's firings (``FiringCounts``), by name, each
    # ``[reserved, launched, landed, failed]``; a transition never chosen is absent. A
    # save keeps landed and failed, and a restore, a deep copy and a pickle make
    # reserved and launched their sum.
    _counts: dict[str, list[int]] = PrivateAttr(default_factory=dict)
    # Each parameter's kind, by name, which a value it is set to keeps
    # (``NetParams._kept_kind``): a type, and whether ``None`` serves too; the type
    # ``NoneType`` for a parameter built as ``None`` with no declared kind, which takes any.
    _param_kinds: dict[str, tuple[type, bool]] = PrivateAttr(default_factory=dict)
    # The token counter as the net's building left it: a restore of its save, and so a
    # copy, numbers its tokens from here (``TokenIds._renumber``).
    _counter_at_build: int = PrivateAttr(default=1)
    # The firings of this net in flight, by id, each with its transition's name and the
    # priority worked out at its launch (``Firable``): from its ``Launched`` until its
    # ``Landed`` or ``Failed``. A deep copy and a pickle keep none: they carry no firing in flight.
    _flights: dict[int, tuple[str, float]] = PrivateAttr(default_factory=dict)
    # The firings of this net in flight that a call of the library lands (``Flights``),
    # by id in the order launched: each until it lands or fails. Kept in
    # memory only: neither saved, copied nor pickled.
    _live: dict = PrivateAttr(default_factory=dict)
    # The waits at a body's return on this net (``NetOperations.until_returned``), each
    # told by a launch in this net or a net inside it to look again; every change assigns
    # a fresh list. Kept in memory only: neither saved, copied nor pickled.
    _wakes: list = PrivateAttr(default_factory=list)
    # The runs going on this net, each told of every count that moves and every firing
    # that fails in the net or a net inside it (``Flights.watch``); every change assigns
    # a fresh list. Kept in memory only: neither saved, copied nor pickled.
    _runs: list = PrivateAttr(default_factory=list)
    # The cap stated by the last call that launched in this net (``BodyThreads``), and
    # whether the system refused a thread while one of its bodies was in flight, until a
    # firing of it ends. Kept in memory only.
    _threads: Optional[int] = PrivateAttr(default=None)
    _thread_refused: bool = PrivateAttr(default=False)
    # This net's version, raised at every change of its own (``NetEvents.changed``), and
    # the version up to which the nets around it were told of it (``NetEvents``):
    # below it, a net that arrives inside an observed net is told as it is.
    # Both start at zero once it is built, what its building did being no change, and
    # so do a copy's. Kept in memory only.
    _version: int = PrivateAttr(default=0)
    _told: int = PrivateAttr(default=0)
    # How many times an observer of this net has failed (``NetEvents``),
    # kept always; ``observer_failures`` reads it. Kept in memory only.
    _observer_failures: int = PrivateAttr(default=0)
    # The firable transitions of this net that wait for a token whose net has a firing
    # in flight, by name, each with the ``net_id`` of the nets the tokens of its oldest
    # binding carry, which launch nothing new meanwhile (``Firable.holding``): set at
    # each choice of this net. Kept in memory only: neither saved nor copied.
    _holding: dict[str, frozenset[int]] = PrivateAttr(default_factory=dict)
    # The functions of this net's firings that the engine abandoned and that have not
    # been told returned (``AbandonedFunctions``), in the order abandoned. Kept in
    # memory only: neither saved nor copied.
    _abandoned: list = PrivateAttr(default_factory=list)
    # The functions abandoned in the nets inside the net this one replaced, carried
    # over to it (``AbandonedFunctions._carry_over``): they hold it, unlisted, until
    # they return. Kept in memory only: neither saved nor copied.
    _elsewhere: list = PrivateAttr(default_factory=list)
    # The holds of the bodies that hold this net now (``BodyHold``, ``EncapsulatedNets``): set
    # when a firing of the net around it launches and released when the body returns or
    # the firing ends. Kept in memory only: neither saved nor copied.
    _holds: list = PrivateAttr(default_factory=list)
    # Where the token that carries this net was taken from, the step down to it from
    # the net it was taken from, while the firing that took it lands and cancels the
    # firings reserved in it (``CancelsReserved``): set for that moment alone, and
    # ``None`` otherwise. Kept in memory only: neither saved nor copied.
    _taken_from: Optional[PathStep] = PrivateAttr(default=None)
    # The firings in flight that read tokens of this net, each as its transition's name
    # and its ``FiringTokenIds`` (``HeldTokens``): from its launch until it lands or fails.
    # Kept in memory only: neither saved nor copied.
    _reading: list = PrivateAttr(default_factory=list)
    # Where the engine last saw this net come to rest inside another (``Containment``):
    # the ``net_id`` of the net whose place holds it, and the place's name; None for a
    # net no place holds. Checked against that place before it is believed.
    _inside: Optional[tuple[int, str]] = PrivateAttr(default=None)
    # The round-robin cursor (read by ``tie_break="round_robin"``): the declaration
    # index of the tie-break's last pick in this net, whichever it is, or
    # None before its first. Kept in memory only: neither saved nor copied.
    _last_pick: Optional[int] = PrivateAttr(default=None)
    # The ring's cursor (``NestedNets``): the member of this net's ring whose turn
    # last fired something, a failure included, as its ``net_id`` (this net's own
    # for its own turn), or None before the first. Moved by ring turns only, kept in
    # memory only: neither saved nor copied.
    _ring_cursor: Optional[int] = PrivateAttr(default=None)
    # Which token classes this net has judged frozen, and which not (``Copies``):
    # each class is judged once per net, since the library keeps no state of its own.
    # Kept in memory only: a pickle leaves it out.
    _frozen: dict[type, bool] = PrivateAttr(default_factory=dict)
    # Cached topology lookup maps, invalidated automatically if topology lists/lengths or instance id change.
    _cache_key: Optional[tuple] = PrivateAttr(default=None)
    _places_by_name: dict[str, Union[Place, "SubnetPlace"]] = PrivateAttr(default_factory=dict)
    _transitions_by_name: dict[str, Transition] = PrivateAttr(default_factory=dict)
    _maps_cache: Optional[tuple[dict, dict, dict]] = PrivateAttr(default=None)
    # What places' limits bear on in each transition's firings, by name, worked out
    # with the maps (``PlaceLimits._plan``); a transition no limit bears on is absent.
    _limits: Optional[dict[str, Any]] = PrivateAttr(default=None)
    # What the net keeps between calls (``KeptAnswers``), in memory only, never saved,
    # copied nor pickled: per transition its answer, absent where marked; what a change
    # reaches, from its structure; what it keeps of itself and the nets inside it, and
    # whether a deep step of it launches nothing, ``None`` until worked out; the count of
    # its choices and readings; a count moved by every change; whether it checks what it
    # keeps; and whether a net inside it keeps events for the nets around.
    _kept: dict = PrivateAttr(default_factory=dict)
    _index: Optional[Any] = PrivateAttr(default=None)
    _tree: Optional[Any] = PrivateAttr(default=None)
    _quiet: Optional[bool] = PrivateAttr(default=None)
    _epoch: int = PrivateAttr(default=0)
    _gen: int = PrivateAttr(default=0)
    _check: bool = PrivateAttr(default=False)
    _lifting_below: bool = PrivateAttr(default=False)
    # What the net notes of its timed transitions (``TimedTransitions``), in memory only:
    # per transition noted enabled, its start and due instant; and, until the event
    # that reached them is whole, the timed transitions to note again, those chosen to
    # fire and those whose timing asks for a parameter that was set.
    _timed: dict = PrivateAttr(default_factory=dict)
    _timed_marked: set = PrivateAttr(default_factory=set)
    _timed_chosen: set = PrivateAttr(default_factory=set)
    _timed_reasked: set = PrivateAttr(default_factory=set)
    # The clock this net goes by (``NetClocks``): its own while no net holds it, made
    # real unless ``build`` chose another, and the outermost net's while it is inside
    # one, shared by every net of the tree. A copy goes by a copy of it.
    _clock: ClockState = PrivateAttr(default_factory=ClockStates.real)

    @model_validator(mode="wrap")
    @classmethod
    def _from_saved_form(cls, value, handler):
        """A saved form (``{template, marking, ...}``) validates to the net it
        describes, rebuilt from its template; anything else validates as the
        net's own fields."""
        from petritype.core.serialisation import NetJson  # the module imports this one
        if NetJson.looks_saved(value):
            try:
                return NetJson.restore(value)
            except (LookupError, KeyError, TypeError, ValueError) as error:
                raise ValueError(f"not a saved net: {error}") from error
        return handler(value)

    @model_serializer(mode="wrap")
    def _as_saved_form(self, handler, info):
        """In JSON mode (``model_dump_json``, ``model_dump(mode="json")``, a
        pydantic token holding a net) the saved form; in Python mode the fields,
        as before."""
        if info.mode == "json":
            from petritype.core.serialisation import NetJson
            return NetJson.save(self)
        return handler(self)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        """The schema of the saved form: the one JSON shape a net has (its
        fields hold callables, which have none)."""
        return {
            "title": cls.__name__,
            "description": "A net in its saved form: the template that rebuilds it, its marking by "
                           "place, its parameters, its transition switches and each transition's landed and "
                           "failed firings (PROTOCOL.md §12.5).",
            "type": "object",
            "properties": {
                "template": {"type": "string"},
                "marking": {"type": "object", "additionalProperties": {"type": "array"}},
                "params": {"type": "object"},
                "switched_on": {"type": "object", "additionalProperties": {"type": "boolean"}},
                "counts": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "object",
                        "properties": {
                            "landed": {"type": "integer", "minimum": 0},
                            "failed": {"type": "integer", "minimum": 0},
                        },
                        "required": ["landed", "failed"],
                    },
                },
            },
            "required": ["marking"],
        }

    def __deepcopy__(self, memo=None):
        """A deep copy is a new net, what a save and a restore would give: it gets its
        own ``net_id``, so a duplicated nested token is told apart from the original,
        every token gets the id a restore gives it (``TokenIds._renumber``), it gives
        its firings ids from 1, its round-robin tie-break and its ring start afresh,
        the cursors being the original's alone (``forget_cursors``), no body holds it
        and nothing observes it, no transition landed last and its record holds what a
        restore tells (``_told_as_loaded``), and it goes by a clock of its own that starts
        as a copy of the one the original goes by (``NetClocks``). It keeps every parameter, switch
        and landed and failed count, and counts as reserved and launched their sum
        (``FiringCounts``). A firing reserved or in flight, which a copy cannot carry, is
        as if never made, its tokens in their places in the copy, each where it was
        among the others (``_unmade``); so is a firing of the net around a subnet that
        took at its ports. Every start of a timed transition starts over in the copy,
        as in a net just made (``TimedTransitions``)."""
        EncapsulatedNets.ensure_body_may_read(self, "copying it")
        memo = {} if memo is None else memo
        memo.setdefault(id(self._holds), [])  # the holds are this net's, not the copy's
        memo.setdefault(id(self._reading), [])  # and so are the firings that read its tokens
        memo.setdefault(id(self._abandoned), [])  # and its abandoned functions
        memo.setdefault(id(self._elsewhere), [])
        memo.setdefault(id(self._observers), [])  # and its observers
        memo.setdefault(id(self._live), {})  # and its firings in flight
        memo.setdefault(id(self._wakes), [])  # and the waits at a return
        memo.setdefault(id(self._runs), [])  # and the runs going on it
        memo.setdefault(id(self._kept), {})  # and what it keeps between calls
        memo.setdefault(id(self._events), [])  # and what it has not drained, which a restore tells anew
        if self._limits is not None:
            memo.setdefault(id(self._limits), None)  # and what limits bear on, worked out again
        copy = super().__deepcopy__(memo)
        Net._unmade(self, copy, memo)
        TokenIds._renumber(copy)
        FiringCounts._as_restored(copy)
        KeptAnswers.forget(copy)
        copy._lifting_below = False
        _Writers.field(copy, "net_id", next(_net_ids))
        for place in copy.places:
            place._net = copy.net_id
        copy._next_firing_id = 1
        _Writers.field(copy, "last_landed", None)
        copy._last_pick = None
        copy._ring_cursor = None
        copy._holds = []
        copy._taken_from = None
        copy._reading = []
        copy._abandoned = []
        copy._elsewhere = []
        copy._holding = {}
        copy._observers = []
        copy._lifting = []
        copy._live = {}
        copy._wakes = []
        copy._runs = []
        copy._thread_refused = False
        copy._version = 0
        copy._told = 0
        copy._observer_failures = 0
        # No place holds the copy yet, and the nets inside it are inside it, not
        # inside the original.
        copy._inside = None
        copy._timed, copy._timed_marked, copy._timed_chosen, copy._timed_reasked = {}, set(), set(), set()
        _NETS_BY_ID[copy.net_id] = copy
        NetClocks._copied(copy)
        Containment._note_all(copy)
        TimedTransitions.start_over(copy)
        Net._told_as_loaded(copy)
        return copy

    @staticmethod
    def _unmade(original: "Net", copy: "Net", memo: dict[int, Any]) -> None:
        """Make each firing reserved or in flight as if never made in ``copy``, a deep
        copy of ``original`` made with ``memo``: every token it took from a place of
        ``original`` back in the copy's place, a copy of it made with the same
        ``memo``, with its id and where its arrival stamp puts it among the others
        (``put_back_taken``), a firing of the net around at a port of a subnet
        included (``NetOperations._out_with_firings``), and none in flight there."""
        for place, token_id, stamp, token, kept in NetOperations._out_with_firings(original):
            token = deepcopy(token, memo)
            kept = deepcopy(kept, memo)
            if token_id is not None:
                TokenIds._insert(memo[id(place)], token, token_id, stamp, kept)
            else:
                _Writers.insert(memo[id(place)], 0, token, kept=kept)
        if original._live:
            _Writers.field(copy, "in_flight", set())

    @staticmethod
    def _told_as_loaded(net: "Net") -> None:
        """Tell what a restore of the net's save tells (``NetJson._apply_marking``), in
        place of what the original had not drained: the net and its subnets, at any
        depth, drop their records, and each place, a subnet's in its turn, tells
        ``Resynced`` where the net is observed. A net a token carries tells its own as
        it is copied."""
        tree: list[Net] = []

        def walk(current: Net) -> None:
            tree.append(current)
            for place in current.places:
                if isinstance(place, SubnetPlace):
                    walk(place.subnet)

        walk(net)
        for current in tree:
            current._events, current._lifting, current._lifting_below = [], [], False

        def tell(current: Net) -> None:
            for place in current.places:
                if isinstance(place, SubnetPlace):
                    tell(place.subnet)
                elif NetEvents.observed(current):
                    NetEvents.tell(current, Resynced(place.name))

        tell(net)

    def __getstate__(self) -> dict[Any, Any]:
        """What ``pickle`` saves: the net without the classes it has judged frozen,
        which it judges again (a class defined in a function cannot be pickled),
        without the firings that read its tokens and without its observers. A net with a
        firing reserved or in flight, or a subnet whose port a firing of the net around
        took from, is saved as its deep copy is, that firing as if never made
        (``__deepcopy__``)."""
        EncapsulatedNets.ensure_body_may_read(self, "pickling it")
        if self._live or NetOperations._out_with_firings(self):
            return deepcopy(self).__getstate__()
        state = super().__getstate__()
        private = state.get("__pydantic_private__")
        if private:
            state["__pydantic_private__"] = {
                **private, "_frozen": {}, "_reading": [], "_abandoned": [], "_elsewhere": [], "_holding": {},
                "_observers": [],
                "_live": {}, "_wakes": [], "_runs": [], "_thread_refused": False, "_lifting": [], "_kept": {},
                "_index": None,
                "_limits": None,
                "_tree": None, "_quiet": None, "_epoch": 0, "_check": False, "_lifting_below": False,
                "_timed": {}, "_timed_marked": set(), "_timed_chosen": set(), "_timed_reasked": set(),
            }
        return state

    def __setstate__(self, state: Any) -> None:
        """A net loaded by ``pickle`` is a new net, as a deep copy is: it gets its
        own ``net_id``, its tokens the ids a restore gives them, its record and last
        landing a restore's, it gives its firings ids from 1, its cursors start afresh, no
        body holds it, no place holds it yet, the nets inside it are inside it, and it goes by a clock of its
        own with the reading and rate pickled. It keeps its counts, reserved and
        launched made their landed plus failed."""
        super().__setstate__(state)
        TokenIds._renumber(self)
        FiringCounts._as_restored(self)
        _Writers.field(self, "net_id", next(_net_ids))
        for place in self.places:
            place._net = self.net_id
        self._next_firing_id = 1
        _Writers.field(self, "last_landed", None)
        self._last_pick = None
        self._ring_cursor = None
        self._holds = []
        self._taken_from = None
        self._reading = []
        self._abandoned = []
        self._elsewhere = []
        self._live = {}
        self._thread_refused = False
        self._version = 0
        self._told = 0
        self._observer_failures = 0
        self._inside = None
        _NETS_BY_ID[self.net_id] = self
        NetClocks._copied(self)
        Containment._note_all(self)
        TimedTransitions.start_over(self)
        Net._told_as_loaded(self)

    def __setattr__(self, name: str, value: Any) -> None:
        """What the engine relies on is fixed when the net is built: its
        ``places`` and ``transitions``, how it settles a conflict (``tie_break``,
        ``transition_selector``), its ``real_time_limit``, whether it is
        ``exposed`` and its ``template``. Its ``params``, ``switched_off``,
        ``in_flight``, ``next_token_id``, ``last_landed`` and ``net_id`` change only
        through the library. Assigning any of them raises ``AttributeError`` naming
        what to do instead; ``record_events`` is the program's to switch, and a body's
        on a net of its own tree is refused (``EncapsulatedNets.ensure_body_may_change``)."""
        if name in _FIXED_AT_BUILD:
            raise AttributeError(_fixed_at_build_words(name, "set on it"))
        if name in _CHANGED_BY_THE_LIBRARY:
            raise AttributeError(_CHANGED_BY_THE_LIBRARY[name](f"{name!r} cannot be assigned"))
        if name == "record_events":
            EncapsulatedNets.ensure_body_may_change(self, "switching its record of events")
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:
        if name in _FIXED_AT_BUILD:
            raise AttributeError(_fixed_at_build_words(name, "deleted from it"))
        if name in _CHANGED_BY_THE_LIBRARY:
            raise AttributeError(_CHANGED_BY_THE_LIBRARY[name](f"{name!r} cannot be deleted"))
        super().__delattr__(name)

    def __copy__(self) -> Self:
        """A copy of a net is a new net, as a deep copy is (``__deepcopy__``): two
        nets sharing a place would each change the other's tokens."""
        return deepcopy(self)

    def model_copy(self, *, update: Optional[Mapping[str, Any]] = None, deep: bool = False) -> Self:
        """A new net, as a deep copy is, whatever ``deep`` says: its places, its
        tokens and the nets inside are its own (``__copy__``). ``update`` sets
        fields as assigning them would, so what assignment refuses it refuses."""
        copy = deepcopy(self)
        for name, value in (update or {}).items():
            setattr(copy, name, value)
        return copy

    @property
    def observer_failures(self) -> int:
        """How many times an observer of this net has failed when told of a change, a
        failure inside the observer itself (``NetOperations.observe``):
        a viewer can show that what it draws may be wrong. Kept always, in memory only;
        a copy starts at zero."""
        return self._observer_failures

    @property
    def is_encapsulated(self) -> bool:
        """Whether the net is encapsulated: every net is, unless its definition declares
        it ``exposed``. From outside an encapsulated net, tokens are put, taken and replaced
        only at its ports (``EncapsulatedNets``)."""
        return not self.exposed

    @property
    def _held_by_body(self) -> bool:
        """Whether a body of the net around this net holds it now (``BodyHold``):
        from that firing's launch until its body returns or the firing ends."""
        return bool(self._holds)

    def export_marking(self) -> dict[str, list]:
        """``{place: [tokens as JSON]}``, oldest first (``NetJson.export_marking``)."""
        EncapsulatedNets.ensure_body_may_read(self, "reading the marking")
        from petritype.core.serialisation import NetJson
        return NetJson.export_marking(self)

    def import_marking(self, marking: dict[str, list]) -> None:
        """Replace the marking from ``{place: [tokens as JSON]}``; a place not
        listed loads empty, an unknown place is an error, ids are not preserved
        (``NetJson.import_marking``)."""
        from petritype.core.serialisation import NetJson
        NetJson.import_marking(self, marking)

    def model_post_init(self, context: Any, /) -> None:
        # Seed tokens get their ids here, in place order. Runs once per construction
        # (not on model_copy), after pydantic has initialised the private attributes.
        _Writers.field(self, "net_id", next(_net_ids))
        _NETS_BY_ID[self.net_id] = self
        self._clock.owner = weakref.ref(self)
        TokenIds._seed(self)
        self._counter_at_build = self.next_token_id
        self._param_kinds = {name: (type(value), value is None) for name, value in self.params.items()}
        TimedTransitions.start_over(self)
        # What its building did is no change: a net is told up to here (``NetEvents``).
        self._version = 0
        self._told = 0

    def drain_events(self) -> list[Event]:
        """Return the recorded events, oldest first, and clear them. Empty unless
        ``record_events`` was on while they happened. The events of inner nets
        (``NestedNets``) that have not yet reached this log are gathered first,
        wrapped as ``Nested``, so the result is complete; they come after whatever
        this net recorded before they were gathered.

        A body is refused this on a net it holds, or a net inside one, with
        ``HeldByBodyError``: the net around it gathers those
        events into its own log when the firing lands."""
        EncapsulatedNets.ensure_not_by_its_holder(
            self, "draining its events",
            "its events go to the log of the net around it, which gathers them as the firing lands. Read the "
            "net's marking instead, and leave its events to the program or the runner.",
        )
        NestedNets.drain(self)
        events, self._events = self._events, []
        return events

    def _gathered_events(self) -> list[Event]:
        """The events this net kept for the nets around it, taken: the engine's own
        gathering of an inner net's events into the record of the net around it
        (``NestedNets.drain``). This net's own record is its own."""
        NestedNets.drain(self)
        events, self._lifting = self._lifting, []
        return events

    def forget_cursors(self) -> None:
        """Start the round-robin tie-break and the ring of the deep step afresh, as
        a freshly built net does. Loading a saved form does this: the cursors are
        kept in memory only. A body is refused this on a net it holds, or a net
        inside one, with ``HeldByBodyError``, as it is the
        tie-break."""
        EncapsulatedNets.ensure_not_by_its_holder(self, "forgetting its cursors", _CURSOR_WHY)
        self._last_pick = None
        self._ring_cursor = None

    def _topology_key(self) -> tuple:
        return (id(self), len(self.places), len(self.transitions))

    def _ensure_caches(self) -> None:
        key = self._topology_key()
        if self._cache_key == key:
            return
        self._places_by_name = {place.name: place for place in self.places}
        self._transitions_by_name = {transition.name: transition for transition in self.transitions}
        self._maps_cache = None
        self._limits = None
        self._cache_key = key

    def place(self, name: PlaceKey) -> Place:
        """The place of this net that holds tokens under ``name``: one of its own by
        name, or a port of one of its subnet places by its ``Port`` pair.
        ``KeyError`` naming it if there is none, a subnet place named alone
        included, since it holds no tokens of its own. The way to read what a
        place holds, ``net.place("Output").tokens``: a misspelt name is told at
        once, where ``place_named`` gives ``None``."""
        if _ACTIVE_FIRING_IDS.get() is not None:
            EncapsulatedNets.ensure_body_may_read(self, f"reading {_place_words(name)}")
        node = self.place_named(name)
        if isinstance(node, SubnetPlace):
            raise KeyError(
                f"{name!r} is a subnet place, which holds no tokens of its own; name one of its ports, "
                f"Port({name!r}, port)"
            )
        if node is None:
            raise KeyError(f"the net has no place {name!r}")
        return node

    def place_named(self, name: PlaceKey) -> Optional[Union[Place, "SubnetPlace"]]:
        """The place of this net with this name, a subnet place included, or, for
        a ``Port`` pair, the port place of that subnet place, which is a place of
        the subnet. ``None`` if there is none. A name alone never finds a port:
        ``place_named("Lobby")`` is this net's own ``Lobby`` or nothing. The lookup
        is kept between calls: a net's structure is fixed once built."""
        if _ACTIVE_FIRING_IDS.get() is not None:
            EncapsulatedNets.ensure_body_may_read(self, f"reading {_place_words(name)}")
        if isinstance(name, Port):
            holder = self.place_named(name.place)
            return holder.port_named(name.port) if isinstance(holder, SubnetPlace) else None
        self._ensure_caches()
        return self._places_by_name.get(name)

    def subnet(self, name: str) -> Optional["Net"]:
        """The net the subnet place ``name`` holds, or ``None`` if ``name`` is no
        subnet place of this net. For reading: to step or change a subnet from the
        program, use ``NestedNets.subnet_scope``. While a firing of this net on one
        of its ports is reserved or in flight, the subnet is held still, and a change
        through any handle is refused (``EncapsulatedNets.ensure_not_held_at_a_port``)."""
        if _ACTIVE_FIRING_IDS.get() is not None:
            EncapsulatedNets.ensure_body_may_read(self, f"reading subnet place {name!r}")
        place = self.place_named(name) if isinstance(name, str) else None
        return place.subnet if isinstance(place, SubnetPlace) else None

    def transition_named(self, name: str) -> Optional[Transition]:
        """The transition of this net with this name, or ``None``. Kept between
        calls, as ``place_named`` is."""
        if _ACTIVE_FIRING_IDS.get() is not None:
            EncapsulatedNets.ensure_body_may_read(self, f"reading transition {name!r}")
        self._ensure_caches()
        return self._transitions_by_name.get(name)

    @property
    def groups(self) -> tuple[str, ...]:
        """The names of this net's groups, in the order they are declared: a group
        exists from its first mention by a node's ``group``, reading the places in
        declaration order (subnet places among them) and then the transitions.

        A group is a named set of places and transitions of this net that only
        drawings read: firing, stepping, token ids, saving and the events are
        those of the same net with no groups. A node is in one group or none, a
        group holds no group, and a name may hold any character. A subnet's
        groups are its own, read from it (``subnet(name).groups``), and a port's
        group is one of them. Part of the definition, so a copy or a template
        carries them, and a saved form does not mention them."""
        return tuple(dict.fromkeys(
            node.group for node in (*self.places, *self.transitions) if node.group is not None
        ))

    def __petritype_nets__(self) -> dict[str, "Net"]:
        """A net used as a token holds itself as its one inner net, unnamed."""
        return {"": self}

    @field_validator("places", "transitions", mode="after")
    @classmethod
    def _kept_as_tuples(cls, value: Sequence[Any]) -> tuple[Any, ...]:
        """The places and the transitions, kept as tuples: fixed once built."""
        return tuple(value)

    @model_validator(mode="before")
    @classmethod
    def _places_of_its_own(cls, values):
        """A place belongs to one net (``Place._net``): a place, or a subnet place,
        another net was built with is refused, and so is a subnet that rests in
        another net already. Checked before the net is made, so the other net is
        left as it was."""
        if not isinstance(values, dict):
            return values
        for place in values.get("places", ()):
            if isinstance(place, (Place, SubnetPlace)) and place._net is not None:
                kind = "subnet place" if isinstance(place, SubnetPlace) else "place"
                raise ValueError(_owned_words(kind, place, place._net))
            if isinstance(place, SubnetPlace):
                outer = Containment.around(place.subnet)
                if outer is not None:
                    raise ValueError(
                        f"the subnet of subnet place {place.name!r}, net {EncapsulatedNets.label(place.subnet)!r}, "
                        f"is inside net {EncapsulatedNets.label(outer)!r} already: a net rests in one place. Give "
                        f"the subnet place a net of its own"
                    )
                held = NetClocks.entering_words(place.subnet)
                if held is not None:
                    raise ValueError(
                        f"the subnet of subnet place {place.name!r}, net {EncapsulatedNets.label(place.subnet)!r}, "
                        f"cannot be built in: {held}"
                    )
            elif isinstance(place, Place) and place.nested:
                for token in place.tokens:
                    for inner in Containment.carried(token):
                        held = NetClocks.entering_words(inner)
                        if held is not None:
                            raise ValueError(
                                f"net {EncapsulatedNets.label(inner)!r}, carried by a token of place {place.name!r}, "
                                f"cannot be built in: {held}"
                            )
        return values

    @model_validator(mode='before')
    def check_unique_names(cls, values):
        place_names = [place.name for place in values.get('places', [])]
        transition_names = [transition.name for transition in values.get('transitions', [])]
        if len(place_names) != len(set(place_names)):
            raise ValueError("Place names must be unique.")
        if len(transition_names) != len(set(transition_names)):
            raise ValueError("Transition names must be unique.")
        return values

    @model_validator(mode="before")
    def check_subnet_places(cls, values):
        """A subnet place holds a net of its own: the same net in two subnet
        places of one net would be stepped and told twice."""
        holders: dict[int, str] = {}
        for place in values.get('places', []):
            if isinstance(place, SubnetPlace):
                first = holders.setdefault(id(place.subnet), place.name)
                if first != place.name:
                    raise ValueError(
                        f"subnet places {first!r} and {place.name!r} are given the same net; each holds one of its own"
                    )
        return values

    @model_validator(mode="after")
    def check_output_arcs(self) -> "Net":
        """Output arcs of one transition share a place only where each carries
        something else (``NetCheck.ensure_output_arcs_may_share_their_places``),
        checked before what the outputs' places take (``check_arcs``)."""
        NetCheck.ensure_output_arcs_may_share_their_places(self)
        return self

    @model_validator(mode="after")
    def check_arcs(self) -> "Net":
        """Each arc's place is a place of the net, or a port of one of its subnet
        places (``_arc_place``), and each input's argument agrees with its list_of
        (``NetCheck.ensure_argument_agrees_with_list_of``), but an inhibitor arc's,
        whose name is no argument (``NetCheck.ensure_inhibitor_is_no_argument``). The
        body has an argument for each input that takes or reads
        (``NetCheck.ensure_arc_is_an_argument``) and for each constant
        (``NetCheck.ensure_constants_are_arguments``), and something supplies each of
        its arguments that has no default (``NetCheck.ensure_arguments_are_supplied``). A
        limit no firing could ever meet is refused, judged against a place with a
        capacity: an arc that takes a fixed number, or all with a least, needs no
        more than the capacity less the minimum (``NetCheck.ensure_take_fits_limits``),
        and several arcs on one place need what they take and the larger of the
        minimum and what they read (``NetCheck.ensure_takes_together_fit_limits``); an arc that reads a fixed
        number, or all with a least, needs no more than the capacity
        (``NetCheck.ensure_read_fits_limits``); an output arc declares a most, no
        more than the capacity where it is a fixed number or as many as an arc that
        takes one, and follows no arc that takes all with a least above the capacity
        (``NetCheck.ensure_room_can_be_reserved``), and several into one place
        no more than the capacity in all (``NetCheck.ensure_room_together_can_be_reserved``). An inhibitor arc is
        not judged, nor a minimum where there is no capacity. Each output's place
        fits what the body returns (``NetCheck.ensure_outputs_fit_results``), and so does what each
        output arc declares, where the return annotation tells
        (``NetCheck.ensure_results_fit_output_counts``), and a body has a return
        annotation where a ``None`` it returns would be a token
        (``NetCheck.ensure_none_token_is_annotated``). An
        input is not named as a net parameter or a constant of its transition is, nor
        a constant as a net parameter is: the body takes one argument by that name. A
        placement function asks for what the body returned alone
        (``NetCheck.ensure_placement_asks_for_the_result_alone``), and a body's return
        annotation shows no ``Placement`` (``NetCheck.ensure_body_gives_no_placement``)."""
        places_by_name = {place.name: place for place in self.places}
        for transition in self.transitions:
            if not isinstance(transition, Transition):
                raise TypeError(f"Expected Transition, got {type(transition)}")
            NetCheck.ensure_placement_asks_for_the_result_alone(transition)
            NetCheck.ensure_body_gives_no_placement(transition)
            for arc in transition.inputs:
                place = _arc_place(places_by_name, arc.place, "Input", transition.name)
                if arc.name in self.params:
                    raise ValueError(
                        f"input arc {arc.name!r} of transition {transition.name!r} is named as the net parameter "
                        f"{arc.name!r} is; the body takes one argument by that name. Name the arc or the parameter "
                        f"otherwise"
                    )
                if arc.name in (transition.kwargs or {}):
                    raise ValueError(
                        f"input arc {arc.name!r} of transition {transition.name!r} is named as its constant "
                        f"{arc.name!r} is; the body takes one argument by that name. Name the arc or the "
                        f"constant otherwise"
                    )
                if arc.does == "inhibit":
                    NetCheck.ensure_inhibitor_is_no_argument(arc, transition)
                else:
                    NetCheck.ensure_arc_is_an_argument(arc, transition)
                    NetCheck.ensure_argument_agrees_with_list_of(arc, place, transition)
                    NetCheck.ensure_take_fits_limits(arc, place, transition)
                    NetCheck.ensure_read_fits_limits(arc, place, transition)
            for constant in transition.kwargs or {}:
                if constant in self.params:
                    raise ValueError(
                        f"the constant {constant!r} of transition {transition.name!r} is named as the net parameter "
                        f"{constant!r} is; the body takes one argument by that name. Name the constant or the "
                        f"parameter otherwise"
                    )
            NetCheck.ensure_constants_are_arguments(transition)
            NetCheck.ensure_arguments_are_supplied(transition, self.params)
            NetCheck.ensure_takes_together_fit_limits(transition, places_by_name)
            for arc in transition.outputs:
                place = _arc_place(places_by_name, arc.place, "Output", transition.name)
                NetCheck.ensure_room_can_be_reserved(arc, place, transition)
            NetCheck.ensure_room_together_can_be_reserved(transition, places_by_name)
            NetCheck.ensure_what_is_passed_on_can_be_compared(transition)
            NetCheck.ensure_outputs_fit_results(transition, places_by_name)
            NetCheck.ensure_results_fit_output_counts(transition, places_by_name)
            NetCheck.ensure_none_token_is_annotated(transition, places_by_name)
        return self

    @model_validator(mode="after")
    def check_shared_places(self) -> "Net":
        """Of one transition on one place at most one reset arc and one survey arc
        (``NetCheck.ensure_arcs_may_share_their_places``)."""
        NetCheck.ensure_arcs_may_share_their_places(self)
        return self

    @model_validator(mode="after")
    def check_filters(self) -> "Net":
        """Each arc's filter can be asked of its place, with the net's parameters
        (``NetCheck.ensure_filters_are_sound``), each guard of the arcs and
        parameters it names (``NetCheck.ensure_guards_are_sound``), and each priority
        function, timing and the selector of what they ask for
        (``NetCheck.ensure_priorities_are_sound``)."""
        NetCheck.ensure_filters_are_sound(self)
        NetCheck.ensure_guards_are_sound(self)
        NetCheck.ensure_priorities_are_sound(self)
        return self

    @field_validator("transition_selector", mode="before")
    @classmethod
    def _a_selector(cls, value: Any) -> Any:
        """A ``Selector`` or nothing: a bare function is refused with what to write."""
        if value is not None and not isinstance(value, Selector):
            if callable(value):
                raise TypeError(
                    "the net's selector is a Selector made by Selectors.function, not a bare function: "
                    "Selectors.function(f) for a function handed the names of the transitions it chooses among, and "
                    "the parameters its other arguments name. A selector is handed those, never the net"
                )
            raise TypeError(f"the net's selector is a Selector made by Selectors.function, not {type(value).__name__}")
        return value

    @model_validator(mode="after")
    def check_names(self) -> "Net":
        """No name the net declares is empty: a parameter's or its
        template's. Its places, transitions, arcs, groups, keys and keywords refuse an
        empty name as they are built, and a port is a place of its own net."""
        for name in self.params:
            _ensure_named(name, "a parameter of the net")
        _ensure_named(self.template, "the net's template")
        if FIRING_ARGUMENT in self.params:
            raise ValueError(
                f"the net declares a parameter {FIRING_ARGUMENT!r}, which is the argument by which a body asks for "
                f"its firing; name it otherwise"
            )
        return self

    @field_validator("real_time_limit", mode="before")
    @classmethod
    def _a_real_time_limit(cls, value: Any) -> Any:
        """The net's limit for its transitions is a number above zero and finite
        (``RealTimeLimits``)."""
        return RealTimeLimits.checked(value, "the net")

    @field_validator("tries", mode="before")
    @classmethod
    def _tries(cls, value: Any) -> Any:
        """A whole number, 1 or more (``Retries.checked_tries``)."""
        return Retries.checked_tries(value, "the net")

    @field_validator("wait_between_tries", mode="before")
    @classmethod
    def _a_wait(cls, value: Any) -> Any:
        """A ``Timing`` a wait may be, or nothing (``Retries.checked_wait``)."""
        return None if value is None else Retries.checked_wait(value, "the net")

    @field_validator("switched_off_when_failed", mode="before")
    @classmethod
    def _switched_off_when_failed(cls, value: Any) -> Any:
        """``True`` or ``False``: anything else is refused."""
        if not isinstance(value, bool):
            raise ValueError(f"the switched_off_when_failed of the net is {value!r}; it is True or False")
        return value

    @model_validator(mode="after")
    def check_waits(self) -> "Net":
        """A wait between tries is declared only where a try follows it: on a
        transition whose tries come to more than 1, and on a net one of whose
        transitions' tries do (``Retries``)."""
        Retries.ensure_waits_wait(self)
        return self

    @model_validator(mode="after")
    def check_reaches(self) -> "Net":
        """An input arc that declares the ports it reaches stands on a place that
        holds nets, and names each port by a name that is not empty
        (``NetCheck.ensure_reaches_are_sound``)."""
        NetCheck.ensure_reaches_are_sound(self)
        return self

    @model_validator(mode="after")
    def check_cancels_reserved(self) -> "Net":
        """An input arc that cancels what is reserved stands on a place that holds
        nets (``NetCheck.ensure_cancels_reserved_is_sound``)."""
        NetCheck.ensure_cancels_reserved_is_sound(self)
        return self

    @model_validator(mode="after")
    def _claims_its_places(self) -> "Net":
        """The net, built, claims its places (``_places_of_its_own``): the last of
        its checks, so a net refused claims none."""
        for place in self.places:
            place._net = self.net_id
        return self


class SubnetPlace(PositionalArgsBaseModel):
    """A subnet place: a place of the net that holds one net of its own, its
    **subnet**, given when the net is built and kept for the net's whole life.

    ``SubnetPlace("Level 3", build_level(), stepping="inner_first")``. The
    subnet is a separate net, with its own marking, token ids, parameters and
    log, and the net around it reaches it only through its **port places**: the
    places its own definition marks ``Place(..., port=True)``. An arc of
    the outer net names one by the pair, ``Port("Level 3", "Lobby")``, where it
    would name a place, and every input arc, every way of choosing an output,
    guards, keyed arcs, queries and outside input then use it as a place of
    the outer net. The port keeps its one list of tokens in the subnet, the same
    list whichever net looks, and its ids are minted by the subnet. The subnet
    place itself holds no tokens, and no arc may name it.

    ``stepping`` is the place's stepping rule (``Stepping``), as for a place
    whose tokens carry nets: a deep step of the outer net counts the subnet as
    one net at this place's position. The rule is part of the definition, not
    saved; it may be changed by assigning ``stepping``. A port's own stepping
    rule, if it is a nested place, is the subnet's to give.

    The subnet may be any built net. Built through a template (``Templates``)
    it carries the template's name, and the outer net can then be saved,
    restored and copied with it (``NetJson``); built without one it runs, and
    the outer net cannot be saved.

    ``group`` names the outer net's group the subnet place is in, or is
    ``None`` for none (``Net.groups``); its ports go where it goes.
    The subnet has groups of its own, given on its own nodes.
    """

    name: PlaceNodeName
    subnet: Net
    stepping: Stepping = "inner_first"
    group: Optional[str] = None
    # The ``net_id`` of the net the subnet place belongs to (``Place._net``).
    _net: Optional[int] = PrivateAttr(default=None)

    if TYPE_CHECKING:
        # The constructor as it is at runtime (PositionalArgsBaseModel).
        def __init__(
            self,
            name: PlaceNodeName,
            subnet: Net,
            stepping: Stepping = "inner_first",
            group: Optional[str] = None,
        ) -> None: ...

    @model_validator(mode="before")
    @classmethod
    def _no_limits(cls, values: Any) -> Any:
        """A subnet place declares no capacity or minimum: it holds its one net for
        good, and a port of its subnet declares its own limits in the subnet."""
        if isinstance(values, dict):
            limits = [name for name in ("capacity", "minimum") if name in values]
            if limits:
                raise ValueError(
                    f"subnet place {values.get('name')!r} declares {' and '.join(limits)}; a subnet place holds its "
                    f"one net for good, so it has no limits. A port of its subnet declares its own, "
                    f"Place(..., port=True, capacity=n), in the net that owns it"
                )
        return values

    def __setattr__(self, name: str, value: Any) -> None:
        """Its ``name``, its ``subnet`` and its ``group`` are fixed when it is
        built: assigning any of them raises ``AttributeError``."""
        if name in _SUBNET_PLACE_FIXED:
            raise AttributeError(_place_fixed_words("subnet place", self, name, "set on it"))
        super().__setattr__(name, value)
        if name == "stepping":
            _stepping_changed(self)

    def __delattr__(self, name: str) -> None:
        if name in _SUBNET_PLACE_FIXED:
            raise AttributeError(_place_fixed_words("subnet place", self, name, "deleted from it"))
        super().__delattr__(name)

    def __copy__(self) -> Self:
        """A copy belongs to no net (``Place.__copy__``)."""
        copy = super().__copy__()
        copy._net = None
        return copy

    def __deepcopy__(self, memo: Optional[dict[int, Any]] = None) -> Self:
        copy = super().__deepcopy__(memo)
        copy._net = None
        return copy

    def __setstate__(self, state: Any) -> None:
        super().__setstate__(state)
        self._net = None

    @model_validator(mode="before")
    @classmethod
    def _not_a_port(cls, values):
        """A port is an ordinary place or a nested one, so that no arc crosses two
        borders: a net hands tokens to a subnet of its subnet by a transition of its
        own, through a port of its own."""
        if isinstance(values, dict) and "port" in values:
            raise ValueError(
                f"subnet place {values.get('name')!r} cannot be a port: a port is an ordinary place or a nested "
                f"place, so that no arc crosses two borders"
            )
        return values

    @model_validator(mode="after")
    def check_names(self) -> "SubnetPlace":
        """No name of the subnet place is empty: its own and its group's.
        Its ports are places of its subnet, named there."""
        _ensure_named(self.name, "a subnet place")
        _ensure_named(self.group, f"the group of subnet place {self.name!r}")
        return self

    @property
    def tokens(self) -> tuple:
        """A subnet place holds no tokens of its own: always empty."""
        return ()

    @property
    def ports(self) -> tuple[Place, ...]:
        """The subnet's port places, in the subnet's declaration order."""
        return tuple(place for place in self.subnet.places if isinstance(place, Place) and place.port)

    def port_named(self, name: str) -> Optional[Place]:
        """The subnet's port place of that name, or ``None``: a place of the subnet
        that is not marked as a port cannot be reached from outside."""
        return next((place for place in self.ports if place.name == name), None)


def _named(key: PlaceKey) -> str:
    """A place an arc names, quoted for a message: ``'Orders'``, or ``port
    'Lobby' of 'Level 1'``."""
    if isinstance(key, Port):
        return f"port {key.port!r} of {key.place!r}"
    return repr(key)


def _spelt(annotation: Any) -> str:
    """A type for a message: a class by its name, anything else as written."""
    return annotation.__name__ if isinstance(annotation, type) else str(annotation)


def _place_words(key: PlaceKey) -> str:
    """A place an arc names, for a message: ``place 'Door'``, or ``port 'Lobby'
    of subnet place 'Level 3'``."""
    if isinstance(key, Port):
        return f"port '{key.port}' of subnet place '{key.place}'"
    return f"place '{key}'"


def _arc_place(
    places_by_name: dict[str, Union[Place, SubnetPlace]], key: PlaceKey, arc_kind: str,
    transition_name: str,
) -> Place:
    """The place an arc of ``transition_name`` reaches by ``key``: a place of the
    net by its name, or a port place of one of its subnet places by the pair.
    Raises ``ValueError`` for a name that is no place, an arc on a subnet place
    itself, a ``Port`` beside a place that is not a subnet place, and a port the
    subnet does not have (a place of the subnet that is not marked as a port
    included)."""
    if isinstance(key, Port):
        holder = places_by_name.get(key.place)
        if holder is None:
            raise ValueError(f"{arc_kind} arc references unknown place: {key.place}")
        if not isinstance(holder, SubnetPlace):
            raise ValueError(
                f"{arc_kind} arc of transition {transition_name!r} names Port({key.place!r}, {key.port!r}), "
                f"but {key.place!r} is not a subnet place"
            )
        port = holder.port_named(key.port)
        if port is None:
            raise ValueError(f"subnet place {key.place!r} has no port {key.port!r}")
        return port
    place = places_by_name.get(key)
    if place is None:
        raise ValueError(f"{arc_kind} arc references unknown place: {key}")
    if isinstance(place, SubnetPlace):
        raise ValueError(
            f"transition {transition_name!r} has an arc on subnet place {key!r}, which holds no tokens of its "
            f"own; an arc reaches it through one of its ports, Port({key!r}, port)"
        )
    return place


Net.model_rebuild()


class FiringIds:
    """Functions over the ids of a net's firings. A firing gets its id as its tokens
    are taken: a whole number, 1 for the net's first firing and the next for each
    later one, counted on the net itself (``Net._next_firing_id``), each net inside a
    net on its own. An id is never used twice in one net: the count goes on through
    a reset, so the protocol runner, which builds its net afresh at a reset, carries
    the count over (``carry_over``). A restored, copied or newly built net counts
    from 1, and a save does not keep the count."""

    @staticmethod
    def give(net: Net) -> int:
        """The id of a firing of ``net`` launching now, counted."""
        firing = net._next_firing_id
        net._next_firing_id = firing + 1
        return firing

    @staticmethod
    def carry_over(old: Net, new: Net) -> None:
        """``new`` is built in place of ``old`` (a reset): it goes on counting where
        ``old`` stopped."""
        new._next_firing_id = old._next_firing_id


class Counts(BaseModel):
    """The four counts of the firings of one transition, or of a net: ``reserved``,
    when a firing's tokens are taken; ``launched``, when its body is launched;
    ``landed``, when its outputs are placed; and ``failed``, when it fails, a
    cancelled firing included, a reservation cancelled before its launch among them.
    A firing of a transition that does not wait for its launch
    (``Transition.waits_for_launch``) is reserved and launched at one moment, and
    counts in both then. So ``reserved`` is the landed, the failed, the still
    reserved and those in flight together; ``unended`` is the last two, worked out,
    never kept. A frozen value (``FiringCounts``)."""

    model_config = ConfigDict(frozen=True)

    reserved: NonNegativeInt = 0
    launched: NonNegativeInt = 0
    landed: NonNegativeInt = 0
    failed: NonNegativeInt = 0

    @property
    def unended(self) -> int:
        """The firings reserved that have neither landed nor failed: those still
        reserved and those in flight."""
        return self.reserved - self.landed - self.failed


_MOMENTS = {"reserved": 0, "launched": 1, "landed": 2, "failed": 3}


@dataclass(eq=False, frozen=True)
class _RunWatch:
    """What a run going on a net is told of the net and every net inside it, at any
    depth, whoever acts there (``Flights.watch``): ``counted``, each moment a firing's
    count moves (``FiringCounts._count``), and ``failed``, each firing that fails,
    with whether it was cancelled as asked for or declared (``Flights._told_failed``)."""

    failed: Callable[[Any, bool], None]
    counted: Optional[Callable[[str], None]] = None


class FiringCounts:
    """Functions over the counts of a net's firings (``Counts``).

    Each transition has four: reserved, launched, landed and failed, which move as the
    engine records the firing's ``Reserved``, ``Launched``, ``Landed`` and ``Failed``
    (a firing launched at once counts reserved and launched with its ``Launched``),
    in every way of running and whether or not events are recorded. A net's counts are the sums over
    its own transitions: a firing inside a net within it, a deep step's included, is
    counted by that net alone. They are kept on the net itself (``Net._counts``) from
    its building: a reset of the protocol runner, which builds its net afresh, starts
    them at zero (the firing ids go on, ``FiringIds``). A save keeps landed and failed
    for each transition, and a net loaded from it, a deep copy and a pickle have
    reserved and launched as their sum, since they hold no firing reserved or in
    flight (``NetJson``, ``Net.__deepcopy__``)."""

    @staticmethod
    def of_transition(net: Net, transition: str) -> Counts:
        """The counts of the firings of ``net``'s transition named ``transition``.
        ``KeyError`` for a name that is no transition of the net."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the counts of its firings")
        if net.transition_named(transition) is None:
            raise KeyError(f"the net has no transition {transition!r}")
        kept = net._counts.get(transition)
        return Counts() if kept is None else Counts(
            reserved=kept[0], launched=kept[1], landed=kept[2], failed=kept[3],
        )

    @staticmethod
    def in_flight(net: Net, transition: str) -> int:
        """How many firings of ``net``'s transition named ``transition`` are in flight:
        launched, and neither landed nor failed. A reservation is not in flight."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the counts of its firings")
        return sum(
            1 for flight in list(net._live.values())
            if flight.transition.name == transition and not flight.reserved
        )

    @staticmethod
    def unended(net: Net, transition: str) -> int:
        """How many firings of ``net``'s transition named ``transition`` are reserved or
        in flight: reserved less landed and failed, read without building ``Counts``."""
        kept = net._counts.get(transition)
        return 0 if kept is None else kept[0] - kept[2] - kept[3]

    @staticmethod
    def of_net(net: Net) -> Counts:
        """The counts of the net: the sums over its own transitions."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the counts of its firings")
        reserved = launched = landed = failed = 0
        for kept in net._counts.values():
            reserved += kept[0]
            launched += kept[1]
            landed += kept[2]
            failed += kept[3]
        return Counts(reserved=reserved, launched=launched, landed=landed, failed=failed)

    @staticmethod
    def by_transition(net: Net) -> dict[str, Counts]:
        """The counts of every transition of the net, by name, in declaration order."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the counts of its firings")
        return {transition.name: FiringCounts.of_transition(net, transition.name) for transition in net.transitions}

    @staticmethod
    def _count(net: Net, transition: str, moment: Literal["reserved", "launched", "landed", "failed"]) -> None:
        """A firing of ``transition`` reached ``moment``: the engine's, as it records it."""
        kept = net._counts.get(transition)
        if kept is None:
            kept = net._counts[transition] = [0, 0, 0, 0]
        kept[_MOMENTS[moment]] += 1
        net._version += 1
        KeptAnswers.transition(net, transition)
        for watch in Containment.watching(net):
            if watch.counted is not None:
                watch.counted(moment)

    @staticmethod
    def _load(net: Net, ended: Mapping[str, tuple[int, int]]) -> None:
        """Set the net's counts from a save's (``NetJson``): ``ended`` holds each
        transition's landed and failed; reserved and launched are their sum, and a
        transition not named has none."""
        FiringCounts._ended(net, ended)
        KeptAnswers.everything(net)

    @staticmethod
    def _as_restored(net: Net) -> None:
        """Keep each transition's landed and failed and make reserved and launched their
        sum, as a restore of the net's save does: a copy's and a pickle's."""
        FiringCounts._ended(net, {name: (kept[2], kept[3]) for name, kept in net._counts.items()})

    @staticmethod
    def _ended(net: Net, ended: Mapping[str, tuple[int, int]]) -> None:
        net._counts = {
            name: [landed + failed, landed + failed, landed, failed]
            for name, (landed, failed) in ended.items() if landed or failed
        }
        net._flights = {}


@dataclass
class FiringTokenIds:
    """Which token ids one firing touched. Passive state, filled in as the firing
    goes: its launch gives it its id (``firing``, ``FiringIds``) and records what it
    consumed (per argument, in the order taken) and what it handed over through read
    arcs; its landing records what it deposited, each token with
    the output arc it went along.
    ``taken`` holds the tokens themselves that each arc took, one
    token or a list, beside their ids in ``consumed``: the body is handed copies
    (``Copies``), and a failed firing puts these back (``NetOperations._put_back_taken``).
    Beside them, index for index, ``given`` holds what the body was handed for each,
    which a ``PassOn`` names (``PassingOn``), ``arrivals`` the stamp each had in
    its place (``Place._arrivals``), which says where it goes back, and ``keys`` the
    keys it rested with (``_KeptKeys``), which it goes back with, an arc on a place
    that declares no key having none.
    ``read`` is told by no event: the concurrent runtime reads it for the tokens
    whose inner nets no inner firing may touch while the body runs.
    Places are named by their ``PlaceKey``, a port by its ``Port`` pair. ``held``
    is the holds its launch set on the nets the body was handed
    (``EncapsulatedNets.lend``), which the firing releases when the body returns.
    ``writes`` is what the body wrote into the nets it took with
    their tokens, in order, which lands with the firing (``BodyWrites``), and
    ``memo`` the memo of every copy the firing hands its body (``Copies``).
    ``ended`` is set when the firing ends without landing while
    its body may still run, cancelled (``NetOperations._drop_firing``) or out of time
    (``RealTimeLimits``): the body is then refused every change to a net
    (``EncapsulatedNets.ensure_body_may_change``), and is abandoned (``AbandonedFunctions``).
    ``limit`` and ``deadline`` are the firing's real-time limit and the reading of
    ``source``, the source of real time of its net's clock (``RealTime.elapsed``), at
    which it runs out, set at its launch; ``timed_out`` is set
    when it ran out; ``running`` is its function while it runs on a thread or as a
    task (``_Running``). ``priority`` is the priority worked out
    at its launch, or its reservation, which holds lower transitions back while it is in
    flight (``Firable``).
    ``to_tell`` is its ``Launched``, or its ``Reserved``, made only where its net is
    observed and told once the launch, or the reservation, is done, and ``write_events`` the ``Removed`` and ``Added``
    of its writes, each with the net written, told as it lands (``NetEvents``).
    ``net`` and ``transition`` are the net the firing is in and its transition's name,
    and ``within`` the firing whose body launched it, if one did: its body changes no
    net of their trees but the nets its firing took (``EncapsulatedNets.ensure_body_may_change``),
    nor reads one but the nets its firing carries (``ensure_body_may_read``).
    ``refusal`` is the first refusal its body met that the firing keeps, which fails
    the firing as it lands, also when the body caught the error. ``tokens`` is every token it took or
    read, as its ``Launched`` lists them, ``reserved_at`` the instant its tokens were taken
    and ``launched_at`` the instant of its launch, on its net's clock, the two one
    moment unless its transition waits for its launch, ``None`` until then
    (``NetOperations.firings_in_flight``, ``firings_reserved``); ``due_at`` the due
    instant a firing of a timed transition was chosen for (``TimedTransitions``),
    ``None`` for an untimed one. ``deadline_at`` is its net-time deadline, worked out
    at its launch (``NetTimeDeadlines``), with ``deadline_ms`` the same instant in
    whole milliseconds since the Unix epoch, ``None`` for a transition that declares
    none; ``deadline_failure`` what its deadline function raised at the launch, or
    the ``DeadlinePassedError`` of a deadline at the launch, which fails the firing
    before its body starts; ``deadline_passed`` is set when it failed for passing
    its deadline. ``launch_value`` is
    what its launch handed it (``FiringInfo.launch_value``), and ``note`` the note its
    body handed back (``FiringInfo.note``), told only if it lands. ``holds`` is what
    it holds in each place with a capacity from its reservation until it lands or
    fails, the tokens it took from the place and the room it reserved there for
    tokens coming beyond them, and in each place of a carried net its reach
    entries reserve room in; ``room_reserved`` that room by place, as its
    transition names the place, where it is more than none, in the order of the
    output arcs, then by ``CarriedPlace``; and ``left_behind`` what its arcs that
    take all left behind for a place's limit (``PlaceLimits``). ``reaching`` is each
    net a token it took carries, with the arc that took the token, where that arc
    declares a reach: its body's puts there are checked against the reach as the
    firing lands (``BodyWrites.planned``), and ``lent`` each net its body is handed,
    with the arc that hands it, held again for each try (``EncapsulatedNets.lend``).
    ``try_number`` is the number of its try, 1 for the first; while it is between
    tries (``Retries``), ``try_failed_at`` is the instant, whole milliseconds on its
    net's clock, its last try was found failed, ``next_try_ms`` and ``next_try_at``
    the instant its next try is due, and ``wait_failure`` what its wait raised when a
    changed parameter had it worked out again; ``next_try_ms`` is ``None`` otherwise.
    ``times`` is how many times a batch firing does its transition, fixed at its
    first moment (``Batches``), ``None`` for a firing of any other transition.
    """

    firing: Optional[int] = None
    consumed: dict[ArgumentName, tuple[PlaceKey, list[int]]] = field(default_factory=dict)
    taken: dict[ArgumentName, Any] = field(default_factory=dict)
    given: dict[ArgumentName, list[Any]] = field(default_factory=dict)
    arrivals: dict[ArgumentName, list[int]] = field(default_factory=dict)
    keys: dict[ArgumentName, list[_Kept]] = field(default_factory=dict)
    produced: list[ArcToken] = field(default_factory=list)
    read: list[PlaceTokenId] = field(default_factory=list)
    held: list = field(default_factory=list)
    writes: list["BodyWrite"] = field(default_factory=list)
    memo: dict[int, Any] = field(default_factory=dict)
    ended: bool = False
    limit: Optional[float] = None
    deadline: Optional[float] = None
    source: Optional[RealTime] = field(default=None, repr=False, compare=False)
    timed_out: bool = False
    running: Optional["_Running"] = None
    priority: float = 0.0
    to_tell: Optional[Union[Launched, Reserved]] = None
    write_events: list[tuple["Net", Event]] = field(default_factory=list)
    net: Optional["Net"] = field(default=None, repr=False, compare=False)
    transition: str = ""
    within: Optional["FiringTokenIds"] = field(default=None, repr=False, compare=False)
    refusal: Optional[Exception] = field(default=None, repr=False, compare=False)
    tokens: tuple[LaunchedToken, ...] = ()
    reserved_at: Optional[datetime.datetime] = None
    launched_at: Optional[datetime.datetime] = None
    due_at: Optional[datetime.datetime] = None
    deadline_at: Optional[datetime.datetime] = None
    deadline_ms: Optional[int] = None
    deadline_failure: Optional[BaseException] = field(default=None, repr=False, compare=False)
    deadline_passed: bool = False
    launch_value: LaunchValue = None
    note: Optional[str] = None
    holds: list[tuple["Place", int, int]] = field(default_factory=list, repr=False, compare=False)
    room_reserved: tuple[tuple[Union[PlaceKey, CarriedPlace], int], ...] = ()
    left_behind: tuple[LeftBehind, ...] = ()
    reaching: list[tuple["Net", "InputArc"]] = field(default_factory=list, repr=False, compare=False)
    lent: list[tuple["Net", "InputArc"]] = field(default_factory=list, repr=False, compare=False)
    try_number: int = 1
    try_failed_at: Optional[int] = None
    next_try_ms: Optional[int] = None
    next_try_at: Optional[datetime.datetime] = None
    wait_failure: Optional[BaseException] = field(default=None, repr=False, compare=False)
    times: Optional[int] = None



class RealTimeLimits:
    """Functions of the real-time limit on a firing.

    Every transition has one: the seconds of real time, from its launch, that one of
    its firings may take, whatever the net's clock. A transition declares its own
    (``Transition.real_time_limit``), a net its default for its transitions
    (``Net.real_time_limit``, ``build(real_time_limit=...)``), and the library's is
    ``DEFAULT_REAL_TIME_LIMIT``, five minutes. A limit is a number above zero and
    finite: zero, a negative number, an infinity, not a number, a boolean and ``None``
    are refused when the transition or the net is built, so every firing ends in a
    known time.

    A firing that runs out fails, ``Failed`` of kind ``"timed_out"``, its tokens back,
    and a run stops as after any failure, raising ``TransitionFailedError`` whose
    cause is ``TimedOutError``. An async body is cancelled. A body on a thread cannot
    be stopped: it is abandoned and runs on (``AbandonedFunctions``). An inline body's
    limit is checked when it returns: a firing that ends past its limit fails, its
    result refused; one that never returns holds its caller for ever."""

    @staticmethod
    def checked(value: Any, what: str) -> float:
        """``value`` as a limit, or ``ValueError`` naming ``what``."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"the real_time_limit of {what} is {value!r}; it is a number of seconds above zero and finite, "
                f"since every firing ends in a known time"
            )
        if not math.isfinite(value) or value <= 0:
            raise ValueError(
                f"the real_time_limit of {what} is {value!r}; it is above zero and finite, since every firing "
                f"ends in a known time"
            )
        return float(value)

    @staticmethod
    def of(net: "Net", transition: "Transition") -> float:
        """The limit on a firing of ``transition`` in ``net``: its own, else the net's."""
        return transition.real_time_limit if transition.real_time_limit is not None else net.real_time_limit

    @staticmethod
    def start(net: "Net", transition: "Transition", firing_ids: FiringTokenIds) -> None:
        """A firing of ``transition`` launches: its limit and its deadline."""
        firing_ids.limit = RealTimeLimits.of(net, transition)
        firing_ids.source = net._clock.source
        firing_ids.deadline = firing_ids.source.elapsed() + firing_ids.limit

    @staticmethod
    def elapsed(firing_ids: FiringTokenIds) -> float:
        """The real time passed on the source the firing's limit is counted on (``RealTime.elapsed``)."""
        return (firing_ids.source or RealTime()).elapsed()

    @staticmethod
    def left(firing_ids: FiringTokenIds) -> float:
        """The real time left to the firing, in seconds, never below zero; its limit
        for a firing with no deadline."""
        if firing_ids.deadline is None:
            return firing_ids.limit if firing_ids.limit is not None else DEFAULT_REAL_TIME_LIMIT
        return max(0.0, firing_ids.deadline - RealTimeLimits.elapsed(firing_ids))

    @staticmethod
    def past(firing_ids: FiringTokenIds) -> bool:
        """Whether the firing has run past its limit."""
        return firing_ids.deadline is not None and RealTimeLimits.elapsed(firing_ids) > firing_ids.deadline


class NetTimeDeadlines:
    """Functions of a firing's net-time deadline (``Transition.net_time_deadline``).

    A transition may declare one, with the timing functions (``Timings``): handed the
    instant of a firing's launch on the net's clock, it answers the instant by which
    that firing must have landed, a whole millisecond taken up, never down, and one
    before the launch taken as the launch. It is worked out once, at the launch, with
    the net's parameters as they are then: a parameter set later does not move it,
    and a reserved firing has none until it is launched. A deadline function that
    fails (raises, answers no aware datetime, or an instant the clock cannot keep)
    fails the firing at its launch, before its body starts, as a body that raised:
    ``Failed`` of kind ``"body"``, its tokens back, the error its cause. A deadline
    at the launch (``after`` of length 0, or an answer at or before the launch) makes
    the firing late at once, by the same path: its body never starts, ``Launched``
    tells its ``deadline_at``, and it fails, ``"deadline_passed"``, its tokens back
    and nothing abandoned, within the call that launched it.

    The deadline is the first instant at which the firing is late: a firing whose
    function has not returned when the clock reads it, or later, has failed, of kind
    ``"deadline_passed"`` (``DeadlinePassedError``); one whose function returned
    while the clock read an earlier instant lands. Everything else is as for the
    real-time limit (``RealTimeLimits``), which applies beside it: the next call that
    lands notices it, the tokens go back, a function that still runs is abandoned
    (``AbandonedFunctions``) and a body learns it from ``FiringInfo.abandoned``. Where
    one look finds both passed, the real-time limit is told. On a clock that moves a
    run wakes for the earliest deadline as for the earliest real-time limit; on a
    clock that stands still a deadline is one of the things that are due
    (``NetOperations.next_due``, ``advance``), and has happened once its firing has
    landed or failed."""

    @staticmethod
    def start(net: "Net", transition: "Transition", firing_ids: FiringTokenIds) -> None:
        """A firing of ``transition`` launches, ``launched_at`` set: its deadline is
        worked out, or what its function raised kept, to fail the firing; a deadline
        the clock reads already, the launch, fails it as past its deadline."""
        deadline = transition.net_time_deadline
        if deadline is None or firing_ids.launched_at is None:
            return
        launch = (firing_ids.launched_at - EPOCH) // datetime.timedelta(milliseconds=1)
        try:
            ms = TimedTransitions.answer(net, transition.name, deadline, launch, "deadline")
        except Exception as error:
            firing_ids.deadline_failure = error
            return
        firing_ids.deadline_ms = ms
        firing_ids.deadline_at = ClockStates.instant(ms)
        if ms <= launch:
            firing_ids.deadline_passed = True
            firing_ids.deadline_failure = DeadlinePassedError(
                transition.name, firing_ids.firing, firing_ids.deadline_at, False, _started=False,
            )

    @staticmethod
    def passed(firing_ids: FiringTokenIds) -> bool:
        """Whether the clock of the firing's net reads its deadline or later."""
        ms, net = firing_ids.deadline_ms, firing_ids.net
        return ms is not None and net is not None and ClockStates.reading(net._clock) >= ms

    @staticmethod
    def late(firing_ids: FiringTokenIds, returned_at: Optional[int]) -> bool:
        """Whether a function that ended as the clock read ``returned_at`` ended at
        its deadline or after it."""
        ms = firing_ids.deadline_ms
        return ms is not None and returned_at is not None and returned_at >= ms

    @staticmethod
    def kind(firing_ids: FiringTokenIds) -> Literal["body", "timed_out", "deadline_passed"]:
        """The kind of a firing that failed with an error: ``"timed_out"`` or
        ``"deadline_passed"`` for one a limit ended, ``"body"`` else."""
        if firing_ids.timed_out:
            return "timed_out"
        return "deadline_passed" if firing_ids.deadline_passed else "body"

    @staticmethod
    def how(firing_ids: FiringTokenIds) -> str:
        """Why the engine let go of a firing whose function it abandoned, in words."""
        abandoned = None if firing_ids.running is None else firing_ids.running.abandoned
        if abandoned is not None:
            kind = abandoned.kind
            if kind == "timed_out":
                return "it ran out of time"
            return "its net-time deadline passed" if kind == "deadline_passed" else "it was cancelled"
        if firing_ids.timed_out:
            return "it ran out of time"
        return "its net-time deadline passed" if firing_ids.deadline_passed else "it was cancelled"


class Retries:
    """Functions of a firing's tries and of what follows its failure.

    Each transition has three settings, each its own, else its net's, else the
    library's: ``tries``, how many times a firing's function may be started, 1;
    ``wait_between_tries``, a timing handed the instant a try was found failed and
    the number of that try, which answers when the next is due, doubling from one
    second (``Timings.doubling``); and ``switched_off_when_failed``, false. A net
    inside takes nothing from the net around it. A wait is refused where no try
    follows it: on a transition whose tries come to 1, and on a net none of whose
    transitions' do.

    **A retry is the same firing trying again**: same id, tokens, binding and launch
    value, its tokens and room kept from its first moment until it lands or fails. A
    try that fails while tries remain, its function failed (``"body"``) or past its
    real-time limit (``"timed_out"``), leaves nothing behind: what it produced and
    wrote goes nowhere, ``TryFailed`` is told and the firing waits **between tries**,
    as a firing reserved waits, until its next try is due; a call that lands then
    launches it (``TryLaunched``), the next try handed its tokens as the first was.
    A firing cancelled, past its deadline on the net's clock, or whose result cannot
    be placed is never tried again, and the last try's failure is the firing's.

    A wait that fails, or answers an instant that cannot be kept, fails the firing
    as a deadline function that fails at a launch does: ``"body"``, its tokens back,
    the wait's error its cause. A parameter the wait names that changes works the
    instant out again from the same start; where that fails, the firing is due at
    once and fails at the next call that lands, since a setting fails nothing."""

    @staticmethod
    def checked_tries(value: Any, what: str) -> int:
        """``value`` as a number of tries, a whole number, 1 or more, or ``ValueError``
        naming ``what``: a boolean, a number of another type, ``None`` and text are refused."""
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(
                f"the tries of {what} is {value!r}; it is a whole number, 1 or more: how many times a firing's "
                f"function may be started"
            )
        return value

    @staticmethod
    def checked_wait(value: Any, what: str) -> Timing:
        """``value`` as a wait between tries: a ``Timing`` a wait may be
        (``Timing.may_wait``); ``TypeError`` for anything else, ``ValueError`` for a
        designer's timing that is not handed the number of the try."""
        said = f"the wait_between_tries of {what}"
        if callable(value) and not isinstance(value, Timing):
            raise TypeError(
                f"{said} is a Timing made by Timings, not a bare function: Timings.wait_function(f) for a function "
                f"handed the instant the try was found failed and the number of that try"
            )
        if not isinstance(value, Timing):
            raise TypeError(
                f"{said} is a Timing made by Timings (after, every, daily_at, doubling, wait_function), not "
                f"{type(value).__name__}"
            )
        if not value.may_wait:
            raise ValueError(
                f"{said} is the designer's timing {value.function!r}, which is handed one instant; a designer's wait "
                f"is made by Timings.wait_function, handed the instant the try was found failed and its number"
            )
        return value

    @staticmethod
    def tries_of(net: "Net", transition: "Transition") -> int:
        """How many times a firing of ``transition`` in ``net`` may start its function:
        its own, else the net's."""
        return transition.tries if transition.tries is not None else net.tries

    @staticmethod
    def wait_of(net: "Net", transition: "Transition") -> Timing:
        """The wait between tries of ``transition`` in ``net``: its own, else the
        net's, else doubling from one second."""
        if transition.wait_between_tries is not None:
            return transition.wait_between_tries
        return net.wait_between_tries if net.wait_between_tries is not None else DEFAULT_WAIT_BETWEEN_TRIES

    @staticmethod
    def switched_off_when_failed(net: "Net", transition: "Transition") -> bool:
        """Whether a failure of a firing of ``transition`` in ``net``, a cancel
        excepted, switches it off: its own setting, else the net's."""
        own = transition.switched_off_when_failed
        return own if own is not None else net.switched_off_when_failed

    @staticmethod
    def ensure_waits_wait(net: "Net") -> None:
        """Refuse with ``ValueError`` a wait between tries declared where no try
        follows it: on a transition whose tries come to 1, and on a net none of whose
        transitions' tries come to more than 1."""
        for transition in net.transitions:
            if transition.wait_between_tries is not None and Retries.tries_of(net, transition) == 1:
                raise ValueError(
                    f"transition {transition.name!r} declares a wait_between_tries, but its tries come to 1, so no "
                    f"try follows a failure; declare tries above 1, or leave the wait out"
                )
        if net.wait_between_tries is not None and all(
            Retries.tries_of(net, transition) == 1 for transition in net.transitions
        ):
            raise ValueError(
                "the net declares a wait_between_tries, but none of its transitions' tries come to more than 1, so no "
                "try follows a failure; declare tries above 1, or leave the wait out"
            )

    @staticmethod
    def tried_again(kind: str, firing_ids: FiringTokenIds, tries: int) -> bool:
        """Whether a try that failed as ``kind`` is tried again: its function failed or
        ran past its real-time limit, a deadline function that failed at the launch
        excepted, and a try remains."""
        return kind in ("body", "timed_out") and firing_ids.deadline_failure is None and firing_ids.try_number < tries

    @staticmethod
    def next_try(net: "Net", transition: "Transition", start: int, try_number: int) -> int:
        """The instant the next try of a firing of ``transition`` is due, whole
        milliseconds since the Unix epoch on the net's clock: its wait's answer for
        ``start``, the instant try ``try_number`` was found failed, a standard one worked
        out, a designer's asked as a question (``Questions``) with the parameters it
        names as they stand; one before the start is the start. Raises what the wait
        raised, or ``ValueError`` and ``TypeError`` for an answer or a parameter that
        is no such instant or argument."""
        wait = Retries.wait_of(net, transition)
        what = "wait between tries"
        if wait.call is None:
            return max(start, Timings.standard_due(wait, start, net.params, transition.name, what, try_number))
        handed = {name: net.params[name] for name in wait.asks}
        answer = Questions.ask("wait", transition.name, wait.call, ClockStates.instant(start), try_number, **handed)
        return Timings.answered_due(answer, start, transition.name, wait.function, what)

    @staticmethod
    def due_at(net: "Net", flight: Any) -> Optional[int]:
        """The instant the next try of ``flight``, a firing of ``net``, is due, or
        ``None`` where it is not between tries or its transition is switched off, which
        it waits for: a try so held is due nowhere."""
        at = flight.firing_ids.next_try_ms
        if at is None or flight.transition.name in net.switched_off:
            return None
        return at

    @staticmethod
    def waited_for(record: "AbandonedFunction") -> bool:
        """Whether a run waits for the return of the abandoned function ``record``
        rather than ending: its transition, in the net its firing was in, resolves to
        switched off when failed. A function of a transition the net no longer has
        (a load of another net) is not waited for."""
        transition = record.net.transition_named(record.transition)
        return transition is not None and Retries.switched_off_when_failed(record.net, transition)

    @staticmethod
    def ensure_run_may_launch(net: "Net", act: str) -> list["AbandonedFunction"]:
        """What a run that would launch in ``net``'s tree does while functions abandoned
        there run (``AbandonedFunctions``): ``FunctionStillRunningError`` naming those
        whose transitions are not switched off when they fail, where there are any;
        else hands back the functions it waits for, none when none runs."""
        found = AbandonedFunctions.in_tree(net)
        blocking = [record for record in found if not Retries.waited_for(record)]
        if blocking:
            raise FunctionStillRunningError(act, tuple((record.transition, record.firing) for record in blocking))
        return found

    @staticmethod
    def due_and_held(net: "Net") -> bool:
        """Whether a try of a firing between tries in ``net`` is due and cannot launch
        for a function abandoned in its tree (``AbandonedFunctions``)."""
        reading = ClockStates.reading(net._clock)
        due = any(
            (at := Retries.due_at(net, flight)) is not None and at <= reading for flight in Retries.between(net)
        )
        return due and bool(AbandonedFunctions.in_tree(net))

    @staticmethod
    def waiting_words(net: "Net", transition: str) -> str:
        """What the firings of ``transition`` in ``net`` that are not in flight are, as a
        refusal says it: ``is between tries`` where each is (``Retries``), else ``is
        reserved``."""
        waiting = [flight for flight in net._live.values() if flight.reserved and flight.transition.name == transition]
        if waiting and all(flight.firing_ids.next_try_ms is not None for flight in waiting):
            return "is between tries"
        return "is reserved"

    @staticmethod
    def waits_between(found: "_Next") -> bool:
        """Whether ``found``, the next thing due in a tree (``KeptAnswers.due``), is
        the deadline of a firing between tries: no firing in flight keeps the net
        from rest, so a run given an instant moves the clock to it, as to a next try."""
        if found.kind != "deadline" or found.firing is None:
            return False
        flight = found.net._live.get(found.firing)
        return flight is not None and flight.firing_ids.next_try_ms is not None

    @staticmethod
    def between(net: "Net") -> list[Any]:
        """The firings of ``net`` between tries, in the order they were first launched."""
        return [flight for flight in net._live.values() if flight.firing_ids.next_try_ms is not None]

    @staticmethod
    def reasked(net: "Net", name: str) -> None:
        """The parameter ``name`` of ``net`` was set: the next try of each firing
        between tries whose wait names it is worked out again from the same start.
        One that fails is due at once, to fail at the next call that lands."""
        for flight in Retries.between(net):
            firing_ids, transition = flight.firing_ids, flight.transition
            if name not in Retries.wait_of(net, transition).asks or firing_ids.try_failed_at is None:
                continue
            try:
                at = Retries.next_try(net, transition, firing_ids.try_failed_at, firing_ids.try_number)
            except Exception as error:
                firing_ids.wait_failure = error
                at = ClockStates.reading(net._clock)
            else:
                firing_ids.wait_failure = None
            firing_ids.next_try_ms = at
            firing_ids.next_try_at = ClockStates.instant(at)
            KeptAnswers.changed(net)


class Constants:
    """Functions of the constants a transition hands its body: what
    it hands beside the tokens, the net's parameters and the firing is a constant,
    ``Transition.kwargs``, plain data that JSON can hold, so that the definition says
    all a body is handed. ``None``, ``True`` and ``False``, a whole number, a finite
    number with a fraction, a string, and a list or a dict with string keys of these,
    to any depth; each of exactly these types, so a tuple, a set, a subclass (an
    enumeration's member, say) and any other object are refused, with the
    transition and the constant named. Checked when the transition is built, and
    fixed then: no command and no request changes them afterwards, and the program
    sees them read-only (``ReadOnlyConstants``). A value that
    changes on a running net is a net parameter, or travels in a token."""

    @staticmethod
    def handed(constants: "ReadOnlyConstants") -> dict[str, Any]:
        """What a body is handed for ``constants`` at a firing, as a
        dict: a deep copy of each, its own, of the type declared, so that what one
        firing does to a list it was handed no later firing sees."""
        values = constants._values
        return dict(values) if constants._flat else deepcopy(values)

    @staticmethod
    def ensure_plain(transition: Any, name: str, value: Any) -> None:
        """Refuse with ``ValueError`` a constant ``name`` of ``transition`` that is
        not plain data JSON can hold."""
        problem = Constants.problem(value)
        if problem is not None:
            raise ValueError(
                f"the constant {name!r} of transition {transition!r} is {problem}; a transition hands its body "
                f"constants that are plain data JSON can hold: None, true or false, a number, a string, and lists "
                f"and dicts with string keys of these"
            )

    @staticmethod
    def problem(value: Any) -> Optional[str]:
        """What makes ``value`` no plain data JSON can hold, in a few words, or None.
        Walks with a list, not by recursion; a container met twice on one path, a
        cycle, is refused."""
        stack: list[tuple[Any, tuple[int, ...]]] = [(value, ())]
        while stack:
            item, path = stack.pop()
            kind = type(item)
            if item is None or kind in (bool, int, str):
                continue
            if kind is float:
                if not math.isfinite(item):
                    return f"{item!r}, which JSON cannot hold"
                continue
            if kind is list or kind is dict:
                if id(item) in path:
                    return "a list or a dict that holds itself"
                inner = (*path, id(item))
                if kind is dict:
                    for key, held in item.items():
                        if type(key) is not str:
                            return f"a dict with the key {key!r}, which is no string"
                        stack.append((held, inner))
                else:
                    stack.extend((held, inner) for held in item)
                continue
            return f"{_short_repr(item)}, of type {kind.__name__}"
        return None


def _short_repr(value: Any) -> str:
    """``repr(value)``, cut to a readable length, or its type's name when it raises."""
    try:
        text = repr(value)
    except Exception:
        return f"a {type(value).__name__}"
    return text if len(text) <= 80 else text[:77] + "..."


class FiringInfo:
    """What a body is handed when it asks for its firing, by an
    argument named ``firing``, as it asks for a net parameter by its name: a view of
    the firing it runs in, read-only but for its note. ``id`` is the firing's id
    (``FiringIds``); ``real_time_left`` the seconds of real time left before it runs
    past its limit (``RealTimeLimits``), read when asked, never below zero;
    ``abandoned`` whether the engine has let go of it while the function still runs
    (``AbandonedFunctions``), after which nothing it returns or writes is taken;
    ``launch_value`` the value its launch handed it (``NetOperations.launch``), ``None``
    for none and for a firing launched as it was chosen; ``launched_at`` the instant
    of its launch on its net's clock (``NetOperations.now``); ``due_at`` the due
    instant a firing of a timed transition was chosen for; ``deadline_at`` its
    net-time deadline (``NetTimeDeadlines``); ``times`` how many times a batch
    firing does its transition (``Batches``); and ``note``, called with a
    text, hands back what the firing meant, told with its landing. So a body can give
    its own calls a shorter timeout, end itself once abandoned, and mark what it does
    outside the net with the id. A body that does not ask is called as before; no body
    is handed its net."""

    __slots__ = ("_ids",)

    def __init__(self, firing_ids: FiringTokenIds) -> None:
        object.__setattr__(self, "_ids", firing_ids)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("a firing is read-only")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("a firing is read-only")

    @property
    def id(self) -> int:
        """The firing's id."""
        firing = self._ids.firing
        return firing if firing is not None else 0

    @property
    def real_time_left(self) -> float:
        """Seconds of real time left before the firing runs past its limit."""
        return RealTimeLimits.left(self._ids)

    @property
    def abandoned(self) -> bool:
        """Whether the engine has let go of the firing while its function runs: it
        ended without landing, or its real-time limit has passed or its net's clock
        reads its net-time deadline, read on time though the engine notices it only at
        the next call on the net."""
        return self._ids.ended or RealTimeLimits.past(self._ids) or NetTimeDeadlines.passed(self._ids)

    @property
    def launch_value(self) -> LaunchValue:
        """The value the firing's launch handed it: ``None``, a boolean, a finite number
        or a text."""
        return self._ids.launch_value

    @property
    def launched_at(self) -> datetime.datetime:
        """The instant of the firing's launch on its net's clock, an aware UTC
        datetime, the one its ``Launched`` tells."""
        launched = self._ids.launched_at
        assert launched is not None, "a body runs only once its firing has launched"
        return launched

    @property
    def due_at(self) -> Optional[datetime.datetime]:
        """The due instant on its net's clock the firing of a timed transition was
        chosen for (``Transition.timing``), never after it was chosen, the one its
        ``Launched`` tells; ``None`` for an untimed transition. On a clock that moves,
        ``launched_at`` less this is how late it was."""
        return self._ids.due_at

    @property
    def deadline_at(self) -> Optional[datetime.datetime]:
        """The instant on its net's clock by which the firing must have landed, worked
        out at its launch (``Transition.net_time_deadline``), the one its ``Launched``
        tells; ``None`` for a transition that declares none."""
        return self._ids.deadline_at

    @property
    def times(self) -> Optional[int]:
        """How many times the firing of a batch transition does its transition
        (``Transition.batch``), fixed at its first moment, the one its ``Reserved`` or
        ``Launched`` tells; ``None`` for a transition that does not fire in
        batches."""
        return self._ids.times

    def note(self, text: str) -> None:
        """Set the firing's note to ``text``: what the firing meant, such as ``"a
        casualty at hub 2"``. A later call replaces the text, and the empty text clears
        it. The note is told only if the firing lands, on its ``Landed`` and its
        outcome (``FiringOutcome.note``); a firing that fails, times out or is
        cancelled tells none. It is data: nothing in a net or the engine reads it, it
        is no part of the marking, and a save, a copy and a duplicate hold none.
        Anything but a text is refused with ``TypeError``. A note set once the engine
        has let go of the firing (``abandoned``) is dropped with it, with no error."""
        if not isinstance(text, str):
            raise TypeError(f"a firing's note is a text, not {_short_repr(text)}")
        self._ids.note = text or None

    def __repr__(self) -> str:
        return f"FiringInfo(id={self.id}, real_time_left={self.real_time_left:.3f}, abandoned={self.abandoned})"


@dataclass(eq=False)
class AbandonedFunction:
    """A function the engine let go of while it still ran (``AbandonedFunctions``):
    the firing's id and its transition, the net the firing was in, and the event loop
    it ran under. ``returned`` is set by the function's own thread when it returns, or
    once its loop closed; ``told`` once ``FunctionReturned`` is recorded. ``kind`` is
    why its firing failed, ``"timed_out"``, ``"deadline_passed"`` or ``"cancelled"``,
    and ``launched_at`` when its firing launched, on its net's clock."""

    firing: int
    transition: str
    net: "Net"
    loop: Optional[asyncio.AbstractEventLoop] = None
    returned: threading.Event = field(default_factory=threading.Event)
    told: bool = False
    kind: Literal["timed_out", "deadline_passed", "cancelled"] = "cancelled"
    launched_at: Optional[datetime.datetime] = None
    _future: Optional[asyncio.Future] = None
    # The function's own running state: its task, whose loop a call looks at (``AbandonedFunctions._has_returned``),
    # and what a wait under any loop arms on (``AbandonedFunctions._until_one_returns``).
    _running: Optional["_Running"] = None


class _Running:
    """A body's function on a thread or as a task, the task kept: whether it has
    begun and whether it has returned, and its record once the engine abandons it. The
    function's thread or task and the engine meet here, under ``lock``, so that a
    function that returns as it is abandoned is told once, and so that whether the body
    begins is decided once: by its start (``begin``) or by its firing's end
    (``AbandonedFunctions._let_go``), whichever takes the lock first. A body whose
    firing ended, or ran out of time, first is never called, and nothing is
    abandoned."""

    __slots__ = ("lock", "begun", "returned", "abandoned", "wakers", "task")

    def __init__(self) -> None:
        self.lock = threading.Lock()
        # ``None`` until decided: ``True`` once the body is called, ``False`` once its firing ended or ran out of
        # time first.
        self.begun: Optional[bool] = None
        self.returned = False
        self.abandoned: Optional[AbandonedFunction] = None
        # Who waits for the function to return (``Flights``): each a loop and a future
        # on it, set once it returns.
        self.wakers: list[tuple[asyncio.AbstractEventLoop, asyncio.Future]] = []
        # The task an async body runs as; ``None`` for a body on a thread.
        self.task: Optional[asyncio.Future] = None

    def begin(self, firing_ids: "FiringTokenIds") -> bool:
        """The body of the firing ``firing_ids`` is about to be called, on its thread or
        as its task's first step: whether it may be. Not once its firing has ended, nor
        once it has run past its real-time limit or its net-time deadline, which the
        engine finds at its next look: it could only be late. Then it is never called,
        and whoever waits for its return is woken."""
        out_of_time = RealTimeLimits.past(firing_ids) or NetTimeDeadlines.passed(firing_ids)
        with self.lock:
            if self.begun is not None:
                return self.begun
            self.begun = not out_of_time
            if self.begun:
                return True
            wakers, self.wakers = self.wakers, []
        for loop, future in wakers:
            _Running.wake(loop, future)
        return False

    def wake_on(self, loop: asyncio.AbstractEventLoop, future: asyncio.Future) -> bool:
        """Have ``future``, on ``loop``, set once the function returns; ``False``, and
        nothing kept, when it has returned already or will never be called."""
        with self.lock:
            if self.returned or self.begun is False:
                return False
            self.wakers.append((loop, future))
            return True

    def finish(self) -> None:
        """The function returned, or raised: called on its own thread, on the loop for a
        task, or by a call that finds its task pending on a loop that has closed
        (``AbandonedFunctions._has_returned``). An abandoned one's return is recorded on
        its record as it is marked returned, under the lock, so that a wait it ends, and
        one that finds it returned as it arms (``wake_on``), finds it recorded; then
        whoever waits for it is woken, each on its own loop, and for an abandoned one,
        whoever waits on the loop it ran under (``AbandonedFunctions.returned``). Its
        return is told by the next call on its net, never from here."""
        with self.lock:
            self.returned = True
            record = self.abandoned
            if record is not None:
                record.returned.set()
            wakers, self.wakers = self.wakers, []
        for loop, future in wakers:
            _Running.wake(loop, future)
        if record is not None and record.loop is not None and record._future is not None:
            _Running.wake(record.loop, record._future)

    @staticmethod
    def wake(loop: asyncio.AbstractEventLoop, future: asyncio.Future) -> None:
        """Set ``future`` on ``loop``, from any thread; nothing once the loop has closed."""
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            if not future.done():
                future.set_result(None)
            return
        try:
            loop.call_soon_threadsafe(_Running._set, future)
        except RuntimeError:  # the loop has closed: no one waits there
            pass

    @staticmethod
    def _set(future: asyncio.Future) -> None:
        if not future.done():
            future.set_result(None)


class _BodyThread:
    """A thread had for one body before its firing takes any token (``BodyThreads``),
    waiting on ``slot`` for the body, or for ``None`` when there is none.
    ``release`` puts ``None`` there once: when the firing lets it go, or when this
    record is collected without having handed a body over."""

    __slots__ = ("slot", "release", "__weakref__")

    def __init__(self, slot: "queue.SimpleQueue") -> None:
        self.slot = slot
        self.release = weakref.finalize(self, slot.put, None)


@dataclass(eq=False)
class ThreadCapacity:
    """A net's capacity in threads as a launching call judges by it
    (``BodyThreads.of_net``): ``cap``, how many threads the call may use, one number for
    the net and every net inside it, at any depth; ``bodies``, how many bodies are in
    flight on a thread in them at each ``per_thread`` value, from launch until the
    firing lands or fails, so that the capacity in use is an exact fraction
    (``BodyThreads.in_use``); and ``refused``, set when the system refused a thread
    while a body was in flight, which holds every body that needs one back until a
    body returns. ``RunContext.capacity`` while a run goes."""

    cap: int
    bodies: dict[int, int] = field(default_factory=dict)
    refused: bool = False


class BodyThreads:
    """Functions of the thread a synchronous body runs on. Where no
    thread can be had the launch is refused (``ThreadUnavailableError``), so the
    thread is had before the firing takes any token: ``make_sure`` starts one, and
    it waits until the firing hands it the body
    (``hand``), or lets it go (``let_go``) when the body will not run: the take
    raised, or the firing failed or was cancelled first. Against starting the
    thread with the body, this costs one more wake of a waiting thread a firing.

    **The capacity in threads** applies to every way of launching:
    a run, a ``step``, a ``fire`` and a ``Fire`` command. Each call states a cap, a
    number of threads (``ThreadCapacity``, ``RunContext.threads``, ``threads=``), 16
    (``available``) unless the program states another. What is in use is a fact about
    the net, whoever launched them: each body of a firing in flight on a thread, in the
    net and in every net inside it, uses ``1 / per_thread`` of it (``share``,
    ``bodies_in``) until it returns; an inline body and an async body use none. A firing
    launches only when its body can start now (``fits``): one whose body needs a thread
    only while the capacity in use plus its share is no more than the cap, compared
    exactly, and a thread is had for it. A transition that would
    launch but for the capacity waits for a thread: it stays firable with its tokens in
    their places, holds lower transitions back and is not offered to the selector
    (``Firable.offer``); named by a ``fire``, it is refused (``WaitingForThreadError``).
    A thread the system refuses while a body of the net is in flight is a wait too,
    until a firing ends (``make_sure``); with none in flight it is
    ``ThreadUnavailableError``. In standard Python only one thread runs Python code at
    a time, whatever the cap: threads overlap bodies that wait, such as on the network
    or a sleep."""

    @staticmethod
    def needs_one(transition: "Transition") -> bool:
        """Whether ``transition``'s body runs on a thread: a synchronous body whose
        transition is not declared inline."""
        return not transition.inline and not AsyncFunctions.is_async(transition.function)

    @staticmethod
    def make_sure(
        transition: "Transition", capacity: Optional[ThreadCapacity] = None,
    ) -> Optional[_BodyThread]:
        """A thread waiting for ``transition``'s body, or ``None`` for a body that
        runs on none: a daemon thread the library starts for it, never one of a pool
        of the program's own, since a pool does not say how many
        of its threads are free. A start that raises is ``ThreadUnavailableError``,
        with that error its cause. In a run (``capacity``) that has a body in flight
        on a thread, the capacity is marked ``refused`` first, so that the run takes
        the error as a wait for a thread."""
        if not BodyThreads.needs_one(transition):
            return None
        try:
            return BodyThreads.start(transition)
        except ThreadUnavailableError:
            if capacity is not None and BodyThreads.busy(capacity):
                capacity.refused = True
            raise

    @staticmethod
    def available() -> int:
        """A capacity in threads no call states: 16 on every machine, so that a net
        behaves alike everywhere. Threads are not processors: a body that waits on a
        file or the network needs no processor of its own. A program that wants
        another number, the machine's processor count say, states it."""
        return 16

    @staticmethod
    def checked_cap(threads: Any) -> int:
        """``threads``, a run's cap as the program states it, if it is a whole number,
        at least 1; ``ValueError`` for anything else: 0, a negative, a number that is
        not whole, a boolean, text and ``None``. There is no run without a cap."""
        if isinstance(threads, bool) or not isinstance(threads, int) or threads < 1:
            raise ValueError(
                f"a run's threads is {threads!r}; it is a whole number, at least 1: how many threads the run's "
                f"bodies may use at once. Left out, it is {BodyThreads.available()}"
            )
        return threads

    @staticmethod
    def share(transition: "Transition") -> Fraction:
        """The part of a run's capacity one body of ``transition`` uses while it is in
        flight: ``1 / per_thread`` for a body on a thread, none for one on no thread."""
        return Fraction(1, transition.per_thread) if BodyThreads.needs_one(transition) else Fraction(0)

    @staticmethod
    def in_use(capacity: ThreadCapacity) -> Fraction:
        """The capacity the run's bodies in flight use now, exactly: each count of
        ``bodies`` over its ``per_thread``, summed."""
        return sum((Fraction(count, per_thread) for per_thread, count in capacity.bodies.items()), Fraction(0))

    @staticmethod
    def busy(capacity: ThreadCapacity) -> bool:
        """Whether a body of the run is in flight on a thread."""
        return any(capacity.bodies.values())

    @staticmethod
    def fits(capacity: Optional[ThreadCapacity], transition: "Transition") -> bool:
        """Whether a firing of ``transition`` chosen now fits the run's capacity: one
        whose transition waits for its launch always, since it is reserved and takes no
        thread until its launch; any other as its body does (``fits_body``)."""
        return transition.waits_for_launch or BodyThreads.fits_body(capacity, transition)

    @staticmethod
    def fits_body(capacity: Optional[ThreadCapacity], transition: "Transition") -> bool:
        """Whether a body of ``transition`` can start now as far as the run's capacity
        goes: one on no thread always; one on a thread while the capacity in use plus
        its share is no more than the cap and no thread has been refused since a body
        last returned. Always outside a run (``capacity`` ``None``)."""
        if capacity is None or not BodyThreads.needs_one(transition):
            return True
        if capacity.refused:
            return False
        return BodyThreads.in_use(capacity) + Fraction(1, transition.per_thread) <= capacity.cap

    @staticmethod
    def took(capacity: Optional[ThreadCapacity], transition: "Transition") -> None:
        """A firing of ``transition`` launched in the run: its body, on a thread, is
        counted in flight."""
        if capacity is not None and BodyThreads.needs_one(transition):
            capacity.bodies[transition.per_thread] = capacity.bodies.get(transition.per_thread, 0) + 1

    @staticmethod
    def returned(capacity: Optional[ThreadCapacity], transition: "Transition") -> None:
        """A firing of ``transition`` that ``took`` counted landed or failed: its share
        is free, and a thread the system refused is asked for again."""
        if capacity is None or not BodyThreads.needs_one(transition):
            return
        left = capacity.bodies.get(transition.per_thread, 0) - 1
        if left > 0:
            capacity.bodies[transition.per_thread] = left
        else:
            capacity.bodies.pop(transition.per_thread, None)
        capacity.refused = False

    @staticmethod
    def bodies_in(net: "Net") -> dict[int, int]:
        """The bodies on threads of the firings in flight in ``net`` and in every net
        inside it, at any depth, how many at each ``per_thread`` value: what is in use is
        a fact about the net, whoever launched them. A body counts
        from its launch until it returns, or until its firing fails first; one that has
        returned uses no thread while its firing waits to land."""
        EncapsulatedNets.ensure_body_may_read(net, "reading its bodies on threads")
        total: dict[int, int] = {}
        for current in KeptAnswers.with_flights(net):
            for flight in current._live.values():
                if flight.counted and flight.done is None:
                    per_thread = flight.transition.per_thread
                    total[per_thread] = total.get(per_thread, 0) + 1
        return total

    @staticmethod
    def of_net(net: "Net", cap: Optional[int] = None) -> ThreadCapacity:
        """``net``'s capacity in threads as a launching call judges by it, and as part
        two of step 7 reads it: ``cap``, or the cap in force at the last call that
        launched in it (16 before any, ``available``), the bodies in flight on threads
        in it and in the nets inside it (``bodies_in``), and whether the system refused
        a thread since a body last returned. A value: launches made with it count in it
        (``took``) and in the net."""
        EncapsulatedNets.ensure_body_may_read(net, "reading its capacity in threads")
        if cap is None:
            cap = net._threads if net._threads is not None else BodyThreads.available()
        return ThreadCapacity(cap=cap, bodies=BodyThreads.bodies_in(net), refused=net._thread_refused)

    @staticmethod
    def waiting(net: "Net", capacity: ThreadCapacity) -> list[str]:
        """The transitions of ``net`` that wait for a thread now as far as
        ``capacity`` goes, by name in declared order: firable, able to launch as far
        as their tokens go, and kept back by the capacity (``Firable.offer``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading what waits for a thread")
        return [transition.name for transition in Firable.offer(net, capacity=capacity).waiting_for_thread]

    @staticmethod
    def start(transition: "Transition") -> _BodyThread:
        """A daemon thread waiting for ``transition``'s body (``make_sure``), whatever
        the body."""
        slot: queue.SimpleQueue = queue.SimpleQueue()
        try:
            threading.Thread(
                target=BodyThreads._wait, args=(slot,), name=f"petritype body of {transition.name!r}", daemon=True,
            ).start()
        except Exception as error:
            raise ThreadUnavailableError(transition.name, error) from error
        return _BodyThread(slot)

    @staticmethod
    def hand(thread: _BodyThread, run: Callable[[], None]) -> None:
        """Have ``thread`` call ``run``. A thread takes one body, and none once let go."""
        if thread.release.detach() is None:
            raise RuntimeError("a body was handed to a thread that had been let go")
        thread.slot.put(run)

    @staticmethod
    def let_go(thread: Optional[_BodyThread]) -> None:
        """Tell ``thread`` there is no body for it, unless it was handed one: it
        ends."""
        if thread is not None:
            thread.release()

    @staticmethod
    def _wait(slot: "queue.SimpleQueue") -> None:
        run = slot.get()
        if run is not None:
            run()


class AbandonedFunctions:
    """Functions of the functions the engine let go of while they still ran:
    the function of a firing that ran past its real-time limit
    (``RealTimeLimits``) or its net-time deadline (``NetTimeDeadlines``), or of a
    cancelled firing, on a thread that cannot be stopped, or as a task whose
    cancellation has not landed yet.

    Its firing has failed: its tokens are back, and what the function returns, or
    writes into a net, is refused (``ReadOnlyError``, ``EncapsulatedNets.ensure_body_may_change``).
    The firing keeps every token it was handed in use until the function returns
    (``HeldTokens.keeps``), whether it ran out of time or was
    cancelled.
    Until it returns, no net launches anything that is the net the program holds or
    inside it, wherever the abandoned firing's transition sits: the net it was in,
    every net around that, and every net inside those (``ensure_none``,
    ``FunctionStillRunningError``). So runaway functions cannot pile up, and nothing
    fires beside one still acting outside the net. Reading, saving and putting tokens
    in stay allowed. Each net keeps its own in ``Net._abandoned``, in memory only,
    and a reset of the protocol runner carries them to the net it builds
    (``carry_over``). When one returns, ``FunctionReturned`` is recorded on its net by
    the next call on it, or on a net around it, that launches or lands (``notice``):
    never by itself, outside a call."""

    @staticmethod
    def _let_go(net: Optional["Net"], transition_name: str, firing_ids: FiringTokenIds) -> Optional[AbandonedFunction]:
        """The firing ends without landing: it is marked ended, and its function, if
        it still runs, is abandoned and recorded on ``net``. A body that has not begun
        never will (``_Running.begin``): nothing is abandoned, and whoever waits for its
        return is woken. Returns the record, or None when no function runs."""
        firing_ids.ended = True
        running = firing_ids.running
        if running is None or net is None or firing_ids.firing is None:
            return None
        try:
            loop: Optional[asyncio.AbstractEventLoop] = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        with running.lock:
            if running.returned or running.abandoned is not None or running.begun is False:
                return running.abandoned
            if running.begun is None:
                running.begun = False
                wakers, running.wakers = running.wakers, []
            else:
                wakers = None
                record = AbandonedFunction(
                    firing_ids.firing, transition_name, net, loop,
                    kind="timed_out" if firing_ids.timed_out else "deadline_passed" if firing_ids.deadline_passed
                    else "cancelled",
                    launched_at=firing_ids.launched_at, _running=running,
                )
                if loop is not None:
                    record._future = loop.create_future()
                running.abandoned = record
        if wakers is not None:
            for waiter_loop, future in wakers:
                _Running.wake(waiter_loop, future)
            return None
        net._abandoned = [*net._abandoned, record]
        KeptAnswers.changed(net)
        return record

    @staticmethod
    def notice(net: "Net") -> None:
        """What every call on ``net`` that launches or lands does first: record
        ``FunctionReturned`` for each function abandoned in its tree that has returned
        (``in_tree``)."""
        AbandonedFunctions.in_tree(net)

    @staticmethod
    def _sweep(net: "Net") -> None:
        """Record ``FunctionReturned`` for each of the net's abandoned functions that has
        returned (``_has_returned``), in the order they were abandoned, and forget them:
        the tokens its firing was handed are free (``HeldTokens._let_go_abandoned``). One
        carried over from a net inside the net this one replaced (``_carry_over``) is
        forgotten untold."""
        if net._elsewhere and any(AbandonedFunctions._has_returned(record) for record in net._elsewhere):
            for record in net._elsewhere:
                if AbandonedFunctions._has_returned(record):
                    record.told = True
                    HeldTokens._let_go_abandoned(record.net, record)
            net._elsewhere = [record for record in net._elsewhere if not record.told]
            KeptAnswers.changed(net)
        records = net._abandoned
        if not records or not any(AbandonedFunctions._has_returned(record) for record in records):
            return
        kept, told = [], []
        for record in records:
            if not record.told and AbandonedFunctions._has_returned(record):
                record.told = True
                HeldTokens._let_go_abandoned(net, record)
                told.append(record)
            elif not record.told:
                kept.append(record)
        net._abandoned = kept
        KeptAnswers.changed(net)
        if told and NetEvents.observed(net):
            with NetEvents.one_change():
                for record in told:
                    NetEvents.tell(net, FunctionReturned(firing=record.firing, transition=record.transition))

    @staticmethod
    def of(net: "Net") -> tuple[AbandonedFunction, ...]:
        """The net's own abandoned functions not yet told returned, in the order
        abandoned: those still running, and any that returned since the last call on
        the net. Records nothing."""
        EncapsulatedNets.ensure_body_may_read(net, "reading its abandoned functions")
        return tuple(net._abandoned)

    @staticmethod
    def _holding(net: "Net") -> tuple[AbandonedFunction, ...]:
        """``of``, and those carried over to the net unlisted (``_carry_over``): every
        abandoned function that holds it."""
        return (*net._abandoned, *net._elsewhere)

    @staticmethod
    def returned(record: AbandonedFunction) -> Awaitable[None]:
        """An awaitable, on the loop the function ran under, that ends once it has
        returned. Its return is told by the next call on its net (``notice``)."""
        future = record._future
        if future is None:
            raise ValueError("this function was abandoned with no event loop to tell its return")
        AbandonedFunctions._has_returned(record)
        return asyncio.shield(future)

    @staticmethod
    def _has_returned(record: AbandonedFunction) -> bool:
        """Whether the function ``record`` names has returned (``returned``): its own
        thread or task set it, or its task is still pending on an event loop that has
        closed, which can never run it again, and it is finished here as a return is
        (``_Running.finish``)."""
        if record.returned.is_set():
            return True
        running = record._running
        task = None if running is None else running.task
        if running is None or task is None or task.done() or not task.get_loop().is_closed():
            return False
        running.finish()
        return True

    @staticmethod
    async def _until_one_returns(records: Sequence[AbandonedFunction]) -> None:
        """Block until one of the functions ``records`` names has returned, at once if
        one has (``_has_returned``), under whatever loop it was abandoned: each wakes
        this loop as it returns (``_Running.wake_on``). What a run, or a wait, held by
        functions whose transitions are switched off when they fail waits on
        (``Retries.ensure_run_may_launch``)."""
        loop = asyncio.get_running_loop()
        woken: asyncio.Future = loop.create_future()
        armed: list[_Running] = []
        try:
            for record in records:
                if AbandonedFunctions._has_returned(record):
                    return
                running = record._running
                if running is None:
                    continue
                if not running.wake_on(loop, woken):
                    return  # it returned as it was looked at: its return is recorded (``_Running.finish``)
                armed.append(running)
            await woken
        finally:
            for running in armed:
                with running.lock:
                    running.wakers = [each for each in running.wakers if each[1] is not woken]
            if not woken.done():
                woken.cancel()

    @staticmethod
    def in_tree(net: "Net", sweep: bool = True) -> list[AbandonedFunction]:
        """The abandoned functions of every net in the tree ``net`` is in: from the
        outermost net around it (``Containment.outermost``), every net inside, at any
        depth, in walk order, each net's own then those carried over to it from the
        nets inside the net it replaced (``_carry_over``). With ``sweep``, those that
        returned are told first and left out."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the abandoned functions of its tree")
        found: list[AbandonedFunction] = []
        stack = [Containment.outermost(net)]
        visited: set[int] = set()
        while stack:
            current = stack.pop()
            if id(current) in visited:
                continue
            visited.add(id(current))
            if not KeptAnswers.tree(current).abandoned:
                continue  # none here nor below: what the net around keeps of it says so
            if sweep:
                AbandonedFunctions._sweep(current)
            found.extend(current._abandoned)
            found.extend(current._elsewhere)
            for place in current.places:
                if isinstance(place, SubnetPlace):
                    stack.append(place.subnet)
                elif place.nested:
                    # A token whose nets cannot be read carries none here: the launch says so.
                    for token in place.tokens:
                        stack.extend(Containment.carried(token))
        return found

    @staticmethod
    def ensure_none(net: "Net", act: str) -> None:
        """Refuse ``act``, a launch in ``net``, with ``FunctionStillRunningError`` while
        a function abandoned in its tree still runs (``in_tree``)."""
        found = AbandonedFunctions.in_tree(net)
        if found:
            raise FunctionStillRunningError(act, tuple((record.transition, record.firing) for record in found))

    @staticmethod
    def _carry_over(old: "Net", new: "Net") -> None:
        """``new`` is built in place of ``old`` (the protocol runner's reset or load):
        every function abandoned in ``old``'s tree that has not been told returned goes
        on holding ``new``, so neither lifts the refusal. ``old``'s own are recorded on
        ``new`` under their transitions' names in ``old``, whether or not ``new`` has
        such a transition, listed (``of``) and told returned there; those of the nets
        inside ``old`` are kept on ``new`` unlisted and forgotten untold when they
        return, so that no firing of a net inside is told as ``new``'s."""
        own = [record for record in old._abandoned if not record.told]
        inside = [
            record for record in AbandonedFunctions.in_tree(old, sweep=False)
            if all(record is not each for each in own)
        ]
        for record in own:
            record.net = new
        new._abandoned = [*new._abandoned, *own]
        new._elsewhere = [*new._elsewhere, *inside]
        old._abandoned = []
        old._elsewhere = []
        KeptAnswers.changed(old)
        KeptAnswers.changed(new)


@dataclass(frozen=True)
class FiringInFlight:
    """A firing in flight (``NetOperations.firings_in_flight``): its id, its
    transition, when it launched, on its net's clock, and every token it took or
    reads, as its ``Launched`` lists them (``LaunchedToken``). ``values`` holds, index
    for index with ``tokens``, each token itself: the one the engine keeps for a token
    taken, to read and not to change, and the one in its place for a token read; and
    ``keys`` each token's keys, those it was taken with or rests with, for a reader
    to hand ``Keys.of``: ``None`` where none are kept current, which the read then
    works out (``Keys.kept_at``).
    ``due_at`` is the due instant a firing of a timed transition was chosen for,
    ``None`` for an untimed one, and ``deadline_at`` its net-time deadline, ``None``
    for a transition that declares none. ``room_reserved`` is the room it holds for
    tokens coming in each place with a capacity its output arcs feed, by place as
    its transition names it, in the order of the output arcs: the most each arc may
    carry beyond the tokens the firing took from that place, a place listed only
    where that is more than none (``PlaceLimits``); after them, the room its arcs'
    reach entries hold in the places of the nets its tokens carry, each named as a
    ``CarriedPlace``, by input arc, each arc's tokens oldest first, each token's
    entries, and each entry's nets in the token's order; and ``left_behind`` what
    its arcs that take all left behind for a place's limit (``LeftBehind``).
    ``try_number`` is the number of its try in flight, 1 for its first
    (``Retries``); ``launched_at`` is the launch of its first. ``times`` is how many
    times a batch firing does its transition (``Batches``), ``None`` for any other."""

    firing: int
    transition: str
    launched_at: datetime.datetime
    tokens: tuple[LaunchedToken, ...]
    values: tuple[Any, ...] = field(default=(), compare=False, repr=False)
    due_at: Optional[datetime.datetime] = None
    deadline_at: Optional[datetime.datetime] = None
    room_reserved: tuple[tuple[Union[PlaceKey, CarriedPlace], int], ...] = ()
    left_behind: tuple[LeftBehind, ...] = ()
    keys: tuple[Optional[dict[str, KeyValue]], ...] = field(default=(), compare=False, repr=False)
    try_number: int = 1
    times: Optional[int] = None


@dataclass(frozen=True)
class FiringBetweenTries(FiringInFlight):
    """A firing between tries (``NetOperations.firings_between_tries``, ``Retries``):
    as a ``FiringInFlight``, with ``try_number`` the tries made so far and
    ``next_try_at`` the instant, on its net's clock, its next try is due."""

    next_try_at: Optional[datetime.datetime] = None


@dataclass(frozen=True)
class FiringReserved:
    """A firing reserved and not yet launched (``NetOperations.firings_reserved``): its
    id, its transition, when it was reserved, on its net's clock, and every token
    it took or reads, as its ``Reserved`` lists them (``LaunchedToken``); ``values``,
    ``due_at``, ``room_reserved``, ``left_behind``, ``keys`` and ``times`` as for
    ``FiringInFlight``: a reservation holds its room from the moment it is made."""

    firing: int
    transition: str
    reserved_at: datetime.datetime
    tokens: tuple[LaunchedToken, ...]
    values: tuple[Any, ...] = field(default=(), compare=False, repr=False)
    due_at: Optional[datetime.datetime] = None
    room_reserved: tuple[tuple[Union[PlaceKey, CarriedPlace], int], ...] = ()
    left_behind: tuple[LeftBehind, ...] = ()
    keys: tuple[Optional[dict[str, KeyValue]], ...] = field(default=(), compare=False, repr=False)
    times: Optional[int] = None


@dataclass(frozen=True)
class LongestFiring:
    """A firing in flight somewhere in a tree of nets (``InFlightSummary``): its id,
    its transition, when it launched, on the net's clock, ``path``, the way down
    to the net it is a firing of from the net asked, ``()`` for that net's own, and
    ``net``, that net."""

    firing: int
    transition: str
    launched_at: datetime.datetime
    path: tuple[PathStep, ...]
    net: "Net" = field(compare=False, repr=False)


@dataclass(frozen=True)
class InFlightSummary:
    """What is in flight in a net and every net inside it
    (``NetOperations.in_flight_summary``): ``reserved``, its firings reserved and not
    launched; ``between_tries``, its firings between tries (``Retries``);
    ``in_flight``, its firings in flight, a body
    that has returned and is not landed among them; ``abandoned``, the abandoned
    functions that make the tree refuse launches, those carried over a reset or a load
    included, listed or not; and ``longest``, the firing in flight launched earliest,
    ``None`` when none flies. An abandoned function and a reservation are never the
    longest."""

    reserved: int
    in_flight: int
    abandoned: int
    longest: Optional[LongestFiring]
    between_tries: int = 0


@dataclass(frozen=True)
class Holder:
    """A firing that holds a token or a net (``NetOperations.token_held_by``,
    ``NetOperations.net_held_by``): its id, its transition, ``net``, the net it is
    a firing of, ``reserved``, whether it is reserved and waits for its launch
    (``Transition.waits_for_launch``) rather than launched, and ``between_tries``,
    whether it waits between tries (``Retries``)."""

    firing: int
    transition: str
    net: "Net" = field(compare=False, repr=False)
    reserved: bool = False
    between_tries: bool = False


class _InUse(NamedTuple):
    """A token a launch passes over (``HeldTokens.in_use``): who holds it and why
    that holds the launch back, in words; the transition of the firing that holds it;
    that firing's id, for a token it reads or its function keeps; and whether the
    token is a carrier whose net, at any depth, has a firing in flight or reserved."""

    who: str
    why: str
    holder: str
    firing: Optional[int]
    carrier: bool


class HeldTokens:
    """Functions over the tokens firings in flight read: readers
    share, takers are alone. A firing that reads a token holds it, shared, from its
    launch until it lands or fails, and a survey holds the tokens it was handed, not
    its place, so that tokens arriving later are free. An inhibitor arc holds
    nothing. A token being read is still in its place: it counts towards whether a
    transition is enabled and whether a net is quiescent. Each net keeps its own in
    ``Net._reading``, in memory only, set by every driver as it launches a firing
    (``hold``) and cleared as the firing lands or fails (``let_go``).

    A firing that ran out of time or was cancelled while its function runs on,
    abandoned (``AbandonedFunctions``), holds every token it was handed, read or taken
    and put back, the same way until the function returns (``keeps``).

    - **Takers pass over it.** An arc that takes is offered the oldest free token
      its filter accepts, and one that takes all waits while a token its filter
      accepts is read (``Bindings``, given ``by_place``). A transition that fits
      only read tokens is enabled and cannot launch until one is free; it is
      firable meanwhile unless outranked, and holds lower ones back (``Firable``), so
      a taker that must not be overtaken by readers is given a higher priority.
    - **Nothing else changes it.** The program, its drivers and every other body
      are refused, with ``HeldByBodyError`` naming the firing, a removal or a
      replacement of a token being read, and any write into or run of a net such a
      token carries, or a net inside one (``held_still``); deep stepping passes over
      such a net. So what a firing read is still true when it lands."""

    @staticmethod
    def _hold(net: "Net", transition: str, firing_ids: FiringTokenIds) -> None:
        """A firing of ``transition`` has launched, handed the tokens ``firing_ids.read``
        names: they are held until it lands (``let_go``)."""
        if firing_ids.read:
            net._reading.append((transition, firing_ids))
            KeptAnswers.held_by(net, firing_ids)

    @staticmethod
    def _let_go(net: "Net", firing_ids: FiringTokenIds) -> None:
        """The firing ``firing_ids`` names has landed or failed: what it read is free,
        unless its function still runs, abandoned (``keeps``), when every token it
        was handed stays held until the function returns
        (``AbandonedFunctions._sweep``)."""
        if HeldTokens.keeps(firing_ids):
            running = firing_ids.running
            record = None if running is None else running.abandoned
            if record is not None and all(entry[1] is not firing_ids for entry in net._reading):
                net._reading.append((record.transition, firing_ids))
                KeptAnswers.held_by(net, firing_ids)
            return
        if any(entry[1] is firing_ids for entry in net._reading):
            net._reading[:] = [entry for entry in net._reading if entry[1] is not firing_ids]
            KeptAnswers.held_by(net, firing_ids)

    @staticmethod
    def keeps(firing_ids: FiringTokenIds) -> bool:
        """Whether a firing that has ended holds every token it was handed: its
        function, abandoned when it ran out of time or was cancelled, has not been
        told returned."""
        running = firing_ids.running
        record = None if running is None else running.abandoned
        return record is not None and not record.told

    @staticmethod
    def _let_go_abandoned(net: "Net", record: AbandonedFunction) -> None:
        """The abandoned function ``record`` names has been told returned: the tokens
        its firing was handed are free, from here on (``KeptAnswers``)."""
        freed = [
            entry for entry in net._reading
            if entry[1].running is not None and entry[1].running.abandoned is record
        ]
        for _transition, firing_ids in [entry for entry in freed if entry[1].next_try_ms is not None]:
            # A firing between tries holds what it reads as a reservation does, its last try's function gone.
            firing_ids.running = None
            firing_ids.ended = False
        for flight in net._live.values():
            firing_ids = flight.firing_ids
            if firing_ids.next_try_ms is not None and firing_ids.running is not None and firing_ids.running.abandoned is record:
                firing_ids.running = None
                firing_ids.ended = False
        freed = [entry for entry in freed if entry[1].next_try_ms is None]
        net._reading[:] = [entry for entry in net._reading if all(entry is not each for each in freed)]
        for _transition, firing_ids in freed:
            KeptAnswers.held_by(net, firing_ids)

    @staticmethod
    def holds(firing_ids: FiringTokenIds) -> list[PlaceTokenId]:
        """The tokens the firing ``firing_ids`` holds: those it reads while in flight;
        once it has ended, every token it was handed while it ``keeps`` them, and
        none after."""
        if not firing_ids.ended:
            return firing_ids.read
        if not HeldTokens.keeps(firing_ids):
            return []
        taken = [(key, token_id) for key, ids in firing_ids.consumed.values() for token_id in ids]
        return [*firing_ids.read, *taken]

    @staticmethod
    def holders(net: "Net", place: PlaceKey, token_id: int) -> tuple[Holder, ...]:
        """The firings that hold the token ``token_id`` at ``place``, as ``net`` names
        the place (``holds``): those in flight that read it, and those whose function,
        abandoned, keeps it, of ``net`` and, at a port, of the net across it
        (``sides``), in the order holders are listed (``order``); none when it is free."""
        node = net.place(place)
        found: list[tuple[tuple, Holder]] = []
        for rank, side in enumerate(HeldTokens.sides(net, place, node)):
            for transition, firing_ids in side._reading:
                if firing_ids.firing is None or not any(
                    held == token_id and side.place(key) is node for key, held in HeldTokens.holds(firing_ids)
                ):
                    continue
                found.append((HeldTokens.order(firing_ids, rank), HeldTokens.holder(side, transition, firing_ids)))
        found.sort(key=lambda entry: entry[0])
        return tuple(holder for _order, holder in found)

    @staticmethod
    def order(firing_ids: FiringTokenIds, outward: int) -> tuple:
        """Where a holder goes among the holders of one token or net: oldest launched
        first, a firing reserved by when it was reserved; at one moment, the firing of
        the net nearer the outermost net first, ``outward`` counting the nets from the
        one held outward (the net around a subnet before the subnet, at a port); then by
        firing id."""
        at = firing_ids.reserved_at or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
        return at, -outward, firing_ids.firing

    @staticmethod
    def sides(net: "Net", place: PlaceKey, node: "Place") -> list["Net"]:
        """The nets whose firings can hold a token of ``node``, the place ``net`` names
        ``place``: the net the place belongs to first, then, for a port of a subnet,
        the net around the subnet, which names it by its ``Port`` pair. Any other
        place has one."""
        if isinstance(place, Port):
            subnet = net.subnet(place.place)
            return [net] if subnet is None else [subnet, net]
        if not node.port:
            return [net]
        inside = net._inside
        around = None if inside is None else _NETS_BY_ID.get(inside[0])
        if inside is None or around is None or around is net:
            return [net]
        holder = around.place_named(inside[1])
        return [net, around] if isinstance(holder, SubnetPlace) and holder.subnet is net else [net]

    @staticmethod
    def held_values(net: "Net", firing_ids: FiringTokenIds) -> list[Any]:
        """The tokens a firing of ``net`` holds now: those it took, while it is in
        flight, as the engine keeps them; those it reads; and those its abandoned
        function keeps (``holds``), each found in its place."""
        values: list[Any] = []
        if not firing_ids.ended or firing_ids.next_try_ms is not None:
            values.extend(token for tokens in firing_ids.taken.values() for token in tokens)
        for key, token_id in HeldTokens.holds(firing_ids):
            node = net.place(key)
            ids = node._token_ids
            if token_id in ids:
                index = ids.index(token_id)
                if index < len(node.tokens):
                    values.append(node.tokens[index])
        return values

    @staticmethod
    def net_holders(net: "Net") -> list[Holder]:
        """The firings that hold ``net``, a net carried by a token at any depth
        (``net_holds``), in the order holders are listed."""
        return [HeldTokens.holder(side, transition, firing_ids) for firing_ids, transition, side, _took, _own
                in HeldTokens.net_holds(net) if firing_ids.firing is not None]

    @staticmethod
    def holder(net: "Net", transition: str, firing_ids: FiringTokenIds) -> Holder:
        """The firing ``firing_ids`` of ``transition`` in ``net`` as a ``Holder``,
        saying whether it is reserved: still waiting for its launch."""
        flight = net._live.get(firing_ids.firing)
        reserved = flight is not None and flight.firing_ids is firing_ids and flight.reserved
        between = reserved and firing_ids.next_try_ms is not None
        return Holder(typing.cast(int, firing_ids.firing), transition, net, reserved and not between, between)

    @staticmethod
    def net_holds(net: "Net") -> list[tuple[FiringTokenIds, str, "Net", bool, bool]]:
        """The firings that hold ``net``, a net carried by a token at any depth, in the
        order holders are listed (``order``): each firing in flight that took or reads
        a token carrying it, or a net it is inside, and each abandoned function that
        keeps such a token (``holds``), of the net the token is in and, at a port, of
        the net around its subnet (``sides``). Each with its ids, its transition, the
        net it is a firing of, whether it took the token, and whether the token
        carries ``net`` itself. A subnet is held only as a net inside a held net."""
        found: list[tuple[tuple, tuple[FiringTokenIds, str, "Net", bool, bool]]] = []
        inner, seen, outward = net, {id(net)}, 0
        while True:
            inside = inner._inside
            outer = None if inside is None else _NETS_BY_ID.get(inside[0])
            if outer is None or inside is None or id(outer) in seen:
                break
            place = outer.place_named(inside[1])
            if isinstance(place, SubnetPlace):
                if place.subnet is not inner:
                    break
            elif not (isinstance(place, Place) and place.nested):
                break
            else:
                for side in HeldTokens.sides(outer, inside[1], place):
                    outward += 1
                    firings = [(flight.transition.name, flight.firing_ids) for flight in side._live.values()]
                    firings += [entry for entry in side._reading if entry[1].ended]
                    for transition, firing_ids in firings:
                        if firing_ids.firing is None:
                            continue
                        took = (not firing_ids.ended or firing_ids.next_try_ms is not None) and any(
                            any(each is inner for each in Containment.carried(token))
                            for tokens in firing_ids.taken.values() for token in tokens
                        )
                        if took or any(
                            any(each is inner for each in Containment.carried(token))
                            for token in HeldTokens.held_values(side, firing_ids)
                        ):
                            found.append((
                                HeldTokens.order(firing_ids, outward),
                                (firing_ids, transition, side, took, inner is net),
                            ))
            seen.add(id(outer))
            inner = outer
        found.sort(key=lambda entry: entry[0])
        return [hold for _order, hold in found]

    @staticmethod
    def by_place(net: "Net", place_nodes: dict) -> dict[int, set[int]]:
        """The ids of the tokens the firings reserved or in flight read, and those an
        abandoned function keeps, by the ``id`` of their place in ``place_nodes``,
        for the search (``Bindings``): the firings of ``net`` and, at a port, of the
        net across it (``across``)."""
        held: dict[int, set[int]] = {}
        for _transition, firing_ids in net._reading:
            HeldTokens.add(held, place_nodes, firing_ids)
        ports: Optional[set[int]] = None
        for other in HeldTokens.across(net):
            if not other._reading:
                continue
            if ports is None:
                ports = {id(node) for node in place_nodes.values() if node.port}
            for _transition, firing_ids in other._reading:
                for key, token_id in HeldTokens.holds(firing_ids):
                    node = other.place_named(key)
                    if node is not None and id(node) in ports:
                        held.setdefault(id(node), set()).add(token_id)
        return held

    @staticmethod
    def across(net: "Net") -> list["Net"]:
        """The nets whose places include a port ``net`` names too: the subnet of each
        of its subnet places, and the net around it where it is a subnet."""
        nets = [place.subnet for place in net.places if isinstance(place, SubnetPlace)]
        inside = net._inside
        around = None if inside is None else _NETS_BY_ID.get(inside[0])
        if inside is not None and around is not None and around is not net:
            holder = around.place_named(inside[1])
            if isinstance(holder, SubnetPlace) and holder.subnet is net:
                nets.append(around)
        return nets

    @staticmethod
    def add(held: dict[int, set[int]], place_nodes: dict, firing_ids: FiringTokenIds) -> None:
        """Add to ``held`` (``by_place``) the tokens the firing ``firing_ids`` holds."""
        for key, token_id in HeldTokens.holds(firing_ids):
            node = place_nodes.get(key)
            if node is not None:
                held.setdefault(id(node), set()).add(token_id)

    @staticmethod
    def reader(
        net: "Net", place: PlaceKey, token_ids: Iterable[int], reserved: bool = True,
    ) -> Optional[tuple[str, FiringTokenIds, "Net"]]:
        """The transition, the ids and the net of the first firing that holds one of
        ``token_ids`` at ``place`` of ``net`` (``holds``), a firing of ``net`` or, at a
        port, of the net across it (``sides``); or ``None``. Without ``reserved``, a
        firing that waits for its launch is passed over."""
        node = net.place(place)
        if not node.port and not net._reading:
            return None
        wanted = set(token_ids)
        for side in HeldTokens.sides(net, place, node):
            for transition, firing_ids in side._reading:
                if not reserved and HeldTokens.holder(side, transition, firing_ids).reserved:
                    continue
                for key, token_id in HeldTokens.holds(firing_ids):
                    if token_id in wanted and side.place(key) is node:
                        return transition, firing_ids, side
        return None

    @staticmethod
    def side_words(net: "Net", side: "Net") -> str:
        """``side`` named for a holder's words, `` of 'Level'``, where it is another
        net than ``net``, the net across a port; else nothing."""
        return "" if side is net else f" of {_Refusals.library_words(EncapsulatedNets.label(side))[0]}"

    @staticmethod
    def holder_words(transition: str, firing_ids: FiringTokenIds, what: str, of: str = "") -> str:
        """Who holds ``what``, a token, in words: the firing of ``transition``, ``of`` a
        net when named, that reads it, until it lands; or the abandoned function of one
        that ran out of time or was cancelled and was handed it (``keeps``), until it
        returns."""
        return HeldTokens.holder_said(
            firing_ids.firing, transition, "keeps" if HeldTokens.keeps(firing_ids) else "reads",
            NetTimeDeadlines.how(firing_ids), what, of,
        )

    @staticmethod
    def holder_said(firing: Optional[int], transition: str, does: str, how: str, what: str, of: str) -> str:
        """``holder_words`` from what it needs of the firing: its id, what it ``does``
        with the token, ``"has"`` (took it), ``"reads"`` or ``"keeps"`` (its function,
        abandoned, was handed it), and ``how`` it was let go of
        (``NetTimeDeadlines.how``)."""
        if does == "keeps":
            return (
                f"the function of firing {firing} of transition {transition!r}{of}, abandoned when {how}, "
                f"was handed {what}, until it returns"
            )
        return f"firing {firing} of transition {transition!r}{of} {does} {what}, until it lands"

    @staticmethod
    def ensure_free(net: "Net", place: PlaceKey, token_ids: Iterable[int], act: str) -> None:
        """Refuse with ``HeldByBodyError``, naming the firing, ``act``, which removes or
        replaces ``token_ids`` at ``place`` of ``net``, while a firing holds one of
        them (``holds``)."""
        found = HeldTokens.reader(net, place, token_ids)
        if found is None:
            return
        transition, firing_ids, side = found
        refusal = _Refusals.held_by_body(
            net, f"{act} at {_place_words(place)}", "other",
            why=_ABANDONED_TOKEN_WHY if HeldTokens.keeps(firing_ids) else _READ_TOKEN_WHY,
            who=HeldTokens.holder_words(transition, firing_ids, "a token there", HeldTokens.side_words(net, side)),
        )
        refusal._token_in_use = True
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def in_use(net: "Net", transition: "Transition", binding: "Stage1Binding") -> Optional[_InUse]:
        """Why a launch of ``transition`` passes over a token (``_InUse``), naming the
        firing that holds it: the first token in use, its arcs in declaration order,
        each arc's tokens oldest first, those it chose and then, for an arc that takes all
        with a filter over all, the others the binding's arcs of a number leave in its
        place, which its filter would be handed (``looked_at``). A token is in use to an
        arc that takes while a firing reads it or an abandoned function keeps it
        (``reader``); to any arc while its net, at any depth, has a firing in flight; and
        to an arc that takes, does not pass on every token it takes and does not cancel
        what is reserved, while its net has one reserved (``_Node.passes_over``). Where
        none of those is in use, as where one left out of what a filter over all is
        handed changes its answer, the first in use among the other tokens of those
        arcs' places; ``None`` where none is."""
        whole: Optional[frozenset[str]] = None  # ``PassingOn.whole``, worked out where an arc needs it
        position = {arc.name: index for index, arc in enumerate(transition.inputs)}
        arcs: list[tuple[Union["BoundIncoming", "BoundRead"], bool]] = []
        for item in sorted((*binding.incoming, *binding.reads), key=lambda each: position[each.arc.name]):
            reserved = item.place.nested and item.arc.does == "take" and not item.arc.cancels_reserved
            if reserved:
                if whole is None:
                    whole = PassingOn.whole(transition)
                reserved = item.arc.name not in whole
            arcs.append((item, reserved))
            chosen = set(item.indices)
            found = HeldTokens._first_in_use(
                net, item, reserved, f"a token it would {'take' if item.arc.does == 'take' else 'read'}",
                sorted(item.indices),
            ) or HeldTokens._first_in_use(
                net, item, reserved, "a token its filter would be handed",
                [index for index in HeldTokens.looked_at(item, binding) if index not in chosen], handed=True,
            )
            if found is not None:
                return found
        for item, reserved in arcs:
            found = HeldTokens._first_in_use(net, item, reserved, "a token", range(len(item.place._tokens)))
            if found is not None:
                return found
        return None

    @staticmethod
    def _first_in_use(
        net: "Net", item: Union["BoundIncoming", "BoundRead"], reserved: bool, what: str, among: Iterable[int],
        handed: bool = False,
    ) -> Optional[_InUse]:
        """The first of the tokens ``among`` of ``item``'s place, by index, in use to
        its arc (``in_use``), ``reserved`` saying whether a firing reserved in its net
        counts, named as ``what``; ``handed`` where its filter over all would be
        handed them, so that why it holds the launch back is why such an arc waits."""
        place, ids = item.place, item.place._token_ids
        takes = item.arc.does == "take"
        for index in among:
            held = HeldTokens.reader(net, item.arc.place, [ids[index]]) if takes and index < len(ids) else None
            if held is not None:
                holder, firing_ids, side = held
                keeps = HeldTokens.keeps(firing_ids)
                once = "the function has returned" if keeps else "that firing has landed"
                why = f"{_HANDED_WHY}. Fire it again once {once}." if handed else (
                    _ABANDONED_TOKEN_WHY if keeps else _TAKER_WHY
                )
                return _InUse(
                    HeldTokens.holder_words(holder, firing_ids, what, HeldTokens.side_words(net, side)),
                    why, holder, firing_ids.firing, carrier=False,
                )
            found = Containment.busy_firing(place.tokens[index], reserved) if place.nested else None
            if found is None:
                continue
            carried, inner, firing, is_reserved = found
            label = _Refusals.library_words(EncapsulatedNets.label(inner))[0]
            within = "" if inner is carried else (
                f", a net inside {_Refusals.library_words(EncapsulatedNets.label(carried))[0]}"
            )
            stage, until, once = (
                ("reserved", "until it lands or is cancelled", "that firing has landed or has been cancelled")
                if is_reserved else ("in flight", "until it lands", "that firing has landed")
            )
            why = f"{_HANDED_WHY}. Fire it again once {once}." if handed else (
                _RESERVED_WHY if is_reserved else _BUSY_WHY
            )
            return _InUse(
                f"a firing of transition {firing!r} is {stage} in {label}{within}, which {what} at "
                f"{_place_words(item.arc.place)} carries, {until}",
                why, firing, None, carrier=True,
            )
        return None

    @staticmethod
    def looked_at(item: Union["BoundIncoming", "BoundRead"], binding: "Stage1Binding") -> Sequence[int]:
        """The tokens of ``item``'s place, by index, whose use bears on its arc in
        ``binding``: those it chose, or, for an arc that takes all with a filter
        over all, which cannot be asked of a token it is not handed, every token the
        binding's arcs of a number on its place leave, a survey arc reading only what
        it leaves (``_Node.candidates``)."""
        arc = item.arc
        if arc.does != "take" or arc.list_of != "all" or arc.filter is None or arc.filter.over is None:
            return item.indices
        chosen = {
            index for other in (*binding.incoming, *binding.reads)
            if other is not item and other.place is item.place and other.arc.list_of != "all"
            for index in other.indices
        }
        return [index for index in range(len(item.place._tokens)) if index not in chosen]

    @staticmethod
    def waiting(net: "Net", maps: Optional[tuple[dict, dict, dict]] = None) -> Optional[str]:
        """Why the net is not quiescent though nothing in it can launch, in words, or
        ``None``: a transition of it, or of a net deep stepping enters, that is
        enabled and every binding of which a launch passes over (``in_use``), so
        waiting for a free token (``EnablingDegrees``). A run that ends so has not
        quiesced, since a token in use is still in its place. ``maps`` are the net's
        (``NetOperations.maps``), when the caller has them."""
        KeptAnswers.begin(net)
        for transition, answer in zip(net.transitions, KeptAnswers.all(net, maps).values()):
            if answer.binding is None or answer.launchable:
                continue
            found = HeldTokens.in_use(net, transition, answer.binding)
            label = _Refusals.library_words(EncapsulatedNets.label(net))[0]
            return (
                f"transition {transition.name!r} of {label} is enabled, but every token it fits is in use: "
                f"{found.who if found is not None else 'a firing in flight holds them'}"
            )
        for member in NestedNets.members(net):
            if KeptAnswers.quiet(member.net):
                continue
            found_inside = HeldTokens.waiting(member.net)
            if found_inside is not None:
                return found_inside
        return None

    @staticmethod
    def held_still(net: "Net") -> Optional[tuple[Callable[[Callable[["Net"], str]], str], str]]:
        """Who holds the net still, with why that holds it, or ``None``: every firing
        ``net_held_by`` lists (``net_holds``) but the running body's own, which the
        rules on what a body may do judge. Who is a function of how a net is named,
        ``name(net)``, that names each firing by its id, its transition and its net,
        in the order holders are listed: a firing in flight that took or reads the
        token carrying the net, or a net it is inside, until it lands, or the abandoned
        function of one that was handed it, until it returns. Why says when the change
        can be made."""
        active = _ACTIVE_FIRING_IDS.get()
        holds = [
            (
                firing_ids.firing, transition, side,
                "has" if took else "keeps" if HeldTokens.keeps(firing_ids) else "reads", NetTimeDeadlines.how(firing_ids),
                f"the token that carries {'the net' if own else 'a net it is inside'}",
            )
            for firing_ids, transition, side, took, own in HeldTokens.net_holds(net) if firing_ids is not active
        ]
        if not holds:
            return None

        def who(name: Callable[["Net"], str]) -> str:
            return "; ".join(
                HeldTokens.holder_said(firing, transition, does, how, what, f" of {name(side)}")
                for firing, transition, side, does, how, what in holds
            )

        kept = sum(1 for hold in holds if hold[3] == "keeps")
        landing = len(holds) - kept
        reasons = ([_HELD_REASON] if landing else []) + ([_ABANDONED_REASON] if kept else [])
        once = ([f"{'that firing has' if landing == 1 else 'those firings have'} landed"] if landing else []) + (
            [f"{'the function has' if kept == 1 else 'those functions have'} returned"] if kept else []
        )
        return who, f"{', and '.join(reasons)}. Make the change once {' and '.join(once)}."


class Holding(BaseModel):
    """What a place holds now (``PlaceLimits.holding``): ``present``, the tokens in
    it, a token being read among them; ``out``, the tokens firings reserved or in
    flight took from it; ``coming``, the room those firings reserved in it beyond
    their own tokens out, each for the mosts its output arcs into the place may carry,
    0 in a place with no capacity, where no room is reserved; ``held``, what counts
    against the capacity, ``present + out + coming``; and ``room``, the capacity
    less ``held``, ``None`` for a place with no capacity. A frozen value."""

    model_config = ConfigDict(frozen=True)

    present: NonNegativeInt
    out: NonNegativeInt
    coming: NonNegativeInt
    held: NonNegativeInt
    room: Optional[NonNegativeInt] = None


class HeldBack(BaseModel):
    """Why a place's limit alone holds a transition back (``PlaceLimits.held_back``),
    the reason ``why_held_back`` words. ``limit``: ``"minimum"``, a place it takes
    from would keep fewer than its minimum, or ``"room"``, a place has no room for
    what the firing would reserve there. ``arc``: the transition's arc whose limit it
    is, the input arc that takes from the place for a minimum, the first declared of
    the output arcs into the place for room, and the input arc whose reach needs room for room in a place
    of a net its token carries. ``place``: the place, named as the transition names
    it (a ``Port`` pair for a port), or a ``CarriedPlace`` in the net of the oldest
    token that arc would take. It carries no numbers: what the place holds is
    ``PlaceLimits.holding``'s. A frozen value."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    limit: Literal["minimum", "room"]
    arc: str
    place: Union[str, Port, CarriedPlace]


@dataclass(frozen=True)
class _PlaceLimit:
    """A place with a limit that one transition's firings bear on (``_Limits``): the
    place, as the transition names it (``key``), the transition's arcs that take from
    it and, for a place with a capacity, its output arcs into it, as declared."""

    key: PlaceKey
    place: Place
    takes: tuple[InputArc, ...]
    outputs: tuple[OutputArc, ...]


@dataclass(frozen=True)
class _Fed:
    """A place with a capacity, other than its own, that an arc that takes all feeds
    through output arcs taking their number from it (``_TakeAll``): the place, how
    many of the transition's output arcs into it take their number from the arc
    (``along``), and the most its other output arcs into it carry (``beside``), an
    arc of all they follow counted at its least."""

    entry: _PlaceLimit
    along: int
    beside: int


@dataclass(frozen=True)
class _TakeAll:
    """An arc that takes all whose take a limit may hold back (``_Limits``): its own
    place, where that keeps a minimum, and the places with a capacity other than its
    own that output arcs taking their number from it feed (``_Fed``)."""

    arc: InputArc
    own: Optional[_PlaceLimit]
    fed: tuple[_Fed, ...]


@dataclass(frozen=True)
class _Reaching:
    """An arc that takes whose reach declares a most for what it puts at a place,
    or a least of 1 or more for what it removes there (``Reach``). A firing that
    takes a token along it needs, in the place of each net the token carries,
    room for that most less the least removed, where the place has a capacity,
    and that many tokens there that may be removed (``PlaceLimits``). ``needs`` is
    each entry that puts with the room a token's net must have for it to be
    taken: its most, or, where its number follows an arc that takes all, its
    least, less the least it removes, never below 0; that arc is named in
    ``follows`` with the entry, whose take the room bounds. ``removes`` is each
    entry with the least it removes, its exact number for an exact removal."""

    arc: InputArc
    needs: tuple[tuple[Reach, int], ...]
    follows: tuple[tuple[Reach, InputArc], ...]
    removes: tuple[tuple[Reach, int], ...] = ()


@dataclass(frozen=True)
class _Limits:
    """What places' limits bear on in the firings of one transition, worked out once
    from its net's structure (``PlaceLimits``): each place it takes from that keeps a
    minimum or has a capacity, and each place with a capacity it produces into, in
    the order its arcs name them; those of them with a capacity, the places its
    output arcs feed first, in the order of the output arcs (``capacities``); its
    arcs that take all whose take a limit may hold back; and its arcs whose reach
    declares a most (``reaching``), whose tokens' nets are looked at as they are
    chosen."""

    places: tuple[_PlaceLimit, ...]
    capacities: tuple[_PlaceLimit, ...]
    takes_all: tuple[_TakeAll, ...]
    reaching: tuple[_Reaching, ...] = ()


@dataclass(frozen=True)
class _Bound:
    """The most an arc that takes all may take now (``PlaceLimits._bounds``), and the
    place whose limit sets it, by which limit, and by which arc of the transition
    (``HeldBack.arc``); ``net`` names the net of a carried place (``CarriedPlace``)
    as a refusal does, ``None`` for a place of the net's own. ``shared``, for room
    in a place the arc feeds beside other output arcs, is the room there with what
    the arcs of a number take from it, how many output arcs there follow the arc,
    and what the others carry, so a refusal counts the whole place."""

    most: int
    place: Union[PlaceKey, CarriedPlace]
    limit: Literal["minimum", "room"]
    arc: str
    net: Optional[str] = None
    shared: Optional[tuple[int, int, int]] = None


@dataclass(frozen=True)
class _Why:
    """Why a limit holds a firing back (``PlaceLimits._held_back``): the place, which
    limit, the arc whose limit it is (``HeldBack.arc``), and what it has, the tokens
    present for a minimum and its room for a capacity, beside what the firing would
    take or needs; ``net`` names the net of a carried place as ``_Bound`` does. For a
    batch firing whose count a limit stopped below its least (``Batches``), what it has
    before the firing and what the whole firing needs at its least."""

    place: Union[PlaceKey, CarriedPlace]
    limit: Literal["minimum", "room"]
    arc: str
    keeps: int
    has: int
    needs: int
    net: Optional[str] = None


@dataclass(frozen=True)
class _Short:
    """A place of a net a token carries that has too little room for what a reach
    entry needs there (``PlaceLimits._short``): the net's name within the token and
    the net, the entry, the place, its room and the room needed."""

    name: str
    net: "Net"
    entry: Reach
    place: Place
    room: int
    needs: int


class PlaceLimits:
    """Functions of a place's limits: its capacity, the most tokens it may hold, and
    its minimum, how many a token leaving it must leave behind (``Place.capacity``,
    ``Place.minimum``).

    **What a place holds.** Against its capacity a place holds the tokens present, a
    token being read counted once; the tokens out, taken by a firing reserved or in
    flight; and the tokens coming, the room such a firing reserved for the sum of the
    mosts its output arcs into the place may carry, beyond its own tokens out of the
    place, an arc that takes its number from an input arc (``Arcs.as_many_as``, passing on)
    reading the number that arc took. So a firing that takes 2 from a place and
    may carry 3 back has 2 out and 1 coming there, what it holds is always ``out +
    coming``, and its tokens always fit back if it fails. A port is one place,
    whichever net's firings hold there. Against its minimum a place counts the
    tokens present only, every one, whatever an arc's filter accepts.

    **A transition is enabled only if its firing fits.** Each place with a capacity
    that output arcs feed has room for the sum of their mosts, and each place it takes
    from keeps its minimum once everything the firing takes from it has left. An
    arc that takes all takes the oldest tokens its filter accepts, no more than the
    tokens present less its place's minimum and less what the arcs of a number take
    there, nor than the room in each other place output arcs taking their number
    from it feed, beside what the transition's other output arcs carry there; with a
    declared least its
    transition waits while it cannot take that many. The room is reserved, and the
    minimum judged, as the firing's tokens are taken, at its reservation or its
    launch, and held until it lands or fails. A transition a limit holds back is not
    enabled, in every sense, and a refusal to fire it says why (``why_held_back``). A
    batch firing is judged whole, every number multiplied by its ``times``, and a
    batch transition whose count a limit stopped below its least is held back by
    that limit (``Batches``).

    **Room in a carried net.** An arc that takes whose reach declares a most for
    what it puts at a place (``Reach``) needs room in that place of each net its
    token carries, where the place has a capacity, for that most less the least the
    entry removes there, never below 0: a token whose net has too little is passed
    over, as its filter would, an arc that takes all whose number such an entry
    follows takes no more than that room plus that least, and the room is reserved
    as the token is taken and held as any room is, told by ``CarriedPlace``
    (``_carried_holds``). So a full place whose entry puts 1 and removes 1 needs no
    room. An entry that removes at least n passes over, likewise, a token whose
    net has fewer than n tokens there that may be removed, those no firing of
    that net reserved or reads (``_lacking``).

    **Nothing from outside a firing breaks a limit.** A caller's write that would
    take a place over its capacity is refused with ``PlaceFullError``, and one that
    would leave fewer tokens than before and fewer than the minimum with
    ``BelowMinimumError``, whole, nothing changed; a load restores a marking below a
    minimum, never over a capacity. A body's write into a net its token carries is
    checked against the capacity as it is made, counting its earlier writes, and
    again as its firing lands; against the minimum only as its firing lands, on the
    whole of its writes into each place, so a removal may be made good by a later
    put.

    **A net without limits pays nothing.** The engine looks at a transition's
    output side only for places that declare a capacity, and at the minimum only
    for places that declare one: a transition that touches neither has no
    ``_Limits``, and its searches and launches do what they did without limits."""

    @staticmethod
    def holding(net: Net, place: PlaceKey) -> Holding:
        """What the place of ``net`` named ``place`` holds now (``Holding``): a place
        of its own by name, or a port of one of its subnet places by the pair.
        ``KeyError`` for a name that holds no tokens (``Net.place``)."""
        EncapsulatedNets.ensure_body_may_read(net, f"reading what {_place_words(place)} holds")
        return PlaceLimits._holding(net.place(place))

    @staticmethod
    def _holding(place: Place) -> Holding:
        """``holding`` of a place itself: kept as firings come and go for a place with
        a capacity, and for any other the tokens its net's firings took from it,
        counted, with no room reserved."""
        present = len(place._tokens)
        if place.capacity is not None:
            held = present + place._out + place._coming
            return Holding(
                present=present, out=place._out, coming=place._coming, held=held,
                room=max(place.capacity - held, 0),
            )
        out = PlaceLimits._taken_from(place)
        return Holding(present=present, out=out, coming=0, held=present + out)

    @staticmethod
    def _taken_from(place: Place) -> int:
        """How many tokens firings reserved or in flight took from ``place``: those of
        the net it belongs to and, for a port, of the net around that net's subnet place."""
        owner = None if place._net is None else _NETS_BY_ID.get(place._net)
        if owner is None:
            return 0
        nets = [owner]
        around = Containment.around(owner)
        if place.port and around is not None:
            nets.append(around)
        out = 0
        for net in nets:
            for flight in list(net._live.values()):
                firing_ids = flight.firing_ids
                for name, (key, _ids) in list(firing_ids.consumed.items()):
                    if flight.place_nodes.get(key) is place:
                        out += len(firing_ids.taken.get(name, ()))
        return out

    @staticmethod
    def _forget(place: Place) -> None:
        """A copy of a place, a pickled one or one of a copied net, holds nothing for
        a firing: a firing is never copied."""
        place._out = place._coming = 0

    # --- what a transition's firings bear on, from the structure ---

    @staticmethod
    def _plan(net: Net, transition: Transition) -> Optional[_Limits]:
        """What places' limits bear on in ``transition``'s firings (``_Limits``),
        ``None`` where none does; worked out once for the net, as its maps are."""
        net._ensure_caches()
        plans = net._limits
        if plans is None:
            plans = PlaceLimits._plans(net.transitions, NetOperations.maps(net)[0])
            net._limits = plans
        return plans.get(transition.name)

    @staticmethod
    def _plans(transitions: Iterable[Transition], place_nodes: Mapping[PlaceKey, Any]) -> dict[str, _Limits]:
        """``_Limits`` of each of ``transitions`` that a limit bears on, by name."""
        plans: dict[str, _Limits] = {}
        for transition in transitions:
            found = PlaceLimits._plan_of(transition, place_nodes)
            if found is not None:
                plans[transition.name] = found
        return plans

    @staticmethod
    def _plan_of(transition: Transition, place_nodes: Mapping[PlaceKey, Any]) -> Optional[_Limits]:
        """``_Limits`` of ``transition``, its places named by ``place_nodes``."""
        entries: dict[int, tuple[PlaceKey, Place, list[InputArc], list[OutputArc]]] = {}
        for arc in transition.inputs:
            node = place_nodes.get(arc.place)
            if arc.does != "take" or not isinstance(node, Place) or (node.capacity is None and not node.minimum):
                continue
            entries.setdefault(id(node), (arc.place, node, [], []))[2].append(arc)
        for output in transition.outputs:
            node = place_nodes.get(output.place)
            if isinstance(node, Place) and node.capacity is not None:
                entries.setdefault(id(node), (output.place, node, [], []))[3].append(output)
        reaching = PlaceLimits._reaching_of(transition)
        if not entries and not reaching:
            return None
        made = {
            key: _PlaceLimit(place_key, node, tuple(takes), tuple(outputs))
            for key, (place_key, node, takes, outputs) in entries.items()
        }
        takes_all: list[_TakeAll] = []
        for arc in transition.inputs:
            if arc.does != "take" or arc.list_of != "all":
                continue
            node = place_nodes.get(arc.place)
            own = made.get(id(node)) if isinstance(node, Place) and node.minimum else None
            feeding = {
                id(place_nodes[output.place]): made[id(place_nodes[output.place])] for output in transition.outputs
                if Arcs.counted_by(output) == arc.name and id(place_nodes.get(output.place)) in made
                and place_nodes[output.place].capacity is not None and place_nodes[output.place] is not node
            }
            fed = tuple(PlaceLimits._fed(entry, arc, transition) for entry in feeding.values())
            if own is not None or fed:
                takes_all.append(_TakeAll(arc, own, fed))
        order = {id(output): position for position, output in enumerate(transition.outputs)}
        fed_first = sorted(
            (entry for entry in made.values() if entry.place.capacity is not None),
            key=lambda entry: order.get(id(entry.outputs[0]), len(order)) if entry.outputs else len(order),
        )
        return _Limits(tuple(made.values()), tuple(fed_first), tuple(takes_all), reaching)

    @staticmethod
    def _fed(entry: _PlaceLimit, arc: InputArc, transition: Transition) -> _Fed:
        """``entry``'s place as ``arc``, an arc of ``transition`` that takes all, feeds
        it (``_Fed``)."""
        inputs = {each.name: each for each in transition.inputs}
        along, beside = 0, 0
        for output in entry.outputs:
            named = Arcs.counted_by(output)
            if named == arc.name:
                along += 1
                continue
            source = inputs.get(named) if named is not None else None
            took: Optional[int] = None
            if source is not None:
                weight = Arcs.weight(source)
                took = source.at_least if weight == "all" else weight
            most = Arcs.allows(output, took)[1]
            assert most is not None, "an arc of any number into a place with a capacity is refused at build"
            beside += most
        return _Fed(entry, along, beside)

    @staticmethod
    def _reaching_of(transition: Transition) -> tuple[_Reaching, ...]:
        """``transition``'s arcs that take whose reach declares a most for what it
        puts, or a least of 1 or more for what it removes (``_Reaching``). Each
        entry that puts has the room a token's net needs for it: the most, a number
        or as many as an arc that takes a number takes, or, where the number follows
        an arc that takes all, the entry's least with that arc's own least taken,
        since that arc takes no more than the room; less the least the entry
        removes, never below 0. An entry that puts nothing needs no room, so a full
        place does not hold it back. Each entry that removes at least 1 has that
        least, the tokens a token's net must have there to be taken."""
        inputs = {arc.name: arc for arc in transition.inputs}
        found: list[_Reaching] = []
        for arc in transition.inputs:
            if arc.does != "take":
                continue
            needs: list[tuple[Reach, int]] = []
            follows: list[tuple[Reach, InputArc]] = []
            removes: list[tuple[Reach, int]] = []
            for reach in arc.reaches:
                removed = Arcs.removals(reach)[0]
                if removed:
                    removes.append((reach, removed))
                if not reach.declares_a_most() or not reach.states_a_put():
                    continue
                named = Arcs.counted_by(reach)
                source = inputs.get(named) if named is not None else None
                if source is None:
                    most = Arcs.allows(reach)[1]
                elif source.list_of == "all":
                    most = Arcs.allows(reach, source.at_least)[0]
                    follows.append((reach, source))
                else:
                    most = Arcs.allows(reach, Arcs.weight(source))[1]
                assert most is not None, "an entry that declares a most allows no more than it"
                needs.append((reach, max(most - removed, 0)))
            if needs or removes:
                found.append(_Reaching(arc, tuple(needs), tuple(follows), tuple(removes)))
        return tuple(found)

    # --- the nets a token carries, where a reach declares a most ---

    @staticmethod
    def _own_place(net: Net, name: str) -> Optional[Place]:
        """The place of ``net`` named ``name`` that holds tokens, read by the engine
        without the checks a body's reading meets; ``None`` where it has none."""
        net._ensure_caches()
        node = net._places_by_name.get(name)
        return node if isinstance(node, Place) else None

    @staticmethod
    def _carried(token: Any) -> list[tuple[str, Net]]:
        """The nets ``token`` carries, each with its name within the token; none for
        a token that carries none, or whose ``__petritype_nets__`` answers what is no
        dict of nets."""
        if not NestedNets.holds_nets(token):
            return []
        try:
            return list(NestedNets.of(token).items())
        except TypeError:
            return []

    @staticmethod
    def _short(
        reaching: _Reaching,
        token: Any,
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        reserved: Optional[Mapping[int, int]] = None,
    ) -> Optional[_Short]:
        """The first place of a net ``token`` carries where a reach entry of
        ``reaching`` needs more room than the place with a capacity has, nets in the
        token's order and entries in the reach's; ``None`` where every net has room,
        so a token taken along the arc may be."""
        for name, net in PlaceLimits._carried(token):
            for entry, needs in reaching.needs:
                if needs <= 0:
                    continue
                node = PlaceLimits._own_place(net, entry.place)
                if node is None or node.capacity is None:
                    continue
                room = PlaceLimits._room(node, aside, reserved)
                if room < needs:
                    return _Short(name, net, entry, node, max(room, 0), needs)
        return None

    @staticmethod
    def _lacking(reaching: _Reaching, token: Any) -> bool:
        """Whether a net ``token`` carries has, at the place of an entry of
        ``reaching`` that removes at least n, fewer than n tokens that may be
        removed: those present that no firing of that net reads, a token a firing
        reserved having left the place already. A net without the place is not
        reached there."""
        if not reaching.removes:
            return False
        for _name, net in PlaceLimits._carried(token):
            for entry, least in reaching.removes:
                node = PlaceLimits._own_place(net, entry.place)
                if node is None:
                    continue
                present = len(node._tokens)
                if present < least:
                    return True
                read = HeldTokens.by_place(net, {entry.place: node}).get(id(node))
                if read and present - sum(1 for token_id in node._token_ids if token_id in read) < least:
                    return True
        return False

    @staticmethod
    def _carried_key(arc_place: PlaceKey, token_id: int, name: str, place: str) -> CarriedPlace:
        """The place ``place`` of the net ``name`` of the token ``token_id`` taken from
        ``arc_place``, as the firing names it (``CarriedPlace``): a port pair's
        token by way of its subnet place."""
        if isinstance(arc_place, Port):
            return CarriedPlace((PathStep(arc_place.place), PathStep(arc_place.port, token_id, name)), place)
        return CarriedPlace((PathStep(arc_place, token_id, name),), place)

    @staticmethod
    def _follow_bounds(
        reaching: _Reaching,
        token: Any,
        token_id: int,
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        reserved: Optional[Mapping[int, int]] = None,
    ) -> dict[str, _Bound]:
        """The most each arc that takes all whose number an entry of ``reaching``
        follows may take, where ``token`` is the token taken along the reaching arc:
        the room in the entry's place of each net the token carries that has a
        capacity there, plus the least the entry removes there, the smallest, by the
        arc's name."""
        bounds: dict[str, _Bound] = {}
        for entry, source in reaching.follows:
            removed = Arcs.removals(entry)[0]
            for name, net in PlaceLimits._carried(token):
                node = PlaceLimits._own_place(net, entry.place)
                if node is None or node.capacity is None:
                    continue
                room = max(PlaceLimits._room(node, aside, reserved), 0) + removed
                found = bounds.get(source.name)
                if found is None or room < found.most:
                    key = PlaceLimits._carried_key(reaching.arc.place, token_id, name, entry.place)
                    bounds[source.name] = _Bound(room, key, "room", reaching.arc.name, EncapsulatedNets.label(net))
        return bounds

    @staticmethod
    def _carried_holds(
        limits: _Limits, binding: "Stage1Binding",
    ) -> list[tuple[CarriedPlace, Place, int, Optional[_Why]]]:
        """The room a firing with ``binding``, its tokens still in their places,
        reserves in the places of the nets its tokens carry that a reach entry
        declares a most for and that have a capacity, that most less the least the
        entry removes there where that is more than none: each place as the firing
        names it, the place, the room, and why it does not fit where it has too
        little room: by input arc as declared, each arc's tokens oldest first, each
        token's entries as declared, and each entry's nets in the token's order."""
        counts = {item.arc.name: len(item.indices) for item in binding.incoming}
        by_arc = {item.arc.name: item for item in binding.incoming}
        found: list[tuple[CarriedPlace, Place, int, Optional[_Why]]] = []
        for reaching in limits.reaching:
            item = by_arc.get(reaching.arc.name)
            if item is None:
                continue
            place = item.place
            for index in item.indices:
                token, token_id = place._tokens[index], place._token_ids[index]
                nets = PlaceLimits._carried(token)
                for entry, _needs in reaching.needs:
                    named = Arcs.counted_by(entry)
                    most = Arcs.allows(entry, counts.get(named, 0) if named is not None else None)[1]
                    assert most is not None, "an entry that declares a most allows no more than it"
                    coming = most - Arcs.removals(entry)[0]
                    if coming <= 0:
                        continue
                    for name, net in nets:
                        node = PlaceLimits._own_place(net, entry.place)
                        if node is None or node.capacity is None:
                            continue
                        key = PlaceLimits._carried_key(reaching.arc.place, token_id, name, entry.place)
                        room = PlaceLimits._room(node)
                        why = (
                            _Why(
                                key, "room", reaching.arc.name, node.capacity, max(room, 0), coming,
                                EncapsulatedNets.label(net),
                            )
                            if coming > room else None
                        )
                        found.append((key, node, coming, why))
        return found

    # --- what a place holds, as a search counts it ---

    @staticmethod
    def _present(place: Place, aside: Optional[Mapping[int, AbstractSet[int]]] = None) -> int:
        """The tokens present in ``place``, less those set aside for firings counted
        before (``EnablingDegrees``)."""
        gone = aside.get(id(place)) if aside else None
        return len(place._tokens) - (len(gone) if gone else 0)

    @staticmethod
    def _room(
        place: Place,
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        reserved: Optional[Mapping[int, int]] = None,
    ) -> int:
        """The room in ``place``, which has a capacity: the capacity less what it holds,
        counting what firings counted before hold there (``reserved``, by the ``id`` of
        the place) and the tokens they set aside as out."""
        assert place.capacity is not None
        held = (
            PlaceLimits._present(place, aside) + place._out + place._coming
            + (reserved.get(id(place), 0) if reserved else 0)
        )
        return place.capacity - held

    @staticmethod
    def _bounds(
        limits: _Limits,
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        reserved: Optional[Mapping[int, int]] = None,
    ) -> dict[str, _Bound]:
        """The most each arc of ``limits`` that takes all may take now, by its name:
        the tokens present in its place less the place's minimum and less what the
        transition's arcs of a number take there, and, for each other place output
        arcs taking their number from it feed, the room there together with what the
        transition's arcs of a number take from that place, less what its other
        output arcs into it carry, shared among the arcs that follow it, the
        smallest; the minimum named first where two are equal, and a place's room by
        the first declared of the output arcs into it."""
        bounds: dict[str, _Bound] = {}
        for take_all in limits.takes_all:
            found: Optional[_Bound] = None
            if take_all.own is not None:
                own = take_all.own.place
                found = _Bound(
                    max(PlaceLimits._present(own, aside) - own.minimum - PlaceLimits._fixed(take_all.own), 0),
                    take_all.own.key, "minimum", take_all.arc.name,
                )
            for fed in take_all.fed:
                entry = fed.entry
                room = max(PlaceLimits._room(entry.place, aside, reserved), 0) + PlaceLimits._fixed(entry)
                share = max(room - fed.beside, 0) // fed.along
                if found is None or share < found.most:
                    shared = (room, fed.along, fed.beside) if (fed.along, fed.beside) != (1, 0) else None
                    found = _Bound(share, entry.key, "room", entry.outputs[0].name, shared=shared)
            assert found is not None
            bounds[take_all.arc.name] = found
        return bounds

    @staticmethod
    def _fixed(entry: _PlaceLimit) -> int:
        """How many tokens the transition's arcs of a number take from ``entry``'s
        place in one firing."""
        return sum(weight for arc in entry.takes if isinstance(weight := Arcs.weight(arc), int))

    @staticmethod
    def _took(entry: _PlaceLimit, counts: Mapping[str, int]) -> int:
        """How many tokens a firing takes from ``entry``'s place, ``counts`` the number
        each of its arcs takes, by name."""
        return sum(counts.get(arc.name, 0) for arc in entry.takes)

    @staticmethod
    def _coming(entry: _PlaceLimit, counts: Mapping[str, int], times: int = 1) -> int:
        """The room a firing that takes ``counts`` reserves in ``entry``'s place: the
        sum of the mosts its output arcs there may carry beyond the tokens it takes
        from that place, 0 where it has no output arc there; for a batch firing of
        ``times`` times, each fixed most multiplied by ``times`` (``Arcs.allows``)."""
        if not entry.outputs:
            return 0
        most = 0
        for output in entry.outputs:
            named = Arcs.counted_by(output)
            along = Arcs.allows(output, counts.get(named, 0) if named is not None else None, times=times)[1]
            assert along is not None, "an arc of any number into a place with a capacity is refused at build"
            most += along
        return max(most - PlaceLimits._took(entry, counts), 0)

    @staticmethod
    def _held_back(
        limits: _Limits,
        counts: Mapping[str, int],
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        reserved: Optional[Mapping[int, int]] = None,
        times: int = 1,
    ) -> Optional[_Why]:
        """Why a firing that takes ``counts`` tokens along its arcs, by name, does not
        fit, or ``None`` when it does: a place it takes from would keep fewer than its
        minimum, or a place with a capacity it produces into has no room for the sum
        of the mosts its arcs there may carry, beyond the tokens the firing takes from
        that place, named by the first declared of those arcs; minimums first, each in
        the order the transition's arcs name the places. A batch firing of ``times``
        times is judged whole (``_coming``)."""
        for entry in limits.places:
            minimum = entry.place.minimum
            took = PlaceLimits._took(entry, counts) if minimum else 0
            if took:
                present = PlaceLimits._present(entry.place, aside)
                if present - took < minimum:
                    arc = next(arc for arc in entry.takes if counts.get(arc.name, 0))
                    return _Why(entry.key, "minimum", arc.name, minimum, present, took)
        for entry in limits.places:
            needs = PlaceLimits._coming(entry, counts, times)
            if needs > 0:
                room = PlaceLimits._room(entry.place, aside, reserved)
                if needs > room:
                    return _Why(entry.key, "room", entry.outputs[0].name, entry.place.capacity or 0, max(room, 0), needs)
        return None

    @staticmethod
    def _words(why: _Why) -> str:
        """``why`` in words: ``no room in place 'Out': it has room for 1 and the
        firing needs 2``, or ``place 'Stock' keeps 2: 3 are present and the firing
        would take 2``. A place of a carried net is named with its net:
        ``no room in place 'Orders In' of net 'Unit': ...``. For a batch firing that a
        limit stopped below its least, the numbers are the whole firing's at its least
        (``Batches``)."""
        if why.limit == "room":
            where = (
                _place_words(why.place) if why.net is None or not isinstance(why.place, CarriedPlace)
                else f"{_place_words(why.place.place)} of net {why.net!r}"
            )
            return f"no room in {where}: it has room for {why.has} and the firing needs {why.needs}"
        present = "1 is" if why.has == 1 else f"{why.has} are"
        return f"{_place_words(why.place)} keeps {why.keeps}: {present} present and the firing would take {why.needs}"

    @staticmethod
    def held_back(net: Net, transition: str) -> Optional["HeldBack"]:
        """Why a place's limit alone holds the transition of ``net`` named
        ``transition`` back now (``HeldBack``), or ``None``: where it is enabled,
        switched off or at its auto-concurrency, where no binding exists even without
        the limits, so that a shortage of tokens holds it back, and where none of its
        arcs touches a limit, which costs no more than a look at the net's plan. The
        same reason ``why_held_back`` words and a refusal to fire it gives. Asks the
        guard again. ``UnknownTransitionError`` for a name that is no transition of
        the net."""
        found = net.transition_named(transition) if isinstance(transition, str) else None
        if found is None:
            raise UnknownTransitionError(transition, "reading why a transition is held back")
        if PlaceLimits._plan(net, found) is None:
            return None
        if found.name in net.switched_off or EnablingDegrees.room(net, found) <= 0:
            return None
        maps = NetOperations.maps(net)
        if EnablingDegrees.of(net, found, maps).enabled:
            return None
        why = PlaceLimits._why(net, found, maps)
        return None if why is None else HeldBack(limit=why.limit, arc=why.arc, place=why.place)

    @staticmethod
    def why_held_back(net: Net, transition: Transition, maps: tuple[dict, dict, dict]) -> Optional[str]:
        """Why a limit holds ``transition`` back now, in words (``_words``), or
        ``None`` when none does: with no binding even without the limits the shortage
        of tokens is what holds it back, told as it was. Asks the guard again.
        ``held_back`` gives the same reason as a value."""
        why = PlaceLimits._why(net, transition, maps)
        return None if why is None else PlaceLimits._words(why)

    @staticmethod
    def _why(net: Net, transition: Transition, maps: tuple[dict, dict, dict]) -> Optional[_Why]:
        """Why a limit holds ``transition`` back now (``why_held_back``), or ``None``."""
        limits = PlaceLimits._plan(net, transition)
        if limits is None:
            return None
        place_nodes, incoming, read = maps
        if transition.batch:
            # Where its tokens alone give fewer times than its least, their shortage holds it back.
            least = Batches.least(transition)
            unlimited = NetOperations.bind_stage_1(
                transition, incoming, place_nodes, read, net.params, net=net, limited=False,
            )
            if unlimited is None or Batches._extend(net, transition, maps, unlimited, None, limited=False)[0].times < least:
                return None
            # A batch firing whose first time fits is held by what stopped its count below its least.
            first = NetOperations.bind_stage_1(transition, incoming, place_nodes, read, net.params, net=net)
            if first is not None:
                found, stopped = Batches._extend(net, transition, maps, first, None, explain=True)
                return stopped if found.times < least else None
        binding = NetOperations.bind_stage_1(
            transition, incoming, place_nodes, read, net.params, net=net, limited=False,
        )
        if binding is None:
            return None
        counts = {item.arc.name: len(item.indices) for item in binding.incoming}
        chosen = {item.arc.name: item for item in binding.incoming}
        bounds = PlaceLimits._bounds(limits)
        for reaching in limits.reaching:
            # The oldest token the arc would take bounds an arc that takes all
            # whose number its reach follows.
            item = chosen.get(reaching.arc.name)
            if not reaching.follows or item is None or not item.indices:
                continue
            index = item.indices[0]
            narrowed = PlaceLimits._follow_bounds(reaching, item.place._tokens[index], item.place._token_ids[index])
            for name, bound in narrowed.items():
                if name not in bounds or bound.most < bounds[name].most:
                    bounds[name] = bound
        inputs = {arc.name: arc for arc in transition.inputs}
        cut: Optional[_Why] = None
        for name, bound in bounds.items():
            arc = inputs[name]
            full = counts.get(arc.name, 0)
            if full <= bound.most:
                continue
            counts[arc.name] = bound.most
            if bound.limit == "room" and bound.shared is not None:
                # Counted with what the place's other output arcs carry.
                room, along, beside = bound.shared
                why = _Why(bound.place, "room", bound.arc, 0, room, full * along + beside, bound.net)
                if bound.most < arc.at_least:
                    return dataclasses.replace(why, needs=arc.at_least * along + beside)
            elif bound.limit == "room":
                why = _Why(bound.place, "room", bound.arc, 0, bound.most, full, bound.net)
            else:
                # Counted with what the firing's arcs of a number take there.
                own = place_nodes[arc.place]
                fixed = next((PlaceLimits._fixed(entry) for entry in limits.places if entry.place is own), 0)
                why = _Why(bound.place, "minimum", bound.arc, own.minimum, PlaceLimits._present(own), full + fixed)
            if bound.most < arc.at_least:
                return dataclasses.replace(why, needs=why.needs - full + arc.at_least)
            cut = cut or why
        why = PlaceLimits._held_back(limits, counts)
        if why is not None:
            return why
        for reaching in limits.reaching:
            # No token the arc may take has room in its nets: the oldest is named.
            item = chosen.get(reaching.arc.name)
            for index in item.indices if item is not None else ():
                short = PlaceLimits._short(reaching, item.place._tokens[index])
                if short is not None:
                    key = PlaceLimits._carried_key(
                        reaching.arc.place, item.place._token_ids[index], short.name, short.entry.place,
                    )
                    return _Why(
                        key, "room", reaching.arc.name, short.place.capacity or 0, short.room, short.needs,
                        EncapsulatedNets.label(short.net),
                    )
        # The guard refuses what a limit leaves an arc that takes all, and passes
        # every token its filter accepts.
        return cut

    # --- what a firing holds, from its reservation until it ends ---

    @staticmethod
    def _holds(limits: _Limits, counts: Mapping[str, int], times: int = 1) -> list[tuple[_PlaceLimit, int, int]]:
        """What a firing that takes ``counts``, a batch firing ``times`` times, holds in
        each place with a capacity of ``limits``: the tokens it takes there and the
        room it reserves there beyond them, where either is more than none; the places
        its output arcs feed first, in the order of the output arcs
        (``_Limits.capacities``)."""
        found = []
        for entry in limits.capacities:
            out, coming = PlaceLimits._took(entry, counts), PlaceLimits._coming(entry, counts, times)
            if out or coming:
                found.append((entry, out, coming))
        return found

    @staticmethod
    def _set_aside(limits: _Limits, counts: Mapping[str, int], reserved: dict[int, int], times: int = 1) -> None:
        """Count a firing that takes ``counts``, a batch firing ``times`` times, as
        launched in a search for the enabling degree (``EnablingDegrees``) or for a
        batch firing's next time (``Batches``): what it holds in each place with a
        capacity, its tokens out and its room coming, added to ``reserved``; the
        tokens it takes are set aside as out by the caller."""
        for entry, out, coming in PlaceLimits._holds(limits, counts, times):
            reserved[id(entry.place)] = reserved.get(id(entry.place), 0) + out + coming

    @staticmethod
    def _reserve(
        limits: _Limits, firing_ids: FiringTokenIds, binding: "Stage1Binding",
        carried: Sequence[tuple[CarriedPlace, Place, int, Optional[_Why]]] = (),
    ) -> None:
        """A firing's tokens were taken with ``binding``: it holds, until it lands or
        fails (``_release``), the tokens it took from each place with a capacity and
        the room it reserved there beyond them (``FiringTokenIds.holds``), the room
        told by place where it is more than none, in the order of the output arcs
        (``room_reserved``), and it tells what its arcs that take all left behind
        (``left_behind``). The room its reach entries reserve in the nets its tokens
        carry (``carried``, ``_carried_holds``) is held and told likewise, after,
        each place named as ``CarriedPlace``. Marks the transitions on those places
        (``KeptAnswers.place``)."""
        counts = {item.arc.name: len(item.indices) for item in binding.incoming}
        holds = PlaceLimits._holds(limits, counts, binding.times)
        for entry, out, coming in holds:
            place = entry.place
            place._out += out
            place._coming += coming
        for _key, place, coming, _why in carried:
            place._coming += coming
        firing_ids.holds = [(entry.place, out, coming) for entry, out, coming in holds]
        firing_ids.holds += [(place, 0, coming) for _key, place, coming, _why in carried]
        firing_ids.room_reserved = (
            *((entry.key, coming) for entry, _out, coming in holds if coming),
            *((key, coming) for key, _place, coming, _why in carried),
        )
        firing_ids.left_behind = binding.left_behind
        for place, _out, _coming in firing_ids.holds:
            KeptAnswers.place(place)

    @staticmethod
    def _release(firing_ids: FiringTokenIds) -> None:
        """A firing ended, landed or failed: what it held in places with a capacity is
        free again (``_reserve``), before its outputs land or its tokens go back.
        Marks the transitions on those places. Once only."""
        holds = firing_ids.holds
        if not holds:
            return
        firing_ids.holds = []
        for place, out, coming in holds:
            place._out -= out
            place._coming -= coming
        for place, _out, _coming in holds:
            KeptAnswers.place(place)

    # --- writes from outside a firing ---

    @staticmethod
    def ensure_write(
        place: Place, key: PlaceKey, adding: int, removing: int, act: str, before: int = 0, *,
        keeps: bool = True, own: int = 0,
    ) -> None:
        """Refuse ``act``, a write from outside a firing that adds ``adding`` tokens
        to ``place`` and removes ``removing``, where it would take the place over its
        capacity (``PlaceFullError``), or, unless ``keeps`` is false (a load, or a
        body's write as it is made, judged on the whole as its firing lands), leave
        fewer tokens than before and fewer than its minimum (``BelowMinimumError``);
        ``key`` names the place as the write did. ``before`` is what earlier writes not
        yet made add, a body's that land with its firing, and ``own`` the room the
        writer's own firing reserved there for them, which its writes may fill. A
        place with no limit is not looked at."""
        if place.capacity is None and not place.minimum:
            return
        present = len(place._tokens) + before
        change = adding - removing
        if place.capacity is not None and change > 0:
            held = present + place._out + place._coming - own
            if held + change > place.capacity:
                raise PlaceFullError(act, key, place.capacity, held, present, change)
        if keeps and place.minimum and change < 0 and present + change < place.minimum:
            raise BelowMinimumError(act, key, place.minimum, present, present + change)


class Enabling(BaseModel):
    """Where a transition stands now (``EnablingDegrees``): whether it is
    ``enabled``; its ``enabling_degree``, how many more firings it could start this
    instant; and whether it is ``waiting_for_free_token``, enabled with only tokens in
    use to fire with. A frozen value."""

    model_config = ConfigDict(frozen=True)

    enabled: bool = False
    enabling_degree: NonNegativeInt = 0
    waiting_for_free_token: bool = False


_NOT_ENABLED = Enabling()
_WAITING = Enabling(enabled=True, waiting_for_free_token=True)


class Outranker(BaseModel):
    """What holds an enabled transition back (``Firable``): the ``transition`` of
    higher priority and its ``priority``, the highest in the net; ``firing``, the id of
    that transition's firing in flight when a firing holds it back rather than the
    transition being firable. The one the ``OutrankedError`` refusal names: the first
    firable transition at that priority in declared order, or, where none is, the
    earliest launched firing in flight at it. A frozen value."""

    model_config = ConfigDict(frozen=True)

    transition: str
    priority: float
    firing: Optional[int] = None


class Standing(BaseModel):
    """Where a transition stands now in its net (``Firable.of_net``): its
    ``enabling`` (``EnablingDegrees``); its ``priority``, worked out from its oldest
    binding, ``None`` when it has no binding or its priority function failed;
    whether it is ``firable``; ``outranked_by``, what holds it back when it is enabled
    and outranked (``Outranker``); ``priority_failed``, whether its priority
    function failed; and, for a timed transition that is enabled
    (``TimedTransitions``), ``enabled_since``, its start, and ``due``, the instant
    it is due, both on the net's clock and ``None`` otherwise, and
    ``timing_failed``, whether its timing failed. A frozen value."""

    model_config = ConfigDict(frozen=True)

    enabling: Enabling = Enabling()
    priority: Optional[float] = None
    firable: bool = False
    outranked_by: Optional[Outranker] = None
    priority_failed: bool = False
    enabled_since: Optional[datetime.datetime] = None
    due: Optional[datetime.datetime] = None
    timing_failed: bool = False


class EnablingDegrees:
    """Functions over whether a transition is enabled and its enabling degree.

    A transition is **enabled** when it is switched on, its arcs are satisfied, its
    guard passes, and fewer of its firings are reserved or in flight than its
    ``auto_concurrency`` (``NetCheck.transition_is_enabled``). Its **enabling
    degree** is how many more firings it could start this instant: the engine's own
    search for a binding (``Bindings``), oldest tokens first, repeated, each firing
    found setting aside the tokens it would take and holding those it would read, as
    a launch does, until no binding is left or as many are found as auto-concurrency
    still allows. Only tokens free at that instant count (``HeldTokens``): a
    transition whose arcs are satisfied only by tokens in use, read by a firing in
    flight or carrying a net that has, at any depth, a firing in flight, is enabled
    with degree 0 and **waiting for a free token**, the one case where an enabled
    transition has degree 0. A place's limits count as tokens do (``PlaceLimits``):
    each firing found holds the room it would reserve and the tokens it would take,
    and leaves the minimum it would leave. Of a batch transition it counts batch
    firings, each doing its transition at least its least times (``Batches``).
    At auto-concurrency 1 it costs the search for a launch alone, and the search for
    whether it is enabled only when that finds none and a token it could use may be
    in use. Where guards link tokens a cleverer pairing could rarely start one more."""

    @staticmethod
    def room(net: Net, transition: Transition) -> int:
        """How many more firings of ``transition`` auto-concurrency allows now: its
        ``auto_concurrency`` less its firings reserved or in flight
        (``FiringCounts.unended``): a reservation counts against it as a launch does."""
        EncapsulatedNets.ensure_body_may_read(net, "reading where its transitions stand")
        return transition.auto_concurrency - FiringCounts.unended(net, transition.name)

    @staticmethod
    def of(
        net: Net,
        transition: Transition,
        maps: Optional[tuple[dict, dict, dict]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
    ) -> Enabling:
        """Where ``transition`` of ``net`` stands now. ``maps`` are the net's
        (``NetOperations.maps``) and ``held`` the tokens in use
        (``HeldTokens.by_place``), when the caller has them. A guard or a filter
        that raises raises here. Read from what the net keeps (``KeptAnswers``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading where its transitions stand")
        return EnablingDegrees.with_binding(net, transition, maps, held)[0]

    @staticmethod
    def oldest(
        net: Net,
        transition: Transition,
        maps: Optional[tuple[dict, dict, dict]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
    ) -> tuple[Optional["Stage1Binding"], bool]:
        """The oldest binding of ``transition`` now and whether a firing can launch
        with it: the binding a launch would take, passing over the tokens in use
        (``held``), or else, for a transition that waits for a free token, the oldest
        counting them, the one that makes it enabled; ``(None, False)`` when it is not
        enabled. A guard or a filter that raises raises here. Read from what the net
        keeps (``KeptAnswers``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading where its transitions stand")
        KeptAnswers.begin(net)
        answer = KeptAnswers.answer(net, transition, maps, held)
        return answer.binding, answer.launchable

    @staticmethod
    def _oldest(
        net: Net,
        transition: Transition,
        maps: tuple[dict, dict, dict],
        held: Mapping[int, AbstractSet[int]],
    ) -> tuple[Optional["Stage1Binding"], bool]:
        """``oldest`` worked out afresh: the searches themselves."""
        if transition.name in net.switched_off or EnablingDegrees.room(net, transition) <= 0:
            return None, False
        if transition.batch:
            return Batches._oldest(net, transition, maps, held)
        place_nodes, incoming, read = maps
        binding = NetOperations.bind_stage_1(
            transition=transition,
            transition_names_to_incoming_arcs=incoming,
            place_names_to_nodes=place_nodes,
            transition_names_to_read_arcs=read,
            net_params=net.params,
            held=held,
            net=net,
        )
        if binding is not None:
            return binding, True
        if not EnablingDegrees._may_be_in_use(transition, place_nodes, held):
            return None, False
        return NetOperations.bind_stage_1(
            transition=transition,
            transition_names_to_incoming_arcs=incoming,
            place_names_to_nodes=place_nodes,
            transition_names_to_read_arcs=read,
            net_params=net.params,
            net=net,
        ), False

    @staticmethod
    def with_binding(
        net: Net,
        transition: Transition,
        maps: Optional[tuple[dict, dict, dict]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
    ) -> tuple[Enabling, Optional["Stage1Binding"]]:
        """Where ``transition`` stands now (``of``), with its oldest binding
        (``oldest``), the one its priority is asked of. Its enabling degree is worked
        out when first asked and kept (``KeptAnswers.degree``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading where its transitions stand")
        KeptAnswers.begin(net)
        enabling, answer = KeptAnswers.degree(net, transition, maps, held)
        return enabling, answer.binding

    @staticmethod
    def of_net(net: Net, maps: Optional[tuple[dict, dict, dict]] = None) -> dict[str, Enabling]:
        """Where each transition of ``net`` stands now, by name, in declaration order."""
        EncapsulatedNets.ensure_body_may_read(net, "reading where its transitions stand")
        KeptAnswers.begin(net)
        return {transition.name: KeptAnswers.degree(net, transition, maps)[0] for transition in net.transitions}

    @staticmethod
    def _may_be_in_use(transition: Transition, place_nodes: dict, held: Mapping[int, AbstractSet[int]]) -> bool:
        """Whether a token ``transition`` could use may be in use, so that the search
        for whether it is enabled may find a binding where the search for a launch
        found none: an arc that takes from a place some of whose tokens are read, or
        any arc on a place of nets."""
        for arc in transition.inputs:
            if arc.does == "inhibit":
                continue
            node = place_nodes.get(arc.place)
            if node is not None and (getattr(node, "nested", False) or (arc.does == "take" and held.get(id(node)))):
                return True
        return False

    @staticmethod
    def _set_aside(binding: "Stage1Binding", reading: dict[int, set[int]], aside: dict[int, set[int]]) -> None:
        """Count the firing ``binding`` describes as launched: the tokens it takes
        set aside, by index, and those it reads held, by id, as ``HeldTokens`` holds them."""
        for item in binding.incoming:
            aside.setdefault(id(item.place), set()).update(item.indices)
        for read in binding.reads:
            ids = read.place._token_ids
            reading.setdefault(id(read.place), set()).update(ids[index] for index in read.indices if index < len(ids))


class Batches:
    """Functions of batch firing (``Transition.batch``): one firing of a batch
    transition does its transition several times, its ``times``.

    **How many times.** ``times`` is how many times the search for a binding
    (``Bindings``) finds one, each made with what the earlier times take set aside
    and the room they reserve held (``PlaceLimits``), up to the transition's
    ``batch_at_most``: so it counts tokens, filters, the guard, tokens in use, each
    place's minimum and the room at each output place, and not auto-concurrency. A
    read arc reads once: every later time is a binding with the tokens the first
    time read, which no later time takes. An arc that reads all reads what is left
    after the last time, its ``at_least`` judged each time and so bounding
    ``times``. An inhibitor arc is judged once, at the firing's first moment. A
    batch transition whose ``times`` would be below its ``batch_at_least`` is not
    enabled, in every sense, and a refusal to fire it names the place and the limit
    where a limit stopped the count (``PlaceLimits.why_held_back``). ``times`` is
    reckoned at the firing's first moment, its reservation or else its launch, and
    fixed from then: a try that fails tries the same tokens and ``times`` again.

    **One firing.** A batch firing is one firing: one id, one call of its body, one
    result, one landing or failure, one real-time limit, one thread or share of
    one, and one count against auto-concurrency and in the totals; its enabling
    degree counts batch firings (``EnablingDegrees``). Along an arc that takes its
    body is handed a list of ``times`` times the arc's weight, the first time's
    tokens first; along a read arc what one firing reads. A guard and a filter are
    asked of each time alone, and a priority function of the first time
    (``first_time``). Its body gives a list along every output arc, whose numbers
    are for one time: an exact count c carries ``times`` times c, a range ``times``
    times its least to ``times`` times its most, and as many as an input arc, or
    passing it on, what that arc took in the whole firing (``Arcs.allows``). Its
    places' limits are judged for the whole firing, and, when the net is built,
    with every number multiplied by its least. It is told with its ``times``:
    ``Reserved``, ``Launched``, ``FiringInFlight``, ``FiringReserved`` and
    ``FiringInfo`` carry it, ``None`` for any other firing."""

    @staticmethod
    def first_time(binding: "Stage1Binding") -> "Stage1Binding":
        """The binding of a batch firing's first time, what one firing would take and
        read: each arc that takes its first weight of tokens. ``binding`` itself for
        a firing that does its transition once."""
        if binding.times == 1:
            return binding
        return dataclasses.replace(
            binding,
            incoming=tuple(
                dataclasses.replace(item, indices=item.indices[:len(item.indices) // binding.times])
                for item in binding.incoming
            ),
            times=1,
        )

    @staticmethod
    def _oldest(
        net: Net, transition: Transition, maps: tuple[dict, dict, dict], held: Mapping[int, AbstractSet[int]],
    ) -> tuple[Optional["Stage1Binding"], bool]:
        """``EnablingDegrees._oldest`` for a batch transition: the batch firing a
        launch would take, passing over the tokens in use, where it does its
        transition at least its least times; else, for one that waits for a free
        token, the batch firing counting them, where that does."""
        place_nodes, incoming, read = maps
        least = Batches.least(transition)
        first = NetOperations.bind_stage_1(transition, incoming, place_nodes, read, net.params, held, net=net)
        if first is not None:
            found = Batches._extend(net, transition, maps, first, held)[0]
            if found.times >= least:
                return found, True
        if not EnablingDegrees._may_be_in_use(transition, place_nodes, held):
            return None, False
        first = NetOperations.bind_stage_1(transition, incoming, place_nodes, read, net.params, net=net)
        if first is None:
            return None, False
        found = Batches._extend(net, transition, maps, first, None)[0]
        return (found, False) if found.times >= least else (None, False)

    @staticmethod
    def least(transition: Transition) -> int:
        """The fewest times one firing of ``transition`` does it: its
        ``batch_at_least``, and 1 for a transition that does not fire in batches."""
        return transition.batch_at_least or 1

    @staticmethod
    def _extend(
        net: Net,
        transition: Transition,
        maps: tuple[dict, dict, dict],
        first: "Stage1Binding",
        held: Optional[Mapping[int, AbstractSet[int]]],
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        reserved: Optional[Mapping[int, int]] = None,
        explain: bool = False,
        limited: bool = True,
    ) -> tuple["Stage1Binding", Optional[_Why]]:
        """The batch firing of ``transition`` whose first time is ``first``, found
        with ``held``, ``aside`` and ``reserved`` as ``NetOperations.bind_stage_1``
        takes them: the search made again, each time with the tokens of the times
        before set aside and their room reserved, the read arcs given the tokens
        the first time read, until none is found or the most is reached; each arc's
        indices are those of the first time, then the second's, an arc that reads
        all given those of the last, and ``times`` how many. With ``explain``, beside it, why a limit stopped the count, where one did
        (``PlaceLimits._held_back``), told for the whole firing at its least: what the
        place has before it and what its least times need there; ``None`` otherwise. ``limited=False`` leaves the
        places' limits out, as ``bind_stage_1`` does, counting the tokens alone."""
        place_nodes, incoming, read = maps
        most = transition.batch_at_most
        limits = PlaceLimits._plan(net, transition) if limited else None
        gone: dict[int, set[int]] = {node: set(indices) for node, indices in (aside or {}).items()}
        room: Optional[dict[int, int]] = None if limits is None else dict(reserved or {})
        only = {item.arc.name: frozenset(item.indices) for item in first.reads if not item.takes_every}
        found = [first]
        stopped = False
        while most is None or len(found) < most:
            last = found[-1]
            for item in last.incoming:
                gone.setdefault(id(item.place), set()).update(item.indices)
            if limits is not None and room is not None:
                PlaceLimits._set_aside(limits, {item.arc.name: len(item.indices) for item in last.incoming}, room)
            following = NetOperations.bind_stage_1(
                transition, incoming, place_nodes, read, net.params, held, gone, net=net, reserved=room, only=only,
                inhibitors=False, limited=limited,
            )
            if following is None:
                stopped = True
                break
            found.append(following)
        why = None
        if explain and stopped and limits is not None:
            unlimited = NetOperations.bind_stage_1(
                transition, incoming, place_nodes, read, net.params, held, gone, net=net, limited=False, only=only,
                inhibitors=False,
            )
            if unlimited is not None:
                counts = {item.arc.name: len(item.indices) for item in unlimited.incoming}
                why = PlaceLimits._held_back(limits, counts, gone, room)
            if why is not None:
                # Told for the whole firing at its least: what the place had before its first
                # time, and what its least times need there, each time needing the same.
                place = next(entry.place for entry in limits.places if entry.key == why.place)
                before = PlaceLimits._room(place, aside, reserved) if why.limit == "room" else (
                    PlaceLimits._present(place, aside)
                )
                why = dataclasses.replace(why, has=max(before, 0), needs=why.needs * Batches.least(transition))
        if len(found) == 1:
            return first, why
        return Stage1Binding(
            incoming=tuple(
                BoundIncoming(
                    item.arc, item.place, tuple(index for each in found for index in each.incoming[position].indices),
                    False,
                )
                for position, item in enumerate(first.incoming)
            ),
            # A read arc reads the first time's tokens, an arc that reads all what the last time left.
            reads=tuple(
                found[-1].reads[position] if item.takes_every else item for position, item in enumerate(first.reads)
            ),
            times=len(found),
        ), why


@dataclass
class Offer:
    """What a net could launch now (``Firable.offer``). ``level`` is the priority
    the firable transitions share, ``None`` when none is firable; ``offered`` those of
    them that can launch now, in declared order, each with the binding it launches
    with in ``bindings``; ``waiting`` those that wait for a free token, each with its
    oldest binding counting tokens in use; ``waiting_for_thread`` those that could
    launch but for a run's capacity (``BodyThreads.fits``), in declared order, each
    with the binding it would launch with in ``waiting_for_thread_bindings``;
    ``priorities`` the priority of every enabled transition that holds others back,
    by name: a timed transition only once due. ``due_later`` holds each timed
    transition firable at ``level`` that can launch now but came due later than
    another firable there, with its binding, which is not offered until those that
    came due earlier have been chosen (``TimedTransitions``)."""

    level: Optional[float] = None
    offered: list["Transition"] = field(default_factory=list)
    bindings: dict[str, "Stage1Binding"] = field(default_factory=dict)
    waiting: list[tuple["Transition", "Stage1Binding"]] = field(default_factory=list)
    waiting_for_thread: list["Transition"] = field(default_factory=list)
    waiting_for_thread_bindings: dict[str, "Stage1Binding"] = field(default_factory=dict)
    priorities: dict[str, float] = field(default_factory=dict)
    due_later: dict[str, "Stage1Binding"] = field(default_factory=dict)


class Firable:
    """Functions over which transitions are firable.

    A transition is **firable** when it is enabled (``EnablingDegrees``), due if it
    is timed (``TimedTransitions``), and no transition of higher priority in its net
    is firable or has a firing in flight; with no priorities and no timings the two
    are one. Its priority is asked of its oldest binding
    (``EnablingDegrees.oldest``): the one a launch would take, or, for a transition
    that waits for a free token, the oldest counting tokens in use. A transition
    with no binding has no priority and holds nothing back. A firing keeps the
    priority worked out at its launch (``Net._flights``), and that value holds lower
    transitions back until it lands or fails. So the firable transitions share one
    priority, the highest among the enabled transitions and the firings in flight.
    A transition that waits for a free token is firable, if nothing outranks it, and
    holds lower ones back, but cannot launch; so does one that waits for a thread
    in a concurrent run (``BodyThreads``). Where the firable ones all wait, nothing
    launches. Firable is worked out as usual while the net refuses every launch
    (``AbandonedFunctions``).

    A priority holds back in every way of running: one firing at a time, the
    concurrent drivers, the protocol runner's step and start, a firing by name and a
    control's press, which refuse an outranked transition (``OutrankedError``).

    **Holding a net still.** While a firable transition waits for a token whose net,
    at any depth, has a firing in flight, the nets the tokens of its oldest binding
    carry, and those of every token a reset arc's filter over all would be handed,
    launch nothing new, at any depth, until the transition has been offered to
    the selector, stops being firable or waits only for firings reserved (``hold``,
    ``holder``), so that a net which never rests cannot keep its token for good. The
    hold lasts while the transition, its tokens come free, waits for a thread in a
    concurrent run. This holds for every input arc that needs its token free: a
    take, a reset, a read and a survey, which holds the nets of every token it would
    read. Each choice of the net around them works it out again."""

    @staticmethod
    def number(value: Any) -> Optional[float]:
        """``value`` as a priority, a finite float, or ``None`` for what is none: a
        boolean, text, an infinity, NaN, and anything that is not a real number."""
        if isinstance(value, bool) or not isinstance(value, numbers.Real):
            return None
        try:
            number = float(value)
        except (OverflowError, TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def words(priority: float) -> str:
        """A priority as the drawing and a message write it: a whole number without
        its fraction, ``5``, any other as Python writes it, ``2.5``."""
        if priority.is_integer() and abs(priority) < 1e16:
            return str(int(priority))
        return repr(priority)

    @staticmethod
    def priority(net: Net, transition: Transition, binding: "Stage1Binding") -> float:
        """The priority of a firing of ``transition`` with ``binding``: its declared
        number, or its function's answer, handed the tokens of the arcs, of the first
        time of a batch firing (``Batches.first_time``), and the parameters it asks
        for, as a question (``Questions``). ``ValueError`` naming
        the transition for an answer that is no finite number; whatever the function
        raises goes on."""
        EncapsulatedNets.ensure_body_may_read(net, "reading a priority")
        declared = transition.priority
        if not isinstance(declared, Priority):
            return declared
        handed: dict[str, Any] = {}
        asks = set(declared.asks)
        binding = Batches.first_time(binding)
        for item in (*binding.incoming, *binding.reads):
            if item.arc.name in asks:
                tokens = item.place.tokens
                handed[item.arc.name] = (
                    [tokens[index] for index in item.indices] if NetCheck.hands_a_list(item.arc)
                    else tokens[item.indices[0]]
                )
        for name in declared.asks:
            if name not in handed:
                handed[name] = net.params[name]
        answer = Questions.ask("priority", transition.name, declared.call, **handed)
        number = Firable.number(answer)
        if number is None:
            raise ValueError(
                f"the priority of transition {transition.name!r}, {declared.function!r}, answered {answer!r}; a "
                f"priority is a finite number, a whole number or one with a fraction, never true or false"
            )
        return number

    @staticmethod
    def in_flight(net: Net) -> list[tuple[str, float]]:
        """The firings of ``net`` in flight, each as its transition's name and the
        priority worked out at its launch, in the order launched."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the firings in flight")
        return list(net._flights.values())

    @staticmethod
    def of_net(net: Net, maps: Optional[tuple[dict, dict, dict]] = None, *, tolerant: bool = False) -> dict[str, Standing]:
        """Where each transition of ``net`` stands now (``Standing``), by name in
        declared order, read from what the net keeps (``KeptAnswers``). A priority
        function that fails is left out, its transition marked ``priority_failed``, not
        firable and holding nothing back in this reading; so is a timing that fails,
        marked ``timing_failed``, and a timed transition not yet due holds nothing back
        (``TimedTransitions``). A guard or a filter that raises raises here, or,
        ``tolerant``, shows its transition not enabled."""
        EncapsulatedNets.ensure_body_may_read(net, "reading where its transitions stand")
        KeptAnswers.begin(net)
        TimedTransitions.settled(net)
        timed = net._timed
        reading = ClockStates.reading(net._clock) if timed else 0
        found: dict[str, tuple[Enabling, Optional[float], bool, Optional[_Due]]] = {}
        counted: dict[str, Optional[float]] = {}
        for transition in net.transitions:
            name = transition.name
            try:
                enabling, answer = KeptAnswers.degree(net, transition, maps)
            except Exception:
                if not tolerant:
                    raise
                found[name] = (_NOT_ENABLED, None, False, None)
                counted[name] = None
                continue
            # What was last noted (``TimedTransitions.settled``): what holds now but in
            # the middle of a change.
            state = timed.get(name) if transition.timing is not None else None
            found[name] = (enabling, answer.priority, answer.binding is not None and answer.failure is not None, state)
            # A timed transition holds nothing back until it is due.
            due = transition.timing is None or TimedTransitions.is_due(state, reading)
            counted[name] = answer.priority if due else None
        level = Firable._level(net, counted.values())
        return {
            name: Standing(
                enabling=enabling, priority=priority,
                firable=enabling.enabled and counted[name] is not None and counted[name] == level,
                outranked_by=Firable._outranker(net, counted, level, priority) if enabling.enabled else None,
                priority_failed=failed,
                enabled_since=None if state is None else ClockStates.instant(state.start),
                due=None if state is None or state.due is None else ClockStates.instant(state.due),
                timing_failed=state is not None and state.failure is not None,
            )
            for name, (enabling, priority, failed, state) in found.items()
        }

    @staticmethod
    def _outranker(
        net: Net, priorities: Mapping[str, Optional[float]], level: Optional[float], priority: Optional[float],
    ) -> Optional[Outranker]:
        """What holds back an enabled transition of ``priority``, given the priority
        of each enabled transition of ``net`` by name in declared order and the
        ``level`` they and the firings in flight reach: the first of those
        transitions at ``level``, or, where none is, the earliest launched firing in
        flight at it; ``None`` when nothing outranks it."""
        if priority is None or level is None or priority >= level:
            return None
        above = next((name for name, value in priorities.items() if value == level), None)
        if above is not None:
            return Outranker(transition=above, priority=level)
        firing, name = next(
            (firing, name) for firing, (name, value) in net._flights.items() if value == level
        )
        return Outranker(transition=name, priority=level, firing=firing)

    @staticmethod
    def _level(net: Net, priorities: Iterable[Optional[float]]) -> Optional[float]:
        """The highest of ``priorities`` and of the firings in flight, ``None`` for none."""
        known = [priority for priority in priorities if priority is not None]
        known.extend(priority for _name, priority in net._flights.values())
        return max(known) if known else None

    @staticmethod
    def offer(
        net: Net,
        maps: Optional[tuple[dict, dict, dict]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
        capacity: Optional["ThreadCapacity"] = None,
    ) -> Offer:
        """What ``net`` could launch now (``Offer``): the firable transitions that can
        launch, at the one priority they share, of the timed ones those that came due
        first (``TimedTransitions``). A guard, a filter, a priority function or a
        timing that fails raises here: an error before launch. A net held still
        (``holder``) offers nothing. In a run (``capacity``), a transition whose
        body would not fit the run's capacity (``BodyThreads.fits``) waits for a
        thread: firable, holding lower ones back, and not offered. Read from what the
        net keeps (``KeptAnswers``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading what it could launch")
        KeptAnswers.begin(net)
        return Firable._offer(net, maps, held, capacity)

    @staticmethod
    def _offer(
        net: Net,
        maps: Optional[tuple[dict, dict, dict]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
        capacity: Optional["ThreadCapacity"] = None,
    ) -> Offer:
        """``offer`` within a choice that has begun (``KeptAnswers.begin``)."""
        maps = maps if maps is not None else NetOperations.maps(net)
        TimedTransitions.settled(net)
        timed = net._timed
        reading = ClockStates.reading(net._clock) if timed else 0
        found: list[tuple[Transition, Stage1Binding, bool, float, Optional[int]]] = []
        for transition in net.transitions:
            kept = net._kept.get(transition.name)
            if held is None and (kept is None or not KeptAnswers._holds(net, kept)):
                held = HeldTokens.by_place(net, maps[0])
            answer = KeptAnswers.answer(net, transition, maps, held)
            if answer.failure is not None:
                raise answer.failure
            if answer.binding is not None:
                assert answer.priority is not None
                due: Optional[int] = None
                if transition.timing is not None:
                    state = timed.get(transition.name)
                    if state is not None and state.failure is not None:
                        raise state.failure
                    if not TimedTransitions.is_due(state, reading):
                        continue  # waits out its delay, holding nothing back
                    assert state is not None
                    due = state.due
                found.append((transition, answer.binding, answer.launchable, answer.priority, due))
        level = Firable._level(net, (priority for _t, _b, _l, priority, _d in found))
        offer = Offer(level=level, priorities={transition.name: priority for transition, _b, _l, priority, _d in found})
        # Due order: of the timed transitions firable at the level, those that came due first.
        earliest = min((due for _t, _b, _l, priority, due in found if priority == level and due is not None), default=None)
        held_still = Firable.holder(net) is not None
        for transition, binding, launchable, priority, due in found:
            if priority != level:
                continue
            if due is not None and due != earliest:
                if launchable:
                    offer.due_later[transition.name] = binding
                continue
            if not launchable:
                offer.waiting.append((transition, binding))
            elif held_still:
                continue
            elif not BodyThreads.fits(capacity, transition):
                offer.waiting_for_thread.append(transition)
                offer.waiting_for_thread_bindings[transition.name] = binding
            else:
                offer.offered.append(transition)
                offer.bindings[transition.name] = binding
        return offer

    @staticmethod
    def outranked(net: Net, offer: Offer, transition: Transition) -> Optional[str]:
        """Why the enabled ``transition`` is not firable, in words naming what
        outranks it (``_outranker``), or ``None`` when it is firable or not enabled."""
        EncapsulatedNets.ensure_body_may_read(net, "reading what outranks a transition")
        found = Firable._outranker(net, offer.priorities, offer.level, offer.priorities.get(transition.name))
        if found is None:
            return None
        if found.firing is None:
            return f"transition {found.transition!r}, of priority {Firable.words(found.priority)}, is firable"
        return f"a firing of transition {found.transition!r}, of priority {Firable.words(found.priority)}, is in flight"

    @staticmethod
    def _hold(net: Net, offer: Offer) -> None:
        """Record which nets ``net``'s choice holds still (``Net._holding``): those the
        tokens of the oldest binding of each firable transition that waits carry, and
        those of every token a reset arc's filter over all would be handed
        (``_carried``), where one of those tokens' nets, at any depth, has a firing in
        flight; and, for a transition that held at the choice before and still waits
        for a token a launched firing reads or an abandoned function keeps (``_read``),
        or for a thread, those same nets. A wait that only the launch or the
        cancel of a firing reserved can end holds nothing. Called at each
        choice of ``net``, an unnamed ``fire``, a ``step`` or a step of a run, never at
        a firing by name; so a transition offered, chosen or not, no longer firable or
        waiting only for firings reserved holds nothing any more, and a hold lasts
        until then."""
        holding: dict[str, frozenset[int]] = {}
        for transition, binding in offer.waiting:
            carried, busy = Firable._carried(binding)
            if busy or (transition.name in net._holding and Firable._read(net, binding)):
                holding[transition.name] = frozenset(carried)
        for transition in offer.waiting_for_thread:
            if transition.name in net._holding:
                carried, _busy = Firable._carried(offer.waiting_for_thread_bindings[transition.name])
                holding[transition.name] = frozenset(carried)
        if holding != net._holding:
            net._holding = holding
            KeptAnswers.unsettle(net)

    @staticmethod
    def _carried(binding: "Stage1Binding") -> tuple[set[int], bool]:
        """The ``net_id`` of every net carried by the tokens of ``binding`` on its arcs
        on places of nets, and by every token a reset arc's filter over all would be
        handed (``HeldTokens.looked_at``), and whether one of those nets, at any depth,
        has a firing in flight."""
        carried: set[int] = set()
        busy = False
        for item in (*binding.incoming, *binding.reads):
            if not item.place.nested:
                continue
            for index in HeldTokens.looked_at(item, binding):
                token = item.place.tokens[index]
                carried.update(inner.net_id for inner in Containment.carried(token))
                busy = busy or Containment.firing_in_flight(token) is not None
        return carried, busy

    @staticmethod
    def _read(net: Net, binding: "Stage1Binding") -> bool:
        """Whether a launched firing reads, or an abandoned function keeps, a token an
        arc of ``binding`` that takes would take, or its filter over all would be
        handed (``HeldTokens.reader``, ``looked_at``): a wait that the launch or the
        cancel of a firing reserved cannot end alone."""
        for item in binding.incoming:
            if item.arc.does != "take":
                continue
            ids = item.place._token_ids
            wanted = [ids[index] for index in HeldTokens.looked_at(item, binding) if index < len(ids)]
            if HeldTokens.reader(net, item.arc.place, wanted, reserved=False) is not None:
                return True
        return False

    @staticmethod
    def holder(net: Net) -> Optional[str]:
        """Who holds ``net`` still now (``hold``), in words, or ``None``: a firable
        transition that waits, of a net it is inside, at any depth, whose binding, or
        a reset arc's filter over all, has a token carrying it or a net it is
        inside."""
        EncapsulatedNets.ensure_body_may_read(net, "reading who holds it")
        found = Firable.holding_it(net)
        if found is None:
            return None
        name, outer = found
        label = _Refusals.library_words(EncapsulatedNets.label(outer))[0]
        return f"transition {name!r} of {label} is firable and waits"

    @staticmethod
    def holding_it(net: Net) -> Optional[tuple[str, Net]]:
        """The transition that holds ``net`` still now (``hold``) and the net it is
        in, or ``None``: a firable transition that waits, of a net it is inside, at
        any depth, whose binding, or a reset arc's filter over all, has a token
        carrying it or a net it is inside. The hold is the nets' own state, whoever
        drives them."""
        EncapsulatedNets.ensure_body_may_read(net, "reading who holds it")
        inner, seen = net, set()
        while id(inner) not in seen:
            seen.add(id(inner))
            outer = Containment.around(inner)
            if outer is None:
                return None
            for name, nets in outer._holding.items():
                if inner.net_id in nets:
                    return name, outer
            inner = outer
        return None


@dataclass(frozen=True)
class _Answer:
    """What a net worked out for one of its transitions from the net as it stood
    (``KeptAnswers``): its oldest binding (``EnablingDegrees.oldest``), the one a launch
    would take or, where it waits for a free token, the one that makes it enabled;
    whether a firing can launch with it; the priority of that binding; its enabling
    degree once asked; the instant it holds until, if any, on the net's clock in whole
    milliseconds since the Unix epoch (``ClockStates.reading``); and, for a
    transition that reads external state, the choice or reading it was worked out in.
    ``failure`` is what its priority function raised: such an answer is never kept."""

    binding: Optional["Stage1Binding"]
    launchable: bool
    priority: Optional[float]
    degree: Optional[int] = None
    until: Optional[int] = None
    epoch: Optional[int] = None
    failure: Optional[BaseException] = None


@dataclass(frozen=True)
class _Index:
    """What a change in a net reaches, from its structure, fixed when it is built
    (``KeptAnswers.index``): by place (its ``id``, so a port two nets name is one), the
    transitions with an input arc of any kind on it, and, for a place with a capacity,
    those with an output arc into it (``PlaceLimits``); by parameter, the transitions
    whose guard, priority or a filter of an input arc names it; the transitions
    that read external state, with those of them rechecked after a time; and the
    transitions that declare a timing (``TimedTransitions``), with, by parameter,
    those whose timing asks for it."""

    by_place: dict[int, tuple[str, ...]]
    by_param: dict[str, tuple[str, ...]]
    external: frozenset[str]
    timed: frozenset[str]
    timings: frozenset[str] = frozenset()
    timing_by_param: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class _Tree:
    """What a net keeps of itself and every net inside it, at any depth, for the net
    around (``KeptAnswers.tree``): whether a firing is in flight there, whether an
    abandoned function has not been told returned, whether a transition there
    reads external state, whether a firing is reserved there, a firing between tries
    among them, whether a transition there declares a timing, and whether a firing
    there is between tries (``Retries``). A net with only reservations is at rest.
    Worked out again after any change there."""

    in_flight: bool
    abandoned: bool
    external: bool
    reserved: bool = False
    timed: bool = False
    between: bool = False


class KeptAnswerError(PetritypeError, AssertionError):
    """What a net kept differs from what it works out afresh, found by the check a
    test asks for (``NetOperations.check_kept_answers``): a guard, a filter, a key or a
    priority function depends on something the net does not hold, and its transition
    does not carry ``reads_external_state``, or the library missed a change."""


class KeptAnswers:
    """What a net keeps between calls: per transition, what it last
    worked out (``_Answer``), worked out again only where a change can reach, and per
    net, what the net around needs of it (``_Tree``, ``quiet``). In memory only,
    never saved, copied or pickled: a net just built, restored or copied starts with
    nothing kept. What is worked out while the net changes is not kept (the count
    ``Net._gen``): a net may be read and changed from two threads at once, by a
    program on each, by a body on a thread reading a net of another tree, or by a
    thread a body starts itself, which is not judged (``NotCarriedError``).

    **What a change reaches.** A token arriving in a place, leaving it, replaced there,
    taken or read by a firing, or free again marks the transitions with an input arc
    on that place, in both nets for a port (``place``), and, where the place has a
    capacity, those with an output arc into it, which room reserved or given back
    marks too (``PlaceLimits``); a parameter set, those whose
    guard, priority or filter names it (``param``); a switch, a launch, a landing or a
    failure, that transition (``transition``); a load, everything (``everything``). Any
    change in a net marks, in each net around it, the transitions on the place of the
    token that carries it, at any depth, since a guard, a filter or a key may read
    into it (``changed``), and the keys kept for that token are stale (``_KeptKeys``).
    A marked answer is worked out again when it is next needed.

    **The designer's rule.** A guard, a filter and a priority depend only on the
    tokens they are handed and the parameters they name, unless the transition
    carries ``reads_external_state``; a key function depends only on its token. A
    transition so marked is asked again at every choice and every reading, its answer
    kept within one alone. A function that raises leaves its transition marked, so it
    is asked again, and raises again, at the next need. The hold, the capacity in
    threads, the refusal while an abandoned function runs and the selector are read
    at each choice, never kept. ``NetOperations.check_kept_answers`` makes a net
    check what it keeps against a fresh working out at every use, for tests."""

    # --- what a change reaches, from the structure ---

    @staticmethod
    def index(net: Net) -> _Index:
        """The net's ``_Index``, worked out once: the structure is fixed when built."""
        index = net._index
        if index is None:
            place_nodes = NetOperations.maps(net)[0]
            by_place: dict[int, dict[str, None]] = {}
            by_param: dict[str, dict[str, None]] = {}
            for transition in net.transitions:
                named: set[str] = set()
                for arc in transition.inputs:
                    node = place_nodes.get(arc.place)
                    if node is not None:
                        by_place.setdefault(id(node), {})[transition.name] = None
                    named.update(KeptAnswers._filter_params(arc.filter))
                for output in transition.outputs:
                    # The room in a place with a capacity bears on the transitions feeding it.
                    node = place_nodes.get(output.place)
                    if isinstance(node, Place) and node.capacity is not None:
                        by_place.setdefault(id(node), {})[transition.name] = None
                if transition.guard is not None:
                    for part in GuardParts.of(transition.guard):
                        named.update(part.asks)
                if isinstance(transition.priority, Priority):
                    named.update(transition.priority.asks)
                for name in named & set(net.params):
                    by_param.setdefault(name, {})[transition.name] = None
            external = frozenset(t.name for t in net.transitions if t.reads_external_state is not None)
            timing_by_param: dict[str, dict[str, None]] = {}
            for transition in net.transitions:
                if transition.timing is not None:
                    for name in transition.timing.asks:
                        timing_by_param.setdefault(name, {})[transition.name] = None
            index = _Index(
                by_place={key: tuple(names) for key, names in by_place.items()},
                by_param={key: tuple(names) for key, names in by_param.items()},
                external=external,
                timed=frozenset(
                    t.name for t in net.transitions
                    if t.reads_external_state is not None and t.reads_external_state.recheck_every is not None
                ),
                timings=frozenset(t.name for t in net.transitions if t.timing is not None),
                timing_by_param={key: tuple(names) for key, names in timing_by_param.items()},
            )
            net._index = index
        return index

    @staticmethod
    def _filter_params(filter: Optional[Filter]) -> set[str]:
        """The parameters a filter names, at any depth."""
        if filter is None:
            return set()
        named = {filter.parameter} if filter.parameter is not None else set()
        for part in filter.filters or ():
            named |= KeptAnswers._filter_params(part)
        return named

    # --- marking ---

    @staticmethod
    def _mark_on(net: Net, place: Place) -> None:
        """Mark the transitions of ``net`` with an input arc on ``place``."""
        index = net._index if net._index is not None else KeptAnswers.index(net)
        kept = net._kept
        names = index.by_place.get(id(place), ())
        for name in names:
            kept.pop(name, None)
        if index.timings:
            TimedTransitions.reached(net, names)

    @staticmethod
    def place(place: Place) -> None:
        """A token arrived in ``place``, left it or changed there, or was taken, read or
        freed there: mark the transitions on it, in the net it belongs to and, for a
        port, in the net around that net's subnet place, and tell the nets around
        (``changed``). A place that belongs to no net marks nothing."""
        owner = None if place._net is None else _NETS_BY_ID.get(place._net)
        if owner is None:
            return
        KeptAnswers._mark_on(owner, place)
        if place.port and owner._inside is not None:
            outer = _NETS_BY_ID.get(owner._inside[0])
            if outer is not None and outer is not owner:
                holder = outer.place_named(owner._inside[1])
                if isinstance(holder, SubnetPlace) and holder.subnet is owner:
                    KeptAnswers._mark_on(outer, place)
        KeptAnswers.changed(owner)

    @staticmethod
    def places_of(net: Net, keys: Iterable[PlaceKey]) -> None:
        """``place`` for each place ``net`` names in ``keys``, once each."""
        seen: set[int] = set()
        for key in keys:
            node = net.place_named(key)
            if isinstance(node, Place) and id(node) not in seen:
                seen.add(id(node))
                KeptAnswers.place(node)

    @staticmethod
    def held_by(net: Net, firing_ids: "FiringTokenIds") -> None:
        """The tokens a firing of ``net`` reads, or holds while its function runs on
        abandoned, were taken up or let go of: mark the transitions on their places."""
        keys = [key for key, _token_id in firing_ids.read]
        keys += [key for key, _ids in firing_ids.consumed.values()]
        KeptAnswers.places_of(net, keys)

    @staticmethod
    def transition(net: Net, name: str) -> None:
        """Mark one transition of ``net``: a switch, or a firing of it launched or ended."""
        net._kept.pop(name, None)
        TimedTransitions.reached(net, (name,))
        KeptAnswers.changed(net)

    @staticmethod
    def param(net: Net, name: str) -> None:
        """A parameter of ``net`` was set: mark the transitions that name it, and
        those whose timing asks for it (``TimedTransitions.reasked``)."""
        kept = net._kept
        index = KeptAnswers.index(net)
        names = index.by_param.get(name, ())
        for transition in names:
            kept.pop(transition, None)
        if index.timings:
            TimedTransitions.reached(net, names)
            TimedTransitions.reasked(net, index.timing_by_param.get(name, ()))
        KeptAnswers.changed(net)

    @staticmethod
    def everything(net: Net) -> None:
        """Mark every transition of ``net``: a load or a restore."""
        net._kept = {}
        TimedTransitions.reached(net, KeptAnswers.index(net).timings)
        KeptAnswers.changed(net)

    @staticmethod
    def changed(net: Net) -> None:
        """Something in ``net`` changed: what it keeps of the nets inside it is worked
        out again, and so is, in each net around it at any depth, what it keeps of
        them, and the answers of the transitions on the place of the token that
        carries it, since a guard, a filter or a key may read into the net it carries.
        Each net's count of changes (``_gen``) moves, which marks stale the keys kept
        for a token that carries it (``_KeptKeys``). Follows the nets' notes outward
        (``Containment.noted_around``): a stale note marks too much, never too little."""
        net._gen += 1
        net._tree = None
        net._quiet = None
        inner = net
        seen = {id(net)}
        inside = net._inside
        while inside is not None:
            outer = _NETS_BY_ID.get(inside[0])
            if outer is None or id(outer) in seen:
                return
            seen.add(id(outer))
            place = outer.place_named(inside[1])
            if isinstance(place, Place):
                KeptAnswers._mark_on(outer, place)
            outer._gen += 1
            outer._tree = None
            outer._quiet = None
            inner = outer
            inside = inner._inside

    @staticmethod
    def unsettle(net: Net) -> None:
        """What a deep step of ``net`` enters changed, its answers not: it, and each net
        around it, is no longer kept quiet (``quiet``)."""
        net._quiet = None
        for outer in Containment.noted_around(net):
            outer._quiet = None

    @staticmethod
    def forget(net: Net) -> None:
        """A copy, an unpickled net or a fresh build keeps nothing of the original's.
        Its count of changes goes on from the original's, so that the keys kept for a
        token that carries it stay current in the copy (``_KeptKeys``)."""
        net._kept = {}
        net._index = None
        net._tree = None
        net._quiet = None
        net._epoch = 0
        net._check = False

    # --- reading what is kept ---

    @staticmethod
    def begin(net: Net) -> None:
        """A choice or a reading of ``net`` begins: a transition that reads external
        state is asked again from here on."""
        net._epoch += 1

    @staticmethod
    def answer(
        net: Net,
        transition: Transition,
        maps: Optional[tuple[dict, dict, dict]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
    ) -> _Answer:
        """What ``transition`` of ``net`` stands at now: the kept answer, or one worked
        out afresh where it is marked, and kept unless its priority function failed or
        the net changed meanwhile. A guard or a filter that raises raises here."""
        kept = net._kept.get(transition.name)
        if kept is not None and KeptAnswers._holds(net, kept):
            if net._check and kept.epoch is None:
                KeptAnswers._compare(net, transition, kept, maps)
            return kept
        before = net._gen
        found = KeptAnswers._work_out(net, transition, maps, held)
        if found.failure is None and net._gen == before:
            net._kept[transition.name] = found
        return found

    @staticmethod
    def _holds(net: Net, kept: _Answer) -> bool:
        """Whether a kept answer still holds: one of a transition that reads external
        state within the choice or reading it was worked out in, any other until its
        time, if it has one."""
        if kept.epoch is not None:
            return kept.epoch == net._epoch
        return kept.until is None or ClockStates.reading(net._clock) < kept.until

    @staticmethod
    def _work_out(
        net: Net,
        transition: Transition,
        maps: Optional[tuple[dict, dict, dict]],
        held: Optional[Mapping[int, AbstractSet[int]]],
    ) -> _Answer:
        """The answer of ``transition`` worked out afresh from the net as it stands. One
        of a transition that reads external state with ``recheck_every`` holds until
        the clock's reading as it is asked for, taken before its guard, filter or
        priority runs, plus the interval; never due where that falls after the last
        instant a net's clock keeps."""
        maps = maps if maps is not None else NetOperations.maps(net)
        if held is None:
            held = HeldTokens.by_place(net, maps[0])
        external = transition.reads_external_state
        seconds = None if external is None else external.seconds
        asked_at = None if seconds is None else ClockStates.reading(net._clock)
        binding, launchable = EnablingDegrees._oldest(net, transition, maps, held)
        priority: Optional[float] = None
        failure: Optional[BaseException] = None
        if binding is not None:
            try:
                priority = Firable.priority(net, transition, binding)
            except Exception as error:
                failure = error
        if external is None:
            return _Answer(binding, launchable, priority, failure=failure)
        until = None
        if seconds is not None and asked_at is not None:
            until = asked_at + ClockStates.ceil_ms(seconds)
            if until > _LAST_MS:
                until = None
        return _Answer(binding, launchable, priority, until=until, epoch=net._epoch, failure=failure)

    @staticmethod
    def all(net: Net, maps: Optional[tuple[dict, dict, dict]] = None) -> dict[str, _Answer]:
        """The answer of every transition of ``net``, by name in declaration order
        (``answer``); the tokens in use are worked out once, if any is needed."""
        maps = maps if maps is not None else NetOperations.maps(net)
        held: Optional[Mapping[int, AbstractSet[int]]] = None
        found: dict[str, _Answer] = {}
        for transition in net.transitions:
            kept = net._kept.get(transition.name)
            if held is None and (kept is None or not KeptAnswers._holds(net, kept)):
                held = HeldTokens.by_place(net, maps[0])
            found[transition.name] = KeptAnswers.answer(net, transition, maps, held)
        return found

    @staticmethod
    def degree(
        net: Net,
        transition: Transition,
        maps: Optional[tuple[dict, dict, dict]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
    ) -> tuple[Enabling, _Answer]:
        """Where ``transition`` stands now, its enabling degree worked out when first
        asked and then kept with its answer (``EnablingDegrees``)."""
        answer = KeptAnswers.answer(net, transition, maps, held)
        if answer.binding is None:
            return _NOT_ENABLED, answer
        if not answer.launchable:
            return _WAITING, answer
        if answer.degree is not None:
            if net._check:
                fresh = KeptAnswers._degree_of(net, transition, answer.binding, maps)
                if fresh != answer.degree:
                    KeptAnswers._differs(net, transition, f"its enabling degree, kept {answer.degree}, is {fresh}")
            return Enabling(enabled=True, enabling_degree=answer.degree), answer
        before = net._gen
        degree = KeptAnswers._degree_of(net, transition, answer.binding, maps, held)
        if net._gen == before and net._kept.get(transition.name) is answer:
            net._kept[transition.name] = dataclasses.replace(answer, degree=degree)
        return Enabling(enabled=True, enabling_degree=degree), answer

    @staticmethod
    def _degree_of(
        net: Net,
        transition: Transition,
        first: "Stage1Binding",
        maps: Optional[tuple[dict, dict, dict]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
    ) -> int:
        """The enabling degree of ``transition``, which can launch with ``first``: the
        search repeated, each firing found setting aside what it would take and
        holding what it would read, up to the room auto-concurrency leaves. Of a
        batch transition it counts batch firings, each doing its transition at
        least its least times (``Batches``)."""
        place_nodes, incoming, read = maps if maps is not None else NetOperations.maps(net)
        if held is None:
            held = HeldTokens.by_place(net, place_nodes)
        room = EnablingDegrees.room(net, transition)
        degree = 1
        binding: Optional[Stage1Binding] = first
        reading = {node: set(ids) for node, ids in held.items()}
        aside: dict[int, set[int]] = {}
        limits = PlaceLimits._plan(net, transition)
        reserved: Optional[dict[int, int]] = None if limits is None else {}
        while degree < room and binding is not None:
            EnablingDegrees._set_aside(binding, reading, aside)
            if limits is not None and reserved is not None:
                PlaceLimits._set_aside(
                    limits, {item.arc.name: len(item.indices) for item in binding.incoming}, reserved, binding.times,
                )
            binding = NetOperations.bind_stage_1(
                transition=transition,
                transition_names_to_incoming_arcs=incoming,
                place_names_to_nodes=place_nodes,
                transition_names_to_read_arcs=read,
                net_params=net.params,
                held=reading,
                aside=aside,
                net=net,
                reserved=reserved,
            )
            if binding is not None and transition.batch:
                binding = Batches._extend(net, transition, (place_nodes, incoming, read), binding, reading, aside, reserved)[0]
                if binding.times < Batches.least(transition):
                    binding = None
            if binding is not None:
                degree += 1
        return degree

    # --- the check, for tests ---

    @staticmethod
    def check(net: Net, on: bool) -> None:
        """Have ``net`` and every net inside it, those that come inside later
        included, check what they keep at every use, or stop."""
        for each in KeptAnswers._every(net):
            each._check = on

    @staticmethod
    def _every(net: Net) -> list[Net]:
        """``net`` and every net inside it, at any depth, passive places included."""
        found = [net]
        seen = {id(net)}
        at = 0
        while at < len(found):
            for _step, inner in NestedNets.walk(found[at]):
                if id(inner) not in seen:
                    seen.add(id(inner))
                    found.append(inner)
            at += 1
        return found

    @staticmethod
    def _compare(net: Net, transition: Transition, kept: _Answer, maps: Optional[tuple[dict, dict, dict]]) -> None:
        """Raise ``KeptAnswerError`` unless the kept answer is what the net works out
        afresh: the binding, by place and token, whether it can launch, its priority."""
        fresh = KeptAnswers._work_out(net, transition, maps, None)
        if fresh.failure is not None:
            KeptAnswers._differs(net, transition, f"its priority function now raises {fresh.failure!r}")
        if (fresh.binding is None) != (kept.binding is None):
            KeptAnswers._differs(
                net, transition, "it was kept enabled and is not" if fresh.binding is None else
                "it was kept not enabled and is enabled",
            )
        if fresh.launchable != kept.launchable:
            KeptAnswers._differs(net, transition, f"it was kept {'able' if kept.launchable else 'unable'} to launch")
        if KeptAnswers._tokens(fresh.binding) != KeptAnswers._tokens(kept.binding):
            KeptAnswers._differs(
                net, transition,
                f"its binding was kept as {KeptAnswers._tokens(kept.binding)} and is "
                f"{KeptAnswers._tokens(fresh.binding)}",
            )
        if fresh.priority != kept.priority:
            KeptAnswers._differs(net, transition, f"its priority was kept as {kept.priority} and is {fresh.priority}")

    @staticmethod
    def _tokens(binding: Optional["Stage1Binding"]) -> Optional[tuple]:
        """A binding as the check compares it: each arc's name and the ids of the
        tokens it chose, or their indices where the place keeps no ids."""
        if binding is None:
            return None
        parts: list[tuple] = []
        for item in (*binding.incoming, *binding.reads):
            if isinstance(item.indices, _EveryIndex):  # every token, its count known without listing them
                parts.append((item.arc.name, "every", len(item.indices)))
                continue
            ids = item.place._token_ids
            parts.append((item.arc.name, tuple(ids[i] if i < len(ids) else ("at", i) for i in item.indices)))
        return tuple(parts)

    @staticmethod
    def _differs(net: Net, transition: Transition, what: str) -> NoReturn:
        raise KeptAnswerError(
            f"net {EncapsulatedNets.label(net)!r} kept an answer for transition {transition.name!r} that a fresh "
            f"working out does not give: {what}. A guard, a filter, a key or a priority function depends on "
            f"something the net does not hold; mark its transition reads_external_state, or make that state a "
            f"parameter or a token"
        )

    # --- what the net around keeps of a net inside ---

    @staticmethod
    def tree(net: Net) -> _Tree:
        """``net``'s ``_Tree``, worked out again after a change there from the nets one
        level inside, whose own are kept."""
        found = net._tree
        if found is not None and not net._check:
            return found
        before = net._gen
        flights = list(net._live.values())
        in_flight = bool(net.in_flight) or any(not flight.reserved for flight in flights)
        reserved = any(flight.reserved for flight in flights)
        between = any(flight.firing_ids.next_try_ms is not None for flight in flights)
        abandoned = bool(net._abandoned) or bool(net._elsewhere)
        index = KeptAnswers.index(net)
        external = bool(index.external)
        timed = bool(index.timings)
        for _step, inner in NestedNets.walk(net):
            below = KeptAnswers.tree(inner)
            in_flight = in_flight or below.in_flight
            abandoned = abandoned or below.abandoned
            external = external or below.external
            reserved = reserved or below.reserved
            timed = timed or below.timed
            between = between or below.between
        fresh = _Tree(in_flight, abandoned, external, reserved, timed, between)
        if found is not None and found != fresh:
            raise KeptAnswerError(
                f"net {EncapsulatedNets.label(net)!r} kept {found} of itself and the nets inside it, and is {fresh}"
            )
        if net._gen == before:  # nothing changed meanwhile, from another thread say
            net._tree = fresh
        return fresh

    # --- nets inside that need no look ---

    @staticmethod
    def quiet(net: Net) -> bool:
        """Whether a deep step of ``net`` launches nothing, as its last choice found,
        nothing having changed in it or a net inside it since (``settle``): the net
        around passes over it at a choice and a reading, entering nothing. With the
        check on, it is worked out afresh."""
        quiet = net._quiet is True
        if quiet and net._check:
            KeptAnswers._ensure_quiet(net)
        return quiet

    @staticmethod
    def settle(net: Net, since: int) -> None:
        """A choice of ``net``, begun when its count of changes was ``since``, launched
        nothing: keep it quiet if nothing changed meanwhile, nothing there is enabled,
        nothing is in flight, no abandoned function runs, no transition reads external
        state, it holds no net still, and every net its deep step enters is quiet;
        what its answers say is what the choice used."""
        quiet = KeptAnswers._is_quiet(net)
        if net._gen == since:
            net._quiet = quiet

    @staticmethod
    def _is_quiet(net: Net) -> bool:
        tree = KeptAnswers.tree(net)
        if tree.in_flight or tree.abandoned or tree.external or net._holding:
            return False
        for transition in net.transitions:
            kept = net._kept.get(transition.name)
            if kept is None or kept.binding is not None:
                return False
        return all(member.net._quiet is True for member in NestedNets.members(net))

    @staticmethod
    def _ensure_quiet(net: Net) -> None:
        """Raise ``KeptAnswerError`` unless ``net``, kept quiet, is so afresh."""
        tree = KeptAnswers.tree(net)
        if tree.in_flight or tree.abandoned or tree.external or net._holding:
            raise KeptAnswerError(f"net {EncapsulatedNets.label(net)!r} was kept quiet, and {tree} holds it")
        for transition in net.transitions:
            if KeptAnswers._work_out(net, transition, None, None).binding is not None:
                KeptAnswers._differs(net, transition, "the net was kept quiet, and the transition is enabled")
        for member in NestedNets.members(net):
            if member.net._quiet is not True:
                raise KeptAnswerError(
                    f"net {EncapsulatedNets.label(net)!r} was kept quiet, and the net it enters at {member.step} is not"
                )
            KeptAnswers._ensure_quiet(member.net)

    # --- the tree, read where the nets in it say to look ---

    @staticmethod
    def with_flights(net: Net, abandoned: bool = False) -> list[Net]:
        """``net`` and every net inside it, at any depth, in which or below which a
        firing is in flight or reserved, or, with ``abandoned``, a function abandoned
        there has not been told returned, in the order the tree is walked
        (``depth_first``). A net with none of these, there or below, is not looked
        into (``tree``)."""
        def enters(inner: Net) -> bool:
            tree = KeptAnswers.tree(inner)
            return tree.in_flight or tree.reserved or (abandoned and tree.abandoned)

        return KeptAnswers.depth_first(net, lambda current: (inner for _step, inner in NestedNets.walk(current)), enters)

    @staticmethod
    def depth_first(
        net: Net, inside: Callable[[Net], Iterable[Net]], enters: Callable[[Net], bool],
    ) -> list[Net]:
        """``net`` and the nets inside it ``enters`` lets in, at any depth, in the
        order the tree is walked: depth first, a net before the nets inside it, the
        nets one level inside in the order ``inside`` gives them, each with
        everything inside it before the next. A net ``enters`` refuses is not looked
        into; a net met twice is taken once."""
        found: list[Net] = []
        stack = [net]
        seen = {id(net)}
        while stack:
            current = stack.pop()
            found.append(current)
            below = [inner for inner in inside(current) if id(inner) not in seen and enters(inner)]
            seen.update(id(inner) for inner in below)
            stack.extend(reversed(below))
        return found

    @staticmethod
    def depth_first_afresh(net: Net, enters: Callable[[Net], bool]) -> Iterator[Net]:
        """``net`` and the nets inside it ``enters`` lets in, at any depth, in the order
        ``depth_first`` gives with ``NestedNets.walk``, each yielded before the nets
        inside it are looked for: what the caller did to a net is seen when its nets are
        walked, so a token a firing there held, put back as the caller cancels that
        firing, is looked into. A net met twice is taken once."""
        stack = [net]
        seen = {id(net)}
        while stack:
            current = stack.pop()
            yield current
            below = [inner for _step, inner in NestedNets.walk(current) if id(inner) not in seen and enters(inner)]
            seen.update(id(inner) for inner in below)
            stack.extend(reversed(below))

    @staticmethod
    def earliest(net: Net, after: Optional[int] = None) -> Optional[int]:
        """The earliest instant, on the clock of ``net``'s tree in whole milliseconds
        since the Unix epoch, until which an answer kept in ``net`` or a net its deep
        step enters now holds (``rechecks``), later than ``after`` when given; ``None``
        when there is none."""
        found: Optional[int] = None
        for until, _net, _name in KeptAnswers.rechecks(net):
            if (after is None or until > after) and (found is None or until < found):
                found = until
        return found

    @staticmethod
    def rechecks(net: Net) -> list[tuple[int, Net, str]]:
        """Every answer kept for a time in ``net`` or a net its deep step enters now
        (``NestedNets.members``), a transition that reads external state rechecked
        after a time: the instant it holds until, on the clock of ``net``'s tree in
        whole milliseconds since the Unix epoch, its net and its transition, in the
        order the tree is walked (``depth_first``), each net's in declaration order.
        A net its step passes over, held by a firing or in a passive
        place, is left out: no choice of ``net`` asks it again, so its time wakes no
        one, and a wait at a body's return does not end over and over for it."""
        found: list[tuple[int, Net, str]] = []
        entered = KeptAnswers.depth_first(
            net,
            lambda current: (member.net for member in NestedNets.members(current)) if NestedNets.any_nested(current) else (),
            lambda inner: KeptAnswers.tree(inner).external,
        )
        for current in entered:
            timed = KeptAnswers.index(current).timed
            for name in (transition.name for transition in current.transitions if transition.name in timed):
                kept = current._kept.get(name)
                if kept is not None and kept.until is not None:
                    found.append((kept.until, current, name))
        return found

    @staticmethod
    def due(net: Net) -> Optional["_Next"]:
        """The next time anything is due in ``net``'s tree, for ``NetOperations.advance``
        and its refusal and ``NetOperations.next_due`` (``_Next``): the earliest due
        instant of a timed transition noted enabled (``TimedTransitions``), which has
        not been chosen for it, the earliest instant until which an answer is kept for
        a time, and the earliest net-time deadline of a firing in flight
        (``NetTimeDeadlines``), which has not ended, in ``net`` or any net inside it, at
        any depth, and the next try of a firing between tries, unless its transition is
        switched off, and its deadline (``Retries``), on the clock of the tree in whole
        milliseconds since the Unix epoch; ``None`` when there is none. Every net inside is looked in, whether or not a
        step of the net around enters it: one in a passive place, one a firing holds
        still, and one a token taken by a firing reserved or in flight carries. Among
        equal instants, the first in the order the tree is walked (``depth_first`` over
        ``_inside``); within a net, the due instants of timed transitions in the order
        declared, then the rechecks in the order declared, then the deadlines by
        firing id."""
        found: Optional[_Next] = None

        def enters(inner: Net) -> bool:
            tree = KeptAnswers.tree(inner)
            return tree.external or tree.timed or tree.in_flight or tree.between

        for current in KeptAnswers.depth_first(net, KeptAnswers._inside, enters):
            index = KeptAnswers.index(current)
            timed, timings = index.timed, index.timings
            if timings:
                TimedTransitions.settled(current)
            for transition in current.transitions:
                state = current._timed.get(transition.name) if transition.name in timings else None
                if state is not None and state.due is not None and (found is None or state.due < found.at):
                    found = _Next(state.due, current, transition.name, "due")
            for transition in current.transitions:
                kept = current._kept.get(transition.name) if transition.name in timed else None
                if kept is not None and kept.until is not None and (found is None or kept.until < found.at):
                    found = _Next(kept.until, current, transition.name, "recheck")
            for firing, flight in sorted(current._live.items(), key=lambda item: item[0]):
                firing_ids = flight.firing_ids
                between = firing_ids.next_try_ms is not None
                at = firing_ids.deadline_ms
                if at is not None and (between or not flight.reserved) and (found is None or at < found.at):
                    found = _Next(at, current, flight.transition.name, "deadline", firing)
                at = Retries.due_at(current, flight)
                if at is not None and (found is None or at < found.at):
                    found = _Next(at, current, flight.transition.name, "try", firing)
        return found

    @staticmethod
    def _inside(net: Net) -> Iterator[Net]:
        """Every net one level inside ``net``, in walk order (``NestedNets.walk``),
        passive places and nets held still included, and in each place that holds
        nets, after the tokens at rest there, the tokens a firing reserved or in
        flight took from it, firings in the order they were reserved or launched: a
        firing of ``net``, and, for a subnet, a firing of the net around it through
        one of its ports."""
        taken: dict[str, list[Any]] = {}

        def gather(flights: Iterable[Any], place_of: Callable[[PlaceKey], Optional[str]]) -> None:
            for flight in flights:
                firing_ids = flight.firing_ids
                for arc, (key, _ids) in list(firing_ids.consumed.items()):
                    place = place_of(key)
                    if place is not None:
                        taken.setdefault(place, []).extend(firing_ids.taken.get(arc, ()))

        gather(list(net._live.values()), lambda key: key if isinstance(key, str) else None)
        around = Containment.around(net)
        if around is not None and net._inside is not None:
            window = net._inside[1]
            if isinstance(around.place_named(window), SubnetPlace):
                gather(
                    list(around._live.values()),
                    lambda key: key.port if isinstance(key, Port) and key.place == window else None,
                )
        for place in net.places:
            if isinstance(place, SubnetPlace):
                yield place.subnet
                continue
            if not place.nested:
                continue
            for token in [*list(place.tokens), *taken.get(place.name, ())]:
                yield from Containment.carried(token)


class _Next(NamedTuple):
    """The next thing due in a tree of nets (``KeptAnswers.due``): its instant, whole
    milliseconds since the Unix epoch on the tree's clock, the net and the transition
    it is due in, and what is due: ``"due"``, a timed transition's firing; ``"recheck"``,
    a transition that reads external state asked again; ``"deadline"``, the net-time
    deadline of its firing ``firing`` in flight or between tries (``NetTimeDeadlines``);
    ``"try"``, the next try of its firing ``firing`` between tries (``Retries``)."""

    at: int
    net: "Net"
    transition: str
    kind: Literal["due", "recheck", "deadline", "try"]
    firing: Optional[int] = None


@dataclass(frozen=True)
class _Due:
    """What a net notes of one of its timed transitions while it is enabled
    (``TimedTransitions``): its ``start``, on the net's clock in whole milliseconds
    since the Unix epoch, and ``due``, the instant its timing answered for that start,
    or, where the timing failed, ``None`` and what it raised (``failure``)."""

    start: int
    due: Optional[int]
    failure: Optional[BaseException] = None


class TimedTransitions:
    """Functions of the transitions that declare a timing (``Transition.timing``).

    **Enabled since, and due.** The engine notes whether each timed transition is
    enabled (``EnablingDegrees``) after every event of its net, and when the net is
    made, loaded or given a clock. An event is one change the library makes whole: a
    firing chosen (launched or reserved), a reservation launched, a firing landed or
    failed with its tokens put back, the firings one call cancels, the tokens one call
    puts, takes, removes or replaces, a parameter set, a switch, a load, a net made,
    given a clock or entering a tree (``event``). A transition's **start** is set to
    the clock's reading when it is noted enabled and has none, set again each time it
    is chosen to fire if it is still enabled after that, and cleared when it is noted
    not enabled; one that stops being enabled and is enabled again within one event
    keeps its start, and a reading in the middle of one tells what was last noted. Its
    **due** instant is its timing's answer for its start (``Timings``), worked out
    when the start is set and again from the same start when a parameter the timing
    asks for is set. A net that enters a tree whose clock is another, a net given a
    new clock, a copy and a restored net start every start over at the reading then.

    **What it costs.** A change marks the transitions it reaches (``KeptAnswers``);
    of those, the timed ones are noted again once the event is whole, and only they:
    a net with no timed transition notes nothing, and one with some works out again
    only its timed transitions a change could have reached, keeping each answer for
    the next reading. A timed transition that reads external state is noted again at
    every choice and reading as well, since it is asked again then.

    **Firable.** A timed transition is firable when it is enabled, the clock reads
    its due instant or later, and no transition of higher priority in its net is
    firable or in flight. One enabled and not yet due holds no lower priority back. A
    timing that fails is treated as a failing priority function is (``Firable``):
    its transition is not firable, its standing says ``timing_failed``, and a choice
    raises what it raised. Among timed transitions firable together at one priority,
    only those with the earliest due instant are offered beside the untimed ones."""

    # --- events ---

    @staticmethod
    @contextmanager
    def event() -> Iterator[None]:
        """Around one event that may change a net in several steps: the timed
        transitions its steps reach are noted once it is whole, every step done.
        Within another event it is that event's."""
        if _EVENT.get() is not None:
            yield
            return
        nets: list[Net] = []
        token = _EVENT.set(nets)
        try:
            yield
        finally:
            _EVENT.reset(token)
            for net in nets:
                TimedTransitions.note(net)

    @staticmethod
    def reached(net: Net, names: Iterable[str]) -> None:
        """A change reached the transitions ``names`` of ``net``: its timed ones are
        noted again once the event is whole."""
        index = net._index if net._index is not None else KeptAnswers.index(net)
        timings = index.timings
        if not timings:
            return
        hit = [name for name in names if name in timings]
        if hit:
            net._timed_marked.update(hit)
            TimedTransitions._pending(net)

    @staticmethod
    def reasked(net: Net, names: Iterable[str]) -> None:
        """A parameter the timings of the transitions ``names`` ask for was set: their
        due instants are worked out again from their starts."""
        names = tuple(names)
        if names:
            net._timed_reasked.update(names)
            TimedTransitions._pending(net)

    @staticmethod
    def chosen(net: Net, transition: Transition) -> None:
        """``transition`` was chosen to fire, launched as chosen or reserved: its start
        is set again once the event is whole, if it is still enabled then."""
        if transition.timing is not None:
            net._timed_chosen.add(transition.name)
            TimedTransitions._pending(net)

    @staticmethod
    def start_over(net: Net) -> None:
        """``net`` was made, copied or given a new clock: every start is set over, at
        the reading once the event is whole."""
        if not any(transition.timing is not None for transition in net.transitions):
            return
        net._timed = {}
        net._timed_marked.update(KeptAnswers.index(net).timings)
        TimedTransitions._pending(net)

    @staticmethod
    def _pending(net: Net) -> None:
        nets = _EVENT.get()
        if nets is None:
            TimedTransitions.note(net)
        elif all(each is not net for each in nets):
            nets.append(net)

    @staticmethod
    def note(net: Net) -> None:
        """Note whether each timed transition of ``net`` an event reached is enabled,
        and set, keep or clear its start and due instant (the class docstring). A
        guard or a filter that raises shows its transition not enabled; a timing that
        raises is kept as its failure."""
        marked, chosen, reasked = net._timed_marked, net._timed_chosen, net._timed_reasked
        if not (marked or chosen or reasked):
            return
        net._timed_marked, net._timed_chosen, net._timed_reasked = set(), set(), set()
        touched = marked | chosen | reasked
        maps = NetOperations.maps(net)
        timed = dict(net._timed)
        reading: Optional[int] = None
        for transition in net.transitions:
            name = transition.name
            if name not in touched or transition.timing is None:
                continue
            try:
                enabled = KeptAnswers.answer(net, transition, maps).binding is not None
            except Exception:
                enabled = False
            kept = timed.get(name)
            if not enabled:
                timed.pop(name, None)
            elif kept is None or name in chosen:
                if reading is None:
                    reading = ClockStates.reading(net._clock)
                timed[name] = TimedTransitions._work_due(net, transition, reading)
            elif name in reasked:
                timed[name] = TimedTransitions._work_due(net, transition, kept.start)
        net._timed = timed

    @staticmethod
    def _work_due(net: Net, transition: Transition, start: int) -> _Due:
        """The due instant of ``transition`` for ``start``, its timing asked as a
        question (``Questions``) with the parameters it names as they stand."""
        timing = transition.timing
        assert timing is not None
        try:
            due = TimedTransitions.answer(net, transition.name, timing, start, "timing")
        except Exception as error:
            return _Due(start, None, error)
        return _Due(start, due)

    @staticmethod
    def answer(net: Net, owner: str, timing: Timing, start: int, kind: Literal["timing", "deadline"]) -> int:
        """What ``timing``, the timing or, by ``kind``, the net-time deadline of
        transition ``owner``, answers for ``start``, whole milliseconds since the Unix
        epoch on the net's clock: a standard one worked out, a designer's asked as a
        question (``Questions``), with the parameters it names as they stand. Raises
        what the function raised, or ``ValueError`` and ``TypeError`` for an answer or
        a parameter that is no such instant or argument."""
        what = "timing" if kind == "timing" else "net-time deadline"
        if timing.call is None:
            return Timings.standard_due(timing, start, net.params, owner, what)
        handed = {name: net.params[name] for name in timing.asks}
        answer = Questions.ask(kind, owner, timing.call, ClockStates.instant(start), **handed)
        return Timings.answered_due(answer, start, owner, timing.function, what)

    # --- reading ---

    @staticmethod
    def settled(net: Net) -> None:
        """Before a choice or a reading of ``net``: a timed transition that reads
        external state is noted again. In the middle of a change (``event``) nothing
        is noted: what the change reached is noted once it is whole, so a reading
        then, an observer's as it is told, tells what was last noted. With the check
        on (``NetOperations.check_kept_answers``), what is noted is checked against a
        fresh working out."""
        index = net._index if net._index is not None else KeptAnswers.index(net)
        if not index.timings or _EVENT.get() is not None:
            return
        external = index.timings & index.external
        if external:
            net._timed_marked.update(external)
        TimedTransitions.note(net)
        if net._check:
            TimedTransitions._ensure_noted(net)

    @staticmethod
    def is_due(state: Optional[_Due], reading: int) -> bool:
        """Whether a timed transition noted so (``None`` for one not noted enabled) is
        due at ``reading``: enabled, its timing not failed, and its due instant reached."""
        return state is not None and state.due is not None and state.due <= reading

    @staticmethod
    def due_now(net: Net, transition: Transition) -> bool:
        """Whether ``transition``, a timed transition of ``net``, is due now (``is_due``)."""
        TimedTransitions.settled(net)
        return TimedTransitions.is_due(net._timed.get(transition.name), ClockStates.reading(net._clock))

    @staticmethod
    def due_at(net: Net, transition: Transition) -> Optional[datetime.datetime]:
        """The due instant ``transition`` of ``net`` is chosen for, ``None`` for an
        untimed transition: what its firing tells as ``due_at``."""
        if transition.timing is None:
            return None
        state = net._timed.get(transition.name)
        return None if state is None or state.due is None else ClockStates.instant(state.due)

    @staticmethod
    def ensure_due(net: Net, transition: Transition, act: str) -> None:
        """Refuse ``act``, a firing by name of ``transition``, enabled, while it is not
        yet due, with ``NotDueError``; raise what its timing raised where it failed."""
        if transition.timing is None:
            return
        TimedTransitions.settled(net)
        state = net._timed.get(transition.name)
        if state is None:
            net._timed_marked.add(transition.name)
            TimedTransitions.note(net)
            state = net._timed.get(transition.name)
            if state is None:
                return
        if state.failure is not None:
            raise state.failure
        assert state.due is not None
        if state.due > ClockStates.reading(net._clock):
            refusal = NotDueError(act, EncapsulatedNets.label(net), transition.name, ClockStates.instant(state.due))
            refusal._nets = (net,)
            raise refusal

    @staticmethod
    def earliest(net: Net, after: int) -> Optional[tuple[int, Net, str]]:
        """The earliest due instant later than ``after`` of a timed transition noted
        enabled, or of the next try or the deadline of a firing between tries
        (``Retries``), in ``net`` or a net its deep step enters now (``NestedNets.members``),
        with its net and its transition, the first met in the order the tree is
        walked (``KeptAnswers.depth_first``) among equal instants; ``None`` when there
        is none. With ``after`` the clock's reading: what the net waits for."""
        found: Optional[tuple[int, Net, str]] = None
        entered = KeptAnswers.depth_first(
            net,
            lambda current: (member.net for member in NestedNets.members(current)) if NestedNets.any_nested(current) else (),
            lambda inner: KeptAnswers.tree(inner).timed or KeptAnswers.tree(inner).between,
        )
        for current in entered:
            TimedTransitions.settled(current)
            for transition in current.transitions:
                state = current._timed.get(transition.name)
                if state is None or state.due is None or state.due <= after:
                    continue
                if found is None or state.due < found[0]:
                    found = (state.due, current, transition.name)
            for flight in Retries.between(current):
                for at in (Retries.due_at(current, flight), flight.firing_ids.deadline_ms):
                    if at is not None and at > after and (found is None or at < found[0]):
                        found = (at, current, flight.transition.name)
        return found

    # --- the check, for tests ---

    @staticmethod
    def _ensure_noted(net: Net) -> None:
        """Raise ``KeptAnswerError`` unless what ``net`` notes of its timed transitions
        is what a fresh working out gives: noted enabled exactly where enabled, each
        due instant its timing's answer for its start."""
        for transition in net.transitions:
            if transition.timing is None:
                continue
            try:
                fresh = KeptAnswers._work_out(net, transition, None, None).binding is not None
            except Exception:
                fresh = False
            kept = net._timed.get(transition.name)
            if fresh != (kept is not None):
                TimedTransitions._differs(net, transition, "noted enabled, and is not" if kept is not None
                                          else "noted not enabled, and is enabled")
            if kept is None:
                continue
            again = TimedTransitions._work_due(net, transition, kept.start)
            if again.due != kept.due or (again.failure is None) != (kept.failure is None):
                TimedTransitions._differs(net, transition, f"noted due at {kept.due}, and its timing answers {again.due}")

    @staticmethod
    def _differs(net: Net, transition: Transition, what: str) -> NoReturn:
        raise KeptAnswerError(
            f"net {EncapsulatedNets.label(net)!r} noted timed transition {transition.name!r} {what}: an event was "
            f"missed, or its timing depends on something it is not handed"
        )


class NetClocks:
    """Functions of the clock a net goes by (``Clock``): one clock for a tree of nets.

    The outermost net holds the clock's state (``ClockState``), made real when the
    net is built unless ``build`` chose another, and made again from a setting by
    ``NetOperations.set_clock``, and every net inside it, a subnet or
    a net a token carries, at any depth, shares it: a net that enters a tree goes by
    the tree's clock from then on, whatever clock it was built with (``_give``, at
    every note that a net rests in a place, ``Containment``), and the answers it kept
    for a time are forgotten, since an instant of another clock means nothing on this
    one. A net that leaves a tree, and a copy or a duplicate of a net, goes by a clock
    of its own that starts as a copy of the one it had: the same kind, reading, rate
    and source. A net that left is given its copy before the tree's clock next moves
    (``_settle``), or when it is itself asked to move its clock (``_own``); until
    then the tree's clock and its copy read alike. Only the outermost net's clock is
    moved or given: a net inside is refused, and a body of the tree is refused as
    any change is (``ensure_outermost``)."""

    @staticmethod
    def choose(net: Net, setting: Clock) -> None:
        """``net``, an outermost net, and every net inside it go by a new clock made
        from ``setting``, reading the source it names or else the source of the clock
        it replaces (``NetOperations.build``, ``NetOperations.set_clock``). Every net
        that took the clock it replaces and has left the tree since keeps a copy of
        that one, and every wait on it looks again (``ClockStates.replace``)."""
        old = NetClocks._own(net)
        NetClocks._settle(net, old)
        state = ClockStates.made(setting, old.source)
        state.owner = weakref.ref(net)
        NetClocks._give(net, state)
        ClockStates.replace(old)

    @staticmethod
    def _give(net: Net, state: ClockState, copied: bool = False) -> None:
        """``net`` and every net inside it go by ``state`` from now on, and forget the
        answers they kept until an instant of the clock they went by. Unless ``state``
        is a copy of the clock they went by (``copied``), every start of a timed
        transition starts over (``TimedTransitions.start_over``)."""
        with TimedTransitions.event():
            stack = [net]
            while stack:
                current = stack.pop()
                old = current._clock
                if old is state:
                    continue
                old.members.pop(current.net_id, None)
                current._clock = state
                owner = None if state.owner is None else state.owner()
                if owner is not current:
                    state.members[current.net_id] = current
                for name, kept in list(current._kept.items()):
                    if kept.until is not None:
                        del current._kept[name]
                if not copied:
                    TimedTransitions.start_over(current)
                stack.extend(NetClocks._one_level_in(current))

    @staticmethod
    def _one_level_in(net: Net) -> Iterator[Net]:
        """The nets one level inside ``net``: each subnet, and each net a token of a
        place that holds nets carries."""
        for place in net.places:
            if isinstance(place, SubnetPlace):
                yield place.subnet
            elif place.nested:
                for token in list(place.tokens):
                    yield from Containment.carried(token)

    @staticmethod
    def _copied(net: Net) -> None:
        """``net`` is a copy, or was unpickled: its clock, a copy shared with the copies
        of the nets inside it, is its own, until a net around it is copied with it and
        takes it over (that net's copy is finished after the copies inside it)."""
        state = net._clock
        state.owner = weakref.ref(net)
        state.members[net.net_id] = net

    @staticmethod
    def _own(net: Net) -> ClockState:
        """The clock of ``net``, an outermost net, made its own: a net that left a tree
        and has gone by the tree's clock since is given a copy of it now."""
        state = net._clock
        owner = None if state.owner is None else state.owner()
        if owner is net:
            return state
        mine = ClockStates.copy(state)
        mine.owner = weakref.ref(net)
        NetClocks._give(net, mine, copied=True)
        return mine

    @staticmethod
    def _settle(net: Net, state: ClockState) -> None:
        """Before the clock of ``net``, an outermost net, moves or its rate is set:
        every net that took it on and has left the tree since goes by a copy of it as
        it stands, its outermost net and every net inside that one."""
        for member in list(state.members.values()):
            if member is net or member._clock is not state:
                state.members.pop(member.net_id, None)
                continue
            outer = Containment.outermost(member)
            if outer is net:
                continue
            if outer._clock is state:
                mine = ClockStates.copy(state)
                mine.owner = weakref.ref(outer)
                NetClocks._give(outer, mine, copied=True)
            else:
                NetClocks._give(member, outer._clock)

    @staticmethod
    def ensure_outermost(net: Net, act: str) -> None:
        """Refuse ``act`` on the clock of ``net`` to a question and to a body of its
        tree with ``ReadOnlyError``, as any change is
        (``EncapsulatedNets.ensure_controls``), and to a net inside another with
        ``ValueError``, since a tree's clock is moved and given through its outermost
        net."""
        EncapsulatedNets.ensure_controls(net, act)
        if Containment.around(net) is not None:
            raise ValueError(
                f"{act} of {_Refusals.library_words(EncapsulatedNets.label(net))[0]} is refused: the net is inside "
                f"another and goes by the clock of the outermost net, which is moved through that net"
            )

    @staticmethod
    def ensure_between_firings(net: Net, act: str) -> None:
        """Refuse ``act``, a new clock for ``net``, with ``HeldByBodyError`` while a
        firing anywhere in its tree is reserved or in flight, as a load into the net
        is then (``EncapsulatedNets.ensure_whole_state``): a new clock starts every
        wait over, so it is given between firings. The first such firing is named:
        the net's own first, then the nets inside, a net before those inside it."""
        found = NetClocks._first_firing(net)
        if found is None:
            return
        reserved = found[2]
        why = (
            "a new clock starts every wait in the tree over, so it is given between firings. "
            + ("Cancel the firing, or give it once the firing has landed." if reserved
               else "Give it before the firing or after it has landed.")
        )
        NetClocks._refuse(net, act, found, why)

    @staticmethod
    def ensure_may_enter(net: Net, tokens: Iterable[Any], act: str) -> None:
        """Refuse ``act``, which puts ``tokens`` into a place of ``net``, with
        ``HeldByBodyError``, as ``set_clock`` refuses a new clock, where a net one of
        them carries goes by another clock and a firing is reserved or in flight
        anywhere in that net's tree: once in, it would go by ``net``'s clock, which
        starts every wait in it over (``_give``), so it enters between firings. A net
        that goes by ``net``'s clock already enters as ever. Nothing has changed when
        it is refused."""
        for token in tokens:
            for inner in Containment.carried(PassingOn.bare(token)):
                if inner._clock is net._clock:
                    continue
                found = NetClocks._first_firing(inner)
                if found is None:
                    continue
                why = (
                    "the net would go by the clock of the net it enters, which starts every wait in its tree over, "
                    "so it enters between firings. "
                    + ("Cancel the firing, or let it in once the firing has landed." if found[2]
                       else "Let it in before the firing or after it has landed.")
                )
                NetClocks._refuse(inner, act, found, why)

    @staticmethod
    def ensure_may_leave(place: Place, token_ids: Iterable[int], act: str) -> None:
        """Refuse ``act``, which takes the tokens ``token_ids`` out of ``place``, with
        ``HeldByBodyError``, as ``ensure_may_enter`` refuses a net that enters, while
        one of them is a busy carrier: a net it carries has a firing reserved or in
        flight, in it or in a net inside it. A firing lands in the tree it began in, so
        its carrier leaves between firings. The first such token is named, oldest
        first, with the first such firing below it (``_first_firing``). Nothing has
        changed when it is refused; the wire answers ``carrier_busy``, and a body's take
        or removal so refused fails its firing (``EncapsulatedNets.note``)."""
        if not place.nested:
            return
        leaving = set(token_ids)
        for token_id, token in zip(place._token_ids, place.tokens):
            if token_id not in leaving:
                continue
            for inner in Containment.carried(token):
                found = NetClocks._first_firing(inner)
                if found is None:
                    continue
                why = (
                    f"token {token_id} there carries the net; a firing lands in the tree it began in, so a token "
                    f"that carries a net leaves its place between firings. "
                    + ("Cancel the firing, or make the change once it has landed." if found[2]
                       else "Make the change before the firing or after it has landed.")
                )
                NetClocks._refuse(inner, act, found, why, carrier_busy=True)

    @staticmethod
    def entering_words(inner: Net) -> Optional[str]:
        """Why ``inner`` cannot enter a net built around it, in words, or ``None``: a
        firing is reserved or in flight in its tree, and a net built goes by a clock
        of its own, which starts every wait in the nets inside it over. For the
        build's own check (``Net._places_of_its_own``)."""
        found = NetClocks._first_firing(inner)
        if found is None:
            return None
        where, transition, reserved = found
        state = Retries.waiting_words(where, transition) if reserved else "is in flight until it lands"
        whose = "its" if where is inner else f"net {EncapsulatedNets.label(where)!r}'s, inside it,"
        return (
            f"a firing of {whose} transition {transition!r} {state}, and the net would go by the clock of the net "
            f"built around it, which starts every wait in its tree over, so a net is built around it between "
            f"firings"
        )

    @staticmethod
    def _first_firing(net: Net) -> Optional[tuple[Net, str, bool]]:
        """The first firing reserved or in flight in ``net``'s tree, or ``None``: the
        net it is in, its transition and whether it is reserved. The net's own first,
        then the nets inside, a net before those inside it; in a net, one in flight
        before one reserved."""
        tree = KeptAnswers.tree(net)
        if not (tree.in_flight or tree.reserved):
            return None
        for current in KeptAnswers.with_flights(net):
            flights = list(current._live.values())
            flying = {flight.transition.name for flight in flights if not flight.reserved} | set(current.in_flight)
            waiting = {flight.transition.name for flight in flights if flight.reserved}
            found = next((t.name for t in current.transitions if t.name in flying), None)
            reserved = found is None
            if reserved:
                found = next((t.name for t in current.transitions if t.name in waiting), None)
            if found is not None:
                return current, found, reserved
        return None

    @staticmethod
    def _refuse(net: Net, act: str, found: tuple[Net, str, bool], why: str, carrier_busy: bool = False) -> NoReturn:
        """Raise the ``HeldByBodyError`` that refuses ``act`` on ``net`` for the firing
        ``found`` (``_first_firing``), marked ``carrier_busy`` when the token that
        carries ``net`` would leave its place (``ensure_may_leave``)."""
        where, transition, reserved = found
        state = Retries.waiting_words(where, transition) if reserved else "is in flight until it lands"

        def who(name: Callable[[Net], str]) -> str:
            if where is net:
                return f"a firing of its transition {transition!r} {state}"
            return f"a firing of transition {transition!r} of {name(where)}, inside it, {state}"

        refusal = _Refusals.held_by_body(net, act, "in_flight", why=why, who=who)
        refusal._carrier_busy = carrier_busy
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def ensure_movable(net: Net, act: str) -> ClockState:
        """The clock of ``net``, which ``act`` would move or set the rate of: refused
        as ``ensure_outermost`` says, and on a real clock with
        ``ClockNotSimulatedError``."""
        NetClocks.ensure_outermost(net, act)
        state = NetClocks._own(net)
        if not state.simulated:
            raise ClockNotSimulatedError(act)
        return state


class Containment:
    """Functions that tell which net a net is inside.

    A net is inside another when it is the subnet of one of its subnet places, or
    when a token resting in one of its places carries it. No net refers to the net
    around it. Each keeps a note instead, ``_inside``: the ``net_id`` of the net
    whose place the engine last saw it come to rest in, and the place's name. The
    note is written wherever tokens are given their ids, which is wherever they
    enter a place: when a net is built or copied, and when a firing, a ``put``, a
    command or a load adds them (``TokenIds``). It is checked against the place
    before it is believed (``around``), so a net that has left by any route is not
    taken to be there still. A subnet is fixed with its subnet place, so its note
    is written once, as the net around it is built."""

    @staticmethod
    def _note(net: Net, place: Place, tokens: Iterable[Any]) -> None:
        """Note on each net ``tokens`` carry that it rests in ``place`` of this net."""
        inside = (net.net_id, place.name)
        for token in tokens:
            for inner in Containment.carried(token):
                inner._inside = inside
                NetClocks._give(inner, net._clock)
                if net._check and not inner._check:
                    KeptAnswers.check(inner, True)
                if inner._lifting or inner._lifting_below:
                    net._lifting_below = True
                    for outer in Containment.noted_around(net):
                        outer._lifting_below = True

    @staticmethod
    def _note_all(net: Net) -> None:
        """Note on every net one level inside this net that it is: the subnet of
        each subnet place, and the nets of the tokens in each place that holds
        nets."""
        for place in net.places:
            if isinstance(place, SubnetPlace):
                place.subnet._inside = (net.net_id, place.name)
                NetClocks._give(place.subnet, net._clock)
            elif place.nested:
                Containment._note(net, place, place.tokens)

    @staticmethod
    def around(net: Net) -> Optional[Net]:
        """The net this net is inside now, or ``None``: the net its note names, if
        that net lives and its place still holds this net, as its subnet or in one
        of its tokens. A net a body holds counts as inside the net it was taken
        from until the firing lands, the token being in flight and in no place, and
        so does a net whose firings reserved that landing cancels (``_taken_from``)."""
        inside = net._inside
        if inside is None:
            return None
        outer = _NETS_BY_ID.get(inside[0])
        if outer is None or outer is net:
            return None
        place = outer.place_named(inside[1])
        if isinstance(place, SubnetPlace):
            return outer if place.subnet is net else None
        if not isinstance(place, Place) or not place.nested:
            return None
        if net._holds or net._taken_from is not None:
            return outer
        return outer if Containment._in_tokens(net, place) else None

    @staticmethod
    def outermost(net: Net) -> Net:
        """The outermost net this net is inside, at any depth, as ``around`` says, or
        the net itself when it is inside none: the root of the tree it is in. Two nets
        are in one tree when they have one outermost net."""
        seen = {id(net)}
        around = Containment.around(net)
        while around is not None and id(around) not in seen:
            seen.add(id(around))
            net = around
            around = Containment.around(net)
        return net

    @staticmethod
    def watching(net: Net) -> list[_RunWatch]:
        """The runs going on ``net`` or on a net it is inside now, at any depth
        (``around``), nearest first (``Flights.watch``). Where no net its note names
        has one, only the note is looked at (``noted_around``)."""
        if not net._runs and not any(each._runs for each in Containment.noted_around(net)):
            return []
        found: list[_RunWatch] = []
        seen: set[int] = set()
        each: Optional[Net] = net
        while each is not None and id(each) not in seen:
            seen.add(id(each))
            found.extend(each._runs)
            each = Containment.around(each)
        return found

    @staticmethod
    def noted_around(net: Net) -> Iterator[Net]:
        """The nets this net's note says it is inside, outward, at any depth, each
        note taken as it stands: a net that has left may be among them. For a look
        that costs nothing on a net no place holds, and little when it is wrong."""
        seen = {net.net_id}
        inside = net._inside
        while inside is not None and inside[0] not in seen:
            outer = _NETS_BY_ID.get(inside[0])
            if outer is None:
                return
            yield outer
            seen.add(outer.net_id)
            inside = outer._inside

    @staticmethod
    def around_with_step(net: Net) -> Optional[tuple[Net, PathStep]]:
        """The net this net rests in now and the step from it down to this net, as
        ``NestedNets.walk`` names it, or ``None`` (for
        ``NetEvents``): as ``around``, except that a net whose token a firing in
        flight took, held or not, rests in no place and has no step, but while that
        firing lands and cancels the firings reserved in the net, when it stands
        where its token was taken from (``_taken_from``, ``CancelsReserved``)."""
        inside = net._inside
        outer = None if inside is None else _NETS_BY_ID.get(inside[0])
        if outer is None or outer is net or inside is None:
            return None
        place = outer.place_named(inside[1])
        if isinstance(place, SubnetPlace):
            return (outer, PathStep(place.name)) if place.subnet is net else None
        if not isinstance(place, Place) or not place.nested:
            return None
        if net._taken_from is not None:
            return outer, net._taken_from
        for token_id, token in zip(list(place._token_ids), list(place.tokens)):
            method = getattr(token, NESTED_NETS_METHOD, None)
            try:
                nets = method() if method is not None else None
            except Exception:
                continue
            if not isinstance(nets, dict):
                continue
            for name, inner in nets.items():
                if inner is net:
                    return outer, PathStep(place.name, token_id, name)
        return None

    @staticmethod
    def resting(net: Net) -> bool:
        """Whether the net rests in a place now: it is the
        subnet of a subnet place, or a token in a place carries it, as the net's
        note says and the place confirms. A net whose token a firing in flight took
        is in no place, held or not."""
        inside = net._inside
        outer = None if inside is None else _NETS_BY_ID.get(inside[0])
        if outer is None or outer is net:
            return False
        place = outer.place_named(inside[1])
        if isinstance(place, SubnetPlace):
            return place.subnet is net
        return isinstance(place, Place) and place.nested and Containment._in_tokens(net, place)

    @staticmethod
    def carried(token: Any) -> list[Net]:
        """The nets ``token`` carries, none for a token that carries none or whose
        ``__petritype_nets__`` raises or answers what is no dict."""
        method = getattr(token, NESTED_NETS_METHOD, None)
        if method is None:
            return []
        try:
            nets = method()
        except Exception:
            return []
        return [inner for inner in nets.values() if isinstance(inner, Net)] if isinstance(nets, dict) else []

    @staticmethod
    def firing_in_flight(token: Any) -> Optional[tuple[Net, Net, str]]:
        """The first firing in flight in a net ``token`` carries, at any depth,
        or ``None``: the carried net, the net the firing is in, and its
        transition, the first in flight in declaration order. A net is looked at
        before the nets inside it, which are taken in walk order: the subnet of each
        subnet place and the nets each token of a place that holds nets carries."""
        for carried in Containment.carried(token):
            found = Containment._first_in_flight(carried, set())
            if found is not None:
                return carried, found[0], found[1]
        return None

    @staticmethod
    def busy(token: Any, reserved: bool) -> bool:
        """Whether a net ``token`` carries has a firing in flight, at any depth
        (``firing_in_flight``), or, with ``reserved``, a firing reserved, at any depth,
        as what each net keeps of the nets inside it says (``KeptAnswers.tree``)."""
        return any(
            Containment._first_in_flight(carried, set()) is not None or (reserved and KeptAnswers.tree(carried).reserved)
            for carried in Containment.carried(token)
        )

    @staticmethod
    def busy_firing(token: Any, reserved: bool) -> Optional[tuple[Net, Net, str, bool]]:
        """The firing that makes ``token`` busy (``busy``), or ``None``: the first in
        flight (``firing_in_flight``), or, with ``reserved`` and none in flight, the
        first reserved (``NetClocks._first_firing``); the carried net, the net the
        firing is in, its transition and whether it is reserved."""
        found = Containment.firing_in_flight(token)
        if found is not None:
            return (*found, False)
        if not reserved:
            return None
        for carried in Containment.carried(token):
            first = NetClocks._first_firing(carried)
            if first is not None:
                return carried, first[0], first[1], first[2]
        return None

    @staticmethod
    def _first_in_flight(net: Net, seen: set[int]) -> Optional[tuple[Net, str]]:
        """The first firing in flight in ``net`` or a net inside it (``firing_in_flight``):
        the net and its transition. ``seen`` holds the ids of the nets already looked at."""
        if id(net) in seen:
            return None
        seen.add(id(net))
        if net.in_flight:
            return net, next((t.name for t in net.transitions if t.name in net.in_flight), min(net.in_flight))
        if not KeptAnswers.tree(net).in_flight:
            return None  # none here nor below: what the net around keeps of it says so
        for place in net.places:
            if isinstance(place, SubnetPlace):
                inners = [place.subnet]
            elif place.nested:
                inners = [inner for token in list(place.tokens) for inner in Containment.carried(token)]
            else:
                continue
            for inner in inners:
                found = Containment._first_in_flight(inner, seen)
                if found is not None:
                    return found
        return None

    @staticmethod
    def _in_tokens(net: Net, place: Place) -> bool:
        """Whether a token in ``place`` carries the net."""
        return any(any(inner is net for inner in Containment.carried(token)) for token in place.tokens)

    @staticmethod
    def encapsulated_around(
        net: Net, up_to: Sequence[Net] = (),
    ) -> Optional[Net]:
        """The nearest encapsulated net this net is inside, at any depth, or ``None`` when
        it is inside none, or inside nets declared exposed only. The nets of ``up_to``
        are where the looking stops: the nets a running body holds, which is on
        their side of whatever is around them."""
        seen = {id(net)}
        outer = Containment.around(net)
        while outer is not None and id(outer) not in seen:
            if outer.is_encapsulated:
                return outer
            if any(outer is held for held in up_to):
                return None
            seen.add(id(outer))
            outer = Containment.around(outer)
        return None


class _KeptKeys:
    """Functions that keep each token's keys beside it while it rests in a place
    (``Place._keys``), for every read to use (``petritype.core.keys.Keys.kept_at``):
    worked out and checked as it lands (``landed``) and handed to the writers with
    it (``_Writers``), kept by a firing that takes it (``FiringTokenIds.keys``), and
    worked out again on a replacement, which lands, and at the first read after a
    net the token carries changed, at any depth. Each kept entry notes the count of
    changes (``Net._gen``) of each net its token carries itself, as it stood when
    the keys were worked out; every change in a net moves its count and that of
    each net around it (``KeptAnswers.changed``), so a moved count marks the keys
    stale. A place that declares no key keeps none, and a token that carries no
    net has nothing to compare."""

    @staticmethod
    def carried(place: Place, token: Any) -> _Carried:
        """Each net ``token`` carries itself with its count of changes now, for a
        place that holds nets; ``()`` for any other."""
        if not place.nested:
            return ()
        return tuple((inner, inner._gen) for inner in Containment.carried(token))

    @staticmethod
    def landed(place: Place, tokens: Sequence[Any]) -> list[_Kept]:
        """The keys of ``tokens`` as they land in ``place``, worked out and checked
        (``NetCheck.ensure_keys_land``), each with its nets' counts of changes as they
        stood before, so that a change after the check leaves them stale; ``[]`` for
        a place that declares no key."""
        if not place.keys:
            return []
        carried = [_KeptKeys.carried(place, token) for token in tokens]
        return list(zip(NetCheck.ensure_keys_land(place, tokens), carried))

    @staticmethod
    def entries(place: Place, tokens: Sequence[Any], kept: Optional[Sequence[_Kept]]) -> list[_Entry]:
        """Each of ``tokens`` beside its keys from ``kept``, index for index. A write
        that hands no keys leaves them to be worked out as each is read, and is
        refused with ``KeptAnswerError`` where the place's net checks what it keeps
        (``NetOperations.check_kept_answers``): a path where a token lands that the
        library missed."""
        if kept is None:
            owner = None if place._net is None else _NETS_BY_ID.get(place._net)
            if owner is not None and owner._check:
                raise KeptAnswerError(
                    f"net {EncapsulatedNets.label(owner)!r} was handed tokens for place {place.name!r} without "
                    f"their keys: the library missed a path by which a token lands"
                )
            return [(token, None, ()) for token in tokens]
        entries: list[_Entry] = []
        for index, token in enumerate(tokens):
            own = kept[index] if index < len(kept) else None
            entries.append((token, None, ()) if own is None else (token, own[0], own[1]))
        return entries

    @staticmethod
    def built(place: Place) -> None:
        """``place``, which declares keys, is built: each token's keys are worked out
        and checked as it lands (``landed``), and kept. Checked again as a net is
        built with it, the place reads what it keeps: a token whose nets changed
        meanwhile, its counts moved, has its keys worked out and checked again,
        refusing the net as the place's own build refuses a key nobody can read;
        any other is asked nothing."""
        tokens = list(place.tokens)
        entries = place._keys
        if len(entries) != len(tokens) or any(entry[0] is not token for entry, token in zip(entries, tokens)):
            landing = _KeptKeys.landed(place, tokens)
            place._keys = [(token, keys, carried) for token, (keys, carried) in zip(tokens, landing)]
            return
        stale = [
            index for index, (_token, keys, carried) in enumerate(entries)
            if keys is None or any(inner._gen != count for inner, count in carried)
        ]
        if stale:
            landing = _KeptKeys.landed(place, [tokens[index] for index in stale])
            for index, (keys, carried) in zip(stale, landing):
                entries[index] = (tokens[index], keys, carried)

    @staticmethod
    def current(kept: _Kept) -> Optional[dict[str, KeyValue]]:
        """The keys of ``kept`` while no net its token carries has changed since
        they were worked out; ``None`` once one has, or where nothing is kept."""
        if kept is None:
            return None
        keys, carried = kept
        return keys if all(inner._gen == count for inner, count in carried) else None

    @staticmethod
    def resting(place: Place, indices: Iterable[int]) -> list[_Kept]:
        """What ``place`` keeps for its tokens at ``indices``, each its keys with its
        nets' counts of changes, stale or not, ``None`` for those it keeps none for;
        none at all for a place that declares no key."""
        if not place.keys:
            return []
        entries, tokens = place._keys, place._tokens
        kept: list[_Kept] = []
        for index in indices:
            entry = entries[index] if index < len(entries) else None
            if entry is None or entry[0] is not tokens[index] or entry[1] is None:
                kept.append(None)
            else:
                kept.append((entry[1], entry[2]))
        return kept


class _Writers:
    """The library's writers: the only functions that change a place's tokens, a
    net's parameters and its switches. Every change the library makes, a firing's,
    a put's, a take's, a command's and a load's, goes through one of them, and a
    program reads all three read-only (``ReadOnlyTokens``, ``ReadOnlyParams``, a
    frozenset). A place's tokens, ids, arrival stamps and keys change together,
    index for index (``TokenIds``, ``_KeptKeys``); a place that belongs to no net
    keeps no ids, and one that declares no key keeps no keys. ``kept`` is the keys
    of the tokens written, worked out as they land."""

    @staticmethod
    def append(
        place: Place, tokens: Sequence[Any], ids: Sequence[int] = (), stamps: Sequence[int] = (),
        kept: Optional[Sequence[_Kept]] = None,
    ) -> None:
        """Add ``tokens`` as the newest of ``place``, with their ids, stamps and keys."""
        entries = _KeptKeys.entries(place, tokens, kept) if place.keys else ()
        place._tokens.extend(tokens)
        place._token_ids.extend(ids)
        place._arrivals.extend(stamps)
        if entries:
            place._keys.extend(entries)
        KeptAnswers.place(place)

    @staticmethod
    def insert(
        place: Place, at: int, token: Any, token_id: Optional[int] = None, stamp: Optional[int] = None,
        kept: Optional[Sequence[_Kept]] = None,
    ) -> None:
        """Put ``token`` at index ``at`` of ``place``, with its id and stamp when
        the place keeps ids, and its keys, ``kept`` the one token's."""
        entries = _KeptKeys.entries(place, [token], kept) if place.keys else ()
        place._tokens.insert(at, token)
        if token_id is not None and stamp is not None:
            place._token_ids.insert(at, token_id)
            place._arrivals.insert(at, stamp)
        for entry in entries:
            place._keys.insert(at, entry)
        KeptAnswers.place(place)

    @staticmethod
    def remove(place: Place, indices: Iterable[int]) -> None:
        """Remove the tokens at ``indices`` of ``place``, with their ids, stamps and keys."""
        tokens, ids, arrivals = place._tokens, place._token_ids, place._arrivals
        keeps_ids = len(ids) == len(tokens)
        keys = place._keys if place.keys else None
        for index in sorted(set(indices), reverse=True):
            del tokens[index]
            if keeps_ids:
                del ids[index]
                del arrivals[index]
            if keys is not None and index < len(keys):
                del keys[index]
        KeptAnswers.place(place)

    @staticmethod
    def replace(place: Place, index: int, token: Any, kept: Optional[Sequence[_Kept]] = None) -> None:
        """Put ``token`` at index ``index`` of ``place`` in place of the one there,
        which keeps its id and its stamp, with its own keys, ``kept`` the one token's."""
        entries = _KeptKeys.entries(place, [token], kept) if place.keys else ()
        place._tokens[index] = token
        for entry in entries:
            if index < len(place._keys):
                place._keys[index] = entry
        KeptAnswers.place(place)

    @staticmethod
    def remove_oldest(place: Place, count: int) -> list[Any]:
        """Remove the ``count`` oldest tokens of ``place``, with their ids,
        stamps and keys, and return them."""
        taken = place._tokens[:count]
        del place._tokens[:count]
        del place._token_ids[:count]
        del place._arrivals[:count]
        if place.keys:
            del place._keys[:count]
        KeptAnswers.place(place)
        return taken

    @staticmethod
    def clear(place: Place) -> list[Any]:
        """Empty ``place`` and return what was its list of tokens, the place now
        having a new one."""
        tokens = place._tokens
        typing.cast(ReadOnlyTokens, place.tokens)._list = []
        place._token_ids = []
        place._arrivals = []
        if place.keys:
            place._keys = []
        KeptAnswers.place(place)
        return tokens

    @staticmethod
    def set_param(net: Net, name: str, value: Any) -> None:
        """Set the parameter ``name`` of ``net`` to ``value``."""
        typing.cast(ReadOnlyParams, net.params)._values[name] = value
        KeptAnswers.param(net, name)

    @staticmethod
    def switch(net: Net, transition: str, on: bool) -> bool:
        """Switch ``transition`` of ``net`` on or off, and say whether the switch
        moved. The set is a fresh one, so a reader on another thread sees a whole
        value."""
        if (transition not in net.switched_off) == on:
            return False
        object.__setattr__(
            net, "switched_off", net.switched_off - {transition} if on else net.switched_off | {transition},
        )
        KeptAnswers.transition(net, transition)
        return True

    @staticmethod
    def set_switched_off(net: Net, switched_off: Iterable[str]) -> None:
        """Switch off the transitions of ``net`` named in ``switched_off``, and on
        every other."""
        object.__setattr__(net, "switched_off", frozenset(switched_off))
        KeptAnswers.everything(net)

    @staticmethod
    def field(net: Net, name: str, value: Any) -> None:
        """Set ``name``, a field of ``net`` only the library writes (``in_flight``,
        ``next_token_id``, ``last_landed``, ``net_id``, ``template``), to ``value``. A
        change of the firings in flight is a change of the net (``KeptAnswers.changed``)."""
        object.__setattr__(net, name, value)
        if name == "in_flight":
            KeptAnswers.changed(net)


class TokenIds:
    """Functions that keep each place's token ids in step with its tokens.

    Every token in a place has a stable integer id (``Place.token_ids``,
    parallel to ``tokens``) drawn from ``Net.next_token_id``, and an arrival stamp
    (``Place._arrivals``) drawn from the place's own counter. The list's order is
    the order of arrival, and the stamps rise along it; the ids need not, since a
    token passed on keeps its id. The library's writers move ids and stamps
    together with tokens (``_Writers``).

    A port place's ids are its subnet's: whichever net puts a token into a port,
    the subnet's counter mints its id (``minter``), so a port has one set of ids
    whichever net looks.
    """

    @staticmethod
    def _allocate(net: Net, count: int) -> list[int]:
        """Take ``count`` fresh ids from the net's counter."""
        start = net.next_token_id
        _Writers.field(net, "next_token_id", start + count)
        return list(range(start, start + count))

    @staticmethod
    def _stamps(place: Place, count: int) -> list[int]:
        """Take ``count`` fresh arrival stamps from the place's counter."""
        start = place._arrived
        place._arrived = start + count
        return list(range(start, start + count))

    @staticmethod
    def minter(net: Net, place: PlaceKey) -> Net:
        """The net whose counter mints the ids of tokens entering the place this
        net names ``place``: the subnet, for a ``Port`` pair; this net, for a name."""
        if isinstance(place, Port):
            subnet = net.subnet(place.place)
            if subnet is None:
                raise KeyError(f"no subnet place {place.place!r}")
            return subnet
        return net

    @staticmethod
    def _seed(net: Net) -> None:
        """Give every token already in a place a fresh id, place by place in
        declaration order. Called once, when the net is constructed; a subnet's
        tokens were given theirs when the subnet was."""
        for place in net.places:
            if isinstance(place, Place):
                place._token_ids = TokenIds._allocate(net, len(place.tokens))
                place._arrivals = TokenIds._stamps(place, len(place.tokens))
        Containment._note_all(net)

    @staticmethod
    def _built(net: Net) -> None:
        """``net`` and its subnets, at any depth, are as a template's factory left them:
        a restore of a save numbers their tokens from their counters now."""
        net._counter_at_build = net.next_token_id
        for place in net.places:
            if isinstance(place, SubnetPlace):
                TokenIds._built(place.subnet)

    @staticmethod
    def _renumber(net: Net) -> None:
        """Give every token in a place of ``net`` the id a restore of its save gives it:
        from the counter as its building left it, place by place in declaration order,
        oldest first. A subnet and a net a token carries are numbered as each is
        copied."""
        start = net._counter_at_build
        for place in net.places:
            if isinstance(place, Place):
                count = len(place._tokens)
                place._token_ids = list(range(start, start + count))
                start += count
        _Writers.field(net, "next_token_id", start)

    @staticmethod
    def _append(
        net: Net, place: Place, tokens: list, kept: Sequence[Optional[int]] = (),
        stamps: Sequence[Optional[int]] = (), keys: Optional[Sequence[_Kept]] = None,
    ) -> list[int]:
        """Add ``tokens`` to ``place``, each with the id ``kept`` gives it at its
        index, a token passed on, or a fresh one from ``net`` where that is ``None``
        or missing, and its ``keys``, worked out as it lands (``_KeptKeys``); return
        the ids. Each lands as the newest of the place, unless ``stamps`` gives it
        the arrival stamp it had there, a token passed on to the place it was taken
        from, which goes back where it was (``insert``)."""
        ids: list[int] = []
        for index in range(len(tokens)):
            token_id = kept[index] if index < len(kept) else None
            ids.append(TokenIds._allocate(net, 1)[0] if token_id is None else token_id)
        if not any(stamp is not None for stamp in stamps):
            _Writers.append(place, tokens, ids, TokenIds._stamps(place, len(tokens)), keys)
        else:
            for index, (token, token_id) in enumerate(zip(tokens, ids)):
                stamp = stamps[index] if index < len(stamps) else None
                own = None if keys is None else keys[index:index + 1]
                if stamp is None:
                    _Writers.append(place, [token], [token_id], TokenIds._stamps(place, 1), own)
                else:
                    TokenIds._insert(place, token, token_id, stamp, own)
        if tokens:
            NetEvents.changed(net)
        if place.nested:
            Containment._note(net, place, tokens)
        return ids

    @staticmethod
    def _put_told(
        net: Net, key: PlaceKey, place: Place, tokens: list, keys: Optional[Sequence[_Kept]] = None,
    ) -> list[int]:
        """Add ``tokens`` to ``place``, the place ``net`` names ``key``, each as the
        newest with a fresh id from the net that mints them (``minter``) and its
        ``keys``, and return the ids. Where the net is observed each is added and told
        ``Added`` in turn, so that the net is as each event left it (``NetEvents``)."""
        minter = TokenIds.minter(net, key)
        if not NetEvents.observed(net):
            return TokenIds._append(minter, place, list(tokens), keys=keys)
        ids: list[int] = []
        with NetEvents.one_change():
            for index, token in enumerate(tokens):
                own = None if keys is None else keys[index:index + 1]
                [token_id] = TokenIds._append(minter, place, [token], keys=own)
                ids.append(token_id)
                NetEvents.tell(net, Added(key, token_id))
        return ids

    @staticmethod
    def _remove_oldest_told(net: Net, key: PlaceKey, place: Place, count: int) -> list:
        """Remove the ``count`` oldest tokens of ``place``, the place ``net`` names
        ``key``, and return them. Where the net is observed each is removed and told
        ``Removed`` in turn, oldest first, so that the net is as each event left it
        (``NetEvents``)."""
        if count:
            NetEvents.changed(net)
        if not NetEvents.observed(net):
            return _Writers.remove_oldest(place, count)
        taken: list[Any] = []
        with NetEvents.one_change():
            for _ in range(count):
                token_id = place._token_ids[0]
                taken += _Writers.remove_oldest(place, 1)
                NetEvents.tell(net, Removed(key, token_id))
        return taken

    @staticmethod
    def _remove_told(net: Net, key: PlaceKey, place: Place, token_id: int) -> Any:
        """Remove the token ``token_id`` of ``place``, the place ``net`` names ``key``,
        telling ``Removed``, and return it."""
        index = place._token_ids.index(token_id)
        token = place._tokens[index]
        NetEvents.changed(net)
        _Writers.remove(place, [index])
        if NetEvents.observed(net):
            with NetEvents.one_change():
                NetEvents.tell(net, Removed(key, token_id))
        return token

    @staticmethod
    def _replace_told(
        net: Net, key: PlaceKey, place: Place, token_id: int, token: Any, keys: Optional[Sequence[_Kept]] = None,
    ) -> None:
        """Replace the token ``token_id`` of ``place``, the place ``net`` names
        ``key``, by ``token``, with its ``keys``, keeping its id and its arrival,
        telling ``Mutated``."""
        _Writers.replace(place, place._token_ids.index(token_id), token, keys)
        NetEvents.changed(net)
        if place.nested:
            Containment._note(TokenIds.minter(net, key), place, [token])
        if NetEvents.observed(net):
            with NetEvents.one_change():
                NetEvents.tell(net, Mutated(key, token_id))

    @staticmethod
    def _insert(
        place: Place, token: Any, token_id: int, stamp: int, keys: Optional[Sequence[_Kept]] = None,
    ) -> None:
        """Put ``token`` in ``place`` with ``token_id`` and its ``keys`` where its
        arrival ``stamp`` says, between the tokens that arrived before and after it."""
        _Writers.insert(place, bisect_left(place._arrivals, stamp), token, token_id, stamp, keys)

    @staticmethod
    def locate(net: Net, token_id: int) -> Optional[tuple[PlaceNodeName, Any]]:
        """``(place_name, token)`` for the live token with this id, or None if no
        place holds it (consumed, removed, or never issued). Only this net's own
        places are searched: a port's tokens carry their subnet's ids, which may
        equal ids of this net's own, so one is located through its subnet."""
        for place in net.places:
            if not isinstance(place, Place):
                continue
            for index, candidate in enumerate(place._token_ids):
                if candidate == token_id:
                    return place.name, place.tokens[index]
        return None


# An observer of a net (``NetOperations.observe``): called once for each event of the net,
# and with ``inside`` of every net inside it, with the event, the way down from the net
# observed to the net the event happened in (``()`` for the net itself) and that net,
# live, as the event left it. What it returns is not looked at.
type Observer = Callable[[Event, tuple[PathStep, ...], "Net"], Any]


@dataclass(frozen=True, eq=False)
class Observation:
    """An observer attached to a net (``NetOperations.observe``), which
    ``NetOperations.unobserve`` takes to detach it: ``observer``, the function;
    ``inside``, whether it is called for the events of the nets inside the net too;
    and ``stop_on_failure``, whether its failure is handed to the caller once the change
    is whole. Two are the same only when they are one attachment: a
    function attached twice is called twice."""

    observer: Observer
    inside: bool = True
    stop_on_failure: bool = False


class NetEvents:
    """Functions that tell a net's events (``petritype.core.events``): to the net's
    record, kept while ``net.record_events`` is on, and to its observers
    (``NetOperations.observe``), in the order the events happen, within the call that
    makes the change and on its thread, the net as the event left it.

    A net is **observed** (``observed``) while it keeps its record, has an observer,
    or is inside a net that has an observer with ``inside``. An event is made only for
    an observed net: an unobserved one makes none and keeps nothing for observation,
    so a net nobody looks at does not pay for being looked at. A
    firing's three moments are counted (``FiringCounts``) either way.

    An observer is called with the event, the way down to the net it happened in and
    that net: first each observer of that net, with the way ``()``, then, outward,
    each observer with ``inside`` of each net it is inside, at any depth, with the way
    down from that net, as ``NestedNets.walk`` names the steps. A net that rests in no
    place, its token taken by a firing in flight, is inside no net for this, but where
    its token was taken from while that firing lands and cancels the firings reserved
    in it (``CancelsReserved``). An
    observer attached during a call is called from the next event on; one detached
    during a call is not called again.

    An observer only reads; Python cannot stop one that changes the net it is handed,
    and the library does not guard against it. One that raises never disturbs the
    change it was told of: the change is finished whole, the record
    holds the event, and every other observer is still called for it. By default the
    net carries on: the failure is logged at error level each time and counted on the
    net the observer is attached to (``Net.observer_failures``). The exception of one
    attached with ``stop_on_failure`` goes on out of the call that made the change once
    the change is whole (``one_change``), the first if several raised, with a note for
    each other, and the call goes no further; a firing launched is in flight, and lands
    at the next call. A failing observer stays attached."""

    @staticmethod
    @contextmanager
    def one_change() -> Iterator[None]:
        """Around one change that may tell several events (a landing, a command
        applied, tokens put or taken): what an observer raises is kept until the change
        is whole, then the first is raised, with a note for each other; the change is
        one event for the timed transitions it reaches (``TimedTransitions.event``).
        Within another such change it is that change's."""
        if _TELLING.get() is not None:
            yield
            return
        raised: list[Exception] = []
        token = _TELLING.set(raised)
        try:
            with TimedTransitions.event():
                yield
        except BaseException as error:
            for other in raised:
                error.add_note(f"petritype: an observer raised too: {type(other).__name__}: {other}")
            raise
        finally:
            _TELLING.reset(token)
        if raised:
            NetEvents._raise_first(raised)

    @staticmethod
    def _raise_first(raised: list[Exception]) -> NoReturn:
        first = raised[0]
        for other in raised[1:]:
            first.add_note(f"petritype: another observer raised too: {type(other).__name__}: {other}")
        raise first

    @staticmethod
    def observed(net: Net) -> bool:
        """Whether ``net`` is observed now: it keeps its record, has an observer, or
        is inside a net, at any depth, that has an observer with ``inside`` or keeps
        its record."""
        return net.record_events or bool(net._observers) or NetEvents._watched_from_around(net)

    @staticmethod
    def keeping(net: Net) -> bool:
        """Whether an event of ``net`` goes into a record: its own, while its switch is
        on, or one of a net around it, at any depth, that keeps its record."""
        return net.record_events or NetEvents._recorded_around(net)

    @staticmethod
    def _recorded_around(net: Net) -> bool:
        """Whether a net ``net`` is inside now, at any depth (``Containment.around``,
        which checks the note against the place), keeps its record."""
        if net._inside is None:
            return False
        inner, seen = net, {id(net)}
        while True:
            outer = Containment.around(inner)
            if outer is None or id(outer) in seen:
                return False
            if outer.record_events:
                return True
            seen.add(id(outer))
            inner = outer

    @staticmethod
    def _watched_from_around(net: Net) -> bool:
        """Whether a net this net's note says it is inside (``Containment``), at any
        depth, keeps its record or has an observer with ``inside``. The notes are taken
        as they stand, so a net that has left may be taken to be watched still; the
        telling checks (``around_with_step``, ``Containment.around``)."""
        if net._inside is None:
            return False
        return any(
            outer.record_events or any(observation.inside for observation in outer._observers)
            for outer in Containment.noted_around(net)
        )

    @staticmethod
    def tell(net: Net, event: Event) -> None:
        """Keep ``event`` in the net's record (``keep``), then call its observers
        (``call``). The caller makes the event only where ``observed`` says."""
        NetEvents.keep(net, event)
        NetEvents.call(net, event)

    @staticmethod
    def keep(net: Net, event: Event) -> None:
        """Keep ``event`` in the net's record, while ``record_events`` is on, and for
        the nets around it while one of them keeps its record, which gathers it into its
        own (``NestedNets.drain``). An inner net's own switch is its own:
        the switch of a net around it neither turns it on nor off."""
        if net.record_events:
            net._events.append(event)
        if NetEvents._recorded_around(net):
            net._lifting.append(event)
            net._told = net._version
            for outer in Containment.noted_around(net):
                outer._lifting_below = True

    @staticmethod
    def changed(net: Net) -> None:
        """A change of ``net``'s own, told or not: its version moves."""
        net._version += 1

    @staticmethod
    def call(net: Net, event: Event, announce: bool = True) -> None:
        """Call every observer of the net with ``event``, then every observer with
        ``inside`` of each net it is inside, outward, with the way down to it. Each is
        called though one before it failed (``_call_each``); what those attached with
        ``stop_on_failure`` raised goes to the change being made (``one_change``). A net
        told so to the
        nets around is told up to its version; and, with ``announce``, a net that
        ``event`` announces in a place of this net, a token of it carrying it, is then
        told as it is (``tell_as_it_is``)."""
        with NetEvents.one_change():
            raised: list[Exception] = []
            own = net._observers
            if own:
                NetEvents._call_each(net, own, False, event, (), net, raised)
            if NetEvents._watched_from_around(net):
                path: tuple[PathStep, ...] = ()
                inner, seen = net, {id(net)}
                while True:
                    found = Containment.around_with_step(inner)
                    if found is None or id(found[0]) in seen:
                        break
                    outer, step = found
                    seen.add(id(outer))
                    path = (step, *path)
                    if any(observation.inside for observation in outer._observers):
                        net._told = net._version
                        NetEvents._call_each(outer, outer._observers, True, event, path, net, raised)
                    inner = outer
            if raised:
                scope = _TELLING.get()
                assert scope is not None
                scope.extend(raised)
            if announce:
                for carried in NetEvents._announced(net, event):
                    NetEvents.tell_as_it_is(carried)

    @staticmethod
    def _announced(net: Net, event: Event) -> list[Net]:
        """The nets carried by the tokens ``event`` announces in a place of ``net``
        that holds nets: one put or replaced there (``Added``, ``Mutated``), deposited or passed on there
        (``Landed``), put back there (``Failed``), or every token of a place read
        again (``Resynced``)."""
        if isinstance(event, (Added, Mutated)):
            pairs: list[tuple[PlaceKey, Optional[int]]] = [(event.place, event.token_id)]
        elif isinstance(event, Landed):
            pairs = [(token.place, token.id) for token in event.produced]
        elif isinstance(event, Failed):
            pairs = [(token.place, token.id) for token in event.put_back]
        elif isinstance(event, Resynced):
            pairs = [(event.place, None)]
        else:
            return []
        carried: list[Net] = []
        for key, token_id in pairs:
            place = net.place_named(key)
            if not isinstance(place, Place) or not place.nested:
                continue
            if token_id is None:
                tokens = list(place.tokens)
            elif token_id in place._token_ids:
                tokens = [place.tokens[place._token_ids.index(token_id)]]
            else:
                continue
            for token in tokens:
                carried.extend(Containment.carried(token))
        return carried

    @staticmethod
    def tell_as_it_is(net: Net) -> None:
        """Tell the nets around ``net``, which arrived inside an observed net, what it
        holds now, if it holds changes they were never told: a net
        none of whose changes was ever told is told as it is (``tell_contents``); one
        told up to some version and changed since is told ``Resynced`` for each of its
        places, its marking to be read again; one whose every change was told, nothing.
        Either way as its own events, which move no version: nothing changed. A net no
        net around observes is told nothing, and stays as it was told."""
        if net._told == net._version or not NetEvents._watched_from_around(net):
            return
        if net._told == 0:
            NetEvents.tell_contents(net)
        else:
            for place in net.places:
                if isinstance(place, Place):
                    NetEvents.tell(net, Resynced(place.name))
        net._told = net._version

    @staticmethod
    def tell_contents(net: Net) -> None:
        """What ``net`` holds now, told as its own events: one ``Added`` per token of
        each of its places, in place order and oldest first, after a token that carries
        nets what each of them holds, the same way (``call``), and a subnet's at its
        subnet place. Every net told so is told up to its version."""
        for place in net.places:
            if isinstance(place, SubnetPlace):
                NetEvents.tell_contents(place.subnet)
                continue
            for token_id, token in list(zip(place._token_ids, place.tokens)):
                added = Added(place.name, token_id)
                NetEvents.keep(net, added)
                NetEvents.call(net, added, announce=False)
                if place.nested:
                    for carried in Containment.carried(token):
                        NetEvents.tell_contents(carried)
        net._told = net._version

    @staticmethod
    def _call_each(
        observed: Net, observations: list[Observation], inside_only: bool, event: Event,
        path: tuple[PathStep, ...], net: Net, raised: list[Exception],
    ) -> None:
        """Call each of ``observations`` still attached to ``observed``, those with
        ``inside`` only when ``inside_only``, in the order attached. One that fails is
        counted on ``observed`` and logged at error level, each time; one attached with
        ``stop_on_failure`` has what it raised kept in ``raised``, for the change to
        hand to the caller once it is whole. It stays attached either way."""
        for observation in observations:
            if inside_only and not observation.inside:
                continue
            if observation not in observed._observers:
                continue  # detached by an earlier call
            try:
                observation.observer(event, path, net)
            except Exception as error:
                observed._observer_failures += 1
                where = "" if net is observed else f", in {_Refusals.library_words(EncapsulatedNets.label(net))[0]}"
                _log.error(
                    "an observer of %s failed when told of %r%s, and raised %s: %s; the net carries on, but what "
                    "the observer shows of it may be wrong",
                    _Refusals.library_words(EncapsulatedNets.label(observed))[0], event, where,
                    type(error).__name__, error, exc_info=error,
                )
                if observation.stop_on_failure:
                    raised.append(error)

    @staticmethod
    def launched_tokens(
        transition: Transition, firing_ids: FiringTokenIds, read_by_arc: dict[ArgumentName, tuple[PlaceKey, list[int]]],
    ) -> tuple[LaunchedToken, ...]:
        """The tokens a firing took (``firing_ids.consumed``) and read (``read_by_arc``),
        input arc by input arc as declared, each arc's in the order taken; an arc given
        no token, and an inhibitor arc, lists none."""
        tokens: list[LaunchedToken] = []
        for arc in transition.inputs:
            listed = firing_ids.consumed if arc.does == "take" else read_by_arc if arc.does == "read" else {}
            if arc.name not in listed:
                continue
            place, ids = listed[arc.name]
            tokens.extend(LaunchedToken(arc.name, place, token_id, arc.does) for token_id in ids)
        return tuple(tokens)

    @staticmethod
    def put_back(firing_ids: FiringTokenIds) -> tuple[ArcToken, ...]:
        """The tokens a failed firing took, back in their places: by the arc that took
        them, as the launch listed them."""
        return tuple(
            ArcToken(arc, place, token_id)
            for arc, (place, ids) in firing_ids.consumed.items()
            for token_id in ids
        )

    @staticmethod
    def _record_launched(net: Net, transition: Transition, firing_ids: FiringTokenIds,
                        read_by_arc: dict[ArgumentName, tuple[PlaceKey, list[int]]]) -> None:
        """A firing launched as it was chosen: counted reserved and launched, and in
        flight, with the tokens it took and read (``FiringTokenIds.tokens``); its
        ``Launched`` made where the net is observed, to be told once the launch is done
        (``tell_reserved_or_launched``)."""
        if firing_ids.firing is None:
            return
        FiringCounts._count(net, transition.name, "reserved")
        FiringCounts._count(net, transition.name, "launched")
        net._flights[firing_ids.firing] = (transition.name, firing_ids.priority)
        firing_ids.tokens = NetEvents.launched_tokens(transition, firing_ids, read_by_arc)
        if not NetEvents.observed(net):
            return
        assert firing_ids.launched_at is not None, "a firing with an id has its launch time"
        firing_ids.to_tell = Launched(
            firing=firing_ids.firing,
            transition=transition.name,
            launched_at=firing_ids.launched_at,
            tokens=firing_ids.tokens,
            due_at=firing_ids.due_at,
            deadline_at=firing_ids.deadline_at,
            left_behind=firing_ids.left_behind,
            room_reserved=firing_ids.room_reserved,
            times=firing_ids.times,
        )

    @staticmethod
    def _record_reserved(net: Net, transition: Transition, firing_ids: FiringTokenIds,
                         read_by_arc: dict[ArgumentName, tuple[PlaceKey, list[int]]]) -> None:
        """A firing reserved: counted, with the tokens it took and read
        (``FiringTokenIds.tokens``); its ``Reserved`` made where the net is observed,
        to be told once the reservation is done (``tell_reserved_or_launched``). It is
        not in flight, so its priority holds nothing back until its launch."""
        if firing_ids.firing is None:
            return
        FiringCounts._count(net, transition.name, "reserved")
        firing_ids.tokens = NetEvents.launched_tokens(transition, firing_ids, read_by_arc)
        if not NetEvents.observed(net):
            return
        assert firing_ids.reserved_at is not None, "a firing with an id has its reservation time"
        firing_ids.to_tell = Reserved(
            firing=firing_ids.firing,
            transition=transition.name,
            reserved_at=firing_ids.reserved_at,
            tokens=firing_ids.tokens,
            due_at=firing_ids.due_at,
            left_behind=firing_ids.left_behind,
            room_reserved=firing_ids.room_reserved,
            times=firing_ids.times,
        )

    @staticmethod
    def _record_launch(net: Net, transition: Transition, firing_ids: FiringTokenIds) -> None:
        """A reserved firing launched: counted, and in flight, its priority holding
        lower transitions back from now (``Firable``); its ``Launched``, which tells no
        tokens since its ``Reserved`` told them, made where the net is observed, to be
        told once the launch is done (``tell_reserved_or_launched``)."""
        if firing_ids.firing is None:
            return
        FiringCounts._count(net, transition.name, "launched")
        net._flights[firing_ids.firing] = (transition.name, firing_ids.priority)
        if not NetEvents.observed(net):
            return
        assert firing_ids.launched_at is not None, "a firing launched has its launch time"
        firing_ids.to_tell = Launched(
            firing=firing_ids.firing,
            transition=transition.name,
            launched_at=firing_ids.launched_at,
            tokens=None,
            launch_value=firing_ids.launch_value,
            due_at=firing_ids.due_at,
            deadline_at=firing_ids.deadline_at,
        )

    @staticmethod
    def tell_reserved_or_launched(net: Net, firing_ids: FiringTokenIds) -> Optional[Exception]:
        """Tell the firing's ``Reserved`` or ``Launched``, once the reservation or the
        launch is done: its tokens taken, what it reads held and, for a launch,
        ``in_flight`` naming it. Returns what an observer attached
        with ``stop_on_failure`` raised, the first with a note for each other, for the
        caller to raise once the launch is whole: no observer stops the firing.
        The event is in the record either way."""
        event, firing_ids.to_tell = firing_ids.to_tell, None
        if event is None:
            return None
        NetEvents.keep(net, event)
        raised: list[Exception] = []
        token = _TELLING.set(raised)
        try:
            NetEvents.call(net, event)
        finally:
            _TELLING.reset(token)
        if not raised:
            return None
        first = raised[0]
        for other in raised[1:]:
            first.add_note(f"petritype: another observer raised too: {type(other).__name__}: {other}")
        return first

    @staticmethod
    def _record_landed(
        net: Net,
        transition_name: TransitionName,
        firing_ids: FiringTokenIds,
        duration_ms: float,
    ) -> None:
        """A firing landed: counted and named in ``net.last_landed``, what it read
        free (``HeldTokens._let_go``), and, where the net is observed, what it wrote
        into the nets it took (``BodyWrites``), the inner events its body caused
        (``NestedNets``), then its ``Landed``. Every event goes into its record
        before any observer is called, so an observer that raises leaves no record
        short."""
        if firing_ids.firing is None:
            return
        FiringCounts._count(net, transition_name, "landed")
        net._flights.pop(firing_ids.firing, None)
        _Writers.field(net, "last_landed", transition_name)
        HeldTokens._let_go(net, firing_ids)
        written, firing_ids.write_events = firing_ids.write_events, []
        for inner, event in written:
            NetEvents.keep(inner, event)
        if not NetEvents.observed(net):
            for inner, event in written:
                NetEvents.call(inner, event)
            return
        if NetEvents.keeping(net):
            NestedNets.drain(net)
        landed = Landed(
            firing=firing_ids.firing,
            transition=transition_name,
            produced=tuple(firing_ids.produced),
            duration_ms=duration_ms,
            note=firing_ids.note,
        )
        NetEvents.keep(net, landed)
        for inner, event in written:
            NetEvents.call(inner, event)
        NetEvents.call(net, landed)

    @staticmethod
    def _record_failed(
        net: Net,
        transition_name: TransitionName,
        firing_ids: FiringTokenIds,
        exception: BaseException,
        kind: Literal["body", "result", "timed_out", "deadline_passed", "cancelled"],
    ) -> None:
        """A firing failed: counted, what it read free (``HeldTokens._let_go``), and,
        where the net is observed, the inner events its body caused, then its
        ``Failed``, saying whether its function still runs, abandoned. A failed firing
        deposits nothing and writes nothing."""
        if firing_ids.firing is None:
            return
        FiringCounts._count(net, transition_name, "failed")
        net._flights.pop(firing_ids.firing, None)
        HeldTokens._let_go(net, firing_ids)
        firing_ids.to_tell = None
        firing_ids.write_events = []
        if not NetEvents.observed(net):
            return
        if NetEvents.keeping(net):
            NestedNets.drain(net)
        NetEvents.tell(net, _Refusals.keep_on(Failed(
            firing=firing_ids.firing,
            transition=transition_name,
            kind=kind,
            error=f"{type(exception).__name__}: {exception}",
            put_back=NetEvents.put_back(firing_ids),
            abandoned=HeldTokens.keeps(firing_ids),
        ), exception))


class NetParams:
    """Functions over a net's parameters (``Net.params``)."""

    @staticmethod
    def set(net: Net, name: str, value: Any) -> None:
        """Set a declared parameter and record ``ParamChanged(name)``. A name
        the net did not declare at construction is a ``KeyError``: parameters are
        part of what a net is, not a free store. A body of the net around a net,
        holding it, is refused with ``HeldByBodyError`` (``EncapsulatedNets``), and a
        value of another kind than the parameter's with ``TypeError`` (``_kept_kind``)."""
        if name not in net.params:
            raise KeyError(f"the net declares no parameter {name!r}")
        EncapsulatedNets.ensure_controls(net, f"setting parameter {name!r}")
        value = NetParams._kept_kind(net, name, value)
        _Writers.set_param(net, name, value)
        Retries.reasked(net, name)
        NetEvents.changed(net)
        if NetEvents.observed(net):
            NetEvents.tell(net, ParamChanged(name))

    @staticmethod
    def _kept_kind(net: Net, name: str, value: Any) -> Any:
        """``value`` as the declared parameter ``name`` of ``net`` takes it, or
        ``TypeError`` naming the parameter, its kind and the kind given. A parameter
        keeps the kind its factory declares (``_declare``), or else the kind it was
        built with: a string, a whole number, true or false, or a number with a
        fraction takes only that kind, a whole number serving, as a number with a
        fraction, for the last; another type takes only that type; ``None`` serves
        where declared, and a parameter built as ``None`` with no declared kind takes
        any value. A build checks a parameter's value only where a filter compares a
        key with it, and admits there only a value of the key's kind, so it refuses
        nothing this does not."""
        kind, nothing = net._param_kinds[name]
        if _of_param_kind(value, kind, nothing):
            return value
        if kind is float and type(value) is int:
            return float(value)
        has = _param_kind_words(kind) + (" or None" if nothing else "")
        raise TypeError(
            f"parameter {name!r} is {has}, and was given {_param_kind_words(type(value))}: a parameter keeps the "
            f"kind it was declared or built with"
        )

    @staticmethod
    def _declare(net: Net, factory: Callable) -> None:
        """``factory`` built ``net``: each parameter it annotates takes the annotation
        as its kind (``_kept_kind``), where the annotation is a class, or a class or
        ``None``, and the value the net was built with is of it. Any other annotation,
        a union of several classes, a generic such as ``list[int]``, ``Any`` or one
        that does not evaluate, leaves the kind of the value built with."""
        try:
            signature = inspect.signature(factory, eval_str=True)
        except Exception:  # an annotation that does not evaluate, or no signature to read
            return
        for parameter in signature.parameters.values():
            if parameter.name not in net._param_kinds:
                continue
            declared = _declared_kind(parameter.annotation)
            if declared is not None and (
                _of_param_kind(net.params[parameter.name], *declared)
                or (declared[0] is float and type(net.params[parameter.name]) is int)
            ):
                net._param_kinds[parameter.name] = declared


def _of_param_kind(value: Any, kind: type, nothing: bool) -> bool:
    """Whether ``value`` is of a parameter's kind, ``kind`` and whether ``None``
    serves: exactly one of the four kinds of a key, or else an instance of ``kind``;
    any value for ``NoneType``."""
    if kind is type(None) or (value is None and nothing):
        return True
    return type(value) is kind or (kind not in _KIND_WORDS and isinstance(value, kind))


def _declared_kind(annotation: Any) -> Optional[tuple[type, bool]]:
    """A factory parameter's annotation as a parameter's kind: a class, with
    ``False``, or a class or ``None``, with ``True``; ``None`` for any other."""
    nothing = False
    if get_origin(annotation) in (Union, UnionType):
        members = get_args(annotation)
        others = [member for member in members if member is not type(None)]
        if len(others) != 1 or len(others) == len(members):
            return None
        annotation, nothing = others[0], True
    if not isinstance(annotation, type) or get_origin(annotation) is not None or annotation in (Any, type(None)):
        return None
    return annotation, nothing


def _param_kind_words(kind: type) -> str:
    return _KIND_WORDS.get(kind) or ("None" if kind is type(None) else f"a value of type {kind.__qualname__}")


class _Asked:
    """One question the library is asking (``Questions``): what kind of function it
    called and whose it is, the question around it when one function asks another,
    and the refusal the function met, kept in case the function caught it."""

    __slots__ = ("kind", "owner", "around", "refusal")

    def __init__(self, kind: str, owner: Optional[str], around: Optional["_Asked"]):
        self.kind = kind
        self.owner = owner
        self.around = around
        self.refusal: Optional[Exception] = None

    def words(self) -> str:
        return {
            "guard": f"the guard of transition {self.owner!r}",
            "priority": f"the priority of transition {self.owner!r}",
            "timing": f"the timing of transition {self.owner!r}",
            "deadline": f"the net-time deadline of transition {self.owner!r}",
            "keys": f"a key function of place {self.owner!r}",
            "filter": f"the filter {self.owner!r}",
            "selector": "the transition selector",
            "placement": f"the placement function of transition {self.owner!r}",
            "control": f"the function of control {self.owner!r}",
        }[self.kind]


class Questions:
    """Functions of the rule that a question changes no net.

    The library calls seven kinds of function of the net author's to decide what
    fires and when: a transition's ``guard``, ``priority``, ``timing`` and net-time
    ``deadline``, a place's key functions (``keys``), a designer's ``filter`` and a
    ``transition_selector``. A deadline that fails fails its firing. Each answers a
    question. So does a control's function as a press asks it (``control``), which
    reads the net and gives a command. A transition's
    ``placement_function`` is no question: it runs with the body, in
    flight, and reads no net either (``ResultsByArc.placed``), but it is asked
    through ``ask`` as ``"placement"``, so that it is refused the same. While one runs, the
    library's own functions refuse every change to every net with
    ``ReadOnlyError``: a put or a take (``NestedNets.put``, ``NestedNets.take``),
    setting a parameter (``NetParams.set``, ``NestedNets.set_param``) and loading a
    marking or a saved form (``NetJson.import_marking``, ``NetJson.load_into``). On
    the function's own net or any other, exposed or encapsulated, at a port or anywhere
    else, a net the function built itself included.

    Two reasons. A drawing shows a guard as a condition and a key as a label, so a
    write from one is a change the drawing does not show. And the library asks
    between binding a firing and making it: a token moved meanwhile is one the
    binding may already have promised to a firing.

    The refusal is raised to the function and, when the function catches it, raised
    again when the function returns (``ask``), so whatever asked fails: a
    sequential step, a concurrent sweep, a query, a runner's request, or, for a
    placement function, the firing, as for a body that raised. A body that
    asked (a query's key function, say) fails its firing as for any refusal it meets.

    Reading is not restricted: a guard and a priority read the tokens they are
    handed and the nets they carry (``NestedNets.can_fire``, ``Query``). A place's
    tokens, ``params`` and ``switched_off`` are read-only to them as to everyone; a
    change made inside a token object is not caught.

    A question is handed the tokens themselves, never copies as a body is
    (``Copies``): questions are asked far more often than a body runs. Changing a
    token in one is bad practice and at the designer's own risk; a frozen token
    type rules it out."""

    @staticmethod
    def ask(kind: str, owner: Optional[str], function: Callable, /, *arguments: Any, **keywords: Any) -> Any:
        """Call ``function`` with ``arguments`` and ``keywords`` as a question of
        ``kind`` (``"guard"``, ``"priority"``, ``"timing"``, ``"deadline"``, ``"keys"``,
        ``"filter"``, ``"selector"``, ``"placement"``, ``"control"``) that belongs to
        ``owner``, a transition's or a place's name, a filter's or a control's label, and
        return its answer. A refusal the
        function met and caught is raised when it returns. An answer that is an
        awaitable, from an async function hidden behind a synchronous wrapper, is an
        error of the function, ``TypeError``, its coroutine closed: never an answer. An
        placement function's is judged as its firing lands
        (``ResultsByArc.placed``)."""
        asked = _Asked(kind, owner, _ASKED.get())
        token = _ASKED.set(asked)
        try:
            answer = function(*arguments, **keywords)
        finally:
            _ASKED.reset(token)
        if asked.refusal is not None:
            raise asked.refusal
        if kind != "placement":
            hidden = AsyncFunctions.hidden(answer)
            if hidden is not None:
                raise TypeError(
                    f"{Questions.whose(kind, owner)} answered with {hidden}. It answers at once and cannot be async: "
                    f"give it a plain function that returns its answer"
                )
        return answer

    @staticmethod
    def whose(kind: str, owner: Optional[str]) -> str:
        """The function asked a question of ``kind`` for ``owner``, in words."""
        if kind in ("guard", "priority", "timing"):
            return f"the {kind} of transition {owner!r}"
        if kind == "deadline":
            return f"the net-time deadline of transition {owner!r}"
        if kind == "wait":
            return f"the wait between tries of transition {owner!r}"
        if kind == "keys":
            return f"a key function of place {owner!r}"
        if kind == "control":
            return f"the function of control {owner!r}"
        return f"the {kind} {owner!r}" if owner is not None else f"the {kind}"

    @staticmethod
    def ensure_none_asked(net: "Net", act: str) -> None:
        """Refuse ``act`` on the net with ``ReadOnlyError`` while a question is being
        asked in this context. The refusal is kept on the question and on every
        question around it, and on the holds of a body that is running, so that
        each fails even if the error is caught on the way."""
        asked = _ASKED.get()
        if asked is None:
            return
        why = {"control": _CONTROL_ASKED_WHY, "placement": _PLACEMENT_WHY}.get(asked.kind)
        refusal = _Refusals.read_only(asked.words(), net, act, why)
        while asked is not None:
            if asked.refusal is None:
                asked.refusal = refusal
            asked = asked.around
        active = _ACTIVE_FIRING_IDS.get()
        if active is not None and active.held:
            if active.refusal is None:
                active.refusal = refusal
            for hold in active.held:
                if hold.refusal is None:
                    hold.refusal = refusal
        raise refusal


@dataclass(eq=False)
class BodyHold:
    """One body's hold on a net it was handed (``EncapsulatedNets``).
    A launch sets one on every net carried by a token it hands a body, by an arc that
    takes or reads; the firing releases it
    when the body returns, or when the firing ends otherwise. ``NestedNets.subnet_scope``
    on a held net sets one on the subnet for the block's time. Passive state.

    ``controls`` is the before-record of what a body could still change in the net
    behind the library's back (``EncapsulatedNets.record``). ``refusal`` is the
    first refusal or difference found while the hold
    stood, which fails the firing when the body returns, even if the body caught the
    error. ``reaches`` is what the arc that handed the net over names, by place: the
    places the body may change, the ports of an encapsulated net, any place of an
    exposed one (``EncapsulatedNets.ensure_tokens``), each with its ``Reach``.
    ``does`` is what that arc does: ``"take"``, whose body's
    writes land with its firing (``BodyWrites``), ``"read"``, whose body writes
    nothing, or ``""`` for a subnet lent by ``subnet_scope``. ``transition`` is the
    transition whose firing holds the net, which a refusal names, ``""`` for a subnet
    lent by ``subnet_scope``, and ``arc`` the arc that handed it over, ``""`` likewise."""

    net: "Net"
    controls: tuple
    refusal: Optional[Exception] = None
    reaches: Mapping[str, Reach] = field(default_factory=dict)
    does: str = ""
    transition: str = ""
    arc: str = ""


class EncapsulatedNets:
    """Functions of the rule on encapsulated nets.
    Every net is **encapsulated** unless its definition declares it
    ``exposed`` (``Net.is_encapsulated``), at the top level as anywhere else.

    **Outside** a net: a body, guard or key function of a transition of the net
    around it, by any arc; the program and its drivers; the runner's requests.
    **Inside** it: its own transitions' bodies, guards and keys, the handlers of its
    own controls (a ``press``, ``apply_control``) as the program or a viewer presses
    them, the tokens its definition starts it with, and the engine's own moves (a
    firing's inputs and outputs, a failed firing's restore, a deep step's inner
    firings).

    - **A body's own tree.** A body changes no net of the tree its own net is in,
      that net, every net around it and every net inside any of those, nor of the
      tree of a body whose call launched its firing, but the nets a token its firing
      took carries, where what it writes lands with the firing (``BodyWrites``). Each
      act below that changes a net is refused it with ``ReadOnlyError`` before any
      other rule judges it (``ensure_body_may_change``), and its firing fails. Nor
      does it read such a net but those a token its firing took or read carries: a
      reading is refused with ``NotCarriedError`` (``ensure_body_may_read``), and its
      firing fails. So the rules below judge a body's acts on a net it holds, and on
      a net of another tree: one it built, or one no place holds.
    - **Tokens.** From outside an encapsulated net, putting, taking or replacing tokens is
      allowed at its ports and refused at any other place with ``EncapsulatedNetError``
      (``ensure_tokens``): ``NestedNets.put`` and ``NestedNets.take``, the runtime's
      ``Extend`` and ``SetTokens``, and the runner's ``inject``. A write at
      ``Port(subnet place, port)`` is a write to a place of the net around the
      subnet, judged by that net's rule: an encapsulated net refuses it, since a port of a
      subnet place is never one of its own ports, and an exposed one lets it land at
      the subnet's port. An exposed net lets every write land but a body's: a body
      that took the token that carries a net writes only the places its arc names
      in ``reaches``, ports of an encapsulated net, any place of an exposed one: at any
      other it is refused with ``UndeclaredReachError``. A body writes only in the net its own token
      carries: no place of a net inside it, a net a token there
      carries or a subnet, at any depth, exposed or not, and by any route (the net
      itself, ``subnet_scope``, a port pair): it is refused, ``deeper``; what goes
      deeper is put at a place of the carried net and moved on by a transition of
      that net. The program, its drivers and the runner write
      any port of a net that is inside no encapsulated net. A body that builds a new net
      has made a net no hold covers, so it writes any of its ports.
    - **The nets inside an encapsulated net**. An encapsulated net shields
      what is inside it: the program, its drivers and the runner write no place of
      a net inside an encapsulated net, a subnet of it or a net one of its tokens carries,
      at any depth, at a port or not (``EncapsulatedNetError``, its ``around`` the encapsulated
      net), and so is a body at such a net of another tree. So the drawing of an
      encapsulated net shows every way a token comes into it from outside, and nothing
      reaches a subnet past the route the net draws. Such
      a write lands when every net around its net is declared exposed, the net's own
      rule allowing it; or the outer net is given a port and a transition that
      carries the token in. Loading a marking or a saved form into a net inside an
      encapsulated net is refused likewise, since it writes every place of it: the net
      around is loaded as a whole. The knobs of a net inside stay with the
      program. Which net a net is inside is ``Containment``'s to say.
    - **Knobs and firing by name.** Setting a parameter, a transition's switch or
      keywords, and firing by name (``Fire``) stay with the program, its drivers and
      the runner. A body of the net around a net, while it
      holds the net, is refused them with ``HeldByBodyError`` (``ensure_controls``),
      on an encapsulated net and on one declared exposed alike: ``exposed`` exposes the places, not
      the knobs; and so is a body on a net inside one it holds. A net whose state a
      body changes gives the change to a transition of its own, or leaves it to the
      program. While a body holds a net the program is refused them too, until the
      firing lands: a change made meanwhile would be found as the body's own.
    - **Events, cursor and controls**. A body is refused, on a
      net it holds or a net inside one, with ``HeldByBodyError``
      (``ensure_not_by_its_holder``): draining its events, which the net around
      gathers as the firing lands; moving its tie-break cursor without firing it
      (``default_transition_selector`` called directly, ``forget_cursors``); and a
      control of it, pressed or applied (``apply_control``, a ``by_control``
      command). The program, its drivers, the runner and a viewer keep all three.
      While a body holds the net, the program is refused a press of its controls
      too, until the firing lands, as its knobs (``ensure_press``).
    - **Stepping.** A body fires or steps no net of its tree, and none it took or
      read with its token, nor a net inside one (``ensure_not_driven``): a carried
      net fires on its own turn. It reads a net it holds, and steps a net it built.
    - **A body that read a token** writes nothing in the nets it carries, nor in a net
      inside one, exposed or encapsulated (``ensure_not_read``), and
      a body that took it writes there as its firing lands (``BodyWrites``).
    - **Questions.** A guard, a priority, a timing, a key function, a transition
      selector and a placement function change no net at all, at a port or anywhere
      else, whichever side of it they are on: each of the three checks here refuses
      them first, with ``ReadOnlyError`` (``Questions``).
    - **Whole-state acts** (``import_marking``, ``NetJson.load_into`` and
      ``restore``, a duplicate, saving) reach every place. Loading is the program's: a
      body is refused loading a marking or a saved form into a net it holds or a net
      inside one, exposed or encapsulated, with ``HeldByBodyError`` (``ensure_whole_state``),
      and so is the program while a body holds the net. Everyone is refused a load
      while a firing is reserved or in flight in the net or a net inside it, or of
      the net around it at its ports (``firing_in_flight``).
      Saving, duplicating and restoring into a new net stay allowed to a body, on a
      net it may read.
    - **Who is failed.** A refusal a running body meets fails its firing when the
      body returns, also when the body caught the error: kept on the firing for a
      change to its tree or a reading of it (``FiringTokenIds.refusal``), and on its holds (``note``). A
      body that holds no net and catches a refusal on a net of another tree is not
      failed for it. One the program meets is the program's alone: no body that
      holds the net is failed for it.

    **The before-and-after check.** A body holds the live net. Its places' tokens,
    its parameters and its switches are read-only to it, as to a program, but it can
    still change a parameter's value in place (a list appended to), a place's
    stepping rule by assigning it, and a transition by putting another in the net's
    list. So each hold records these (``record``), and the firing fails when the body
    returns if they differ (``settle``). Each move of the net's own while the hold
    stands compares first and records afresh after (``moving``), so that the net's
    own firings count as its own. The record keeps the plain dicts, lists, tuples
    and sets in a parameter or a keyword, to any depth, so an edit of one in place is
    seen; any other object it keeps by reference (``_KnobRecords``). A change made
    inside a token object, or inside such an object, is not seen."""

    @staticmethod
    def inside_a_net_the_running_body_holds(net: Net) -> bool:
        """Whether the net is inside a net that the body running in this context
        holds: carried by a token in one of its places, or the subnet of one of its
        subnet places, at any depth. False when no body is running. Walked only when
        a body writes a net it does not hold itself."""
        active = _ACTIVE_FIRING_IDS.get()
        return active is not None and any(EncapsulatedNets._within(hold.net, net) for hold in active.held)

    @staticmethod
    def _within(outer: Net, net: Net) -> bool:
        """Whether ``net`` is inside ``outer``, at any depth."""
        for place in outer.places:
            if isinstance(place, SubnetPlace):
                inner = [place.subnet]
            elif place.nested:
                inner = []
                for token in place.tokens:
                    if NestedNets.holds_nets(token):
                        try:
                            inner.extend(NestedNets.of(token).values())
                        except TypeError:
                            pass
            else:
                continue
            if any(net_inside is net or EncapsulatedNets._within(net_inside, net) for net_inside in inner):
                return True
        return False

    @staticmethod
    def holding(net: Net) -> Optional[BodyHold]:
        """The hold under which the body running in this context reaches the net:
        its hold on the net itself, else its hold on a net the
        net is inside; ``None`` when no body runs or it holds neither."""
        active = _ACTIVE_FIRING_IDS.get()
        if active is None or not active.held:
            return None
        for hold in active.held:
            if hold.net is net:
                return hold
        return next((hold for hold in active.held if EncapsulatedNets._within(hold.net, net)), None)

    @staticmethod
    def ensure_body_may_change(net: Net, act: str) -> None:
        """Refuse with ``ReadOnlyError`` ``act``, a change to the net, by the body
        running in this context. Every act the rules here judge asks this first; a
        reading asks ``ensure_body_may_read``.

        - A body whose firing has ended without landing (``FiringTokenIds.ended``)
          changes no net: a function the engine abandoned (``AbandonedFunctions``) runs
          on after its firing failed, timed out or was cancelled, and what it wrote was
          to land with that firing.
        - A body changes no net of the tree its own net is in, nor of the tree of a
          body whose call launched its firing (``in_its_tree``), unless it reaches the
          net through a hold of its own: a net a token its firing took or read
          carries, or a net inside one, which the rules on holds judge. The refusal
          fails the firing as it lands, also when the body caught it."""
        active = _ACTIVE_FIRING_IDS.get()
        if active is None:
            return
        if active.ended:
            raise _Refusals.read_only(
                "a body whose firing has ended", net, act,
                why="a body changes no net once its firing has failed, timed out or was cancelled: what it writes "
                    "was to land with its firing, which will not land.",
            )
        if not EncapsulatedNets.in_its_tree(net, active) or EncapsulatedNets.holding(net) is not None:
            return
        refusal = _Refusals.read_only(f"the body of transition {active.transition!r}", net, act, why=_TREE_WHY)
        if active.refusal is None:
            active.refusal = refusal
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def ensure_body_may_read(nets: Union[Net, Iterable[Net]], act: str) -> None:
        """Refuse with ``NotCarriedError`` ``act``, a reading of ``nets``, by the body
        running in this context. Each reading the library offers as a function or a
        method calls this itself, first, before it works anything out or keeps
        anything: what is judged is who called that function.

        A body reads no net of the tree its own net is in, nor of the tree of a body
        whose call launched its firing (``in_its_tree``), but a net it reaches through
        a hold of its own: a net a token its firing took or read carries, or a net
        inside one. A body whose firing has ended without landing holds nothing. The
        refusal fails the firing as it lands, also when the body caught it, as a
        change's does (``ensure_body_may_change``).

        A placement function reads no net at all, wherever it runs, a net
        it was handed in what the body returned or one it built included
        (``ResultsByArc.placed``): the refusal is kept on it, as a change's is
        (``Questions.ensure_none_asked``), so its firing fails also when it caught it.

        Only a call from outside the library is judged, the body's own: a reading the
        library makes as it serves that call, and one by a question it asks
        (``Questions``), are not. Python cannot judge a plain attribute
        (``net.places``), nor a thread the body starts itself, which carries no record
        of its firing."""
        active = _ACTIVE_FIRING_IDS.get()
        asked = _ASKED.get()
        placing = asked is not None and asked.kind == "placement"
        if not placing and (active is None or asked is not None):
            return
        caller = sys._getframemodulename(2) or ""
        if caller == "petritype" or caller.startswith("petritype."):
            return
        if asked is not None:
            for net in (nets,) if isinstance(nets, Net) else nets:
                refusal = _Refusals.not_carried(asked.words(), net, act, _PLACEMENT_WHY)
                around: Optional[_Asked] = asked
                while around is not None:
                    if around.refusal is None:
                        around.refusal = refusal
                    around = around.around
                raise refusal
            return
        assert active is not None
        for net in (nets,) if isinstance(nets, Net) else nets:
            if not EncapsulatedNets.in_its_tree(net, active) or EncapsulatedNets.holding(net) is not None:
                continue
            asked = "a body whose firing has ended" if active.ended else f"the body of transition {active.transition!r}"
            refusal = _Refusals.not_carried(asked, net, act)
            if not active.ended:
                if active.refusal is None:
                    active.refusal = refusal
                EncapsulatedNets.note(net, refusal)
            raise refusal

    @staticmethod
    def in_its_tree(net: Net, firing_ids: "FiringTokenIds") -> bool:
        """Whether ``net`` is in the tree of the net the firing is in, or of the net of
        a firing whose body launched it, at any remove (``FiringTokenIds.within``):
        whether they have one outermost net (``Containment.outermost``). A net in no
        place, one a body built say, is in a tree of its own."""
        root = Containment.outermost(net)
        firing: Optional[FiringTokenIds] = firing_ids
        while firing is not None:
            if firing.net is not None and Containment.outermost(firing.net) is root:
                return True
            firing = firing.within
        return False

    @staticmethod
    def ensure_not_driven(net: Net, act: str, *, landing: bool = False) -> None:
        """Refuse with ``HeldByBodyError`` a running body's firing or step of a net
        it took or read with its token, or of a net inside one: a
        carried net fires on its own turn, so a failed firing leaves nothing behind
        in it. A body still steps a net it built, and is refused any other net of its
        tree first (``ensure_body_may_change``). Anyone else's is refused while that
        firing holds the net (``ensure_not_held_still``); a call ``landing`` only,
        a wait or a catch-up, not while a subnet is held still at a port."""
        EncapsulatedNets.ensure_body_may_change(net, act)
        hold = EncapsulatedNets.holding(net)
        if hold is not None and hold.does in ("take", "read"):
            refusal = _Refusals.held_by_body(
                net, act, "body" if hold.net is net else "inside", why=_DRIVEN_WHY,
            )
            EncapsulatedNets.note(net, refusal)
            raise refusal
        EncapsulatedNets.ensure_not_held_still(net, act, landing=landing)

    @staticmethod
    def ensure_not_held_still(net: Net, act: str, *, landing: bool = False) -> None:
        """Refuse with ``HeldByBodyError`` ``act`` on a net a firing holds
        (``HeldTokens.held_still``): a write or a run by the program, its drivers or a
        body other than that firing's. The refusal names every firing that holds it.
        Then, unless the act only lands what has returned (``landing``), refuse it with
        ``SubnetHeldError`` on a subnet held still at a port, or a net inside one
        (``ensure_not_held_at_a_port``)."""
        found = HeldTokens.held_still(net)
        if found is not None:
            who, why = found
            refusal = _Refusals.held_by_body(net, act, "other", why=why, who=who)
            EncapsulatedNets.note(net, refusal)
            raise refusal
        if not landing:
            EncapsulatedNets.ensure_not_held_at_a_port(net, act)

    @staticmethod
    def held_at_a_port(net: Net) -> Optional[tuple[str, str, bool, bool]]:
        """What holds ``net`` still from outside at a port, or ``None``: a firing,
        reserved or in flight, of the net around a subnet with an arc other than an
        inhibitor arc on one of its ports (``NestedNets.held_subnets``), where that
        subnet is ``net`` or a net it is inside, at any depth, the nearest first. The
        subnet place, the first such transition, whether its firing is only reserved,
        and whether ``net`` is inside the subnet rather than the subnet itself."""
        inner, seen = net, {id(net)}
        while True:
            inside = inner._inside
            outer = None if inside is None else _NETS_BY_ID.get(inside[0])
            if inside is None or outer is None or id(outer) in seen:
                return None
            place = outer.place_named(inside[1])
            if isinstance(place, SubnetPlace):
                if place.subnet is not inner:
                    return None
                holder = NestedNets.held_subnets(outer).get(place.name)
                if holder is not None:
                    return place.name, holder, holder not in outer.in_flight, inner is not net
            elif not (isinstance(place, Place) and place.nested):
                return None
            seen.add(id(outer))
            inner = outer

    @staticmethod
    def ensure_not_held_at_a_port(net: Net, act: str, place: Optional[PlaceKey] = None) -> None:
        """Refuse with ``SubnetHeldError`` ``act`` from outside on a subnet, or a net
        inside one at any depth, while a firing of the net around the subnet, reserved
        or in flight, has an arc other than an inhibitor arc on one of its ports
        (``held_at_a_port``): it fires nothing and nothing from outside changes it
        until that firing ends. With ``place`` a ``Port`` pair of ``net``, a write
        there is judged by the subnet of that pair alone. A firing's arcs, and a body's
        writes into a net its firing holds (``ensure_tokens``), never come here."""
        if isinstance(place, Port):
            holder = NestedNets.held_subnets(net).get(place.place)
            if holder is None:
                return
            found: Optional[tuple[str, str, bool, bool]] = (place.place, holder, holder not in net.in_flight, False)
        else:
            found = EncapsulatedNets.held_at_a_port(net)
        if found is None:
            return
        subnet_place, transition, reserved, inside = found
        refusal = _Refusals.subnet_held(net, act, subnet_place, transition, reserved, inside)
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def ensure_not_read(net: Net, act: str) -> None:
        """Refuse with ``HeldByBodyError`` a running body's write into a net it only
        read with its token, or into a net inside one, exposed or encapsulated:
        a body that reads a token reads its net."""
        hold = EncapsulatedNets.holding(net)
        if hold is None or hold.does != "read":
            return
        refusal = _Refusals.held_by_body(
            net, act, "body" if hold.net is net else "inside", why=_READ_WHY,
        )
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def standing(net: Net) -> Optional[str]:
        """How an act on the net meets the holds bodies have: ``"body"`` when the
        body running in this context holds the net; ``"inside"`` when it holds a net
        this net is inside; ``"other"`` when some other body holds the net now (the
        caller is the program, or a body that does not hold it); ``None`` when no
        hold bears on it."""
        active = _ACTIVE_FIRING_IDS.get()
        if active is not None:
            if any(hold.net is net for hold in active.held):
                return "body"
            if EncapsulatedNets.inside_a_net_the_running_body_holds(net):
                return "inside"
        return "other" if net._holds else None

    @staticmethod
    def ensure_whole_state(net: Net, act: str) -> None:
        """Refuse with ``HeldByBodyError`` a whole-state act (loading a marking or a
        saved form) on a net a body holds now, or, by a running body, on a net inside
        one it holds: such an act replaces the tokens of every place, the ports no
        arc names among them. It is the program's and the runner's, between
        firings: one made while a body holds the net would be found as that body's
        own edit when it returns, and anyone else's is refused on a net inside one a
        firing holds, at any depth (``ensure_not_held_still``). Refuse it too, from
        everyone, while a firing is reserved or in flight in the net or in a net
        inside it, at any depth (``firing_in_flight``), and with ``SubnetHeldError``
        while one of the net around a subnet it is or is inside is, on one of the
        subnet's ports (``ensure_not_held_still``): the landing would deposit into the marking loaded or
        into a net the load replaced, and a cancellation put its tokens back there;
        the program cancels first. Refuse with
        ``EncapsulatedNetError`` the same act on a net inside an encapsulated net, by the
        program, the runner or a body that does not hold it: the net around it is
        loaded as a whole instead, or declared exposed."""
        Questions.ensure_none_asked(net, act)
        EncapsulatedNets.ensure_body_may_change(net, act)
        holder = EncapsulatedNets.standing(net)
        if holder is not None:
            refusal = _Refusals.held_by_body(net, act, holder, whole_state=True)
            EncapsulatedNets.note(net, refusal)
            raise refusal
        EncapsulatedNets.ensure_not_held_still(net, act)
        flight = EncapsulatedNets.firing_in_flight(net)
        if flight is not None:
            who, reserved = flight
            refusal = _Refusals.held_by_body(
                net, act, "in_flight", whole_state=True, who=who, why=_RESERVED_LOAD_WHY if reserved else None,
            )
            EncapsulatedNets.note(net, refusal)
            raise refusal
        # No body holds the net. An encapsulated net around it shields it from a load as
        # from a put: the load writes every place of it.
        active = _ACTIVE_FIRING_IDS.get()
        held = () if active is None else tuple(hold.net for hold in active.held)
        around = Containment.encapsulated_around(net, held)
        if around is not None:
            refusal = _Refusals.encapsulated_net(net, None, act, around=around)
            EncapsulatedNets.note(net, refusal)
            raise refusal

    @staticmethod
    def firing_in_flight(net: Net) -> Optional[tuple[str, bool]]:
        """A firing reserved or in flight that a load of the net would land under, in
        words, and whether it is reserved; or ``None``: one of the net's own; one in a
        net inside it, at any depth: of a subnet, which a load fills, or of a net a
        token carries, which a load replaces, so that its firing would land in a net
        in no tree. (A firing of the net around a subnet on one of its ports holds the
        subnet still, refused first: ``ensure_not_held_at_a_port``.) The net's own first, then its
        subnets level by level, each with the nets its tokens carry, in the order of
        their places. In a net, a firing in flight is named before a reservation,
        each said to be what it is: in flight until it lands, or reserved, which ends
        at its launch or a cancel."""
        def first(net: Net) -> Optional[tuple[str, bool]]:
            if net.in_flight:
                return next((t.name for t in net.transitions if t.name in net.in_flight), min(net.in_flight)), False
            reserved = {flight.transition.name for flight in net._live.values() if flight.reserved}
            if reserved:
                return next(t.name for t in net.transitions if t.name in reserved), True
            return None

        def state(reserved: bool, where: Net, transition: str) -> str:
            return Retries.waiting_words(where, transition) if reserved else "is in flight until it lands"

        found = first(net)
        if found is not None:
            return f"a firing of its transition {found[0]!r} {state(found[1], net, found[0])}", found[1]
        # Each net to look into, with the subnet place of ``net`` it is inside, if any.
        levels: list[tuple[Optional[str], Net]] = [(None, net)]
        while levels:
            within, current = levels.pop(0)
            for place in current.places:
                if isinstance(place, SubnetPlace):
                    named = place.name if within is None else within
                    found = first(place.subnet)
                    if found is not None:
                        return (
                            f"a firing of transition {found[0]!r} inside subnet place {named!r} {state(found[1], place.subnet, found[0])}",
                            found[1],
                        )
                    levels.append((named, place.subnet))
                elif place.nested:
                    words = EncapsulatedNets._carried_firing(place, within)
                    if words is not None:
                        return words
        return None

    @staticmethod
    def _carried_firing(place: Place, within: Optional[str]) -> Optional[tuple[str, bool]]:
        """The first firing reserved or in flight in a net a token of ``place``
        carries, at any depth (``NetClocks._first_firing``), in words naming the token
        and its place, inside the subnet place ``within`` where it is in a subnet, and
        whether it is reserved; or ``None``. Tokens oldest first."""
        for token_id, token in zip(place._token_ids, place.tokens):
            for carried in Containment.carried(token):
                found = NetClocks._first_firing(carried)
                if found is None:
                    continue
                where, transition, reserved = found
                label = _Refusals.library_words(EncapsulatedNets.label(where))[0]
                inside = "" if where is carried else (
                    f", a net inside {_Refusals.library_words(EncapsulatedNets.label(carried))[0]}"
                )
                at = f"place {place.name!r}" + ("" if within is None else f" inside subnet place {within!r}")
                state = Retries.waiting_words(where, transition) if reserved else "is in flight"
                until = "" if reserved else ", until it lands"
                return (
                    f"a firing of transition {transition!r} {state} in {label}{inside}, which token {token_id} at {at} "
                    f"carries{until}",
                    reserved,
                )
        return None

    @staticmethod
    def label(net: Net) -> str:
        """The net as a refusal names it: its template, or ``#`` and its ``net_id``."""
        return net.template if net.template is not None else f"#{net.net_id}"

    @staticmethod
    def note(net: Net, refusal: Exception) -> None:
        """Keep ``refusal`` for the firing whose body met it, so that the firing
        fails when the body returns even if the body caught the error: on that
        firing's holds on ``net``, or, when it holds no hold on this
        net (the net is inside one it holds), on all its holds. A refusal met by the
        program, outside any running body, is the program's alone and is kept on no
        hold: a body that holds the net is not failed for it. The firing keeps the
        first it met (``FiringTokenIds.refusal``), whichever hold it is kept on."""
        active = _ACTIVE_FIRING_IDS.get()
        if active is None:
            return
        scoped = [hold for hold in active.held if hold.net is net] or active.held
        if scoped and active.refusal is None:
            active.refusal = refusal
        for hold in scoped:
            if hold.refusal is None:
                hold.refusal = refusal

    @staticmethod
    def ensure_tokens(net: Net, place: PlaceKey, act: str) -> None:
        """Refuse with ``EncapsulatedNetError`` a write from outside at ``place`` of an
        encapsulated net, unless it is one of the net's ports; a ``Port`` pair is never
        one. Called after the place is known to exist.

        At a port, a write by a running body that holds the net is refused with
        ``UndeclaredReachError`` unless the arc that handed it the net names the
        port in its ``reaches``, and so at any place of an exposed net held by an
        arc that takes: what an arc declares is every place its body may change.
        The body is the one running in this context (``_ACTIVE_FIRING_IDS``), and
        its holds on this net carry their arcs' reaches. A body writes only in the
        net its own token carries: a write into a net inside it,
        a net one of its tokens carries or one of its subnets, at any depth and by
        any route (a ``Port`` pair included), is refused at any place, exposed or
        encapsulated (``deeper``); what goes deeper is put at a place of the carried
        net and moved on by a transition of that net. A body's write into any other
        net of its own tree is refused before all of these (``ensure_body_may_change``).
        A write by the program, a driver or the runner, and one by a body to a net of
        another tree (one it built, say), is judged by the nets' own rules.

        A body that only read the token that carries the net, or a net it is
        inside, writes nothing there, at a port or anywhere else, exposed or
        encapsulated (``ensure_not_read``). Anyone else's write the
        rules let land is refused while a firing reads or has that token
        (``ensure_not_held_still``)."""
        if _ASKED.get() is not None:
            Questions.ensure_none_asked(net, f"{act} at {_place_words(place)}")
        EncapsulatedNets.ensure_body_may_change(net, f"{act} at {_place_words(place)}")
        EncapsulatedNets.ensure_not_read(net, f"{act} at {_place_words(place)}")
        holder = EncapsulatedNets.standing(net)
        if holder == "inside" or (holder == "body" and isinstance(place, Port)):
            inner, inner_place = (net, place) if holder == "inside" else (net.subnet(place.place), place.port)
            refusal = _Refusals.encapsulated_net(inner if inner is not None else net, inner_place, act, deeper=True)
            EncapsulatedNets.note(net, refusal)
            raise refusal
        EncapsulatedNets._ensure_by_its_own_rule(net, place, act, holder)
        if holder == "body":
            return  # the body's arc handed it this net: its reach is the arc's, judged above
        # The net's own rule lets the write land, and every net around it must too:
        # for the program and the runner, and for a body that does not hold the
        # net, up to a net it does hold, whose own side the body is on.
        active = _ACTIVE_FIRING_IDS.get()
        held = () if active is None else tuple(hold.net for hold in active.held)
        around = Containment.encapsulated_around(net, held)
        if around is not None:
            refusal = _Refusals.encapsulated_net(net, place, act, around=around)
            EncapsulatedNets.note(net, refusal)
            raise refusal
        # The rules on the nets let it land, but not while a firing holds the net still,
        # nor at the port of a subnet a firing of this net holds still.
        EncapsulatedNets.ensure_not_held_still(net, f"{act} at {_place_words(place)}")
        EncapsulatedNets.ensure_not_held_at_a_port(net, f"{act} at {_place_words(place)}", place)

    @staticmethod
    def _ensure_by_its_own_rule(
        net: Net, place: PlaceKey, act: str, holder: Optional[str],
    ) -> None:
        """``ensure_tokens`` for the net alone, whatever nets are around it;
        ``holder`` is how the write stands to the holds on the net (``standing``),
        never a body's write into a net inside one it holds, refused before. A body
        that took the token that carries the net changes only the places its arc
        reaches, exposed net or encapsulated (``_ensure_reached``); an encapsulated net
        only at its ports."""
        if not isinstance(place, Port):
            node = net.place_named(place)
            if not isinstance(node, Place):
                return
            if net.is_encapsulated and not node.port:
                refusal = _Refusals.encapsulated_net(net, place, act)
                EncapsulatedNets.note(net, refusal)
                raise refusal
            if holder == "body":
                EncapsulatedNets._ensure_reached(net, place, act, taking=not net.is_encapsulated)
            return
        if not net.is_encapsulated:
            return
        refusal = _Refusals.encapsulated_net(net, place, act)
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def _ensure_reached(net: Net, place: str, act: str, taking: bool) -> None:
        """Refuse with ``UndeclaredReachError`` ``act`` at ``place`` of ``net`` by the
        running body, which holds the net, unless a hold of it on the net names the
        place in its reach; with ``taking``, for an exposed net, unless too no hold of
        the body on the net is one an arc that takes set, a subnet's lent by
        ``subnet_scope`` say, which the rules on such a net judge. The body holds the
        net (``standing``), so it has a hold on it."""
        active = _ACTIVE_FIRING_IDS.get()
        holds = [hold for hold in active.held if hold.net is net] if active is not None else []
        if taking:
            holds = [hold for hold in holds if hold.does == "take"]
            if not holds:
                return
        if any(place in hold.reaches for hold in holds):
            return
        hold = next((each for each in holds if each.does == "take"), holds[0])
        refusal = _Refusals.undeclared_reach(net, place, act, hold.transition, hold.arc)
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def ensure_controls(net: Net, act: str) -> None:
        """Refuse with ``HeldByBodyError`` a knob or a firing by name on a net that a
        body holds now, exposed or encapsulated, or, by a running body, on a net inside one
        it holds; and, by anyone else, on a net inside one a firing holds, at any depth,
        as a write there is (``ensure_not_held_still``). A body is refused it on any other
        net of its own tree first (``ensure_body_may_change``)."""
        Questions.ensure_none_asked(net, act)
        EncapsulatedNets.ensure_body_may_change(net, act)
        holder = EncapsulatedNets.standing(net)
        if holder is None:
            EncapsulatedNets.ensure_not_held_still(net, act)
            return
        refusal = _Refusals.held_by_body(net, act, holder)
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def ensure_not_by_its_holder(net: Net, act: str, why: str) -> None:
        """Refuse with ``HeldByBodyError`` ``act`` by a running body on a net it holds
        or a net inside one: draining its events, moving its
        tie-break cursor without firing it, a control of it. ``why`` says why. The
        program and the runner are not refused, nor is a body on a net of another
        tree; on any other net of its own it is refused first (``ensure_body_may_change``)."""
        if _ACTIVE_FIRING_IDS.get() is None:
            return
        EncapsulatedNets.ensure_body_may_change(net, act)
        holder = EncapsulatedNets.standing(net)
        if holder not in ("body", "inside"):
            return
        refusal = _Refusals.held_by_body(net, act, holder, why=why)
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def ensure_press(net: Net, act: str, why: str) -> None:
        """Refuse with ``HeldByBodyError`` a control of the net, pressed or applied,
        while a body holds the net. A running body is refused it on a net it holds
        or a net inside one, ``why`` saying why (``ensure_not_by_its_holder``). The
        program, its drivers and any other body are refused it while some body
        holds the net, until the firing lands, as they are its
        knobs and a load: what the control did meanwhile would be found as the
        body's own change. That refusal is the program's alone (``note``). A press
        while no body holds the net is the net's own and lands. A question (a guard
        and its kin) is refused it first, with ``ReadOnlyError``, as it is every
        change to a net."""
        Questions.ensure_none_asked(net, act)
        EncapsulatedNets.ensure_not_by_its_holder(net, act, why)
        if not net._holds:
            return
        refusal = _Refusals.held_by_body(
            net, act, "other",
            why="what the control does meanwhile would be found as the body's own change. Press it again once "
                "the firing has landed.",
        )
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def record(net: Net) -> tuple:
        """The before-record of a hold: what a body could still change in the net
        behind the library's back, its parameters' values, the stepping rules of its
        places and each transition's keywords."""
        return (
            _KnobRecords.of(dict(net.params)),
            tuple(getattr(place, "stepping", None) for place in net.places),
            # Each transition's constants, read-only, as themselves (``ReadOnlyConstants``).
            _KnobRecords.of([transition.kwargs for transition in net.transitions]),
        )

    @staticmethod
    def hold(
        net: Net, reaches: Iterable[Reach] = (), does: str = "", transition: str = "", arc: str = "",
    ) -> BodyHold:
        """A new hold on the net, with its before-record, set on the net; ``reaches``
        is what the arc that hands the net over names, ``does`` what it does, ``arc``
        its name, and ``transition`` the transition whose firing holds it."""
        hold = BodyHold(
            net, EncapsulatedNets.record(net), reaches={reach.place: reach for reach in reaches}, does=does,
            transition=transition, arc=arc,
        )
        net._holds.append(hold)
        return hold

    @staticmethod
    def nets_lent(lent: Iterable[tuple[Any, "InputArc"]]) -> list[tuple[Net, "InputArc"]]:
        """The nets carried by the tokens a launch hands a body, each with the arc that
        hands its token over. A token that holds none, or whose
        ``__petritype_nets__`` answers what is no dict of nets (``TypeError``), lends
        none. Asked before any token is removed, so a
        ``__petritype_nets__`` that raises anything else is an error before launch,
        which takes nothing and fails no firing."""
        nets: list[tuple[Net, InputArc]] = []
        for token, arc in lent:
            if not NestedNets.holds_nets(token):
                continue
            try:
                carried = NestedNets.of(token)
            except TypeError:
                continue
            nets.extend((net, arc) for net in carried.values())
        return nets

    @staticmethod
    def lend(firing_ids: "FiringTokenIds", nets: Iterable[tuple[Net, "InputArc"]], transition: str = "") -> None:
        """A launch hands tokens to a body of ``transition``: hold every net they carry
        (``nets_lent``), each with the reach of the arc that hands it over and what
        that arc does."""
        nets = list(nets)
        if not firing_ids.lent:
            firing_ids.lent.extend(nets)
        firing_ids.held.extend(
            EncapsulatedNets.hold(net, arc.reaches, arc.does, transition, arc.name) for net, arc in nets
        )
        firing_ids.reaching.extend((net, arc) for net, arc in nets if arc.does == "take" and arc.reaches)

    @staticmethod
    def release(firing_ids: "FiringTokenIds") -> Optional[Exception]:
        """Release the firing's holds and return the first refusal its body met
        (``FiringTokenIds.refusal``), else the first refusal or difference found on
        a hold, if any; releasing again releases nothing."""
        held, firing_ids.held = firing_ids.held, []
        found = firing_ids.refusal
        for hold in held:
            EncapsulatedNets.unhold(hold)
            if found is None:
                found = hold.refusal or EncapsulatedNets.difference(hold)
        return found

    @staticmethod
    def settle(firing_ids: "FiringTokenIds") -> None:
        """The body returned: release the firing's holds, and raise the first
        refusal or difference, which fails the firing."""
        found = EncapsulatedNets.release(firing_ids)
        if found is not None:
            raise found

    @staticmethod
    def unhold(hold: BodyHold) -> None:
        holds = hold.net._holds
        for index, held in enumerate(holds):
            if held is hold:
                del holds[index]
                return

    @staticmethod
    def difference(hold: BodyHold) -> Optional[Exception]:
        """What changed under the hold since its record, as the refusal it would
        have been: ``HeldByBodyError`` for knobs that differ."""
        if not _KnobRecords.same_controls(hold.controls, EncapsulatedNets.record(hold.net)):
            return _Refusals.held_by_body(
                hold.net, "a change by a body to its parameters' values, stepping rules or keywords",
            )
        return None

    @staticmethod
    @contextmanager
    def moving(net: Net) -> Iterator[None]:
        """Around a move of the net's own (one of its firings, a deep step from it)
        while a body holds it: compare each hold's record first, keeping what a body
        changed as the hold's refusal, and record afresh after, so that what the net
        did itself is its own. Nothing for a net no body holds."""
        if not net._holds:
            yield
            return
        for hold in net._holds:
            if hold.refusal is None:
                hold.refusal = EncapsulatedNets.difference(hold)
        try:
            yield
        finally:
            for hold in net._holds:
                hold.controls = EncapsulatedNets.record(net)

    @staticmethod
    def pass_on(net: Net, subnet: Net) -> list[BodyHold]:
        """``subnet_scope`` on a net a body holds lends the body its subnet: hold
        the subnet for the block's time."""
        return [EncapsulatedNets.hold(subnet)] if net._holds else []

    @staticmethod
    def hand_back(net: Net, holds: list[BodyHold]) -> None:
        """The block of ``subnet_scope`` ended: release the subnet's holds, and keep
        any refusal or difference found there on the holds of the net around it."""
        for hold in holds:
            EncapsulatedNets.unhold(hold)
            found = hold.refusal or EncapsulatedNets.difference(hold)
            if found is not None:
                EncapsulatedNets.note(net, found)


# The containers whose structure a record of a net's knobs keeps: exactly these
# builtin types. A subclass of one, like any other object, is a leaf.
_PLAIN_CONTAINERS = frozenset({dict, list, tuple, set, frozenset})


class _Container:
    """One plain container as a record of a net's knobs keeps it (``_KnobRecords.of``):
    its exact type and its entries. A dict's entries are its (key, record) pairs in
    order and a list's or a tuple's the records of its items; a set's are a copy of
    it and a frozenset's the frozenset itself, members by reference, since a member
    is hashable and a hashable plain container holds no list, dict or set. Passive
    state."""

    __slots__ = ("kind", "entries")

    def __init__(self, kind: type, entries: Any) -> None:
        self.kind = kind
        self.entries = entries


class _KnobRecords:
    """Functions of the record of a net's parameters and keywords that the
    before-and-after check of ``EncapsulatedNets`` compares.

    A plain container (exactly a dict, list, tuple, set or frozenset) is kept as its
    structure, to any depth and round any cycle, so an edit of it in place is found.
    Anything else, a subclass of one of those included, is a leaf, kept by reference
    and never copied, so a change inside it where it lies goes unseen, as inside a
    token. A leaf that is still the same object is the same, so a body that changes
    nothing never differs, whatever its values are; a leaf put in its place is the
    same only if it is equal by ``==``."""

    @staticmethod
    def of(value: Any) -> Any:
        """``value`` as a record keeps it: a plain container as a ``_Container`` of
        the records of what it holds, one met twice (as in a cycle) recorded once,
        and anything else as itself. Walks with a list, not by recursion, so no
        depth is too deep; runs no code of the values."""
        recorded: dict[int, _Container] = {}
        to_fill: list[tuple[_Container, Any]] = []

        def kept(item: Any) -> Any:
            kind = type(item)
            if kind not in _PLAIN_CONTAINERS:
                return item
            if kind is set or kind is frozenset:
                return _Container(kind, item.copy())
            container = recorded.get(id(item))
            if container is None:
                container = recorded[id(item)] = _Container(kind, None)
                to_fill.append((container, item))
            return container

        record = kept(value)
        while to_fill:
            container, item = to_fill.pop()
            if container.kind is dict:
                container.entries = [(key, kept(entry)) for key, entry in list(item.items())]
            else:
                container.entries = [kept(entry) for entry in list(item)]
        return record

    @staticmethod
    def same(before: Any, now: Any) -> bool:
        """Whether two records (``of``) agree: each container of the same type and
        size as its counterpart, with the same keys and the same entry under each,
        the same items in order, or the same members; each leaf the same
        (``same_leaf``). Walks with a list, so no depth is too deep, and compares a
        pair of containers once, so a cycle ends."""
        compared: set[tuple[int, int]] = set()
        to_compare = [(before, now)]
        while to_compare:
            a, b = to_compare.pop()
            if a is b:
                continue
            if type(a) is not _Container or type(b) is not _Container:
                if type(a) is _Container or type(b) is _Container or not _KnobRecords.same_leaf(a, b):
                    return False
                continue
            if (id(a), id(b)) in compared:
                continue
            compared.add((id(a), id(b)))
            if a.kind is not b.kind or len(a.entries) != len(b.entries):
                return False
            if a.kind is dict:
                pairs = _KnobRecords.paired(a.entries, b.entries)
                if pairs is None:
                    return False
                to_compare.extend(pairs)
            elif a.kind is list or a.kind is tuple:
                to_compare.extend(zip(a.entries, b.entries))
            elif not _KnobRecords.same_members(a.entries, b.entries):
                return False
        return True

    @staticmethod
    def same_leaf(a: Any, b: Any) -> bool:
        """The same object, or equal by ``==``; an ``==`` that raises, or whose
        answer has no truth value (as a numpy array's has not), says they differ."""
        if a is b:
            return True
        try:
            return bool(a == b)
        except Exception:
            return False

    @staticmethod
    def paired(before: list, now: list) -> Optional[list[tuple[Any, Any]]]:
        """The entries of two dicts of the same size (their recorded (key, record)
        pairs) paired key by key, or ``None`` if their keys differ. The same key
        objects in the same order pair at once, without ``==``; otherwise each key
        is looked up by value, and a lookup that raises counts as a difference."""
        if all(key_before is key_now for (key_before, _), (key_now, _) in zip(before, now)):
            return [(entry_before, entry_now) for (_, entry_before), (_, entry_now) in zip(before, now)]
        try:
            by_key = dict(now)
            return [(entry, by_key[key]) for key, entry in before]
        except Exception:
            return None

    @staticmethod
    def same_members(before: Any, now: Any) -> bool:
        """Whether two sets or two frozensets of the same size have the same members:
        the very same objects, without ``==``, or else equal as sets."""
        if before is now:
            return True
        members_now = {id(member) for member in now}
        return all(id(member) in members_now for member in before) or _KnobRecords.same_leaf(before, now)

    @staticmethod
    def same_controls(before: tuple, now: tuple) -> bool:
        """Whether two records of a net's knobs (``EncapsulatedNets.record``) agree."""
        params_before, stepping_before, kwargs_before = before
        params_now, stepping_now, kwargs_now = now
        return (
            stepping_before == stepping_now
            and _KnobRecords.same(params_before, params_now) and _KnobRecords.same(kwargs_before, kwargs_now)
        )


@dataclass(frozen=True, eq=False)
class Member:
    """One net in a place of a net, as a deep step of that net comes to it: where
    it is (``step``, one level down from that net), the net, and the stepping rule
    of its place. Passive state, listed by ``NestedNets.members``; where it stands
    holds for the deep step it was listed in, since nothing around it moves until
    something fires and the step ends there."""

    step: PathStep
    net: "Net"
    stepping: Stepping


class NestedNets:
    """Functions over the nets a net holds in its places: the nets carried by
    tokens (nets as tokens) and the subnets of subnet places.

    A token of a place declared ``nested=True`` must be a ``Net`` (its
    one inner net is unnamed, ``""``) or implement ``__petritype_nets__(self) ->
    dict[str, Net]`` naming the nets it holds. A ``SubnetPlace``
    holds one net, its subnet, for the outer net's whole life. The outer net then:

    - runs the inner nets as part of running itself, by one **deep step** at a
      time (``NetOperations.fire`` naming none), in the order the places' stepping
      rules give (below);
    - gathers their events into its own log as ``Nested`` records (``drain``), with
      the path to the net they happened in and the net's stable ``net_id``;
    - lets an outer body reach inside the tokens it holds (``put``, ``take``), at
      the ports of an encapsulated net its arc names in ``reaches`` (``EncapsulatedNets``),
      a body that took the token writing as its firing lands (``BodyWrites``), and
      its arcs reach a subnet's port places, which is the
      only coupling: the one place a net shares is a port, with its own subnet,
      and no inner transition sees the outer net.

    A subnet is one net at its place's position in walk order, under its place's
    rule, and its path step names the place alone, ``PathStep("Level 3")``. While
    a firing of the outer net that touches one of a subnet's ports is in flight
    (launched and not yet landed), the subnet takes no turn (``members``), and
    the program cannot step or change it (``subnet_scope``).

    One deep step of a net fires at most one transition, in that net or anywhere
    below it (PROTOCOL.md §12.3). It tries three bands in this order and stops at
    the first firing, or failure, it comes to:

    1. every net in a place whose rule is ``"inner_first"`` (the default), in walk
       order: a deep step of that net;
    2. the **ring**: the net itself and every net in a place whose rule is
       ``"take_turns"``, in walk order, starting after the member that fired last
       and going round once. The net's own turn is one firing chosen by its own
       selector; any other member's turn is a deep step of that net;
    3. every net in a place whose rule is ``"outer_first"``, in walk order, while
       nothing of the net itself is in flight: a deep step of that net.

    A ``"passive"`` place is in no band: only the program steps its nets. **Walk
    order** is places in declaration order, a place's tokens oldest first, a
    token's nets in their declared order. A member's turn is a
    deep step of its own, so every level follows the rules of its own places, and
    one deep step still fires at most one transition in the whole tree.

    The ring's **cursor** is the member whose turn last fired something, the net's
    own ``net_id`` for its own turn: a ring turn moves it, a failed firing as well
    as one that landed, and a firing in the other two bands leaves it where it
    is. With no cursor (a fresh net, a loaded one, a copy) or one naming a net no
    longer in the ring (its token taken, or moved to a place with another rule),
    the ring starts at the net itself. Each net keeps its own, in memory only.

    A net is quiescent deep when it and every net in its places whose rule is not
    passive are at rest, at every depth: a deep step finds nothing to fire.

    A path is a tuple of ``PathStep`` values, one per level, outermost first, and
    a firing inside an inner net is told as an ``InnerFiring``: the path to the
    net it fired in and the transition's own name.
    """

    @staticmethod
    def of(token: Any) -> dict[str, Net]:
        """The inner nets of ``token`` by name, or ``TypeError`` if it holds none."""
        method = getattr(token, NESTED_NETS_METHOD, None)
        if method is None:
            raise TypeError(
                f"{type(token).__name__} holds no nets: a token of a nested place must be a "
                f"Net or implement {NESTED_NETS_METHOD}()"
            )
        nets = method()
        if not isinstance(nets, dict) or not all(
            isinstance(name, str) and isinstance(net, Net) for name, net in nets.items()
        ):
            raise TypeError(
                f"{type(token).__name__}.{NESTED_NETS_METHOD}() must return a dict of str to Net"
            )
        if _ACTIVE_FIRING_IDS.get() is not None:
            EncapsulatedNets.ensure_body_may_read(nets.values(), "reading the nets a token carries")
        return nets

    @staticmethod
    def ensure_nested_token(token: Any, place: Place) -> None:
        """Raise ``TypeError`` naming the place if ``token`` cannot sit in the nested
        ``place``, and ``ValueError`` where an arc that takes from the place reaches a
        place of a net it carries that has a capacity and declares no most for it
        (``NetCheck.ensure_reaches_declare_room``): every way a net arrives in a place
        asks this, but the initial marking and a load, which ask that check
        themselves."""
        try:
            NestedNets.of(token)
        except TypeError as error:
            raise TypeError(f"Place {place.name!r} is nested but its token cannot hold nets: {error}") from error
        NetCheck.ensure_reaches_declare_room(token, place)

    @staticmethod
    def any_nested(net: Net) -> bool:
        """Whether a place of this net holds nets: a nested place or a subnet place."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the nets inside it")
        return any(isinstance(place, SubnetPlace) or place.nested for place in net.places)

    @staticmethod
    def holds_nets_in(place: Union[Place, "SubnetPlace"]) -> bool:
        """Whether ``place`` holds nets, so has a stepping rule: a subnet place, or
        a place whose tokens carry nets."""
        return isinstance(place, SubnetPlace) or place.nested

    @staticmethod
    def walk(net: Net) -> Iterator[tuple[PathStep, Net]]:
        """Yield ``(step, inner)`` for every inner net one level down, in walk order
        (places in declaration order, a place's tokens oldest first, a token's nets
        in their declared order, a subnet place's subnet as one net at its place's
        position), passive places included. The step is as the marking stands now.
        The nets of tokens in a subnet's ports are the subnet's, one level further
        down."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the nets inside it")
        for place in net.places:
            if isinstance(place, SubnetPlace):
                yield PathStep(place.name), place.subnet
                continue
            if not place.nested:
                continue
            for token_id, token in zip(list(place._token_ids), list(place.tokens)):
                for name, inner in NestedNets.of(token).items():
                    yield PathStep(place.name, token_id, name), inner

    @staticmethod
    def drain(net: Net) -> None:
        """Gather the undrained events of every inner net into this net's log,
        each wrapped as ``Nested`` with the path to the net it happened in. An
        inner net's own ``Nested`` records (from nets inside it) are re-based onto
        the longer path, so there is one wrapper whatever the depth. Called by
        ``drain_events``, before a firing is recorded and after each inner
        firing, so inner events land in the outer log in the order they happened."""
        if not net._lifting_below:
            return
        net._lifting_below = False
        for step, inner in NestedNets.walk(net):
            NestedNets.lift(net, step, inner)

    @staticmethod
    def lift(net: Net, step: PathStep, inner: Net) -> None:
        """Gather the undrained events of ``inner``, the net one level inside ``net``
        at ``step``, and of the nets inside it, into ``net``'s log, as ``drain`` does
        for each net it walks: for a net no walk finds too, one whose token a landing
        firing took (``CancelsReserved``)."""
        if not inner._lifting and not inner._lifting_below:
            return
        for event in inner._gathered_events():
            if isinstance(event, Nested):
                event = Nested((step, *event.path), event.nested_id, event.event)
            else:
                event = Nested((step,), inner.net_id, event)
            NetEvents.keep(net, event)

    @staticmethod
    def resolve(net: Net, path: Sequence[PathStep]) -> Net:
        """The inner net at ``path`` (steps as ``walk`` yields them), or
        ``LookupError`` naming the step that failed."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the nets inside it")
        current = net
        for step in path:
            if not isinstance(step, PathStep):
                raise LookupError(f"a path is a sequence of PathStep values, not {step!r}")
            place = current.place_named(step.place)
            if step.is_subnet:
                if step.net is not None:
                    raise LookupError(f"a step that names a net names a token: {step!r}")
                if not isinstance(place, SubnetPlace):
                    raise LookupError(f"no subnet place {step.place!r}")
                current = place.subnet
                continue
            if not isinstance(place, Place) or not place.nested:
                raise LookupError(f"no nested place {step.place!r}")
            try:
                index = list(place._token_ids).index(step.token)
            except ValueError:
                raise LookupError(f"no token {step.token} in {step.place!r}") from None
            nets = NestedNets.of(place.tokens[index])
            if step.net not in nets:
                raise LookupError(f"token {step.token} in {step.place!r} holds no net named {step.net!r}")
            current = nets[step.net]
        return current

    @staticmethod
    def find(net: Net, net_id: int) -> Optional[tuple[tuple[PathStep, ...], Net]]:
        """``(path, inner)`` for the inner net with this ``net_id``, at any depth, or
        ``None``; the path is as the marking stands now."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the nets inside it")
        for step, inner in NestedNets.walk(net):
            if inner.net_id == net_id:
                return (step,), inner
            found = NestedNets.find(inner, net_id)
            if found is not None:
                return (step, *found[0]), found[1]
        return None

    # --- deep stepping (the stepping rule of each place) ---

    @staticmethod
    def members(net: Net) -> list[Member]:
        """Every net in a place of this net that deep stepping enters, in walk
        order, each with its place's rule: a passive place's nets are left out,
        and so are the nets of a token a firing of this net holds (``HeldTokens``),
        which no inner firing may touch meanwhile, and the subnet of a subnet place
        one of whose ports a transition of this net with a firing reserved or in
        flight has an arc on, other than an inhibitor arc (``held_subnets``): until
        that firing ends, the subnet takes no turn."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the nets inside it")
        rules = {
            place.name: place.stepping for place in net.places if NestedNets.holds_nets_in(place)
        }
        held = {pair for _transition, firing_ids in net._reading for pair in HeldTokens.holds(firing_ids)}
        still = NestedNets.held_subnets(net)
        return [
            Member(step, inner, rules[step.place])
            for step, inner in NestedNets.walk(net)
            if rules[step.place] != "passive" and (step.place, step.token) not in held and step.place not in still
        ]

    @staticmethod
    def held_subnets(net: Net) -> dict[str, str]:
        """The subnet places held still by a firing reserved or in flight: for each
        subnet place one of whose ports a transition with such a firing has an arc
        on (input or output, of any kind but an inhibitor arc, which holds nothing),
        the first such transition in declaration order with a firing in flight, else
        the first with one reserved."""
        EncapsulatedNets.ensure_body_may_read(net, "reading who holds its subnets")
        in_flight = net.in_flight
        reserved = {flight.transition.name for flight in net._live.values() if flight.reserved}
        if not in_flight and not reserved:
            return {}
        touching: dict[str, set[str]] = {}
        for transition in net.transitions:
            if transition.name not in in_flight and transition.name not in reserved:
                continue
            for arc in (*transition.inputs, *transition.outputs):
                if isinstance(arc.place, Port) and getattr(arc, "does", None) != "inhibit":
                    touching.setdefault(arc.place.place, set()).add(transition.name)
        held: dict[str, str] = {}
        for live in (in_flight, reserved):
            for transition in net.transitions:
                if transition.name not in live:
                    continue
                for place, names in touching.items():
                    if transition.name in names:
                        held.setdefault(place, transition.name)
        return held

    @staticmethod
    def in_passive(net: Net, within: Net) -> bool:
        """Whether ``net`` sits inside a ``"passive"`` place of ``within`` at any
        depth, so that a run on ``within`` launches nothing in ``net``."""
        inner, seen = net, {id(net)}
        while inner is not within:
            inside = inner._inside
            outer = None if inside is None else _NETS_BY_ID.get(inside[0])
            if inside is None or outer is None or id(outer) in seen:
                return False
            place = outer.place_named(inside[1])
            if place is not None and NestedNets.holds_nets_in(place) and place.stepping == "passive":
                return True
            seen.add(id(outer))
            inner = outer
        return False

    @staticmethod
    def turns(
        net: Net, part: Literal["ahead", "behind"],
    ) -> list[Member]:
        """The members whose turn falls in one part of this net's round, in the
        order they are tried. ``"ahead"`` are the turns before the net's own: the
        inner-first members, then the ring's members after the cursor.
        ``"behind"`` are the turns after it: the rest of the ring, then the
        outer-first members, offered only while nothing of this net is in flight
        (until a body out here lands, this net may still have something to fire).

        The ring is this net and its take-turns members in walk order, entered
        after the cursor: after this net, every take-turns member comes before its
        own turn; after the member at ``k``, those after ``k`` come before it and
        those up to ``k`` after it; with no cursor, or one that names no member,
        all of them come after it."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the turns of its round")
        members = NestedNets.members(net)
        ring = [member for member in members if member.stepping == "take_turns"]
        cursor = net._ring_cursor
        if cursor == net.net_id:
            start = 0
        else:
            start = next((at + 1 for at, member in enumerate(ring) if member.net.net_id == cursor), len(ring))
        if part == "ahead":
            return [member for member in members if member.stepping == "inner_first"] + ring[start:]
        later = [member for member in members if member.stepping == "outer_first"] if not net.in_flight else []
        return ring[:start] + later

    @staticmethod
    def took_own_turn(net: Net) -> None:
        """This net took its own turn in its ring: the next round starts after it.
        Its own choice counts as the turn, whatever comes of the firing."""
        net._ring_cursor = net.net_id

    @staticmethod
    def took_turn(net: Net, member: Member) -> None:
        """``member`` of this net took its turn and fired, or failed: the ring's
        cursor moves to it if it is in the ring, and stays where it is for a
        member of the other two bands."""
        if member.stepping == "take_turns":
            net._ring_cursor = member.net.net_id

    @staticmethod
    async def take_turn(net: Net, part: Literal["ahead", "behind"]) -> Optional[InnerFiring]:
        """One firing among the turns of one part of this net's round (``turns``),
        never one of this net's own transitions: the first member whose deep step
        launches, its body run and the firing landed within the call
        (``NetOperations.fire``). Its events are drained into this net's log, the
        ring's cursor moves as ``took_turn`` says, and the firing is returned as an
        ``InnerFiring``; it is counted, and named in ``last_landed``, by the net it
        happened in alone (``FiringCounts``). A failed firing raises its
        ``TransitionFailedError``. ``None`` when no member of that part has anything to
        fire. Refused as a ``step`` is (``EncapsulatedNets.ensure_not_driven``)."""
        from petritype.core.firings import Launching, inner_firing
        EncapsulatedNets.ensure_not_driven(net, "a turn")
        handle = await Launching.turn(net, part, BodyThreads.of_net(net), land=True)
        if handle is None:
            return None
        outcome = handle.outcome
        if outcome is not None and not outcome.landed and outcome.error is not None:
            raise outcome.error
        found = inner_firing(handle)
        assert isinstance(found, InnerFiring)
        return found

    @staticmethod
    def below(step: PathStep, fired: Union[TransitionName, InnerFiring]) -> InnerFiring:
        """What a deep step of the net at ``step`` fired, as the net above it tells
        it: one step longer."""
        if isinstance(fired, InnerFiring):
            return InnerFiring((step, *fired.path), fired.transition)
        return InnerFiring((step,), fired)

    @staticmethod
    def can_fire(net: Net) -> bool:
        """Whether one of this net's own transitions can fire now: is enabled, and due
        if it is timed (``TimedTransitions``), read from what the net keeps
        (``KeptAnswers``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading whether it can fire")
        return NestedNets._can_fire(net, reserving=True)

    @staticmethod
    def _can_fire(net: Net, reserving: bool) -> bool:
        """``can_fire``. Without ``reserving``, a transition that waits for its launch
        is passed over, since its firing would be reserved and not launched: the
        question a run's fuse asks."""
        KeptAnswers.begin(net)
        maps = NetOperations.maps(net)
        held: Optional[Mapping[int, AbstractSet[int]]] = None
        for transition in net.transitions:
            if not reserving and transition.waits_for_launch:
                continue
            kept = net._kept.get(transition.name)
            if held is None and (kept is None or not KeptAnswers._holds(net, kept)):
                held = HeldTokens.by_place(net, maps[0])
            if KeptAnswers.answer(net, transition, maps, held).binding is not None:
                if transition.timing is not None and not TimedTransitions.due_now(net, transition):
                    continue  # waits out its delay
                return True
        return False

    @staticmethod
    def any_enabled(
        net: Net,
        part: Optional[Literal["ahead", "behind"]] = None,
    ) -> bool:
        """Whether a net that deep stepping enters below this one, at any depth, has
        a transition that can fire now (passive places left out); with ``part``,
        only the members of that part of this net's round (``turns``) and the
        nets below them."""
        EncapsulatedNets.ensure_body_may_read(net, "reading whether a net inside it can fire")
        return NestedNets._any_enabled(net, part, reserving=True)

    @staticmethod
    def _any_enabled(net: Net, part: Optional[Literal["ahead", "behind"]], reserving: bool) -> bool:
        """``any_enabled``. Without ``reserving``, a transition that waits for its
        launch is passed over at every depth (``_can_fire``): the question a run's
        fuse asks."""
        members = NestedNets.members(net) if part is None else NestedNets.turns(net, part)
        return any(
            not KeptAnswers.quiet(member.net)
            and (NestedNets._can_fire(member.net, reserving) or NestedNets._any_enabled(member.net, None, reserving))
            for member in members
        )

    # --- reaching inside, for outer bodies ---

    @staticmethod
    def token_place(net: Net, place: PlaceKey) -> Place:
        """The place of ``net`` that holds tokens under ``place``: one
        of its own by name, or a port of one of its subnet places by the pair.
        ``KeyError`` naming it otherwise, a subnet place named alone included,
        since it holds no tokens of its own (``Net.place``)."""
        EncapsulatedNets.ensure_body_may_read(net, f"reading {_place_words(place)}")
        return net.place(place)

    @staticmethod
    def _written_place(net: Net, place: PlaceKey) -> Place:
        """The place of ``net`` a write names (``token_place``). A body's write into
        a net it took with its token that names a place the net lacks is refused as
        its other refusals are: its firing fails, though the body catches the
        ``KeyError``."""
        try:
            return NestedNets.token_place(net, place)
        except KeyError as refusal:
            if BodyWrites.recording(net) is not None:
                EncapsulatedNets.note(net, refusal)
            raise

    @staticmethod
    def put(inner: Net, place_name: PlaceKey, tokens: list) -> list[int]:
        """Append ``tokens`` to a place of a net, an inner net or any other,
        type-checked, with fresh ids, telling ``Added`` for each
        (``TokenIds._put_told``); returns the ids. The program's way to put a token. ``place_name`` may be a
        port of one of the inner net's subnet places, ``Port(...)``: the inner net
        tells the change, naming the pair, and the subnet mints the ids. An encapsulated
        net takes tokens from outside only at its ports: any other place, a port
        pair included, is refused with ``EncapsulatedNetError`` and nothing is put, and a
        body is held to the places its arc reaches (``UndeclaredReachError``, ``EncapsulatedNets``).

        A body's put into a net it took with its token, or a net inside one, is
        checked here and lands with its firing (``BodyWrites``): it
        returns no ids, and a token the firing took is moved in by passing it on,
        ``PassOn(token)``, which nothing else may put. A body that only read the
        token is refused (``EncapsulatedNets.ensure_not_read``), and so is a body's
        put into any other net of its own tree (``ReadOnlyError``)."""
        place = NestedNets._written_place(inner, place_name)
        EncapsulatedNets.ensure_tokens(inner, place_name, "a put")
        firing = BodyWrites.recording(inner)
        bare = [PassingOn.bare(token) for token in tokens]
        if firing is None and any(isinstance(token, PassOn) for token in tokens):
            raise ValueError(
                f"a put of a PassOn at {_place_words(place_name)}: a body passes a token its firing took into a "
                f"port of a net it took with its token, where the put lands with the firing; anywhere else it puts "
                f"a new token"
            )
        for token in bare:
            NetCheck.ensure_resident_token_type_matches_place_type(token, place)
        keys = _KeptKeys.landed(place, bare)
        act = f"a put into {_place_words(place_name)}"
        NetClocks.ensure_may_enter(inner, bare, act)
        if firing is not None:
            BodyWrites.ensure_reached(firing, inner, place_name, place, len(tokens), act)
            BodyWrites.ensure_fits(firing, inner, place_name, place, len(tokens), 0, act)
            BodyWrites.put(firing, inner, place_name, tokens, keys)
            return []
        PlaceLimits.ensure_write(place, place_name, len(tokens), 0, act)
        return TokenIds._put_told(inner, place_name, place, list(tokens), keys)

    @staticmethod
    def take(inner: Net, place_name: PlaceKey, count: int = 1) -> list:
        """Remove and return the ``count`` oldest tokens of a place of a net, an
        inner net or any other, telling ``Removed`` for each
        (``TokenIds._remove_oldest_told``). Fewer than ``count`` present is an error
        (nothing is taken). A port is named by its pair, as for ``put``, and an
        encapsulated net gives tokens up only at its ports, as ``put`` takes them.

        A body's take from a net it took with its token, or a net inside one, hands
        it copies of the tokens at once and removes them as its firing lands
        (``BodyWrites``); a take at a place whose reach entry states no removal, or
        beyond its most, is refused first, whatever the place holds
        (``BodyWrites.ensure_removal_reached``); then a take of more tokens than the
        place holds, as a removal of a token it does not hold; then a take of a token
        a firing of that net reads, reserved or in flight (``HeldTokens.ensure_free``), as anyone's
        is; a second take of a token it removed already is refused, and so is one of a
        token whose net has a firing reserved or in flight, at any depth
        (``NetClocks.ensure_may_leave``), each failing its firing. The place's minimum
        is judged as the firing lands, on the whole of the body's writes there
        (``BodyWrites.planned``). A body that only read the token is refused
        (``EncapsulatedNets.ensure_not_read``). Anyone else's take of a token a firing
        reads is refused (``HeldTokens.ensure_free``), then one below the place's
        minimum, then one of a token whose net has a firing reserved or in flight."""
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError(f"count must be a non-negative integer, got {count!r}")
        place = NestedNets._written_place(inner, place_name)
        EncapsulatedNets.ensure_tokens(inner, place_name, "a take")
        firing = BodyWrites.recording(inner)
        act = f"a take from {_place_words(place_name)}"
        if firing is not None:
            BodyWrites.ensure_removal_reached(firing, inner, place_name, count, act)
        if len(place.tokens) < count:
            held = len(place.tokens)
            refusal = ValueError(f"{place_name!r} holds {held} token{'' if held == 1 else 's'}, not {count}")
            if firing is not None:
                EncapsulatedNets.note(inner, refusal)
            raise refusal
        HeldTokens.ensure_free(inner, place_name, place._token_ids[:count], "a take")
        if firing is not None:
            BodyWrites.ensure_fits(firing, inner, place_name, place, 0, count, act)
            NetClocks.ensure_may_leave(place, place._token_ids[:count], act)
            return BodyWrites.take(firing, inner, place_name, place, count)
        PlaceLimits.ensure_write(place, place_name, 0, count, act)
        NetClocks.ensure_may_leave(place, place._token_ids[:count], act)
        return TokenIds._remove_oldest_told(inner, place_name, place, count)

    @staticmethod
    def remove(inner: Net, place_name: PlaceKey, token_id: int) -> Any:
        """Remove the token ``token_id`` from a place of a net, an inner net or any
        other, telling ``Removed``, and return it: the Rust library's
        ``remove(place, token_id)``. A port is named by its pair, and an encapsulated
        net gives tokens up only at its ports, as for ``take``. ``KeyError`` for a
        token the place does not hold, one a firing took included; a token a firing
        reads, reserved or in flight, stays until that firing lands
        (``HeldTokens.ensure_free``); then the place's minimum; and a token whose net
        has a firing reserved or in flight, at any depth, stays until it has landed or
        is cancelled (``NetClocks.ensure_may_leave``). Nothing changes when it is refused.

        A body's removal from a net it took with its token, or a net inside one,
        hands it a copy of the token at once and removes it as its firing lands, as
        its ``take`` does (``BodyWrites``), and is refused as its ``take`` is, failing
        its firing: what its reach allows first, then a token the place does not hold,
        then one a firing reads."""
        place = NestedNets._written_place(inner, place_name)
        EncapsulatedNets.ensure_tokens(inner, place_name, "a removal")
        firing = BodyWrites.recording(inner)
        act = f"a removal from {_place_words(place_name)}"
        if firing is not None:
            BodyWrites.ensure_removal_reached(firing, inner, place_name, 1, act)
        if token_id not in place._token_ids:
            refusal = KeyError(f"{_place_words(place_name)} holds no token {token_id}")
            if firing is not None:
                EncapsulatedNets.note(inner, refusal)
            raise refusal
        HeldTokens.ensure_free(inner, place_name, [token_id], "a removal")
        if firing is not None:
            BodyWrites.ensure_fits(firing, inner, place_name, place, 0, 1, act)
            NetClocks.ensure_may_leave(place, [token_id], act)
            BodyWrites.remove(firing, inner, place_name, place, [token_id])
            return Copies.handed(place.tokens[place._token_ids.index(token_id)], inner._frozen, firing.memo)
        PlaceLimits.ensure_write(place, place_name, 0, 1, act)
        NetClocks.ensure_may_leave(place, [token_id], act)
        return TokenIds._remove_told(inner, place_name, place, token_id)

    @staticmethod
    def replace(inner: Net, place_name: PlaceKey, token_id: int, token: Any) -> None:
        """Replace the token ``token_id`` of a place of a net, an inner net or any
        other, by ``token``, type-checked, keeping its id and its position among the
        place's tokens, telling ``Mutated``: the Rust library's ``replace(place,
        token_id, value)``. Refused as ``remove`` refuses, and the new token as
        ``put`` refuses one, then the old token as ``remove`` refuses a token whose net
        has a firing reserved or in flight. A body does not replace a token: it takes
        the token and puts a new one, which land with its firing."""
        place = NestedNets._written_place(inner, place_name)
        EncapsulatedNets.ensure_tokens(inner, place_name, "a replacement")
        if BodyWrites.recording(inner) is not None:
            refusal = ValueError(
                f"a replacement at {_place_words(place_name)} by a body: a body changes a token of a net it took by "
                f"taking it and putting a new one, which land with its firing"
            )
            EncapsulatedNets.note(inner, refusal)
            raise refusal
        if isinstance(token, PassOn):
            raise ValueError(f"a replacement by a PassOn at {_place_words(place_name)}: a replacement is a new token")
        NetCheck.ensure_resident_token_type_matches_place_type(token, place)
        keys = _KeptKeys.landed(place, [token])
        if token_id not in place._token_ids:
            raise KeyError(f"{_place_words(place_name)} holds no token {token_id}")
        HeldTokens.ensure_free(inner, place_name, [token_id], "a replacement")
        act = f"a replacement at {_place_words(place_name)}"
        NetClocks.ensure_may_enter(inner, [token], act)
        NetClocks.ensure_may_leave(place, [token_id], act)
        TokenIds._replace_told(inner, place_name, place, token_id, token, keys)

    @staticmethod
    def set_param(inner: Net, name: str, value: Any) -> None:
        """``NetParams.set`` on an inner net: the program's, refused to a body that
        holds the net (``HeldByBodyError``)."""
        NetParams.set(inner, name, value)

    @staticmethod
    @contextmanager
    def subnet_scope(net: Net, place: str) -> Iterator[Net]:
        """``with NestedNets.subnet_scope(world, "Level 3") as level:`` the program's
        way to step or change the subnet of a subnet place: the block gets the
        subnet, and whatever it does there is told by the subnet, its events lifted
        into ``net``'s log as the block ends. Refused with
        ``SubnetHeldError`` while a firing of ``net`` on one of the
        subnet's ports is reserved or in flight, since the subnet is held still until
        it ends, and while ``net`` is itself held still so (``ensure_not_held_at_a_port``);
        ``LookupError`` if ``place`` is no subnet place. ``Net.subnet``
        reads a subnet at any time.

        The block is outside the subnet (``EncapsulatedNets``): an encapsulated subnet takes
        tokens only at its ports, and takes none from the program at all unless
        ``net`` and every net around it is declared exposed, an encapsulated net
        shielding the nets inside it; stepping the subnet and reading it are not
        writes. Called on a net a body holds, the block holds the
        subnet for the body too: the subnet's knobs are the body's to read and not
        to set, and since the subnet is a net inside the one the body holds, it
        takes no token from the body, exposed or not, at its ports or elsewhere
        (``deeper``). What the block did there that the rule refuses fails the body's
        firing when it returns. A body is refused the block on any other net of its
        tree (``EncapsulatedNets.ensure_body_may_change``)."""
        EncapsulatedNets.ensure_body_may_change(net, f"a scope of subnet place {place!r}")
        EncapsulatedNets.ensure_not_held_at_a_port(net, f"a scope of subnet place {place!r}")
        subnet = net.subnet(place)
        if subnet is None:
            raise LookupError(f"{place!r} is no subnet place of the net")
        holder = NestedNets.held_subnets(net).get(place)
        if holder is not None:
            raise SubnetHeldError(place, holder, reserved=holder not in net.in_flight)
        holds = EncapsulatedNets.pass_on(net, subnet)
        try:
            yield subnet
        finally:
            EncapsulatedNets.hand_back(net, holds)
            NestedNets.drain(net)

    @staticmethod
    def token_count(net: Net) -> int:
        """The number of tokens in a net's own places, its ports included; a subnet
        place holds none of its own, and the tokens of its subnet are the subnet's
        to count."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the count of its tokens")
        return sum(len(place.tokens) for place in net.places if isinstance(place, Place))

    @staticmethod
    def holds_nets(token: Any) -> bool:
        """Whether ``token`` is a net or implements the nested-nets protocol."""
        return callable(getattr(token, NESTED_NETS_METHOD, None))

    @staticmethod
    def summary(token: Any, maximum_length: int = 100) -> str:
        """A one-line summary of a nested token for a label: its own fields, with
        each inner net reduced to its name and token count (``Vehicle(name='Bus
        1', kind='Bus', destination=None) ⊂ cabin: 3``), so a renderer can mark
        a token that contains a net without printing the net. A token that is a
        net itself reads ``net: 3``. Cut at ``maximum_length`` with ``...``."""
        nets = NestedNets.of(token)
        EncapsulatedNets.ensure_body_may_read(nets.values(), "reading a summary")
        counts = ", ".join(f"{name or 'net'}: {NestedNets.token_count(inner)}" for name, inner in nets.items())
        if isinstance(token, Net):
            text = counts
        else:
            if isinstance(token, BaseModel):
                fields = ", ".join(
                    f"{name}={value!r}" for name, value in token
                    if not isinstance(value, Net)
                )
                own = f"{type(token).__name__}({fields})"
            else:
                own = type(token).__name__
            text = f"{own} \u2282 {counts}"
        if len(text) > maximum_length:
            text = text[:maximum_length] + "..."
        return text

    @staticmethod
    def duplicate(token: Any) -> Any:
        """A copy of a nested token whose inner nets are new nets: a deep copy,
        which gives every net in it its own ``net_id`` (same markings,
        parameters and switches; nothing shared with the original). The clone of
        a nested token the design asks for, done by copying rather than by
        rebuilding from the template and importing the marking."""
        return deepcopy(token)


class MapPlaceNames:

    @staticmethod
    def to_places(net: Net) -> dict[PlaceKey, Place]:
        """Every place this net's transitions can reach, by its ``PlaceKey``, in
        declaration order: a place of its own under its name, and in a subnet
        place's position each of its ports, in the subnet's order, under
        ``Port(subnet place, port)``. A port's node is the subnet's own place, the
        one list of tokens both nets use; it keeps its own name, so it never
        collides with a place of this net that has the same one. A subnet place
        itself is not listed: it holds no tokens."""
        places: dict[PlaceKey, Place] = {}
        for node in net.places:
            if isinstance(node, Place):
                places[node.name] = node
            elif isinstance(node, SubnetPlace):
                for port in node.ports:
                    places[Port(node.name, port.name)] = port
            else:
                raise ValueError(f"Unexpected node type: {type(node)}")
        return places


class MapTransitionNames:

    @staticmethod
    def to_incoming_arcs(net: Net) -> dict[str, tuple[InputArc, ...]]:
        """Each transition's input arcs that take, in declaration order, by the
        transition's name; a transition with none is not listed."""
        incoming = {}
        for transition in net.transitions:
            taking = tuple(arc for arc in transition.inputs if arc.does == "take")
            if taking:
                incoming[transition.name] = taking
        return incoming

    @staticmethod
    def to_read_arcs(net: Net) -> dict[str, tuple[InputArc, ...]]:
        """Each transition's input arcs that read, read and survey arcs, in
        declaration order, by the transition's name; a transition with none is not
        listed. An inhibitor arc hands over nothing and is not listed: a binding
        asks it of its transition (``NetOperations.bind_stage_1``)."""
        leaving = {}
        for transition in net.transitions:
            arcs = tuple(arc for arc in transition.inputs if arc.does == "read")
            if arcs:
                leaving[transition.name] = arcs
        return leaving


class NetCheck:
    """Functions that do not alter the net."""

    @staticmethod
    def ensure_filters_are_sound(net: Net) -> None:
        """Raise ``ValueError`` for an input arc's filter that cannot be asked of
        its place (``petritype.core.keys.Filtering.unfit``): a standard filter
        naming a key the place does not declare; ``equal``, ``not_equal`` or
        ``one_of`` on a number with a fraction, which is compared by order only;
        an order comparison on true or false; a fixed value, or a parameter's
        value as the net is built with it, not of its key's kind; a parameter the
        net does not have. A designer's filter needs no key, and its name names
        one function in the net, among its filters, guards, priorities, selector,
        timings, net-time deadlines and placement functions: two functions by one name,
        which the wire and a definition could not tell apart, are refused."""
        from petritype.core.keys import Filtering  # the module imports this one

        places = MapPlaceNames.to_places(net)
        designers: dict[str, tuple[Any, str]] = {}
        named = []
        if net.transition_selector is not None:
            named.append((net.transition_selector, "the net's selector"))
        named.extend(
            (transition.priority, f"the priority of transition {transition.name!r}")
            for transition in net.transitions if isinstance(transition.priority, Priority)
        )
        named.extend(
            (transition.timing, f"the timing of transition {transition.name!r}")
            for transition in net.transitions if transition.timing is not None and transition.timing.call is not None
        )
        named.extend(
            (transition.net_time_deadline, f"the net-time deadline of transition {transition.name!r}")
            for transition in net.transitions
            if transition.net_time_deadline is not None and transition.net_time_deadline.call is not None
        )
        named.extend(
            (transition.placement_function, f"the placement function of transition {transition.name!r}")
            for transition in net.transitions if transition.placement_function is not None
        )
        for function, said in named:
            first = designers.setdefault(function.function, (function.call, said))
            if first[0] is not function.call:
                raise ValueError(
                    f"{said} is named {function.function!r}, as a function of {first[1]} is, but is another function; "
                    f"a name names one function in a net, among its filters, guards, priorities, selector, "
                    f"timings and placement functions: name the two apart"
                )
        for transition in net.transitions:
            if isinstance(transition.guard, Guard):
                said = f"the guard of transition {transition.name!r}"
                for part in GuardParts.of(transition.guard):
                    if part.call is None:
                        continue
                    first = designers.setdefault(part.function, (part.call, said))
                    if first[0] is not part.call:
                        raise ValueError(
                            f"{said} is named {part.function!r}, as a function of {first[1]} is, but is another "
                            f"function; a name names one function in a net, among its filters, guards, priorities, "
                            f"selector, timings and placement functions: name the two apart"
                        )
            for arc in transition.inputs:
                if arc.filter is None:
                    continue
                place = places.get(arc.place)
                said = f"input arc {arc.name!r} of transition {transition.name!r}"
                for part in Filtering.parts(arc.filter):
                    if part.call is None:
                        continue
                    first = designers.setdefault(part.function, (part.call, said))
                    if first[0] is not part.call:
                        raise ValueError(
                            f"{said} has a filter named {part.function!r}, as a function of {first[1]} is, but is "
                            f"another function; a name names one function in a net, among its filters, guards, "
                            f"priorities, selector, timings and placement functions: name the two apart"
                        )
                if place is not None:
                    why = Filtering.unfit(arc.filter, place.key_kinds, net.params, _named(arc.place))
                    if why is not None:
                        raise ValueError(f"{said}: {why}")

    @staticmethod
    def ensure_guards_are_sound(net: Net) -> None:
        """Raise ``ValueError`` for a guard its transition cannot ask as declared,
        naming the transition and the guard:

        - a designer's guard asks for an argument that names neither an input arc
          of its transition nor a parameter of the net, or that names an inhibitor
          arc, which hands nothing;
        - a ``same_key`` names an arc that is not an input arc of its transition, an
          inhibitor arc, an arc of a count other than 1 (on a batch transition one
          that declares no list of 1 but a read arc of one token paired with one
          that does, ``_ensure_batch_pairs``), or a key its
          arc's place does not declare; or keys of two kinds, or a key with a
          fraction, which is compared by order only;
        - an arc is paired by ``same_key`` on one arc and pairs another, a chain, or
          is paired on two arcs: the arc declared later of a pair is looked up by
          the earlier arc's token, so it has one such arc and pairs none.

        Two different functions under one name, among the net's filters and guards,
        are refused by ``ensure_filters_are_sound``."""
        places = MapPlaceNames.to_places(net)
        for transition in net.transitions:
            guard = transition.guard
            if not isinstance(guard, Guard):
                continue
            by_name = {arc.name: arc for arc in transition.inputs}
            order = {arc.name: position for position, arc in enumerate(transition.inputs)}
            said = f"the guard of transition {transition.name!r}"
            looked_up: dict[str, str] = {}
            looks_up: set[str] = set()
            for part in GuardParts.of(guard):
                if part.function != "same_key":
                    NetCheck._ensure_asked(part, by_name, net.params, transition, said)
                    continue
                sides = part.arcs or ()
                kinds = []
                for side in sides:
                    arc = by_name.get(side.arc)
                    pairs = f"{said} pairs arc {side.arc!r} by key {side.key!r}"
                    if arc is None:
                        raise ValueError(f"{pairs}, but the transition has no input arc {side.arc!r}")
                    if arc.does not in ("take", "read"):
                        raise ValueError(
                            f"{pairs}, but it is {NetCheck.arc_words(arc)}; same_key pairs arcs that take or read "
                            f"one token"
                            + (", and an inhibitor arc hands none" if arc.does == "inhibit" else "")
                        )
                    if transition.batch:
                        NetCheck._ensure_batch_pairs(arc, sides, by_name, pairs)
                    elif arc.list_of is not None:
                        raise ValueError(
                            f"{pairs}, which declares list_of={arc.list_of!r}; same_key pairs one token with one "
                            f"token, each handed as itself, so neither arc declares list_of. Leave list_of out"
                        )
                    place = places.get(arc.place)
                    if place is None or side.key not in place.key_kinds:
                        raise ValueError(f"{pairs}, which {_named(arc.place)} does not declare")
                    if place.key_kinds[side.key] is float:
                        raise ValueError(
                            f"{pairs}, a number with a fraction on {_named(arc.place)}, which is compared by order "
                            f"only; same_key compares for equality"
                        )
                    kinds.append(place.key_kinds[side.key])
                first, second = (by_name[side.arc] for side in sides)
                if kinds[0] is not kinds[1]:
                    raise ValueError(
                        f"{said} pairs key {sides[0].key!r} of arc {first.name!r}, {_KIND_WORDS[kinds[0]]}, with key "
                        f"{sides[1].key!r} of arc {second.name!r}, {_KIND_WORDS[kinds[1]]}; keys of two kinds are "
                        f"never equal"
                    )
                early, late = sorted((first, second), key=lambda arc: order[arc.name])
                source = looked_up.setdefault(late.name, early.name)
                if source != early.name:
                    raise ValueError(
                        f"{said} pairs arc {late.name!r} on two arcs, {source!r} and {early.name!r}; the arc declared "
                        f"later of a pair is looked up by the token of the one before it, so it is paired on one arc "
                        f"only. Pair the other arc with {source!r} instead"
                    )
                looks_up.add(early.name)
            chained = sorted(set(looked_up) & looks_up, key=lambda name: order[name])
            if chained:
                raise ValueError(
                    f"{said} pairs arc {chained[0]!r} on arc {looked_up[chained[0]]!r} and pairs another arc on it, a "
                    f"chain; the arc declared later of a pair is looked up by the token of the one before it, and "
                    f"pairs none itself. Pair each arc with {looked_up[chained[0]]!r} instead"
                )

    @staticmethod
    def _ensure_batch_pairs(arc: InputArc, sides: Sequence[Any], by_name: Mapping[str, InputArc], pairs: str) -> None:
        """``ValueError`` for ``arc``, which a ``same_key`` of a batch transition
        (``Batches``) pairs, worded after ``pairs``: on a batch transition it pairs an
        arc that takes a list of 1 with another such arc, or with a read arc of one
        token, declaring no list, each time's token with that time's. So two read
        arcs, a list of another number, a read arc that declares a list and an arc of
        all are refused."""
        other = next((by_name.get(side.arc) for side in sides if side.arc != arc.name), None)
        if arc.does == "take" and arc.list_of == 1:
            return
        if (
            arc.does == "read" and arc.list_of is None and other is not None and other.does == "take"
            and other.list_of == 1
        ):
            return
        declares = "no list" if arc.list_of is None else f"list_of={arc.list_of!r}"
        raise ValueError(
            f"{pairs}, which {'reads and ' if arc.does == 'read' else ''}declares {declares}; on a transition that "
            f"fires in batches same_key pairs an arc that takes list_of=1 with another such arc, or with a read arc "
            f"of one token, which declares no list"
        )

    @staticmethod
    def _ensure_asked(part: Guard, by_name: dict[str, InputArc], params: Mapping[str, Any], transition: Transition, said: str) -> None:
        """Raise ``ValueError`` unless every argument of the designer's guard
        ``part`` names an input arc of ``transition`` that hands a token, or a
        parameter of the net."""
        for name in part.asks:
            arc = by_name.get(name)
            asks = f"{said}, {part.function!r}, asks for {name!r}"
            if arc is not None and arc.does == "inhibit":
                raise ValueError(
                    f"{asks}, an inhibitor arc, which hands nothing; a guard is handed the tokens of the arcs that "
                    f"take or read, and the net's parameters"
                )
            if arc is None and name not in params:
                fixed = (
                    "; a keyword the transition fixes for its body is not handed to a guard"
                    if name in (transition.kwargs or {}) else ""
                )
                raise ValueError(
                    f"{asks}, which is neither an input arc of the transition nor a parameter of the net{fixed}"
                )

    @staticmethod
    def ensure_priorities_are_sound(net: Net) -> None:
        """Raise ``ValueError`` for a priority function that asks for what its
        transition cannot hand it, as for a guard (``_ensure_asked``): an argument
        that names neither an input arc of its transition nor a parameter of the net,
        or names an inhibitor arc; and for a timing, a net-time deadline and a selector
        that ask for a parameter the net does not have."""
        for transition in net.transitions:
            priority = transition.priority
            if not isinstance(priority, Priority):
                continue
            by_name = {arc.name: arc for arc in transition.inputs}
            said = f"the priority of transition {transition.name!r}"
            for name in priority.asks:
                arc = by_name.get(name)
                asks = f"{said}, {priority.function!r}, asks for {name!r}"
                if arc is not None and arc.does == "inhibit":
                    raise ValueError(
                        f"{asks}, an inhibitor arc, which hands nothing; a priority is handed the tokens of the arcs "
                        f"that take or read, and the net's parameters"
                    )
                if arc is None and name not in net.params:
                    raise ValueError(
                        f"{asks}, which is neither an input arc of the transition nor a parameter of the net"
                    )
        for transition in net.transitions:
            for timing, what, handed in (
                (transition.timing, "timing", "the instant its transition became enabled"),
                (transition.net_time_deadline, "net-time deadline", "the instant of its firing's launch"),
                (
                    Retries.wait_of(net, transition) if Retries.tries_of(net, transition) > 1 else None,
                    "wait between tries", "the instant its try was found failed and the number of that try",
                ),
            ):
                if timing is None:
                    continue
                for name in timing.asks:
                    if name not in net.params:
                        raise ValueError(
                            f"the {what} of transition {transition.name!r}, {timing.function!r}, asks for {name!r}, "
                            f"which is no parameter of the net; a {what} is handed {handed} and the parameters it names"
                        )
        selector = net.transition_selector
        if selector is not None:
            for name in selector.asks:
                if name not in net.params:
                    raise ValueError(
                        f"the net's selector {selector.function!r} asks for {name!r}, which is no parameter of the net; "
                        f"a selector is handed the names of the transitions it chooses among, then the parameters "
                        f"its other arguments name"
                    )

    @staticmethod
    def hands_a_list(arc: InputArc) -> bool:
        """Whether an input arc hands its body a list rather than one token: it
        declares ``list_of``, a 1 included."""
        return arc.list_of is not None

    @staticmethod
    def ensure_arcs_may_share_their_places(net: Net) -> None:
        """Raise ``ValueError`` for two reset arcs, or two survey arcs, of one
        transition on one place, naming the transition, the place and the two arcs.
        Any other input arcs share a place, each with tokens of its own: the arcs of
        a number choose first, then the reset arc takes what they left, then the
        survey arc reads what is left (``Bindings``), so two of one kind would
        each claim the rest. Reported for the first such arc in declaration order
        and the next of its kind on its place."""
        for transition in net.transitions:
            on_place: dict[tuple[PlaceKey, str], list[InputArc]] = {}
            for arc in transition.inputs:
                if arc.does != "inhibit" and arc.list_of == "all":
                    on_place.setdefault((arc.place, arc.does), []).append(arc)
            for (place, _does), sharing in on_place.items():
                if len(sharing) < 2:
                    continue
                first, second = sharing[:2]
                raise ValueError(
                    f"transition {transition.name!r} has {NetCheck.arc_words(first)} and "
                    f"{NetCheck.arc_words(second)} on {_named(place)}; of one transition on one place at most "
                    f"one arc takes all and one reads all, since each is given all its filter accepts that the "
                    f"arcs before it left. Join the two into one arc whose filter accepts what both would, or split "
                    f"the work between two transitions"
                )

    @staticmethod
    def arc_words(arc: InputArc) -> str:
        """An input arc for a message, by the literature's name for what it does
        and its own: ``reset arc 'orders'``, ``read arc 'unit'``; ``input arc
        'order'`` for an arc that takes a number."""
        every = arc.list_of == "all"
        kind = {
            "take": "reset arc" if every else "input arc",
            "read": "survey arc" if every else "read arc",
            "inhibit": "inhibitor arc",
        }[arc.does]
        return f"{kind} {arc.name!r}"

    @staticmethod
    def ensure_output_arcs_may_share_their_places(net: Net) -> None:
        """Raise ``ValueError`` for two output arcs of one transition into one place,
        a port pair included, that both carry new tokens, or that both pass on one
        input arc, naming the transition, the place and the two arcs: output arcs
        share a place only where each carries something else, so that each token
        lands along one arc."""
        for transition in net.transitions:
            seen: dict[tuple[PlaceKey, Optional[str]], OutputArc] = {}
            for arc in transition.outputs:
                first = seen.setdefault((arc.place, arc.passes_on), arc)
                if first is arc:
                    continue
                if arc.passes_on is None:
                    raise ValueError(
                        f"transition {transition.name!r} has two output arcs to {_named(arc.place)} that carry new "
                        f"tokens, {first.name!r} and {arc.name!r}; of one transition into one place at most one "
                        f"output arc carries new tokens. To put several tokens there, declare one arc with a count, "
                        f"count=2, or a range, at_least=0, at_most=2"
                    )
                raise ValueError(
                    f"transition {transition.name!r} has two output arcs to {_named(arc.place)} that pass on input "
                    f"arc {arc.passes_on!r}, {first.name!r} and {arc.name!r}; of one transition into one place at "
                    f"most one output arc passes on each input arc. Declare one arc with passes_on={arc.passes_on!r}"
                )

    @staticmethod
    def ensure_reaches_are_sound(net: Net) -> None:
        """Raise ``ValueError`` for an input arc whose ``reaches`` is given on a place
        that holds no nets, a place not declared ``nested`` (a port of a subnet place
        by that port's own ``nested``); the message names the arc, its transition and
        its place. Whether a token's net has the places an arc names is not checked,
        since the nets arrive in tokens as the net runs, but a net in the initial
        marking whose place an arc reaches with a capacity and no most is refused
        (``ensure_reaches_declare_room``). What a body writes is checked as it
        writes: a place of a net it took that its arc does not name is refused
        (``EncapsulatedNets.ensure_tokens``)."""
        for transition in net.transitions:
            for arc in transition.inputs:
                if not arc.reaches:
                    continue
                said = f"input arc {arc.name!r} from {_named(arc.place)} to transition {transition.name!r}"
                place = net.place_named(arc.place)
                if not (isinstance(place, Place) and place.nested):
                    raise ValueError(
                        f"the {said} reaches {[reach.place for reach in arc.reaches]}, but its place holds no nets: "
                        f"reaches names places of the nets a nested place's tokens carry"
                    )
                if arc.does == "take" and not all(reach.declares_a_most() for reach in arc.reaches):
                    for token in place.tokens:
                        NetCheck.ensure_reaches_declare_room(token, place, [(arc, transition.name)])

    @staticmethod
    def ensure_cancels_reserved_is_sound(net: Net) -> None:
        """Raise ``ValueError`` for an input arc that declares ``cancels_reserved`` on a
        place that holds no nets, a place not declared ``nested`` (a port of a subnet
        place by that port's own ``nested``), where it could never cancel anything;
        the message names the arc, its transition and its place. A place declared
        ``nested`` counts whatever nets its tokens carry, since they arrive as the
        net runs."""
        for transition in net.transitions:
            for arc in transition.inputs:
                if not arc.cancels_reserved:
                    continue
                place = net.place_named(arc.place)
                if not (isinstance(place, Place) and place.nested):
                    raise ValueError(
                        f"the input arc {arc.name!r} from {_named(arc.place)} to transition {transition.name!r} "
                        f"declares cancels_reserved, but its place holds no nets: it cancels the firings reserved in "
                        f"the nets a nested place's tokens carry. Leave the declaration out, or take from a nested place"
                    )

    @staticmethod
    def ensure_reaches_declare_room(
        token: Any, place: Place, arcs: Optional[Iterable[tuple[InputArc, str]]] = None,
    ) -> None:
        """``ValueError`` for ``token`` arriving in ``place`` where it carries a net
        with a place that has a capacity, and an arc that takes from ``place``
        names that place in its reach and declares no most for it, a number or as
        many as an input arc took: a firing could reserve no room there as it takes
        the token. The message names the arc and the place, and says to declare a
        most. ``arcs`` is each arc that takes from ``place`` with its transition's
        name, worked out from the nets the place belongs to where not given, the net
        around a subnet whose port it is among them (``_arcs_taking_from``). A token
        that carries no net, or no net with a capacity, asks nothing more; a place
        no reach names, or that has no capacity, asks nothing."""
        carried = PlaceLimits._carried(token)
        if not carried or not any(
            isinstance(each, Place) and each.capacity is not None for _name, net in carried for each in net.places
        ):
            return
        for arc, transition in NetCheck._arcs_taking_from(place) if arcs is None else arcs:
            for entry in arc.reaches:
                if entry.declares_a_most():
                    continue
                for _name, net in carried:
                    node = PlaceLimits._own_place(net, entry.place)
                    if node is None or node.capacity is None:
                        continue
                    raise ValueError(
                        f"a token that carries net {EncapsulatedNets.label(net)!r} arriving in "
                        f"{_place_words(place.name)} is refused: input arc {arc.name!r} of transition "
                        f"{transition!r} takes from there and reaches {_place_words(entry.place)} of that net, which "
                        f"has a capacity of {node.capacity}, and declares no most for it, so a firing could reserve "
                        f"no room there as it takes the token. Declare a most on the reach, "
                        f"Arcs.reach({entry.place!r}, at_most=n), or as many as an input arc took, "
                        f"at_most=Arcs.as_many_as(\"arc\")"
                    )

    @staticmethod
    def _arcs_taking_from(place: Place) -> list[tuple[InputArc, str]]:
        """The arcs that take from ``place`` and declare a reach, each with its
        transition's name: those of the net the place belongs to, and, for a port of
        a subnet, those of the net around its subnet place that name it by the pair.
        None for a place that belongs to no net."""
        owner = None if place._net is None else _NETS_BY_ID.get(place._net)
        if owner is None:
            return []
        keys: list[tuple[Net, PlaceKey]] = [(owner, place.name)]
        if place.port and owner._inside is not None:
            outer = _NETS_BY_ID.get(owner._inside[0])
            if outer is not None and outer is not owner:
                outer._ensure_caches()
                holder = outer._places_by_name.get(owner._inside[1])
                if isinstance(holder, SubnetPlace) and holder.subnet is owner:
                    keys.append((outer, Port(owner._inside[1], place.name)))
        return [
            (arc, transition.name)
            for net, key in keys for transition in net.transitions for arc in transition.inputs
            if arc.does == "take" and arc.reaches and arc.place == key
        ]

    @staticmethod
    def requires_presence(arc: InputArc) -> bool:
        """Whether an input arc holds its transition back until its place has a
        token: true for every arc but one of ``list_of="all"`` with no least, which
        accepts an empty place, and an inhibitor arc, which waits for fewer."""
        return arc.does != "inhibit" and (arc.list_of != "all" or arc.at_least > 0)

    @staticmethod
    def inhibits(arc: InputArc, place: Place, params: Mapping[str, Any]) -> bool:
        """Whether an inhibitor arc holds its transition back now: its place holds
        ``count`` tokens or more that its filter accepts. Every token in the place
        is counted, those a firing of the transition would take or read among
        them, since the arc is asked of the marking before the firing; a token out
        with a firing in flight is not in its place."""
        threshold = Arcs.weight(arc)
        assert threshold != "all", "an inhibitor arc's count is a number"
        if arc.filter is None:
            return len(place.tokens) >= threshold
        from petritype.core.keys import Filtering, Keys  # the module imports this one

        found = 0
        for index, token in enumerate(place.tokens):
            if Filtering.keeps(arc.filter, place, token, params, Keys.kept_at(place, index, token)):
                found += 1
                if found >= threshold:
                    return True
        return False

    @staticmethod
    def argument_takes_every_token(argument_type: Any, place_type: Any) -> bool:
        """Whether an argument annotated ``argument_type`` is ``list[T]`` for a place
        of ``T``, the annotation that agrees with ``list_of``."""
        return get_origin(argument_type) is list and CompareTypes.between_annotations_where_one_maybe_in_list(
            annotation_not_in_list=place_type,
            annotation_maybe_in_list=argument_type,
        )

    @staticmethod
    def ensure_placement_asks_for_the_result_alone(transition: Transition) -> None:
        """Raise ``TypeError`` for a placement function of ``transition``
        that asks for more than what the body returned, or cannot take it: it is
        handed that and nothing else, as its one argument, by position
        (``ResultsByArc.placed``). Each argument it has asks for something, as
        a guard's does, one with a default too, so it has exactly one, which can be
        given by position. One whose arguments cannot be read is refused, and so is
        an async one, as an async guard is: it answers at once, where its body ran."""
        placement = transition.placement_function
        if placement is None:
            return
        function = placement.call
        said = f"the placement function of transition {transition.name!r}, {placement.function!r},"
        handed = (
            "a placement function is handed what the body returned and nothing else, as its one "
            "argument, by position: have the body return what the routing needs"
        )
        if AsyncFunctions.is_async(function) or AsyncFunctions.is_async_generator(function):
            raise TypeError(
                f"{said} is async: a placement function answers at once, and an async function cannot "
                f"answer it. Await what the routing needs in the body, and have the body return it"
            )
        try:
            parameters = list(inspect.signature(function).parameters.values())
        except (TypeError, ValueError):
            raise TypeError(f"{said} has arguments that cannot be read; {handed}") from None
        if not parameters:
            raise TypeError(f"{said} has no argument; {handed}")
        first, *others = parameters
        how = {
            inspect.Parameter.KEYWORD_ONLY: "is given by keyword alone",
            inspect.Parameter.VAR_POSITIONAL: "gathers any number of arguments",
            inspect.Parameter.VAR_KEYWORD: "gathers arguments by keyword",
        }
        if first.kind in how:
            raise TypeError(f"{said} has the argument {first.name!r}, which {how[first.kind]}; {handed}")
        if others:
            raise TypeError(f"{said} asks for {others[0].name!r} as well as what the body returned; {handed}")

    @staticmethod
    def ensure_body_gives_no_placement(transition: Transition) -> None:
        """Raise ``TypeError`` for a body of ``transition`` whose return annotation
        shows a ``Placement``, an arm of it, a type alias and ``Annotated`` looked
        through (``_return_arms``): only a placement function gives one, and a body
        that returns one fails its firing as it lands (``ResultsByArc.of``)."""
        annotation = _function_type_hints(transition.function).get("return")
        if annotation is None or Placement not in NetCheck._return_arms(annotation):
            return
        raise TypeError(
            f"transition {transition.name!r}: its body's return annotation, {TypeNames.of(annotation)}, shows a "
            f"Placement, which only a placement function gives. "
            + (
                "Have the body return what the placement function needs, and the function answer the Placement"
                if transition.placement_function is not None
                else "Declare placement_function=f on the transition, handed what the body returns, or return "
                "Results(arc=value, ...) or a value by type"
            )
        )

    @staticmethod
    def ensure_inhibitor_is_no_argument(arc: InputArc, transition: Transition) -> None:
        """Raise ``TypeError`` for a body that has an argument named as one of its
        transition's inhibitor arcs is: the arc hands the body nothing, so the
        argument would be given nothing by it. A body whose arguments cannot be
        read is not checked."""
        try:
            parameters = inspect.signature(transition.function).parameters
        except (TypeError, ValueError):
            return
        parameter = parameters.get(arc.name)
        if parameter is None or parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            return
        raise TypeError(
            f"inhibitor arc {arc.name!r} from {_place_words(arc.place)} to transition {transition.name!r}: the body "
            f"has an argument {arc.name!r}, but an inhibitor arc hands the body nothing and its name is no "
            f"argument. Name the arc otherwise, or take or read the place for a token"
        )

    @staticmethod
    def _body_parameters(transition: Transition) -> Optional[list[inspect.Parameter]]:
        """The arguments of ``transition``'s body as Python reads its signature
        (``inspect.signature``): a ``functools.partial``'s less those it fixes by
        position, a callable object's ``__call__``'s less ``self``. ``None`` where it
        cannot be read, a builtin such as ``max`` say."""
        try:
            return list(inspect.signature(transition.function).parameters.values())
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _ensure_received(transition: Transition, name: str, said: str, hands: str, what: str) -> None:
        """Raise ``TypeError`` where no argument of the body receives what ``hands``
        says is handed to it under ``name``, by keyword (``NetOperations._handed``),
        so every firing's call would fail: ``said`` names the ``what``, an arc or a
        constant. A positional-only argument receives nothing by keyword. A body
        that accepts any keyword (``**kwargs``) receives every name, and one whose
        signature cannot be read is not checked."""
        parameters = NetCheck._body_parameters(transition)
        if parameters is None or any(each.kind is inspect.Parameter.VAR_KEYWORD for each in parameters):
            return
        parameter = next((each for each in parameters if each.name == name), None)
        if parameter is None:
            raise TypeError(
                f"{said}: {hands} under the name {name!r}, but the body has no argument {name!r}. Give the body "
                f"that argument, name the {what} as one of its arguments, or have the body accept any keyword with "
                f"**kwargs"
            )
        if parameter.kind is inspect.Parameter.POSITIONAL_ONLY:
            raise TypeError(
                f"{said}: the body's argument {name!r} is positional-only, but {hands} by keyword. Make the "
                f"argument one given by keyword, or wrap the function in one whose argument is"
            )

    @staticmethod
    def ensure_arc_is_an_argument(arc: InputArc, transition: Transition) -> None:
        """Raise ``TypeError`` for an input arc that takes or reads whose name no
        argument of the body receives (``_ensure_received``)."""
        NetCheck._ensure_received(
            transition, arc.name,
            f"input arc {arc.name!r} from {_place_words(arc.place)} to transition {transition.name!r}",
            "the arc hands the body its tokens", "arc",
        )

    @staticmethod
    def ensure_constants_are_arguments(transition: Transition) -> None:
        """Raise ``TypeError`` for a constant of the transition whose name no
        argument of the body receives (``_ensure_received``)."""
        for name in transition.kwargs or ():
            NetCheck._ensure_received(
                transition, name, f"the constant {name!r} of transition {transition.name!r}",
                "the transition hands the body the constant", "constant",
            )

    @staticmethod
    def ensure_arguments_are_supplied(transition: Transition, params: Mapping[str, Any]) -> None:
        """Raise ``TypeError`` for an argument of the body with no default that
        nothing supplies, since every firing's call would fail. A body is handed, by
        keyword (``NetOperations._handed``), the tokens of each input arc that takes
        or reads, under the arc's name, the transition's constants, each net
        parameter it names and, as ``firing``, its firing; an inhibitor arc hands it
        nothing (``ensure_inhibitor_is_no_argument``). A positional-only argument is
        supplied by nothing. An argument with a default, ``*args`` and ``**kwargs``
        need nothing. A body whose signature cannot be read is not checked."""
        parameters = NetCheck._body_parameters(transition)
        if parameters is None:
            return
        supplied = {arc.name for arc in transition.inputs if arc.does != "inhibit"}
        supplied.update(transition.kwargs or (), params, (FIRING_ARGUMENT,))
        for parameter in parameters:
            if parameter.default is not inspect.Parameter.empty or parameter.kind in (
                inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD,
            ):
                continue
            said = f"transition {transition.name!r}: the body's argument {parameter.name!r}"
            if parameter.kind is inspect.Parameter.POSITIONAL_ONLY:
                raise TypeError(
                    f"{said} is positional-only and has no default, so nothing supplies it: a body is handed "
                    f"everything by keyword. Make the argument one given by keyword, or give it a default"
                )
            if parameter.name not in supplied:
                raise TypeError(
                    f"{said} has no default, and nothing supplies it: a body is handed, by keyword, the tokens of "
                    f"each input arc that takes or reads, under the arc's name, the transition's constants, the "
                    f"net's parameters it names and its firing as {FIRING_ARGUMENT!r}. Take or read a place under "
                    f"the name {parameter.name!r}, declare a constant or a net parameter of that name, or give the "
                    f"argument a default"
                )

    @staticmethod
    def ensure_argument_agrees_with_list_of(arc: InputArc, place: Place, transition: Transition) -> None:
        """Raise ``TypeError`` unless the body's annotation of the arc's argument
        agrees with what the arc hands it (``hands_a_list``), whether it takes or
        reads. Where the arc declares ``list_of``, a 1 included, it is ``list[T]``
        for the place's ``T``, or ``list[Any]``: the body is handed a list, for
        ``"all"`` every token, possibly none, where a plain ``T`` has nothing to
        receive from an empty place. Where it declares none it is absent, or the
        place's type, or ``Any``: the body is handed one token, a list itself at a
        place of lists (``holds_lists``), never an element of one, so there the
        place's type is that token even where it also reads as a list of tokens,
        ``list[Any]`` say."""
        argument_type = _function_type_hints(transition.function).get(arc.name)
        said = f"input arc {arc.name!r} from {_place_words(arc.place)} to transition {transition.name!r}"
        every = NetCheck.argument_takes_every_token(argument_type, place.type)
        if NetCheck.hands_a_list(arc):
            if every:
                return
            given = "no annotation" if argument_type is None else _spelt(argument_type)
            handed = (
                "every token of the place, possibly none" if arc.list_of == "all"
                else f"a list of {arc.list_of} {'token' if arc.list_of == 1 else 'tokens'} of the place"
            )
            raise TypeError(
                f"{said}: argument {arc.name!r} must be annotated list[{_spelt(place.type)}], since the arc is "
                f"declared to hand the body {handed}; it has {given}."
            )
        if argument_type is None:
            return
        as_the_place = CompareTypes.between_annotations(place.type, argument_type)
        if as_the_place and (not every or NetCheck.holds_lists(place.type)):
            return
        if every:
            raise TypeError(
                f"{said}: argument {arc.name!r} is annotated {_spelt(argument_type)}, a list of the place's tokens, "
                f"but the arc declares no list_of, so it hands the body one token. Declare list_of=n for a list "
                f"of n tokens or list_of=\"all\" for every token, or annotate the argument {_spelt(place.type)}."
            )
        raise TypeError(
            f"{said}: argument {arc.name!r} must be annotated {_spelt(place.type)}, the place's type, since the "
            f"arc hands the body one token; it has {_spelt(argument_type)}."
        )

    @staticmethod
    def ensure_what_is_passed_on_can_be_compared(transition: Transition) -> None:
        """``TypeError`` for a transition whose body's return annotation passes on
        (``PassOn[T]``, alone or inside a list or a union) a class that is
        neither frozen nor comparable and carries no net (``PassingOn.comparable``).
        A ``T`` that is a union is judged arm by arm; one that
        names no class, ``Any`` or a parameterised type say, is left to the landing."""
        judged: dict[type, bool] = {}
        for passed in CompareTypes.passed_on_types(_function_type_hints(transition.function).get("return")):
            arms = get_args(passed) if get_origin(passed) in (Union, UnionType) else (passed,)
            for kind in arms:
                if kind is not Any and isinstance(kind, type) and not PassingOn.comparable(kind, judged):
                    raise TypeError(
                        f"transition {transition.name!r} passes on a {kind.__qualname__} (its return annotation "
                        f"says PassOn[{kind.__qualname__}]): {PassingOn.why_not(kind)}"
                    )

    @staticmethod
    def ensure_outputs_fit_results(transition: Transition, places_by_name: dict) -> None:
        """``TypeError`` for what a body's return annotation shows it cannot give
        by type: an output arc whose place nothing it returns could land in, and
        a value that fits more than one output arc, since a
        result given by type goes along exactly one (``ResultsByArc``). Each arm of a
        union is judged alone; an arm fits a place it lands at
        (``lands_by_annotation``) along its arc, so a ``T`` fits no place of
        ``list[T]``, and a ``list[T]`` none along an arc there of other than at
        most one token (``at_most_one_along``), which reads a list as a list of
        tokens: there the words say so (``_ensure_no_one_list_along``). One that
        names no class, ``Any`` say, fits any. A ``None`` fits where it is one
        token, along an arc that must carry a token into a place that admits it
        (``none_is_a_token_along``), so a body
        annotated ``None`` alone is refused for an arc that must carry a token
        into a place that does not admit ``None``; along an arc that may carry
        none it gives no token. A body that may return ``Results`` may feed any
        of its outputs by name, and a transition with a placement function is
        checked as it fires, since the function reshapes the result."""
        if transition.placement_function is not None:
            return
        hints = _function_type_hints(transition.function)
        places = [(arc, _arc_place(places_by_name, arc.place, "Output", transition.name)) for arc in transition.outputs]
        if "return" in hints and NetCheck._return_arms(hints["return"]) == (type(None),):
            for arc, place in places:
                if NetCheck.least_along(arc, transition.inputs, batch=transition.batch) >= 1 and not NetCheck.admits_none(place.type):
                    raise TypeError(
                        f"transition {transition.name!r}: its body's return annotation is None, but output arc "
                        f"{arc.name!r} to {_named(arc.place)} must carry a token, {Arcs.count_words(arc)} for each "
                        f"firing, and its place's type, {_spelt(place.type)}, does not admit None, so every firing "
                        f"would fail as it lands. Annotate the body's return with what it gives, or declare "
                        f"{NetCheck._declared_from_no_token(arc)} on the arc if a firing may give no token along it"
                    )
        return_type = CompareTypes.passed_on_as_tokens(hints.get("return"))
        if return_type is None:
            return
        arms = NetCheck._return_arms(return_type)
        none_too = type(None) in arms
        arms = tuple(arm for arm in arms if arm is not type(None))
        by_type = tuple(arm for arm in arms if arm is not Results)
        none_lands = [
            arc for arc, place in places
            if none_too and NetCheck.none_is_a_token_along(arc, place.type, transition.inputs, batch=transition.batch)
        ]
        several = {arc.name: not NetCheck.at_most_one_along(arc, transition.inputs, batch=transition.batch) for arc, _place in places}
        if by_type and len(by_type) == len(arms):
            for arc, place in places:
                if not any(NetCheck.lands_by_annotation(arm, place.type, several[arc.name]) for arm in by_type):
                    NetCheck._ensure_no_one_list_along(arc, place, by_type, hints["return"], transition)
                    raise TypeError(
                        f"Type mismatch for return arc from transition '{transition.name}' to "
                        f"{_place_words(arc.place)}: place type '{place.type}' does not match return type "
                        f"'{return_type}'."
                    )
        landing = [
            (arm, [
                arc for arc, place in places
                if arm is not Any and NetCheck.lands_by_annotation(arm, place.type, several[arc.name])
            ])
            for arm in by_type
        ]
        for arm, fits in [*landing, (type(None), none_lands)]:
            if len(fits) > 1:
                raise TypeError(
                    f"transition {transition.name!r} returns {TypeNames.of(arm)} by type, which fits "
                    f"{ResultsByArc.fits_words(fits)}. Name the arcs it goes along with Results(arc=value, ...)"
                )

    @staticmethod
    def _ensure_no_one_list_along(
        arc: OutputArc, place: Place, arms: Sequence[Any], annotation: Any, transition: Transition,
    ) -> None:
        """``TypeError`` for a return annotation none of whose ``arms`` lands at
        ``place``, a place of lists, along ``arc``, an arc of other than at most
        one token, where one would land as one list: along such an arc the value
        is a list of tokens, so at a place of ``list[T]`` a ``list[T]`` is a list
        of ``T`` tokens (``lands_by_annotation``). ``annotation`` is the return
        annotation as written, for the message."""
        if not NetCheck.holds_lists(place.type):
            return
        one = next((arm for arm in arms if NetCheck.lands_by_annotation(arm, place.type)), None)
        if one is None:
            return
        spelt = _spelt(place.type)
        remedy = (
            f"Annotate the return list[PassOn[{spelt}]] to pass on several lists" if arc.passes_on is not None
            else f"Annotate the return list[{spelt}] for several lists, or declare no number on the arc for one list "
            f"as its token"
        )
        raise TypeError(
            f"transition {transition.name!r} returns {TypeNames.of(annotation)} along output arc {arc.name!r} to "
            f"{_named(arc.place)}, which declares {Arcs.count_words(arc)} into a place of lists, {spelt}: along an "
            f"arc that declares how many the value is a list of tokens, each of them a {spelt}, and "
            f"{TypeNames.of(one)} is one token, not a list of them. {remedy}"
        )

    @staticmethod
    def _declared_from_no_token(arc: OutputArc) -> str:
        """The declaration that lets ``arc`` carry no token, its most kept:
        ``at_least=0, at_most=1`` for an arc that declares nothing, and
        ``at_least=0`` alone for one that passes on and declares no most."""
        most = arc.at_most if arc.at_most is not None else arc.count
        if most is None:
            return "at_least=0" if arc.passes_on is not None else "at_least=0, at_most=1"
        spelt = (
            f"Arcs.as_many_as({most.arc!r})" if isinstance(most, AsManyAs) else '"any"' if most == "any" else str(most)
        )
        return f"at_least=0, at_most={spelt}"

    @staticmethod
    def lands_by_annotation(annotation: Any, place_type: Any, several: bool = False) -> bool:
        """Whether every value of ``annotation`` lands at a place of ``place_type``
        when given by type, as ``value_disposition_for_place`` would have it: a list
        at a place that is not a place of lists (``holds_lists``) as its elements,
        each of the list's element type, and anything else as one token. Along an
        arc of ``several`` (``not at_most_one_along``) at a place of lists, a list,
        a type alias or ``Annotated`` around it looked through, lands as its
        elements too, so at a place of ``list[T]`` a ``list[T]`` lands only where
        ``T`` admits a list. Judged by ``admits``, so only what the annotations show: a
        bare ``list`` names no element type, so it lands only at a place of lists
        that admits it, along an arc of at most one.
        Every build check of where a return annotation's arm lands asks it: at
        which places it may land and at how many (``ensure_outputs_fit_results``),
        and along which arc (``ensure_results_fit_output_counts``)."""
        if several and NetCheck.holds_lists(place_type):
            looked = annotation
            while isinstance(looked, TypeAliasType) or get_origin(looked) is Annotated:
                looked = looked.__value__ if isinstance(looked, TypeAliasType) else get_args(looked)[0]
            if looked is list or get_origin(looked) is list:
                elements = get_args(looked)
                return bool(elements) and NetCheck.admits(place_type, elements[0])
            return NetCheck.admits(place_type, annotation)
        if (annotation is list or get_origin(annotation) is list) and not NetCheck.holds_lists(place_type):
            elements = get_args(annotation)
            return bool(elements) and NetCheck.admits(place_type, elements[0])
        return NetCheck.admits(place_type, annotation)

    @staticmethod
    def admitted_types(place_type: Any) -> tuple[Any, ...]:
        """The types a place of ``place_type`` admits a value of, as written: its
        type, and each arm of it where it is a union, ``int`` for a place of
        ``Optional[int]`` say, ``None`` aside, each looked through a type alias
        and ``Annotated[...]``, so ``list[int]`` for a place of ``Optional[Row]``
        where ``type Row = list[int]``."""
        if isinstance(place_type, TypeAliasType):
            return NetCheck.admitted_types(place_type.__value__)
        if get_origin(place_type) is Annotated:
            return NetCheck.admitted_types(get_args(place_type)[0])
        if get_origin(place_type) not in (Union, UnionType):
            return (place_type,)
        arms = [arm for arm in get_args(place_type) if arm is not type(None)]
        return (place_type, *(admitted for arm in arms for admitted in NetCheck.admitted_types(arm)))

    @staticmethod
    def admits(place_type: Any, annotation: Any) -> bool:
        """Whether a place of ``place_type`` admits every value of ``annotation``,
        one arm of a return annotation: its type or one of its arms is
        ``annotation`` as written (``admitted_types``,
        ``CompareTypes.between_annotations``)."""
        return any(
            CompareTypes.between_annotations(admitted, annotation) for admitted in NetCheck.admitted_types(place_type)
        )

    @staticmethod
    def ensure_room_can_be_reserved(arc: OutputArc, place: Place, transition: Transition) -> None:
        """``ValueError`` for an output arc into a place with a capacity, a port of a
        subnet place included, whose most no room could hold: a firing reserves room
        for the most its arc may carry as its tokens are taken (``PlaceLimits``), so
        an arc of any number, ``at_most="any"``, which has no most, is refused, and so
        is an arc whose exact count or most is above the capacity, a fixed number or
        as many as an input arc that takes a fixed number, since its transition could
        never be enabled. So is an arc whose number follows an input arc that takes
        all with ``at_least`` above the capacity: that arc takes no more than the
        room, so it could never take its least. A batch transition is judged at its
        least, every number multiplied by it (``Batches``)."""
        if place.capacity is None:
            return
        if arc.at_most == "any":
            raise ValueError(
                f"output arc {arc.name!r} of transition {transition.name!r} to {_named(arc.place)} may carry any "
                f"number of tokens, {Arcs.count_words(arc)}, but its place has a capacity of {place.capacity}, and a "
                f"firing reserves room for the most its arc may carry as it takes its tokens. Declare a most, "
                f"at_most=n, or as many as an input arc took, at_most=Arcs.as_many_as(\"arc\")"
            )
        named = Arcs.counted_by(arc)
        # A batch transition is judged at its least, every number multiplied by it (``Batches``).
        least_times = Batches.least(transition)
        at_least = f" at its least of {least_times} times" if least_times > 1 else ""
        if named is None:
            most = Arcs.allows(arc, times=least_times)[1]
            carries = f"carries {most} tokens{at_least}" if arc.count is not None else (
                f"may carry {most} tokens{at_least}, {Arcs.count_words(arc)} each time" if at_least
                else f"may carry {most} tokens, {Arcs.count_words(arc)}"
            )
            remedy = f"Declare no more than {place.capacity} along the arc, or a larger capacity"
        else:
            source = next((each for each in transition.inputs if each.name == named and each.does == "take"), None)
            if source is None:
                return
            took = Arcs.weight(source)
            if took == "all":
                NetCheck._ensure_least_fits_room(arc, place, transition, source)
                return
            least, most = Arcs.allows(arc, took * least_times, times=least_times)
            carries = f"carries as many tokens as input arc {named!r} takes, {most}{at_least}" if least == most else (
                f"may carry as many tokens as input arc {named!r} takes, {most}{at_least}, {Arcs.count_words(arc)}"
            )
            remedy = (
                f"Declare no more than {place.capacity} along the arc, take fewer along {named!r}, or declare a "
                f"larger capacity"
            )
        if most is None or most <= place.capacity:
            return
        raise ValueError(
            f"output arc {arc.name!r} of transition {transition.name!r} to {_named(arc.place)} {carries}, but its "
            f"place has a capacity of {place.capacity}, and a firing reserves room for the most its arc may carry "
            f"as it takes its tokens, so transition {transition.name!r} could never be enabled. {remedy}"
        )

    @staticmethod
    def ensure_room_together_can_be_reserved(transition: Transition, places_by_name: Mapping[str, Any]) -> None:
        """``ValueError`` for output arcs of ``transition`` into one place with a
        capacity, a port of a subnet place included, whose mosts no room could hold
        together: a firing reserves room for their sum (``PlaceLimits``), each judged
        as ``ensure_room_can_be_reserved`` judges one arc, one whose number follows an
        input arc that takes all at that arc's least, so where the sum is above the
        capacity its transition could never be enabled. A batch transition is judged
        at its least (``Batches``)."""
        inputs = {arc.name: arc for arc in transition.inputs}
        least_times = Batches.least(transition)
        into: dict[PlaceKey, list[OutputArc]] = {}
        for arc in transition.outputs:
            into.setdefault(arc.place, []).append(arc)
        for key, arcs in into.items():
            place = _arc_place(places_by_name, key, "Output", transition.name)
            if len(arcs) < 2 or place.capacity is None:
                continue
            mosts: list[int] = []
            for arc in arcs:
                named = Arcs.counted_by(arc)
                source = inputs.get(named) if named is not None else None
                took: Optional[int] = None
                if source is not None:
                    weight = Arcs.weight(source)
                    took = source.at_least if weight == "all" else weight * least_times
                most = Arcs.allows(arc, took, times=least_times)[1]
                mosts.append(0 if most is None else most)
            if sum(mosts) <= place.capacity:
                continue
            at_least = f" at its least of {least_times} times" if least_times > 1 else ""
            parts = " and ".join(f"{most} along {arc.name!r}" for arc, most in zip(arcs, mosts))
            raise ValueError(
                f"the output arcs of transition {transition.name!r} to {_named(key)} may carry {sum(mosts)} tokens in "
                f"all{at_least}, {parts}, but its place has a capacity of {place.capacity}, and a firing reserves "
                f"room for what its arcs there may carry as it takes its tokens, so transition {transition.name!r} "
                f"could never be enabled. Declare fewer along the arcs, or a larger capacity"
            )

    @staticmethod
    def _ensure_least_fits_room(arc: OutputArc, place: Place, transition: Transition, source: InputArc) -> None:
        """``ValueError`` for ``arc``, an output arc into ``place``, which has a
        capacity, whose number follows ``source``, an input arc that takes all, where
        the least ``source`` waits for is above the capacity: a take of all takes no
        more than the room (``PlaceLimits``), so its transition could never be
        enabled."""
        assert place.capacity is not None
        if source.at_least <= place.capacity:
            return
        exact = arc.count is not None or (arc.at_most is None and arc.at_least is None)
        carries = f"carries as many tokens as input arc {source.name!r} takes" if exact else (
            f"may carry as many tokens as input arc {source.name!r} takes, {Arcs.count_words(arc)}"
        )
        raise ValueError(
            f"output arc {arc.name!r} of transition {transition.name!r} to {_named(arc.place)} {carries}, but its "
            f"place has a capacity of {place.capacity}, input arc {source.name!r} takes all with "
            f"at_least={source.at_least}, and a firing reserves room for the most its arc may carry as it takes its "
            f"tokens, so transition {transition.name!r} could never be enabled. Declare a smaller least along "
            f"{source.name!r}, or declare a larger capacity"
        )

    @staticmethod
    def ensure_take_fits_limits(arc: InputArc, place: Place, transition: Transition) -> None:
        """``ValueError`` for an arc that takes from a place with a capacity, c, and a
        minimum, m, a port of a subnet place included, a fixed number of tokens, n,
        or all with ``at_least=n``, where n + m is above c: a firing needs n + m
        tokens present, more than the place may hold, so its transition could never
        be enabled (``PlaceLimits``). A batch transition is judged at its least, n
        multiplied by it (``Batches``)."""
        if place.capacity is None or arc.does != "take":
            return
        said = f"{NetCheck.arc_words(arc)} from {_place_words(arc.place)} to transition {transition.name!r}"
        number = Arcs.weight(arc)
        if number == "all":
            NetCheck._ensure_could_be_present(
                f"{said} takes all with at_least={arc.at_least}", transition, place, arc.at_least, place.minimum,
                "Declare a smaller least",
            )
            return
        tokens = "1 token" if number == 1 else f"{number} tokens"
        least = Batches.least(transition)
        if least > 1:  # a batch transition is judged at its least (``Batches``)
            tokens = f"{tokens} each time, {number * least} at its least of {least} times"
        NetCheck._ensure_could_be_present(
            f"{said} takes {tokens}", transition, place, number * least, place.minimum, "Take fewer",
        )

    @staticmethod
    def ensure_read_fits_limits(arc: InputArc, place: Place, transition: Transition) -> None:
        """``ValueError`` for an arc that reads from a place with a capacity, c, a port
        of a subnet place included, a fixed number of tokens, n, or all with
        ``at_least=n``, where n is above c: a firing needs n tokens present, more than
        the place may hold, so its transition could never be enabled. Reading leaves
        the tokens, so the minimum is no part of it."""
        if place.capacity is None or arc.does != "read":
            return
        said = f"{NetCheck.arc_words(arc)} from {_place_words(arc.place)} to transition {transition.name!r}"
        number = Arcs.weight(arc)
        if number == "all":
            NetCheck._ensure_could_be_present(
                f"{said} reads all with at_least={arc.at_least}", transition, place, arc.at_least, 0,
                "Declare a smaller least",
            )
            return
        tokens = "1 token" if number == 1 else f"{number} tokens"
        NetCheck._ensure_could_be_present(f"{said} reads {tokens}", transition, place, number, 0, "Read fewer")

    @staticmethod
    def ensure_takes_together_fit_limits(transition: Transition, places_by_name: dict) -> None:
        """``ValueError`` for several arcs of ``transition`` on one place with a
        capacity, c, and a minimum, m, a port of a subnet place included: those that
        take fixed numbers, or all with ``at_least``, n in all, and those that read
        fixed numbers, or all with ``at_least``, r in all, where n plus the larger of
        m and r is above c. A firing needs that many present, the tokens it reads
        being among those it leaves, so its transition could never be enabled. Each
        arc alone is judged first (``ensure_take_fits_limits``,
        ``ensure_read_fits_limits``). A batch transition is judged at its least, n
        multiplied by it (``Batches``); a read arc reads once."""
        by_place: dict[PlaceKey, list[InputArc]] = {}
        for arc in transition.inputs:
            if arc.does != "inhibit" and (Arcs.weight(arc) != "all" or arc.at_least):
                by_place.setdefault(arc.place, []).append(arc)
        least = Batches.least(transition)  # a batch transition is judged at its least (``Batches``)
        for key, arcs in by_place.items():
            place = _arc_place(places_by_name, key, "Input", transition.name)
            if len(arcs) < 2 or place.capacity is None:
                continue
            numbers = [arc.at_least if (weight := Arcs.weight(arc)) == "all" else weight for arc in arcs]
            taken = sum(number for arc, number in zip(arcs, numbers) if arc.does == "take")
            read = sum(number for arc, number in zip(arcs, numbers) if arc.does == "read")
            if all(arc.does == "take" and arc.list_of != "all" for arc in arcs):
                names = [repr(arc.name) for arc in arcs]
                times = f" each time, {taken * least} at its least of {least} times" if least > 1 else ""
                said = (
                    f"input arcs {', '.join(names[:-1])} and {names[-1]} from {_place_words(key)} to transition "
                    f"{transition.name!r} take {taken} tokens together, "
                    f"{', '.join(str(number) for number in numbers[:-1])} and {numbers[-1]}{times}"
                )
            else:
                parts = [NetCheck._needs_words(arc, number) for arc, number in zip(arcs, numbers)]
                times = f", {taken * least} taken at its least of {least} times" if least > 1 and taken else ""
                said = (
                    f"{', '.join(parts[:-1])} and {parts[-1]} from {_place_words(key)} to transition "
                    f"{transition.name!r}{times}"
                )
            needs, keeps = (taken * least + read, 0) if read >= place.minimum else (taken * least, place.minimum)
            NetCheck._ensure_could_be_present(
                said, transition, place, needs, keeps, "Take or read fewer" if read else "Take fewer", their=True,
            )

    @staticmethod
    def _needs_words(arc: InputArc, number: int) -> str:
        """What an input arc needs of its place, for a message: ``input arc 'k'
        takes 1 token``, ``survey arc 's' reads all with at_least=2``."""
        verb = "takes" if arc.does == "take" else "reads"
        if Arcs.weight(arc) == "all":
            return f"{NetCheck.arc_words(arc)} {verb} all with at_least={number}"
        return f"{NetCheck.arc_words(arc)} {verb} {number} token{'' if number == 1 else 's'}"

    @staticmethod
    def _ensure_could_be_present(
        said: str, transition: Transition, place: Place, needs: int, keeps: int, remedy: str, their: bool = False,
    ) -> None:
        """``ValueError`` where a firing of ``transition`` needs ``needs`` tokens of
        ``place`` present and ``keeps`` more to leave behind, together above its
        capacity, so it could never be enabled: ``said`` is what the arc, or the arcs
        (``their``), declare, and ``remedy`` the first thing to do."""
        assert place.capacity is not None
        present = needs + keeps
        if present <= place.capacity:
            return
        kept = f" and keeps {keeps}" if keeps else ""
        behind = f", to leave {keeps} behind" if keeps else ""
        smaller = " or a smaller minimum" if keeps else ""
        raise ValueError(
            f"{said}, but {'their' if their else 'its'} place has a capacity of {place.capacity}{kept}: a firing "
            f"needs {present} present{behind}, more than the place may hold, so transition {transition.name!r} "
            f"could never be enabled. {remedy}, or declare a larger capacity{smaller}"
        )

    @staticmethod
    def ensure_results_fit_output_counts(transition: Transition, places_by_name: dict) -> None:
        """``TypeError`` for a body's return annotation that says what its output
        arc does not allow: one token (``T``, ``PassOn[T]``) along an arc that is
        not exactly 1 by a fixed number; none or one (``Optional[T]``) along one
        that is neither a range of 0 to 1 nor exactly 1 into a place that admits
        ``None`` (``admits_none``), where a ``None`` is one token; several
        (``list[T]`` for the place's ``T``, ``value_disposition_for_place``) along
        one that declares nothing; tokens passed on (``PassOn[T]``, a list of
        them) along an arc that does not pass on, and new tokens along one that
        does.

        The annotation tells only where it leaves no choice of arc: the
        transition has one output arc, or every arm of it lands at one and the
        same arc by type. A body that may return ``Results``, one with no
        annotation, one whose annotation names no class (``Any``) and a
        transition with a placement function are left to the
        landing (``NetOperations._add_tokens_to_places``), as is a number that
        follows an input arc of ``list_of="all"``."""
        if transition.placement_function is not None or not transition.outputs:
            return
        annotation = _function_type_hints(transition.function).get("return")
        if annotation is None:
            return
        arms = NetCheck._return_arms(annotation)
        none_too = type(None) in arms
        arms = tuple(arm for arm in arms if arm is not type(None))
        if not arms or any(arm is Results or arm is Any for arm in arms):
            return
        places = [(arc, _arc_place(places_by_name, arc.place, "Output", transition.name)) for arc in transition.outputs]
        several = [not NetCheck.at_most_one_along(arc, transition.inputs, batch=transition.batch) for arc in transition.outputs]
        landing: set[int] = set()
        for arm in arms:
            bare = CompareTypes.passed_on_as_tokens(arm)
            fits = [
                position for position, (_arc, place) in enumerate(places)
                if len(places) == 1 or (
                    bare is not Any and NetCheck.lands_by_annotation(bare, place.type, several[position])
                )
            ]
            if len(fits) != 1:
                return
            landing.add(fits[0])
        if len(landing) != 1:
            return
        position = landing.pop()
        arc, place = places[position]
        how_many = {NetCheck._how_many_an_arm_says(arm, place.type, several[position]) for arm in arms}
        passed = {NetCheck._whether_an_arm_passes_on(arm) for arm in arms}
        # The least and the most the arc allows where they are fixed numbers, None where they follow a take of all.
        named = Arcs.counted_by(arc)
        took = next((Arcs.weight(each) for each in transition.inputs if each.name == named), None)
        bounds = None if took == "all" else Arcs.allows(arc, took if isinstance(took, int) else None)
        said = (
            f"transition {transition.name!r} returns {TypeNames.of(annotation)} along output arc {arc.name!r} to "
            f"{_named(arc.place)}"
        )
        declares = f"which declares {Arcs.count_words(arc)}"
        if transition.batch and "one" in how_many:
            each = "PassOn[T]" if arc.passes_on is not None else _spelt(place.type)
            raise TypeError(
                f"{said}: {'none or one token' if none_too else 'one token'}, but the transition fires in batches, "
                f"and a batch firing gives a list along every output arc, the tokens of all its times. Annotate the "
                f"return as list[{each}]"
            )
        if how_many == {"one"} and not none_too and bounds != (1, 1):
            raise TypeError(
                f"{said}: one token, {declares}. Declare no count on the arc for one token, or annotate the "
                f"return as a list"
            )
        none_is_a_token = bounds == (1, 1) and NetCheck.admits_none(place.type)
        if how_many == {"one"} and none_too and bounds != (0, 1) and not none_is_a_token:
            no_token = (
                f" None along an arc of exactly 1 is a token only where its place admits None, and "
                f"{_spelt(place.type)} does not." if bounds == (1, 1) else ""
            )
            raise TypeError(
                f"{said}: none or one token, {declares}.{no_token} Declare at_least=0, at_most=1 on the arc"
            )
        if how_many == {"several"} and not transition.batch and (
            (arc.count, arc.at_least, arc.at_most, arc.passes_on) == (None,) * 4
        ):
            raise TypeError(
                f"{said}: a list of tokens, but the arc declares nothing, so it carries exactly one. Declare how "
                f"many: count=n, a range, at_least=0, at_most=\"any\", or passes_on with the input arc"
            )
        if passed == {True} and arc.passes_on is None:
            takers = [each.name for each in transition.inputs if each.does == "take"]
            which = f"passes_on={takers[0]!r}" if len(takers) == 1 else (
                f"passes_on with the input arc that took them, one of {', '.join(repr(name) for name in takers)}"
            )
            raise TypeError(f"{said}: tokens passed on, but the arc does not declare passing on. Declare {which}")
        if passed == {False} and arc.passes_on is not None:
            raise TypeError(
                f"{said}: new tokens, but the arc passes on the tokens of input arc {arc.passes_on!r}. Return "
                f"PassOn(token) of a token that arc took, or declare no passes_on"
            )

    @staticmethod
    def ensure_none_token_is_annotated(transition: Transition, places_by_name: dict) -> None:
        """``TypeError`` for a transition whose body has no return annotation and
        that has an output arc along which a ``None`` is one token, an arc that
        must carry a token into a place that admits ``None``
        (``none_is_a_token_along``): without one, a ``None`` from a forgotten
        ``return`` could not be told from a ``None`` token. With one, a ``None`` the
        body returns lands as the token where the annotation admits ``None``
        (``admits_none``) and fails the firing where it does not
        (``ResultsByArc.ensure_none_agrees_with_annotation``). A transition with a
        placement function is left out: each pair of the ``Placement`` it answers is
        one token, ``None`` included."""
        if transition.placement_function is not None:
            return
        if "return" in _function_type_hints(transition.function):
            return
        for arc in transition.outputs:
            place = _arc_place(places_by_name, arc.place, "Output", transition.name)
            if not NetCheck.none_is_a_token_along(arc, place.type, transition.inputs, batch=transition.batch):
                continue
            raise TypeError(
                f"transition {transition.name!r}: output arc {arc.name!r} to {_named(arc.place)} must carry a "
                f"token, {Arcs.count_words(arc)} for each firing, and its place's type, {_spelt(place.type)}, admits "
                f"None, so a None its body returns is that token; the body has no return annotation, and without "
                f"one a forgotten return could not be told from a None token. Annotate the body's return: "
                f"Optional[T] where None is the token, T where the body never gives None, or Results to give its "
                f"tokens by arc name"
            )

    @staticmethod
    def _return_arms(annotation: Any) -> tuple[Any, ...]:
        """The union arms of a return annotation, looking through ``TypeAliasType``
        and ``Annotated`` so aliases to unions, ``Optional``, ``None``, ``Results``,
        ``Placement`` or ``Any`` split as their underlying types while non-union aliases keep
        their written spelling."""
        unwrapped = annotation
        while True:
            if isinstance(unwrapped, TypeAliasType):
                unwrapped = unwrapped.__value__
            elif get_origin(unwrapped) is Annotated:
                unwrapped = get_args(unwrapped)[0]
            else:
                break
        if unwrapped is None or unwrapped is type(None):
            return (type(None),)
        if unwrapped is Results or unwrapped is Placement or unwrapped is Any:
            return (unwrapped,)
        if get_origin(unwrapped) in (Union, UnionType):
            arms: list[Any] = []
            for part in get_args(unwrapped):
                arms.extend(NetCheck._return_arms(part))
            return tuple(arms)
        return (annotation,)

    @staticmethod
    def _how_many_an_arm_says(arm: Any, place_type: Any, several: bool = False) -> Optional[str]:
        """How many tokens a value of the return annotation's arm ``arm`` lands as
        at a place of ``place_type`` (``value_disposition_for_place``), along an
        arc of ``several`` or of at most one (``at_most_one_along``): ``"one"``
        or ``"several"``, or ``None`` where the annotation cannot tell."""
        if isinstance(arm, TypeAliasType):
            arm = arm.__value__
        if (NetCheck.holds_lists(place_type) and not several) or arm is PassOn or get_origin(arm) is PassOn:
            return "one"
        kind = get_origin(arm) or arm
        if not isinstance(kind, type) or kind is object:
            return None
        if issubclass(kind, list):
            return "several"
        return "one"

    @staticmethod
    def _whether_an_arm_passes_on(arm: Any) -> Optional[bool]:
        """Whether a value of the return annotation's arm ``arm`` is passed on:
        ``True`` for ``PassOn[T]`` and a list of them, ``False`` for a type with no
        ``PassOn`` in it, ``None`` where it may be either or cannot tell."""
        if isinstance(arm, TypeAliasType):
            arm = arm.__value__
        if arm is PassOn or get_origin(arm) is PassOn:
            return True
        if arm is list or arm is object or arm is Any:
            return None
        if get_origin(arm) is list:
            (element,) = get_args(arm) or (Any,)
            if element is PassOn or get_origin(element) is PassOn:
                return True
            if element is Any or element is object or CompareTypes.passed_on_types(element):
                return None
            return False
        return None if not isinstance(get_origin(arm) or arm, type) else False

    @staticmethod
    def ensure_output_count(
        arc: OutputArc, produced: int, taken: Mapping[ArgumentName, Any], transition: Optional[str] = None, *,
        times: int = 1,
    ) -> None:
        """``ValueError`` unless ``produced``, the number of tokens a landing firing
        gives along ``arc``, is one the arc allows (``Arcs.allows``), an arc that
        follows an input arc read with the number of tokens that arc took, from
        ``taken`` (``FiringTokenIds.taken``), and a fixed number multiplied by the
        ``times`` of a batch firing. ``transition`` is the arc's transition's name,
        for the message."""
        named = Arcs.counted_by(arc)
        took = len(taken[named]) if named is not None and named in taken else None
        least, most = Arcs.allows(arc, took, times=times)
        if least <= produced and (most is None or produced <= most):
            return
        said = f"output arc {arc.name!r} to {_named(arc.place)}"
        if transition is not None:
            said = f"transition {transition!r}: {said}"
        each = "for each firing" if times == 1 else f"for each of the {times} times this batch firing does its transition"
        if (arc.count, arc.at_least, arc.at_most, arc.passes_on) == (None,) * 4:
            declares = f"declares no number, so it carries one token {each}"
            how = "to let it carry another number, declare a count, or a range: at_least=0, at_most=1 for none or one"
        else:
            here = "" if named is None else f", {took} here"
            declares = f"declares {Arcs.count_words(arc)}{here} {each}"
            if least == most and arc.at_most is None:
                how = "to let it carry another number, declare a range: at_least and at_most"
            elif produced < least:
                how = "to let it carry fewer, declare a lower at_least, 0 for none"
            else:
                how = "to let it carry more, declare a higher at_most, or at_most=\"any\""
        raise ValueError(f"{said} {declares}, and this firing produced {produced} along it: {how} (Arcs.output)")

    @staticmethod
    def ensure_a_list_along_a_batch(token: Any, arc: OutputArc, times: int, transition: Optional[str] = None) -> None:
        """``TypeError`` for ``token``, what a landing batch firing (``Batches``) gives
        along ``arc``, where it is not a list: a batch firing gives a list along every
        output arc, whatever its number, the tokens of all its ``times``.
        ``transition`` is the arc's transition's name, for the message."""
        if isinstance(token, list):
            return
        said = f"output arc {arc.name!r} to {_named(arc.place)}"
        if transition is not None:
            said = f"transition {transition!r}: {said}"
        raise TypeError(
            f"{said} is an arc of a batch firing that does its transition {times} times, and the body gave a value "
            f"of type {type(token).__name__} along it; a batch firing gives a list along every output arc, the "
            f"tokens of all its times, [] for none (Transition.batch)"
        )

    @staticmethod
    def ensure_a_list_of_tokens_along(
        token: Any, arc: OutputArc, place: Place, taken: Mapping[ArgumentName, Any], transition: Optional[str] = None,
    ) -> None:
        """``TypeError`` for a value ``token`` a landing firing gives along ``arc``
        into ``place``, a place of lists (``holds_lists``), where the arc carries
        other than at most one token (``at_most_one_along``), so the value is a
        list of tokens, each of them a list, ``[]`` for none: a value that is not
        a list, or a list with an element that does not fit the place's type. A
        ``Results`` in it is refused as never a token (``ensure_not_a_result_form``).
        ``taken`` gives the number an arc that follows an input arc carries here,
        and ``transition`` is the arc's transition's name, for the message."""
        spelt = _spelt(place.type)
        if isinstance(token, list):
            for position, element in enumerate(token):
                bare = PassingOn.bare(element)
                NetCheck.ensure_not_a_result_form(bare, place.name)
                if not CompareTypes.between_value_and_type(bare, place.type):
                    gave = (
                        f"the body gave a list whose element at {position}, of type {type(bare).__name__}, is no "
                        f"{spelt}"
                    )
                    break
            else:
                return
        else:
            NetCheck.ensure_not_a_result_form(token, place.name)
            gave = f"the body gave a value of type {type(token).__name__}"
        named = Arcs.counted_by(arc)
        here = f", {len(taken[named])} here" if named is not None and named in taken else ""
        said = f"output arc {arc.name!r} to {_named(arc.place)}"
        if transition is not None:
            said = f"transition {transition!r}: {said}"
        remedy = (
            "Pass on a list of tokens, [PassOn(token), ...]" if arc.passes_on is not None
            else "Give a list of lists, or declare no number on the arc for one list as its token"
        )
        raise TypeError(
            f"{said} declares {Arcs.count_words(arc)}{here} for each firing into a place of lists, {spelt}, and "
            f"along an arc that declares how many the value is a list of tokens, each of them a {spelt}, [] for "
            f"none; {gave}. {remedy} (Arcs.output)"
        )

    @staticmethod
    def ensure_reach_count(
        entry: Reach, arc: InputArc, net: Net, put: int, taken: Mapping[ArgumentName, Any], transition: str = "",
    ) -> None:
        """``ValueError`` unless ``put``, the number of tokens a landing firing's
        body put into the place of ``entry`` of ``net``, a net a token ``arc`` took
        carries, is one the entry allows (``Arcs.allows``), an entry that follows an
        input arc read with the number of tokens that arc took, from ``taken``.
        ``transition`` names the arc's transition, for the message."""
        named = Arcs.counted_by(entry)
        took = len(taken.get(named, ())) if named is not None else None
        least, most = Arcs.allows(entry, took)
        if least <= put and (most is None or put <= most):
            return
        here = "" if named is None else f", {took} here"
        if least == most and entry.at_most is None:
            how = f"put exactly {least} there, or declare a range on the reach, at_least and at_most"
        elif put < least:
            how = f"put at least {least} there, or declare a lower at_least on the reach, 0 for none"
        else:
            how = f"put no more than {most} there, or declare a higher most on the reach"
        raise ValueError(
            f"transition {transition!r}: input arc {arc.name!r} reaches {_place_words(entry.place)} of net "
            f"{EncapsulatedNets.label(net)!r} with {Arcs.count_words(entry)}{here} for each net taken, and the body "
            f"put {put} there: {how} (Arcs.reach)"
        )

    @staticmethod
    def ensure_reach_removal_count(entry: Reach, arc: InputArc, net: Net, removed: int, transition: str = "") -> None:
        """``ValueError`` unless ``removed``, the number of tokens a landing firing's
        body removed from the place of ``entry`` of ``net``, a net a token ``arc``
        took carries, is one the entry allows (``Arcs.removals``): fewer than its
        least, or other than its exact number, fails the firing as it lands. More
        than its most was refused as it was made (``BodyWrites.ensure_removal_reached``).
        ``transition`` names the arc's transition, for the message."""
        least, most = Arcs.removals(entry)
        if least <= removed and (most is None or removed <= most):
            return
        if isinstance(entry.removes, int):
            how = f"remove exactly {least} there, or declare a range on the reach, removes_at_least and removes_at_most"
        elif removed < least:
            how = f"remove at least {least} there, or declare a lower removes_at_least on the reach, 0 for none"
        else:
            how = f"remove no more than {most} there, or declare a higher removes_at_most on the reach"
        raise ValueError(
            f"transition {transition!r}: input arc {arc.name!r} reaches {_place_words(entry.place)} of net "
            f"{EncapsulatedNets.label(net)!r} removing {Arcs.removal_words(entry)} for each net taken, and the body "
            f"removed {removed} there: {how} (Arcs.reach)"
        )

    @staticmethod
    def ensure_passed_on_into(
        entry: Reach, arc: InputArc, net: Net, taken_by: Optional[ArgumentName], transition: str = "",
    ) -> None:
        """``ValueError`` for a token a body put into the place of ``entry`` of
        ``net``, a net a token ``arc`` took carries, that is not as the entry
        declares: passed on, taken by the input arc ``taken_by``, where the entry
        passes on no tokens or another arc's; or new (``taken_by`` ``None``) where
        it passes on, as for an output arc (``ensure_passed_on_along``)."""
        if taken_by == entry.passes_on:
            return
        said = (
            f"transition {transition!r}: input arc {arc.name!r} reaches {_place_words(entry.place)} of net "
            f"{EncapsulatedNets.label(net)!r}"
        )
        if taken_by is None:
            raise ValueError(
                f"{said} passing on the tokens of input arc {entry.passes_on!r}, but the body put a new token there: "
                f"put PassOn(token) of a token that arc took, or declare no passes_on on the reach for new tokens"
            )
        if entry.passes_on is None:
            raise ValueError(
                f"{said} without passing on, but the body passed on there a token input arc {taken_by!r} took: "
                f"declare passes_on={taken_by!r} on the reach (Arcs.reach), or put a new token"
            )
        raise ValueError(
            f"{said} passing on the tokens of input arc {entry.passes_on!r}, but the body passed on there a token "
            f"input arc {taken_by!r} took: a token is passed on only into a place whose reach declares its input arc"
        )

    @staticmethod
    def ensure_passed_on_along(
        arc: OutputArc, taken_by: Optional[ArgumentName], transition: Optional[str] = None,
    ) -> None:
        """``ValueError`` for a token along ``arc`` that is not as it declares:
        passed on, taken by the input arc ``taken_by``, along an arc that passes on
        no tokens or another arc's; or new (``taken_by`` ``None``) along an arc
        that passes on. ``transition`` is the arc's transition's name, for the
        message."""
        if taken_by == arc.passes_on:
            return
        said = f"output arc {arc.name!r} to {_named(arc.place)}"
        if transition is not None:
            said = f"transition {transition!r}: {said}"
        if taken_by is None:
            raise ValueError(
                f"{said} passes on the tokens of input arc {arc.passes_on!r}, but the firing gave it a new token: "
                f"return PassOn(token) of a token that arc took, or declare no passes_on for new tokens"
            )
        if arc.passes_on is None:
            raise ValueError(
                f"{said} does not declare passing on, but the firing passed on along it a token input arc "
                f"{taken_by!r} took: declare passes_on={taken_by!r} on the arc (Arcs.output), or return a new token"
            )
        raise ValueError(
            f"{said} passes on the tokens of input arc {arc.passes_on!r}, but the firing passed on along it a "
            f"token input arc {taken_by!r} took: a token is passed on only along the arc that declares its input arc"
        )

    @staticmethod
    def transition_is_enabled(
        transition: Transition,
        net: Net,
        transition_names_to_incoming_arcs: dict[str, tuple[InputArc, ...]],
        place_names_to_nodes: dict[str, Place],
        transition_names_to_read_arcs: Optional[dict[str, tuple[InputArc, ...]]] = None,
    ) -> bool:
        """Enabled: switched on (not in the net's ``switched_off``), fewer firings in
        flight than its ``auto_concurrency``, and a binding exists
        (``NetOperations.bind_stage_1``, which asks the guard), read from what the net
        keeps (``KeptAnswers``), as every reading and choice is; the maps are the
        net's. A token being read is still in its place, so it counts here
        (``HeldTokens``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading whether a transition is enabled")
        KeptAnswers.begin(net)
        return KeptAnswers.answer(net, transition).binding is not None

    @staticmethod
    def enabled_binding(
        transition: Transition,
        net: Net,
        transition_names_to_incoming_arcs: dict[str, tuple[InputArc, ...]],
        place_names_to_nodes: dict[str, Place],
        transition_names_to_read_arcs: Optional[dict[str, tuple[InputArc, ...]]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
    ) -> Optional["Stage1Binding"]:
        """The binding a firing of ``transition`` would take now, or ``None`` when it
        is not enabled (``transition_is_enabled``); with ``held`` given, the one it can
        launch with now, passing over the tokens in use, or ``None``. Read from what
        the net keeps (``KeptAnswers``, ``EnablingDegrees.oldest``): the binding a
        launch would take where there is one, else the one that makes it enabled; the
        maps and the tokens in use are the net's. A transition that can launch is
        enabled. A transition switched off, or with as many firings
        in flight as its auto-concurrency, has none."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the binding of a transition")
        KeptAnswers.begin(net)
        answer = KeptAnswers.answer(net, transition)
        if held is not None:
            return answer.binding if answer.launchable else None
        return answer.binding

    @staticmethod
    def holds_lists(place_type: Any) -> bool:
        """Whether a place of ``place_type`` is a place of lists, where a list along
        an arc of at most one token (``at_most_one_along``) is one token: its type
        is ``list`` or ``list[T]`` once the wrapping around it is looked through, a
        type alias, ``Annotated[...]`` and ``Optional[...]`` (a union with
        ``None``). ``Any``, any other union, ``Sequence[T]`` and ``tuple`` are not,
        and a list at a place of them is its elements.

        Every rule that turns on it asks it: what a list means at a place
        (``value_disposition_for_place``), so landing and routing by type; the
        build checks of a return annotation (``lands_by_annotation``,
        ``_how_many_an_arm_says``); the check of a list of tokens as it lands
        (``ensure_a_list_of_tokens_along``); and the check of an input arc's
        annotation (``ensure_argument_agrees_with_list_of``)."""
        if isinstance(place_type, TypeAliasType):
            return NetCheck.holds_lists(place_type.__value__)
        origin, arguments = get_origin(place_type), get_args(place_type)
        if origin is Annotated:
            return NetCheck.holds_lists(arguments[0])
        if origin in (Union, UnionType):
            others = [argument for argument in arguments if argument is not type(None)]
            return len(arguments) == 2 and len(others) == 1 and NetCheck.holds_lists(others[0])
        return place_type is list or origin is list

    @staticmethod
    def admits_none(place_type: Any) -> bool:
        """Whether ``place_type`` admits ``None``, as Python understands types:
        ``None`` itself, ``Optional[...]`` or any union with an arm that admits it,
        ``Literal[None]``, ``Any`` and ``object``, looked through a type alias and
        ``Annotated[...]`` as ``holds_lists`` looks through them. It agrees with
        the check of a token against a type (``CompareTypes.between_value_and_type``).

        Every rule on a ``None`` a body gives asks it: of a place's type, whether a
        ``None`` along an arc that must carry a token is one token there
        (``none_is_a_token_along``), and so whether its transition's body must
        have a return annotation (``ensure_none_token_is_annotated``); of a body's return
        annotation, whether the body may give ``None`` as that token
        (``ResultsByArc.of``, ``ensure_results_fit_output_counts``)."""
        if isinstance(place_type, TypeAliasType):
            return NetCheck.admits_none(place_type.__value__)
        origin, arguments = get_origin(place_type), get_args(place_type)
        if origin is Annotated:
            return NetCheck.admits_none(arguments[0])
        if origin in (Union, UnionType):
            return any(NetCheck.admits_none(argument) for argument in arguments)
        if origin is Literal:
            return any(argument is None for argument in arguments)
        return place_type is None or place_type is type(None) or place_type is Any or place_type is object

    @staticmethod
    def least_along(arc: OutputArc, inputs: Sequence[InputArc], *, batch: bool = False) -> int:
        """The fewest tokens ``arc``, an output arc of a transition whose input arcs
        are ``inputs``, carries in any firing (``Arcs.allows``): where it follows
        an input arc by ``as_many_as`` or ``passes_on``, the weight of that arc
        where it is a fixed number, and where it follows a take of all, only a
        least the arc declares. Of a ``batch`` transition (``Batches``), for one
        time."""
        named = Arcs.counted_by(arc)
        took = next((Arcs.weight(each) for each in inputs if each.name == named), None)
        if named is not None and not isinstance(took, int):
            return arc.at_least or 0
        return Arcs.allows(arc, took)[0]

    @staticmethod
    def none_is_a_token_along(arc: OutputArc, place_type: Any, inputs: Sequence[InputArc], *, batch: bool = False) -> bool:
        """Whether a bare ``None`` a body gives along ``arc``, by arc name or by
        type, is one token: the arc must carry a token (``least_along``, 1 or
        more) and its place, of ``place_type``, admits ``None`` (``admits_none``).
        Along an arc that may carry none it is no token; along one that must
        carry a token into a place that does not admit ``None`` it is no token
        either, and the firing fails as the arc gets none. A list keeps its
        meaning, its elements, or one token at a place of lists, so ``[None]``
        gives one ``None`` token along any arc that allows one into any other
        place that admits ``None``. Along an arc of a ``batch`` transition, which
        gives a list along every output arc (``Batches``), a bare ``None`` is never
        a token."""
        if batch:
            return False
        return NetCheck.least_along(arc, inputs) >= 1 and NetCheck.admits_none(place_type)

    @staticmethod
    def at_most_one_along(arc: OutputArc, inputs: Sequence[InputArc], *, batch: bool = False) -> bool:
        """Whether ``arc``, an output arc of a transition whose input arcs are
        ``inputs``, carries exactly 1, or 0 to 1, tokens for each firing whatever
        the firing took (``Arcs.allows``), as the Rust library counts: a number
        that follows an input arc by ``as_many_as`` or ``passes_on`` is the fixed
        number that arc takes, and one that follows a take of all is neither.

        At a place of lists (``holds_lists``) it says how a list given along the
        arc is read: along such an arc it is one token, and along any other a
        list of tokens, each of them a list (``value_disposition_for_place``).
        Along an arc of a ``batch`` transition, which carries its number for each
        time (``Batches``), never."""
        if batch:
            return False
        named = Arcs.counted_by(arc)
        took = next((Arcs.weight(each) for each in inputs if each.name == named), None)
        if named is not None and not isinstance(took, int):
            return False
        return Arcs.allows(arc, took) in ((1, 1), (0, 1))

    @staticmethod
    def value_disposition_for_place(
        value: Any, place: Place, several: bool = False,
    ) -> Literal["token", "batch", "nothing"]:
        """The single point of truth for what a value means at a destination place.

        The interpretation depends on the value, the place's type and whether
        the arc it goes along carries other than at most one token, ``several``
        (``not at_most_one_along``):
        - "token": the value is one token. The case for any non-list value, and
          for a list at a place of lists (``holds_lists``) along an arc of at
          most one: there the list *is* the token — an empty list is a real
          token.
        - "batch": a list value at any other place, or along an arc of
          ``several`` at a place of lists, is a batch of tokens, deposited
          element-wise.
        - "nothing": an empty batch; nothing is deposited.

        Routing by type (``ResultsByArc.by_type``, where only destinations other
        than "nothing" count), deposit-time validation
        (ensure_token_type_matches_place_type) and the deposit
        (add_tokens_to_places) all derive their behaviour from this
        classification, and the build checks of a return annotation
        (``lands_by_annotation``, ``_how_many_an_arm_says``) follow it: change it
        here and there alike.

        Deliberately NOT a client: the check of a token the program puts
        (ensure_resident_token_type_matches_place_type). A token put is always
        exactly one token, never a batch, so it is validated whole regardless of
        this rule.
        """
        if isinstance(value, list) and (several or not NetCheck.holds_lists(place.type)):
            return "batch" if value else "nothing"
        return "token"

    @staticmethod
    def value_can_be_deposited(value: Any, place: Place, several: bool = False) -> bool:
        """Whether the value, interpreted per its disposition (``several`` as there),
        type-checks at the place. An empty list fits every place, since at run time
        the type of its elements cannot be told: an empty batch where a list is
        its tokens, an empty token where a list is one token."""
        disposition = NetCheck.value_disposition_for_place(value, place, several)
        if disposition == "nothing":
            return True
        if disposition == "batch":
            return all(CompareTypes.between_value_and_type(item, place.type) for item in value)
        return CompareTypes.between_value_and_type(value, place.type)

    @staticmethod
    def ensure_not_a_result_form(token: Any, place: PlaceKey) -> None:
        """``TypeError`` for a ``Results`` or a ``Placement`` offered to ``place`` as a
        token: each says where a firing's tokens go and is never a token.
        ``CompareTypes.between_value_and_type`` fits them to no type."""
        if isinstance(token, Results):
            raise TypeError(
                f"{token!r} offered to {_place_words(place)} as a token: a Results gives a body's result by output "
                f"arc name, and is never a token"
            )
        if isinstance(token, Placement):
            raise TypeError(
                f"{token!r} offered to {_place_words(place)} as a token: a Placement is what a placement function "
                f"answers, and is never a token"
            )

    @staticmethod
    def ensure_token_type_matches_place_type(token: Any, place: Place, several: bool = False):
        NetCheck.ensure_not_a_result_form(token, place.name)
        disposition = NetCheck.value_disposition_for_place(token, place, several)
        if disposition == "batch":
            for item in token:
                NetCheck.ensure_not_a_result_form(item, place.name)
                if not CompareTypes.between_value_and_type(item, place.type):
                    raise TypeError(
                        f"Expected token item to be of type {place.type} in {place.name}, got {type(item)}."
                        f"\nToken item: {item}"
                    )
                if place.nested:
                    NestedNets.ensure_nested_token(item, place)
        elif disposition == "token":
            if not CompareTypes.between_value_and_type(token, place.type):
                raise TypeError(
                    f"Expected token to be of type {place.type} in {place.name}, got {type(token)}."
                    f"\nToken: {token}"
                )
            if place.nested:
                NestedNets.ensure_nested_token(token, place)
        # "nothing" (an empty batch) is always acceptable — it deposits no tokens.

    @staticmethod
    def ensure_resident_token_type_matches_place_type(token: any, place: Place):
        """Validate a token the program puts into a place (``NestedNets.put``) —
        always as one whole token.

        Deliberately does NOT go through value_disposition_for_place. That rule is
        about deposits: a list arriving at a scalar place is a batch to unpack. But a
        token put is exactly one token, so 'batch' is a category error here. This
        mirrors Place.check_type_matches_tokens, the place's own construction
        validator, so a put and construction agree.
        """
        NetCheck.ensure_not_a_result_form(token, place.name)
        if not CompareTypes.between_value_and_type(token, place.type):
            raise TypeError(
                f"Expected token to be of type {place.type} in {place.name}, got {type(token)}."
                f"\nToken: {token}"
            )
        if place.nested:
            NestedNets.ensure_nested_token(token, place)

    @staticmethod
    def ensure_keys_land(place: Place, tokens: Iterable[Any]) -> list[dict[str, KeyValue]]:
        """The keys of each token as ``place`` works them out, to be kept with it as
        it lands (``_KeptKeys``), ``[]`` for a place that declares none; raise unless
        each is of its declared kind: ``TypeError`` for a value of another kind,
        ``ValueError`` for a number with a fraction that is not finite. A firing
        that lands such a token fails, and an inject of one is refused, before the
        place changes (``petritype.core.keys.Keys.ensure_landing``)."""
        if not place.keys:
            return []
        from petritype.core.keys import Keys  # the module imports this one
        return Keys.ensure_landing(place, tokens)

    @staticmethod
    def assert_acyclic(net: Net) -> None:
        """Raise ValueError if the net's token flow contains a cycle, naming its path
        (``P1 → T1 → P2 → T2 → P1``).

        Token flow is the directed bipartite graph of the input arcs that take
        (place → transition) and the output arcs (transition → place). The arcs
        that leave their tokens in place are excluded: a read or survey arc moves
        no tokens, so a cycle through one cannot feed itself.

        A reset arc with no least (``list_of="all"``, ``at_least=0``) is excluded
        too, by hand, although it takes: it takes every token, zero or more, so it
        moves nothing guaranteed, and a loop closed only through one cannot keep
        itself going. Each round needs its transition to fire, and that firing is
        paid for by a token it takes through another arc (or the transition is a
        source, which ``assert_no_source_transitions`` names). A transition that
        takes a signal token and empties a queue, with another that puts what it
        let through back into the queue, closes a loop through the reset arc;
        every round costs a signal token, so the net still quiesces, and this check
        passes it. The traffic light
        (``examples/arcs_on_empty_places/traffic_light.py``) empties its waiting
        cars while the light is green and is rejected all the same, for its light:
        ``Change`` takes the light from ``Light`` and puts its next colour back, a
        cycle by design.

        A subnet place is followed through: a token put at one of
        its ports goes on from every port its subnet's own token flow leads it to, at
        any depth, so a cycle that leaves the net at one port and comes back at
        another is found, and so is one inside the subnet that comes back to the port
        it left from (``port_paths``). The name of such a cycle shows the way through
        as ``(inside subnet place 'S')`` between the two ports. A cycle wholly inside
        a subnet, through none of its ports, is the subnet's own: check the subnet.

        Passing proves **no token cycles** — not termination. A transition with no
        input arc that takes a token for sure (a source — possibly fed only by arcs
        that leave their tokens and by reset arcs with no least) can fire
        forever in a perfectly acyclic net. The static termination condition is
        acyclic *and* every transition consumes: pair this with
        ``assert_no_source_transitions``. Nets that legitimately run forever should
        be bounded at run time instead (``RunContext.error_after_n_firings``).
        """
        adjacency = NetCheck.token_flow(net)

        def named(cycle: list[tuple]) -> str:
            """The cycle's nodes, with the way through a subnet between two of its ports."""
            parts: list[str] = []
            for previous, (kind, name) in zip([None, *cycle], cycle):
                if previous is not None and previous[0] == kind == "place" and isinstance(name, Port):
                    parts.append(f"(inside subnet place {name.place!r})")
                parts.append(name if isinstance(name, str) else repr(name))
            return " → ".join(parts)

        # Iterative DFS — a long pipeline must not hit the recursion limit.
        state: dict[tuple, str] = {}  # "visiting" (on the current path) or "done"
        for start in list(adjacency):
            if start in state:
                continue
            state[start] = "visiting"
            path = [start]
            stack = [iter(adjacency.get(start, ()))]
            while stack:
                successor = next(stack[-1], None)
                if successor is None:
                    state[path.pop()] = "done"
                    stack.pop()
                elif state.get(successor) == "visiting":
                    cycle = path[path.index(successor):] + [successor]
                    raise ValueError("Token flow contains a cycle: " + named(cycle))
                elif successor not in state:
                    state[successor] = "visiting"
                    path.append(successor)
                    stack.append(iter(adjacency.get(successor, ())))

    @staticmethod
    def token_flow(net: Net) -> dict[tuple, list[tuple]]:
        """The net's token flow as ``assert_acyclic`` walks it: from each node to the
        nodes a token goes to next, a node being ``("place", key)`` (a port of a
        subnet place by its ``Port`` pair) or ``("transition", name)``, namespaced
        since a place and a transition may share a name. The input arcs that take
        a token for sure and the output arcs are its arcs, and, for each subnet
        place, one from each of its ports to each port the subnet's own flow leads
        there (``port_paths``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading its token flow")
        adjacency: dict[tuple, list[tuple]] = {}
        for transition in net.transitions:
            for arc in transition.inputs:
                if NetCheck.consumes(arc):
                    adjacency.setdefault(("place", arc.place), []).append(("transition", transition.name))
        for transition in net.transitions:
            for arc in transition.outputs:
                adjacency.setdefault(("transition", transition.name), []).append(("place", arc.place))
        for place in net.places:
            if isinstance(place, SubnetPlace):
                for entry, exits in NetCheck.port_paths(place.subnet).items():
                    adjacency.setdefault(("place", Port(place.name, entry)), []).extend(
                        ("place", Port(place.name, exit_)) for exit_ in exits
                    )
        return adjacency

    @staticmethod
    def port_paths(net: Net) -> dict[str, list[str]]:
        """For each port of the net, by name, the ports a token put there can reach
        through the net's token flow (``token_flow``, so through its own subnets'
        ports too, at any depth), in declaration order: the port itself among them
        when a path leads back to it."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the paths between its ports")
        adjacency = NetCheck.token_flow(net)
        ports = [place.name for place in net.places if isinstance(place, Place) and place.port]
        paths: dict[str, list[str]] = {}
        for port in ports:
            seen: set[tuple] = set()
            stack = list(adjacency.get(("place", port), ()))
            while stack:
                node = stack.pop()
                if node not in seen:
                    seen.add(node)
                    stack.extend(adjacency.get(node, ()))
            paths[port] = [other for other in ports if ("place", other) in seen]
        return paths

    @staticmethod
    def consumes(arc: InputArc) -> bool:
        """Whether an input arc takes at least one token whenever its transition
        fires: it takes, and it is not a reset arc with no least."""
        return arc.does == "take" and NetCheck.requires_presence(arc)

    @staticmethod
    def assert_no_source_transitions(net: Net) -> None:
        """Raise ValueError if any transition has no input arc that takes a token
        for sure (``consumes``), naming the offenders. Such a *source* transition
        consumes nothing when it fires (the arcs that leave their tokens don't
        count — read and survey arcs leave the place untouched), so it can
        fire forever and even an acyclic net containing one never quiesces.
        Together with ``assert_acyclic`` this is a static termination proof:
        tokens only flow forward, and every firing consumes at least one.

        A reset arc with no least does not count either, although it takes: it
        takes every token, zero or more, so it may consume nothing, and a
        transition whose only taking arc is such a one is a source. The traffic
        light's ``Go`` (``examples/arcs_on_empty_places/traffic_light.py``) empties
        ``Waiting`` and only reads ``Light``, so this check names it: unguarded, it
        would fire at every green taking nothing. Its guard, green and someone
        waiting, is what makes it safe, which the check cannot see, so that example
        does not call it.

        Deliberate sources (generators, external-input transitions) are
        legitimate — don't assert this on such nets; bound them at run time with
        ``RunContext.error_after_n_firings`` or drive them via
        ``run_indefinitely``.
        """
        sources = [t.name for t in net.transitions if not any(NetCheck.consumes(arc) for arc in t.inputs)]
        if sources:
            raise ValueError(
                "Source transitions (no input arc that takes a token for sure — firing may consume nothing, "
                f"so the net cannot quiesce): {', '.join(sources)}"
            )


class Selection:
    """Functions of how a net chooses which transition to launch:
    among the transitions it offers (``Firable.offer``), firable and able to launch
    now, which share one priority, its selector chooses (``Net.transition_selector``,
    ``Selectors``), or without one its tie-break (``Net.tie_break``). A net has one
    selector, its own, given when it is built."""

    @staticmethod
    def pick(net: Net, offered: list[Transition]) -> Transition:
        """The one of ``offered``, a non-empty list in declared order, that ``net``
        launches: its selector's answer, handed the names and the parameters it asks
        for, as a question (``Questions``), or its tie-break's
        (``default_transition_selector``). ``ValueError`` for a selector that declines
        or answers what it was not offered, an error before launch, as is a selector
        that raises."""
        selector = net.transition_selector
        if selector is None:
            chosen = Questions.ask("selector", None, default_transition_selector, net, offered)
            assert chosen is not None
            return chosen
        names = [transition.name for transition in offered]
        handed = {name: net.params[name] for name in selector.asks}
        answer = Questions.ask("selector", selector.function, selector.call, list(names), **handed)
        if answer is None:
            raise ValueError(
                f"the selector {selector.function!r} declined among {names}; a selector answers one of the "
                f"transitions it is handed"
            )
        if not isinstance(answer, str) or answer not in names:
            raise ValueError(
                f"the selector {selector.function!r} answered {answer!r}, which is not among the transitions it "
                f"was handed, {names}; a selector answers one of their names"
            )
        return offered[names.index(answer)]


def default_transition_selector(net: Net, offered: list[Transition]) -> Optional[Transition]:
    """The net's tie-break (``Net.tie_break``) among ``offered``, transitions in
    declared order that share one priority (``Firable.offer``): the first declared,
    the last declared, or, round robin, the first declared after the cursor, wrapping
    round. Every pick, under any tie-break, moves the net's cursor (``_last_pick``),
    which nothing else moves and only ``"round_robin"`` reads. ``None`` for none
    offered.

    Called by the engine as it chooses (a ``"selector"`` question), it moves the cursor
    of any net. Called otherwise by a body, on a net it holds or a net inside one, it
    is refused with ``HeldByBodyError``, since it would move the
    cursor without a firing; a step of the net that the body makes still chooses with
    it."""
    asked = _ASKED.get()
    if asked is None or asked.kind != "selector":
        EncapsulatedNets.ensure_not_by_its_holder(
            net, "choosing with the default selector, which moves its tie-break cursor", _CURSOR_WHY,
        )
    if not offered:
        return None
    if net.tie_break == "round_robin":
        index = {t.name: position for position, t in enumerate(net.transitions)}
        cursor = net._last_pick
        chosen = None
        if cursor is not None:
            chosen = next((t for t in offered if index.get(t.name, -1) > cursor), None)
        if chosen is None:
            chosen = offered[0]
    else:
        chosen = offered[-1] if net.tie_break == "last_declared" else offered[0]
    net._last_pick = next((position for position, t in enumerate(net.transitions) if t.name == chosen.name), None)
    return chosen


class _EveryIndex(Sequence[int]):
    """The indices below ``length``, in order: the tokens of a place that an arc
    taking or reading every token with no filter is bound to get, which no other arc
    of its transition may share. Its length is known at once, and the indices are
    listed only when they are read, by a firing or by the protocol runner, so that
    asking whether a transition can fire lists no place's tokens. Fixed when the
    binding is made."""

    __slots__ = ("_length", "_listed")

    def __init__(self, length: int) -> None:
        self._length = length
        self._listed: Optional[tuple[int, ...]] = None

    def _indices(self) -> tuple[int, ...]:
        if self._listed is None:
            self._listed = tuple(range(self._length))
        return self._listed

    def __len__(self) -> int:
        return self._length

    def __iter__(self) -> Iterator[int]:
        return iter(self._indices())

    def __getitem__(self, position: Any) -> Any:
        return self._indices()[position]

    def __eq__(self, other: object) -> bool:
        if isinstance(other, _EveryIndex):
            return self._indices() == other._indices()
        if isinstance(other, tuple):
            return self._indices() == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._indices())

    def __repr__(self) -> str:
        return repr(self._indices())


@dataclass(frozen=True)
class BoundIncoming:
    """One incoming (consuming) arc's part of a binding, what it takes from its place: one index,
    or for an arc that takes every remaining token (``takes_every``) all of them,
    listed only when read."""

    arc: InputArc
    place: Place
    indices: Sequence[int]
    takes_every: bool


@dataclass(frozen=True)
class BoundRead:
    """One part of a binding for an arc that leaves its tokens, what it reads from its place: one index, or for
    an arc that reads every remaining token (``takes_every``) all of them, listed
    only when read."""

    arc: InputArc
    place: Place
    indices: Sequence[int]
    takes_every: bool


@dataclass(frozen=True)
class Stage1Binding:
    """A complete, validated binding for a firing's launch, made without changing any place.

    Computed without mutating any place so that the check of whether a transition
    is enabled, what a concurrent run's firings hold (``HeldTokens``), handover
    prediction, and atomic extraction all agree on the exact indices and tokens
    selected.
    """

    incoming: tuple[BoundIncoming, ...]
    reads: tuple[BoundRead, ...]
    # What its arcs that take all leave behind for a place's limit (``PlaceLimits``).
    left_behind: tuple[LeftBehind, ...] = ()
    # How many times a batch firing does its transition, each arc's indices those of
    # the first time, then the second's (``Batches``); 1 for any other firing.
    times: int = 1


class _Accepted:
    """The tokens of one arc's place that its filter accepts, by index, oldest
    first, found only as far as they are asked for: the first candidate costs what
    finding it costs, and each token is asked of the filter once in a search."""

    __slots__ = ("place", "filter", "params", "found", "scanned")

    def __init__(self, arc: InputArc, place: Place, params: Mapping[str, Any]) -> None:
        self.place = place
        self.filter = arc.filter
        self.params = params
        self.found: list[int] = []
        self.scanned = 0

    def at(self, position: int) -> Optional[int]:
        """The index of the ``position``-th token the filter accepts, or ``None``
        when fewer are accepted."""
        from petritype.core.keys import Filtering, Keys  # the module imports this one

        tokens = self.place._tokens
        while len(self.found) <= position and self.scanned < len(tokens):
            index = self.scanned
            self.scanned += 1
            token = tokens[index]
            if self.filter is None or Filtering.keeps(
                self.filter, self.place, token, self.params, Keys.kept_at(self.place, index, token),
            ):
                self.found.append(index)
        return self.found[position] if position < len(self.found) else None

    def every(self) -> list[int]:
        """The index of every token the filter accepts."""
        self.at(len(self.place._tokens))
        return self.found


def _read_at(place: Place, index: int, read: Optional[AbstractSet[int]]) -> bool:
    """Whether the token at ``index`` of ``place`` is one of ``read``, the ids of its
    tokens that firings in flight read (``HeldTokens``)."""
    if not read:
        return False
    ids = place._token_ids
    return index < len(ids) and ids[index] in read


class _ReachRoom:
    """Which tokens of a reaching arc's place have, in the nets they carry, room for
    what the arc's reach puts (``PlaceLimits._short``) and the tokens it removes at
    the least (``PlaceLimits._lacking``): a token whose net lacks either is passed
    over as one its filter refuses is. With ``room`` false only the tokens to remove
    are asked, as in a search without the limits. Each token is asked once in a
    search."""

    __slots__ = ("reaching", "place", "aside", "reserved", "room", "found")

    def __init__(
        self, reaching: _Reaching, place: Place,
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        reserved: Optional[Mapping[int, int]] = None,
        room: bool = True,
    ) -> None:
        self.reaching = reaching
        self.place = place
        self.aside = aside
        self.reserved = reserved
        self.room = room
        self.found: dict[int, bool] = {}

    def fits(self, index: int) -> bool:
        """Whether the token at ``index`` may be taken."""
        found = self.found.get(index)
        if found is None:
            token = self.place._tokens[index]
            found = not PlaceLimits._lacking(self.reaching, token) and (
                not self.room or PlaceLimits._short(self.reaching, token, self.aside, self.reserved) is None
            )
            self.found[index] = found
        return found


class _Pool:
    """The tokens an arc may still choose, by index, oldest first: those its filter
    accepts (``_Accepted``) that no earlier arc of the binding chose, and none the arc
    passes over (``node``, ``_Node.passes_over``), listed only as far as they are asked
    for."""

    __slots__ = ("accepted", "taken", "node", "items", "position")

    def __init__(self, accepted: _Accepted, taken: AbstractSet[int], node: Optional["_Node"] = None) -> None:
        self.accepted = accepted
        self.taken = taken
        self.node = node
        self.items: list[int] = []
        self.position = 0

    def has(self, count: int) -> bool:
        """Whether the pool holds a token at ``count``, so ``count + 1`` tokens or more."""
        while len(self.items) <= count:
            index = self.accepted.at(self.position)
            if index is None:
                return False
            self.position += 1
            if index not in self.taken and (self.node is None or not self.node.passes_over(index)):
                self.items.append(index)
        return True


def _sets_of(pool: _Pool, size: int) -> Iterator[tuple[int, ...]]:
    """The sets of ``size`` tokens of ``pool`` in order of age: the ``size`` oldest
    first, then the next set in lexicographic order of arrival, each listed only
    when it is reached."""
    if size < 1 or not pool.has(size - 1):
        return
    chosen = list(range(size))
    while True:
        yield tuple(pool.items[position] for position in chosen)
        moving = size - 1
        while moving >= 0 and not pool.has(chosen[moving] + size - moving):
            moving -= 1
        if moving < 0:
            return
        chosen[moving] += 1
        for after in range(moving + 1, size):
            chosen[after] = chosen[after - 1] + 1


class _Node:
    """One input arc in the search for a binding (``Bindings``): its place, the
    tokens its filter accepts, and, by position in its part of the search, the
    arcs before it that share its place (``sharers``), the arc whose token it is
    paired with by ``same_key`` (``source``, with the pairs of keys), and the
    designer's guards asked once it is chosen (``checks``). For an arc that takes,
    ``read`` is the ids of its place's tokens that firings in flight read, which it
    passes over (``HeldTokens``); ``None`` when none is read or the arc does not take.
    ``busy`` says it passes over a token whose net, at any depth, has a firing in flight,
    as every arc does in a search for a launch, and ``reserved`` one with a firing
    reserved too, as an arc that takes does unless every token it takes is passed on
    (``whole``, ``PassingOn.whole``) or it cancels what is reserved (``CancelsReserved``). ``gone`` is the indices of its place's tokens set aside
    for firings counted before this one (``EnablingDegrees``), which every arc passes
    over as if they had left the place; ``None`` when none is. ``bound`` is the most
    an arc that takes all may take, which a place's limit sets (``PlaceLimits``), and
    ``left`` how many tokens its filter accepted it left behind for it; ``None`` and
    0 where no limit holds the arc back. ``room`` passes over a token whose nets have
    no room for what the arc's reach declares (``_ReachRoom``), and ``only``, where
    given, every token but those at its indices: the one token a reaching arc is
    given, or the tokens a read arc of a batch firing read the first time
    (``Batches``); ``None`` where neither bears. ``fits`` is asked of the whole
    choice once this arc is chosen, where the places' limits depend on the tokens
    chosen (``Bindings._search``). ``blocking`` is what last held an arc that takes
    all back: the tokens of its set in use, none where it was given too few."""

    __slots__ = (
        "arc", "place", "accepted", "sharers", "transition", "source", "keys", "checks", "lookup", "read", "busy",
        "reserved", "gone", "bound", "left", "room", "only", "fits", "blocking", "accepted_set",
    )

    def __init__(
        self, arc: InputArc, place: Place, params: Mapping[str, Any], transition: str,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        bound: Optional[int] = None,
        room: Optional[_ReachRoom] = None,
        only: Optional[AbstractSet[int]] = None,
        whole: bool = False,
    ) -> None:
        self.arc = arc
        self.place = place
        self.accepted = _Accepted(arc, place, params)
        self.sharers: tuple[int, ...] = ()
        self.transition = transition
        self.source: Optional[int] = None
        self.keys: list[tuple[str, str]] = []
        self.checks: list[tuple[Guard, tuple[int, ...]]] = []
        self.lookup: Optional[dict[tuple, list[int]]] = None
        self.read: Optional[AbstractSet[int]] = (held.get(id(place)) or None) if held and arc.does == "take" else None
        self.busy = held is not None and place.nested
        self.reserved = self.busy and arc.does == "take" and not whole and not arc.cancels_reserved
        self.gone: Optional[AbstractSet[int]] = (aside.get(id(place)) or None) if aside else None
        self.bound = bound
        self.left = 0
        self.room = room
        self.only = only
        self.fits: Optional[Callable[[dict[int, Sequence[int]]], bool]] = None
        self.blocking: tuple[int, ...] = ()
        self.accepted_set: Optional[set[int]] = None

    def passes_over(self, index: int) -> bool:
        """Whether this arc passes over the token at ``index``: one set aside
        (``gone``), one other than ``only``, in a search for a launch one in use
        (``in_use``), and one whose nets have no room for its reach (``room``)."""
        return (
            (self.gone is not None and index in self.gone) or (self.only is not None and index not in self.only)
            or self.in_use(index) or (self.room is not None and not self.room.fits(index))
        )

    def in_use(self, index: int) -> bool:
        """Whether the token at ``index`` is in use in a search for a launch: one a
        firing in flight reads, for an arc that takes, one whose net, at any depth,
        has a firing in flight, for every arc, and one whose net has a firing
        reserved, for an arc that takes, does not pass on every token it takes and
        does not cancel what is reserved."""
        return _read_at(self.place, index, self.read) or (
            self.busy and Containment.busy(self.place._tokens[index], self.reserved)
        )

    def candidates(self, taken: AbstractSet[int], paired: Optional[tuple]) -> Iterator[Sequence[int]]:
        """The choices of tokens this arc may make, in the order the search tries
        them, none of them in ``taken``: for a weight of 1 each free token its
        filter accepts, oldest first; for a higher weight its sets of that many in
        order of age (``_sets_of``); for all the one set of every token its filter
        keeps, or what its filter over all returns, when it meets the arc's least.
        An arc paired by ``same_key`` is offered the tokens whose keys are ``paired``, oldest first,
        looked up; none when ``paired`` is ``None``, a key the source lacks.

        In a search for a launch an arc passes over the tokens ``in_use`` names: a
        survey leaves them out of its set, and an arc that takes all offers nothing
        while one of its set is in use, so that its place keeps none of them once it
        has fired, telling them in ``blocking``. A filter over all is handed no
        token in use, so an arc that takes all with one offers nothing while any
        token the arcs before it left is in use. A token set aside (``gone``) is in
        no arc's set."""
        arc = self.arc
        if self.source is not None:
            if paired is not None:
                for index in self._looked_up().get(paired, ()):
                    if index not in taken and not self.passes_over(index):
                        yield (index,)
            return
        number = Arcs.weight(arc)
        if number != "all":
            passes = self.read or self.busy or self.gone or self.room is not None or self.only is not None
            pool = _Pool(self.accepted, taken, self if passes else None)
            yield from _sets_of(pool, number)
            return
        filter = self.accepted.filter
        gone = self.gone
        self.blocking, self.left = (), 0
        if filter is None:
            every: Sequence[int] = (
                _EveryIndex(len(self.place._tokens)) if gone is None and not taken
                else tuple(
                    index for index in range(len(self.place._tokens))
                    if index not in taken and (gone is None or index not in gone)
                )
            )
        elif filter.over is not None:
            from petritype.core.keys import Filtering  # the module imports this one

            free = [
                index for index in range(len(self.place._tokens))
                if index not in taken and (gone is None or index not in gone)
            ]
            if self.read is not None or self.busy:
                # The filter is handed no token in use: a survey passes over one, and a
                # reset arc waits for it, since its filter cannot be asked of it.
                in_use = [index for index in free if self.in_use(index)]
                if in_use and arc.does == "take":
                    self.blocking = tuple(in_use)
                    return
                free = [index for index in free if index not in in_use]
            chosen = Filtering.choose(
                filter, [self.place._tokens[index] for index in free],
                f"input arc {arc.name!r} of transition {self.transition!r}",
            )
            every = tuple(free[position] for position in chosen)
        else:
            every = tuple(
                index for index in self.accepted.every() if index not in taken and (gone is None or index not in gone)
            )
        if self.room is not None:
            # A token whose nets have no room for the reach is passed over, as its filter would.
            every = tuple(index for index in every if self.room.fits(index))
        if self.bound is not None and len(every) > self.bound:
            # A limit holds the take back: the oldest it may take (``PlaceLimits``).
            self.left = len(every) - self.bound
            every = _EveryIndex(self.bound) if isinstance(every, _EveryIndex) else tuple(every[:self.bound])
        if self.read is not None or self.busy:
            if arc.does == "take":
                self.blocking = tuple(index for index in every if self.in_use(index))
                if self.blocking:
                    return
            else:
                every = tuple(index for index in every if not self.in_use(index))
        if len(every) >= arc.at_least:
            yield every

    def _looked_up(self) -> dict[tuple, list[int]]:
        """For an arc paired by ``same_key``: the tokens its filter accepts, by the
        values of its paired keys, each with its type so that ``1`` is not
        ``True``, oldest first; made once in a search, in one pass over its place. A
        token without a value for one of those keys is never paired, so it is not
        there."""
        if self.lookup is None:
            from petritype.core.keys import Keys  # the module imports this one

            self.lookup = {}
            for index in self.accepted.every():
                values = _paired_values(
                    self.place, index, self.place._tokens[index], [key for _theirs, key in self.keys], Keys,
                )
                if values is not None:
                    self.lookup.setdefault(values, []).append(index)
        return self.lookup

    def handed(self, indices: Sequence[int]) -> Any:
        """What a guard is handed for this arc, what its body is handed: its tokens
        as a list, oldest first, where it declares ``list_of``, else its token."""
        tokens = self.place._tokens
        if NetCheck.hands_a_list(self.arc):
            return [tokens[index] for index in indices]
        return tokens[indices[0]]

    def blocked_by(self, chosen: dict[int, Sequence[int]], group: Sequence["_Node"], tried: bool) -> set[int]:
        """The arcs before this one, by position in ``group``, whose other choices
        might give it a candidate that could do once its candidates are spent,
        ``tried`` saying whether it had any, with the arc its token is paired
        with: the search goes back no further than the latest of them.

        Where it had one, an arc that shares its place and took a token its filter
        accepts, or, for an arc that takes or reads all, given what the arcs before
        it left, one that could take such a token. Where it had none, an arc that
        took a token this one could be given while it could have taken one this
        one cannot, so leaving it one more; where a token in use held back an arc
        that takes all, an arc that could take that token, or, where a limit
        bounds the take, one that took a token its filter accepts, which could
        leave it an older token in place of the one in use. A survey arc
        given too few beside a reset arc that no limit cuts short is left the tokens
        the reset arc's filter refuses, and is judged so. Every arc that shares its
        place where one before it takes or reads all, or its filter is over all;
        and, where its token is paired, every one that took a token its filter
        accepts."""
        why = {self.source} if self.source is not None else set()
        if not self.sharers:
            return why
        filter = self.accepted.filter
        before = [group[position] for position in self.sharers if Arcs.weight(group[position].arc) == "all"]
        reset = before[0] if len(before) == 1 and before[0].arc.does == "take" else None
        if (
            reset is not None and not tried and Arcs.weight(self.arc) == "all" and (filter is None or filter.over is None)
            and reset.bound is None and reset.room is None and reset.only is None
            and (reset.accepted.filter is None or reset.accepted.filter.over is None)
        ):
            taken_by_reset = reset._accepted()

            def left_to_it(index: int) -> bool:
                return self.could_take(index) and index not in taken_by_reset

            return why | {
                position for position in self.sharers
                if group[position] is not reset and any(left_to_it(index) for index in chosen[position])
                and group[position].could_leave(left_to_it)
            }
        if (filter is not None and filter.over is not None) or before:
            return why | set(self.sharers)
        accepted = self._accepted()
        if self.source is not None or (tried and Arcs.weight(self.arc) != "all"):
            return why | {position for position in self.sharers if accepted.intersection(chosen[position])}
        if tried:
            return why | {
                position for position in self.sharers
                if accepted.intersection(chosen[position]) or any(group[position].could_take(index) for index in accepted)
            }
        if self.blocking:
            return why | {
                position for position in self.sharers
                if any(group[position].could_take(index) for index in self.blocking)
                or (self.bound is not None and accepted.intersection(chosen[position]))
            }
        return why | {
            position for position in self.sharers
            if any(self.could_take(index) for index in chosen[position]) and group[position].could_leave(self.could_take)
        }

    def _accepted(self) -> set[int]:
        """The indices of every token this arc's filter accepts, worked out once."""
        if self.accepted_set is None:
            self.accepted_set = set(self.accepted.every())
        return self.accepted_set

    def could_take(self, index: int) -> bool:
        """Whether this arc could be given the token at ``index`` as other arcs
        choose: its filter accepts it and it does not pass it over."""
        return index in self._accepted() and not self.passes_over(index)

    def could_leave(self, usable: Callable[[int], bool]) -> bool:
        """Whether this arc could choose a token that is not ``usable`` to another,
        so leaving that one a token it could use."""
        return any(not self.passes_over(index) and not usable(index) for index in self.accepted.every())


def _paired_values(place: Place, index: int, token: Any, keys: list[str], keys_of: Any) -> Optional[tuple]:
    """The values of ``keys`` of ``token``, resting at ``index`` of ``place``, each
    with its type, or ``None`` when it lacks one: a missing key never pairs."""
    kept = keys_of.kept_at(place, index, token)
    values = []
    for key in keys:
        value = keys_of.one(place, token, key, kept)
        if value is None:
            return None
        values.append((type(value), value))
    return tuple(values)


class Bindings:
    """The search for a binding: the tokens one firing of a transition is given,
    by input arc. A transition is enabled exactly when one exists.

    Inhibitor arcs are asked first and hand nothing. The other arcs are tried in
    declaration order, each arc's candidates in order of age (``_Node.candidates``),
    and the first whole choice that the guard (``Guard``) passes is the binding, so
    runs repeat. An arc is offered no token an earlier arc of the choice took; when
    a later arc finds none, or the guard refuses, the search goes back and tries an
    earlier arc's next candidate. A designer's guard is asked once the arcs it
    names are chosen, and a ``same_key`` is no question: the later arc of the pair
    is offered only the tokens whose key equals the earlier arc's token's, looked
    up. Only the arcs whose choices bear on each other are searched together: arcs
    that share a place, that one guard names, or that ``same_key`` pairs. Every
    other arc takes its first candidate, as it would without the search, and so
    does each arc of a part whose arcs are all of a number, with no filter, no
    guard, no pairing and the same tokens passed over, since its tokens are alike
    to every arc. There is no cap on the search.

    On a place several arcs share, the arcs of a number choose first, in
    declaration order; then a reset arc is given every token its filter accepts
    that none of them chose, and then a survey arc every such token left, whatever
    the order declared (``_order``).

    Given ``held``, the tokens firings in flight read (``HeldTokens``), the search is
    for a firing that can launch now: an arc that takes passes over those tokens,
    since readers share and takers are alone, every arc passes over a token
    whose net, at any depth, has a firing in flight, and an arc that takes one whose
    net has a firing reserved, unless it passes on every token it takes
    (``_Node.in_use``). Without it, it says
    whether the transition is enabled, such tokens still being in their places.
    Given ``aside``, the indices of tokens set aside for firings counted before
    (``EnablingDegrees``), every arc passes over those as if they had left."""

    @staticmethod
    def search(
        transition: Transition,
        place_names_to_nodes: dict[PlaceKey, Place],
        params: Mapping[str, Any],
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        limits: Optional[_Limits] = None,
        reserved: Optional[Mapping[int, int]] = None,
        bounds: Optional[dict[str, _Bound]] = None,
        left: Optional[dict[str, int]] = None,
        removing: Sequence[_Reaching] = (),
        only: Optional[Mapping[str, AbstractSet[int]]] = None,
    ) -> Optional[dict[ArgumentName, Sequence[int]]]:
        """The indices each input arc of ``transition`` that is no inhibitor arc is
        given, by its name, or ``None`` when there is no binding. ``held`` is the
        ids of the tokens firings in flight read, and ``aside`` the indices of those
        set aside, by the ``id`` of their place; ``only`` the tokens an arc may
        choose among, by its name, where it is given them (``_Node``).

        With ``limits`` the binding fits the places' limits (``PlaceLimits``): an arc
        that takes all takes no more than its ``bounds`` allow, the oldest first,
        writing into ``left`` how many it left behind, by its name; and a firing that
        would leave a place below its minimum or find no room is no binding: the
        search goes back where the limits refuse a choice, so the binding is the
        first that fits. ``reserved`` is what firings counted before hold, as
        ``aside`` is.

        An arc whose reach declares a most passes over a token whose nets have no
        room for it, and one whose reach removes at least 1 a token whose nets lack
        the tokens to remove (``_ReachRoom``); without ``limits``, the reaching arcs
        ``removing`` only the latter, as a filter refuses a token whatever the
        limits. Where an entry's number follows an arc that takes all, which tokens
        it takes bears on that arc's bound: the search is made with each token the
        reaching arc may take in turn, oldest first, that arc bound by the room in
        the token's nets, and ``bounds`` is updated with the bound of the binding
        found (``_search_following``)."""
        rooms = {
            reaching.arc.name: _ReachRoom(reaching, place_names_to_nodes[reaching.arc.place], aside, reserved)
            for reaching in (limits.reaching if limits is not None else ())
        }
        if limits is None:
            rooms = {
                reaching.arc.name: _ReachRoom(reaching, place_names_to_nodes[reaching.arc.place], room=False)
                for reaching in removing if reaching.removes
            }
        fits: Optional[Callable[[Mapping[str, Sequence[int]]], bool]] = None
        if limits is not None:
            def fits(chosen: Mapping[str, Sequence[int]]) -> bool:
                counts = {name: len(indices) for name, indices in chosen.items()}
                return PlaceLimits._held_back(limits, counts, aside, reserved) is None

        if limits is not None and any(reaching.follows for reaching in limits.reaching):
            return Bindings._search_following(
                transition, place_names_to_nodes, params, held, aside, limits, reserved, bounds, left, rooms, only,
                fits,
            )
        return Bindings._search(
            transition, place_names_to_nodes, params, held, aside, bounds, left, rooms, only, fits,
        )

    @staticmethod
    def _search_following(
        transition: Transition,
        place_names_to_nodes: dict[PlaceKey, Place],
        params: Mapping[str, Any],
        held: Optional[Mapping[int, AbstractSet[int]]],
        aside: Optional[Mapping[int, AbstractSet[int]]],
        limits: _Limits,
        reserved: Optional[Mapping[int, int]],
        bounds: Optional[dict[str, _Bound]],
        left: Optional[dict[str, int]],
        rooms: Mapping[str, _ReachRoom],
        given: Optional[Mapping[str, AbstractSet[int]]] = None,
        fits: Optional[Callable[[Mapping[str, Sequence[int]]], bool]] = None,
    ) -> Optional[dict[ArgumentName, Sequence[int]]]:
        """``_search`` where a reach entry's number follows an arc that takes all:
        each reaching arc that has such an entry, which takes one token, is given
        each token in turn, oldest first, and the arc it follows is bound by the
        room in that token's nets (``PlaceLimits._follow_bounds``) as well as by
        ``bounds``; the first binding found that ``fits`` is the binding, and
        ``bounds`` is updated with the bounds it was found under."""
        following = [reaching for reaching in limits.reaching if reaching.follows]

        def attempt(
            at: int, only: dict[str, AbstractSet[int]], now: dict[str, _Bound],
        ) -> Optional[dict[ArgumentName, Sequence[int]]]:
            if at == len(following):
                if left is not None:
                    left.clear()
                found = Bindings._search(
                    transition, place_names_to_nodes, params, held, aside, now, left, rooms, only, fits,
                )
                if found is not None and bounds is not None:
                    bounds.update(now)
                return found
            reaching = following[at]
            place, room = place_names_to_nodes[reaching.arc.place], rooms[reaching.arc.name]
            for index in range(len(place._tokens)):
                if not room.fits(index):
                    continue
                narrowed = dict(now)
                cut = PlaceLimits._follow_bounds(
                    reaching, place._tokens[index], place._token_ids[index], aside, reserved,
                )
                for name, bound in cut.items():
                    if name not in narrowed or bound.most < narrowed[name].most:
                        narrowed[name] = bound
                found = attempt(at + 1, {**only, reaching.arc.name: frozenset((index,))}, narrowed)
                if found is not None:
                    return found
            return None

        return attempt(0, dict(given or {}), dict(bounds or {}))

    @staticmethod
    def _search(
        transition: Transition,
        place_names_to_nodes: dict[PlaceKey, Place],
        params: Mapping[str, Any],
        held: Optional[Mapping[int, AbstractSet[int]]],
        aside: Optional[Mapping[int, AbstractSet[int]]],
        bounds: Optional[Mapping[str, _Bound]],
        left: Optional[dict[str, int]],
        rooms: Optional[Mapping[str, _ReachRoom]] = None,
        only: Optional[Mapping[str, AbstractSet[int]]] = None,
        fits: Optional[Callable[[Mapping[str, Sequence[int]]], bool]] = None,
    ) -> Optional[dict[ArgumentName, Sequence[int]]]:
        """``search`` with ``fits``, the places' limits as a question of the whole
        choice, where given; ``rooms`` the reaching arcs' ``_ReachRoom`` and
        ``only`` the tokens an arc is given, by its name.

        The limits bear on which tokens are chosen only where an arc that takes all
        shares its place with an arc of a number, whose choice says how many it
        gets. The parts of the search with such a place are searched last, as one,
        ``fits`` asked as their last arc is chosen; with none, ``fits`` is asked
        once, of the binding found."""
        guard = transition.guard
        arcs = [arc for arc in transition.inputs if arc.does != "inhibit"]
        if guard is None and len({arc.place for arc in arcs}) == len(arcs):
            alone = Bindings._each_first(
                transition, arcs, place_names_to_nodes, params, held, aside, bounds, left, rooms, only,
            )
            return Bindings._fitting(alone, fits, left)
        whole: frozenset[str] = frozenset()  # ``PassingOn.whole``, worked out where an arc needs it
        if held is not None and any(
            arc.does == "take" and not arc.cancels_reserved and place_names_to_nodes[arc.place].nested for arc in arcs
        ):
            whole = PassingOn.whole(transition)
        nodes = [
            _Node(
                arc, place_names_to_nodes[arc.place], params, transition.name, held, aside,
                bounds[arc.name].most if bounds and arc.name in bounds else None,
                rooms.get(arc.name) if rooms else None,
                only.get(arc.name) if only else None,
                arc.name in whole,
            )
            for arc in arcs
        ]
        position_of = {node.arc.name: position for position, node in enumerate(nodes)}
        # Which arcs bear on each other, as a union of positions.
        joined = list(range(len(nodes)))

        def root(position: int) -> int:
            while joined[position] != position:
                joined[position] = joined[joined[position]]
                position = joined[position]
            return position

        def join(positions: Iterable[int]) -> None:
            listed = list(positions)
            for position in listed[1:]:
                joined[root(position)] = root(listed[0])

        on_place: dict[PlaceKey, list[int]] = {}
        for position, node in enumerate(nodes):
            on_place.setdefault(node.arc.place, []).append(position)
        for positions in on_place.values():
            join(positions)
        designers: list[tuple[Guard, tuple[int, ...]]] = []
        pairs: list[tuple[int, str, int, str]] = []
        for part in GuardParts.of(guard) if guard is not None else ():
            if part.function == "same_key":
                (first, second) = part.arcs or ()
                ends = sorted([(position_of[first.arc], first.key), (position_of[second.arc], second.key)])
                pairs.append((ends[0][0], ends[0][1], ends[1][0], ends[1][1]))
                join((ends[0][0], ends[1][0]))
            else:
                asked = tuple(position_of[name] for name in part.asks if name in position_of)
                designers.append((part, asked))
                join(asked)

        for part, asked in designers:
            if not asked and not Bindings._passes(transition, part, {}, nodes, params):
                return None
        groups: dict[int, list[int]] = {}
        for position in range(len(nodes)):
            groups.setdefault(root(position), []).append(position)
        parts: list[list[int]] = []
        varying: list[int] = []
        for positions in groups.values():
            ordered = Bindings._order(nodes, positions)
            if fits is not None and any(
                Arcs.weight(nodes[position].arc) == "all"
                and any(Arcs.weight(nodes[other].arc) != "all" for other in on_place[nodes[position].arc.place])
                for position in ordered
            ):
                varying.extend(ordered)
            else:
                parts.append(ordered)
        if varying:
            parts.append(varying)
        chosen: dict[ArgumentName, Sequence[int]] = {}
        for positions in parts:
            local = {position: at for at, position in enumerate(positions)}
            group = [nodes[position] for position in positions]
            for at, node in enumerate(group):
                node.sharers = tuple(local[other] for other in on_place[node.arc.place] if local[other] < at)
            if positions is varying:
                assert fits is not None

                def whole(picked: dict[int, Sequence[int]], group: list[_Node] = group) -> bool:
                    return fits({**chosen, **{group[at].arc.name: indices for at, indices in picked.items()}})

                group[-1].fits = whole
            for early, early_key, late, late_key in pairs:
                if late in local:
                    group[local[late]].source = local[early]
                    group[local[late]].keys.append((early_key, late_key))
            for part, asked in designers:
                if asked and asked[0] in local:
                    group[max(local[position] for position in asked)].checks.append(
                        (part, tuple(local[position] for position in asked)),
                    )
            found = Bindings._search_group(transition, group, params)
            if found is None:
                return None
            for node, indices in zip(group, found):
                chosen[node.arc.name] = indices
                if left is not None and node.left:
                    left[node.arc.name] = node.left
        return chosen if varying else Bindings._fitting(chosen, fits, left)

    @staticmethod
    def _fitting(
        chosen: Optional[dict[ArgumentName, Sequence[int]]],
        fits: Optional[Callable[[Mapping[str, Sequence[int]]], bool]],
        left: Optional[dict[str, int]],
    ) -> Optional[dict[ArgumentName, Sequence[int]]]:
        """``chosen`` where it fits the places' limits (``fits``), else ``None``,
        with nothing left behind."""
        if chosen is None or fits is None or fits(chosen):
            return chosen
        if left is not None:
            left.clear()
        return None

    @staticmethod
    def _order(nodes: Sequence[_Node], positions: Sequence[int]) -> list[int]:
        """``positions`` of ``nodes`` in the order the search chooses them: as
        declared, but that on a place several arcs share an arc that takes all comes
        after every arc of a number there, and an arc that reads all after those and
        after the arc that takes all, so that each is given what the arcs before it
        left (``arcs.md`` 10)."""

        def place_in_order(position: int) -> tuple[int, int, int]:
            arc = nodes[position].arc
            if Arcs.weight(arc) != "all":
                return (position, 0, position)
            after = [
                other for other in positions
                if nodes[other].arc.place == arc.place and other != position and (
                    Arcs.weight(nodes[other].arc) != "all" or (arc.does == "read" and nodes[other].arc.does == "take")
                )
            ]
            return (max([position, *after]), 1 if arc.does == "take" else 2, position)

        return sorted(positions, key=place_in_order)

    @staticmethod
    def _each_first(
        transition: Transition, arcs: list[InputArc], place_names_to_nodes: dict[PlaceKey, Place], params: Mapping[str, Any],
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        bounds: Optional[Mapping[str, _Bound]] = None,
        left: Optional[dict[str, int]] = None,
        rooms: Optional[Mapping[str, _ReachRoom]] = None,
        only: Optional[Mapping[str, AbstractSet[int]]] = None,
    ) -> Optional[dict[ArgumentName, Sequence[int]]]:
        """The binding of arcs on places of their own with no guard: each arc's
        first candidate, which is what the search would choose, found without its
        bookkeeping, but for an arc that takes from a place some of whose tokens are
        read (``held``), or on a place some of whose tokens are set aside
        (``aside``), whose candidates pass over them, an arc that takes all whose
        take a limit holds back (``bounds``), which takes the oldest it may, and an
        arc whose reach looks at its tokens' nets (``rooms``) or that is given one
        tokens (``only``)."""
        from petritype.core.keys import Filtering, Keys  # the module imports this one

        chosen: dict[ArgumentName, Sequence[int]] = {}
        whole: Optional[frozenset[str]] = None  # ``PassingOn.whole``, worked out where an arc needs it
        for arc in arcs:
            place = place_names_to_nodes[arc.place]
            filter = arc.filter
            bound = bounds.get(arc.name) if bounds else None
            room = rooms.get(arc.name) if rooms else None
            one = only.get(arc.name) if only else None
            if (
                (held and arc.does == "take" and held.get(id(place))) or (held is not None and place.nested)
                or (aside and aside.get(id(place))) or bound is not None or room is not None or one is not None
            ):
                if whole is None and held is not None and place.nested and arc.does == "take" \
                        and not arc.cancels_reserved:
                    whole = PassingOn.whole(transition)
                node = _Node(
                    arc, place, params, transition.name, held, aside, None if bound is None else bound.most, room, one,
                    whole is not None and arc.name in whole,
                )
                first = next(node.candidates(frozenset(), None), None)
                if first is None:
                    return None
                chosen[arc.name] = first
                if left is not None and node.left:
                    left[arc.name] = node.left
                continue
            number = Arcs.weight(arc)
            if number == "all":
                if filter is None:
                    every: Sequence[int] = _EveryIndex(len(place._tokens))
                else:
                    every = next(_Node(arc, place, params, transition.name).candidates(frozenset(), None), ())
                if len(every) < arc.at_least:
                    return None
            elif filter is None:
                if len(place._tokens) < number:
                    return None
                every = tuple(range(number))
            else:
                found = []
                for index, token in enumerate(place._tokens):
                    if Filtering.keeps(filter, place, token, params, Keys.kept_at(place, index, token)):
                        found.append(index)
                        if len(found) == number:
                            break
                if len(found) < number:
                    return None
                every = tuple(found)
            chosen[arc.name] = every
        return chosen

    @staticmethod
    def _passes(
        transition: Transition, part: Guard, chosen: dict[int, Sequence[int]], group: list[_Node], params: Mapping[str, Any],
    ) -> bool:
        """Whether the designer's guard ``part`` passes the choice ``chosen`` of the
        arcs of ``group``, by position: it is handed each arc it names, and each
        parameter as it stands, asked as a question (``Questions``)."""
        by_name = {node.arc.name: at for at, node in enumerate(group)}
        handed = {}
        for name in part.asks:
            at = by_name.get(name)
            handed[name] = group[at].handed(chosen[at]) if at is not None else params[name]
        if part.call is None:
            raise ValueError(f"guard {part.function!r} is a standard guard, with no function of a designer's")
        return bool(Questions.ask("guard", transition.name, part.call, **handed))

    @staticmethod
    def _search_group(transition: Transition, group: list[_Node], params: Mapping[str, Any]) -> Optional[list[Sequence[int]]]:
        """The first choice for the arcs of ``group``, in order, or ``None``. With
        arcs of a number that have no filter, no guard and no pairing, and pass over
        the same tokens, each arc's first candidate; otherwise the search, going
        back to the latest earlier arc that bears on the one that found no
        candidate, or that the limits refused (``_Node.fits``)."""
        first_node = group[0]
        alike = (len(group) == 1 and not first_node.checks and first_node.fits is None) or all(
            node.accepted.filter is None and node.source is None and not node.checks and node.fits is None
            and node.room is None and node.only is None and Arcs.weight(node.arc) != "all"
            and node.read is first_node.read and node.reserved == first_node.reserved
            for node in group
        )
        chosen: dict[int, Sequence[int]] = {}

        def taken_before(at: int) -> set[int]:
            taken: set[int] = set()
            for before in group[at].sharers:
                taken.update(chosen[before])
            return taken

        def paired(at: int) -> Optional[tuple]:
            node = group[at]
            if node.source is None:
                return None
            from petritype.core.keys import Keys  # the module imports this one

            source = group[node.source]
            index = chosen[node.source][0]
            token = source.place._tokens[index]
            return _paired_values(source.place, index, token, [theirs for theirs, _mine in node.keys], Keys)

        if alike:
            for at, node in enumerate(group):
                first = next(node.candidates(taken_before(at), paired(at)), None)
                if first is None:
                    return None
                chosen[at] = first
            return [chosen[at] for at in range(len(group))]

        def tried(at: int) -> Optional[set[int]]:
            """``None`` when the arcs from ``at`` on have a choice, the choices before
            it standing; otherwise the earlier arcs, by position, that the failure
            depends on."""
            if at == len(group):
                return None
            node = group[at]
            why: set[int] = set()
            had = False
            for candidate in node.candidates(taken_before(at), paired(at)):
                had = True
                chosen[at] = candidate
                refused = next(
                    (asked for part, asked in node.checks if not Bindings._passes(transition, part, chosen, group, params)),
                    None,
                )
                if refused is not None:
                    why.update(refused)
                    continue
                if node.fits is not None and not node.fits(chosen):
                    why.update(range(at))
                    continue
                below = tried(at + 1)
                if below is None:
                    return None
                if at not in below:
                    del chosen[at]
                    return below
                why |= below
            chosen.pop(at, None)
            why |= node.blocked_by(chosen, group, had)
            why.discard(at)
            return why

        if tried(0) is not None:
            return None
        return [chosen[at] for at in range(len(group))]


class Copies:
    """Functions that say what a body is handed for a token it takes or reads:
    the token itself when its type is frozen, and a deep copy otherwise.
    A copy of a token that carries nets shares them: the token's own
    data is handed like any token's, and only the nets are the very same, never
    copied. The token itself stays the engine's, to be put back where it was if the
    firing fails, or left as it was by a read, whatever the body does to its copy.

    Frozen is judged from the token's own class, through every field:

    - exactly ``None``, ``bool``, ``int``, ``float``, ``complex``, ``str``, ``bytes``,
      ``Decimal``, ``Fraction``, ``UUID`` and the ``datetime`` module's ``date``,
      ``datetime``, ``time``, ``timedelta`` and ``timezone``: a subclass may carry
      attributes of its own; and a member of an ``Enum``, whose copy is itself;
    - a ``Shared``, whose value the designer has said a body leaves unchanged;
    - a ``tuple`` or a ``frozenset`` whose members are frozen, judged each time; a
      subclass of ``tuple`` whose instances have no attributes of their own, a
      named tuple say, is a tuple, since they hold nothing but their members;
    - a frozen dataclass, or a pydantic model with ``frozen=True`` that forbids or
      ignores extra fields and has no private attributes (each of which can change
      on a frozen model), whose fields are all annotated with frozen types: one of
      the above, ``Shared[...]`` whatever it holds, a ``tuple[...]`` or
      ``frozenset[...]`` of them, an ``Optional`` or a union of them, a ``Literal``,
      or another such class. A class that refers to itself is frozen when nothing
      else in it says otherwise.

    A class is judged once per net and remembered there (``Net._frozen``). Anything
    else is copied, and a copy that raises is an error before launch, which takes
    nothing and fails no firing.
    A copy of a ``Shared`` is the ``Shared`` itself, so a copied token shares its
    shared fields with the original, and a value that cannot be copied, a lock say,
    can travel in one. A frozen class is judged by its annotations: a value of
    another type put in a field that does not check it is the designer's to answer
    for.
    """

    @staticmethod
    def handed(token: Any, judged: dict[type, bool], memo: dict[int, Any]) -> Any:
        """What a body is handed for ``token``: the token itself when it is frozen
        (``frozen``), else its deep copy, made with ``memo``, one per firing, so that
        what the firing's tokens share they share in the copies. The copy of a token
        that carries nets shares them: each net is the very net
        the token carries, so a token that is a net is handed as itself."""
        if Copies.frozen(token, judged):
            return token
        if NestedNets.holds_nets(token):
            try:
                carried = NestedNets.of(token).values()
            except TypeError:  # a token whose answer is no dict of nets lends none (``EncapsulatedNets.nets_lent``)
                carried = ()
            for net in carried:
                memo[id(net)] = net
        return deepcopy(token, memo)

    @staticmethod
    def frozen(token: Any, judged: dict[type, bool]) -> bool:
        """Whether ``token`` can never change: judged from its class, a tuple's or a
        frozen set's from its members, ``judged`` holding the classes judged before."""
        kind = type(token)
        if kind in _FROZEN_TYPES or isinstance(token, Enum):
            return True
        if kind is frozenset or (issubclass(kind, tuple) and kind.__dictoffset__ == 0):
            return all(Copies.frozen(member, judged) for member in token)
        return Copies.frozen_class(kind, judged)

    @staticmethod
    def frozen_class(kind: type, judged: dict[type, bool]) -> bool:
        """Whether every instance of ``kind`` is frozen, judged once and kept in
        ``judged``. A class met again while it is being judged is taken as frozen,
        so a verdict of frozen made under that assumption is kept only when the class
        asked about is frozen; a verdict of not frozen always holds."""
        known = judged.get(kind)
        if known is not None:
            return known
        found: dict[type, bool] = {}
        frozen = Copies._judged(kind, judged, found, set())
        for each, verdict in found.items():
            if frozen or not verdict:
                judged[each] = verdict
        judged[kind] = frozen
        return frozen

    @staticmethod
    def _judged(kind: type, judged: dict[type, bool], found: dict[type, bool], judging: set[type]) -> bool:
        """``frozen_class`` of one class, inside the judgement of another."""
        if kind in _FROZEN_TYPES or issubclass(kind, Enum):
            return True
        for verdicts in (judged, found):
            if kind in verdicts:
                return verdicts[kind]
        if kind in judging:
            return True
        judging.add(kind)
        fields = Copies._fields(kind)
        frozen = fields is not None and all(
            Copies._frozen_annotation(annotation, judged, found, judging) for annotation in fields
        )
        judging.discard(kind)
        found[kind] = frozen
        return frozen

    @staticmethod
    def _fields(kind: type) -> Optional[list[Any]]:
        """The annotations of the fields of a frozen dataclass, a frozen pydantic
        model or a named tuple, or ``None`` for a class that is none of these, or
        whose annotations cannot be read."""
        try:
            if issubclass(kind, BaseModel):
                config = kind.model_config
                if not config.get("frozen") or config.get("extra") == "allow" or kind.__private_attributes__:
                    return None
                return [info.annotation for info in kind.model_fields.values()]
            if dataclasses.is_dataclass(kind):
                if not kind.__dataclass_params__.frozen:  # type: ignore[attr-defined]
                    return None
                hints = get_type_hints(kind)
                return [hints[each.name] for each in dataclasses.fields(kind)]
            if issubclass(kind, tuple) and kind.__dictoffset__ == 0 and hasattr(kind, "_fields"):
                hints = get_type_hints(kind)
                return [hints.get(name, Any) for name in kind._fields]  # type: ignore[attr-defined]
        except Exception:
            return None
        return None

    @staticmethod
    def _frozen_annotation(
        annotation: Any, judged: dict[type, bool], found: dict[type, bool], judging: set[type],
    ) -> bool:
        """Whether every value of a field annotated ``annotation`` is frozen."""
        def each(annotations: Iterable[Any]) -> bool:
            return all(Copies._frozen_annotation(member, judged, found, judging) for member in annotations)

        if annotation is None:
            return True
        if isinstance(annotation, TypeAliasType):
            return each([annotation.__value__])
        supertype = getattr(annotation, "__supertype__", None)  # a NewType
        if supertype is not None:
            return each([supertype])
        origin, arguments = get_origin(annotation), get_args(annotation)
        if origin is Annotated:
            return each(arguments[:1])
        if origin is Union or origin is UnionType:
            return each(arguments)
        if origin is Literal:
            return all(type(value) in _FROZEN_TYPES or isinstance(value, Enum) for value in arguments)
        if origin is Shared:
            return True
        if origin is tuple:
            # ``typing.Tuple`` bare says nothing of its members, as ``tuple[()]`` says there are none.
            return annotation is not typing.Tuple and each(argument for argument in arguments if argument is not Ellipsis)
        if origin is frozenset:
            return bool(arguments) and each(arguments)
        if origin is None and isinstance(annotation, type) and annotation not in (tuple, frozenset):
            return Copies._judged(annotation, judged, found, judging)
        return False


class PassingOn:
    """Functions that land what a body passes on (``PassOn``): the
    token the engine kept, moved to the output's place as its newest token, or, to
    the place it was taken from, back where it stood, with its id
    while it stays in its net. A ``PassOn`` names a token by the object the body
    was handed for it (``FiringTokenIds.given``); one object stands for several
    tokens only when they are the very same frozen object, and is then passed on
    once for each, in the order taken. A token copied for the body must be one the
    engine can compare with its copy (``comparable``), so that no change to a copy
    is lost silently."""

    @staticmethod
    def whole(transition: Transition) -> frozenset[str]:
        """The input arcs of ``transition`` every token of which its firing passes on,
        by name, as its declarations guarantee when it is built: an output arc passes
        the arc on with nothing else declared, so it carries all of them; or a reach
        entry does, with nothing else declared, of an arc whose own tokens are all
        passed on so, keeping the net they move into in the tree. A firing that
        passes on fewer fails as it lands, its tokens put back. Such an arc takes a
        token whose net has a firing reserved (``HeldTokens.in_use``), as one that
        cancels what is reserved does (``CancelsReserved``), which counts for no
        reach entry here: the net its tokens carry may leave the tree."""

        def plain(declared: Union[OutputArc, Reach]) -> bool:
            return declared.count is None and declared.at_least is None and declared.at_most is None

        whole = {arc.passes_on for arc in transition.outputs if arc.passes_on is not None and plain(arc)}
        while True:
            more = {
                entry.passes_on
                for arc in transition.inputs if arc.name in whole
                for entry in arc.reaches if entry.passes_on is not None and plain(entry)
            } - whole
            if not more:
                return frozenset(whole)
            whole |= more

    @staticmethod
    def comparable(kind: type, judged: dict[type, bool]) -> bool:
        """Whether a token of class ``kind`` can be passed on: its class has an
        ``==`` other than ``object``'s, its own or inherited, so a copy is compared;
        or it is frozen (``Copies``, ``Shared`` among them), so it is handed over as
        itself. A class whose tokens carry nets is judged so too,
        its copies sharing the nets. ``judged`` holds the classes judged
        frozen before."""
        return kind.__eq__ is not object.__eq__ or Copies.frozen_class(kind, judged)

    @staticmethod
    def why_not(kind: type) -> str:
        """Why a token of class ``kind`` cannot be passed on, and the three ways out."""
        name = kind.__qualname__
        return (
            f"a {name} is neither frozen nor has an == other than object's, so the engine cannot tell whether "
            f"the body changed its copy, and a change would be lost. Define __eq__ on {name}, make it frozen (a "
            f"frozen dataclass or pydantic model whose fields are frozen), or put its data in a Shared field"
        )

    @staticmethod
    def bare(value: Any) -> Any:
        """``value`` as the tokens it stands for, for checking types and routing: a
        ``PassOn`` read as what it holds, and so is each one in a list."""
        if isinstance(value, PassOn):
            return value.token
        if isinstance(value, list) and any(isinstance(element, PassOn) for element in value):
            return [element.token if isinstance(element, PassOn) else element for element in value]
        return value

    @staticmethod
    def handed(firing_ids: Optional[FiringTokenIds]) -> dict[int, list[tuple[ArgumentName, int]]]:
        """Each object the body was handed for a token the firing took, by its
        identity: the arc that took the token and its index there, in the order
        taken."""
        found: dict[int, list[tuple[ArgumentName, int]]] = {}
        for name, given in (firing_ids.given if firing_ids is not None else {}).items():
            for index, handed in enumerate(given):
                found.setdefault(id(handed), []).append((name, index))
        return found

    @staticmethod
    def claim(
        passed: PassOn,
        handed: dict[int, list[tuple[ArgumentName, int]]],
        claimed: set[tuple[ArgumentName, int]],
        taken: dict[ArgumentName, Any],
        along: Optional[ArgumentName] = None,
    ) -> tuple[ArgumentName, int]:
        """The token ``passed`` passes on, by its arc and index, added to
        ``claimed``; ``handed`` is as ``handed`` gives it, and ``taken`` the tokens
        kept (``FiringTokenIds.taken``). One object handed for tokens of two arcs,
        a frozen one, stands first for a token of ``along``, the input arc whose
        tokens its output arc passes on. ``ValueError`` for an object the firing did
        not take, a token already passed on, and a copy that differs from the token
        kept (``ensure_unchanged``)."""
        found = handed.get(id(passed.token), [])
        free = [each for each in found if each not in claimed]
        free = [each for each in free if each[0] == along] or free
        if not free:
            if found:
                raise ValueError(
                    f"PassOn of {passed.token!r} a second time: a token taken once is passed on once, along one arc"
                )
            raise ValueError(
                f"PassOn of {passed.token!r}, which this firing did not take: a body passes on only an object it "
                f"was handed for a token it took, never one it read or made"
            )
        name, index = free[0]
        PassingOn.ensure_unchanged(passed.token, taken[name][index])
        claimed.add((name, index))
        return name, index

    @staticmethod
    def ensure_unchanged(handed: Any, kept: Any) -> None:
        """``ValueError`` unless the copy the body was handed is equal to the token
        the engine kept; a comparison that raises, or whose answer has no truth
        value, fails too, and so does a copy whose class has only ``object``'s
        ``==`` (``comparable``). A token handed as itself, a frozen one or a net,
        needs no comparison, and a ``Shared`` compares by identity. The copy of a
        token that carries nets must carry the very same nets, by name, or it fails
        (``ensure_same_nets``); compared after that, a net is the same object on
        both sides, which a dict, a list or a tuple of fields takes as equal without
        comparing the nets."""
        if handed is kept:
            return
        if NestedNets.holds_nets(kept):
            PassingOn.ensure_same_nets(handed, kept)
        if type(kept).__eq__ is object.__eq__:
            raise ValueError(f"PassOn of a {type(kept).__qualname__}: {PassingOn.why_not(type(kept))}")
        try:
            same = bool(handed == kept)
        except Exception as error:
            raise ValueError(
                f"PassOn of a {type(kept).__name__} could not be compared with the token taken "
                f"({type(error).__name__}: {error}), so a change to it could be lost; a changed token is a new one, "
                f"returned without PassOn"
            ) from error
        if not same:
            raise ValueError(
                f"PassOn of a {type(kept).__name__} the body changed: {PassingOn.words(handed)}, taken as "
                f"{PassingOn.words(kept)}; a changed token is a new one, returned without PassOn"
            )

    @staticmethod
    def words(token: Any) -> str:
        """A token as a message names it: its ``repr``, or for one that carries a
        net its summary (``NestedNets.summary``), which names no net in full."""
        if NestedNets.holds_nets(token):
            try:
                return NestedNets.summary(token)
            except TypeError:
                pass
        return repr(token)

    @staticmethod
    def ensure_same_nets(handed: Any, kept: Any) -> None:
        """``ValueError`` unless the copy a body passes on carries the very nets of
        the token kept, by name: a body cannot put another net in a
        token it passes on, since a token that carries another net is a new one."""
        before = NestedNets.of(kept)
        now = NestedNets.of(handed) if NestedNets.holds_nets(handed) else {}
        if now.keys() != before.keys() or any(now[name] is not net for name, net in before.items()):
            raise ValueError(
                f"PassOn of {NestedNets.summary(kept)}, whose copy carries another net than the token taken: a body "
                f"cannot put another net in a token it passes on. A token that carries another net is a new one, "
                f"returned without PassOn"
            )

    @staticmethod
    def ensure_none_in(value: Any, why: str) -> None:
        """``ValueError``, saying ``why``, if ``value`` is a ``PassOn`` or a list or
        a tuple holding one."""
        if isinstance(value, PassOn) or (
            isinstance(value, (list, tuple)) and any(isinstance(e, PassOn) for e in value)
        ):
            raise ValueError(why)


class CancelsReserved:
    """Functions of an arc that takes and cancels what is reserved
    (``InputArc.cancels_reserved``): the designer's way to consume a token whose
    net, at any depth, has a firing reserved, which an arc that takes otherwise
    passes over unless every token it takes is passed on (``HeldTokens.in_use``). A
    firing in flight there still makes the token in use to it.

    As its firing lands, its body returned and its results fitting, before anything
    lands, every firing reserved in the nets of the tokens the arc took, at any depth,
    is cancelled, whether the token is then consumed or passed on: each fails as
    cancelled, as ``NetOperations.cancel`` fails one, its tokens back in their places
    in that net and the room it held free, its handle's outcome set and its
    ``Failed`` told, all before the firing's own ``Landed``. Nothing else changes
    those nets meanwhile, since the firing holds them (``EncapsulatedNets``). A firing
    that fails cancels nothing: its tokens go back with their reservations standing.
    What the body wrote into those nets lands after the cancel."""

    @staticmethod
    def cancel(net: Net, inputs: Sequence[InputArc], firing_ids: FiringTokenIds) -> list["Firing"]:
        """Cancel, as a firing of ``net`` lands, every firing reserved in the nets the
        tokens of its arcs that declare ``cancels_reserved`` carry (``inputs``, its
        transition's input arcs), and hand back their handles in the order cancelled:
        the arcs in declaration order, each one's tokens in the order taken, a token's
        nets in their declared order; in each net its own reservations in the order
        reserved, then the nets inside it in walk order, each with everything inside
        it before the next, as ``cancel_in_flight`` orders the tree. The nets inside
        a net are walked once its own reservations are cancelled, so the net of a
        token one of them had taken is looked into once that token is back.

        While a token's net is looked into it stands where the token was taken from
        (``Net._taken_from``), so each ``Failed`` there is told to the observers
        around it with ``inside`` and gathered into the record of the net around
        (``NestedNets.lift``), with that step in its way down."""
        from petritype.core.firings import Flights  # the module imports this one

        cancelled: list["Firing"] = []
        for arc in inputs:
            if not arc.cancels_reserved or arc.name not in firing_ids.consumed:
                continue
            _source, ids = firing_ids.consumed[arc.name]
            for token_id, token in zip(ids, firing_ids.taken.get(arc.name, [])):
                for name, carried in CancelsReserved._nets(token):
                    if not KeptAnswers.tree(carried).reserved:
                        continue
                    inside = carried._inside
                    step = None if inside is None else PathStep(inside[1], token_id, name)
                    carried._taken_from = step
                    try:
                        nets = KeptAnswers.depth_first_afresh(carried, lambda inner: KeptAnswers.tree(inner).reserved)
                        for current in nets:
                            for flight in [each for each in current._live.values() if each.reserved]:
                                cancelled.append(Flights.drop(flight, cancelled=True))
                        around = None if step is None else Containment.around(carried)
                        if around is not None and step is not None:
                            NestedNets.lift(around, step, carried)
                    finally:
                        carried._taken_from = None
        return cancelled

    @staticmethod
    def _nets(token: Any) -> list[tuple[str, Net]]:
        """The nets ``token`` carries with their names in it, in their declared order,
        as ``Containment.carried`` finds them."""
        method = getattr(token, NESTED_NETS_METHOD, None)
        if method is None:
            return []
        try:
            nets = method()
        except Exception:
            return []
        return [(name, inner) for name, inner in nets.items() if isinstance(inner, Net)] if isinstance(nets, dict) else []


@dataclass(eq=False)
class BodyWrite:
    """One write a body made into a net it took with its token, recorded on its
    firing and applied as the firing lands (``BodyWrites``): a put
    of ``tokens``, new tokens and ``PassOn``s of tokens the firing took, or a removal
    of the tokens whose ids ``removed`` lists, oldest first. ``net`` is the net
    written and ``place`` its place as the write named it, a port of one of its
    subnet places by the ``Port`` pair. ``keys`` holds, index for index with
    ``tokens``, each one's keys as the put worked them out (``_KeptKeys.landed``),
    stale as it lands if a net it carries changed meanwhile. Passive state."""

    net: Net
    place: PlaceKey
    tokens: list = field(default_factory=list)
    removed: list[int] = field(default_factory=list)
    keys: list[_Kept] = field(default_factory=list)


class BodyWrites:
    """Functions of the rule that what a body writes into a net it took with its
    token lands with its firing.

    A body that took a token with an arc that takes is handed a copy of it that
    shares its nets (``Copies``). What it writes into those nets, or into a net
    inside one, through ``NestedNets.put`` and ``NestedNets.take`` or the runtime's
    ``Extend`` and ``SetTokens``, is checked as it writes, as any write is (the
    place, the type, the keys, the ports the arc reaches and the encapsulation of
    every net around: ``EncapsulatedNets``), and recorded on the firing
    (``FiringTokenIds.writes``) rather than made. As the firing lands the writes
    are checked again with its outputs and made with them, in the order the body
    made them, all or nothing (``NetOperations._add_tokens_to_places``); a firing
    that fails, wherever it fails, makes none, so the nets are as they were. These
    are the only nets of its own tree a body writes (``EncapsulatedNets.ensure_body_may_change``).

    - A body does not see its own writes: the nets stay as they stood until the
      firing lands. A put returns no ids, which the tokens get as they land.
    - A removal hands the body copies of the tokens it removes at once, the
      oldest of the place as it stands, as any handed token, and the tokens leave
      as the firing lands. A removal of a token this body removed already is
      refused as it is asked: the place still shows the token, since the body does
      not see its own removal, and two removals of one token would leave once. So
      is the removal of a token a firing of that net reads, reserved or in flight,
      as anyone's is (``HeldTokens.ensure_free``).
    - A write is checked against a place's capacity as it is made, counting the
      body's earlier writes (``ensure_fits``), and against its minimum only as the
      firing lands, on the whole of the body's writes there (``planned``): a removal
      may be made good by a later put, and one that is not fails the firing.
    - A token the firing took, a net included, is moved into a place by passing it
      on there, ``NestedNets.put(garage, "Bays", [PassOn(bus)])``, where its arc's
      reach passes on its input arc (``Reach``): the token the engine kept lands, compared with the body's copy as for an output
      (``PassingOn``), and takes an id of that net, since ids are per net. A plain
      value put is a new token there.
    - What a body puts and removes is its arc's reach (``Reach``): a put beyond an
      entry's most, or any put where it states a removal and no put, is refused as
      it is made, counting the body's earlier puts there (``ensure_reached``), and
      so is a removal where the entry states none, or beyond its most
      (``ensure_removal_reached``). The number put into and removed from each place
      of each net taken, and whether the tokens put are passed on, are checked as
      the firing lands (``planned``). Where the place has a capacity, the firing
      reserved room for the entry's most less the least it removes as it took the
      token (``PlaceLimits``), which its puts fill once its removals are made.
    - Every net that lands in a token, along an output or in a put, lands once,
      and is one the body built or one a token the firing took or removed carries:
      a net still resting in a place, a read token's included, is refused
      (``ensure_nets_land_once``)."""

    @staticmethod
    def recording(net: Net) -> Optional[FiringTokenIds]:
        """The firing that records a write into the net now: the running body's,
        when it took the token that carries the net, or a net the net is inside
        (``EncapsulatedNets.holding``); ``None`` when a write lands at once."""
        hold = EncapsulatedNets.holding(net)
        return _ACTIVE_FIRING_IDS.get() if hold is not None and hold.does == "take" else None

    @staticmethod
    def ensure_fits(
        firing: FiringTokenIds, net: Net, place_name: PlaceKey, place: Place, adding: int, removing: int, act: str,
    ) -> None:
        """Refuse ``act``, a body's write into ``place`` of a net it took with its
        token that adds ``adding`` tokens and removes ``removing``, where with its
        earlier writes there it would take the place over its capacity
        (``PlaceLimits.ensure_write``), the room its firing reserved there for its
        puts its own: ``PlaceFullError``, kept on the body's holds so that it fails
        the firing. Exact: nothing else changes the net while the body holds it, and
        the writes land together with the firing. The minimum is not judged here: a
        removal may be made good by a later put, so the place is judged on the whole
        of the body's writes as its firing lands (``planned``)."""
        if place.capacity is None:
            return
        before = sum(
            len(write.tokens) - len(write.removed)
            for write in firing.writes if NestedNets.token_place(write.net, write.place) is place
        )
        # The room the firing reserved there for what its body puts (``PlaceLimits``).
        own = sum(coming for held, _out, coming in firing.holds if held is place)
        try:
            PlaceLimits.ensure_write(place, place_name, adding, removing, act, before, keeps=False, own=own)
        except PlaceFullError as refusal:
            EncapsulatedNets.note(net, refusal)
            raise

    @staticmethod
    def ensure_reached(
        firing: FiringTokenIds, net: Net, place_name: PlaceKey, place: Place, adding: int, act: str,
    ) -> None:
        """Refuse ``act``, a body's put of ``adding`` tokens into ``place`` of a net it
        took with its token, where with its earlier puts there it would put more than
        the most its arc's reach entry for the place allows, ``as_many_as`` read with
        what the firing took, any put at all where the entry states a removal and no
        put; or where the entry declares no most and the place has a
        capacity, for which the firing reserved no room. ``ValueError``, kept on the
        body's holds so that it fails the firing. A place no entry names is refused
        before (``EncapsulatedNets.ensure_tokens``)."""
        found = BodyWrites._entry(firing, net, place_name)
        if found is None or not adding:
            return
        hold, entry = found
        named = Arcs.counted_by(entry)
        most = Arcs.allows(entry, len(firing.taken.get(named, ())) if named is not None else None)[1]
        where = f"{_place_words(place_name)} of net {EncapsulatedNets.label(net)!r}"
        if not entry.states_a_put() and entry.states_a_removal():
            refusal = ValueError(
                f"{act} is refused: input arc {hold.arc!r} reaches {where} with what the body removes and no put, "
                f"so the body puts nothing there. Put nothing there, or declare what it puts on the reach as well, "
                f"Arcs.reach({entry.place!r}, count=n, ...)"
            )
        elif most is None:
            if place.capacity is None:
                return
            refusal = ValueError(
                f"{act} is refused: {where} has a capacity of {place.capacity}, and input arc {hold.arc!r} reaches "
                f"it with no most, so its firing reserved no room there. Declare a most on the reach, "
                f"Arcs.reach({entry.place!r}, at_most=n), or as many as an input arc took, "
                f"at_most=Arcs.as_many_as(\"arc\")"
            )
        else:
            before = sum(len(write.tokens) for write in firing.writes if write.net is net and write.place == place_name)
            if before + adding <= most:
                return
            here = "" if named is None else f", {most} here"
            refusal = ValueError(
                f"{act} is refused: input arc {hold.arc!r} reaches {where} with {Arcs.count_words(entry)}{here}, "
                f"and the body would put {before + adding} there. Put no more, or declare a higher most on the "
                f"reach (Arcs.reach)"
            )
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def ensure_removal_reached(
        firing: FiringTokenIds, net: Net, place_name: PlaceKey, removing: int, act: str,
    ) -> None:
        """Refuse ``act``, a body's removal of ``removing`` tokens from a place of a
        net it took with its token, where its arc's reach entry for the place states
        no removal, or where with its earlier removals there it would remove more
        than the entry's most. ``ValueError``, kept on the body's holds so that it
        fails the firing. Judged before whether the tokens are there: a place no
        entry names is refused before (``EncapsulatedNets.ensure_tokens``)."""
        found = BodyWrites._entry(firing, net, place_name)
        if found is None or not removing:
            return
        hold, entry = found
        where = f"{_place_words(place_name)} of net {EncapsulatedNets.label(net)!r}"
        if not entry.states_a_removal():
            refusal = ValueError(
                f"{act} is refused: input arc {hold.arc!r} reaches {where} with no removal, so the body removes "
                f"nothing there. Remove nothing there, or declare what it removes on the reach, "
                f"Arcs.reach({entry.place!r}, ..., removes=n), or removes_at_least and removes_at_most"
            )
        else:
            most = Arcs.removals(entry)[1]
            before = sum(len(write.removed) for write in firing.writes if write.net is net and write.place == place_name)
            if most is None or before + removing <= most:
                return
            refusal = ValueError(
                f"{act} is refused: input arc {hold.arc!r} reaches {where} removing {Arcs.removal_words(entry)}, "
                f"and the body would remove {before + removing} there. Remove no more, or declare a higher "
                f"removes_at_most on the reach (Arcs.reach)"
            )
        EncapsulatedNets.note(net, refusal)
        raise refusal

    @staticmethod
    def _entry(firing: FiringTokenIds, net: Net, place_name: PlaceKey) -> Optional[tuple[BodyHold, Reach]]:
        """The hold of ``firing`` on ``net`` set by an arc that takes, and its reach
        entry for ``place_name``; ``None`` where there is none."""
        if isinstance(place_name, Port):
            return None
        for hold in firing.held:
            if hold.net is net and hold.does == "take":
                entry = hold.reaches.get(place_name)
                return None if entry is None else (hold, entry)
        return None

    @staticmethod
    def put(firing: FiringTokenIds, net: Net, place_name: PlaceKey, tokens: list, keys: Sequence[_Kept]) -> None:
        """Record a put of ``tokens`` at ``place_name`` of the net, checked already,
        with ``keys``, what the check worked out."""
        firing.writes.append(BodyWrite(net, place_name, tokens=list(tokens), keys=list(keys)))

    @staticmethod
    def remove(firing: FiringTokenIds, net: Net, place_name: PlaceKey, place: Place, ids: list[int]) -> None:
        """Record a removal of the tokens of ``ids`` from ``place``, the net's
        place under ``place_name``. ``ValueError``, kept on the body's holds so that
        it fails the firing, for a token this firing removed already."""
        if not ids:
            return
        removed = {
            token_id
            for write in firing.writes if write.removed and NestedNets.token_place(write.net, write.place) is place
            for token_id in write.removed
        }
        if any(token_id in removed for token_id in ids):
            refusal = ValueError(
                f"a removal at {_place_words(place_name)} of a token this body removed already: a body does not "
                f"see its own writes, which land with its firing, so the place still shows the token. Remove "
                f"every token it needs from a place at once"
            )
            EncapsulatedNets.note(net, refusal)
            raise refusal
        firing.writes.append(BodyWrite(net, place_name, removed=list(ids)))

    @staticmethod
    def take(firing: FiringTokenIds, net: Net, place_name: PlaceKey, place: Place, count: int) -> list:
        """Record a removal of the ``count`` oldest tokens of ``place`` (``remove``)
        and hand the body copies of them (``Copies``)."""
        BodyWrites.remove(firing, net, place_name, place, list(place._token_ids[:count]))
        return [Copies.handed(token, net._frozen, firing.memo) for token in place.tokens[:count]]

    @staticmethod
    def planned(
        firing_ids: FiringTokenIds,
        handed: dict[int, list[tuple[ArgumentName, int]]],
        claimed: set[tuple[ArgumentName, int]],
    ) -> list[tuple[BodyWrite, Place, list[Any]]]:
        """Each write of the firing as it will land, checked with nothing changed:
        its place, and for a put the tokens that land, a token passed on by the
        token the engine kept (``PassingOn.claim``, sharing ``handed`` and
        ``claimed`` with the outputs). ``ValueError`` for a token a removal names
        that is no longer in its place; for a token passed on into a place whose
        reach entry does not pass on its input arc, or a new one into a place whose
        entry passes on (``NetCheck.ensure_passed_on_into``); for a number put into
        a place of a net taken that its entry does not allow, none counted
        (``NetCheck.ensure_reach_count``), and so for a number removed
        (``NetCheck.ensure_reach_removal_count``); ``PlaceFullError`` for writes that would
        take a place over its capacity, checked as they were made (``ensure_fits``)
        and again here; and ``BelowMinimumError`` where the body's writes into a
        place, all together, would leave fewer tokens present than before and fewer
        than its minimum, judged only here, so a removal may be made good by a later
        put."""
        plan: list[tuple[BodyWrite, Place, list[Any]]] = []
        # What the writes add to each place with a limit, all together, by its ``id``,
        # with the net the first of them named it in.
        changes: dict[int, tuple[Place, PlaceKey, Net, int]] = {}
        # The arc that handed over each net a reach names, by the net's ``id``, and
        # what the body put into each place it reaches, by the net's ``id`` and the place.
        arcs = {id(net): arc for net, arc in firing_ids.reaching}
        put: dict[tuple[int, PlaceKey], int] = {}
        removed: dict[tuple[int, PlaceKey], int] = {}
        for write in firing_ids.writes:
            place = NestedNets.token_place(write.net, write.place)
            if place.capacity is not None or place.minimum:
                _place, key, written, change = changes.get(id(place), (place, write.place, write.net, 0))
                changes[id(place)] = (place, key, written, change + len(write.tokens) - len(write.removed))
            if write.removed:
                if any(token_id not in place._token_ids for token_id in write.removed):
                    raise ValueError(
                        f"a token the body removed from {_place_words(write.place)} is no longer there, so its "
                        f"removal cannot land"
                    )
                removed[id(write.net), write.place] = removed.get((id(write.net), write.place), 0) + len(write.removed)
                plan.append((write, place, []))
                continue
            arc = arcs.get(id(write.net))
            entry = next((reach for reach in arc.reaches if reach.place == write.place), None) if arc else None
            deposited = []
            for element in write.tokens:
                if isinstance(element, PassOn):
                    name, index = PassingOn.claim(
                        element, handed, claimed, firing_ids.taken, along=entry.passes_on if entry else None,
                    )
                    if arc is not None and entry is not None:
                        NetCheck.ensure_passed_on_into(entry, arc, write.net, name, firing_ids.transition)
                    element = firing_ids.taken[name][index]
                elif arc is not None and entry is not None:
                    NetCheck.ensure_passed_on_into(entry, arc, write.net, None, firing_ids.transition)
                deposited.append(element)
            put[id(write.net), write.place] = put.get((id(write.net), write.place), 0) + len(deposited)
            plan.append((write, place, deposited))
        for net, arc in firing_ids.reaching:
            for entry in arc.reaches:
                if PlaceLimits._own_place(net, entry.place) is not None:
                    # What the body removes is judged first, as it removes first.
                    NetCheck.ensure_reach_removal_count(
                        entry, arc, net, removed.get((id(net), entry.place), 0), firing_ids.transition,
                    )
                    NetCheck.ensure_reach_count(
                        entry, arc, net, put.get((id(net), entry.place), 0), firing_ids.taken, firing_ids.transition,
                    )
        for place, key, written, change in changes.values():
            PlaceLimits.ensure_write(
                place, key, max(change, 0), max(-change, 0), f"the body's writes into {_place_words(key)}, landing",
                keeps=False,
            )
            present = len(place._tokens)
            if place.minimum and change < 0 and present + change < place.minimum:
                raise BelowMinimumError(
                    f"landing the body's writes into net {EncapsulatedNets.label(written)!r}", key, place.minimum,
                    present, present + change, why=_BODY_MINIMUM_WHY,
                )
        return plan

    @staticmethod
    def ensure_nets_land_once(
        landing: Iterable[Any], firing_ids: FiringTokenIds, plan: list,
    ) -> None:
        """``ValueError`` unless every net a landing token carries lands once, and
        is one the body built or one a token the firing took, or removed with a
        write in ``plan``, carries: a net still resting in a place (``Containment.resting``),
        one a token the firing read carries included, cannot be carried on."""
        landed: set[int] = set()
        ours: Optional[set[int]] = None  # the nets of the tokens the firing took or removed, by identity
        for token in landing:
            for net in Containment.carried(token):
                if id(net) in landed:
                    raise ValueError(
                        f"a token that carries a net, {NestedNets.summary(token)}, lands with a net that lands in "
                        f"another token of the same firing: a net lands in at most one token or place per firing"
                    )
                landed.add(id(net))
                if not Containment.resting(net):
                    continue
                if ours is None:
                    ours = {
                        id(each) for tokens in firing_ids.taken.values() for taken in tokens
                        for each in Containment.carried(taken)
                    }
                    ours.update(
                        id(each)
                        for write, place, _deposited in plan
                        for removed, token_id in zip(place.tokens, place._token_ids) if token_id in write.removed
                        for each in Containment.carried(removed)
                    )
                if id(net) not in ours:
                    raise ValueError(
                        f"a token that carries a net, {NestedNets.summary(token)}, lands with a net that rests in a "
                        f"place, net {EncapsulatedNets.label(net)!r}: a new token carries a net the body built, or the "
                        f"net of a token its firing took"
                    )

    @staticmethod
    def _apply(plan: list[tuple[BodyWrite, Place, list[Any]]], firing_ids: FiringTokenIds) -> None:
        """Make the writes of ``plan`` (``planned``), in order: a removal takes its
        tokens out of their place, and a put adds its tokens as the newest of the
        place, with ids from the net whose place it is (``TokenIds.minter``). Each is
        told by the net written, ``Removed`` and ``Added`` under the place as the
        write named it, where that net is observed: kept on the firing
        (``write_events``), each with the firing's id, and told as it lands, once its
        outputs are placed too (``NetEvents._record_landed``)."""
        for write, place, deposited in plan:
            told = NetEvents.observed(write.net)
            for token_id in write.removed:
                _Writers.remove(place, [place._token_ids.index(token_id)])
                if told:
                    firing_ids.write_events.append((write.net, Removed(write.place, token_id, firing_ids.firing)))
            if deposited:
                keys = list(write.keys) if place.keys else None
                minter = TokenIds.minter(write.net, write.place)
                for token_id in TokenIds._append(minter, place, deposited, keys=keys):
                    if told:
                        firing_ids.write_events.append((write.net, Added(write.place, token_id, firing_ids.firing)))


@dataclass
class _Landing:
    """What the outputs of one landing firing share as each is worked out
    (``NetOperations._add_tokens_to_places``): its net, its record and its
    transition's name, the places by name, what its body was handed and what it took
    (``PassingOn.handed``, ``FiringTokenIds.taken``), the frozen types judged, and
    what the outputs so far claimed of the tokens taken, the tokens that carry a net
    by identity and the objects given by identity."""

    net: Optional["Net"]
    firing_ids: Optional["FiringTokenIds"]
    transition: Optional[str]
    place_names_to_nodes: dict[PlaceNodeName, "Place"]
    handed: Any
    taken: Mapping[ArgumentName, Any]
    judged: Any
    claimed: set[tuple[ArgumentName, int]]
    carriers: set[int]
    landed: set[int]


@dataclass(frozen=True)
class _Refused:
    """What stands, where a body ran, for a result the firing fails with as it lands
    (``ResultsByArc.of``): a synchronous body's result, or its placement function's
    answer, that was an awaitable (``AsyncFunctions.hidden``), the coroutine closed;
    or a ``Placement`` a body returned, which no placement function was handed.
    ``words`` say what happened and what to do."""

    words: str


class ResultsByArc:
    """Functions that turn what a body returned into the form landing reads: its
    result by output arc name (``Results``), or a placement (``Placement``):

    - a ``Results`` is the result as it is;
    - a transition with a placement function has its answer, a ``Placement``, as
      the result: the function was asked in flight, handed what the body returned
      (``placed``);
    - a ``Placement`` a body returned is refused: only a placement function gives
      one;
    - a transition with no output arc, a sink, returns ``None``, and so may a body
      whose output arcs allow none: ``None`` gives no arc a token, but one along
      which it is a token (``NetCheck.none_is_a_token_along``), where the body's
      return annotation must admit it (``ensure_none_agrees_with_annotation``);
    - anything else is given by type, along the one output arc whose place it
      lands in (``by_type``).

    What cannot be turned fails the firing as it lands, with the tokens it took
    back in their places, and so does a result that gives an arc a number of
    tokens it does not allow (``NetOperations._add_tokens_to_places``)."""

    @staticmethod
    def placed(transition: Transition, returned: Any) -> Any:
        """What ``transition``'s function returned, ``returned``, as its placement
        function answers it, or as it is where it has none.

        Called where the function ran, right after it returned without failing: on
        its thread, in its task, or on the caller's thread for an inline one
        (``Flights.start``, ``NetOperations._call_inline``). The two are one seat: the
        function's real-time limit counts the time of both, a slow placement function
        is abandoned as a function is, it is asked again at each try, and what it
        raises fails the firing as the function raising would, of kind ``"body"``. It
        is asked even when the firing has meanwhile ended, cancelled or out of time,
        its answer then let go of as the function's result is.

        It is handed ``returned`` and nothing else, and reads no net and changes none:
        it is asked through ``Questions.ask``, so that a change is refused with
        ``ReadOnlyError`` and a reading with ``NotCarriedError``
        (``EncapsulatedNets.ensure_body_may_read``), and its firing fails also when
        it caught the refusal. What it answers is judged as the firing lands (``of``).

        A body that ran as a synchronous function and returned an awaitable, an async
        function hidden behind a synchronous wrapper, is handed to no placement
        function: its coroutine is closed, and the firing fails as it lands, saying so;
        so does one whose placement function answered with an awaitable, and one that
        returned a ``Placement``, which only a placement function gives."""
        if not AsyncFunctions.is_async(transition.function):
            hidden = AsyncFunctions.hidden(returned)
            if hidden is not None:
                return _Refused(
                    f"the body of transition {transition.name!r} returned {hidden}. Give the transition the async "
                    f"function itself, which runs as a task of the event loop"
                )
        placement = transition.placement_function
        if placement is None:
            return returned
        if isinstance(returned, Placement):
            return _Refused(ResultsByArc.body_placement_words(transition))
        answer = Questions.ask("placement", transition.name, placement.call, returned)
        hidden = AsyncFunctions.hidden(answer)
        if hidden is not None:
            return _Refused(
                f"the placement function of transition {transition.name!r} answered with {hidden}. It "
                f"answers at once and cannot be async: give it a plain function that returns a Placement"
            )
        return answer

    @staticmethod
    def body_placement_words(transition: Transition) -> str:
        """Why a ``Placement`` the body of ``transition`` returned is refused."""
        remedy = (
            "Return what the placement function needs, and have it answer the Placement"
            if transition.placement_function is not None
            else "Declare placement_function=f on the transition, handed what the body returns, or return "
            "Results(arc=value, ...) or a value by type"
        )
        return (
            f"the body of transition {transition.name!r} returned a Placement, which only a placement function "
            f"gives. {remedy}"
        )

    @staticmethod
    def of(
        transition: Transition, result: Any, place_names_to_nodes: dict[PlaceNodeName, Place],
    ) -> Union[Results, Placement]:
        """``result``, what ``transition``'s body returned, by output arc name; for a
        transition with a placement function, its answer, a ``Placement``
        (``placed``). A ``Placement`` the body returned itself raises ``TypeError``."""
        if isinstance(result, _Refused):
            raise TypeError(result.words)
        if transition.placement_function is not None:
            if not isinstance(result, Placement):
                raise TypeError(
                    f"the placement function of transition {transition.name!r}, "
                    f"{transition.placement_function.function!r}, answered with {type(result).__name__}; it answers "
                    f"a Placement, an ordered list of output arc names and tokens: return Placement([(\"arc\", "
                    f"token), ...])"
                )
            return result
        if isinstance(result, Placement):
            raise TypeError(ResultsByArc.body_placement_words(transition))
        if isinstance(result, Results):
            return result
        if not transition.outputs:
            if result is not None:
                raise ValueError(
                    f"Transition \"{transition.name}\" has no output arc but returned {type(result).__name__}; "
                    f"a transition without output arcs must return None."
                )
            return Results()
        if result is None:
            ResultsByArc.ensure_none_agrees_with_annotation(transition, place_names_to_nodes)
        return ResultsByArc.by_type(transition, result, place_names_to_nodes)

    @staticmethod
    def ensure_none_agrees_with_annotation(transition: Transition, place_names_to_nodes: dict[PlaceNodeName, Place]) -> None:
        """``TypeError`` for a ``None`` the body of ``transition`` returned by type
        that would be one token (``NetCheck.none_is_a_token_along``) while its
        return annotation does not admit ``None`` (``NetCheck.admits_none``), a
        ``Results`` included: its body meant no ``None`` token, and one that
        reaches no ``return`` returns ``None`` too. A body with such an arc has an
        annotation (``NetCheck.ensure_none_token_is_annotated``)."""
        hints = _function_type_hints(transition.function)
        if "return" not in hints or NetCheck.admits_none(hints["return"]):
            return
        if not any(
            NetCheck.none_is_a_token_along(
                arc, place_names_to_nodes[arc.place].type, transition.inputs, batch=transition.batch,
            )
            for arc in transition.outputs
        ):
            return
        annotation = hints["return"]
        by_name = annotation is Results or (get_origin(annotation) in (Union, UnionType) and Results in get_args(annotation))
        remedy = (
            "give None as the token by arc name, Results(arc=None)" if by_name
            else "annotate the return to admit None, Optional[T], where None is the token"
        )
        raise TypeError(
            f"the body of transition {transition.name!r} returned None against its own return annotation, "
            f"{TypeNames.of(annotation)}, which does not admit None; a body that reaches no return statement "
            f"returns None too. Return what the annotation says, or {remedy}"
        )

    @staticmethod
    def fits_words(arcs: Sequence[OutputArc]) -> str:
        """The output arcs a result given by type fits, more than one, in words, each
        by its name and place: ``more than one of its output arcs, output arc 'a'
        to place 'A', output arc 'b' to place 'B'; a result given by type goes
        along exactly one``."""
        listed = ", ".join(f"output arc {arc.name!r} to {_place_words(arc.place)}" for arc in arcs)
        return f"more than one of its output arcs, {listed}; a result given by type goes along exactly one"

    @staticmethod
    def by_type(transition: Transition, value: Any, place_names_to_nodes: dict[PlaceNodeName, Place]) -> Results:
        """``value`` along the one output arc of ``transition`` whose place it lands
        in, judged by its disposition there along that arc
        (``NetCheck.value_disposition_for_place``, ``at_most_one_along``), a
        ``PassOn`` by the token it stands for. A value that lands in more than one
        raises ``ValueError``, saying to name the arcs (``Results``): one value for
        several places is given by name. A value that fits no place raises
        ``ValueError``, but where the one output arc goes into a place of lists
        and carries other than at most one token: that arc is given it, and the
        landing says how the arc reads a list
        (``NetCheck.ensure_a_list_of_tokens_along``). An empty list that lands
        nowhere, fitting only places where it is an empty batch, gives no arc a
        token. A bare ``None`` lands along the arcs where it is one token
        (``NetCheck.none_is_a_token_along``) and, where there is none, gives no
        arc a token."""
        bare = PassingOn.bare(value)
        if value is None:
            fitting = landing = [
                arc for arc in transition.outputs
                if NetCheck.none_is_a_token_along(
                arc, place_names_to_nodes[arc.place].type, transition.inputs, batch=transition.batch,
            )
            ]
            if not landing:
                return Results()
        else:
            several = {arc.name: not NetCheck.at_most_one_along(arc, transition.inputs, batch=transition.batch) for arc in transition.outputs}
            fitting = [
                arc for arc in transition.outputs
                if NetCheck.value_can_be_deposited(bare, place_names_to_nodes[arc.place], several[arc.name])
            ]
            # An empty list fits every place but lands only where it is one token.
            landing = [
                arc for arc in fitting
                if NetCheck.value_disposition_for_place(bare, place_names_to_nodes[arc.place], several[arc.name])
                != "nothing"
            ]
        if len(landing) > 1:
            raise ValueError(
                f"the result of transition {transition.name!r}, of type {type(bare).__name__}, fits "
                f"{ResultsByArc.fits_words(landing)}. Name the arcs it goes along with Results(arc=value, ...)"
            )
        if landing:
            return Results(**{landing[0].name: value})
        if not fitting:
            only = transition.outputs[0] if len(transition.outputs) == 1 else None
            if only is not None and several[only.name] and NetCheck.holds_lists(place_names_to_nodes[only.place].type):
                return Results(**{only.name: value})
            raise ValueError(
                f"No output place of transition \"{transition.name}\" matches its result of type {type(value)}."
            )
        return Results()


class NetOperations:
    """Functions that alter the net.

    ## Transitions Algorithm

    ### 1. Pick next transition to execute.
    - Iterate over transitions.
    - If there are no more transitions that can fire, end the algorithm.
    - Given a transition, check if it can fire.
        - Are there sufficient input tokens?

    ### 2. Fire the transition.
    - Remove input tokens from places.
    - Call transition function with the input tokens to generate the output tokens.
    - Add output tokens (append?).
    """

    @staticmethod
    def observe(net: Net, observer: Observer, *, inside: bool = True, stop_on_failure: bool = False) -> Observation:
        """Attach ``observer`` to ``net``, at any time, a run going or not,
        and return what ``unobserve`` takes to detach it. The library calls
        it once for each event of the net, in the order the events happen, within the
        call that makes the change and on its thread, as ``observer(event, path, net)``:
        the event (``petritype.core.events``), the way down from ``net`` to the net it
        happened in, ``()`` for ``net`` itself, and that net, live, as the event left
        it, to read (``NetEvents``). With ``inside``, the default, it is called too for
        the events of every net inside ``net``, at any depth, nets that arrive later
        included; without, for ``net``'s own events alone.

        An observer only reads: Python cannot keep it from changing what it is handed,
        and nothing guards against it. It is a plain function, called and not awaited:
        an async function is refused with ``TypeError`` (``AsyncFunctions``). One that raises never
        disturbs the change it was told of: the change is finished whole, the record
        holds the event and every other observer is called for it. By
        default the net then carries on: the failure is logged at error level each time,
        naming the net, the event and the error, and counted (``Net.observer_failures``).
        With ``stop_on_failure`` its exception goes on out of the call that made the
        change once the change is whole, and the call goes no further; a run lands what
        is in flight and ends with it. A failing observer stays attached (``NetEvents``)."""
        EncapsulatedNets.ensure_body_may_read(net, "observing its events")
        if not callable(observer):
            raise TypeError(f"an observer is a function, called with the event, the way down and the net; got {observer!r}")
        if AsyncFunctions.is_async(observer) or AsyncFunctions.is_async_generator(observer):
            raise TypeError(
                f"an observer is called within the change it is told of and is not awaited, so it is a plain "
                f"function, not the async function {TypeNames.callable_name(observer)!r}"
            )
        observation = Observation(observer, bool(inside), bool(stop_on_failure))
        net._observers = [*net._observers, observation]
        return observation

    @staticmethod
    def unobserve(net: Net, observation: Observation) -> None:
        """Detach the observer ``observe`` attached to ``net`` and handed back as
        ``observation``, at any time: it is not called again, also for an event being
        told. ``ValueError`` if it is not attached to ``net``, detached already or
        attached to another net."""
        EncapsulatedNets.ensure_body_may_read(net, "observing its events")
        if not any(each is observation for each in net._observers):
            raise ValueError(
                "this observation is not attached to the net: it was detached already, or attached to another net"
            )
        net._observers = [each for each in net._observers if each is not observation]

    @staticmethod
    def check_kept_answers(net: Net, on: bool = True) -> None:
        """Have ``net``, and every net inside it, those that come in later included,
        check what it keeps between calls (``KeptAnswers``), for tests: at every choice
        and reading it works each answer out afresh and compares it with the one kept,
        raising ``KeptAnswerError`` naming the net, the transition and what differed.
        It finds a guard, a filter, a key or a priority function that reads something
        the net does not hold, its transition not marked ``reads_external_state``. Off
        unless asked; off, it costs nothing. ``on=False`` stops it. A body is refused
        it on a net of its own tree, as any change (``ensure_body_may_change``)."""
        EncapsulatedNets.ensure_body_may_change(net, "switching its check of what it keeps")
        KeptAnswers.check(net, on)

    @staticmethod
    def checks_kept_answers(net: Net) -> bool:
        """Whether ``net`` checks what it keeps (``check_kept_answers``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading whether it checks what it keeps")
        return net._check

    @staticmethod
    def recheck_in(net: Net) -> Optional[datetime.timedelta]:
        """How long, on the net's clock (``now``), until the earliest answer kept in
        ``net``, or a net inside it that its step enters now, stops holding, a
        transition marked ``reads_external_state`` with ``recheck_every``, ``None``
        when none does: when a program that drives the net itself, and waits with
        nothing else to wake it, looks again (``ExternalState``). Zero once the time
        has passed. On a real clock it is real time; on a simulated clock, the real
        time it takes is this divided by the clock's rate, and a clock that stands
        still comes to it only by ``advance``. A net held by a firing, or in a passive
        place, is not looked at (``KeptAnswers.earliest``). Beside it,
        ``RealTimeLimits`` gives the earliest real-time limit of a firing in flight."""
        EncapsulatedNets.ensure_body_may_read(net, "reading when it looks again")
        until = KeptAnswers.earliest(net)
        if until is None:
            return None
        return datetime.timedelta(milliseconds=max(0, until - ClockStates.reading(net._clock)))

    @staticmethod
    def firings_in_flight(net: Net) -> tuple[FiringInFlight, ...]:
        """The firings of ``net`` in flight, oldest first, each with its id, its
        transition, when it launched and every token it took or reads, the value of
        each among them (``FiringInFlight``): what a reader that joins while they fly
        draws. A firing whose function was abandoned is not in flight; it is among the
        net's abandoned functions (``AbandonedFunctions.of``), and a firing reserved is
        not in flight until its launch (``firings_reserved``). Reads what the net
        holds, asking no guard, filter, key or priority function."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the firings in flight")
        found: list[FiringInFlight] = []
        for flight in list(net._live.values()):
            firing_ids = flight.firing_ids
            if firing_ids.firing is None or firing_ids.launched_at is None or flight.reserved:
                continue
            values, keys = NetOperations._values(net, firing_ids)
            found.append(FiringInFlight(
                firing_ids.firing, flight.transition.name, firing_ids.launched_at, firing_ids.tokens,
                values, firing_ids.due_at, firing_ids.deadline_at, firing_ids.room_reserved, firing_ids.left_behind,
                keys, firing_ids.try_number, firing_ids.times,
            ))
        return tuple(found)

    @staticmethod
    def firings_between_tries(net: Net) -> tuple[FiringBetweenTries, ...]:
        """The firings of ``net`` between tries (``Retries``), in the order they were
        first launched, each as ``firings_in_flight`` gives a firing, with the tries
        made so far and when its next try is due (``FiringBetweenTries``). Reads what
        the net holds, asking no guard, filter, key or priority function."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the firings between tries")
        found: list[FiringBetweenTries] = []
        for flight in Retries.between(net):
            firing_ids = flight.firing_ids
            if firing_ids.firing is None or firing_ids.launched_at is None:
                continue
            values, keys = NetOperations._values(net, firing_ids)
            found.append(FiringBetweenTries(
                firing_ids.firing, flight.transition.name, firing_ids.launched_at, firing_ids.tokens,
                values, firing_ids.due_at, firing_ids.deadline_at, firing_ids.room_reserved, firing_ids.left_behind,
                keys, firing_ids.try_number, firing_ids.times, next_try_at=firing_ids.next_try_at,
            ))
        return tuple(found)

    @staticmethod
    def firings_reserved(net: Net) -> tuple[FiringReserved, ...]:
        """The firings of ``net`` reserved and not yet launched, in the order reserved,
        each with its id, its transition, when it was reserved and every token it took
        or reads, the value of each among them (``FiringReserved``): the firings a
        launch launches, the oldest of a transition first (``launch``). Reads what the
        net holds, asking no guard, filter, key or priority function."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the firings reserved")
        found: list[FiringReserved] = []
        for flight in list(net._live.values()):
            firing_ids = flight.firing_ids
            if firing_ids.firing is None or firing_ids.reserved_at is None or not flight.reserved \
                    or firing_ids.next_try_ms is not None:
                continue
            values, keys = NetOperations._values(net, firing_ids)
            found.append(FiringReserved(
                firing_ids.firing, flight.transition.name, firing_ids.reserved_at, firing_ids.tokens,
                values, firing_ids.due_at, firing_ids.room_reserved, firing_ids.left_behind, keys, firing_ids.times,
            ))
        return tuple(found)

    @staticmethod
    def _handed_again(net: Net, transition: Transition, firing_ids: FiringTokenIds) -> dict[ArgumentName, Any]:
        """What the next try of a firing (``Retries``) is handed by argument name, as
        its first try was: a fresh copy of each token it took (``firing_ids.taken``),
        and of each token it reads as it stands in its place, unless frozen
        (``Copies``), with a fresh memo; ``firing_ids.given`` holds the copies taken."""
        judged = net._frozen
        memo: dict[int, Any] = {}
        firing_ids.memo = memo
        read: dict[str, list[int]] = {}
        for token in firing_ids.tokens:
            if token.does == "read":
                read.setdefault(token.arc, []).append(token.id)
        handed: dict[ArgumentName, Any] = {}
        for arc in transition.inputs:
            if arc.does == "take" and arc.name in firing_ids.taken:
                copies = [Copies.handed(token, judged, memo) for token in firing_ids.taken[arc.name]]
                firing_ids.given[arc.name] = copies
            elif arc.does == "read" and arc.name in read:
                node = net.place(arc.place)
                ids = node._token_ids
                copies = [
                    Copies.handed(node.tokens[ids.index(token_id)], judged, memo)
                    for token_id in read[arc.name] if token_id in ids
                ]
            elif arc.does == "read" and arc.list_of == "all":
                copies = []
            else:
                continue
            handed[arc.name] = copies if NetCheck.hands_a_list(arc) else copies[0]
        return handed

    @staticmethod
    def _values(
        net: Net, firing_ids: FiringTokenIds,
    ) -> tuple[tuple[Any, ...], tuple[Optional[dict[str, KeyValue]], ...]]:
        """Each token a firing took or reads, index for index with its ``tokens``: the
        one the engine keeps for a token taken, the one in its place for a token read;
        and its keys, those it was taken with, or rests with."""
        from petritype.core.keys import Keys  # the module imports this one

        taken = {arc: list(tokens) for arc, tokens in firing_ids.taken.items()}
        kept = {arc: list(keys) for arc, keys in firing_ids.keys.items()}
        values: list[Any] = []
        keys: list[Optional[dict[str, KeyValue]]] = []
        for token in firing_ids.tokens:
            value: Any = None
            own: Optional[dict[str, KeyValue]] = None
            if token.does == "take":
                left = taken.get(token.arc, [])
                value = left.pop(0) if left else None
                left_keys = kept.get(token.arc, [])
                own = _KeptKeys.current(left_keys.pop(0)) if left_keys else None
            else:
                node = net.place(token.place)
                ids = node._token_ids
                if token.id in ids and ids.index(token.id) < len(node.tokens):
                    index = ids.index(token.id)
                    value = node.tokens[index]
                    own = Keys.kept_at(node, index, value)
            values.append(value)
            keys.append(own)
        return tuple(values), tuple(keys)

    @staticmethod
    def in_flight_summary(net: Net) -> InFlightSummary:
        """How many firings are reserved and how many in flight in ``net`` and every net
        inside it, at any depth, how many abandoned functions make its tree refuse
        launches, and the firing in flight launched earliest (``InFlightSummary``): the
        counts and the firings a state of each net lists (``firings_reserved``,
        ``firings_in_flight``, ``AbandonedFunctions``), so they agree. Looks only into
        the nets where what the net keeps of those inside it says a firing is reserved
        or flies (``KeptAnswers.tree``); records nothing."""
        EncapsulatedNets.ensure_body_may_read(net, "reading the firings in flight")
        count = reserved = between = 0
        longest: Optional[LongestFiring] = None
        stack: list[tuple[Net, tuple[PathStep, ...]]] = [(net, ())]
        seen = {id(net)}
        while stack:  # depth first, as the tree is walked (``KeptAnswers.depth_first``)
            current, path = stack.pop()
            for flight in list(current._live.values()):
                firing_ids = flight.firing_ids
                if firing_ids.firing is None:
                    continue
                if flight.reserved and firing_ids.next_try_ms is not None:
                    between += 1
                    continue
                if flight.reserved:
                    reserved += 1
                    continue
                if firing_ids.launched_at is None:
                    continue
                count += 1
                if longest is None or firing_ids.launched_at < longest.launched_at:
                    longest = LongestFiring(
                        firing_ids.firing, flight.transition.name, firing_ids.launched_at, path, current,
                    )
            below = []
            for step, inner in NestedNets.walk(current):
                tree = KeptAnswers.tree(inner)
                if id(inner) not in seen and (tree.in_flight or tree.reserved):
                    seen.add(id(inner))
                    below.append((inner, (*path, step)))
            stack.extend(reversed(below))
        abandoned = len(AbandonedFunctions.in_tree(net, sweep=False))
        return InFlightSummary(reserved, count, abandoned, longest, between)

    @staticmethod
    def token_held_by(net: Net, place: PlaceKey, token_id: int) -> tuple[Holder, ...]:
        """The firings that hold the token ``token_id`` of ``place``, as ``net`` names
        the place, a port by its ``Port`` pair, each with its transition and the net
        it is a firing of and whether it is reserved (``Holder``), as ``net_held_by``
        gives them: the firings reserved or in flight that read it, and those whose
        function, abandoned as they ran out of time or were cancelled, keeps it, read
        or taken and put back, until it is told returned (``HeldTokens``), of either
        net at a port: a port's token is held as much by a firing of the net around its
        subnet as by one of the subnet. Oldest first, by when each took its tokens; at one moment
        the firing of the net nearer the outermost net first, the net around a subnet
        before the subnet; then by firing id. Empty when the token is free. A token a
        firing took is in no place, and is listed by ``firings_in_flight`` or
        ``firings_reserved``. ``KeyError`` for a place the net does not have."""
        EncapsulatedNets.ensure_body_may_read(net, "reading who holds a token")
        return HeldTokens.holders(net, place, token_id)

    @staticmethod
    def net_held_by(net: Net) -> tuple[Holder, ...]:
        """The firings that hold ``net``, a net a token carries, at any depth: each
        firing reserved or in flight of a net around it that took or reads the token
        carrying it, or carrying a net it is inside, and each abandoned function that
        keeps such a token, until it is told returned, a firing of the net around a
        subnet that does so at one of its ports among them; ordered as
        ``token_held_by`` orders them, each with its transition, the net it is a firing
        of and whether it is reserved (``Holder``). Empty for a net no firing holds, a
        subnet reached through a port among them.
        A held net shows what it held at the launch: a body's writes into it land
        with its firing, and any other write is refused with ``HeldByBodyError``,
        naming each of these firings."""
        EncapsulatedNets.ensure_body_may_read(net, "reading who holds it")
        return tuple(HeldTokens.net_holders(net))

    @staticmethod
    def outranked_by(net: Net, transition: str) -> Optional[Outranker]:
        """What holds back the enabled transition named ``transition`` by priority
        (``Outranker``), the transition the ``OutrankedError`` refusal names, or
        ``None`` when nothing does: it is firable, not enabled, or its priority function
        failed (``priority_failed``). Read from what the net keeps (``KeptAnswers``); a
        guard or a filter that raises shows its transition not enabled.
        ``UnknownTransitionError`` for a name the net has no transition by."""
        EncapsulatedNets.ensure_body_may_read(net, "reading what outranks a transition")
        return NetOperations._standing(net, transition).outranked_by

    @staticmethod
    def priority_failed(net: Net, transition: str) -> bool:
        """Whether the priority function of the enabled transition named
        ``transition`` raises, or answers what is no finite number, for its oldest
        binding: such a transition is not firable and holds nothing back. Read as
        ``outranked_by`` is."""
        EncapsulatedNets.ensure_body_may_read(net, "reading whether a priority failed")
        return NetOperations._standing(net, transition).priority_failed

    @staticmethod
    def timing_failed(net: Net, transition: str) -> bool:
        """Whether the timing of the enabled timed transition named ``transition``
        (``Transition.timing``) raised, or answered what is no aware datetime, for its
        start, or a parameter it names holds what is no such argument: such a
        transition is not firable and holds nothing back, as one whose priority
        failed. Read as ``outranked_by`` is."""
        EncapsulatedNets.ensure_body_may_read(net, "reading whether a timing failed")
        return NetOperations._standing(net, transition).timing_failed

    @staticmethod
    def enabled_since(net: Net, transition: str) -> Optional[datetime.datetime]:
        """The start of the timed transition named ``transition``
        (``TimedTransitions``): the reading of the net's clock when it was noted
        enabled, or last chosen to fire while it stayed enabled; ``None`` for an
        untimed transition and one not enabled. Read as ``outranked_by`` is."""
        EncapsulatedNets.ensure_body_may_read(net, "reading since when a transition is enabled")
        return NetOperations._standing(net, transition).enabled_since

    @staticmethod
    def due(net: Net, transition: str) -> Optional[datetime.datetime]:
        """The instant on the net's clock at which the timed transition named
        ``transition`` is due, its timing's answer for its start
        (``enabled_since``); ``None`` for an untimed transition, one not enabled and
        one whose timing failed. Before the clock reads it, a firing by name is
        refused with ``NotDueError``. Read as ``outranked_by`` is."""
        EncapsulatedNets.ensure_body_may_read(net, "reading when a transition is due")
        return NetOperations._standing(net, transition).due

    @staticmethod
    def next_due(net: Net) -> Optional[datetime.datetime]:
        """The earliest instant anything is due in ``net`` and every net inside it, on
        the clock of its tree, or ``None``: the due instant of a timed transition that
        is enabled and has not been chosen to fire for it (``due``), and the instant
        a transition that reads external state is asked again (``recheck_in``). It
        may be before the clock's reading: that thing is late, or held up. It never
        blocks and starts nothing; a program that draws frames asks it each frame.
        On a clock that stands still, ``advance`` goes no further than it. A
        reading, refused to a body of the net's tree as ``now`` is."""
        EncapsulatedNets.ensure_body_may_read(net, "reading when anything is next due")
        found = KeptAnswers.due(net)
        return None if found is None else ClockStates.instant(found.at)

    @staticmethod
    def _standing(net: Net, transition: str) -> Standing:
        if net.transition_named(transition) is None:
            raise UnknownTransitionError(transition, f"a reading of {transition!r}")
        return Firable.of_net(net, tolerant=True)[transition]

    @staticmethod
    def switch_on(net: Net, transition: str) -> None:
        """Switch ``transition`` on: it may be enabled again. Records ``Switched``
        when the switch moves, and nothing when it was on already.
        ``UnknownTransitionError`` for a name the net has no transition by; refused to
        a body holding the net, and to the program while one does, with
        ``HeldByBodyError``, and to a question with ``ReadOnlyError``
        (``EncapsulatedNets.ensure_controls``). The runtime's ``SwitchOn`` does the same."""
        NetOperations._switch_checked(net, transition, True)

    @staticmethod
    def switch_off(net: Net, transition: str) -> None:
        """Switch ``transition`` off: it is not enabled, however its places stand,
        until switched on. As ``switch_on`` otherwise; the runtime's ``SwitchOff``
        does the same."""
        NetOperations._switch_checked(net, transition, False)

    @staticmethod
    def _switch_checked(net: Net, transition: str, on: bool) -> None:
        act = f"switching {transition!r} {'on' if on else 'off'}"
        if net.transition_named(transition) is None:
            raise UnknownTransitionError(transition, act)
        EncapsulatedNets.ensure_controls(net, act)
        NetOperations._switch(net, transition, on)

    @staticmethod
    def _switch(net: Net, transition: str, on: bool) -> None:
        """Switch a transition the net has, the asker allowed: recorded as
        ``Switched`` when the switch moves."""
        if _Writers.switch(net, transition, on):
            NetEvents.changed(net)
            if NetEvents.observed(net):
                NetEvents.tell(net, Switched(transition, on))

    @staticmethod
    def now(net: Net) -> datetime.datetime:
        """The reading of the clock ``net`` goes by, an aware UTC datetime: the clock
        of the outermost net of its tree (``NetClocks``). A whole millisecond, one
        between two taken down to the one before, and never before a reading told
        earlier, also when the machine's time of day is set back: it holds until the
        machine passes it again. A reading, refused to a body of the net's tree as
        every reading is (``EncapsulatedNets.ensure_body_may_read``); a body learns the
        instant of its launch from its firing (``FiringInfo.launched_at``)."""
        EncapsulatedNets.ensure_body_may_read(net, "reading its clock")
        return ClockStates.now(net._clock)

    @staticmethod
    def clock_rate(net: Net) -> Optional[float]:
        """The rate of the simulated clock ``net`` goes by, the clock of the outermost
        net of its tree (``Clock.simulated``, ``set_clock_rate``), or ``None`` for a
        real clock. A reading, refused to a body of the net's tree as ``now`` is."""
        EncapsulatedNets.ensure_body_may_read(net, "reading its clock's rate")
        state = net._clock
        return state.rate if state.simulated else None

    @staticmethod
    def real_time(net: Net) -> RealTime:
        """The source of real time the clock ``net`` goes by reads (``RealTime``), the
        clock of the outermost net of its tree: the machine's unless another was
        given. A reading, refused to a body of the net's tree as ``now`` is."""
        EncapsulatedNets.ensure_body_may_read(net, "reading its clock's source of real time")
        return net._clock.source

    @staticmethod
    def advance(
        net: Net, *, to: Optional[datetime.datetime] = None, by: Optional[datetime.timedelta] = None,
    ) -> datetime.datetime:
        """Move the simulated clock of ``net``, an outermost net, forward, to the
        instant ``to`` or by the length ``by``, or, given neither, to the next time
        anything is due in its tree, and hand back its new reading. It fires nothing
        and launches nothing; a run waiting on the clock looks again. To the reading
        itself, or by a length of nothing, changes nothing, and is allowed whatever is
        due.

        ``ValueError`` for both ``to`` and ``by``, ``TypeError`` for a ``to`` that is
        no aware datetime or a ``by`` that is no ``timedelta``, and ``ReadOnlyError``
        to a question and to a body of the net's tree, as any change is. Then refused,
        in this order: with ``ValueError`` for a net inside another, whose clock is
        its outermost net's; with ``ClockNotSimulatedError`` on a real clock; with
        ``ValueError`` for a ``to`` before the reading, a negative ``by``, and one past
        9999-12-31T23:59:59.999Z, the last instant a net's clock keeps; with
        ``DueFirstError``, on a clock that stands still (rate 0), while anything due
        has not happened, and past the next time anything is due, a part of a
        millisecond counted; and with ``ValueError`` given neither, with nothing due.

        What can be due, in the net or any net inside it (``next_due``), is a timed
        transition (``Transition.timing``), which has happened once it has been chosen
        to fire or has stopped being enabled, whatever holds it up, and the recheck of
        a transition that reads external state (``ExternalState.recheck_every``),
        which has happened once the transition has been asked again. On a clock that
        moves, never refused for what is due: what it passes is late."""
        act = "advancing the clock"
        if to is not None and by is not None:
            raise ValueError(f"{act} takes an instant to go to or a length to go by, not both")
        instant = None if to is None else _instant(to, "the instant a clock advances to")
        if by is not None and not isinstance(by, datetime.timedelta):
            raise TypeError(f"the length a clock advances by is a timedelta, not {type(by).__name__}")
        state = NetClocks.ensure_movable(net, act)
        length = None if by is None else _length(by, "the length a clock advances by")
        reading = ClockStates.reading(state)
        with state.lock:
            exact = ClockStates.exact(state)
        if instant is not None:
            target = ClockStates.exact_ms(instant)
            if ClockStates.floor(target) < reading:
                raise ValueError(
                    f"{act} to {ClockStates.words(instant)} is refused: the clock reads "
                    f"{ClockStates.words(ClockStates.instant(reading))}, and a clock never goes back"
                )
            past = ClockStates.after_the_last(instant)
        elif length is not None:
            target = exact + length / datetime.timedelta(milliseconds=1)
            past = target > _LAST_MS
        else:
            target, past = None, False
        if past:
            raise ValueError(
                f"{act} is refused: it would move the clock past {LAST_WORDS}, the last instant a net's clock keeps"
            )
        due = KeptAnswers.due(net)
        if ClockStates.stands_still(state) and due is not None:
            at, where, transition, what, firing = due
            if at <= reading and (target is None or target > exact):
                raise _Refusals.due_first(where, act, transition, ClockStates.instant(at), True, what, firing)
            if target is not None and target > exact and target > at:
                raise _Refusals.due_first(where, act, transition, ClockStates.instant(at), False, what, firing)
        if target is None:
            if due is None:
                raise ValueError(f"{act} to the next time anything is due is refused: nothing is due")
            target = float(due.at)
        NetClocks._settle(net, state)
        return ClockStates.instant(ClockStates.advance(state, target))

    @staticmethod
    def set_clock_rate(net: Net, rate: float) -> None:
        """Set the rate of the simulated clock of ``net``, an outermost net: a finite
        number, 0 or more. Its reading is the same just before and just after; a run
        waiting on the clock looks again. Refused, in this order: ``ReadOnlyError`` to
        a question and to a body of the net's tree; ``ValueError`` for a net inside
        another; ``ClockNotSimulatedError`` on a real clock; then ``ValueError`` for a
        rate that is not a finite number, 0 or more."""
        state = NetClocks.ensure_movable(net, "setting the clock's rate")
        rate = ClockStates.rate(rate)
        NetClocks._settle(net, state)
        ClockStates.set_rate(state, rate)

    @staticmethod
    def set_clock(net: Net, clock: Clock) -> None:
        """Give ``net``, an outermost net, a new clock made from ``clock``, a setting
        (``Clock``), as ``build`` does: the net and every net inside it go by it from
        now on, and every wait in the tree starts over, since an instant of another
        clock means nothing on this one. The answers kept until an instant are
        forgotten, and a run waiting on the clock looks again. The new clock reads the
        source ``clock`` names, or else the source of the clock it replaces. A net
        restored from a save goes by the real clock (``NetJson.restore``) and is given
        another this way.

        Refused, with nothing changed: ``TypeError`` for anything but a ``Clock``;
        ``ReadOnlyError`` to a question and to a body of the net's tree, as any change
        is; ``ValueError`` for a net inside another, as ``advance`` is; and
        ``HeldByBodyError`` while a firing anywhere in the tree is reserved or in
        flight, as a load into the net is then."""
        if not isinstance(clock, Clock):
            raise TypeError(f"a net's clock is a Clock (Clock.real(), Clock.simulated(...)), not {type(clock).__name__}")
        act = "setting the clock"
        NetClocks.ensure_outermost(net, act)
        NetClocks.ensure_between_firings(net, act)
        NetClocks.choose(net, clock)

    @staticmethod
    def build(
        nodes: Iterable[Union[Place, SubnetPlace, Transition]],
        *,
        expect_acyclic: bool = False,
        tie_break: Literal["first_declared", "last_declared", "round_robin"] = "first_declared",
        transition_selector: Optional[Selector] = None,
        record_events: bool = False,
        params: Optional[dict[str, Any]] = None,
        template: Optional[str] = None,
        exposed: bool = False,
        real_time_limit: float = DEFAULT_REAL_TIME_LIMIT,
        clock: Optional[Clock] = None,
        tries: int = 1,
        wait_between_tries: Optional[Timing] = None,
        switched_off_when_failed: bool = False,
    ) -> Net:
        """The net of the given places, subnet places among them, and
        transitions, each transition with its arcs; the places in the order given,
        which is their declaration order, and the transitions likewise.
        ``exposed=True`` declares the net exposed (``Net.exposed``): it is then
        written from outside at any of its places, where every other net is
        encapsulated and written from outside at its ports alone.
        ``real_time_limit`` is the net's limit, in seconds, on a firing of each of its
        transitions that declares none (``RealTimeLimits``), and ``tries``,
        ``wait_between_tries`` and ``switched_off_when_failed`` what a firing of each
        that declares none does when it fails (``Retries``). ``transition_selector`` is
        the net's one selector (``Selectors``), and ``tie_break`` chooses without one.
        ``clock`` is the clock the net and every net inside it go by (``Clock``), the
        real clock unless given; a net built inside another goes by that net's."""
        places, transitions = [], []
        for node in nodes:
            if isinstance(node, (Place, SubnetPlace)):
                places.append(node)
            elif isinstance(node, Transition):
                transitions.append(node)
            else:
                raise ValueError(
                    f"a net is built of places and transitions, not {type(node).__name__}; a transition "
                    f"declares its arcs, Transition(..., inputs=[...], outputs=[...])"
                )
        if clock is not None and not isinstance(clock, Clock):
            raise TypeError(f"a net's clock is a Clock (Clock.real(), Clock.simulated(...)), not {type(clock).__name__}")
        with TimedTransitions.event():  # its timed transitions noted once, on the clock it goes by
            net = Net(
                places=places, transitions=transitions,
                tie_break=tie_break, transition_selector=transition_selector,
                record_events=record_events, params=ReadOnlyParams(params), template=template, exposed=exposed,
                real_time_limit=real_time_limit, tries=tries, wait_between_tries=wait_between_tries,
                switched_off_when_failed=switched_off_when_failed,
            )
            if clock is not None:
                NetClocks.choose(net, clock)
        # Declares "this net is a DAG" at build time; an accidental cycle then
        # fails here with its path named instead of hanging at run time.
        if expect_acyclic:
            NetCheck.assert_acyclic(net)
        return net

    @staticmethod
    def maps(net: Net) -> tuple[dict, dict, dict]:
        """The three adjacency maps the launches work on:
        ``(place_nodes, incoming, read)``. No validation. Kept between
        calls: a net's structure is fixed once built."""
        if _ACTIVE_FIRING_IDS.get() is not None:
            EncapsulatedNets.ensure_body_may_read(net, "reading its arcs and places")
        net._ensure_caches()
        if net._maps_cache is None:
            net._maps_cache = (
                MapPlaceNames.to_places(net),
                MapTransitionNames.to_incoming_arcs(net),
                MapTransitionNames.to_read_arcs(net),
            )
        return net._maps_cache

    @staticmethod
    def bind_stage_1(
        transition: Transition,
        transition_names_to_incoming_arcs: dict[str, tuple[InputArc, ...]],
        place_names_to_nodes: dict[PlaceKey, Place],
        transition_names_to_read_arcs: Optional[dict[str, tuple[InputArc, ...]]] = None,
        net_params: Optional[Mapping[str, Any]] = None,
        held: Optional[Mapping[int, AbstractSet[int]]] = None,
        aside: Optional[Mapping[int, AbstractSet[int]]] = None,
        *,
        net: Optional[Net] = None,
        limited: bool = True,
        reserved: Optional[Mapping[int, int]] = None,
        only: Optional[Mapping[str, AbstractSet[int]]] = None,
        inhibitors: bool = True,
    ) -> Optional[Stage1Binding]:
        """The binding of ``transition`` now (``Bindings``), without changing any
        place, or ``None`` when there is none: an inhibitor arc holds it back
        (``NetCheck.inhibits``), asked first, or no choice of tokens satisfies its
        arcs, or the firing does not fit its places' limits (``PlaceLimits``). The
        arcs that take are listed in declaration order, then those that leave their
        tokens (``MapTransitionNames.to_read_arcs``).

        The limits are those of ``net``'s transition, kept with its maps, or,
        without ``net``, worked out from ``place_names_to_nodes``; ``limited=False``
        leaves them out, but not the tokens a reach entry removes, which pass over a
        token as a filter does (``Bindings.search``). ``reserved`` is what firings counted before hold in each
        place with a capacity, by its ``id`` (``EnablingDegrees``).

        An arc of ``list_of="all"`` with no filter, where no other arc chose a token
        of its place, is given every token there as one ``_EveryIndex``, whose
        length is known without listing them: the
        check of whether a transition is enabled, which asks only whether there is
        a binding, costs no time in proportion to a place's tokens, and a firing or
        the protocol runner lists them when it reads them. One with a filter is
        given the indices its filter accepts, listed.

        ``held`` (``HeldTokens.by_place``) makes it the binding a firing can launch
        with now, its arcs that take passing over the tokens firings in flight read;
        without it, the binding that says the transition is enabled. ``aside`` sets
        tokens aside, by index and by the ``id`` of their place, as if they had left
        (``EnablingDegrees``), and ``only`` gives an arc the tokens it may choose
        among, by its name, as a batch firing's later times read what its first read
        (``Batches``); ``inhibitors=False`` leaves the inhibitor arcs unasked, as a
        batch firing's later times do, judged once at its first time.
        """
        incoming_arcs: tuple[InputArc, ...] = transition_names_to_incoming_arcs.get(transition.name, tuple())
        read_arcs: tuple[InputArc, ...] = (transition_names_to_read_arcs or {}).get(transition.name, ())
        params = net_params if net_params is not None else {}

        for arc in transition.inputs if inhibitors else ():
            if arc.does == "inhibit" and NetCheck.inhibits(arc, place_names_to_nodes[arc.place], params):
                return None

        plan = (
            PlaceLimits._plan(net, transition) if net is not None
            else PlaceLimits._plan_of(transition, place_names_to_nodes)
        )
        limits: Optional[_Limits] = plan if limited else None
        if limits is None:
            # Without the limits a token whose nets lack the tokens to remove is still passed over.
            removing = plan.reaching if plan is not None else ()
            chosen = Bindings.search(transition, place_names_to_nodes, params, held, aside, removing=removing, only=only)
            left_behind: tuple[LeftBehind, ...] = ()
        else:
            bounds = PlaceLimits._bounds(limits, aside, reserved)
            left: dict[str, int] = {}
            # ``bounds`` gains the bound a carried place set on the binding found (``_search_following``).
            chosen = Bindings.search(
                transition, place_names_to_nodes, params, held, aside, limits, reserved, bounds, left, only=only,
            )
            left_behind = tuple(
                LeftBehind(arc.name, left[arc.name], bounds[arc.name].place, bounds[arc.name].limit)
                for arc in incoming_arcs if left.get(arc.name)
            )
        if chosen is None:
            return None
        return Stage1Binding(
            incoming=tuple(
                BoundIncoming(arc, place_names_to_nodes[arc.place], chosen[arc.name], arc.list_of == "all")
                for arc in incoming_arcs
            ),
            reads=tuple(
                BoundRead(arc, place_names_to_nodes[arc.place], chosen[arc.name], arc.list_of == "all")
                for arc in read_arcs
            ),
            left_behind=left_behind,
        )

    @staticmethod
    def _stage_1_extract_argument_tokens_from_places(
        transition: Transition,
        transition_names_to_incoming_arcs: dict[str, tuple[InputArc, ...]],
        place_names_to_nodes: dict[str, Place],
        transition_names_to_read_arcs: Optional[dict[str, tuple]] = None,
        firing_ids: Optional[FiringTokenIds] = None,
        net_params: Optional[Mapping[str, Any]] = None,
        binding: Optional[Stage1Binding] = None,
        net: Optional[Net] = None,
        reserve: bool = False,
    ) -> dict[ArgumentName, any]:
        """Remove input tokens from source places atomically, and return what the body
        is handed by argument name.

        All selections are validated via ``bind_stage_1`` before any place is mutated,
        so a missing or unmatched token never leaves places partially drained.

        Given ``firing_ids`` and ``net``, this is the firing's launch: it gets its id
        (``FiringIds``) and, when ``net`` records events, ``Launched`` is recorded,
        after the events of the nets inside the tokens it takes. With ``reserve`` it is
        the firing's reservation: ``Reserved`` is recorded, and its clock does not start
        (``NetOperations.launch``).

        Along an arc that takes or reads, the body is handed copies of the tokens unless
        they are frozen, sharing the nets they carry (``Copies``),
        judged by ``net`` and remembered there, with one memo per firing
        (``firing_ids.memo``); the tokens themselves stay the engine's, a taken one in
        ``firing_ids.taken``, to be put back if the firing fails
        (``put_back_taken``).

        A firing takes all its tokens or none: every copy it hands
        over, a take's and a read's, is made before any token is removed. A copy that raises (a token whose ``__deepcopy__`` fails) is
        an error before launch, as a guard that raises is: it fails no firing, so no
        id is given and nothing is recorded, nothing has moved, and the copy's own
        error is raised, with a note naming the transition and the token
        (``_note_not_launched``). So is a ``__petritype_nets__`` that raises
        (``EncapsulatedNets.nets_lent``).
        """
        if binding is None:
            binding = NetOperations.bind_stage_1(
                transition=transition,
                transition_names_to_incoming_arcs=transition_names_to_incoming_arcs,
                place_names_to_nodes=place_names_to_nodes,
                transition_names_to_read_arcs=transition_names_to_read_arcs,
                net_params=net_params,
                net=net,
            )
        if binding is None:
            raise ValueError(f"insufficient or unmatched tokens for transition {transition.name!r}")
        if transition.batch and firing_ids is not None:
            firing_ids.times = binding.times
        limits = (
            PlaceLimits._plan(net, transition) if net is not None
            else PlaceLimits._plan_of(transition, place_names_to_nodes)
        )
        carried: list[tuple[CarriedPlace, Place, int, Optional[_Why]]] = []
        if limits is not None:
            # The room is reserved, and the minimum judged, as the tokens are taken: a
            # binding that no longer fits takes nothing.
            why = PlaceLimits._held_back(
                limits, {item.arc.name: len(item.indices) for item in binding.incoming}, times=binding.times,
            )
            if limits.reaching:
                carried = PlaceLimits._carried_holds(limits, binding)
                why = why or next((short for *_rest, short in carried if short is not None), None)
            if why is not None:
                raise ValueError(
                    f"transition {transition.name!r} does not fit its places' limits now: {PlaceLimits._words(why)}"
                )

        input_arc_names_to_tokens: dict[ArgumentName, any] = {}
        lent: list[tuple[Any, InputArc]] = []  # each token whose nets the body is handed, with its arc

        # Collect incoming tokens & ids by original index BEFORE mutating any place.
        place_removals: dict[int, tuple[Place, set[int]]] = {}
        incoming_extracted: list[tuple[BoundIncoming, Any, list[int], bool]] = []
        taken_stamps: list[list[int]] = []  # the arrival stamps of each arc's tokens, as its ids
        taken_keys: list[list[_Kept]] = []  # the keys each arc's tokens rest with (``_KeptKeys``)
        for item in binding.incoming:
            place = item.place
            pid = id(place)
            # An arc of "all" given every token: no other arc of the firing chose one there.
            tokens = place._tokens
            whole_take = item.takes_every and len(item.indices) == len(tokens)
            if whole_take:
                # The place's list itself, which ``_Writers.clear`` below leaves to the firing.
                value: Any = tokens
                taken_ids = list(place._token_ids)
                stamps = list(place._arrivals)
                kept = _KeptKeys.resting(place, range(len(tokens)))
            elif NetCheck.hands_a_list(item.arc):
                value = [tokens[i] for i in item.indices]
                taken_ids = [place._token_ids[i] for i in item.indices if i < len(place._token_ids)]
                stamps = [place._arrivals[i] for i in item.indices if i < len(place._arrivals)]
                kept = _KeptKeys.resting(place, item.indices)
            else:
                idx = item.indices[0]
                value = tokens[idx]
                taken_ids = place._token_ids[idx:idx + 1]
                stamps = place._arrivals[idx:idx + 1]
                kept = _KeptKeys.resting(place, [idx])
            incoming_extracted.append((item, value, taken_ids, whole_take))
            taken_stamps.append(stamps)
            taken_keys.append(kept)
            _, removed = place_removals.setdefault(pid, (place, set()))
            if not whole_take:  # a whole take clears the place, without its indices
                removed.update(item.indices)

        # The tokens, and their ids, of every arc that leaves its tokens and is bound
        # to a list of indices (one token, a weight's, or those a filter accepts),
        # by original index before removing consumed tokens. An arc of "all" bound to
        # every token of its place (``_EveryIndex``), no other arc of the firing having
        # chosen one there, is handed them all; one bound passing over some is listed.
        listed_reads: dict[int, tuple[list, list[int]]] = {}
        for idx_pos, item in enumerate(binding.reads):
            if not isinstance(item.indices, _EveryIndex):
                ids = item.place._token_ids
                listed_reads[idx_pos] = (
                    [item.place.tokens[i] for i in item.indices], [ids[i] for i in item.indices if i < len(ids)],
                )

        # The ids each arc that reads is handed, as the place stands: what its
        # ``Launched`` lists.
        read_by_arc: dict[ArgumentName, tuple[PlaceKey, list[int]]] = {
            item.arc.name: (
                item.arc.place,
                listed_reads[idx_pos][1] if idx_pos in listed_reads else list(item.place._token_ids),
            )
            for idx_pos, item in enumerate(binding.reads)
        }

        def handed(idx_pos: int, item: BoundRead) -> Any:
            """What a listed read hands the body: its list, or its one token."""
            tokens = listed_reads[idx_pos][0]
            return tokens if NetCheck.hands_a_list(item.arc) else tokens[0]

        judged = net._frozen if net is not None else {}
        memo: dict[int, Any] = firing_ids.memo if firing_ids is not None else {}

        def given(arc: InputArc, value: Any, ids: list[int]) -> Any:
            """What the body is handed along ``arc`` for ``value``, one token or a
            list, ``ids`` theirs. A copy that raises is an error before launch."""
            if not NetCheck.hands_a_list(arc):
                try:
                    return Copies.handed(value, judged, memo)
                except Exception as error:
                    NetOperations._note_not_launched(error, transition.name, NetOperations._copying(arc, ids))
                    raise
            handed = []
            for position, token in enumerate(value):
                try:
                    handed.append(Copies.handed(token, judged, memo))
                except Exception as error:
                    NetOperations._note_not_launched(
                        error, transition.name, NetOperations._copying(arc, ids[position:position + 1]),
                    )
                    raise
            return handed

        whole_cleared: set[int] = {id(item.place) for item, _v, _ids, whole in incoming_extracted if whole}

        # Every token whose nets the body is handed, with its arc, by the same cases
        # as the population below: a consumed one or a read one. A copy of a token
        # shares its nets (``Copies``), so these are the tokens themselves.
        if firing_ids is not None:
            for item, value, _ids, _whole in incoming_extracted:
                lent.extend((token, item.arc) for token in (value if NetCheck.hands_a_list(item.arc) else (value,)))
            for idx_pos, item in enumerate(binding.reads):
                read = listed_reads[idx_pos][0] if idx_pos in listed_reads else item.place.tokens
                lent.extend((token, item.arc) for token in read)

        # Every copy, and the nets of every token lent, before any token is removed:
        # one that raises is an error before launch, which leaves everything as it was.
        given_by_read = [
            given(
                item.arc, handed(idx_pos, item) if idx_pos in listed_reads else list(item.place.tokens),
                read_by_arc[item.arc.name][1],
            )
            for idx_pos, item in enumerate(binding.reads)
        ]
        given_by_take = [given(item.arc, value, taken_ids) for item, value, taken_ids, _whole in incoming_extracted]
        try:
            nets_lent = EncapsulatedNets.nets_lent(lent)
        except Exception as error:
            NetOperations._note_not_launched(
                error, transition.name, "asking the tokens it hands its body which nets they carry",
            )
            raise

        if net is not None and NetEvents.keeping(net):
            # The events of the nets inside the tokens about to leave, before they leave.
            NestedNets.drain(net)

        # Apply removals atomically now that all picks are captured.
        for pid, (place, removed_indices) in place_removals.items():
            if pid in whole_cleared:
                _Writers.clear(place)
            elif removed_indices:
                _Writers.remove(place, removed_indices)

        # Populate outputs and firing_ids for incoming arcs.
        for position, (item, value, taken_ids, _whole) in enumerate(incoming_extracted):
            arc = item.arc
            input_arc_names_to_tokens[arc.name] = given_by_take[position]
            if firing_ids is not None:
                firing_ids.consumed[arc.name] = (arc.place, taken_ids)
                listed = NetCheck.hands_a_list(arc)
                firing_ids.taken[arc.name] = list(value) if listed else [value]
                firing_ids.given[arc.name] = list(given_by_take[position]) if listed else [given_by_take[position]]
                firing_ids.arrivals[arc.name] = taken_stamps[position]
                if taken_keys[position]:
                    firing_ids.keys[arc.name] = taken_keys[position]

        # Populate the arcs that read.
        for idx_pos, item in enumerate(binding.reads):
            arc = item.arc
            if firing_ids is not None:
                firing_ids.read.extend((arc.place, token_id) for token_id in read_by_arc[arc.name][1])
            input_arc_names_to_tokens[arc.name] = given_by_read[idx_pos]

        if firing_ids is not None:
            EncapsulatedNets.lend(firing_ids, nets_lent, transition.name)
            if net is not None:
                if limits is not None:
                    # It holds what it took and the room it reserved until it ends.
                    PlaceLimits._reserve(limits, firing_ids, binding, carried)
                # The firing has its id and its tokens (``FiringIds``). Launched, its real
                # time runs from now (``RealTimeLimits``); reserved, from its launch.
                firing_ids.firing = FiringIds.give(net)
                firing_ids.reserved_at = ClockStates.now(net._clock)
                if reserve:
                    NetEvents._record_reserved(net, transition, firing_ids, read_by_arc)
                else:
                    firing_ids.launched_at = firing_ids.reserved_at
                    RealTimeLimits.start(net, transition, firing_ids)
                    NetTimeDeadlines.start(net, transition, firing_ids)
                    NetEvents._record_launched(net, transition, firing_ids, read_by_arc)
        return input_arc_names_to_tokens

    @staticmethod
    def _put_back_taken(
        firing_ids: FiringTokenIds,
        place_names_to_nodes: dict,
        net: Optional[Net] = None,
    ) -> None:
        """Put every token a failed firing took back in its place, where it was among
        the others, with its id: by the arrival stamp it had there
        (``Place._arrivals``), a token goes back between the tokens that arrived
        before and after it, wherever it was taken from, those that came while it was
        out included, a token passed on there among them. Two firings that took from
        one place may fail in either order. ``firing_ids`` is as the launch filled it:
        the ids in ``consumed``, the tokens themselves in ``taken``, their stamps in
        ``arrivals``, their keys in ``keys``, which they go back with. Given ``net``,
        the nets a token carries are noted as inside its place again (``Containment``).

        This conserves the tokens; it undoes nothing else. The body was handed
        copies unless a token is frozen (``Copies``), so a change to a copy is not
        here, and what it wrote into the nets it took lands only with the firing
        (``BodyWrites``); a change made anywhere else stays done."""
        for name, (key, ids) in firing_ids.consumed.items():
            tokens = firing_ids.taken.get(name, [])
            stamps = firing_ids.arrivals.get(name, [])
            keys = firing_ids.keys.get(name)
            place = place_names_to_nodes[key]
            for position, token in enumerate(tokens):
                own = None if keys is None else keys[position:position + 1]
                if position < len(ids):
                    stamp = stamps[position] if position < len(stamps) else -1
                    TokenIds._insert(place, token, ids[position], stamp, own)
                else:  # taken with no id, from a place that belongs to no net
                    _Writers.insert(place, 0, token, kept=own)
            if tokens and net is not None:
                NetEvents.changed(TokenIds.minter(net, key))
                if place.nested:
                    Containment._note(TokenIds.minter(net, key), place, tokens)

    @staticmethod
    def _out_with_firings(net: Net) -> list[tuple[Place, Optional[int], int, Any, Optional[list[_Kept]]]]:
        """Every token a firing reserved or in flight took from a place of ``net``, as
        ``(place, its id, its arrival stamp, the token the engine keeps, its keys)``,
        the keys a list of one, or ``None`` for a place that declares no key
        (``FiringTokenIds``): taken by a firing of ``net``, or, for a subnet, by a
        firing of the net around it at a port (``MapPlaceNames``). A take from a
        subnet's port is the subnet's, not the net's around it. The token stays the
        engine's until the firing lands, so a save writes it where it was
        (``NetJson``) and a copy has it there (``Net._unmade``). A token taken with no
        id, from a place that belongs to no net, has none and goes first."""
        flights = list(net._live.values())
        around = Containment.around(net)
        if around is not None and net._inside is not None and isinstance(
            around.place_named(net._inside[1]), SubnetPlace,
        ):
            flights += around._live.values()
        own = {id(place) for place in net.places if isinstance(place, Place)}
        out: list[tuple[Place, Optional[int], int, Any, Optional[list[_Kept]]]] = []
        for flight in flights:
            firing_ids = flight.firing_ids
            for name, (key, ids) in firing_ids.consumed.items():
                place = flight.place_nodes[key]
                if id(place) not in own:
                    continue
                stamps = firing_ids.arrivals.get(name, [])
                keys = firing_ids.keys.get(name)
                for position, token in enumerate(firing_ids.taken.get(name, [])):
                    kept = None if keys is None else keys[position:position + 1]
                    if position < len(ids):
                        stamp = stamps[position] if position < len(stamps) else -1
                        out.append((place, ids[position], stamp, token, kept))
                    else:
                        out.append((place, None, -1, token, kept))
        return out

    @staticmethod
    def taken_by_arc(transition: Transition, firing_ids: FiringTokenIds) -> dict[ArgumentName, Any]:
        """The tokens a firing took, by the name of the arc that took them, as the
        arc hands them: one token, or a list."""
        by_name = {arc.name: arc for arc in transition.inputs}
        return {
            name: tokens if NetCheck.hands_a_list(by_name[name]) else tokens[0]
            for name, tokens in firing_ids.taken.items()
        }

    @staticmethod
    def _note_not_launched(error: Exception, transition_name: str, what: str) -> None:
        """Note on ``error``, which ``what`` raised as ``transition_name`` launched and
        before it took any token (a copy, say), that it is an error before launch: it
        fails no firing, so nothing changed and nothing was recorded. The launch then
        raises ``error`` itself, as it raises the error of a guard that raises."""
        error.add_note(
            f"Transition {transition_name!r} did not launch: {what} raised this before any token was taken, "
            f"so nothing changed and no firing was recorded."
        )

    @staticmethod
    def _copying(arc: InputArc, ids: Sequence[int]) -> str:
        """A copy of the tokens ``ids`` handed along ``arc``, as the subject of a
        message: ``copying the token 2 of place 'Views', which its arc 'view' reads,``."""
        if len(ids) == 1:
            tokens = f"the token {ids[0]}"
        elif ids:
            tokens = f"the tokens {', '.join(str(token_id) for token_id in ids)}"
        else:  # a token with no id, in a place that belongs to no net
            tokens = "a token"
        does = "takes" if arc.does == "take" else "reads"
        return f"copying {tokens} of {_place_words(arc.place)}, which its arc {arc.name!r} {does},"

    @staticmethod
    def _handle_failed_firing(
        transition: Transition,
        exception: Exception,
        place_names_to_nodes: dict,
        firing_ids: FiringTokenIds,
        net: Optional[Net] = None,
    ) -> NoReturn:
        """A firing failed after its launch took its tokens: put them back where they
        were (``put_back_taken``), record the firing's ``Failed`` on ``net``, of kind
        ``"timed_out"`` when it ran past its real-time limit (``RealTimeLimits``),
        ``"deadline_passed"`` when past its net-time deadline (``NetTimeDeadlines``) and
        ``"body"`` otherwise, and raise ``TransitionFailedError`` carrying the tokens it
        took (``taken_by_arc``), ``exception`` its cause."""
        NetOperations._put_back_taken(firing_ids, place_names_to_nodes, net)
        if net is not None:
            NetEvents._record_failed(net, transition.name, firing_ids, exception, NetTimeDeadlines.kind(firing_ids))
        raise TransitionFailedError(transition.name, NetOperations.taken_by_arc(transition, firing_ids)) from exception

    @staticmethod
    def _drop_firing(
        transition_name: TransitionName,
        firing_ids: FiringTokenIds,
        place_names_to_nodes: dict,
        net: Net,
        error: Optional[BaseException] = None,
        kind: Literal["cancelled", "body", "timed_out", "deadline_passed"] = "cancelled",
    ) -> None:
        """End a firing that will not land: its body was cancelled,
        or the run that launched it let go of it first. It is a failed firing: its
        holds are released, every token it took is put back where it was
        (``put_back_taken``), and ``Failed`` is recorded and counted, of kind
        ``"cancelled"``, or with ``error`` of the kind given for a body that had
        failed before it was let go of. The firing is marked ended, and its function,
        if it still runs, abandoned (``AbandonedFunctions._let_go``): it is refused every
        change to a net, what it returns goes nowhere, and no net in its tree
        launches until it returns. Raising the cancellation is the caller's."""
        AbandonedFunctions._let_go(net, transition_name, firing_ids)
        EncapsulatedNets.release(firing_ids)
        NetOperations._put_back_taken(firing_ids, place_names_to_nodes, net)
        if error is None or (isinstance(error, asyncio.CancelledError) and not error.args):
            error = asyncio.CancelledError("the firing was cancelled before it landed")
        NetEvents._record_failed(net, transition_name, firing_ids, error, kind)

    @staticmethod
    def _call_inline(
        transition: Transition,
        tokens_kwargs: dict[ArgumentName, Any],
        net_params: Optional[Mapping[str, Any]] = None,
        firing_ids: Optional[FiringTokenIds] = None,
        net: Optional[Net] = None,
    ) -> Any:
        """Call a body declared inline, here, on the caller's own thread, as it
        launches (``Flights.start``), and check its limits as it returns: a firing that
        ends past its real-time limit fails, timed out, and one that ends as the clock
        reads its net-time deadline or later fails past it, its result refused. ``net_params`` (the
        net's ``params``) are passed to a body that declares a parameter of the same
        name that neither an arc nor the transition's own constants supply; a body with
        an argument named ``firing`` is handed its ``FiringInfo``. Its placement
        function, if any, is asked here too, as it returns, its time
        counted with the body's (``ResultsByArc.placed``)."""
        merged_kwargs = NetOperations._handed(transition, tokens_kwargs, net_params, firing_ids)
        active_token = _ACTIVE_FIRING_IDS.set(firing_ids) if firing_ids is not None else None
        try:
            try:
                result = ResultsByArc.placed(transition, transition.function(**merged_kwargs))
            except Exception as error:
                if firing_ids is not None and RealTimeLimits.past(firing_ids):
                    raise NetOperations._timed_out(transition, firing_ids, net) from error
                if firing_ids is not None and NetTimeDeadlines.passed(firing_ids):
                    raise NetOperations._deadline_passed(transition, firing_ids, net) from error
                raise
            if firing_ids is not None and RealTimeLimits.past(firing_ids):
                raise NetOperations._timed_out(transition, firing_ids, net)
            if firing_ids is not None and NetTimeDeadlines.passed(firing_ids):
                raise NetOperations._deadline_passed(transition, firing_ids, net)
            return result
        finally:
            if active_token is not None:
                _ACTIVE_FIRING_IDS.reset(active_token)

    @staticmethod
    def _handed(
        transition: Transition,
        tokens_kwargs: dict[ArgumentName, Any],
        net_params: Optional[Mapping[str, Any]],
        firing_ids: Optional[FiringTokenIds],
    ) -> dict[str, Any]:
        """What a body is handed by argument name: its tokens, its transition's
        constants, the net's parameters it names and its ``FiringInfo``."""
        if transition.kwargs is not None:
            merged_kwargs = SafeMerge.dictionaries(tokens_kwargs, Constants.handed(transition.kwargs))
        else:
            merged_kwargs = dict(tokens_kwargs)
        parameters = NetOperations._parameters_of(transition.function)
        if net_params:
            for name in net_params:
                if name in parameters and name not in merged_kwargs:
                    merged_kwargs[name] = net_params[name]
        if firing_ids is not None and FIRING_ARGUMENT in parameters and FIRING_ARGUMENT not in merged_kwargs:
            merged_kwargs[FIRING_ARGUMENT] = FiringInfo(firing_ids)
        return merged_kwargs

    @staticmethod
    def _timed_out(
        transition: Transition, firing_ids: FiringTokenIds, net: Optional[Net], cancelled: bool = False,
    ) -> TimedOutError:
        """The firing ran past its limit: it is marked timed out and ended, its
        function abandoned if it still runs, and the error it fails with."""
        firing_ids.timed_out = True
        record = AbandonedFunctions._let_go(net, transition.name, firing_ids)
        limit = firing_ids.limit if firing_ids.limit is not None else DEFAULT_REAL_TIME_LIMIT
        return TimedOutError(
            transition.name, firing_ids.firing, limit, record is not None, cancelled, NetOperations._begun(firing_ids),
        )

    @staticmethod
    def _deadline_passed(
        transition: Transition, firing_ids: FiringTokenIds, net: Optional[Net], cancelled: bool = False,
    ) -> DeadlinePassedError:
        """The firing had not landed when its net's clock read its net-time deadline
        (``NetTimeDeadlines``): it is marked so and ended, its function abandoned if it
        still runs, and the error it fails with."""
        firing_ids.deadline_passed = True
        record = AbandonedFunctions._let_go(net, transition.name, firing_ids)
        assert firing_ids.deadline_at is not None
        return DeadlinePassedError(
            transition.name, firing_ids.firing, firing_ids.deadline_at, record is not None, cancelled,
            NetOperations._begun(firing_ids),
        )

    @staticmethod
    def _begun(firing_ids: FiringTokenIds) -> bool:
        """Whether the body of a firing that has ended had begun: an inline body always
        has; one on a thread or as a task once ``_Running.begin`` let it, so not one
        whose task was cancelled before its first step."""
        running = firing_ids.running
        return running is None or running.begun is True

    @staticmethod
    def _ended_late(firing_ids: Optional[FiringTokenIds], ended: float) -> bool:
        """Whether a function that ended at ``ended`` (``RealTimeLimits.elapsed``) ended
        past the firing's deadline."""
        return firing_ids is not None and firing_ids.deadline is not None and ended > firing_ids.deadline

    @staticmethod
    def _parameters_of(function: Callable) -> "Mapping[str, inspect.Parameter]":
        """The parameters of ``function`` by name, none when it has no signature to read."""
        try:
            return inspect.signature(function).parameters
        except (TypeError, ValueError):
            return {}

    @staticmethod
    def _add_tokens_to_places(  # landing
        results: Union[Results, Placement],
        outputs: Sequence[OutputArc],
        place_names_to_nodes: dict[PlaceNodeName, Place],
        net: Optional[Net] = None,
        firing_ids: Optional[FiringTokenIds] = None,
        transition: Optional[str] = None,
        inputs: Sequence[InputArc] = (),
    ) -> dict[PlaceNodeName, Place]:
        """Land a firing's result, by output arc name or a placement, along ``outputs``,
        its transition's output arcs, all or nothing: every output is
        checked before any token lands, its arc's name, its type, the nets a nested
        place's token must carry and its keys, so one that does not fit raises with
        no place changed. A name that is not one of ``outputs`` raises ``ValueError``,
        and so do a number of tokens along an arc that it does not allow, a token
        passed on along an arc that does not declare passing on its input arc, and a
        new token along one that does (``NetCheck.ensure_output_count``,
        ``ensure_passed_on_along``); ``transition`` is its name, for their messages.

        A deposited token is a new token with a fresh id from ``net`` (a copy
        included), and a token passed on (``PassOn``) is the token the firing took,
        moved, with the id it had while it stays in its net (``PassingOn``). They land
        along the arcs in the order ``outputs`` gives, in the order given, or, for a
        ``Placement``, in the order of its pairs (``_placed_deposits``), recorded on
        ``firing_ids.produced`` if given, each as the newest of its place but a token
        passed on to the place it was taken from, which keeps the position it had
        there. A token deposited into a port, a key that is a
        ``Port`` pair, gets its id from the port's subnet (``TokenIds.minter``).
        Without a net no ids are assigned: the places belong to no net.

        A value goes to a place by its disposition there
        (``NetCheck.value_disposition_for_place``): a batch extends the place element by
        element, one token (a whole list at a place of lists, along an arc of at most
        one token, included) is appended, and an empty batch deposits nothing. Along
        any other arc into a place of lists the value is a list of tokens, each of
        them a list, and anything else raises ``TypeError``
        (``NetCheck.ensure_a_list_of_tokens_along``). ``None``, or an arc left out,
        deposits nothing, but where ``None`` is one token: along an arc that must carry a token
        into a place that admits it, ``inputs`` being the transition's input arcs
        (``NetCheck.none_is_a_token_along``). One object that
        lands along two arcs lands as itself along the first and as a copy along each
        other unless it is frozen (``Copies``); a token passed on, or one that carries a
        net, is never copied, so sending it along two arcs is refused.

        What the body wrote into the nets it took with their tokens
        (``firing_ids.writes``) is checked with the outputs and lands before them, in
        the order written (``BodyWrites``), and every net a landing token carries
        lands once (``BodyWrites.ensure_nets_land_once``). Once everything fits, and
        before anything lands, every firing reserved in the nets of the tokens an arc
        of ``inputs`` that cancels what is reserved took is cancelled
        (``CancelsReserved``).
        """
        arcs_by_name = {arc.name: arc for arc in outputs}
        unknown = [name for name in results.by_arc if name not in arcs_by_name] if isinstance(results, Results) else []
        if unknown:
            raise ValueError(
                f"the result names {', '.join(repr(name) for name in unknown)}, which "
                f"{'is not an output arc' if len(unknown) == 1 else 'are not output arcs'} of its transition; its "
                f"output arcs are {', '.join(repr(name) for name in arcs_by_name) or 'none'}"
            )

        handed = PassingOn.handed(firing_ids)
        taken = firing_ids.taken if firing_ids is not None else {}
        judged = net._frozen if net is not None else {}
        claimed: set[tuple[ArgumentName, int]] = set()
        carriers: set[int] = set()  # the tokens landing that carry a net, by identity
        landed: set[int] = set()  # the objects named along the arcs so far, by identity

        # Every deposit worked out and checked before any is made, each token with its
        # keys, stale as it lands where the body's writes changed a net it carries.
        deposits: list[tuple[
            str, PlaceNodeName, Place, list[Any], list[Optional[int]], list[Optional[int]], list[_Kept],
        ]] = []
        times = firing_ids.times if firing_ids is not None else None
        batch = times is not None
        landing_state = _Landing(net, firing_ids, transition, place_names_to_nodes, handed, taken, judged, claimed,
                                 carriers, landed)
        if isinstance(results, Placement):
            deposits = NetOperations._placed_deposits(results, outputs, inputs, landing_state)
        by_arc = results.by_arc if isinstance(results, Results) else {}
        for arc in outputs if isinstance(results, Results) else ():
            token = by_arc.get(arc.name)
            place_name = arc.place
            if batch and arc.name in by_arc and not isinstance(token, list):
                NetCheck.ensure_a_list_along_a_batch(token, arc, times or 1, transition)
            if arc.name not in by_arc or (
                token is None
                and not NetCheck.none_is_a_token_along(arc, place_names_to_nodes[place_name].type, inputs, batch=batch)
            ):
                NetCheck.ensure_output_count(arc, 0, taken, transition, times=times or 1)
                continue
            place = place_names_to_nodes[place_name]
            bare = PassingOn.bare(token)
            # At a place of lists, an arc of other than at most one token reads a list as a list of tokens.
            several = not NetCheck.at_most_one_along(arc, inputs, batch=batch)
            if several and token is not None and NetCheck.holds_lists(place.type):
                NetCheck.ensure_a_list_of_tokens_along(token, arc, place, taken, transition)
            NetCheck.ensure_token_type_matches_place_type(bare, place, several)
            disposition = NetCheck.value_disposition_for_place(bare, place, several)
            elements = list(token) if disposition == "batch" else [token] if disposition == "token" else []
            if disposition == "token" and isinstance(token, (list, tuple)):
                PassingOn.ensure_none_in(token, (
                    f"a PassOn inside the {type(token).__name__} that lands as one token in "
                    f"{_place_words(place_name)}: a token is passed on alone, or as an element of a list of tokens"
                ))
            deposited, kept, stamps = NetOperations._worked_out(arc, place, elements, landing_state)
            NetCheck.ensure_output_count(arc, len(deposited), taken, transition, times=times or 1)
            deposits.append((arc.name, place_name, place, deposited, kept, stamps,
                             NetOperations._landing_keys(arc, place, deposited, landing_state)))

        if firing_ids is not None:
            writes = BodyWrites.planned(firing_ids, handed, claimed)
            landing = [token for _arc, _name, _place, deposited, *_rest in deposits for token in deposited]
            landing += [token for _write, _place, put in writes for token in put]
            BodyWrites.ensure_nets_land_once(landing, firing_ids, writes)
            if net is not None:
                # Everything fits: what is reserved in the tokens taken to be cancelled ends first.
                CancelsReserved.cancel(net, inputs, firing_ids)
            BodyWrites._apply(writes, firing_ids)

        updated_places = {}
        for arc_name, place_name, place, deposited, kept, stamps, keys in deposits:
            if net is None:
                _Writers.append(place, deposited, kept=keys)
            else:
                # A port's ids are its subnet's, whichever net deposits.
                ids = TokenIds._append(TokenIds.minter(net, place_name), place, deposited, kept, stamps, keys)
                if firing_ids is not None:
                    firing_ids.produced.extend(ArcToken(arc_name, place_name, token_id) for token_id in ids)
            updated_places[place_name] = place
        return updated_places

    @staticmethod
    def _worked_out(
        arc: OutputArc, place: Place, elements: list[Any], landing: "_Landing",
    ) -> tuple[list[Any], list[Optional[int]], list[Optional[int]]]:
        """What ``elements``, the tokens a landing firing gives along ``arc`` into
        ``place``, come to (``_add_tokens_to_places``): each token to deposit, the id a
        token passed on keeps or ``None`` for a fresh one, and the arrival stamp it
        keeps or ``None`` to land as the newest. An object given earlier in the
        landing (``landing.landed``) lands as a copy, unless frozen (``Copies``), and a
        token passed on, or one that carries a net, is refused a second time. A token
        passed on is claimed (``PassingOn.claim``) and goes only along the arc that
        passes on its input arc, a new token only along one that does not
        (``NetCheck.ensure_passed_on_along``); a token that carries a net is noted in
        ``landing.carriers`` and enters only a net on its clock."""
        place_name = arc.place
        originals, memo = list(elements), {}
        elements = list(elements)
        for position, element in enumerate(originals):
            if id(element) not in landing.landed:
                continue
            PassingOn.ensure_none_in(element, (
                f"PassOn of {PassingOn.bare(element)!r} along a second arc, to {_place_words(place_name)}: a "
                f"token taken once is passed on once, along one arc"
            ))
            if NestedNets.holds_nets(element):
                NetOperations._refuse_a_second_arc(element)
            elements[position] = Copies.handed(element, landing.judged, memo)
        landing.landed.update(id(element) for element in originals)
        deposited: list[Any] = []
        kept: list[Optional[int]] = []
        stamps: list[Optional[int]] = []
        for element in elements:
            if not isinstance(element, PassOn):
                NetCheck.ensure_passed_on_along(arc, None, landing.transition)
                deposited.append(element)
                kept.append(None)
                stamps.append(None)
                continue
            name, index = PassingOn.claim(
                element, landing.handed, landing.claimed, landing.taken, along=arc.passes_on,
            )
            NetCheck.ensure_passed_on_along(arc, name, landing.transition)
            deposited.append(landing.taken[name][index])
            kept.append(NetOperations._id_kept(landing.net, landing.firing_ids, name, index, place_name))
            stamps.append(
                NetOperations._stamp_kept(landing.firing_ids, name, index, place, landing.place_names_to_nodes),
            )
        for each in deposited:
            if NestedNets.holds_nets(each):
                if id(each) in landing.carriers:
                    NetOperations._refuse_a_second_arc(each)
                landing.carriers.add(id(each))
                if landing.net is not None:
                    NetClocks.ensure_may_enter(landing.net, [each], f"a landing in {_place_words(place_name)}")
        return deposited, kept, stamps

    @staticmethod
    def _landing_keys(arc: OutputArc, place: Place, deposited: list[Any], landing: "_Landing") -> list["_Kept"]:
        """The keys of the tokens ``deposited`` along ``arc`` into ``place``, worked out
        as they land (``_KeptKeys.landed``), the place's net asked for its minter so that
        a port pair names a subnet place of it."""
        keys = _KeptKeys.landed(place, deposited)
        if landing.net is not None:
            TokenIds.minter(landing.net, arc.place)
        return keys

    @staticmethod
    def _placed_deposits(
        placement: Placement, outputs: Sequence[OutputArc], inputs: Sequence[InputArc], landing: "_Landing",
    ) -> list[tuple[str, PlaceNodeName, Place, list[Any], list[Optional[int]], list[Optional[int]], list["_Kept"]]]:
        """The deposits of ``placement``, one for each of its pairs in its order, each
        one token along its arc (``_add_tokens_to_places``). Each pair is judged in
        turn, and the first at fault raises: ``ValueError`` for an arc that is not one
        of ``outputs``; ``TypeError`` for a ``Results`` or a ``Placement`` as a token,
        a ``PassOn`` inside a token, and a token that does not fit the arc's place;
        then as ``_worked_out`` judges it. Once every pair is judged, each output
        arc, in the order declared, carries a number of tokens it allows
        (``NetCheck.ensure_output_count``), times the ``times`` of a batch firing."""
        arcs_by_name = {arc.name: arc for arc in outputs}
        firing_ids = landing.firing_ids
        times = firing_ids.times if firing_ids is not None else None
        counts = {arc.name: 0 for arc in outputs}
        deposits = []
        for position, (name, token) in enumerate(placement.pairs):
            arc = arcs_by_name.get(name)
            said = f"transition {landing.transition!r}: pair {position} of its placement"
            if arc is None:
                raise ValueError(
                    f"{said} names {name!r}, which is not an output arc of the transition; its output arcs are "
                    f"{', '.join(repr(each) for each in arcs_by_name) or 'none'}"
                )
            place = landing.place_names_to_nodes[arc.place]
            bare = PassingOn.bare(token)
            NetCheck.ensure_not_a_result_form(bare, arc.place)
            if isinstance(token, (list, tuple)):
                PassingOn.ensure_none_in(token, (
                    f"a PassOn inside the {type(token).__name__} that {said} gives along output arc {name!r}: a "
                    f"pair's token is one token, and a token is passed on alone, PassOn(token)"
                ))
            if not CompareTypes.between_value_and_type(bare, place.type):
                raise TypeError(
                    f"{said} gives along output arc {name!r} to {_place_words(arc.place)} a token of type "
                    f"{type(bare).__name__}, which does not fit the place's type, {_spelt(place.type)}"
                )
            if place.nested:
                NestedNets.ensure_nested_token(bare, place)
            deposited, kept, stamps = NetOperations._worked_out(arc, place, [token], landing)
            counts[name] += 1
            deposits.append((
                name, arc.place, place, deposited, kept, stamps,
                NetOperations._landing_keys(arc, place, deposited, landing),
            ))
        for arc in outputs:
            NetCheck.ensure_output_count(arc, counts[arc.name], landing.taken, landing.transition, times=times or 1)
        return deposits

    @staticmethod
    def _refuse_a_second_arc(token: Any) -> NoReturn:
        """``ValueError`` for a token that carries a net, sent along a second arc."""
        raise ValueError(
            f"a token that carries a net, {NestedNets.summary(token)}, sent along two arcs: it can be neither copied "
            f"nor shared"
        )

    @staticmethod
    def _stamp_kept(
        firing_ids: Optional[FiringTokenIds], name: ArgumentName, index: int, place: Place,
        place_names_to_nodes: dict[PlaceNodeName, Place],
    ) -> Optional[int]:
        """The arrival stamp a token passed on keeps as it lands in ``place``: the
        stamp it had, taken by arc ``name`` at ``index``, when ``place`` is the place
        it was taken from, where it keeps its position; ``None``,
        to land as the newest, anywhere else."""
        if firing_ids is None:
            return None
        source, _ids = firing_ids.consumed[name]
        stamps = firing_ids.arrivals.get(name, [])
        if index >= len(stamps) or place_names_to_nodes.get(source) is not place:
            return None
        return stamps[index]

    @staticmethod
    def _id_kept(
        net: Optional[Net], firing_ids: Optional[FiringTokenIds], name: ArgumentName, index: int,
        place_name: PlaceNodeName,
    ) -> Optional[int]:
        """The id a token passed on keeps as it lands in ``place_name``: the id it
        had, taken by arc ``name`` at ``index``, when the place's ids are minted by
        the net it was taken from; ``None``, for a fresh one, through a port into
        another net."""
        if net is None or firing_ids is None:
            return None
        source, ids = firing_ids.consumed[name]
        if index >= len(ids) or TokenIds.minter(net, source) is not TokenIds.minter(net, place_name):
            return None
        return ids[index]

    @staticmethod
    def _deposit_and_record(
        net: Net,
        transition: Transition,
        result: Any,
        place_names_to_nodes: dict[PlaceNodeName, Place],
        firing_ids: FiringTokenIds,
        duration_ms: float,
    ) -> None:
        """Land a firing whose body returned ``result``, then record its ``Landed``
        on success. The result is turned into its result by
        output arc name or its placement (``ResultsByArc.of``), and landed all or nothing
        (``add_tokens_to_places``): a result that cannot be given so, or an
        output that does not fit its place, by its type, its nets or its keys, a key
        function that raises included, fails the firing with nothing deposited, the
        tokens it took put back where they were (``put_back_taken``) and ``Failed``
        recorded, of kind ``"result"``, and raises ``TransitionFailedError`` carrying them,
        the error it met its cause, as a body that raises does. Shared by
        sequential firing and the concurrent runner's completion paths, so both report
        every firing exactly once."""
        try:
            NetOperations._add_tokens_to_places(
                results=ResultsByArc.of(transition, result, place_names_to_nodes),
                outputs=transition.outputs,
                place_names_to_nodes=place_names_to_nodes,
                net=net,
                firing_ids=firing_ids,
                transition=transition.name,
                inputs=transition.inputs,
            )
        except Exception as exception:
            NetOperations._put_back_taken(firing_ids, place_names_to_nodes, net)
            NetEvents._record_failed(net, transition.name, firing_ids, exception, "result")
            raise TransitionFailedError(
                transition.name, NetOperations.taken_by_arc(transition, firing_ids), landing=exception,
            ) from exception
        NetEvents._record_landed(net, transition.name, firing_ids, duration_ms)

    @staticmethod
    async def fire(
        net: Net, transition: Optional[str] = None, *, wait: bool = False, threads: Optional[int] = None,
    ) -> Optional["Firing"]:
        """Launch one firing of ``net`` now and hand back its ``Firing``.
        It returns at launch: the body runs on, and its result is landed by
        the next call on the net that lands, ``wait``, ``catch_up``, another ``fire`` or
        ``step``, or a run, each of which first lands what has returned and fails what
        is out of time. An inline body runs within the launch and lands before this
        returns. With ``wait`` it returns once the firing has ended, its outcome on the
        handle.

        Naming ``transition``, it launches that transition, chosen by no selector, or
        refuses with the first reason that applies, and nothing changes:
        ``UnknownTransitionError``; ``FunctionStillRunningError``; ``NetHeldError``;
        ``NotEnabledError`` (switched off, its auto-concurrency reached, or no binding);
        ``NotDueError`` for a timed transition not yet due (``Transition.timing``);
        ``OutrankedError``; ``TokensBeingReadError`` or ``CarrierBusyError``, waiting
        for a free token; ``WaitingForThreadError``. The caller may ask again.

        Naming none, it launches the net's choice, one deep step: the turns ahead of
        its own (inner-first places, then the ring after its cursor), its selector's
        choice, then the turns behind, by the stepping rules of its places
        (``NestedNets``). Where the turn falls to a net inside, that firing is launched,
        run and landed within the call, its handle's ``path`` the way down. ``None``
        when nothing could fire, which is no error; refused only while a function the
        engine abandoned still runs or the net is held still.

        ``threads`` is the capacity in threads the call is judged by (``BodyThreads``),
        16 unless given: a body on a thread launches only while what is in use in the
        net and the nets inside it, whoever launched them, leaves room for it. A guard,
        a filter, a priority or a selector that fails raises as it is, before anything
        launches. An observer that raises when told of the launch does not stop it: the
        firing is in flight, and the observer's error is raised.

        A firing of a transition that waits for its launch is reserved, not launched
        (``Transition.waits_for_launch``): the handle says so (``Firing.reserved``), no
        thread is needed for it, and ``wait`` does not wait on it. ``launch`` launches it."""
        from petritype.core.firings import Launching
        return await Launching.fire(net, transition, wait=wait, threads=threads)

    @staticmethod
    async def launch(
        net: Net,
        transition: Optional[str] = None,
        *,
        firing: Optional[int] = None,
        value: LaunchValue = None,
        wait: bool = False,
        threads: Optional[int] = None,
    ) -> "Firing":
        """Launch a firing reserved in ``net`` (``Transition.waits_for_launch``) and hand
        back its ``Firing``, the handle ``fire`` or ``step`` handed back: the oldest
        reserved of the transition named ``transition``, or the one whose id is
        ``firing``, one of the two. ``value``, ``None``, a boolean, a finite number or a
        text, is handed to its body as ``FiringInfo.launch_value``; anything else is
        refused with ``ValueError``, and naming both or neither with ``TypeError``,
        before anything happens. At the launch, and only then, its thread is taken, the
        net's parameters are read, its clock starts and ``Launched`` is recorded; from
        then on it is a firing in flight, returned at launch as ``fire`` returns, or with
        ``wait`` once it has ended.

        Refused with the first reason that applies, the reservation left standing:
        ``HeldByBodyError`` for a body's call on a net of its own tree or for a net a
        firing holds; ``UnknownTransitionError``; ``FunctionStillRunningError``;
        ``NetHeldError``; ``NotReservedError`` when nothing is reserved for the
        transition, the firing is not reserved, or the transition does not wait for its
        launch; ``NotEnabledError`` while the firing's transition is switched off,
        the firing launched as if nothing had happened once it is switched on;
        ``WaitingForThreadError`` or ``ThreadUnavailableError`` as ``fire``.
        ``threads`` is as for ``fire``.

        A reservation in a net inside, a subnet's or a net a token carries, encapsulated
        or exposed alike, is launched as a firing by name there is: on that net
        (``Net.subnet``, the token's net), handing back the handle the deep step that
        reserved it handed back, its ``path`` as that step gave it."""
        from petritype.core.firings import Launching
        return await Launching.launch(net, transition, firing=firing, value=value, wait=wait, threads=threads)

    @staticmethod
    async def cancel(net: Net, transition: Optional[str] = None, *, firing: Optional[int] = None) -> "Firing":
        """Cancel a firing reserved in ``net`` (``Transition.waits_for_launch``), named as
        ``launch`` names one, the oldest reserved of the transition named
        ``transition`` or the one whose id is ``firing``, and hand back its ``Firing``,
        the handle ``fire`` or ``step`` handed back. Naming both or neither is refused
        with ``TypeError``. As every call that lands, it first lands what has returned
        and fails what is out of time. The firing then fails as ``"cancelled"``, as each
        reservation does in ``cancel_in_flight``: its tokens go back with their ids,
        the room it held is free, ``Failed`` is told to the observers and the record,
        and its ``Firing`` carries that outcome. Its transition may be switched on or
        off.

        Refused with the first reason that applies, nothing changed, as ``launch`` is
        in the like case: ``HeldByBodyError``; ``UnknownTransitionError``;
        ``NotReservedError``. What keeps a body from starting, a function still
        running, the net held still or no thread, does not refuse it. A reservation in
        a net inside is cancelled on that net, as ``launch`` launches one there. A
        firing in flight is not cancelled this way (``cancel_in_flight``)."""
        from petritype.core.firings import Launching
        return await Launching.cancel(net, transition, firing=firing)

    @staticmethod
    async def step(net: Net, *, wait: bool = False, threads: Optional[int] = None) -> list["Firing"]:
        """Launch a maximal step of ``net``'s own transitions and hand back their
        ``Firing`` values in launch order, possibly none, which is no error.
        It is exactly what one step of a run's launch phase launches: the
        transitions firable as it starts at the priority level fixed then, chosen in
        turn by the net's selector or tie-break, each as many times as its
        auto-concurrency and its tokens allow, within the capacity in threads
        (``threads``, as for ``fire``). Nothing in the nets inside it launches. Nothing
        lands while it launches; inline bodies run as they launch and land in launch
        order before it returns. With ``wait`` it returns once every firing it launched
        has ended. Refused only while a function the engine abandoned still runs or the
        net is held still. Where the system refuses a thread with no body of the net in
        flight, ``ThreadUnavailableError`` is raised, unless the step launched something
        already, which it keeps and hands back. A firing of a transition that waits for
        its launch is reserved, as for ``fire``."""
        from petritype.core.firings import Launching
        return await Launching.step(net, wait=wait, threads=threads)

    @staticmethod
    async def wait(net: Net, firings: Sequence["Firing"]) -> list[Optional["FiringOutcome"]]:
        """Block until each of ``firings`` has landed or failed, landing whatever of
        ``net`` returns meanwhile and failing what runs out of time, and hand back each
        one's ``FiringOutcome`` in the order given, one for each firing handed. A firing
        that has ended already answers at once. Each must be one ``fire`` or ``step`` of
        ``net`` handed back. A firing reserved is not waited for: it stays reserved and
        its place in the list holds ``None``, its outcome as its handle says it
        (``Firing.outcome``)."""
        from petritype.core.firings import Launching
        return await Launching.wait(net, firings)

    @staticmethod
    async def catch_up(net: Net) -> list["Firing"]:
        """Land whatever of ``net`` has returned and fail whatever is out of time,
        without blocking, and hand back the firings it ended, in that order:
        for a program that draws frames and must not stop to wait."""
        from petritype.core.firings import Launching
        return await Launching.catch_up(net)

    @staticmethod
    async def until_returned(net: Net) -> None:
        """Wait until a call on ``net`` has something to land, landing nothing and
        changing nothing: until the body of a firing in flight in the net, or in a net
        inside it at any depth, has returned and is not yet landed, or the earliest
        real-time limit among those firings passes on the source of the net's clock,
        at once if either is so already; or until a function the engine abandoned
        there, under the running event loop, has returned; or until the net's clock
        reads the instant an answer kept for a time stops holding (``recheck_in``),
        which a clock that stands still reaches only by ``advance``. A body launched while it waits counts too, so with nothing in
        flight it waits for the first body launched later. No poll: the return wakes
        it. The program then lands with ``catch_up`` on the net the firing is in, or
        ``wait``, ``fire`` or ``step``. For a program that waits on other things as
        well, requests from outside say, as the protocol runner does."""
        EncapsulatedNets.ensure_body_may_read(net, "waiting for a body of it to return")
        from petritype.core.firings import Launching
        return await Launching.until_returned(net)

    @staticmethod
    async def cancel_in_flight(net: Net) -> list["Firing"]:
        """Cancel every firing in flight in ``net`` and in the nets inside it, at any
        depth, and hand back their ``Firing`` values: ``net``'s own first, then those
        of each net inside, depth first, each net's in the order launched. The nets
        inside a net are looked for once its own firings are cancelled, so a firing in
        a net a token one of them held carries is cancelled too, and nothing is left
        reserved or in flight anywhere in the tree. As
        every call that lands, it first lands what has returned, in each of those
        nets, and fails what is out of time; each firing still in flight then fails as
        ``"cancelled"``: its tokens go back with their ids, ``Failed`` is told to the
        observers and the record, and its ``Firing`` carries that outcome. An async
        body's task is cancelled and given one turn of the loop to stop; a function
        still running is abandoned (``AbandonedFunctions``), and the net launches
        nothing until it returns. Every firing reserved ends so too, in the order
        reserved among the others, its tokens back and no function abandoned. For a
        program about to replace its net, as the
        protocol runner does at a ``reset`` or a ``load``. An observer that raises as
        it is told is raised once every firing has ended."""
        from petritype.core.firings import Launching
        return await Launching.cancel_in_flight(net)
