"""The petritype Runner — observable, interactive execution of a net in selectable modes.

Lifted from the `examples/execution_modes/` prototype. **One way to define a net** (a
`Net`); **one `Runner`**; the execution mode is selected by `RunContext.mode`.

Layers built so far:
- **Execution:** `SEQUENTIAL` / `CONCURRENT` firing, built on the engine's launch and landing.
- **Rounds:** a run goes by rounds. A round first lands what has returned anywhere in the
  tree the net is in, from the outermost net down, then takes the input that has arrived,
  launches in the net and in every net inside it where the run fires, step after step
  (``NetOperations.step``'s maximal step), and lands every firing in them whose transition
  function has returned, net by net, a net before the nets inside it, each net's in the
  order launched. Each landing judges once, as it begins, which functions have returned.
  Nothing lands and nothing fails while it launches, so a net that can
  always fire makes one move a round. A round that changed anything is followed by the next
  at once; otherwise the run waits, blocked, for a transition function to return, input, a
  stop, a real-time limit or a deadline, never on a fixed time. In sequential mode a round
  is one firing, launched and landed. The firings in flight are the nets'
  (``petritype.core.firings``): a run lands every firing in flight in its net and every net
  inside it, at any depth, whoever launched it, the nets of passive places included, one in
  a net a firing has with its token once that firing has ended, and,
  once every net of it has landed, launches the tries due there too, the earliest due
  first; and a ``Fire`` given as input launches in the input step and lands with the
  round's firings.
- **Observation:** an observer belongs to the net, not the run
  (``NetOperations.observe``): it is called at every change, each input
  applied, each launch, each landing or failure, in the net and the nets inside it, in
  order, on the run's thread, with the event and the live net (``NetEvents``). The run
  calls nothing else. ``net.in_flight`` names the transitions with a firing in flight, so a
  thread reading the net during a long synchronous transition function can tell what is
  working; a transition has up to its ``auto_concurrency`` firings in flight. A transition
  function on a thread, the default for a synchronous one, leaves the loop free; one declared
  ``inline`` holds the loop until it returns.
- **Input:** typed commands placed on `RunContext.inbox` (an `asyncio.Queue` the caller
  owns) and **taken at the start of each round** — the runner is the only thing that mutates
  the net. A control/UI produces commands; it never touches the net.
- **Real-time:** `run_indefinitely` drives the net by rounds until `stop` is set,
  waiting for input when nothing can fire (it never stops just because nothing is enabled),
  and then gives a `RunSummary`;
  its `pace` is the least time between the starts of two rounds.
- **Transition functions on threads:** a synchronous transition function runs on a thread
  unless its transition declares it `inline`, so blocking user code can't stall the runner,
  and every firing ends by its transition's `real_time_limit` (`RealTimeLimits`,
  `AbandonedFunctions`).
- **Arcs that leave their tokens:** a transition can be handed a place's tokens as an
  argument without taking them, through a read or survey arc (`transition_names_to_read_arcs`).
- **Limits:** `Runner.run(ctx, stop_after_n_firings=N)` limits its firings — it always returns a
  `RunSummary` whose `quiesced` flag tells a stop from completion. `RunContext.
  error_after_n_firings` is a fuse on one run: `TooManyFiringsError` is raised as the run is
  about to launch past it. Both count each run's launches from none, in every mode, whoever asked for them, the
  run's own and a `Fire` or a `Launch` given as input; a reservation is not among them.
- **Reservations:** a firing of a transition that waits for its launch
  (``Transition.waits_for_launch``) is reserved as a run chooses it, and a `Launch` given as
  input, or a `launch` control's press, launches it while its transition is switched on; a
  `Cancel` or a `cancel` control's press cancels it. A run's firings in flight are the
  launched ones: a run with only reservations left is at rest, waiting for input, and a run
  that ends says so (``RunSummary.waiting``).
- **Validation:** a token is checked where it enters, once: at build, by a deposit, by an
  inbox command as it is applied, by a put or a load. No run, ``fire`` or ``step`` sweeps
  the marking, which a program changes only through the library.
- **Nested tokens:** a token of a ``nested`` place holds nets of its own (``NestedNets``),
  which every loop here runs as part of running the outer net, in the order each place's
  stepping rule gives (``rules/nets-inside-nets.md`` 23): sequential firing makes one deep
  step (``NetOperations.fire`` naming none); a concurrent run's round gives each net the
  turn for a maximal step, and launches in a net's inner-first nets, else in the net itself
  and its take-turns nets in turn, else in its outer-first nets (``_launch_in``). Firings in
  different nets, and several in one net inside, may be in flight together, and a function
  that runs keeps no net waiting. Nothing launches in a net of a token an outer firing in
  flight took or reads, nor in the subnet of a subnet place one of whose ports an outer
  firing reserved or in flight has an arc on, other than an inhibitor arc. An inner
  firing is counted by the net it fires in, and against the run's fuse and its
  ``stop_after_n_firings`` as a launch.

Design notes realised here:
- **Functional, no `__init__`:** `Runner` is a namespace class of functions (matching
  `NetOperations`); run-state lives in the `Net` (mutated in place)
  plus a passive `RunContext` the caller owns.
- **Commands target places, transitions or the net.** Places: `Extend` (append a list of
  tokens) / `SetTokens` (replace; `[]` clears) / `Remove` and `Replace` (one token by its id), and at
  a quantitative place `AddAmount`, `RemoveAmount` and `SetAmount`.
  Transitions: `SwitchOn` / `SwitchOff`, `Fire` (launch it now, or be refused with the reason),
  `Launch` / `Cancel` (a reservation); a transition's constants are fixed when the net is
  built. The net: `SetParam` (one of ``net.params``). Each is applied whole or refused whole.
  Bad and refused commands are told to the net's observers (`CommandRefused`), then dropped
  and logged at warning level, or raised under `RunContext.strict`.
- **Encapsulated nets:** every net is encapsulated unless its definition declares it exposed, the net a
  `RunContext` drives included. A command the program makes is outside the net, so
  `Extend` and `SetTokens` at a place of an encapsulated net that is not one of its ports are
  refused with `EncapsulatedNetError`, raised in every context, strict or not, since the place
  not being a port is a matter of the net's definition; so is one refused for another reason
  first (`PetritypeError.also`); a command a control of the net gives
  (`apply_control`, `by_control`) is inside and lands, pressed by the program or a viewer, and
  is refused to a transition function that holds the net, and to everyone while a firing holds
  it, until it lands. The knobs and `Fire` stay with the program (`EncapsulatedNets`).
- **Controls:** a control-map ``{name: ControlSpec}`` binds widgets to commands; a net
  declares one with ``@petri_net(controls=...)`` and its place styles (``PlaceStyle``) with
  ``place_styles=...``, which the protocol runner serves to viewers (PROTOCOL.md §5.1, §6).
  A control's function reads the net, changes nothing and gives one command or none.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime
import functools
import inspect
import logging
import math
import sys
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Literal, NamedTuple, NoReturn, Optional, Sequence, Union

from pydantic import BaseModel, ConfigDict

from petritype.core.characters import Characters, JsonWords
from petritype.core.clock import LAST_WORDS, ClockStates, _instant
from petritype.core.firings import Firing, Flights, Launching, _Flight
from petritype.core.net_components import (
    _CHANGE,
    AbandonedFunction,
    AbandonedFunctions,
    BeforeNowError,
    CarriedWrites,
    CarrierBusyError,
    ControlValueError,
    Containment,
    NetClocks,
    Counts,
    EncapsulatedNetError,
    FiringCounts,
    EncapsulatedNets,
    FiringTokenIds,
    FunctionStillRunningError,
    HeldTokens,
    Firable,
    Member,
    Net,
    NetTimeDeadlines,
    Retries,
    NetHeldError,
    KeptAnswers,
    NetOperations,
    NetParams,
    NoSuchTokenError,
    NotDueError,
    NotEnabledError,
    NotReservedError,
    ThreadLimits,
    Transition,
    NetEvents,
    HeldByFiringError,
    NestedNets,
    OutrankedError,
    PetritypeError,
    Place,
    QuantitativePlace,
    QuantitativePlaceError,
    Questions,
    SubnetPlace,
    ThreadLimit,
    TimedTransitions,
    TokenIds,
    TokensBeingReadError,
    UndeclaredReachError,
    UnknownTransitionError,
    WaitingForThreadError,
    _Change,
    _Kept,
    _KeptKeys,
    _Next,
    _QuantitativePlaces,
    _REPLACED_BY_PASS_ON,
    _Refusals,
    RemovedAlreadyError,
    _RunWatch,
    _Writers,
    _place_words,
)
from petritype.core.events import CommandRefused, PlaceKey
from petritype.core.outside_writes import AmountWrite, AmountWrites, OutsideWrite, OutsideWrites
from petritype.core.waiting import EndReason, Outstanding, WaitedFor, Waiting, Waits

_log = logging.getLogger(__name__)



class RunSummary(BaseModel):
    """What one ``Runner.run`` or ``Runner.run_indefinitely`` call executed and why it ended. Constructed by the Runner — treat it as
    read-only output. New fields may be added in any release: reading attributes is
    forward-compatible; don't construct one yourself or match its fields exhaustively.

    - ``ended_because`` — the primary reason the call ended: the first of ``reasons``.
      ``None`` only in the summary of a call that failed (``TooManyFiringsError``), whose
      error is why it ended.
    - ``reasons`` — every reason that the call knows to hold (``rules/firing.md`` 36), in this
      order: ``"instant_reached"``, the clock reads ``until`` or later; ``"stopped"``, by
      ``ctx.stop``; ``"launch_limit_reached"``, ``stop_after_n_firings`` is spent;
      ``"waiting"``, it waits for something that it cannot bring about itself;
      ``"horizon_reached"``, asked of a net inside another, it may move the clock no further
      (``HorizonForRunsInside``); ``"at_rest"``, nothing is left for it to do and it waits for
      nothing.
    - ``waits_for`` — everything that the call waits for, each a ``WaitedFor`` with what holds it
      back (``held_back_by``), empty unless ``"waiting"`` is among the reasons. What has an
      instant comes first, the earliest first; at one instant net by net, from the outermost net
      down, a net with all that is inside it before the next. Then what has none, net by net:
      that the net is held, then by transition as declared and by firing id. What is due later
      than the clock's reading is named only by a call given no ``until``. A call that ended at
      its limit, or was stopped, asks no function to say why: it names what it knows, which
      leaves out what rests on a guard's or a filter's answer, a transition that waits for a
      token in use say, and it does not say that the nets are at rest.
    - ``quiesced`` — whether the nets are at rest: whether ``"at_rest"`` is among the reasons.
      Where it is False, call ``run`` again to continue (state lives in the net — nothing
      resumes by itself).
    - ``waiting`` — one answer in place of the list ``waits_for``. None, unless the call ended
      at rest short of quiescence: then the first kind of thing
      the net waits for (``Waiting``), as ``NetOperations.waiting`` tells it, a
      firing reserved, a thread that a net around has, the clock, a firing between
      tries switched off, a free token or a net held still; for a run given an instant, ``ClockWaiting`` for something
      due by it that did not launch, at or before the clock's reading. A run ends for none
      of these while a firing is in flight in its net or a net inside it, which it lands first,
      nor while it waits for a function abandoned there to return, or, with something to
      launch, for a firing around its net to let go of it.
    - ``counts``   — the call's four counts (``Counts``): every reservation, launch,
      landing and failure made in its net and every net inside it, at any depth,
      while it went, whoever made it, the program included, a firing launched as it
      was chosen counted as reserved and launched, a cancelled one as failed. A
      firing in flight as the call started counts as landed or failed, not as
      launched. The launches are those the fuse and ``stop_after_n_firings``
      count, so the summary agrees with the limit that ended the call. They
      describe the run; ``FiringCounts.of_net`` counts the net's own transitions
      only.
    - ``transition_counts`` — the counts that moved during the call for each of
      the outer net's own transitions, by name (in place of ``fired``); a
      firing inside a net within it is not among them.

    Per-firing detail (timestamps, token values, orderings) is the events' job
    (``NetOperations.observe``, ``Net.drain_events``), not extra fields here.
    """

    model_config = ConfigDict(frozen=True)

    quiesced: bool
    counts: Counts = Counts()
    transition_counts: dict[str, Counts] = {}
    waiting: Optional[Waiting] = None
    ended_because: Optional[EndReason] = None
    reasons: tuple[EndReason, ...] = ()
    waits_for: tuple[WaitedFor, ...] = ()


# What a run ends with: whether its nets are at rest, the one answer of what the net waits
# for, every reason it ended for, the primary first, and everything it waits for
# (``rules/firing.md`` 36). No reasons where it ended at its limit on launches or was stopped,
# which are told once what was in flight has landed (``_without_asking``).
_Ended = tuple[bool, Optional[Waiting], tuple[EndReason, ...], tuple[WaitedFor, ...]]


class TooManyFiringsError(PetritypeError, RuntimeError):
    """The run had made the ``RunContext.error_after_n_firings`` launches it may make and was about to launch
    another firing, which its words name by its transition and where its net is. Raised *before*
    the offending firing consumes anything. ``summary`` is a
    ``RunSummary`` of what the interrupted call had executed (attached when the error
    leaves through a public ``Runner`` entry point)."""

    def __init__(self, message: str, summary: Optional[RunSummary] = None):
        super().__init__(message)
        self.summary = summary


class ExecutionMode(Enum):
    SEQUENTIAL = "sequential"
    CONCURRENT = "concurrent"


# --- Input commands (passive data; produced by a UI/caller, applied only by the runner) ---


@dataclass
class Extend:
    """Append a list of tokens to a place. The argument is *always* a list of tokens; a
    single token is a one-element list (`[token]`). ``place`` is a place's name, or a port
    of a subnet place by its pair, ``Port("Level 3", "Lobby")``: the net driven tells the
    change, naming the pair, and the port's subnet mints the new tokens' ids. The program
    is outside the net, and an encapsulated net, every net not declared exposed, takes it at a port
    only (``EncapsulatedNetError`` otherwise, ``EncapsulatedNets``); a control's is inside."""

    place: PlaceKey
    tokens: list


@dataclass
class SetTokens:
    """Replace a place's tokens with the provided list. `[]` clears the place. ``place``
    is a ``PlaceKey``, and an encapsulated net takes it at a port only, as for ``Extend``."""

    place: PlaceKey
    tokens: list


@dataclass
class Remove:
    """Remove the token whose id is ``token`` (``Place.token_ids``) from a place, telling
    ``Removed``; the place's other tokens keep their ids. Refused as
    ``NestedNets.remove`` refuses: a token the place does not hold, one a firing took
    included (``NoSuchTokenError``), one whose leaving would break the place's minimum
    (``BelowMinimumError``), one a firing reads (``BeingReadError``) and one whose net has a
    firing under way (``InFlightError``). ``place`` is a
    ``PlaceKey``, and an encapsulated net takes it at a port only, as for ``Extend``."""

    place: PlaceKey
    token: int


@dataclass
class Replace:
    """Replace the token whose id is ``token`` by ``value``, keeping its id and its
    position among the place's tokens, telling ``Mutated``. Refused as
    ``NestedNets.replace`` refuses, and ``value`` as ``Extend`` refuses a token. ``place``
    is a ``PlaceKey``, and an encapsulated net takes it at a port only, as for ``Extend``."""

    place: PlaceKey
    token: int
    value: Any


@dataclass
class AddAmount:
    """Add ``amount``, a number of the place's kind above 0, to a quantitative place, telling
    ``AmountAdded``. ``place`` is a ``PlaceKey``, and an encapsulated net takes it at a port only, as
    for ``Extend``. Refused as ``NestedNets.add_amount`` refuses."""

    place: PlaceKey
    amount: Union[int, float]


@dataclass
class RemoveAmount:
    """Remove ``amount``, a number of the place's kind above 0, from a quantitative place,
    telling ``AmountRemoved``. ``place`` is as for ``AddAmount``. Refused as
    ``NestedNets.remove_amount`` refuses."""

    place: PlaceKey
    amount: Union[int, float]


@dataclass
class SetAmount:
    """Make what is present at a quantitative place ``amount``, a number of the place's kind,
    telling what was present ``AmountRemoved`` and the number ``AmountAdded``. ``place`` is as for
    ``AddAmount``. Refused as ``NestedNets.set_amount`` refuses."""

    place: PlaceKey
    amount: Union[int, float]


@dataclass
class SwitchOn:
    """Switch a transition on: it may be selected to fire again."""

    transition: str


@dataclass
class SwitchOff:
    """Switch a transition off: it is not selected to fire until switched on."""

    transition: str


@dataclass
class SetParam:
    """Set one of the net's own parameters (``net.params``), which must have been
    declared at construction, to a value of its kind (``NetParams._kept_kind``)."""

    param: str
    value: Any


@dataclass
class Fire:
    """Fire one transition by name: launch it now, outer net only, counted as any firing
    is, or be refused with the reason, as ``NetOperations.fire`` naming it is:
    ``UnknownTransitionError``, ``FunctionStillRunningError``, ``NetHeldError``,
    ``NotEnabledError``, ``OutrankedError``, ``TokensBeingReadError``, ``CarrierBusyError``,
    ``WaitingForThreadError``; raised under ``strict``, else logged at warning level. What
    a ``fire`` control's press produces. It returns at launch: in a run it launches in the
    input step and lands with the round's firings; applied by ``Runner.drain_inbox`` it
    lands at the next call that lands on a net of its tree."""

    transition: str


@dataclass
class Launch:
    """Launch a firing reserved (``Transition.waits_for_launch``), outer net only: the
    oldest reserved of ``transition``, or the one whose id is ``firing``, one of the
    two, handing it ``value`` (``FiringInfo.launch_value``): ``None``, a boolean, a
    finite number or a text, and ``None`` alone where its transition has no transition
    function. Counted as a launch; or refused with the reason, as
    ``NetOperations.launch`` is: ``UnknownTransitionError``,
    ``FunctionStillRunningError``, ``NetHeldError``, ``NotReservedError``,
    ``NotEnabledError`` while its transition is switched off, ``WaitingForThreadError``;
    raised under ``strict``, else logged at warning level. What a ``launch`` control's
    press produces. It returns at launch, as ``Fire`` does."""

    transition: Optional[str] = None
    value: Any = None
    firing: Optional[int] = None


@dataclass
class Cancel:
    """Cancel a firing reserved (``Transition.waits_for_launch``), outer net only, named
    as a ``Launch`` names one: the oldest reserved of ``transition``, or the one whose
    id is ``firing``, one of the two. It fails as cancelled, its tokens back, as
    ``NetOperations.cancel`` cancels it, its transition switched on or off, and counts
    as failed; or it is refused with the reason, as that is: ``UnknownTransitionError``,
    ``HeldByFiringError``, ``NotReservedError``; raised under ``strict``, else logged at
    warning level. What a ``cancel`` control's press produces."""

    transition: Optional[str] = None
    firing: Optional[int] = None


Command = Union[
    Extend, SetTokens, Remove, Replace, AddAmount, RemoveAmount, SetAmount, SwitchOn, SwitchOff, SetParam, Fire, Launch,
    Cancel,
]


class _FailedInARun(NamedTuple):
    """A firing that failed in a run's tree while the run went (``_told``): its handle, and
    its transition as a note on another failure names it, with where its net was from the
    run's net unless it is the run's own (``Containment.where``)."""

    firing: Firing
    named: str


@dataclass
class RunContext:
    """Passive bundle of run-state the caller owns (data only, its ``threads`` checked as
    it is made — no hand-written ``__init__``).

    - ``net``       — the single source of truth (mutated in place).
    - ``mode``      — selects the firing orchestrator.
    - ``inbox``     — an ``asyncio.Queue`` of input commands, taken at the start of each
                      round; a command put there wakes a run that waits. A run whose
                      ``stop_after_n_firings`` is spent takes none.
    - ``stop``      — an ``asyncio.Event``; set it to end ``run_indefinitely``, waiting
                      or not.
    - ``strict``    — if True, a malformed or refused command raises; otherwise it is dropped and
                      logged. The net's observers are told of it either way (``CommandRefused``).
                      A write an encapsulated net refuses raises either way (``EncapsulatedNetError``,
                      or the reason that leads it, ``PetritypeError.also``).
    - ``threads``   — the thread limit a run states, a whole number, at least 1;
                      0, a negative, a number that is not whole, a boolean and text
                      are refused. One number for the tree the net is in, its outermost
                      net and every net inside that, kept in force there until another
                      call states one. ``None``, the default, states none: each round
                      judges by the one in force, 16 where none was ever stated in the
                      tree (``ThreadLimits.available``).
                      Each call of a transition function on a thread uses ``1 /
                      per_thread`` of it (``Transition.per_thread``) from the launch of
                      its try until its firing lands or fails or its try fails; an
                      inline or async one uses none. A firing launches only when its
                      transition function can start now, else its transition waits for
                      a thread, its tokens in their places (``ThreadLimits``). Each
                      synchronous transition function that is not inline runs on a
                      daemon thread of its own, had before the firing takes any token;
                      one the system refuses is a wait while a call counts, and with
                      none ``ThreadUnavailableError``. A sequential run has one firing in
                      flight at a time, which every limit allows. In
                      standard Python one thread runs Python code at a time, whatever the
                      limit.
    - ``thread_limit`` — while a run goes, its thread limit and threads in use
                      (``ThreadLimit``), read from the tree each round and again after
                      the round's landings, for reading; ``None`` otherwise.
    - ``error_after_n_firings`` — a fuse on each run: if set, the Runner raises
                      ``TooManyFiringsError`` the moment the run is about to launch
                      firing number n+1, in its net or a net inside it (checked just
                      before the launch, so a net that launches exactly n and quiesces
                      succeeds). Each run counts from none; a budget across runs is the
                      caller's to keep, from the ``RunSummary.counts`` of each. What
                      ``Runner.drain_inbox`` launches outside a run is held to none.
                      This is runaway protection; to end a run without an error after so
                      many launches pass ``stop_after_n_firings`` to ``Runner.run``.
    - ``n_launched`` — the firings launched while a run goes through this context, in
                      its net and every net inside it, whoever launched them, and those
                      a ``Fire`` or ``Launch`` applied through it outside a run
                      launched (``Runner.drain_inbox``), landed, failed or cancelled
                      since, over every run through it; a reservation is counted at its
                      launch.
    """

    net: Net
    mode: ExecutionMode = ExecutionMode.SEQUENTIAL
    inbox: Optional[asyncio.Queue] = None
    stop: Optional[asyncio.Event] = None
    strict: bool = False
    threads: Optional[int] = None
    error_after_n_firings: Optional[int] = None
    n_launched: int = 0
    thread_limit: Optional[ThreadLimit] = field(default=None, init=False)
    # The firings reserved through this context, a firing launched as it was chosen
    # among them, and what became of the firings counted in ``n_launched``: landed and
    # failed, at every depth, for ``RunSummary.counts`` (``_tally``).
    _n_reserved: int = field(default=0, init=False, repr=False)
    _n_landed: int = field(default=0, init=False, repr=False)
    _n_failed: int = field(default=0, init=False, repr=False)
    # What ``n_launched`` was as the run going through this context started, from which its
    # fuse counts (``_launched_in_the_run``).
    _launched_before: int = field(default=0, init=False, repr=False)
    # The recheck the run last woke for (``KeptAnswers.earliest``, ``_wait_for_a_change``),
    # an instant on the net's clock in milliseconds: one up to it, not worked out again
    # since, wakes it no more.
    _rechecked_at: Optional[int] = field(default=None, init=False, repr=False)
    # The reading of the net's clock as the run's last round began: a timed transition
    # due by then was looked at, and wakes the run no more (``_wait_for_a_change``).
    _looked_at: int = field(default=0, init=False, repr=False)
    # Whether the net was inside another as the round came to launch, so that the round launches the tries due around it.
    _inside: bool = field(default=False, init=False, repr=False)
    # While a run goes through this context, the firings that failed in its tree since it
    # started, one cancelled as asked for or declared left out, in the order told
    # (``_told``); ``None`` while no run goes (``_in_a_run``).
    _failures: Optional[list[_FailedInARun]] = field(default=None, init=False, repr=False)
    # While a run goes through this context, the change it makes, whose keys are worked
    # out again as each part of it is whole (``_ends_on_a_failure``, ``_take_input``)
    # and as the run ends (``_KeptKeys.ended``); ``None`` while no run goes.
    _change: Optional[_Change] = field(default=None, init=False, repr=False)
    # While a run given an instant goes through this context, that instant, in whole
    # milliseconds on the net's clock; and whether the clock came to it while a firing
    # held the run, so that it launches nothing more (``_past_until``, ``_held_past``).
    _until: Optional[int] = field(default=None, init=False, repr=False)
    _over: bool = field(default=False, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.threads is not None:
            ThreadLimits.checked_limit(self.threads)


# The widgets a control may be, and what its press does (for a viewer's lighting rule).
CONTROL_KINDS = ("button", "toggle", "slider", "select", "text")
CONTROL_ACTIONS = ("inject", "fire", "switch", "launch", "cancel")


def _takes_net(function: Callable) -> bool:
    """Whether ``function`` takes a second positional argument, the net as it stands."""
    try:
        parameters = inspect.signature(function).parameters.values()
    except (TypeError, ValueError):
        return False
    positional = [
        p for p in parameters
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    return len(positional) >= 2


@dataclass
class ControlSpec:
    """A declarative binding of a UI control to a place/transition. Apps author a control-map
    ``{name: ControlSpec}`` — kept *off* the net — and the UI renders it, feeding each widget's
    value to ``to_command`` and enqueuing whatever command comes back (``None`` = nothing to do).
    A net may declare its map with ``@petri_net(controls=...)``; the protocol runner then
    serves it as ``topology.controls`` and runs it on ``press`` (PROTOCOL.md §5.1, §6).

    - ``node``       — the place/transition the control targets (for labelling / future co-location).
    - ``kind``       — which widget: ``"button" | "toggle" | "slider" | "select" | "text"``. It
                       fixes the value a press carries: a button's none, so its function is
                       handed ``None``; a toggle's a boolean, a slider's a number, a select's
                       one of its options, a text's a string.
    - ``label``      — display label.
    - ``to_command`` — the control's function, ``value -> Command | None``: one command, or
                       ``None`` for nothing to do. One that takes a second argument is handed
                       the net as it stands too, ``(value, net) -> Command | None``, to read
                       what it likes (a place's ``tokens`` and ``token_ids``, say). It
                       changes nothing: a press asks it as a guard is asked (``Questions``),
                       so a change it asks of any net is refused with ``ReadOnlyError``.
                       ``ControlSpec.command`` calls it either way.
    - ``config``     — widget specifics (slider ``start``/``stop``/``step``, select ``options``,
                       text ``placeholder``, default ``value``).
    - ``action``     — what kind of thing a press does, for a viewer's lighting rule only:
                       ``"fire"`` (lit while ``node`` is enabled), ``"switch"`` (a toggle
                       showing ``node``'s switch), ``"launch"`` (lit while ``node`` has a
                       firing reserved and is switched on), ``"cancel"`` (lit while ``node``
                       has a firing reserved), ``"inject"``, or ``None`` (always lit). The
                       constructors ``inject``, ``fire``, ``switch``, ``launch`` and ``cancel``
                       set it.

    The declaration is checked as it is made (``ControlSpec.validate``),
    with ``ValueError``.
    """

    node: str
    kind: str
    label: str
    to_command: Callable[..., Optional[Command]]
    config: dict = field(default_factory=dict)
    action: Optional[str] = None

    def __post_init__(self) -> None:
        ControlSpec.validate(self)

    @staticmethod
    def validate(spec: "ControlSpec") -> None:
        """Refuse with ``ValueError`` a declaration no widget can show:
        a ``kind`` or an ``action`` outside the vocabulary
        (``CONTROL_KINDS``, ``CONTROL_ACTIONS``), a ``node`` or a ``label`` that is no
        string, a ``to_command`` that cannot be called, a ``config`` that is no dict,
        and, in it, by kind: a toggle's ``value`` that is no boolean; a slider's
        ``start``, ``stop``, ``step`` or ``value`` that is no finite number, ``start``
        above ``stop``, a ``step`` that is not above zero, or a ``value`` outside
        ``start`` and ``stop`` where they are given; a select with no ``options``, an
        option that is no string, or a ``value`` that is none of them; a text's
        ``placeholder`` or ``value`` that is no string. What the config leaves out
        takes the widget's default, and its other keys are the runtime's own (a
        notebook's button ``kind``), unchecked. Whether ``node`` names a node of the
        net is checked when the protocol runner loads the net, as whether the config is
        plain JSON is. Every fault is told at once, joined by ``; also, `` (``_faults``)."""
        found = ControlSpec._faults(spec)
        if not found:
            return
        told, named = [], False  # the control is named once, by the first fault that needs its name
        for own, problem in found:
            told.append(problem if own or named else f"control {spec.label!r}: {problem}")
            named = named or not own
        raise ValueError("; also, ".join(told))

    @staticmethod
    def _faults(spec: "ControlSpec") -> list[tuple[bool, str]]:
        """Every fault of ``spec`` (``validate``), in the order its fields are declared and, in
        ``config``, a slider's ``start``, ``stop``, ``step`` and ``value``: each in words, and
        whether they stand alone, the label's, rather than follow the control's name. One that follows from another
        is left out: what a config of an unknown kind holds, how a slider's numbers stand to
        one that is none, and whether a value is within a range or among options that are wrong."""
        found: list[tuple[bool, str]] = []

        def fault(problem: str, own: bool = False) -> None:
            found.append((own, problem))

        if not isinstance(spec.node, str):
            fault(f"node is the name of a place or a transition, or \"\" for none, not {spec.node!r}")
        if spec.kind not in CONTROL_KINDS:
            fault(f"kind is one of {', '.join(CONTROL_KINDS)}, not {spec.kind!r}")
        unfit = (
            Characters.unfit_text(spec.label, "a control's label") if isinstance(spec.label, str)
            else f"a control's label is a string, not {spec.label!r}"
        )
        if unfit is not None:
            fault(unfit, own=True)
        if not callable(spec.to_command):
            fault(f"to_command is a function, not {spec.to_command!r}")
        if not isinstance(spec.config, dict):
            fault(f"config is a dict, not {spec.config!r}")
        else:
            for problem in ControlSpec._config_faults(spec.kind, spec.config):
                fault(problem)
        if spec.action is not None and spec.action not in CONTROL_ACTIONS:
            fault(f"action is one of {', '.join(CONTROL_ACTIONS)} or None, not {spec.action!r}")
        return found

    @staticmethod
    def _config_faults(kind: str, config: dict) -> list[str]:
        """What ``_faults`` finds in the ``config`` of a control of ``kind``."""
        found: list[str] = []
        for text in (text for held in config.values() for text in (held if isinstance(held, (list, tuple)) else [held])):
            half = Characters.shown_half(text)
            if half is not None:
                found.append(f"its config holds {half}")
        if kind == "toggle" and "value" in config and not isinstance(config["value"], bool):
            found.append(f"a toggle's value is True or False, not {config['value']!r}")
        elif kind == "slider":
            sound: dict[str, Any] = {}
            for key in ("start", "stop", "step", "value"):
                number = config.get(key)
                if key not in config:
                    continue
                if isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number):
                    found.append(f"a slider's {key} is a finite number, not {number!r}")
                else:
                    sound[key] = number
            start, stop, step, value = (sound.get(key) for key in ("start", "stop", "step", "value"))
            crossed = start is not None and stop is not None and start > stop
            if crossed:
                found.append(f"a slider's start {start!r} is above its stop {stop!r}")
            if step is not None and step <= 0:
                found.append(f"a slider's step is above zero, not {step!r}")
            if value is not None and not crossed and (
                (start is not None and value < start) or (stop is not None and value > stop)
            ):
                found.append(f"a slider's value {value!r} is outside its range {start}..{stop}")
        elif kind == "select":
            options = config.get("options")
            if not isinstance(options, (list, tuple)) or not options:
                found.append(f"a select has at least one option in config['options'], not {options!r}")
            elif not all(isinstance(option, str) for option in options):
                found.append(f"a select's options are strings, not {list(options)!r}")
            elif "value" in config and config["value"] not in options:
                found.append(f"a select's value {config['value']!r} is not one of its options {list(options)!r}")
        elif kind == "text":
            for key in ("placeholder", "value"):
                if key in config and not isinstance(config[key], str):
                    found.append(f"a text's {key} is a string, not {config[key]!r}")
        return found

    @staticmethod
    def inject(place: str, make: Callable[..., Any], label: str, kind: str = "button",
               config: Optional[dict] = None) -> "ControlSpec":
        """A control that adds a token to ``place``: ``make(value)`` is the token, or
        ``make(value, net)`` when it takes the net too (to number what it makes from the
        marking, say). A press gives ``Extend(place, [token])``."""
        reads_net = _takes_net(make)

        def to_command(value: Any, net: Optional[Net] = None) -> Command:
            return Extend(place, [make(value, net) if reads_net else make(value)])

        return ControlSpec(place, kind, label, to_command, dict(config or {}), action="inject")

    @staticmethod
    def fire(transition: str, label: str) -> "ControlSpec":
        """A button that fires ``transition`` once, if it is enabled (``Fire``)."""
        return ControlSpec(transition, "button", label, lambda _clicked: Fire(transition), action="fire")

    @staticmethod
    def switch(transition: str, label: str, value: bool = True) -> "ControlSpec":
        """A toggle that switches ``transition`` on (``SwitchOn``) or off (``SwitchOff``); ``value``
        is the toggle's initial state."""
        return ControlSpec(
            transition, "toggle", label,
            lambda on: SwitchOn(transition) if on else SwitchOff(transition),
            {"value": value}, action="switch",
        )

    @staticmethod
    def launch(transition: str, label: str, kind: str = "button", config: Optional[dict] = None) -> "ControlSpec":
        """A control of any ``kind`` whose press launches the oldest firing reserved of
        ``transition``, a transition that waits for its launch (``Launch``), handing it the
        value its kind carries: a button none, a toggle its boolean, a slider its number,
        a select or a text its text."""
        button = kind == "button"

        def to_command(value: Any) -> Command:
            return Launch(transition, None if button else value)

        return ControlSpec(transition, kind, label, to_command, dict(config or {}), action="launch")

    @staticmethod
    def cancel(transition: str, label: str, kind: str = "button", config: Optional[dict] = None) -> "ControlSpec":
        """A control of any ``kind`` whose press cancels the oldest firing reserved of
        ``transition``, a transition that waits for its launch (``Cancel``), whatever value
        its kind carries."""

        def to_command(_value: Any) -> Command:
            return Cancel(transition)

        return ControlSpec(transition, kind, label, to_command, dict(config or {}), action="cancel")

    @staticmethod
    def _unfit(spec: "ControlSpec", value: Any) -> Optional[str]:
        """Why a press of ``spec`` cannot carry ``value``, ``None`` for none, or ``None``
        where it can, by the control's kind: a ``button`` carries none; a ``toggle`` a
        boolean; a ``slider`` a finite number, within ``config`` ``start`` and ``stop`` where
        they are given; a ``select`` one of its ``options``; a ``text`` a string of whole
        characters. ``True`` is no number and ``"3"`` no number either."""
        kind, config = spec.kind, spec.config or {}
        if kind == "button":
            return None if value is None else "a button takes no value"
        if value is None:
            return f"a {kind} control needs a value"
        if kind == "toggle":
            return None if isinstance(value, bool) else f"a toggle's value is true or false, not {JsonWords.of(value)}"
        if kind == "slider":
            number = isinstance(value, (int, float)) and not isinstance(value, bool)
            if not number or isinstance(value, float) and not math.isfinite(value):
                return f"a slider's value is a number, not {JsonWords.of(value)}"
            start, stop = config.get("start"), config.get("stop")
            if (start is not None and value < start) or (stop is not None and value > stop):
                return f"{value!r} is outside the slider's range {start}..{stop}"
            return None
        if kind == "select":
            options = list(config.get("options") or ())
            if isinstance(value, str) and value in options:
                return None
            return f"{JsonWords.of(value)} is not one of the options {JsonWords.of(options)}"
        if not isinstance(value, str):
            return f"a text's value is a string, not {JsonWords.of(value)}"
        return Characters.unfit_text(value, "a text's value")

    @staticmethod
    def command(spec: "ControlSpec", value: Any, net: Optional[Net] = None) -> Optional[Command]:
        """``spec.to_command`` applied to ``value``, handed ``net`` too when it takes one."""
        if _takes_net(spec.to_command):
            return spec.to_command(value, net)
        return spec.to_command(value)


@dataclass(frozen=True)
class PlaceStyle:
    """How a viewer draws a place, declared beside the net with
    ``@petri_net(place_styles={place: PlaceStyle(...)})`` and served in the topology
    (PROTOCOL.md §5.1). ``fill="token"``, the one fill so far: while the place holds exactly
    one token and that token has a colour, the viewer fills the place with it."""

    fill: str


def apply_control(ctx: RunContext, spec: ControlSpec, value: Any) -> Optional[Command]:
    """Turn a control's value into a command via ``ControlSpec.command`` (``spec.to_command``,
    handed the net when it takes it) and enqueue it on ``ctx.inbox`` (if any). Returns the
    command, or ``None`` if the control produced nothing. The control never touches the net
    — only the inbox: its function is asked as a guard is (``Questions``), so a change it
    asks of any net is refused with ``ReadOnlyError``.

    A control is the net's own, so the command it gives is applied as from inside the net
    (``by_control``): an ``Extend`` it gives lands at any place of an
    encapsulated net, as a ``press`` of the protocol runner does. The program and a viewer
    press it; a transition function that holds the net, or a net it is inside, is refused
    with ``HeldByFiringError``, which fails its firing. While a firing holds the net the
    program is refused it too, with ``HeldByFiringError``, until the firing lands, and the
    firing is not failed for it: it is refused the net's knobs and a load into it likewise
    (``EncapsulatedNets.ensure_press``).
    So it is while a firing holds a net it is inside, at any depth
    (``EncapsulatedNets.ensure_not_held_still``). A ``value`` the control cannot have, ``None``
    for none, is refused with ``ControlValueError``, as the protocol runner's ``press`` refuses
    it. A refused press asks the control nothing and queues nothing."""
    act = f"pressing control {spec.label!r}"
    why = ControlSpec._unfit(spec, value)
    unfit = [] if why is None else [ControlValueError(act, spec.label, spec.kind, value, why)]
    if OutsideWrites.judges(ctx.net):
        found = [*unfit, *OutsideWrites.held(ctx.net, act, by_control=act)]
        if found:
            raise OutsideWrites.refusal(ctx.net, found)
    else:
        _ensure_pressable(ctx.net, act)
        EncapsulatedNets.ensure_not_held_still(ctx.net, act)
    command = _asked(spec, value, ctx.net)
    if command is not None:
        command = by_control(command)
        if ctx.inbox is not None:
            ctx.inbox.put_nowait(command)
    return command


def _asked(spec: ControlSpec, value: Any, net: Net) -> Optional[Command]:
    """``ControlSpec.command`` as a press asks it, ``apply_control``'s and the protocol
    runner's: as a question (``Questions``), so that a change the function asks of any
    net is refused with ``ReadOnlyError``, raised when it returns even if it caught it."""
    return Questions.ask("control", spec.label, ControlSpec.command, spec, value, net)


# The mark a control's command carries: applied as from inside the net (``by_control``).
_BY_CONTROL = "_petritype_by_control"


def by_control(command: Command) -> Command:
    """A copy of ``command`` marked as given by one of the net's own controls.
    ``_apply_command`` applies it as from inside the net, so the rule on encapsulated
    nets (``EncapsulatedNets``) does not refuse it, unless a transition function that holds
    the net applies it, or anyone applies it while a firing holds the net. ``apply_control``
    and the protocol runner's ``press`` mark what a control gives; a command the program
    makes itself is outside.
    Anything that is not a command is returned as it is, for ``_apply_command`` to refuse."""
    if not dataclasses.is_dataclass(command) or isinstance(command, type):
        return command
    copy = dataclasses.replace(command)
    object.__setattr__(copy, _BY_CONTROL, True)
    return copy


# Why a transition function that holds a net may not press one of its controls.
_CONTROL_WHY = (
    "its controls are pressed by the program and the viewer. Give the command to the program, or put a token "
    "at a port the arc reaches for a transition of the net's own to act on."
)


def _ensure_pressable(net: Net, act: str) -> None:
    """Refuse with ``HeldByFiringError`` a control of ``net`` pressed or applied by a
    running transition function that holds it, or a net it is inside, and by anyone while
    a firing holds it (``EncapsulatedNets.ensure_press``)."""
    EncapsulatedNets.ensure_press(net, act, _CONTROL_WHY)


# --- helpers -----------------------------------------------------------------------------


def _transition_named(net: Net, name: str) -> Optional[Transition]:
    for transition in net.transitions:
        if transition.name == name:
            return transition
    return None


class _Refused(Exception):
    """A command is refused, nothing of it applied (``_apply``): ``refusal``, the error that
    tells every reason; ``dropped``, what the log says where it is dropped; and whether it is
    ``always`` raised, strict or not. Caught by ``_apply_command``."""

    def __init__(self, refusal: Exception, dropped: str, always: bool = False) -> None:
        super().__init__(dropped)
        self.refusal = refusal
        self.dropped = dropped
        self.always = always


def _reject(ctx: RunContext, reason: Union[str, BaseException], write: bool = False) -> NoReturn:
    """A malformed command is refused: ``reason`` is why, in words or as the error that says
    it (``_rejected``). A ``write`` of tokens a transition function gave is kept for its
    firing to fail with, raised or dropped (``EncapsulatedNets.keep_refused_write``)."""
    refusal = _rejected(reason)
    if write:
        EncapsulatedNets.keep_refused_write(ctx.net, refusal)
    raise _Refused(refusal, f"dropping invalid command: {reason}")


def _rejected(reason: Union[str, BaseException]) -> ValueError:
    """The error a rejected command raises, saying ``reason``, whose words of the nets it
    names a caller names as it names nets (``_Refusals.naming``). An error given is its
    cause, so a rejection traces back to where it began."""
    refused = ValueError(f"invalid command: {reason}")
    if isinstance(reason, BaseException):
        refused.__cause__ = reason
        if _Refusals.names_nets(reason) or _Refusals.quoted(reason):
            def words(name: Callable[[Net], str]) -> str:
                said = _Refusals.words(reason, lambda net, _around: (name(net), name(net)))
                return f"invalid command: {reason if said is None else said}"

            _Refusals.naming(refused, words)
    return refused


def _fire_now(ctx: RunContext, cmd: Fire) -> None:
    """Apply a ``Fire``: launch ``cmd.transition`` now, chosen by no selector, with no
    descent into inner nets, counted against the fuse unless its firing is reserved
    (``Transition.waits_for_launch``), by the rules a named ``fire``
    launches by (``NetOperations.fire``): it returns at launch, and
    the firing lands with the round's firings, or at the next call that lands on a net
    of its tree.

    A transition it cannot launch now is refused with the reason, and nothing changes:
    ``UnknownTransitionError``, ``FunctionStillRunningError``, ``NetHeldError``,
    ``NotEnabledError``, ``NotDueError``, ``OutrankedError``, ``TokensBeingReadError``,
    ``CarrierBusyError`` or ``WaitingForThreadError`` (``_refuse``). While a firing
    holds the net, the program is refused with ``HeldByFiringError`` the same way, and so is anyone while a firing holds a net it is
    inside, at any depth (``_ensure_controls``). A guard, a filter or a
    priority that raises, and no thread to be had (``ThreadUnavailableError``), raise
    as they are. An observer that raises when told of the launch does not stop it;
    its error is raised once the launch is whole."""
    net = ctx.net
    act = f"firing {cmd.transition!r} by name"
    if net.transition_named(cmd.transition) is None:
        _refuse(UnknownTransitionError(cmd.transition, act))
    _ensure_controls(ctx, cmd, act)

    thread_limit = ctx.thread_limit if ctx.thread_limit is not None else Launching.thread_limit(net, ctx.threads)
    try:
        flight = Launching.named(net, cmd.transition, thread_limit, act, before_launch=_fuse(ctx))
    except _REFUSALS as refusal:
        _refuse(refusal)
    _chosen(ctx, flight)
    if flight.observer_error is not None:
        raise flight.observer_error


def _chosen(ctx: RunContext, flight: _Flight) -> None:
    """Tally a firing chosen through ``ctx`` outside a run: reserved, and launched
    unless it waits for its launch. A run counts what happens in its tree as it is
    counted (``_counted``)."""
    if _in_a_run(ctx):
        return
    ctx._n_reserved += 1
    if not flight.reserved:
        ctx.n_launched += 1


def _launch_now(ctx: RunContext, cmd: Launch) -> None:
    """Apply a ``Launch``: launch a firing reserved, of ``cmd.transition`` or by its id,
    handing it ``cmd.value``, counted against the fuse, by the rules
    ``NetOperations.launch`` launches by: it returns at launch, and the firing lands as
    one ``Fire`` launched does. A ``Launch`` that names
    both or neither, or a value that is none of ``None``, a boolean, a finite number
    and a text, is rejected (``_reject``); one the net cannot take now is refused with
    the reason, ``UnknownTransitionError``, ``FunctionStillRunningError``,
    ``NetHeldError``, ``NotReservedError`` or ``WaitingForThreadError``, as ``Fire`` is
    (``_refuse``), and with ``HeldByFiringError`` while a firing holds the net or
    holds it still, at any depth, as ``Fire`` is."""
    net = ctx.net
    if (cmd.transition is None) == (cmd.firing is None):
        _reject(ctx, "a Launch names a transition or a firing: one of the two, not both and not neither")
    try:
        value = Launching.checked_value(cmd.value)
        Launching.ensure_handed(net, cmd.transition, cmd.firing, value)
    except ValueError as error:
        _reject(ctx, error)
    act = Launching.act(cmd.transition, cmd.firing)
    if cmd.transition is not None and net.transition_named(cmd.transition) is None:
        _refuse(UnknownTransitionError(cmd.transition, act))
    _ensure_controls(ctx, cmd, act)

    def fuse(launched: Net, transition: Transition) -> None:
        if _fuse_spent(ctx):
            _blow_fuse(ctx, launched, transition.name)

    thread_limit = ctx.thread_limit if ctx.thread_limit is not None else Launching.thread_limit(net, ctx.threads)
    try:
        flight = Launching.reservation(net, cmd.transition, cmd.firing, thread_limit, act, value, before_launch=fuse)
    except _LAUNCH_REFUSALS as refusal:
        _refuse(refusal)
    if not _in_a_run(ctx):
        ctx.n_launched += 1  # a run counts it as it is counted (``_counted``)
    if flight.observer_error is not None:
        raise flight.observer_error


def _cancel_now(ctx: RunContext, cmd: Cancel) -> None:
    """Apply a ``Cancel``: fail as cancelled a firing reserved, of ``cmd.transition`` or
    by its id, by the rules ``NetOperations.cancel`` cancels by, counted as failed.
    A ``Cancel`` that names both or neither is rejected
    (``_reject``); one the net cannot take now is refused with the reason,
    ``UnknownTransitionError``, ``HeldByFiringError``, while a firing holds the net or a
    firing holds it still at any depth, or ``NotReservedError``, as a ``Launch`` is
    (``_refuse``)."""
    net = ctx.net
    if (cmd.transition is None) == (cmd.firing is None):
        _reject(ctx, "a Cancel names a transition or a firing: one of the two, not both and not neither")
    act = Launching.cancel_act(cmd.transition, cmd.firing)
    if cmd.transition is not None and net.transition_named(cmd.transition) is None:
        _refuse(UnknownTransitionError(cmd.transition, act))
    _ensure_controls(ctx, cmd, act)
    try:
        Launching.cancellation(net, cmd.transition, cmd.firing, act)
    except NotReservedError as refusal:
        _refuse(refusal)
    if not _in_a_run(ctx):
        ctx._n_failed += 1  # a run counts it as it is counted (``_counted``)


# What a firing by name is refused with, each a reason it cannot launch now
# (``Launching.named``).
_REFUSALS = (
    UnknownTransitionError, FunctionStillRunningError, NetHeldError, NotEnabledError, NotDueError, OutrankedError,
    TokensBeingReadError, CarrierBusyError, WaitingForThreadError,
)

# What a launch of a firing reserved is refused with (``Launching.reservation``).
_LAUNCH_REFUSALS = (
    UnknownTransitionError, FunctionStillRunningError, NetHeldError, NotReservedError, NotEnabledError,
    WaitingForThreadError,
)


def _refuse(refusal: Exception, always: bool = False) -> NoReturn:
    """A command the net cannot take now, a knob or a firing by name, is refused with
    ``refusal``, raised strict or not where ``always`` (``_refuse_write``)."""
    raise _Refused(refusal, f"dropping refused command: {refusal}", always)


def _refuse_write(
    ctx: RunContext, found: Sequence[PetritypeError], firing: Optional[FiringTokenIds] = None,
) -> NoReturn:
    """A write refused for ``found``, its reasons in their order (``OutsideWrites``): one
    error that tells them all, raised or dropped as ``_apply_command`` says, and raised in
    every context where an encapsulated net is among what refuses it, first or not: the place
    is not a port, which is a matter of the net's definition and not of the moment, so
    dropping the command would leave a program waiting for a token that never arrives. So is
    a transition function's, that of ``firing``, at a place its arc's reach does not name, and
    its removal of a token it removed already. Raised or dropped, a transition function's
    fails its firing's try (``OutsideWrites.refusal``)."""
    refusal = OutsideWrites.refusal(ctx.net, found, firing)
    _refuse(refusal, always=any(
        isinstance(each, (EncapsulatedNetError, UndeclaredReachError, RemovedAlreadyError)) for each in found
    ))


def _writer(
    ctx: RunContext, cmd: Union[Extend, SetTokens, Remove, Replace, AddAmount, RemoveAmount, SetAmount], name: str,
) -> Optional[FiringTokenIds]:
    """The firing whose transition function gives ``cmd``, ``name`` in words, to a net it
    took, or ``None`` for one from outside a firing (``OutsideWrites.writer``). Whoever may
    change nothing there is refused first, whatever else is wrong with the command, and so is
    a transition function that applies a control's command to a net it holds
    (``_ensure_pressable``)."""
    if _from_inside(cmd) and not OutsideWrites.judges(ctx.net):
        _ensure_pressable(ctx.net, f"{name} by a control")
    return OutsideWrites.writer(ctx.net, cmd.place, name)


def _ensure_controls(ctx: RunContext, cmd: Command, act: str) -> None:
    """Refuse ``cmd`` (``_refuse``) where it may not work a knob, fire by name, launch or
    cancel. One from inside (``by_control``) is refused to a transition function that holds
    the net, or a net it is inside, to anyone while a firing holds the net
    (``_ensure_pressable``), and while a firing holds it still: it took or reads the token
    that carries the net, or a net it is inside, at any depth, or it is a firing of the net
    around a subnet the net is or is inside, on one of its ports
    (``EncapsulatedNets.ensure_not_held_still``), as ``NetOperations`` refuses a fire, a
    launch and a cancel there. Any other, while a firing holds the net
    (``EncapsulatedNets.ensure_controls``)."""
    try:
        if _from_inside(cmd):
            _ensure_pressable(ctx.net, f"{act} by a control")
            EncapsulatedNets.ensure_not_held_still(ctx.net, act)
        else:
            EncapsulatedNets.ensure_controls(ctx.net, act)
    except HeldByFiringError as refusal:
        _refuse(refusal)


def _knob_refused(ctx: RunContext, cmd: Union[SetParam, SwitchOn, SwitchOff], act: str) -> NoReturn:
    """``cmd``, given by a question, or by a transition function to a net it holds or of its
    tree (``OutsideWrites.judges``), neither of which sets a parameter or moves a switch
    there: refused with that alone, whatever else is wrong with it (``_ensure_controls``)."""
    _ensure_controls(ctx, cmd, act)
    raise AssertionError("a knob worked by neither a question nor a transition function is judged from outside a firing")


def _apply_command(ctx: RunContext, cmd: Command) -> bool:
    """Apply one input command to the live net (``_apply``), as one change: an
    observer that raises as it is told is raised once the command is applied whole
    (``NetEvents.one_change``). Returns True if applied.

    One refused is told to the net's observers, ``CommandRefused``, and then raised under
    ``strict``, and always where the place is refused by the net's definition
    (``_refuse_write``), or else dropped with a warning in the log, so that its reason is not
    lost and a run goes on. One that a function of the net's own gives, a guard's or a
    transition function's in its tree (``OutsideWrites.judges``), is told to no observer: it
    is refused to that function, whose question or firing fails with it."""
    with NetEvents.one_change():
        try:
            _apply(ctx, cmd)
            return True
        except _Refused as error:
            refused = error
        if OutsideWrites.judges(ctx.net) and NetEvents.observed(ctx.net):
            NetEvents.tell(ctx.net, CommandRefused(cmd, refused.refusal))
        if ctx.strict or refused.always:
            raise refused.refusal
        _log.warning("%s", refused.dropped)
        return False


def _apply(ctx: RunContext, cmd: Command) -> None:
    """Apply one input command to the live net, or refuse it (``_Refused``).

    Token ids and events, told where the net is observed (``NetEvents``): ``Extend``
    gives each new token a fresh id (``Added``); ``SetTokens`` retires every old id
    (``Removed``), oldest first, and gives every new token a fresh one (``Added``), one
    token at a time, so the net is as each event left it; ``Remove`` retires one id
    (``Removed``) and ``Replace`` keeps it (``Mutated``); ``AddAmount`` tells
    ``AmountAdded``, ``RemoveAmount`` ``AmountRemoved`` and ``SetAmount`` both (``_amount_now``); ``SetParam`` tells
    ``ParamChanged``; ``SwitchOn``/``SwitchOff`` tell ``Switched`` only when the switch
    changed; ``Fire`` tells the firing's events when it fires (``_fire_now``) and
    nothing when it does not, which is not a rejection (nothing logged).

    A command that writes is refused by one ordered check (``OutsideWrites``), whether from
    outside a firing, by the program or by a control of the net's own (``by_control``), or by
    a transition function into a net it took, which tells every reason that holds: a token not of its place's
    type (``TypeMismatchError``), a key that cannot be read (``KeyFailedError``), a net in
    another place (``NetInTwoPlacesError``) or whose reach declares no most
    (``ReachWithoutMostError``), a parameter's value of another kind
    (``ParamTypeMismatchError``); a place that is no port, or a net around that is
    encapsulated (``EncapsulatedNetError``), from which a control is exempt, being inside
    the net; a token the place does not hold (``NoSuchTokenError``), its capacity
    (``PlaceFullError``) and its minimum (``BelowMinimumError``); and what a firing holds
    (``HeldByFiringError``, ``SubnetHeldError``, ``BeingReadError``, ``InFlightError``). It is
    raised under ``strict``, else dropped and logged, but always raised where an
    encapsulated net refuses it (``_refuse_write``). A call that takes tokens out of a
    place may give their nets back to it: a ``SetTokens`` a net any token of its place
    carries, a ``Replace`` one the token it replaces carries. A malformed command, one that
    names what the net does not have included, is rejected before (``_reject``).

    A transition function's write into a net it took lands with its firing
    (``CarriedWrites``), and one that is refused fails the firing's try, raised or dropped,
    for the reasons above and for what its arc's reach does not allow
    (``UndeclaredReachError``, always raised, ``BeyondReachError``,
    ``RemovalBeyondReachError``). A command that writes, sets or switches given by whoever may
    change nothing there, a guard or a transition function to another net of its tree, say, is
    refused with that alone (``_writer``, ``_knob_refused``). ``Fire``, ``Launch`` and
    ``Cancel`` are refused with ``HeldByFiringError`` while a firing holds the net or a net it
    is inside, and so is a control's command applied by a transition function."""
    net = ctx.net

    if isinstance(cmd, Fire):
        return _fire_now(ctx, cmd)

    if isinstance(cmd, Launch):
        return _launch_now(ctx, cmd)

    if isinstance(cmd, Cancel):
        return _cancel_now(ctx, cmd)

    if isinstance(cmd, Remove):
        return _remove_now(ctx, cmd)

    if isinstance(cmd, Replace):
        return _replace_now(ctx, cmd)

    if isinstance(cmd, (AddAmount, RemoveAmount, SetAmount)):
        return _amount_now(ctx, cmd)

    if isinstance(cmd, (Extend, SetTokens)):
        name = "an Extend" if isinstance(cmd, Extend) else "a SetTokens"
        try:
            firing = _writer(ctx, cmd, name)
        except HeldByFiringError as refusal:
            _refuse(refusal)
        place = _token_place(ctx, cmd.place, name)
        if not isinstance(cmd.tokens, list):
            _reject(
                ctx, f"{type(cmd).__name__}.tokens must be a list, got {type(cmd.tokens).__name__}", write=True,
            )
        ids = place.token_ids if isinstance(cmd, SetTokens) else ()
        act = f"{name} at {_place_words(cmd.place)}"
        found, keys = OutsideWrites.reasons(OutsideWrite(
            net, place, cmd.place, name, act, cmd.tokens, token_ids=ids, inside=_from_inside(cmd), removing=len(ids),
            firing=firing,
        ))
        if found:
            _refuse_write(ctx, found, firing)
        if firing is None:
            _land_tokens(net, cmd, place, keys)
        else:  # a transition function's write into a net it took with its token lands with its firing
            CarriedWrites.remove(firing, net, cmd.place, list(ids), act)
            CarriedWrites.put(firing, net, cmd.place, cmd.tokens, keys, act)
        return

    if isinstance(cmd, SetParam):
        act = f"setting parameter {cmd.param!r}"
        if not OutsideWrites.judges(net):
            _knob_refused(ctx, cmd, act)
        if not isinstance(cmd.param, str) or cmd.param not in net.params:
            _reject(ctx, f"the net declares no parameter {cmd.param!r}")
        value, found = NetParams.judged(net, cmd.param, cmd.value, act, _by_a_control(cmd, act))
        if found:
            _refuse_write(ctx, found)
        NetParams._set(net, cmd.param, value)
        return

    if isinstance(cmd, (SwitchOn, SwitchOff)):
        on = isinstance(cmd, SwitchOn)
        act = f"switching {cmd.transition!r} {'on' if on else 'off'}"
        if not OutsideWrites.judges(net):
            _knob_refused(ctx, cmd, act)
        if _transition_named(net, cmd.transition) is None:
            _reject(ctx, f"unknown transition {cmd.transition!r}")
        found = list(OutsideWrites.held(net, act, knob=True, by_control=_by_a_control(cmd, act)))
        if found:
            _refuse_write(ctx, found)
        NetOperations._switch(net, cmd.transition, on)
        return

    _reject(ctx, f"unrecognised command {cmd!r}")


def _from_inside(cmd: Command) -> bool:
    """Whether a control of the net's own gave ``cmd`` (``by_control``)."""
    return getattr(cmd, _BY_CONTROL, False)


def _by_a_control(cmd: Command, act: str) -> Optional[str]:
    """``act`` as a control's, for ``cmd`` one gave, or ``None``."""
    return f"{act} by a control" if _from_inside(cmd) else None


def _land_tokens(net: Net, cmd: Union[Extend, SetTokens], place: Place, keys: Sequence[_Kept]) -> None:
    """Carry out ``cmd``, checked, its tokens' ``keys`` worked out: told by this net,
    under the place as it names it (a port by its pair); a port's new ids are its
    subnet's."""
    if isinstance(cmd, SetTokens):
        if NetEvents.observed(net):
            TokenIds._remove_oldest_told(net, cmd.place, place, len(place.tokens))
        else:
            if place.tokens:
                NetEvents.changed(net)
            Containment._left(place, _Writers.clear(place))
    TokenIds._put_told(net, cmd.place, place, list(cmd.tokens), list(keys))


def _token_place(ctx: RunContext, key: PlaceKey, act: str) -> Place:
    """The place of ``ctx.net`` that holds tokens under ``key``: the command is
    rejected (``_reject``) for a place the net does not have and a subnet place named
    alone, which holds no tokens of its own. At a quantitative place, which holds none at
    all, ``act``, the command in a few words, is refused, and raised in every context, as at a
    place that is no port (``_refuse_write``)."""
    place = ctx.net.place_named(key)
    if place is None:
        _reject(ctx, f"unknown place {key!r}", write=True)
    if isinstance(place, SubnetPlace):
        _reject(ctx, f"{key!r} is a subnet place, which holds no tokens of its own; name one of its ports", write=True)
    if not isinstance(place, Place):
        refusal = QuantitativePlaceError(key, f"{act} at {_place_words(key)}")
        EncapsulatedNets.keep_refused_write(ctx.net, refusal)
        _refuse(refusal, always=True)
    return place


def _amount_now(ctx: RunContext, cmd: Union[AddAmount, RemoveAmount, SetAmount]) -> None:
    """Apply an ``AddAmount``, a ``RemoveAmount`` or a ``SetAmount``, or refuse it as
    ``NestedNets.add_amount``, ``remove_amount`` and ``set_amount`` are, every reason told
    (``AmountWrites``). A place the net does not have and a subnet place named alone are
    rejected (``_reject``). A place of tokens is refused, raised in every context, as a command
    for tokens is at a quantitative place (``_token_place``). A transition function changes no
    amount in a net its firing took, which is told alone, failing its firing's try."""
    net, key, name = ctx.net, cmd.place, f"{'an' if isinstance(cmd, AddAmount) else 'a'} {type(cmd).__name__}"
    try:
        firing = _writer(ctx, cmd, name)
    except HeldByFiringError as refusal:
        _refuse(refusal)
    if firing is not None:
        _refuse(AmountWrites.by_a_function(net, key, name))
    place, act = net.place_named(key), f"{name} at {_place_words(key)}"
    if place is None:
        _reject(ctx, f"unknown place {key!r}")
    if isinstance(place, SubnetPlace):
        _reject(ctx, f"{key!r} is a subnet place, which holds no number of its own; name one of its ports")
    if not isinstance(place, QuantitativePlace):
        _refuse(_QuantitativePlaces.of_tokens(key, act), always=True)
    does: Literal["add", "remove", "set"] = (
        "add" if isinstance(cmd, AddAmount) else "remove" if isinstance(cmd, RemoveAmount) else "set"
    )
    found, amount, number = AmountWrites.judged(
        AmountWrite(net, place, key, name, act, does, cmd.amount, inside=_from_inside(cmd)),
    )
    if found:
        _refuse_write(ctx, found)
    _QuantitativePlaces.write_told(net, key, place, does, amount, number)


def _one_token(ctx: RunContext, cmd: Union[Remove, Replace]) -> Place:
    """The place a ``Remove`` or a ``Replace`` names: the command is rejected
    (``_reject``) for an unknown place, a subnet place named alone and a token id that is no
    whole number."""
    name = type(cmd).__name__
    place = _token_place(ctx, cmd.place, f"a {name}")
    if isinstance(cmd.token, bool) or not isinstance(cmd.token, int):
        _reject(ctx, f"a {name} names its token by its id, a whole number, not {cmd.token!r}", write=True)
    return place


def _remove_now(ctx: RunContext, cmd: Remove) -> None:
    """Apply a ``Remove``: the token ``cmd.token`` leaves its place, telling ``Removed``, or
    it is refused as ``NestedNets.remove`` is, every reason told (``OutsideWrites``). A
    transition function's removal from a net its firing took lands with its firing
    (``CarriedWrites``); the place's minimum is judged then, on the whole of the function's
    writes there."""
    net = ctx.net
    try:
        firing = _writer(ctx, cmd, "a Remove")
    except HeldByFiringError as refusal:
        _refuse(refusal)
    place = _one_token(ctx, cmd)
    act, there = f"a Remove at {_place_words(cmd.place)}", cmd.token in place._token_ids
    found, _keys = OutsideWrites.reasons(OutsideWrite(
        net, place, cmd.place, "a Remove", act, token_ids=[cmd.token] if there else (),
        missing=None if there else NoSuchTokenError(cmd.place, cmd.token, act), inside=_from_inside(cmd), removing=1,
        firing=firing,
    ))
    if found:
        _refuse_write(ctx, found, firing)
    if firing is None:
        TokenIds._remove_told(net, cmd.place, place, cmd.token)
    else:
        CarriedWrites.remove(firing, net, cmd.place, [cmd.token], act)


def _replace_now(ctx: RunContext, cmd: Replace) -> None:
    """Apply a ``Replace``: the token ``cmd.token`` becomes ``cmd.value``, keeping its id
    and its position, telling ``Mutated``, or it is refused as ``NestedNets.replace`` is,
    every reason told (``OutsideWrites``). A transition function replaces no token, which is
    told alone (``ValueError``, failing its firing's try)."""
    net = ctx.net
    try:
        firing = _writer(ctx, cmd, "a Replace")
    except HeldByFiringError as refusal:
        _refuse(refusal)
    if firing is not None:
        _refuse(OutsideWrites.no_replacement(net, cmd.place, "a Replace"))
    place = _one_token(ctx, cmd)
    act, there = f"a Replace at {_place_words(cmd.place)}", cmd.token in place._token_ids
    found, keys = OutsideWrites.reasons(OutsideWrite(
        net, place, cmd.place, "a Replace", act, [cmd.value], token_ids=[cmd.token] if there else (),
        missing=None if there else NoSuchTokenError(cmd.place, cmd.token, act), pass_on=_REPLACED_BY_PASS_ON,
        inside=_from_inside(cmd),
    ))
    if found:
        _refuse_write(ctx, found)
    TokenIds._replace_told(net, cmd.place, place, cmd.token, cmd.value, keys)


def _prepare(net: Net) -> tuple[dict, dict, dict]:
    """Build the adjacency maps, once as a run starts: ``(place_nodes, incoming,
    read)``. The marking is not swept: each token was checked where it entered.

    No net runs while a function abandoned in its tree has not returned, unless its
    transition is switched off when it fails, when the run waits for it
    (``Retries.ensure_run_may_launch``), nor while it is held still (``NetHeldError``)."""
    Retries.ensure_run_may_launch(net, "a run")
    Launching.held(net, "a run")
    return NetOperations.maps(net)


def _launched_in_the_run(ctx: RunContext) -> int:
    """How many launches the run going through ``ctx`` has counted since it started."""
    return ctx.n_launched - ctx._launched_before


def _fuse_spent(ctx: RunContext) -> bool:
    """Whether a run goes through ``ctx`` and has made every launch its fuse allows; a
    command applied outside a run meets no fuse."""
    return (
        _in_a_run(ctx) and ctx.error_after_n_firings is not None
        and _launched_in_the_run(ctx) >= ctx.error_after_n_firings
    )


def _blow_fuse(ctx: RunContext, net: Net, transition: str) -> NoReturn:
    """Raise ``TooManyFiringsError``: the fuse is spent, and ``transition`` of ``net``,
    the run's net or one inside it, is about to launch. Its net is named by where it
    is from the run's net, as what a net waits for names it (``Containment.where``)."""
    where = Containment.where(Waits.path(ctx.net, net)) if net is not ctx.net else ""
    launched = _launched_in_the_run(ctx)
    raise TooManyFiringsError(
        f"error_after_n_firings={ctx.error_after_n_firings} spent after {launched} firing{'' if launched == 1 else 's'}, "
        f"and transition {transition!r}{where} was about to launch"
    )


def _fuse(ctx: RunContext) -> Callable[[Net, Transition], None]:
    """The fuse a choice through ``ctx`` asks just before a firing it chose launches,
    in the run's net or one inside it, sequential and concurrent alike
    (``Launching.choice``, ``maximal_step``): spent, it blows there and only there, so
    never for a transition that waits for a free token or a thread, is outranked, is
    held, is not due, or whose firing would be reserved."""
    def before(net: Net, transition: Transition) -> None:
        if not transition.waits_for_launch and _fuse_spent(ctx):
            _blow_fuse(ctx, net, transition.name)

    return before


def _counted(ctx: RunContext, moment: str) -> None:
    """A firing's count moved in the net of the run going through ``ctx`` or in a net
    inside it, whoever made it (``Flights.watch``): the run counts it too (``_tally``),
    as a reservation, a launch, a landing or a failure."""
    if moment == "reserved":
        ctx._n_reserved += 1
    elif moment == "launched":
        ctx.n_launched += 1
    elif moment == "landed":
        ctx._n_landed += 1
    else:
        ctx._n_failed += 1


def _told(ctx: RunContext, flight: _Flight, cancelled: bool) -> None:
    """A firing failed in the net of the run going through ``ctx`` or in a net inside
    it, whoever launched it and whoever landed or cancelled it (``Flights.watch``):
    unless it was ``cancelled`` as asked for or declared, it is kept, so that the run
    ends at its first chance with the first such failure (``_ends_on_a_failure``)."""
    if not cancelled and ctx._failures is not None:
        where = "" if flight.net is ctx.net else Containment.where(Waits.path(ctx.net, flight.net))
        ctx._failures.append(_FailedInARun(flight.handle, f"{flight.transition.name!r}{where}"))


def _in_a_run(ctx: RunContext) -> bool:
    """Whether a run goes through ``ctx``, which counts what happens in its tree."""
    return ctx._failures is not None


def _watching(ctx: RunContext, until: Optional[int]) -> _RunWatch:
    """A run starts, going until ``until`` where given: from now until ``_unwatching`` it
    is told of its tree, every count that moves (``_counted``) and every firing that
    fails (``_told``)."""
    ctx._failures = []
    ctx._launched_before = ctx.n_launched
    ctx._until, ctx._over = until, False
    watch = _RunWatch(failed=functools.partial(_told, ctx), counted=functools.partial(_counted, ctx))
    Flights.watch(ctx.net, watch)
    return watch


def _unwatching(ctx: RunContext, net: Net, watch: _RunWatch) -> None:
    """A run on ``net`` has ended: it is told nothing more."""
    Flights.unwatch(net, watch)
    ctx._failures = ctx._until = None


def _ends_on_a_failure(ctx: RunContext) -> None:
    """End the run at its first chance after a firing other than a cancelled one failed
    in its tree while it went (``_told``): raise the first such failure told, its
    ``TransitionFailedError``; and else after a key failed, the run's change being
    whole for now, its keys worked out again (``_KeptKeys.settled``): raise the key's
    error. What is in flight lands as the run ends (``_end_run``)."""
    failures = ctx._failures
    if failures:
        raise _error_of(failures[0].firing)
    change = ctx._change
    if change is not None and (change.carriers or change.failures):
        _KeptKeys.settled(change)


def _land(ctx: RunContext, flight: _Flight) -> Firing:
    """Land ``flight`` (``Flights.land``), counted as it lands (``_counted``), a landing
    in a net inside gathered into the outer net's log (``NestedNets.drain``). An
    observer attached with ``stop_on_failure`` that fails as it is told raises once the
    landing is whole, and the run ends with that error."""
    try:
        return Flights.land(flight)
    finally:
        if flight.net is not ctx.net:
            NestedNets.drain(ctx.net)


def _started(net: Net) -> list[_Flight]:
    """The firings of ``net`` in flight whose transition functions have started, in
    launch order: a reservation is not among them."""
    return [flight for flight in net._live.values() if flight.started]


def _started_in_tree(net: Net) -> list[_Flight]:
    """The firings in flight whose transition functions have started (``_started``) in
    ``net`` and every net inside it, at any depth, whoever launched them, the nets of
    passive places included: net by net in walk order, a net before the nets inside it
    (``Flights.tree``), each net's in launch order."""
    return [flight for each in Flights.tree(net) for flight in _started(each)]


def _can_land(net: Net) -> list[_Flight]:
    """Of the firings of ``_started_in_tree``, those that land once their functions return:
    not one in a net a firing, or its abandoned function, holds with a token
    (``HeldTokens.lands_nothing``)."""
    return [
        flight for each in Flights.tree(net) if each._live and not HeldTokens.lands_nothing(each) for flight in _started(each)
    ]


def _keeping(net: Net) -> list[AbandonedFunction]:
    """The abandoned functions that keep a token whose net, ``net`` or one inside it, has a
    firing in flight, which lands once they have returned (``HeldTokens.keeping``)."""
    if not KeptAnswers.tree(Containment.outermost(net)).abandoned:
        return []
    found = {id(record): record for each in Flights.tree(net) if _started(each) for record in HeldTokens.keeping(each)}
    return list(found.values())


async def _land_returned(
    ctx: RunContext, raised: Optional[Callable[[str, Exception], None]] = None, *, first: bool = False, begins: bool = False,
) -> int:
    """Land every firing in flight in the net and every net inside it, at any depth,
    whoever launched it, whose transition function had returned as the landing began, one
    moment for every net of it (``ClockState.returns``), those out of time
    failed first (``Flights.notice``): net by net in walk order, a net before the nets
    inside it, each net's in the order launched (``_started_in_tree``). Each is tallied
    (``_land``). After each landing a failure told
    in the run's tree ends the run (``_ends_on_a_failure``), whoever launched and
    landed the firing, and what is left lands as the run ends. Nothing lands in a net a
    firing, or its abandoned function, holds with a token (``HeldTokens.lands_nothing``);
    where that is the run's own net and something is in flight there, the nets around it
    are landed in too, so that it is let go of. While the run goes,
    the tries due in the tree its net is in launch once all that has landed
    (``_launch_due``), first that of each inline firing whose try failed here and
    whose next is due at once, none past the run's instant. As the run ends, ``raised`` is given: a failure ends nothing
    then, no try launches, and what an observer raises as a landing is told is handed
    to it with the transition's name, and the landing goes on. ``first``, what a
    round does before it reads its thread limit: from the outermost net of the tree
    the run's net is in, every net around the run's net included, and no try launched
    yet, what is out of time between tries outside the run's own nets then failed
    (``_fail_around``); ``begins``, in the run's first round, where that landing gave another call a turn,
    the run is refused if a firing holds its net by then, as it is as it starts
    (``_prepare``). Returns how many ended or launched. Where there is nothing to land
    (``Flights.nothing_to_land``) the tree is not walked."""
    net = ctx.net
    if Flights.nothing_to_land(net):
        if net._check:
            KeptAnswers.agrees(net, "what lands in its tree", 0, await _land_walked(ctx, raised, first))
        return 0
    return await _land_walked(ctx, raised, first, begins)


async def _land_walked(
    ctx: RunContext, raised: Optional[Callable[[str, Exception], None]], first: bool, begins: bool = False,
) -> int:
    """``_land_returned``, walking the tree."""
    count = 0
    private = ctx.net.__pydantic_private__  # read once, since every landing of a run comes here
    assert private is not None
    began = private["_clock"].returns
    landed: list[_Flight] = []
    turns: list[_Flight] = []
    # What is in flight in a net a firing holds with a token lands once that firing has: the run lands it too.
    around = first or private["_inside"] is not None and KeptAnswers.tree(ctx.net).in_flight \
        and HeldTokens.lands_nothing(ctx.net)
    for each in Flights.to_land(Containment.outermost(ctx.net) if around else ctx.net):
        await Flights.notice(each, began, turns=turns)
        for flight in _started(each):
            if flight.done is None:
                continue
            if flight.nth_return > began and Flights._returned_since(flight, began):
                continue
            if each._inside is not None and HeldTokens.lands_nothing(each):
                break
            count += 1
            landed.append(flight)
            _land_one(ctx, flight, raised)
    if begins and turns:
        EncapsulatedNets.ensure_not_driven(ctx.net, "a run")
    if first and ctx.net._inside is not None:
        count += _fail_around(ctx)
    if raised is None and not first:
        count += _launch_due(ctx, None if ctx._until is None else _goes_on(ctx), landed)
    return count


def _fail_around(ctx: RunContext) -> int:
    """Fail each firing between tries whose deadline has passed or whose wait has failed,
    and end each one a cancel left, in the nets of the run's tree that are neither the
    run's net nor inside it, as a call that lands does there before it launches the tries
    due (``Flights.launch_due_in``), which a round does later, once it has read its thread
    limit and taken its input (``_launch_due``): those in its own nets fail then. Such a
    failure ends no run.
    Returns how many ended."""
    outermost = Containment.outermost(ctx.net)
    tree = KeptAnswers.tree(outermost)
    if not (tree.between or tree.reserved):
        return 0

    def walk() -> list[Net]:
        own = {id(each) for each in Flights.tree(ctx.net)}
        return [each for each in Flights.tree(outermost) if id(each) not in own]

    ended: list[Firing] = []
    Flights.launch_due_in(walk, ended=ended, after=lambda: NestedNets.drain(outermost), goes_on=lambda _due: False)
    return len(ended)


def _abandoned_waited_for(
    ctx: RunContext, limit: Optional[int], at_start: int,
) -> list[AbandonedFunction]:
    """The functions abandoned in the run's tree that it waits for before it launches
    anything this round, none when none runs or the limit leaves no launch: each one's
    transition is switched off when it fails. Where any is not,
    ``FunctionStillRunningError`` ends the run, naming those
    (``Retries.ensure_run_may_launch``). Each that has returned is told first, and the
    round's threads in use are read again after (``ThreadLimits._recount``), so that
    what the round launches next is judged without the shares those returns gave back,
    whenever they returned: the round read them before."""
    if _launches_left(ctx, limit, at_start) == 0:
        return []
    waited = Retries.ensure_run_may_launch(ctx.net, "a launch")
    if ctx.thread_limit is not None:
        ThreadLimits._recount(ctx.thread_limit)
    return waited


def _launch_due(
    ctx: RunContext, goes_on: Optional[Callable[[int], bool]] = None, landed: Sequence[_Flight] = (),
    until_none_due: bool = False,
) -> int:
    """Launch the tries that are due in every net of the tree the run's net is in, that
    net, every net inside it, the nets of passive places included, and the nets around
    it, where the run fires nothing new: a try is its firing carrying on, as its landing
    is, and a call launches them so too (``Flights.launch_due``). The earliest due
    first, then from the outermost net down, then the lower firing id
    (``Flights.launch_due_in``). Judged against the run's thread limit, its
    count read from the tree again: what a round does once it has landed and before it
    chooses anything new. Before them all, each inline firing of ``landed``, those the
    run has just landed, whose try failed and whose next is due at once is tried until
    it ends or a wait follows a try, one after another (``rules/firing.md`` 27). An inline
    try lands as it launches, and a failure told then in the run's net or a net inside it
    ends the run, nothing more launched, one around it ending no run, and once
    ``goes_on``, given, says no none launches (``_goes_on``, ``_was_due_by``). With
    ``until_none_due``, what comes due as an inline try runs launches too. Returns how many tries launched or ended. A
    net inside none that holds no nets and none of whose transitions' tries come to more
    than 1 (``_Index``) has no firing between tries, and is not looked at. The events of
    what a try moves are gathered into the run's net's log, or, where a firing around it
    may end or try, into the outermost net's, in the order they happened."""
    def walk() -> list[Net]:
        return Flights.tree(top)

    def between() -> dict[int, tuple[_Flight, int]]:
        return {
            id(flight): (flight, flight.firing_ids.try_number) for each in walk() for flight in Flights._may_end_waiting(each)
        }

    def moved() -> None:
        NestedNets.drain(top)
        _ends_on_a_failure(ctx)

    net = ctx.net
    index = net._index
    if index is None:
        index = KeptAnswers.index(net)
    top = Containment.outermost(net) if ctx._inside and _waits_around(net) else net
    if top is net and not index.holds_nets and not index.tries_again:
        if net._check:
            # One reserved that a cancel left there is no try: ``Flights.notice`` ends it as the round lands.
            tries = sum(len(Flights.between_tries(each)) for each in walk())
            KeptAnswers.agrees(net, "the firings between tries in its tree", 0, tries)
        return 0
    before = between()
    if not before:
        return 0
    past = _past_until(ctx)
    try:
        for flight in landed:
            if flight.transition.inline and Retries.at_once(flight):
                Flights.launch_due_in(walk, ctx.thread_limit, after=moved, goes_on=goes_on, again=flight)
        Flights.launch_due_in(walk, ctx.thread_limit, after=moved, goes_on=goes_on, until_none_due=until_none_due)
    finally:
        NestedNets.drain(top)
    after = between()
    count = sum(1 for key, (_flight, tries) in before.items() if key not in after or after[key][1] != tries)
    if count and not past:
        _held_past(ctx)
    return count


def _waits_around(net: Net) -> bool:
    """Whether a firing in a net around ``net``, or in one beside it, waits between tries, or
    was left there by a cancel (``Flights._may_end_waiting``)."""
    outermost = Containment.outermost(net)
    tree = KeptAnswers.tree(outermost)
    if not (tree.between or tree.reserved):
        return False
    own = {id(each) for each in Flights.tree(net)}
    return any(Flights._may_end_waiting(each) for each in Flights.tree(outermost) if id(each) not in own)


def _past_until(ctx: RunContext) -> bool:
    """Whether the clock of a run given an instant, one that moves, reads later than it."""
    if ctx._until is None:
        return False
    clock = ctx.net._clock
    return not ClockStates.stands_still(clock) and ClockStates.reading(clock) > ctx._until


def _held_past(ctx: RunContext) -> None:
    """A firing has held the run, which waited for its function: where the instant the run
    was given has passed meanwhile, the run is over, and launches nothing more
    (``rules/time.md`` 21)."""
    if _past_until(ctx):
        ctx._over = True


def _goes_on(ctx: RunContext) -> Callable[..., bool]:
    """What a run given an instant asks before each launch but those of its last round's
    launch phase: whether the instant has not passed, whenever what launches was due."""
    return lambda _due=None: not _past_until(ctx)


def _was_due_by(until: int) -> Callable[[int], bool]:
    """What the launch phase of a run's last round asks before each try launches: whether
    it was due by ``until``, the run's instant, though the clock reads later
    (``rules/time.md`` 21)."""
    return lambda due: due <= until


def _land_one(ctx: RunContext, flight: _Flight, raised: Optional[Callable[[str, Exception], None]]) -> None:
    """Land ``flight`` (``_land``): while the run goes, then end it on a failure told in
    its tree (``_ends_on_a_failure``); as it ends (``raised`` given), hand what an
    observer raised to ``raised`` instead."""
    if raised is None:
        _land(ctx, flight)
        _ends_on_a_failure(ctx)
        return
    try:
        _land(ctx, flight)
    except Exception as error:
        raised(flight.transition.name, error)


def _net_held(net: Net) -> bool:
    """Whether a firing around ``net``, a net inside another, holds it, with the token
    that carries it or a net it is inside, an abandoned function's included
    (``HeldTokens.held_still``), or at a port (``EncapsulatedNets.held_at_a_port``): a run
    of ``net`` launches nothing meanwhile (``rules/nets-inside-nets.md`` 5, 20)."""
    return HeldTokens.held_still(net) is not None or EncapsulatedNets.held_at_a_port(net) is not None


def _kept_back(ctx: RunContext) -> bool:
    """Whether a run whose net a firing holds (``_net_held``) has something to go on for
    once it is let go, and so waits for that rather than end: something due there now, or
    that a round would launch were the net free (``Waits.would_launch``). Begins a reading
    of every net of the tree, which the run's end then reads."""
    Waits.begin(ctx.net)
    return Waits.due_and_held(ctx.net) is not None or Waits.would_launch(ctx.net)


def _rests_though_held(ctx: RunContext) -> bool:
    """Whether a run whose net firings around hold, on a clock that stands still, goes on as
    one at rest does (``_at_rest``), moving the clock to their next try or ending, rather
    than wait to be let go of (``rules/time.md`` 26): where each of those firings is between
    tries, so that nothing but the clock brings them on. A try of theirs due by now, which
    the last round did not launch, is waited for where a function that runs in the tree may
    hold it up, or where it came due since that round looked."""
    net = ctx.net
    clock = net._clock
    if not ClockStates.stands_still(clock):
        return False
    holding = Flights.holding(net)
    if not holding or any(Retries.state(flight) != "between_tries" for flight in holding):
        return False
    reading = ClockStates.reading(clock)
    due = [at for flight in holding if (at := Retries.due_at(flight.net, flight)) is not None and at <= reading]
    return not due or max(due) <= ctx._looked_at and not _started_in_tree(Containment.outermost(net))


def _lands_first(ending_with: Optional[BaseException]) -> bool:
    """Whether a run ending with ``ending_with`` lands its firings in flight before it
    ends: for every way of ending but a cancellation, a stop and an error
    (``Exception``) alike, since the firings in flight did nothing wrong. Each lands,
    or fails, at the latest when it reaches its own real-time limit
    (``RealTimeLimits``). A caller who wants out sooner cancels the run, which
    cancels them."""
    return ending_with is None or isinstance(ending_with, Exception)


async def _until_one_can_land(net: Net) -> bool:
    """Block a run that ends until a firing in flight in ``net`` or a net inside it can
    land or is out of time, or, for those in ``net`` while a firing holds it with a token, that
    firing. ``False``, at once, where there is none to wait for: one in a net an
    abandoned function keeps (``HeldTokens.keeps``) is left in flight, for the first call
    that lands once that has returned, since a run that ends waits for no abandoned
    function's return."""
    flying = _can_land(net)
    watched = net
    if KeptAnswers.tree(net).in_flight and HeldTokens.lands_nothing(net):
        flying += Flights._letting_go(net)
        watched = Containment.outermost(net)
    if not flying:
        return False
    await Flights.until_any_returns_or_starts(watched, flying, let_go=watched is not net)
    return True


async def _land_in_flight(ctx: RunContext, ending_with: Optional[BaseException]) -> None:
    """Let every firing in flight in the net and every net inside it finish, whoever
    launched it, each by its own real-time limit or deadline at the latest, and land
    each as a round does (``_land_returned``). Then the failures told in the run's tree while it went, a cancelled one left out (``_told``), whoever landed them,
    and what an observer that stops on failure raised as a landing was told
    (``_observer_note``): on an error, ``ending_with``, each other than the error
    itself is told in a note on it, and it stays the one raised; otherwise the first
    failure told is raised, or with none the first an observer raised, with a note for
    each other."""
    net = ctx.net
    failures = ctx._failures if ctx._failures is not None else []
    before = len(failures)
    raised: list[tuple[str, Exception]] = []

    def observer_raised(name: str, error: Exception) -> None:
        raised.append((name, error))

    while True:
        await _land_returned(ctx, observer_raised)
        if not await _until_one_can_land(net):
            break
    told = [(at >= before, failed.named, _error_of(failed.firing)) for at, failed in enumerate(failures)]
    if ending_with is not None:
        for as_it_ended, name, error in told:
            if error is ending_with:
                continue
            how = ", in flight as the run ended, failed as it landed" if as_it_ended \
                else " failed too, before the run ended"
            ending_with.add_note(f"petritype: {name}{how}: {NetEvents._with_cause(error)}")
        for name, error in raised:
            ending_with.add_note(_observer_note(name, error, "ended"))
        return
    met = [(error, f"petritype: {name}, in flight as the run stopped, failed too: {error}")
           for _as_it_ended, name, error in told]
    met += [(error, _observer_note(name, error, "stopped")) for name, error in raised]
    if met:
        first = met[0][0]
        for _error, note in met[1:]:
            first.add_note(note)
        raise first


def _observer_note(name: str, error: Exception, when: Literal["ended", "stopped"]) -> str:
    """A note of what an observer raised as the landing of a firing of transition
    ``name`` was told, as the run ``when``: its type and its words, as the library
    notes an observer that raised elsewhere (``NetEvents.note_observer``). The landing
    is whole whatever an observer raised."""
    return f"petritype: an observer raised at the landing of {name!r} as the run {when}: {type(error).__name__}: {error}"


def _error_of(handle: Firing) -> Exception:
    """The ``TransitionFailedError`` a firing that failed carries (``FiringOutcome.error``)."""
    outcome = handle.outcome
    assert outcome is not None and outcome.error is not None
    return outcome.error


async def _end_run(ctx: RunContext, ending_with: Optional[BaseException]) -> None:
    """How a run ends, from its ``finally``, ``ending_with`` the error it ends with, if
    any: the firings in flight in the net and the nets inside it land first unless the run is
    cancelled (``_lands_first``); on what no firing catches, an inline function's
    ``SystemExit`` say, those whose functions have returned land, waiting for none
    (``_land_what_has_returned``); and whatever is still in flight then is cancelled
    and let go of (``_cancel_and_cleanup``)."""
    if _lands_first(ending_with):
        try:
            await _land_in_flight(ctx, ending_with)
        except BaseException as interrupted:  # cancelled while it waited, or a failure on a stop
            await _cancel_and_cleanup(ctx, interrupted)
            raise
    elif ending_with is not None and not isinstance(ending_with, asyncio.CancelledError):
        _land_what_has_returned(ctx, ending_with)
    await _cancel_and_cleanup(ctx, ending_with)


def _land_what_has_returned(ctx: RunContext, ending_with: BaseException) -> None:
    """A run that ends with what no firing catches, no cancellation, lands before the
    error leaves every firing in its tree whose transition function had returned as this
    landing began, as a step lands the inline firings it launched
    before one that raised it (``Launching.step``).
    It waits for nothing still running, which is cancelled after, one that returns
    while it lands among them. What a landing tells
    failed, and what an observer raises as one is told, is noted on ``ending_with``, as
    a run that ends on an error notes them (``_land_in_flight``)."""
    failures = ctx._failures if ctx._failures is not None else []
    before = len(failures)
    raised: list[tuple[str, Exception]] = []

    def observer_raised(name: str, error: Exception) -> None:
        raised.append((name, error))

    began = ctx.net._clock.returns
    for each in Flights.to_land(ctx.net):
        for flight in _started(each):
            if flight.done is not None and not Flights._returned_since(flight, began) \
                    and not HeldTokens.lands_nothing(each):
                _land_one(ctx, flight, observer_raised)
    for failed in failures[before:]:
        ending_with.add_note(
            f"petritype: {failed.named}, in flight as the run ended, failed as it landed: "
            f"{NetEvents._with_cause(_error_of(failed.firing))}"
        )
    for name, error in raised:
        ending_with.add_note(_observer_note(name, error, "ended"))


async def _cancel_and_cleanup(ctx: RunContext, ending_with: Optional[BaseException] = None) -> None:
    """Cancel every firing in flight in the net and every net inside it, whoever
    launched it, in the order a round lands them, those of a net whose token a firing took
    among them (``KeptAnswers.with_firings``). A firing whose
    function runs on past its real-time limit or its deadline, which no call has
    noticed, fails by that limit first, as a call that looks fails it
    (``Flights._end_overdue``). Of the others, an async transition function's task is
    cancelled and given one turn of the loop to stop (``Flights.stop``). Each fails as
    cancelled, or, where its function had come to a failure before the cancel was
    asked, of that failure's kind, the limit for a function that ended past it, with
    what it took put back, whichever call lands it (``Flights.ask_cancel``, ``drop``),
    its function abandoned if it has not returned (``AbandonedFunctions``), the firings
    ended one change for the timed transitions (``TimedTransitions.event``), each
    inside gathered into the outer net's log. One in a net a firing, or its abandoned
    function, holds with a token (``HeldTokens.lands_nothing``) is left to end as its cancel
    ends it once the net is let go (``Flights.leave_cancelled``), or, where the run landed
    what was in flight first, is left in flight. The abandoned functions are named in a
    note on ``ending_with``, the error or cancellation the run ends with. An observer
    that raises when told of a failure does not keep the others from ending."""
    net = ctx.net
    abandoned: list[str] = []
    observers_raised: list[Exception] = []
    if _lands_first(ending_with):
        flights = _can_land(net)
    else:
        # Those of a net whose token a firing took too: their cancel is asked, and ends them where that puts it back.
        flights = [flight for each in KeptAnswers.with_firings(net) for flight in _started(each)]
    for flight in flights:
        # A limit that passed while its function ran on, unnoticed, ended the firing before the cancel was asked:
        # it fails by that limit, as a call that looks fails it (``Flights.notice``).
        task = flight.task
        kind = Flights._overdue(flight) if flight.done is None and (task is None or not task.done()) else None
        if kind is None or flight.cancel is not None or HeldTokens.lands_nothing(flight.net):
            continue
        await Flights._end_overdue(flight, kind)
        if task is None and not (flight.firing_ids.timed_out or flight.firing_ids.deadline_passed):
            continue  # its function, on a thread, ended first: it is let go of below, by what that came to
        if flight.handle.outcome is not None or flight.done is None:
            continue  # another call ended it, or failed its try, in the turn its function was given to stop
        try:
            _land(ctx, flight)
        except Exception as error:  # an observer told of the failure raised it, the firing ended
            observers_raised.append(error)
        running = flight.firing_ids.running
        if running is not None and running.abandoned is not None:
            abandoned.append(flight.transition.name)
    flights = [flight for flight in flights if flight.handle.outcome is None]
    for flight in flights:
        Flights.ask_cancel(flight, keeps_first=True)  # whoever lands it while its task stops ends it so
    await Flights.stop(flights)
    with TimedTransitions.event():  # the firings it cancels, one change
        for flight in flights:
            if flight.handle.outcome is not None:
                continue
            if HeldTokens.lands_nothing(flight.net):
                Flights.leave_cancelled(flight)
                continue
            if flight.done is None:
                AbandonedFunctions._let_go(flight.net, flight.transition.name, flight.firing_ids)
            try:
                Flights.end_cancelled(flight)  # counted as it fails (``_counted``)
            except Exception as error:  # an observer told of the failure raised it, the firing ended
                observers_raised.append(error)
            finally:
                if flight.net is not net:
                    NestedNets.drain(net)
            running = flight.firing_ids.running
            if running is not None and running.abandoned is not None:
                abandoned.append(flight.transition.name)
    if observers_raised:
        if ending_with is None:
            raise observers_raised[0]
        for error in observers_raised:
            ending_with.add_note(f"petritype: an observer raised as the run ended: {type(error).__name__}: {error}")
    if abandoned and ending_with is not None:
        ending_with.add_note(
            f"petritype: had not returned as the run ended, so abandoned: {', '.join(abandoned)}. What they took is "
            f"back in its place and, with what they read, in use until they return; what they return goes nowhere, "
            f"and the net launches nothing until they return."
        )


@dataclass
class _Launches:
    """What one round of a concurrent run launches new, and what its launch phase goes by
    (``_launch_new``): the run's ``ctx``, its ``fuse``, asked just before each launch
    (``_fuse``), ``more``, whether it may launch another, asked before each too, and
    ``due_by``, a run's instant in its last round (``Firable._offer``). Every net whose
    choice the round begins is noted in ``begun``."""

    ctx: RunContext
    fuse: Callable[[Net, Transition], None]
    more: Callable[[], bool]
    due_by: Optional[int]
    begun: list[Net]
    # The firings the round chose so far, reservations included, and those of them it launched.
    chosen: int = 0
    launched: int = 0
    # By a net's ``net_id``: the first of its groups that launched something in the round (``_launch_in``) ...
    group: dict[int, Literal["inner first", "its turns"]] = field(default_factory=dict)
    # ... the timed transitions the round chose there, each once a round ...
    timed: dict[int, set[str]] = field(default_factory=dict)
    # ... and its count of changes as it was found, with all inside it, to have nothing to launch.
    nothing: dict[int, int] = field(default_factory=dict)
    # By a net's ``net_id``, the nets in its places the run enters, as the round first came to it: nothing lands
    # in the launch phase, so none is added, and one a launch takes or holds is passed over (``_net_held``).
    members: dict[int, list[Member]] = field(default_factory=dict)
    # The nets held still that the pass came to, and those a step of it let go of (``rules/nets-inside-nets.md`` 21).
    passed_over: set[int] = field(default_factory=set)
    let_go: set[int] = field(default_factory=set)


def _launch_new(
    ctx: RunContext, begun: list[Net], fuse: Callable[[Net, Transition], None], *, limit: Optional[int], at_start: int,
    goes_on: Optional[Callable[[], bool]], due_by: Optional[int],
) -> int:
    """The launch phase of a concurrent run's round: new firings in the run's net and in
    every net inside it where the run fires, each net a maximal step at a time
    (``Launching.maximal_step``), in the turns of the stepping rules (``_launch_in``). It
    goes over the nets again until nothing more launches, since a launch may let another
    transition launch, in a later step, and a step may let go of a net held still that the
    pass had come to. Nothing is awaited, so nothing lands meanwhile and no firing fails: an
    inline transition function runs as it launches, and what it came to is found in the
    land phase, once every net has launched. It ends as soon as the run's limit on launches
    is spent (``_launches_left``) or ``goes_on``, given, says no (``_goes_on``), both asked
    before each launch in any net. Returns how many firings it chose, reservations
    included."""
    def more() -> bool:
        return _launches_left(ctx, limit, at_start) != 0 and (goes_on is None or goes_on())

    phase = _Launches(ctx, fuse, more, due_by, begun)
    while more():
        before = phase.chosen
        phase.passed_over.clear()
        phase.let_go.clear()
        _launch_in(phase, ctx.net)
        if phase.chosen == before and phase.passed_over.isdisjoint(phase.let_go):
            break
    return phase.chosen


def _launch_in(phase: _Launches, net: Net) -> None:
    """The turn of ``net`` in a pass of the launch phase. It gives the turn to three groups
    in order (``rules/nets-inside-nets.md`` 23, ``NestedNets._groups``): the nets of its
    inner-first places; itself and the nets of its take-turns places, one after another
    from the one after the last that launched; and the nets of its outer-first places. A
    later group launches only where the earlier have launched nothing in the round,
    whichever pass it was in; a firing reserved is no launch. A firing in flight holds no
    net back.

    A net that launched nothing, nor any net inside it, is not entered again in the round
    until something changes in it, so its functions are not asked again."""
    since = net._gen
    chosen, passed_over = phase.chosen, len(phase.passed_over)
    if NestedNets.any_nested(net):
        members = phase.members.get(net.net_id)
        if members is None:
            members = phase.members[net.net_id] = NestedNets.members(net)
        inner_first, ring, outer_first = NestedNets._groups(net, members)
        for member in inner_first:
            _launch_inside(phase, net, member, "inner first")
        if phase.group.get(net.net_id) == "inner first":
            return
        for member in ring:
            if member is None:
                _own_step(phase, net)
            else:
                _launch_inside(phase, net, member, "its turns")
        if phase.group.get(net.net_id) == "its turns":
            return
        for member in outer_first:
            _launch_inside(phase, net, member, None)
    else:
        _own_step(phase, net)
    if phase.chosen == chosen:
        KeptAnswers.settle(net, since)
        if len(phase.passed_over) == passed_over:
            phase.nothing[net.net_id] = net._gen


def _launch_inside(
    phase: _Launches, net: Net, member: Member, group: Optional[Literal["inner first", "its turns"]],
) -> None:
    """The turn of ``member``, a net in a place of ``net`` (``_launch_in``), of the group
    ``group``, ``None`` for the last. One held still (``Firable.holding_it``) is passed
    over, with the nets inside it, and so is one that a firing ``net`` launched in the
    round holds (``_net_held``). A turn that launched or reserved something
    moves the ring's cursor to the member, whatever came of it, and its events are gathered
    into the log of ``net``. So does what no firing catches, which an inline function raises once its
    firing has failed, as it leaves the turn (``Launching.turn``)."""
    inner = member.net
    if KeptAnswers.quiet(inner) or phase.nothing.get(inner.net_id) == inner._gen:
        return
    if Firable.holding_it(inner) is not None:
        phase.passed_over.add(inner.net_id)
        return
    if _net_held(inner):
        return
    chosen, launched = phase.chosen, phase.launched
    try:
        _launch_in(phase, inner)
    except BaseException as error:
        if phase.chosen > chosen or not isinstance(error, Exception):
            NestedNets.took_turn(net, member)
        NestedNets.drain(net)
        raise
    NestedNets.drain(net)
    if phase.chosen > chosen:
        NestedNets.took_turn(net, member)
    if group is not None and phase.launched > launched:
        phase.group.setdefault(net.net_id, group)


def _own_step(phase: _Launches, net: Net) -> None:
    """The own turn of ``net`` in a pass of the launch phase: one maximal step of its
    transitions (``Launching.maximal_step``), a timed transition once a round."""
    if not phase.more():
        return
    ctx, launched = phase.ctx, phase.launched
    assert ctx.thread_limit is not None
    timed = phase.timed.setdefault(net.net_id, set())
    held = frozenset().union(*net._holding.values())

    def after(flight: _Flight) -> None:
        phase.chosen += 1
        phase.launched += not flight.reserved
        if flight.transition.timing is not None:
            timed.add(flight.transition.name)
        if flight.observer_error is not None:
            raise flight.observer_error

    Launching.maximal_step(
        net, ctx.thread_limit, before_launch=phase.fuse, after_launch=after, timed_chosen=frozenset(timed),
        begun=phase.begun, goes_on=phase.more, due_by=phase.due_by, in_a_run=True,
    )
    phase.let_go.update(held.difference(*net._holding.values()))
    if phase.launched > launched:
        phase.group.setdefault(net.net_id, "its turns")


def _launches_left(ctx: RunContext, limit: Optional[int], at_start: int) -> Optional[int]:
    """How many launches a run's ``stop_after_n_firings`` (``limit``) leaves it, or
    ``None`` for no limit. Every launch made in its tree since the run started counts,
    whoever made it (``_counted``): the run's own choice, a firing inside a net within
    the net, a ``Fire`` or a ``Launch`` given as input, and the program's fire, step
    or launch; a reservation is not among them. ``at_start`` is
    ``ctx.n_launched`` as the run started, so the limit agrees with the ``launched`` of
    the run's summary (``_summarise``)."""
    if limit is None:
        return None
    return max(0, limit - (ctx.n_launched - at_start))


def _tally(ctx: RunContext) -> Counts:
    """What the runs through ``ctx`` have reserved and launched so far, at every depth,
    the launches being ``n_launched``, and of those firings the ones
    that landed and the ones that failed."""
    return Counts(reserved=ctx._n_reserved, launched=ctx.n_launched, landed=ctx._n_landed, failed=ctx._n_failed)


def _summarise(
    ctx: RunContext, previous: dict[str, Counts], tallied: Counts, quiesced: bool, waiting: Optional[Waiting] = None,
    reasons: tuple[EndReason, ...] = (), waits_for: tuple[WaitedFor, ...] = (),
) -> RunSummary:
    """The summary of a call that began with the outer net's counts ``previous``
    (``FiringCounts.by_transition``) and the run's tally ``tallied`` (``_tally``):
    what the call launched, landed and failed, at every depth, and what moved
    since for each of the outer net's own transitions; then why it ended, no reason for a call
    that fails, and what it waits for."""
    moved: dict[str, Counts] = {}
    for name, now in FiringCounts.by_transition(ctx.net).items():
        before = previous.get(name, Counts())
        if now != before:
            moved[name] = Counts(
                reserved=now.reserved - before.reserved,
                launched=now.launched - before.launched,
                landed=now.landed - before.landed,
                failed=now.failed - before.failed,
            )
    counts = Counts(
        reserved=ctx._n_reserved - tallied.reserved,
        launched=ctx.n_launched - tallied.launched,
        landed=ctx._n_landed - tallied.landed,
        failed=ctx._n_failed - tallied.failed,
    )
    return RunSummary(
        quiesced=quiesced, counts=counts, transition_counts=moved, waiting=waiting,
        ended_because=reasons[0] if reasons else None, reasons=reasons, waits_for=waits_for,
    )


def _without_asking(
    net: Net, ended: Literal["launch_limit_reached", "stopped"], until: Optional[int] = None,
) -> tuple[tuple[EndReason, ...], tuple[WaitedFor, ...]]:
    """Why a run of ``net``, given ``until``, ended that reached its limit on launches or was
    stopped, once what was in flight has landed: that, with every other reason that no function
    is asked for, and what it knows that it waits for (``Outstanding.of``). It does not say that
    the nets are at rest, which would ask (``rules/firing.md`` 36). A net that holds no nets and
    has nothing timed, under way or abandoned waits for nothing, and is not looked at. The
    clock's reading is the last that was told."""
    private = net.__pydantic_private__  # read so, a run of such a net makes no further call
    assert private is not None
    reasons: tuple[EndReason, ...] = (ended,)
    reading = private["_clock"].told
    if until is not None and reading >= until:
        reasons = ("instant_reached", ended)
    index = private["_index"]
    if private["_inside"] is None and not private["_live"] and not private["_abandoned"] and index is not None \
            and not (index.holds_nets or index.timings or index.external):
        return reasons, ()
    outermost = Containment.outermost(net)
    # A run of a net inside, on a clock that stands still, goes by the whole tree (``_at_rest``).
    by_the_tree = outermost is not net and until is not None and ClockStates.stands_still(net._clock)
    waits_for = Outstanding.of(net, until=until, around=by_the_tree, asks=False, rechecks=False)
    if waits_for:
        reasons = (*reasons, "waiting")
    if by_the_tree and until is not None and NetClocks.at_the_horizon(outermost, until, reading):
        reasons = (*reasons, "horizon_reached")
    return reasons, waits_for


def _checked_until(net: Net, until: Any) -> Optional[int]:
    """``until`` as a run takes it, an aware datetime, as milliseconds on the net's clock,
    rounded up to a whole one, here alone (``rules/time.md`` 5), or ``None``. ``TypeError``
    for anything else, ``ValueError`` for a naive datetime, for an instant that, rounded up,
    is before the clock's reading and for one after the last instant a net's clock keeps,
    which it never reads."""
    if until is None:
        return None
    instant = _instant(until, "the instant a run goes until")
    reading = ClockStates.reading(net._clock)
    rounded = math.ceil(ClockStates.exact_ms(instant))
    if rounded < reading:
        raise BeforeNowError(
            f"a run until {ClockStates.words(ClockStates.instant(rounded))}", ClockStates.instant(reading), until=instant,
        )
    if ClockStates.after_the_last(instant):
        raise ValueError(
            f"a run until {instant.isoformat()} is refused: it is past {LAST_WORDS}, the last instant a net's "
            f"clock keeps"
        )
    return rounded


async def _at_rest(
    ctx: RunContext, held: list[Command], maps: tuple[dict, dict, dict], until: Optional[int], begun: list[Net],
    read: bool = False,
) -> Optional[_Ended]:
    """A run that ends, whose round changed nothing with nothing in flight in the net
    or a net inside it: what it ends with (``_ends``), or ``None`` to go on. ``read``, where the reading its end reads was
    begun already (``_a_round_more``).

    On a clock that stands still a net that waits for the clock is at rest: the run
    ends, unless it goes ``until`` an instant, when it advances the clock to the next
    instant anything is due at or before it and goes on, and, with nothing more due
    by then, to ``until`` itself and ends. Something due that the run cannot bring
    about, in a net no step of it enters, or that its round left due, ends it there,
    waiting for the clock.

    A run of a net inside another goes by the whole tree (``rules/time.md`` 26): it moves
    the outermost net's clock, to what is due anywhere in the tree, and no further than
    that net's horizon, read as it is about to move it (``NetClocks.limit_of_a_run``). What
    is due around its net is found to be something it cannot do as anything is: the round
    at that instant, which fails and launches there what a round does, left it due. While a
    transition function runs anywhere in the tree it moves nothing, and waits for that
    (``_waits_around_to_move``).

    On a clock that moves, a net that waits for the clock is not at rest. Without
    ``until`` the run sleeps until the next due instant of a timed transition in a
    net its step enters, or of a try in such a net or a passive place's
    (``TimedTransitions.earliest``), or a recheck there if sooner, and goes on; with
    nothing timed due later it ends. With ``until`` it sleeps until the next such due
    instant or recheck, or ``until`` if sooner, and goes on; once the clock reads
    ``until`` it goes on at once, to the round that begins then, the run's last
    (``_until_reached``), where what came due since the round before looked is done.

    The wake, and why the run ends, are worked out from the answers the round's choice
    asked for, which hold within it (``KeptAnswers``): ``begun`` are the nets whose
    choice the round began, and a run about to sleep or to end asks them nothing
    again. A net-time deadline (``NetTimeDeadlines``) is no instant the run advances
    to; with nothing in flight, none is due."""
    net = ctx.net
    clock = net._clock
    reading = ClockStates.reading(clock)
    if ClockStates.stands_still(clock):
        if until is None:
            return _ends(ctx, maps, begun, read=read)
        outermost, limit = net, until
        private = net.__pydantic_private__  # read so, a run of a net inside none makes no further call
        assert private is not None
        if private["_inside"] is not None:
            outermost = Containment.outermost(net)
            if outermost is not net:
                if reading > ctx._looked_at:
                    return None  # moved by the program since the round looked: the next round does what is due
                limit = NetClocks.limit_of_a_run(outermost, until, reading)
        found = KeptAnswers.due(outermost)
        if outermost is not net and _waits_around_to_move(net, outermost, found, limit):
            await _wait_for_a_change(ctx, held, stoppable=False, at=until, around=outermost)
            return None
        if found is not None and reading < found.at <= limit \
                and (found.kind != "deadline" or Retries.waits_between(found)):
            NetOperations.advance(outermost, to=ClockStates.instant(found.at))
            return None
        # Due by then and not brought about by the run: it ends where the clock got to.
        stuck = found if found is not None and found.at <= limit else None
        if stuck is None and limit > ClockStates.exact(clock):
            reading = limit
            NetOperations.advance(outermost, to=ClockStates.instant(reading))
        return _ends(ctx, maps, begun, stuck, read, until, reading, outermost)
    if until is not None and reading >= until:
        return None  # the next round, at ``until``, is the run's last (``_until_reached``)
    waits = TimedTransitions.earliest(net, after=reading, passive=True)
    recheck = KeptAnswers.earliest(net, after=reading)
    if until is not None:
        wakes = [until, *(() if waits is None else (waits.at,)), *(() if recheck is None else (recheck,))]
        await _wait_for_a_change(ctx, held, stoppable=False, at=min(wakes))
        return None
    if waits is not None:
        wake = waits.at if recheck is None else min(waits.at, recheck)
        await _wait_for_a_change(ctx, held, stoppable=False, at=wake)
        return None
    return _ends(ctx, maps, begun, read=read)


def _waits_around_to_move(net: Net, outermost: Net, found: Optional[_Next], limit: int) -> bool:
    """Whether a run of ``net``, inside ``outermost``, with nothing in flight in its own nets,
    waits for a transition function that runs elsewhere in the tree before it moves the clock
    or ends (``rules/time.md`` 26): where it would move the clock, ``found`` being the first
    thing due in the tree and ``limit`` how far it may go, since nothing moves it while a
    firing is in flight; and where ``found``, due by now, is a try or a deadline between
    tries in a net around, which the next round launches or fails once that function has given
    back its thread or let go of a net."""
    clock = net._clock
    if found is not None and found.at <= ClockStates.reading(clock):
        if found.kind not in ("try", "deadline") or Waits.way_down(net, found.net) is not None:
            return False
    elif limit <= ClockStates.exact(clock):
        return False
    return bool(_started_in_tree(outermost))


def _ends(
    ctx: RunContext, maps: tuple[dict, dict, dict], begun: list[Net], stuck: Optional[_Next] = None,
    read: bool = False, until: Optional[int] = None, reading: int = 0, outermost: Optional[Net] = None,
) -> Optional[_Ended]:
    """What a run at rest ends with: whether its net quiesced and what it waits for
    (``Waits.at_rest``), why it ended, and everything it waits for (``Outstanding.of``), on the
    answers of the round that launched nothing: the nets
    whose choice it began (``begun``) are asked nothing again, and with ``read`` no net
    of the tree, whose reading was begun already (``_a_round_more``). For a run given
    ``until``, on a clock that stands still, ``reading`` is where the clock got to and
    ``outermost`` the net whose clock it is. ``None``, to go on, for a run on a net
    inside another whose launch waited for a thread of a net around, given back since
    the round looked."""
    net = ctx.net
    if not read:
        Waits.begin(net, begun)
    waiting = Waits.first(net, maps, stuck)
    if waiting is None and net._inside is not None and Waits.would_launch(net):
        return None
    reasons: tuple[EndReason, ...] = ("instant_reached",) if until is not None and reading >= until else ()
    waits_for: tuple[WaitedFor, ...] = ()
    by_the_tree = outermost is not None and outermost is not net
    if waiting is not None:
        waits_for = Outstanding.of(net, until=until, around=by_the_tree, stuck=stuck)
        if waits_for:
            reasons = (*reasons, "waiting")
    if by_the_tree and until is not None and outermost is not None \
            and NetClocks.at_the_horizon(outermost, until, reading):
        reasons = (*reasons, "horizon_reached")
    if waiting is None:
        reasons = (*reasons, "at_rest")
    return waiting is None, waiting, reasons, waits_for


def _a_round_more(ctx: RunContext, begun: list[Net]) -> bool:
    """Whether a run whose round launched nothing and changed nothing, with nothing
    in flight in its tree, goes on to a round more, where a round more would launch
    something (``Waits.would_launch``): its choice ended a hold (``nets-inside-nets.md``
    21), which a choice alone does, and let a net it held launch, or something came due
    as the round looked, a timed transition after its choice read the clock or a try
    after the round launched the tries due, which the round more launches, so the run
    ends only once nothing it can launch remains (``rules/firing.md`` 4). Read in a
    reading begun here of every net of the tree but those whose choice the round began
    (``begun``), which the run's end then reads. Read where the run's net holds nets,
    since only a net that holds nets holds one still, and its tree is not kept quiet,
    where a step launches nothing, or, on a clock that moves, a firing in its tree is
    between tries, which a tree kept quiet can hold; where it holds none, only on a
    clock that moves and where a transition of it declares a timing or tries more than
    once, since only then can something come due; and not in the round after one that
    went on so, which ends the run where it too changed nothing: a reading the next
    choice did not bear out cannot keep the run going."""
    Waits.begin(ctx.net, begun)
    return Waits.would_launch(ctx.net)


def _ends_with_its_round(ctx: RunContext, held: list[Command]) -> bool:
    """Whether a run that ends, whose round launched nothing and changed nothing in its
    tree after its choice, its landings and input all before it, goes on to what it
    waits for (``_at_rest``) with no round more: no command waits (``held``, the
    inbox), nothing is in flight in its tree, nothing there reads external state,
    which a round more would ask again, and a round more would launch nothing
    (``Waits.would_launch``), a hold the round's choice ended counted. A round more
    would find what this one found, so the run ends as it would have, asking nothing
    again (``rules/firing.md`` 4)."""
    net = ctx.net
    if held or (ctx.inbox is not None and not ctx.inbox.empty()) or _started_in_tree(net):
        return False
    return not KeptAnswers.tree(net).external and not Waits.would_launch(net)


def _until_reached(net: Net, until: Optional[int]) -> bool:
    """Whether a run given ``until`` on a clock that moves has come to it: the clock
    reads ``until`` or later. Asked as each round begins: the round that begins so is
    the run's last, and goes as a round at any wake does, landing, launching the tries
    due, failing what is out of time and firing what can, but for what came due only after
    ``until``, and the run then ends (``_at_until``), but where a firing held the run past ``until`` (``_over``), so that what is due by
    ``until`` happens on either kind of clock."""
    if until is None:
        return False
    clock = net._clock
    return not ClockStates.stands_still(clock) and ClockStates.reading(clock) >= until


def _until_wake(net: Net, until: Optional[int]) -> Optional[int]:
    """The instant a run that waits for a transition function wakes at though none
    returns: ``until``, on a clock that moves, when it takes its last round
    (``_until_reached``) and then waits for no abandoned function's return
    (``_at_until``); ``None`` for a run given none, or by a clock that stands still, which
    only a run at rest moves to ``until``."""
    return None if until is None or ClockStates.stands_still(net._clock) else until


async def _at_until(
    ctx: RunContext, maps: tuple[dict, dict, dict], capped: bool, begun: list[Net],
) -> _Ended:
    """How a run on a clock that moves ends once the round that began at ``until``
    (``_until_reached``) is done, or once a firing held it past ``until`` (``_over``),
    when it takes no such round and launches nothing more: what is in flight in its tree
    lands, or runs out of time (``_land_all``); then it says what it waits for
    (``Waits.first``), the first thing due by ``until`` that did not launch the clock's
    answer (``Waits.due_by``), whether or not a round more would launch it, as on a
    clock that stands still (``_at_rest``). With nothing left due it is not at
    rest, and has no one answer, where its firing limit is spent (``capped``) or a
    round more would launch something (``Waits.would_launch``), a function abandoned in
    the tree, which it does not wait for, holding that up or not, unless it all waits
    for a thread of a net around (``Waits.thread``) or for a firing around that holds the
    net (``_net_held``), which it then names; else at rest. An error
    that reading meets is raised. It ends on the round's answers: the nets whose choice
    the round began (``begun``) are asked nothing again, but where a landing changed
    what they read, and with its limit spent no function is asked. Then why it ended, its
    instant first, and everything it waits for (``Outstanding.of``)."""
    await _land_all(ctx)
    net = ctx.net
    assert ctx._until is not None
    until = ctx._until
    Waits.begin(net, begun)
    more = capped or Waits.would_launch(net)
    stuck = Waits.due_by(net, until, launches=more, asks=not capped)
    waiting: Optional[Waiting] = None
    answered = stuck is not None or not more or not capped and (_net_held(net) or Waits.thread(net) is not None)
    if answered:
        waiting = Waits.first(net, maps, stuck, asks=not capped)
    waits_for: tuple[WaitedFor, ...] = ()
    private = net.__pydantic_private__  # read so, a net with nothing under way makes no further call
    assert private is not None
    if waiting is not None or private["_live"] or private["_abandoned"] or private["_inside"] is not None \
            or KeptAnswers.index(net).holds_nets:
        waits_for = Outstanding.of(net, until=until, asks=not capped, rechecks=not more)
    at_rest = answered and waiting is None and not waits_for
    reasons: tuple[EndReason, ...] = (
        "instant_reached", *(("launch_limit_reached",) if capped else ()), *(("waiting",) if waits_for else ()),
        *(("at_rest",) if at_rest else ()),
    )
    return at_rest, waiting, reasons, waits_for


async def _at_its_limit(
    ctx: RunContext, maps: tuple[dict, dict, dict], threads: Optional[int], until: Optional[int],
) -> _Ended:
    """How a sequential run ends once its limit on launches is spent
    (``_launches_left``): it chooses nothing and takes no input, and carries on the
    firings under way, a later try being its firing carrying on and no new launch
    (``rules/firing.md`` 27). It lands what is in flight in its tree, whoever launched it,
    waiting for each, and launches the tries due (``_launch_due``), those that come due as
    it waits too (``_wait_for_a_change``), until nothing is
    in flight and none is due that can launch, as a concurrent run's rounds do: one due
    after that is left, and so is one held up. A failure told meanwhile ends the run
    (``_ends_on_a_failure``). Given an instant (``until``) on a clock that moves, no try
    launches once it has passed, but those due by it in the round that begins then, and the
    run then ends as at its instant, its limit spent (``_at_until``); else ``False``, since work
    may remain, and why is told once all has landed (``_without_asking``)."""
    net = ctx.net
    while not Flights.nothing_to_land(net) or _until_reached(net, until):
        last = _until_reached(net, until)
        ctx._looked_at = ClockStates.reading(net._clock)
        ctx._over = ctx._over or last and until is not None and Flights.returned_after(net, until)
        net_held = net._inside is not None and _net_held(net)
        moved = await _land_returned(ctx, first=True)
        if not ctx._over:
            ctx.thread_limit = Launching.thread_limit(net, threads)
            ctx._inside = net._inside is not None
            moved += _launch_due(
                ctx, None if until is None else _was_due_by(until) if last else _goes_on(ctx),
            )
        _ends_on_a_failure(ctx)
        if last or ctx._over:
            return await _at_until(ctx, maps, True, [])
        if _started_in_tree(net):
            own = bool(_started(net))  # one of its own net holds the run past its instant, which then takes no last round
            await _wait_for_a_change(ctx, [], stoppable=False, net_held=net_held, chooses=False)
            if own:
                _held_past(ctx)
            _ends_on_a_failure(ctx)
        elif not moved:
            break
    return False, None, (), ()


async def _land_all(ctx: RunContext) -> None:
    """Land every firing in flight in the run's tree, whoever launched it, waiting
    for each, by its own real-time limit or deadline at the latest, as a run that ends
    does (``_land_in_flight``), those out of time failed: a failure told, or what an
    observer raises as a landing is told, ends the run as while it goes
    (``_land_one``). No try launches."""
    net = ctx.net
    while True:
        around = KeptAnswers.tree(net).in_flight and HeldTokens.lands_nothing(net)
        began = net._clock.returns
        for each in Flights.to_land(Containment.outermost(net) if around else net):
            await Flights.notice(each, began)
            for flight in _started(each):
                if flight.done is not None and not Flights._returned_since(flight, began) \
                        and not HeldTokens.lands_nothing(each):
                    _land_one(ctx, flight, None)
        _ends_on_a_failure(ctx)
        if not await _until_one_can_land(net):
            return


def _checked_pace(pace: Any) -> Optional[float]:
    """``pace`` as ``run_indefinitely`` takes it: a number of seconds above 0, or
    ``None`` for none. A boolean, a number that is 0, negative or not finite, and
    anything that is not a number are refused."""
    if pace is None:
        return None
    if isinstance(pace, bool) or not isinstance(pace, (int, float)):
        raise TypeError(
            f"pace is the least time in seconds from the start of one round to the start of the next: a number "
            f"above 0, or None for none; got {pace!r}"
        )
    if not math.isfinite(pace) or pace <= 0:
        raise ValueError(
            f"pace is the least time in seconds from the start of one round to the start of the next: a number "
            f"above 0, or None for none; got {pace!r}"
        )
    return float(pace)


def _stopped(ctx: RunContext) -> bool:
    return ctx.stop is not None and ctx.stop.is_set()


def _take_input(
    ctx: RunContext, held: list[Command], limit: Optional[int], at_start: int, goes_on: Optional[Callable[[int], bool]],
) -> int:
    """A round's input: the command a blocked wait took from the inbox
    (``_wait_for_a_change``), then every command queued, applied in the order they
    came (``_apply_command``); a ``Fire`` launches here, and an inline firing a command
    launches has landed before the next is applied (``_land_input``). Once the run's limit on launches
    is spent (``_launches_left``), by a command's launch too, none is taken: the rest wait
    for the next run. A failure met here, or a key left to work out that fails, ends the run
    once the whole input is applied and before it chooses anything
    (``_ends_on_a_failure``). ``goes_on`` is as for ``_launch_due``. Returns how many were
    taken, applied or dropped."""
    taken = 0
    inbox = ctx.inbox
    while limit is None or _launches_left(ctx, limit, at_start) != 0:
        if held:
            cmd = held.pop(0)
        elif inbox is None:
            break
        else:
            try:
                cmd = inbox.get_nowait()
            except asyncio.QueueEmpty:
                break
        _apply_command(ctx, cmd)
        if isinstance(cmd, (Fire, Launch)):
            _land_input(ctx, goes_on)
        taken += 1
    if taken:
        _ends_on_a_failure(ctx)
    return taken


def _land_input(ctx: RunContext, goes_on: Optional[Callable[[int], bool]]) -> None:
    """Land the inline firing a ``Fire`` or a ``Launch`` of the round's input launched, whose
    function has run, and make at once each next try of it due then, as the program's own
    call does by the time it answers (``rules/firing.md`` 2, 27). A failure is told, and
    ends the run only once the input is applied (``_take_input``)."""
    assert ctx.thread_limit is not None
    for flight in [
        flight for flight in _started(ctx.net)
        if (flight.transition.inline or flight.transition.function is None) and flight.done is not None
    ]:
        _land(ctx, flight)
        Flights.try_again(flight, ctx.thread_limit, goes_on=goes_on)
        _held_past(ctx)


async def _wait_for_a_change(
    ctx: RunContext, held: list[Command], *, stoppable: bool, at: Optional[int] = None,
    returns: Sequence[AbandonedFunction] = (), net_held: bool = False, chooses: bool = True,
    around: Optional[Net] = None,
) -> None:
    """Block a run whose round changed nothing until one of these: a transition function
    running in the net or a net inside it returns, whoever launched it
    (``_started_in_tree``), or one starts there, a firing launched meanwhile, which the
    next round waits for (``Flights.until_any_returns_or_starts``), or a firing there
    fails, which ends the run (``Flights.watch``), at once if one has; a real-time limit
    or a net-time deadline of one passes; input arrives in ``ctx.inbox``;
    the net's clock reads the due instant of a timed transition, or of a try, the
    nets of passive places' included, that the last round found not yet due
    (``TimedTransitions.earliest``), or ``at``; for a run that
    ``ctx.stop`` ends, the stop is set, or a transition that reads external state is due
    to be asked again (``KeptAnswers.earliest``), when the net's clock reads its instant; or one of
    ``returns``, the abandoned functions the run waits for, returns, under whatever loop
    it was abandoned (``AbandonedFunctions._until_one_returns``). While a firing holds the
    run's net (``_net_held``) also as the function of one that does returns, which the
    next round lands, at its limit, at its deadline and as its next try is due where it is
    between tries (``_fail_around``, ``_launch_due``), or, where that try, due, waits for a
    thread, as any function in the tree returns, and as a firing around the net starts,
    fails or lets go of a net; at once if the net was held as the round looked,
    ``net_held``, and is not now. Held or not, as a firing around comes to hold it, by its
    token or at a port, reserved or launched, and whoever fires it (``Flights._holds_now``),
    and as the net enters another tree: the next round learns what that firing waits for. A
    run that would choose, ``chooses``, looks again as anything changes in its tree, a token, a
    parameter, a switch or a stepping rule, whoever changes it (``KeptAnswers.wake_runs``); a
    change that gives it nothing costs one round. A clock
    that stands still comes to an instant only when moved. One wake serves for the
    earliest instant, however many wait. No polling: with none of these to wait on,
    only a cancellation ends the wait. A command the wait takes from the inbox is put
    in ``held``, for the next round to take first, or back in the inbox if the run ends
    first (``_give_back``). A run that chooses nothing new until then, ``chooses`` false,
    its limit on launches spent or a firing of a sequential run's own net in flight, only
    carries on what is under way: no command, change or timed transition wakes it, and
    a try and the deadline of a firing between tries do. With ``around``, the outermost net
    of the tree, a transition function that returns, or a firing that starts, fails or lets
    go of a net, anywhere in it ends the wait, for a run of a net inside that is about to
    move the clock (``_at_rest``). A run that ends, not ``stoppable``, asleep to an instant on a clock that
    moves, looks again as the clock is brought to a stand, since it is then at rest."""
    inbox, stop = ctx.inbox if chooses else None, ctx.stop if stoppable else None
    if (inbox is not None and not inbox.empty()) or (stop is not None and stop.is_set()) or ctx._failures:
        return
    if any(record.returned.is_set() for record in returns):
        return  # one returned already: the next round tells it
    flying = _can_land(ctx.net if around is None else around)
    keeping = _keeping(ctx.net if around is None else around)
    returns = [*returns, *(each for each in keeping if all(each is not other for other in returns))]
    if any(record.returned.is_set() for record in returns):
        return
    watched = ctx.net
    # The deadlines and the next tries of the firings between tries that hold the net; one passed, or due, as the
    # round looked, its own net held too, ends or launches once that is let go.
    ends: list[int] = []
    if watched._inside is not None:
        if _net_held(watched):
            holding = Flights.holding(watched)
            ends = [
                at for flight in holding if flight.reserved
                for at in (NetTimeDeadlines.due_at(flight), Retries.due_at(flight.net, flight))
                if at is not None and at > ctx._looked_at
            ]
            flying += [flight for flight in holding if not HeldTokens.lands_nothing(flight.net)]
            watched = Containment.outermost(watched)
            if any(
                flight.reserved and (due := Retries.due_at(flight.net, flight)) is not None and due <= ctx._looked_at
                and Flights._waits_for_thread(flight.net, flight) for flight in holding
            ):
                flying = _can_land(watched)  # what may give a thread back, anywhere in the tree
        elif net_held:
            return  # let go of since the round looked
        elif around is not None:
            watched = around
    if any(flight.done is not None for flight in flying):
        return
    recheck = KeptAnswers.earliest(ctx.net, after=ctx._rechecked_at) if stoppable else None
    clock = ctx.net._clock
    reading = ClockStates.reading(clock)
    if recheck is not None and reading >= recheck:
        ctx._rechecked_at = recheck
        return
    timed = TimedTransitions.earliest(ctx.net, after=ctx._looked_at, passive=True, fires=chooses)
    wake = min((each for each in (recheck, timed.at if timed is not None else None, at, *ends) if each is not None),
               default=None)
    if wake is not None and wake != recheck and reading >= wake:
        return  # due already: the next round looks
    # Started only once no way out is left but the wait, which cancels them as it ends.
    getter = asyncio.ensure_future(inbox.get()) if inbox is not None else None
    stopper = asyncio.ensure_future(stop.wait()) if stop is not None else None
    timer = None if wake is None else asyncio.ensure_future(
        ClockStates.until_reading(clock, wake, while_it_moves=not stoppable and not ClockStates.stands_still(clock)),
    )
    returned = asyncio.ensure_future(AbandonedFunctions._until_one_returns(returns)) if returns else None
    try:
        await Flights.until_any_returns_or_starts(
            watched, flying, [helper for helper in (getter, stopper, timer, returned) if helper is not None],
            let_go=watched is not ctx.net, run=ctx.net, chooses=chooses,
        )
    finally:
        for helper in (returned, timer, stopper, getter):
            if helper is not None and not helper.done():
                helper.cancel()  # a command the getter had not taken stays in the inbox
        if getter is not None and getter.done() and not getter.cancelled() and getter.exception() is None:
            held.append(getter.result())


def _give_back(ctx: RunContext, held: list[Command]) -> None:
    """As a run ends, put each command a wait took (``_wait_for_a_change``) that no
    round applied back in the inbox, before those sent after it: all are put in again, in
    the order sent. Where the inbox has filled up meanwhile, the last sent is dropped."""
    inbox = ctx.inbox
    if inbox is None or not held:
        return
    while not inbox.empty():
        held.append(inbox.get_nowait())
    while held:
        try:
            inbox.put_nowait(held.pop(0))
        except asyncio.QueueFull:
            _log.warning("dropping the last command sent: the inbox was full as the run ended")


async def _between_rounds(ctx: RunContext, started: float, pace: Optional[float], stoppable: bool) -> None:
    """Before the next round: what is left of ``pace`` since this one started at
    ``started``, both real time read from the source of the net's clock
    (``RealTime.elapsed``), ended early by a stop, or else one turn of the event loop,
    so that async transition functions, the program's own tasks and a stop get their
    turn however fast the rounds go."""
    source = ctx.net._clock.source
    if pace is None or started + pace - source.elapsed() <= 0:
        await asyncio.sleep(0)
        return
    stop = ctx.stop if stoppable else None
    paced = asyncio.ensure_future(ClockStates.until_elapsed(source, started + pace))
    stopped = asyncio.ensure_future(stop.wait()) if stop is not None else None
    try:
        await asyncio.wait({paced} if stopped is None else {paced, stopped}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for each in (paced, stopped):
            if each is not None and not each.done():
                each.cancel()


# --- the runner --------------------------------------------------------------------------


class Runner:
    """Functions that drive a ``RunContext``. No instances — call ``Runner.run_to_completion(ctx)``."""

    @staticmethod
    def drain_inbox(ctx: RunContext) -> int:
        """Apply all currently-queued input commands, in FIFO order. Synchronous (no await),
        so it is safe to call between calls on the net without interleaving a torn
        marking. Returns the number of commands applied. A ``Fire`` launches its
        transition here (``_fire_now``) and returns at launch: its firing lands at the
        next call that lands on a net of its tree (``NetOperations.wait``,
        ``catch_up``, a ``fire``, a ``step`` or a run); one refused is not counted.
        Being synchronous, it lands nothing, not even an inline firing: a command after
        a ``Fire`` does not find what that firing gives, where in a run it does."""
        if ctx.inbox is None:
            return 0
        applied = 0
        with _KeptKeys.change():
            while True:
                try:
                    cmd = ctx.inbox.get_nowait()
                except asyncio.QueueEmpty:
                    break
                if _apply_command(ctx, cmd):
                    applied += 1
        return applied

    @staticmethod
    async def run(
        ctx: RunContext, *, stop_after_n_firings: Optional[int] = None, until: Optional[datetime.datetime] = None,
    ) -> RunSummary:
        """Drive the net using ``ctx.mode``, by rounds, until it quiesces — or, if
        ``stop_after_n_firings`` is set, until that many firings have launched this
        call — and report what happened. A round lands what has returned anywhere in
        the tree the net is in, takes the input in ``ctx.inbox``, launches and lands
        what has returned again (``run_indefinitely``); a round that changes
        nothing, with nothing in flight, ends the call, unless its choice ended a hold,
        or something came due as it looked, and a round more would launch something
        (``_a_round_more``), and so does one
        that launches nothing and changes nothing after its choice where a round more
        would launch nothing (``_ends_with_its_round``); with firings in flight it waits for one to
        return or for input. ``ctx.stop`` does not end this call; a cancellation
        does.

        A run lands every firing in flight in its net and in every net inside it, at
        any depth, whoever launched it, the nets of passive places included, where
        it launches nothing new: one in flight as it starts, and one the program
        launches while it goes. It waits for such a firing as for one of its own,
        waking as its transition function returns and at its real-time limit or
        deadline, when it fails it. One in a net a firing has taken with its token, or
        whose abandoned function keeps it, lands once that lets go, which the run waits
        for (``rules/nets-inside-nets.md`` 20), but a run that ends waits for no
        abandoned function: it leaves such a firing in flight. A try is its firing carrying on, so the run
        launches the tries due there too, as in its own net, the earliest due first
        across the nets, and sleeps to their due instants. It launches those due in the
        nets around its net too, as a call does, but sleeps to the due instant of one
        there only while its firing holds the run's net; how such a firing ends is none of
        the run's.

        The program's handle on a firing the run lands tells the outcome afterwards. The run
        counts every reservation, launch, landing and failure in its tree while it
        goes, whoever made it (``RunSummary.counts``): one launched before it
        started counts as landed or failed, and the program's launches count against
        its limit and its fuse as its own do. A firing reserved, which waits for its
        launch, is none of these until it is launched: the run launches no
        reservation itself, and a ``Launch`` given as input launches only one of the
        net's own.

        While a run goes, a firing that fails in its net or in a net inside it, at
        any depth, ends it, whoever launched the firing and whoever landed it: the
        run, the program's own wait or catch-up, a fire that waited, or the
        program's fire of an inline transition function. The run ends at its first
        chance after the failure: it launches nothing more, lets what is in flight
        land, as below, and raises the first such failure told, with a note for each
        other; a stop does not keep it from raising. A firing that was cancelled
        ends nothing: one the program cancels, reserved or in flight, one a
        ``Cancel`` cancels, given as input or by a control, and one an arc's
        ``cancels_reserved`` cancels, whoever launched it; it is counted failed, and
        the run goes on. A firing whose transition function itself ended as
        cancelled or raised what no firing catches (``SystemExit``), or whose event
        loop closed under it, was cancelled at no one's asking: it ends the run. A
        failure before the run started ends nothing. A key worked out again as the run
        changes a net a token carries, at any depth, as each landing, launch or input
        of it is whole, ends it the same way where it fails, with the error a call
        would raise (``KeyFailedError``): the change stands and the token rests without
        keys (``rules/nets-and-tokens.md`` 12).

        Always returns a ``RunSummary``, which says why the call ended
        (``summary.ended_because``, ``summary.reasons``) and everything that it waits for
        (``summary.waits_for``). ``summary.quiesced`` distinguishes "nothing
        left to fire" from every other end; the next ``run`` call continues from exactly
        where this one left off (state
        lives in the net; nothing resumes by itself). The limit caps *launches* —
        firings already in flight finish and deposit before the call returns.

        If the run has made ``ctx.error_after_n_firings`` launches and is about to launch one
        firing more, in its net or a net inside it, raises ``TooManyFiringsError``,
        naming the transition and where its net is, with the interrupted call's summary
        attached; a transition that waits for a free token or a thread, is outranked,
        is held, is not due or would be reserved does not blow it.
        Cancellation behaves as on ``run_to_completion``.

        A run that ends on an error (a failed firing, a guard, priority or selector
        that raised, the fuse) lets the other firings in flight land before the error
        goes on, each by its own real-time limit at the latest (``RealTimeLimits``); a
        cancellation from outside cancels them.

        Refused as it starts with ``FunctionStillRunningError`` while a function
        abandoned in the net's tree has not returned (``AbandonedFunctions``), and with
        ``NetHeldError`` while the net is held still.

        Refused too with ``HeldByFiringError`` on a net inside another that a firing
        there holds, with its token or at a port. One that a firing comes to hold as the
        call goes is not: the call launches nothing there until that firing lets go, then
        goes on, and ends meanwhile only where it would launch nothing in any case, at
        ``until``, cancelled, or for an abandoned function it waits for no return of; or, on
        a clock that stands still, where each firing that holds the net is between tries and
        the call may not move the clock to the next try, or was given no ``until``
        (``HeldWaiting``).
        Input the net refuses while held is dropped and logged, or raises under
        ``ctx.strict``.

        ``stop_after_n_firings`` and the fuse count launches, in both modes, a later try,
        its firing carrying on, being none: at its limit the call still launches each try
        due in its tree, until none is due (``_at_its_limit``), and takes no command from
        ``ctx.inbox``, which keeps them for the next call. They count every
        launch in the net and the nets inside it while the run goes, whoever made it,
        the run's own choice, an inner net's firing, a ``Fire`` or a ``Launch`` given
        as input and the program's own fire, step or launch, so the limit agrees with
        ``summary.counts.launched``; a reservation is not counted, and the fuse passes
        over a transition that waits for its launch, at every depth.

        A net that waits for the clock, something due later with nothing firable and
        nothing in flight (``ClockWaiting``), is at rest on a clock that stands still:
        the call ends, ``summary.waiting`` saying so and when (a firing that waits for
        its launch is told first, the clock beside it). On a clock that moves it is not: the
        call sleeps until the next due instant and goes on, so a net with a cadence
        needs a limit. ``until``, an aware datetime, rounded up to a whole millisecond as
        the call begins, no earlier than the clock's
        reading and no later than 9999-12-31T23:59:59.999Z, the last instant a
        net's clock keeps (``ValueError`` otherwise), is one: on a clock that stands
        still, whenever the net is at rest and something is due at or before it, the run
        advances the clock to that instant (``NetOperations.advance``) and goes on,
        and, with nothing more due by then, advances it to ``until`` and ends; what
        is due there in a net no step enters, which the run cannot bring about, ends
        it there, waiting for the clock. Asked of a net inside another, the call moves the
        clock of the outermost net so, by what is due in the whole tree: no further than the
        horizon that net sets (``NetOperations.set_horizon_for_runs_inside``), not while a
        transition function runs anywhere in the tree, which it waits for, and no further than
        something due in a net around or beside its own, where it launches nothing but tries.
        On a clock that moves the call launches nothing
        once ``until`` has passed: the round that begins once the clock reads it, a firing
        in flight or not, is the call's last, and does what a round does at any wake,
        landing, launching the tries due, failing what is out of time and firing what
        can, of what was due by ``until``, however late it begins; and where ``until`` passes while a firing holds the call, an inline one or any of a
        sequential run's, no such round follows. Then what is in flight
        lands, and the call, waiting for no abandoned function's return, names everything
        due by ``until`` that did not launch (``summary.waits_for``, the first as
        ``summary.waiting``), whether or not a round more would launch it. Input that arrives after that round stays in the inbox. An
        error a guard, filter, priority or timing meets there is raised. Before that,
        at rest, it sleeps until the next due instant or recheck, or ``until``. It is
        one round, not rounds until the net comes to rest, which a net that can always
        fire never does: two timed transitions due at ``until`` in a sequential run,
        what the round's landings enable and a try that comes due as they land wait
        for the next call. A call that ends
        for another reason leaves the clock where it got to. A firing's net-time
        deadline (``Transition.net_time_deadline``) is waited for as its real-time
        limit is: on a clock that moves the run wakes at it, and on one that stands
        still only an ``advance`` reaches it, the run waiting meanwhile, since a
        firing in flight keeps it from rest.
        """
        EncapsulatedNets.ensure_not_driven(ctx.net, "a run")
        until_ms = _checked_until(ctx.net, until)
        previous, tallied = FiringCounts.by_transition(ctx.net), _tally(ctx)
        change = ctx._change = _Change(threading.get_ident())
        at = _CHANGE.set(change)
        try:
            if ctx.mode is ExecutionMode.CONCURRENT:
                quiesced, waiting, reasons, waits_for = await Runner._concurrent_rounds(
                    ctx, ends=True, stop_after_n_firings=stop_after_n_firings, until=until_ms,
                )
            else:
                quiesced, waiting, reasons, waits_for = await Runner._sequential_rounds(
                    ctx, ends=True, stop_after_n_firings=stop_after_n_firings, until=until_ms,
                )
        except BaseException as error:
            if isinstance(error, TooManyFiringsError):
                error.summary = _summarise(ctx, previous, tallied, quiesced=False)
            _CHANGE.reset(at)
            ctx._change = None
            _KeptKeys.ended(change, error)
            raise
        _CHANGE.reset(at)
        ctx._change = None
        if change.carriers or change.failures:
            _KeptKeys.ended(change, None)
        change.whole = True
        if not reasons:
            reasons, waits_for = _without_asking(ctx.net, "launch_limit_reached", until_ms)
        return _summarise(ctx, previous, tallied, quiesced, waiting, reasons, waits_for)

    @staticmethod
    async def run_to_completion(ctx: RunContext, *, until: Optional[datetime.datetime] = None) -> Net:
        """Drive the net to quiescence using ``ctx.mode``, by rounds, taking input as
        it goes. Equivalent to ``Runner.run(ctx)`` (which also
        reports what fired), returning the net instead of a summary.

        Cancellation — e.g. ``asyncio.wait_for(Runner.run_to_completion(ctx), timeout=...)``
        — lands between rounds and at ``await`` points inside async transition
        functions, which are cancelled. An inline transition function delays it until it
        returns; one on a thread cannot be interrupted at all. Every firing in flight in
        the net and the nets inside it, whoever launched it, is cancelled on the way out
        and fails as cancelled: what it took is back where it was, ``Failed`` of kind
        ``"cancelled"`` is recorded and counted, and a function that has not returned is
        abandoned (``AbandonedFunctions``): refused any change to a net of its tree, its result
        going nowhere, and the net launching nothing until it returns. The
        ``asyncio.CancelledError`` goes on to the caller. ``until`` is as for ``run``.
        """
        await Runner.run(ctx, until=until)
        return ctx.net

    @staticmethod
    async def run_indefinitely(ctx: RunContext, *, pace: Optional[float] = None) -> RunSummary:
        """Drive the net by rounds, forever, until ``ctx.stop`` is set (or the task is
        cancelled), taking input from ``ctx.inbox`` each round. Once stopped, hands back
        what the call did and why it ended, ``"stopped"``, with what it knows that it waits
        for: it asks no function to say why, and does not say that the nets are at rest
        (``RunSummary``).

        Unlike ``run_to_completion`` it does **not** stop when nothing can fire: it waits,
        blocked, with no polling, until a transition function returns, input arrives in
        ``ctx.inbox``, ``ctx.stop`` is set, a real-time limit passes, or the net's clock
        reads the next due instant of a timed transition (a clock that stands still reads
        it only when advanced, and the run is idle meanwhile), or anything changes in the
        net's tree, by the program's own call too. A round that changed
        anything is followed by the next at once (after one turn of the event loop), so a
        net that never rests runs as fast as the machine allows.

        ``pace``, in seconds, a number above 0 or ``None`` (the default, none), is the
        least time from the start of one round to the start of the next: it slows the
        rounds and never changes their order, and a stop ends its wait. An observer of
        the net is called at every change, on the run's thread, so a slow one slows the
        run too.

        Cancellation behaves as on ``run_to_completion``. A stop, and an error, a failed
        firing included, let the firings in flight land first, each by its own
        real-time limit at the latest, as on ``run``; a firing that fails in the
        tree as the run goes, or as a stop lands what is in flight, is raised, as on
        ``run``, and so is a key that fails as the run changes a net a token carries.

        ``ctx.error_after_n_firings`` applies here too: an idle net past the fuse waits
        (nothing is about to launch), but the moment a firing is about to launch,
        ``TooManyFiringsError`` is raised out of this call with the summary attached.
        """
        EncapsulatedNets.ensure_not_driven(ctx.net, "a run")
        pace = _checked_pace(pace)
        previous, tallied = FiringCounts.by_transition(ctx.net), _tally(ctx)
        change = ctx._change = _Change(threading.get_ident())
        at = _CHANGE.set(change)
        try:
            if ctx.mode is ExecutionMode.CONCURRENT:
                await Runner._concurrent_rounds(ctx, ends=False, pace=pace)
            else:
                await Runner._sequential_rounds(ctx, ends=False, pace=pace)
        except BaseException as error:
            if isinstance(error, TooManyFiringsError):
                error.summary = _summarise(ctx, previous, tallied, quiesced=False)
            _CHANGE.reset(at)
            ctx._change = None
            _KeptKeys.ended(change, error)
            raise
        _CHANGE.reset(at)
        ctx._change = None
        if change.carriers or change.failures:
            _KeptKeys.ended(change, None)
        change.whole = True
        reasons, waits_for = _without_asking(ctx.net, "stopped")
        return _summarise(ctx, previous, tallied, False, None, reasons, waits_for)

    @staticmethod
    async def _sequential_rounds(
        ctx: RunContext, *, ends: bool, stop_after_n_firings: Optional[int] = None, pace: Optional[float] = None,
        until: Optional[int] = None,
    ) -> _Ended:
        """A run that fires one transition at a time, by rounds. A round first ends
        the run on a failure told in its tree (``_ends_on_a_failure``), as it does
        after each landing and each wait; then lands what has returned, and fails what
        is out of time, in every net of the tree the net is in, from the outermost
        down (``_land_returned`` with ``first``), before it reads its thread limit;
        then takes the input that has arrived, landing each inline firing a command
        launches before the next command (``_take_input``); then launches the tries due in every net of that tree, the
        earliest due first, and those that come due as an inline one of them runs, until
        none is due (``_launch_due``); then, when
        nothing of the net is in flight, nor anything the run launched inside it, and the limit is not reached
        (``_launches_left``, the input's launches counted; once it is, the run carries on
        what is under way and ends, ``_at_its_limit``) and no firing around the net
        holds it (``_net_held``), makes one deep step
        (``NetOperations.fire`` naming none); then lands what has returned in the net and
        the nets inside it, whoever launched it, and then launches the tries due
        (``_land_returned``), and waits for every firing of the net in flight, its own
        and those the program or a ``Fire`` launched, and for each one in flight that the run
        launched in a net inside, a later try included, landing what returns meanwhile
        there and inside, and launching each try as it comes due.

        A round that took input, launched or landed anything is followed by the next at
        once (``_between_rounds``), unless the run ``ends``, the round launched nothing
        and nothing changed after its choice, and a round more would launch nothing
        (``_ends_with_its_round``). Otherwise a run that ``ends`` ends with nothing in
        flight in its net or a net inside it, unless a firing holds its net and keeps
        something there from launching (``_kept_back``), when it waits to be let go of, or
        a round that changed nothing but a hold its choice ended goes on to what that lets launch, or one goes on to what
        came due as it looked (``_a_round_more``), once, and else waits, blocked, for a
        transition
        function there to return, its limit or deadline, input or, for a run that does
        not end, a stop (``_wait_for_a_change``). Returns what it ended with
        (``_Ended``): whether the net quiesced, and why not when nothing could fire though a transition is enabled
        (``Waits.at_rest``): False if ``stop_after_n_firings`` ended the call first (work
        may remain), naming what was due by ``until`` where a clock that moves reads that
        once what was in flight has landed (``_at_until``); or with the reason."""
        net = ctx.net
        maps = _prepare(net)
        threads = None if ctx.threads is None else ThreadLimits.checked_limit(ctx.threads)
        held: list[Command] = []
        at_start = ctx.n_launched
        fuse = _fuse(ctx)
        watch = _watching(ctx, until)
        not_past = None if until is None else _goes_on(ctx)
        went_on = False  # the round before went on for what a round more would launch (``_a_round_more``)
        begins = True
        inside: list[Firing] = []  # the firings the run launched in the nets inside, until each has ended
        try:
            while True:
                _ends_on_a_failure(ctx)
                if not ends and _stopped(ctx):
                    return False, None, (), ()
                if _launches_left(ctx, stop_after_n_firings, at_start) == 0:
                    return await _at_its_limit(ctx, maps, threads, until)
                last = _until_reached(net, until)
                clock = net._clock
                started = clock.source.elapsed()
                ctx._looked_at = ClockStates.reading(clock)
                begun: list[Net] = []  # the nets whose choice the round begins, whose answers its end reads
                ctx._over = last and until is not None and Flights.returned_after(net, until)
                landed = await _land_returned(ctx, first=True, begins=begins)
                begins = False
                if ctx._over:
                    return await _at_until(
                        ctx, maps, _launches_left(ctx, stop_after_n_firings, at_start) == 0, [],
                    )
                goes_on = None if last else not_past
                # The last round's launch phase, however late it begins, launches what was due by then.
                due_by = until if last else None
                ctx.thread_limit = Launching.thread_limit(net, threads)
                may_try = goes_on if due_by is None else _was_due_by(due_by)
                took = _take_input(ctx, held, stop_after_n_firings, at_start, may_try)
                waiting_on = _abandoned_waited_for(ctx, stop_after_n_firings, at_start)
                ctx._inside = net._inside is not None
                if not waiting_on:
                    took += _launch_due(ctx, may_try, until_none_due=True)
                fired = chose = False
                net_held = ctx._inside and _net_held(net)
                inside = [each for each in inside if not each.ended]
                if not waiting_on and not net_held and not Flights.in_flight(net) \
                        and not (inside and Flights.flying_inside(net, inside)) and (goes_on is None or goes_on()) \
                        and _launches_left(ctx, stop_after_n_firings, at_start) != 0:
                    chose = True
                    found = await Launching.choice(
                        net, ctx.thread_limit, before_launch=fuse, begun=begun, goes_on=not_past, due_by=due_by,
                        in_a_run=True,
                    )
                    if found is not None:
                        fired = True
                        if isinstance(found, Firing):
                            # A firing inside a net within it, counted as it moved (``_counted``).
                            if not found.ended:
                                inside.append(found)
                            if until is not None and (found.ended or found.between_tries):
                                _held_past(ctx)  # its inline function ran
                            _ends_on_a_failure(ctx)
                        elif found.observer_error is not None:
                            raise found.observer_error
                after = await _land_returned(ctx)
                landed += after
                while _started(net) or inside and Flights.flying_inside(net, inside):
                    _ends_on_a_failure(ctx)
                    index = net._index
                    if ctx._inside or index is None or index.holds_nets or index.tries_again:  # else no try can come due
                        # A try that comes due meanwhile launches, one of a firing that holds the net too.
                        await _wait_for_a_change(ctx, held, stoppable=False, net_held=net_held, chooses=False)
                        net_held = ctx._inside and _net_held(net)
                        ctx._looked_at = ClockStates.reading(clock)
                    else:
                        await Flights.until_any_returns_or_starts(net, _started_in_tree(net))
                    after += await _land_returned(ctx)
                    landed += 1  # what came due as it waited is looked at next, whoever landed what it waited for
                if after and until is not None:
                    _held_past(ctx)
                _ends_on_a_failure(ctx)
                if last or ctx._over:
                    return await _at_until(
                        ctx, maps, _launches_left(ctx, stop_after_n_firings, at_start) == 0, begun if last else [],
                    )
                going_on = False
                if not took and not fired and not landed:
                    if ends and not _started_in_tree(net) and not waiting_on and not (
                        net_held and _kept_back(ctx) and not _rests_though_held(ctx)
                    ):
                        index = net._index
                        read = chose and not went_on and (
                            (not KeptAnswers.quiet(net)
                             or KeptAnswers.tree(net).between and not ClockStates.stands_still(net._clock))
                            if index is None or index.holds_nets
                            else (bool(index.timings) or index.tries_again) and not ClockStates.stands_still(net._clock)
                        )
                        going_on = read and _a_round_more(ctx, begun)
                        if not going_on:
                            ended = await _at_rest(ctx, held, maps, until, begun, read or net_held)
                            if ended is not None:
                                return ended
                    else:
                        await _wait_for_a_change(
                            ctx, held, stoppable=not ends, at=_until_wake(net, until), returns=waiting_on,
                            net_held=net_held,
                        )
                elif ends and chose and not fired and not after and _ends_with_its_round(ctx, held):
                    ended = await _at_rest(ctx, held, maps, until, begun)
                    if ended is not None:
                        return ended
                went_on = going_on
                await _between_rounds(ctx, started, pace, stoppable=not ends)
        finally:
            try:
                await _end_run(ctx, sys.exception())
            finally:
                ctx.thread_limit = None
                _give_back(ctx, held)
                _unwatching(ctx, net, watch)

    @staticmethod
    async def _concurrent_rounds(
        ctx: RunContext, *, ends: bool, stop_after_n_firings: Optional[int] = None, pace: Optional[float] = None,
        until: Optional[int] = None,
    ) -> _Ended:
        """A concurrent run, by rounds. One round, in this order: end the run on a
        failure told in its tree (``_ends_on_a_failure``), as it does again after each
        landing and before a wait; land what has
        returned, and fail what is out of time, in every net of the tree the net is in,
        from the outermost down (``_land_returned`` with ``first``), before it reads its
        thread limit; take the input that has arrived (a ``Fire`` launches here, and an
        inline firing lands before the next command, ``_take_input``); the
        launch phase, the tries due in every net of that tree, the earliest due
        first (``_launch_due``), then, unless a firing around the net holds it
        (``_net_held``), new firings in the net and every net inside it where the run
        fires, a maximal step of each in its turn, until nothing more launches
        (``_launch_new``); the land phase, every firing in
        the net and the nets inside it whose transition function has returned, whoever
        launched it, landed net by net, each net's in the order launched, those out of
        time failed, and then the tries due
        launched, first those due at once of the inline firings it landed
        (``_land_returned``), without waiting for a transition function. Between the first
        launch of a new firing and the last nothing lands and nothing fails: an inline
        transition function runs as it launches and lands, or fails, in the land phase, so
        a net that can always fire makes one move a round.

        A round that took input, launched or landed anything is followed by the next
        at once (``_between_rounds``), unless the run ``ends``, the round launched
        nothing and nothing changed after its launch phase, and a round more would
        launch nothing (``_ends_with_its_round``): one that only landed what had
        returned as it began is the last. Otherwise a run that ``ends`` ends when nothing
        is in flight in the net or a net inside it, unless a firing holds the net and
        keeps something there from launching (``_kept_back``), when it waits to be let go
        of, or a round that changed nothing but a hold its launch phase ended goes on to what that lets launch, or one goes
        on to what came due as it looked (``_a_round_more``), once, and else waits,
        blocked, until a
        transition function there returns, a real-time limit or deadline passes, input
        arrives, or, for a run that does not end, ``ctx.stop`` is set
        (``_wait_for_a_change``).

        Returns what it ended with (``_Ended``): whether the net quiesced, and why not when nothing could launch though
        a transition is enabled: False if ``stop_after_n_firings`` capped this call's
        launches (work may remain), or with the reason (``Waits.at_rest``). In-flight
        firings always finish and deposit before returning. Every launch in the tree
        while the run goes counts against ``stop_after_n_firings``, whoever made it
        (``_launches_left``). The thread limit
        (``ctx.threads``, ``ctx.thread_limit``) bounds every launch, inner ones included,
        and counts every transition function on a thread in the tree the net is in,
        whoever launched its firing (``ThreadLimits``)."""
        net = ctx.net
        maps = _prepare(net)
        threads = None if ctx.threads is None else ThreadLimits.checked_limit(ctx.threads)
        held: list[Command] = []
        at_start = ctx.n_launched
        fuse = _fuse(ctx)
        watch = _watching(ctx, until)
        not_past = None if until is None else _goes_on(ctx)
        went_on = False  # the round before went on for what a round more would launch (``_a_round_more``)
        begins = True
        try:
            while True:
                _ends_on_a_failure(ctx)
                if not ends and _stopped(ctx):
                    return False, None, (), ()
                last = _until_reached(net, until)
                clock = net._clock
                started = clock.source.elapsed()
                ctx._looked_at = ClockStates.reading(clock)
                begun: list[Net] = []  # the nets whose choice the round begins, whose answers its end reads
                ctx._over = last and until is not None and Flights.returned_after(net, until)
                first = await _land_returned(ctx, first=True, begins=begins)
                begins = False
                if ctx._over:
                    return await _at_until(
                        ctx, maps, _launches_left(ctx, stop_after_n_firings, at_start) == 0, [],
                    )
                goes_on = None if last else not_past
                # The last round's launch phase, however late it begins, launches what was due by then.
                due_by = until if last else None
                ctx.thread_limit = Launching.thread_limit(net, threads)
                may_try = goes_on if due_by is None else _was_due_by(due_by)
                took = _take_input(ctx, held, stop_after_n_firings, at_start, may_try)

                # The launch phase, once the input's launches are counted.
                chosen = 0
                chose = False
                waiting_on = _abandoned_waited_for(ctx, stop_after_n_firings, at_start)
                ctx._inside = net._inside is not None
                if not waiting_on:
                    took += _launch_due(ctx, may_try)  # the tries due first, before anything new is chosen
                net_held = ctx._inside and _net_held(net)
                if not waiting_on and not net_held and (goes_on is None or goes_on()) \
                        and _launches_left(ctx, stop_after_n_firings, at_start) != 0:
                    chose = True
                    chosen = _launch_new(
                        ctx, begun, fuse, limit=stop_after_n_firings, at_start=at_start, goes_on=goes_on, due_by=due_by,
                    )
                    _ends_on_a_failure(ctx)  # a key of a token whose net a launch changed

                if until is not None and any(flight.transition.inline for flight in _started_in_tree(net)):
                    _held_past(ctx)  # an inline function ran in the launch phase

                # The land phase.
                after = await _land_returned(ctx)
                landed = first + after
                _ends_on_a_failure(ctx)
                if last or ctx._over:
                    return await _at_until(
                        ctx, maps, _launches_left(ctx, stop_after_n_firings, at_start) == 0, begun if last else [],
                    )

                going_on = False
                if not took and not chosen and not landed:
                    if ends and not _started_in_tree(net) and not waiting_on and not (
                        net_held and _launches_left(ctx, stop_after_n_firings, at_start) != 0 and _kept_back(ctx)
                        and not _rests_though_held(ctx)
                    ):
                        # The firing limit stopped the launches (work may remain), or
                        # nothing can launch: the net quiesced, unless a transition is
                        # enabled and every token it fits is in use.
                        if _launches_left(ctx, stop_after_n_firings, at_start) == 0:
                            return False, None, (), ()
                        index = net._index
                        read = chose and not went_on and (
                            (not KeptAnswers.quiet(net)
                             or KeptAnswers.tree(net).between and not ClockStates.stands_still(net._clock))
                            if index is None or index.holds_nets
                            else (bool(index.timings) or index.tries_again) and not ClockStates.stands_still(net._clock)
                        )
                        going_on = read and _a_round_more(ctx, begun)
                        if not going_on:
                            ended = await _at_rest(ctx, held, maps, until, begun, read or net_held)
                            if ended is not None:
                                return ended
                    else:
                        await _wait_for_a_change(
                            ctx, held, stoppable=not ends, at=_until_wake(net, until), returns=waiting_on,
                            net_held=net_held, chooses=_launches_left(ctx, stop_after_n_firings, at_start) != 0,
                        )
                elif ends and chose and not chosen and not after and _ends_with_its_round(ctx, held):
                    ended = await _at_rest(ctx, held, maps, until, begun)
                    if ended is not None:
                        return ended
                went_on = going_on
                await _between_rounds(ctx, started, pace, stoppable=not ends)
        finally:
            # Orphan no firing in flight: on an error, a failed firing's included,
            # and on a stop, the firings in flight land first; on a cancellation they
            # are cancelled. One in a net an abandoned function keeps is left to the
            # first call that lands once that has returned.
            try:
                await _end_run(ctx, sys.exception())
            finally:
                ctx.thread_limit = None
                _give_back(ctx, held)
                _unwatching(ctx, net, watch)
