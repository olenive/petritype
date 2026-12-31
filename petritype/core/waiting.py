"""What a net waits for, as one typed answer (``Waiting``): ``NetOperations.waiting``
at any time, and ``RunSummary.waiting`` for a run that ended short of quiescence; and
everything that a run which ended waits for (``WaitedFor``), as ``RunSummary.waits_for``.

Each kind is a frozen value, as ``TransitionStatus`` and ``Outranker`` are, so that a program
reads the kind, the instant and the names from fields and never from the sentence,
``words``, which is for people. ``Waiting`` is their union, told apart by ``kind``.
"""

import datetime
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Any, Callable, Iterable, Iterator, Literal, Optional, Union, cast

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

from petritype.core.clock import ClockStates
from petritype.core.events import PathStep, PlaceKey, Port
from petritype.core.net_components import (
    AbandonedFunction, AbandonedFunctions, Containment, EncapsulatedNets, Firable, FiringTokenIds, HeldTokens, KeptAnswerError, KeptAnswers, Net, NestedNets,
    NetOperations, NetTimeDeadlines, Offer, Outranker, Retries, ThreadLimit, ThreadLimits, TimedTransitions, Transition, WaitingHolder, WaitingToken,
    WholeSubnets, Within, _AmountArcs, _InUse, _Next, _Refusals, _WAITING_SAID,
)

if TYPE_CHECKING:
    from petritype.core.firings import _Flight


class WaitingAmount(BaseModel):
    """The amount a transition that waits for a read to end would take: ``place``, the
    quantitative place, named as a ``WaitingToken``'s is, and ``amount``, how much. A frozen
    value."""

    model_config = ConfigDict(frozen=True)

    place: Union[str, Port]
    amount: Union[StrictInt, StrictFloat]


class ClockWaiting(BaseModel):
    """The net waits for the clock: nothing can launch, nothing is in flight, and
    something a run wakes for is due later, the first of them (``kind`` ``"clock"``).
    ``at``, the instant, on the tree's clock; ``what``, what is due then: ``"fire"``, a
    timed transition enabled and not yet due; ``"recheck"``, a transition that reads
    external state is asked again, where that comes sooner; ``"try"``, a firing's next
    try; ``"deadline"``, a firing's net-time deadline. ``transition``, whose it is;
    ``firing``, the firing's id for a try or a deadline; ``path``, the way from the net
    asked down to its net, empty too where a run of a net inside another ended at something
    due outside that net, whose net ``words`` name; ``switched_off``, true for the deadline of a firing between
    tries whose transition is switched off. ``at`` at or before the clock's reading
    marks a run given an instant, on either clock, that ended at something due it
    could not bring about, or something that waits in a net a firing holds, whatever is
    in flight: ``holder`` is then that firing (``WaitingHolder``), the first listed.
    ``words`` says it for people: what is due at a later instant, and what has been due
    since one at or before the reading, and who holds its net."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["clock"] = "clock"
    words: str
    at: datetime.datetime
    what: Literal["fire", "recheck", "try", "deadline"]
    transition: str
    firing: Optional[int] = None
    path: tuple[PathStep, ...] = ()
    switched_off: bool = False
    holder: Optional[WaitingHolder] = None


class LaunchWaiting(BaseModel):
    """A firing reserved waits for its launch from outside (``kind`` ``"launch"``):
    ``firing``, its id, ``transition`` and ``path``, the way from the net asked down to
    its net, the first reserved in the order the tree is walked whose cancel was not
    asked, since one asked to end never launches; ``clock``, what the net
    waits for on the clock beside it, where it does (``ClockWaiting``), which a
    run on a clock that moves sleeps for though the firing stays reserved. ``words``
    says it for people."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["launch"] = "launch"
    words: str
    firing: int
    transition: str
    path: tuple[PathStep, ...] = ()
    clock: Optional[ClockWaiting] = None


class ThreadWaiting(BaseModel):
    """All that would launch waits for a thread that a firing in a net around the net
    asked, or in one beside it, has (``kind`` ``"thread"``): it launches in a call once
    that firing has landed, or failed. ``transition``, whose launch it is, the one a run
    comes to first, and ``path``, the way from the net asked down to its net; ``firing``,
    the firing's id for a due try; ``holder``, the first firing that has a thread, in the
    order the tree is walked (``WaitingHolder``), its net named in ``words``, which say
    it for people."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["thread"] = "thread"
    words: str
    transition: str
    path: tuple[PathStep, ...] = ()
    firing: Optional[int] = None
    holder: WaitingHolder


class SwitchWaiting(BaseModel):
    """A firing between tries waits for its transition to be switched on, and has no
    deadline that comes first (``kind`` ``"switch"``): ``firing``, ``transition`` and
    ``path``, the way from the net asked down to its net. ``words`` says it for
    people."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["switch"] = "switch"
    words: str
    firing: int
    transition: str
    path: tuple[PathStep, ...] = ()


class FreeTokenWaiting(BaseModel):
    """An enabled transition waits for a free token: every binding it has fits a
    token in use (``kind`` ``"free_token"``). ``transition`` and ``path``, the way from
    the net asked down to its net; ``token``, the first token in use, in its net
    (``WaitingToken``); ``use``, what the transition would do with it: ``"take"``,
    ``"read"``, ``"handed"``, have its filter over all handed it, or ``"at_place"``,
    none of those, another token at one of its places whose use changes what its
    filter answers; ``holder``, the firing that holds it (``WaitingHolder``). ``words``
    says it for people, with why and when to fire again.

    Where the transition would take an amount, and what other firings read of it leaves too
    little, ``token`` is ``None`` and ``amount`` is what it would take (``WaitingAmount``);
    ``holder`` is the firing that reads the most, the lowest id of several.

    Where the transition waits for a subnet (``WholeSubnets``), ``token`` names the subnet place alone. ``use`` is
    ``"read"`` where it would read the whole subnet: ``holder`` is then the firing in flight there, or the one that takes from
    a port of the subnet or puts into one. It is ``"change"`` where it would do that itself, and
    ``holder`` is the firing that reads the subnet, or whose abandoned function still does."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["free_token"] = "free_token"
    words: str
    transition: str
    path: tuple[PathStep, ...] = ()
    if TYPE_CHECKING:
        # Nearly always a ``WaitingToken``, and ``None`` only where ``amount`` is given: a
        # type checker does not ask a program for that case.
        token: Any = None
    else:
        token: Optional[WaitingToken] = None
    amount: Optional[WaitingAmount] = None
    use: Literal["take", "read", "handed", "at_place", "change"]
    holder: WaitingHolder


class HeldWaiting(BaseModel):
    """A net has something enabled, at any depth, or, asked itself, a firing reserved whose
    cancel was not asked, and is held still by a firing, so that
    nothing launches there until that firing lands or fails, or its abandoned function
    returns (``kind`` ``"held"``). Either the net asked itself, and it is then the first
    kind: ``token`` ``None``, ``path`` empty, and ``holder``, the first listed of the
    firings around it that hold it, with a token it is carried by, at any depth, or at a
    port. Or, the last kind, a net a token carries: ``path``, the way from the net asked
    down to the net the token rests in; ``token``, the token there (``WaitingToken``);
    ``holder``, the firing that holds it (``WaitingHolder``), which reads it or whose
    abandoned function keeps it. So for a subnet that a firing read whole and its abandoned function
    keeps: ``token`` then names the subnet place alone. ``words`` says it for people."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["held"] = "held"
    words: str
    path: tuple[PathStep, ...] = ()
    token: Optional[WaitingToken] = None
    holder: WaitingHolder


# What a net waits for: one of the kinds, told apart by ``kind``.
Waiting = Annotated[
    Union[LaunchWaiting, ThreadWaiting, ClockWaiting, SwitchWaiting, FreeTokenWaiting, HeldWaiting],
    Field(discriminator="kind"),
]


# Why a run ended (``RunSummary.ended_because``), in the order of ``rules/firing.md`` 36.
EndReason = Literal["instant_reached", "stopped", "launch_limit_reached", "waiting", "horizon_reached", "at_rest"]


class HeldBackBy(BaseModel):
    """One thing that holds back what a run waits for (``WaitedFor.held_back_by``), told
    apart by ``kind``:

    - ``"held_net"``: ``holder``, the first firing that holds the net it is in, by a token
      that carries the net or at a port, so that nothing launches there;
    - ``"token"``: ``holder``, the firing that uses the ``token``, or what is read of the
      ``amount``, that the transition would ``use`` so, as ``FreeTokenWaiting`` has them;
    - ``"thread"``: ``holder``, the first firing that has a thread;
    - ``"not_fired_here"``: the run launches nothing new in the net it is in, and ``why``:
      ``"around"``, a net around the run's net or beside it; ``"driven"``, a driven net or one
      inside it; ``"held_still"``, a net held still for a transition that waits;
    - ``"outranked"``: ``outranker``, of higher priority;
    - ``"abandoned_function"``: ``holder``, the firing whose function, abandoned, has not
      returned, so that nothing launches in the tree;
    - ``"switched_off"``: its transition is switched off.

    ``next_try_at`` is the instant at which a ``holder`` between tries is tried again. A
    ``holder``'s ``path`` is the way from the outermost net down. A frozen value."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["held_net", "token", "thread", "not_fired_here", "outranked", "abandoned_function", "switched_off"]
    holder: Optional[WaitingHolder] = None
    next_try_at: Optional[datetime.datetime] = None
    why: Optional[Literal["around", "driven", "held_still"]] = None
    outranker: Optional[Outranker] = None
    token: Optional[WaitingToken] = None
    amount: Optional[WaitingAmount] = None
    use: Optional[Literal["take", "read", "handed", "at_place", "change"]] = None


class WaitedFor(BaseModel):
    """One thing that a run which ended waits for (``RunSummary.waits_for``). ``kind`` is
    that of a waiting answer (``Waiting``), ``"clock"``, ``"launch"``, ``"thread"``,
    ``"switch"``, ``"free_token"`` or ``"held"``, or one of two more: ``"abandoned_function"``,
    one that has not returned, and ``"in_flight"``, a firing in flight in a net that a firing
    or an abandoned function holds, so that it cannot land.

    ``path`` is the way from the outermost net down to the net it is in, whichever net the
    run was asked of: for ``"held"`` the net that is held. ``transition`` and ``firing``, its
    id, where it has them. ``at``, its instant where it has one: it is then of kind
    ``"clock"``, whatever holds it back, and ``what`` is as in ``ClockWaiting``.
    ``held_back_by`` is everything the run knows to hold it back (``HeldBackBy``). ``words``
    says the thing for people. A frozen value."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["clock", "launch", "thread", "switch", "free_token", "held", "abandoned_function", "in_flight"]
    words: str
    path: tuple[PathStep, ...] = ()
    transition: Optional[str] = None
    firing: Optional[int] = None
    at: Optional[datetime.datetime] = None
    what: Optional[Literal["fire", "recheck", "try", "deadline"]] = None
    held_back_by: tuple[HeldBackBy, ...] = ()

# What is due, as ``ClockWaiting.what`` names it, by the library's own name (``_Next``).
_WHAT = {"due": "fire", "recheck": "recheck", "try": "try", "deadline": "deadline"}


class Waits:
    """Functions that work out what a net waits for (``Waiting``): ``held``, naming the
    firing that holds the net asked itself, where one does and something in it is enabled,
    or a firing reserved there waits for its launch (``held_itself``), since nothing
    launches there until that firing lets go; else the first of these that holds:

    1. ``launch``: a firing reserved whose cancel was not asked, here or in a net
       inside, the first in the order the tree is walked, waits for its launch;
    2. ``thread``: nothing is in flight in the tree and all that would launch waits for
       a thread that a firing outside it, in a net around, has; but what was due by a
       run's instant or waits in a net held, ``clock``, goes before it;
    3. ``clock``: something is due in a net a firing holds, which waits until it lets go
       (``due_and_held``); or nothing is in flight in the tree and something a run wakes
       for is due later (``TimedTransitions.earliest``), or a recheck in a net a deep step
       enters comes sooner; of things due at one instant, the one a run does first;
    4. ``switch``: a firing between tries whose transition is switched off;
    5. ``free_token``: a transition kept enabled, here or in a net a deep step enters,
       that cannot launch for a token in use or an amount being read
       (``HeldTokens.in_use``);
    6. ``held``: a net in a token a firing of the net it rests in holds, which a deep step
       does not enter, has something enabled.

    An enabled transition that cannot launch has a token in use: its one working out
    finds it enabled only by counting such tokens (``EnablingDegrees._oldest``).

    Each says where it is, from the net asked down, and its words end so, innermost
    first: ``" (in the net 'cabin' of token 1 of place 'Depot')"``, ``" (in the net
    of token 1 of place 'Tills')"`` for a token that is itself a net, ``" (in the net
    of the subnet place 'Desk')"``. A net the words name otherwise, one a token in use
    carries or one across a port, is named by ``name``: as the library's messages name
    it, ``net 'Cabin'`` or ``net '#7'``, unless a caller names nets otherwise (the
    protocol runner, by its nested id)."""

    @staticmethod
    def now(
        net: Net, begun: Iterable[Net] = (), name: Callable[[Net], str] = _Refusals.library_name,
        around: Optional[list[Net]] = None,
    ) -> Optional[Waiting]:
        """``NetOperations.waiting``: ``None`` where a run that went on would launch
        something (``would_launch``), as a run's end reads it, unless all of it waits for
        a thread a net around has (``thread``), or where that reading
        meets an error, which a step meets rather than waits; else the first kind that
        holds (``first``). A net itself held launches nothing, so it is never answered
        ``None`` for what would launch were it let go (``held_itself``). One reading of the
        tree (``begin``), but for the nets in ``begun``, whose reading a caller began already. ``around`` is as for ``thread``."""
        Waits.begin(net, begun)
        try:
            held = bool(Waits.held_kinds(net))
            if (not held or Waits.due_and_held(net) is None) \
                    and Waits.would_launch(net) and not held and Waits.thread(net) is None:
                return None
        except KeptAnswerError:
            raise
        except Exception:
            return None
        return Waits.first(net, name=name, around=around)

    @staticmethod
    def at_rest(
        net: Net, maps: Optional[tuple[dict, dict, dict]] = None, stuck: Optional[_Next] = None,
        begun: Iterable[Net] = (), name: Callable[[Net], str] = _Refusals.library_name,
    ) -> Optional[Waiting]:
        """What a run that ends with nothing to launch and nothing in flight in its tree
        waits for (``first``), in the piece of work of the round that launched nothing:
        ``begun`` are the nets whose choice that round began, whose answers stand, and
        every other net of the tree begins a reading (``begin``). ``stuck``, something
        due at or before the clock's reading that a run given an instant could not
        bring about (``KeptAnswers.due``), is the clock's answer then. ``maps`` are the net's
        (``NetOperations.maps``), when the caller has them."""
        Waits.begin(net, begun)
        return Waits.first(net, maps, stuck, name)

    @staticmethod
    def begin(net: Net, begun: Iterable[Net] = ()) -> None:
        """Begin a reading of ``net`` and of every net inside it, at any depth
        (``KeptAnswers._every``), but those in ``begun``, whose reading or choice a
        caller began already, and those that a look at one of the library's keys asked in the
        same piece of work (``Net._piece``), so that it asks them nothing again."""
        started = list(begun)
        first = started[0].__pydantic_private__ if started else None
        piece = None if first is None else first["_piece"]
        skip = {id(each) for each in started}
        for each in KeptAnswers._every(net):
            if id(each) not in skip and (piece is None or (each.__pydantic_private__ or {})["_piece"] != piece):
                KeptAnswers.begin(each, piece=piece)

    @staticmethod
    def first(
        net: Net, maps: Optional[tuple[dict, dict, dict]] = None, stuck: Optional[_Next] = None,
        name: Callable[[Net], str] = _Refusals.library_name, around: Optional[list[Net]] = None, asks: bool = True,
    ) -> Optional[Waiting]:
        """The first kind that holds (``Waits``), in a reading begun already; ``stuck``,
        which a holder of ``net`` itself goes before where it answers (``held_itself``), is as
        for ``at_rest``, and else what waits, due, in a net a firing holds
        (``due_and_held``); ``around`` is as for ``thread``, and has the net of the firing
        that holds ``net``, where the answer names one, appended (``clock``, ``held_itself``).
        With ``asks`` off, which only a caller that gives ``stuck`` turns off, no function is
        asked whether something in a held net is enabled."""
        inside, tree = net._inside is not None, KeptAnswers.tree(net)
        if inside and asks:
            held = Waits.held_itself(net, name, around)
            if held is not None:
                return held
        if stuck is None and (inside or tree.timed or tree.between or tree.in_flight or tree.reserved):
            stuck = Waits.due_and_held(net)
        clock = Waits.clock(net, tree.in_flight, stuck, name, around)
        reserved = Waits.reserved(net)
        if reserved is not None:
            return Waits.launch(net, reserved, clock)
        thread = Waits.thread(net, name, around) if stuck is None and inside else None
        if thread is not None:
            return thread
        if clock is not None:
            return clock
        switch = Waits.switch(net)
        if switch is not None:
            return switch
        free = Waits.tokens(net, maps, (), name)
        if free is not None:
            return free
        return Waits.held(net, ())

    @staticmethod
    def would_launch(
        net: Net, thread_limit: Optional[ThreadLimit] = None,
        waiting: Optional[list[tuple[Net, Transition, Optional[int], int]]] = None, every: bool = False,
    ) -> bool:
        """Whether a run on ``net`` that went on would launch, or reserve, something
        more: what a run reads before it ends without a round more, in a reading begun
        already (``begin``), asking nothing again that its round asked. It counts:

        - a transition the choice of a net the run fires in would offer, ``net`` and
          the nets its deep step enters (``NestedNets.members``): priority and the
          order timed transitions came due counted, a timed transition due by the
          clock's reading included (``Firable._offer``);
        - a net held still by a transition that waits, as the next step of the net
          around would hold it (``Firable._holding``): a hold that step ends is
          counted as ended, though a turn before it would still find it;
        - a try due by the clock's reading in any net of the tree, driven
          ones included, but where its net is held still or the try
          fails as it would launch (``Flights.launch_due_in``).

        A guard, a filter, a priority or a timing that raises raises here, as the
        round would meet it. A function abandoned in the tree, which refuses a launch
        where it is tried, is not asked, nor is the thread limit but where
        ``thread_limit`` is given. ``waiting``, given, has
        appended each launch that ``thread_limit`` alone keeps back: its net and
        transition, and for a try its firing's id and the instant it was due, else
        ``None`` and 0: with ``every``, each of them though something would launch, else those
        met before it."""
        from petritype.core.firings import Flights
        holds: dict[int, dict[str, frozenset[int]]] = {}  # by a net the run fires in, what its next step holds still
        launches = False
        stack = [net]
        while stack:
            current = stack.pop()
            if Firable.holding_it(current, holds) is not None:
                continue
            offer = Firable._offer(current, NetOperations.maps(current), thread_limit=thread_limit, held_still=False)
            if offer.offered:
                if not every:
                    return True
                launches = True
            if waiting is not None:
                waiting.extend((current, transition, None, 0) for transition in offer.waiting_for_thread)
            holds[id(current)] = Firable._hold(current, offer, record=False)
            if NestedNets.any_nested(current):
                stack.extend(
                    member.net for member in reversed(NestedNets.members(current)) if not KeptAnswers.quiet(member.net)
                )
        for each in Flights.tree(net):
            reading = ClockStates.reading(each._clock)
            due = [
                (each, flight.transition, flight.handle.id, at) for flight in Flights._waiting_for_a_try(each)
                if (at := Retries.due_at(each, flight)) is not None and at <= reading
                and flight.firing_ids.wait_failure is None and not NetTimeDeadlines.passed(flight.firing_ids)
            ]
            if due and not (
                Firable.holding_it(each, holds) is not None or EncapsulatedNets.held_at_a_port(each) is not None
                or HeldTokens.held_still(each) is not None
            ):
                fits = [each for each in due if ThreadLimits.fits_function(thread_limit, each[1])]
                if fits and not every:
                    return True
                launches = launches or bool(fits)
                if waiting is not None:
                    waiting.extend(each for each in due if each not in fits)
        return launches

    @staticmethod
    def _threads_elsewhere(net: Net) -> Optional[ThreadLimit]:
        """The thread limit in force in the tree ``net`` is in, as a round more on ``net``
        would judge by it, with nothing in flight in ``net`` or inside it and no abandoned
        function running: the threads in use are those of the firings elsewhere in the
        tree, but for one whose function has returned, which the round lands first unless
        its net is held (``HeldTokens.lands_nothing``).
        ``None`` where none is."""
        if Containment.around(net) is None:
            return None
        found = ThreadLimits.of_net(net)
        held: dict[int, int] = {}
        for each in KeptAnswers.with_firings(Containment.outermost(net)):
            for flight in each._live.values():
                if flight.counted:
                    if flight.done is not None and not HeldTokens.lands_nothing(each):
                        found.refused = False
                    else:
                        held[flight.transition.per_thread] = held.get(flight.transition.per_thread, 0) + 1
        found.in_flight = held
        return found if held else None

    @staticmethod
    def due_by(net: Net, at: int, launches: bool, asks: bool = True) -> Optional[_Next]:
        """The first thing due at or before ``at``, a run's instant, that has not launched
        (``KeptAnswers.due``), in a reading begun already (``begin``), whether or not a
        round more would launch it; ``None`` where nothing is. With ``launches``, a round
        more launching something, no recheck, which that round would make; with ``asks`` off, no
        function is asked."""
        found = KeptAnswers.due(net, in_flight=False, rechecks=not launches, asks=asks)
        return found if found is not None and found.at <= at else None

    # --- the kinds ---

    @staticmethod
    def thread(
        net: Net, name: Callable[[Net], str] = _Refusals.library_name, around: Optional[list[Net]] = None,
    ) -> Optional[ThreadWaiting]:
        """The launch that waits for a thread, ``net`` a net inside another with nothing in
        flight in its tree, where every launch a round more would make waits for one that
        a firing outside it has (``_threads_elsewhere``): of the tries due, the one that
        launches first (``Flights.launch_due_in``), or else the first transition, the nets
        in the order the run comes to them, each net's in declaration order. ``None``
        where one would launch, where none is kept back, and while an abandoned function
        runs in the tree, which keeps back every one (``rules/firing.md`` 19). ``around``,
        given, has the net of the firing that has the thread appended, which no path from
        ``net`` leads to."""
        elsewhere = None if net._inside is None or KeptAnswers.tree(net).in_flight else Waits._threads_elsewhere(net)
        holder = None if elsewhere is None else Waits.thread_holder(net)
        if holder is None or not all(
            AbandonedFunctions._has_returned(record) for record in AbandonedFunctions.in_tree(net, sweep=False)
        ):
            return None
        kept_back: list[tuple[Net, Transition, Optional[int], int]] = []
        if Waits.would_launch(net, elsewhere, kept_back) or not kept_back:
            return None
        tries = [each for each in kept_back if each[2] is not None]
        where, transition, firing, _at = min(tries, key=lambda each: each[3]) if tries else kept_back[0]
        whose, has = holder
        path = Waits.path(net, where)
        if around is not None:
            around.append(whose)
        return ThreadWaiting(
            words=Waits.thread_words(transition.name, firing, whose, has, name, path), transition=transition.name, path=path,
            firing=firing,
            holder=WaitingHolder(
                firing=has.handle.id, transition=has.transition.name, path=None, state="in_flight",
                cancel_asked=has.cancel_asked,
            ),
        )

    @staticmethod
    def thread_words(
        transition: str, firing: Optional[int], whose: Net, has: "_Flight", name: Callable[[Net], str],
        path: tuple[PathStep, ...],
    ) -> str:
        """``transition``, at ``path``, or the next try of its firing ``firing``, waits for the
        thread that ``has``, a firing of ``whose``, has, in words."""
        what = f"transition {transition!r}" if firing is None else f"the next try of firing {firing} of transition {transition!r}"
        who = HeldTokens.holder_said(has.handle.id, has.transition.name, "has", "", "one", f" of {name(whose)}")
        return f"{what} waits for a thread: {who}{Containment.where(path)}"

    @staticmethod
    def thread_holder(net: Net) -> Optional[tuple[Net, "_Flight"]]:
        """The first firing of the tree ``net`` is in that has a thread, its function
        running still or its net held so that it cannot land, and its net, in the order the tree is walked, each net's in the
        order launched."""
        for each in KeptAnswers.with_firings(Containment.outermost(net)):
            for flight in each._live.values():
                if flight.counted and (flight.done is None or HeldTokens.lands_nothing(each)):
                    return each, flight
        return None

    @staticmethod
    def launch(net: Net, first: "_Flight", clock: Optional[ClockWaiting]) -> LaunchWaiting:
        """The firing reserved ``first``, in ``net`` or a net inside it (``reserved``), waits
        for its launch, ``clock`` beside it."""
        path = Waits.path(net, first.net)
        firing, transition = first.handle.id, first.transition.name
        return LaunchWaiting(
            words=f"firing {firing} of transition {transition!r} waits for a launch{Containment.where(path)}",
            firing=firing, transition=transition, path=path, clock=clock,
        )

    @staticmethod
    def reserved(net: Net) -> Optional["_Flight"]:
        """The first firing reserved in ``net``, or else in a net inside it, one whose
        token a firing took among them (``KeptAnswers.with_firings``), in the order
        the tree is walked, each net's in the order reserved, a firing between tries
        not among them, nor one whose cancel was asked, which never launches; ``None``
        where there is none."""
        from petritype.core.firings import Flights
        for each in KeptAnswers.with_firings(net):
            first = next((flight for flight in Flights.reserved(each) if not flight.cancel_asked), None)
            if first is not None:
                return first
        return None

    @staticmethod
    def clock(
        net: Net, in_flight: bool, stuck: Optional[_Next] = None,
        name: Callable[[Net], str] = _Refusals.library_name, around: Optional[list[Net]] = None,
    ) -> Optional[ClockWaiting]:
        """What ``net`` waits for on the clock, whatever is reserved: ``stuck`` where
        given; else, with nothing ``in_flight`` in its tree, what a run on a clock that moves
        wakes for first, the first thing due later than the clock's reading in the net
        or a net its deep step enters, a try or a deadline between tries in a driven
        net too (``TimedTransitions.earliest``), or a recheck in a net its step
        enters that comes sooner (``KeptAnswers.recheck_first``), which makes no net
        waiting on its own. ``None`` where nothing is. The words say what is due at an
        instant later than the clock's reading, and what has been due since one at or
        before it, and, where its net is held, the firing that holds it (``holder``), its
        net named by ``name`` and appended to ``around`` where that is a net around ``net``,
        which no path from ``net`` leads to. ``stuck`` may be in a net around ``net``, or beside
        it, for a run of ``net``, which goes by the whole tree: the words then name its net."""
        due = stuck
        reading = ClockStates.reading(net._clock)
        if due is None:
            if in_flight:
                return None
            found = TimedTransitions.earliest(net, after=reading, driven=True)
            if found is None:
                return None
            recheck = KeptAnswers.recheck_first(net, after=reading)
            due = recheck if recheck is not None and recheck.at < found.at else found
        return Waits.due(net, due, reading, name, around)

    @staticmethod
    def due(
        net: Net, due: _Next, reading: int, name: Callable[[Net], str] = _Refusals.library_name,
        around: Optional[list[Net]] = None,
    ) -> ClockWaiting:
        """What is ``due``, as ``net`` waits for it on the clock, which reads ``reading``
        (``clock``)."""
        path, of = Waits.path(net, due.net), ""
        if net._inside is not None and Waits.way_down(net, due.net) is None:
            path, of = (), f" of {name(due.net)}"
        transition = due.transition
        when = ClockStates.words(ClockStates.instant(due.at))
        past = due.at <= reading

        def said(what: str) -> str:
            return f"has been {what} since {when}" if past else f"is {what} at {when}"

        switched_off = False
        if due.kind == "due":
            words = f"transition {transition!r}{of} {said('due to fire')}"
        elif due.kind == "recheck":
            words = f"transition {transition!r}{of} {said('due to be asked again')}"
        elif due.kind == "try":
            words = f"the next try of firing {due.firing} of transition {transition!r}{of} {said('due')}"
        else:
            flight = due.net._live.get(due.firing) if due.firing is not None else None
            switched_off = flight is not None and flight.firing_ids.next_try_ms is not None \
                and transition in due.net.switched_off
            reaches = f"{'reached' if past else 'reaches'} its net_time_deadline at {when}"
            if switched_off:
                words = f"{Waits.switch_words(due.firing, transition, of)}, and {reaches}"
            else:
                words = f"firing {due.firing} of transition {transition!r}{of} {reaches}"
        holder = None
        if past and due.kind in Waits.held_kinds(due.net):
            holder, who = Waits.holder(net, due.net, name, around, reads=due.kind == "deadline")
            words = f"{words}, its net held by {who}"
        return ClockWaiting(
            words=f"waits for the clock: {words}{Containment.where(path)}", at=ClockStates.instant(due.at),
            what=_WHAT[due.kind], transition=transition, firing=due.firing, path=path, switched_off=switched_off,
            holder=holder,
        )

    @staticmethod
    def due_and_held(net: Net) -> Optional[_Next]:
        """The first thing due at or before the clock's reading that waits until a firing
        lets go of its net (``held_kinds``), ``net`` or a net inside it, whatever is in
        flight, the deadline of a firing in flight there among them, but not of one whose
        function returned in time; ``None`` where nothing does."""
        def in_time(due: _Next) -> bool:
            flight = due.net._live.get(due.firing) if due.kind == "deadline" and due.firing is not None else None
            return flight is not None and flight.done is not None and not NetTimeDeadlines._out_of_time(flight)

        found = min(
            (each for each in KeptAnswers.every_due(net, rechecks=False, kinds=Waits.held_kinds) if not in_time(each)),
            key=lambda each: each.at, default=None,
        )
        return found if found is not None and found.at <= ClockStates.reading(net._clock) else None

    @staticmethod
    def held_kinds(net: Net) -> frozenset[str]:
        """What, once due in ``net``, waits until the firing that holds the net lets go, as
        ``_Next.kind`` names it: a timed transition, a try, and the deadline of a firing
        between tries or in flight, where a firing or its abandoned function has the token that
        carries the net, or a net it is inside, or a firing reads whole a subnet it is or is inside; the first two alone where one has an arc
        on a port of a subnet it is or is inside, where a deadline fails its firing at
        the next call; nothing in a net none holds."""
        if net._inside is None:
            return frozenset()
        if HeldTokens.net_holds(net) or WholeSubnets.is_read(net):
            return frozenset(("due", "try", "deadline"))
        return frozenset() if EncapsulatedNets.held_at_a_port(net) is None else frozenset(("due", "try"))

    @staticmethod
    def first_holder(held: Net, reads: bool = False) -> tuple[Net, str, Optional[int], Optional[str], str, Optional["_Flight"]]:
        """The firing that holds ``held`` (``held_kinds``), the first in the order holders are
        listed, by a token, else the first at a port, which with ``reads`` reads the whole subnet: its net, its transition, its id, its
        state where it does not hold the net by being under way, how it was let go of, and the
        firing itself where it has not ended."""
        found = HeldTokens.net_holds(held)
        if found:
            firing_ids, transition, side = found[0].firing_ids, found[0].transition, found[0].side
            firing = firing_ids.firing
            state = None if found[0].took else "keeps" if HeldTokens.keeps(firing_ids) else "reads"
            flight = None if firing is None else side._live.get(firing)
            return side, transition, firing, state, NetTimeDeadlines.how(firing_ids), flight
        at_port = next(each for each in EncapsulatedNets.holding_at_ports(held) if each.reads or not reads)
        flight = None if at_port.firing is None else at_port.around._live.get(at_port.firing)
        return at_port.around, at_port.transition, at_port.firing, None, "", flight

    @staticmethod
    def holder(
        net: Net, held: Net, name: Callable[[Net], str], around: Optional[list[Net]], reads: bool = False,
    ) -> tuple[WaitingHolder, str]:
        """The firing that holds ``held``, ``net`` or a net inside it (``held_kinds``), as
        a value and in words, its net named by ``name`` and appended to ``around`` where no
        path from ``net`` leads down to it: the first in the order holders are listed, by
        the token, else the first at a port (``first_holder``)."""
        side, transition, firing, state, how, flight = Waits.first_holder(held, reads)
        under_way = "in_flight" if flight is None else Retries.state(flight)
        path = Waits.way_down(net, side)
        if path is None and around is not None:
            around.append(side)
        who = f"firing {firing} of transition {transition!r} of {name(side)}"
        until = _WAITING_SAID[under_way][1] if under_way in _WAITING_SAID else "until it lands"
        return (
            WaitingHolder(
                firing=firing, transition=transition, path=path, state=cast(Any, state or under_way),
                cancel_asked=flight is not None and flight.cancel_asked,
            ),
            f"{who}, {until}" if state != "keeps" else f"the function of {who}, abandoned when {how}, until it returns" + (
                f", and by the firing, between tries, {until}" if under_way == "between_tries" else ""
            ),
        )

    @staticmethod
    def switch(net: Net) -> Optional[SwitchWaiting]:
        """The first firing between tries in ``net``, or else in a net inside it, in the
        order the tree is walked, each net's in the order first launched, whose
        transition is switched off, so that its next try waits for its switch; one whose
        cancel was asked has none."""
        from petritype.core.firings import Flights
        for each in Flights.tree(net):
            for flight in Flights.between_tries(each):
                if flight.transition.name in each.switched_off and not flight.cancel_asked:
                    path = Waits.path(net, each)
                    firing, transition = flight.handle.id, flight.transition.name
                    return SwitchWaiting(
                        words=f"{Waits.switch_words(firing, transition)}{Containment.where(path)}",
                        firing=firing, transition=transition, path=path,
                    )
        return None

    @staticmethod
    def switch_words(firing: Optional[int], transition: str, of: str = "") -> str:
        """A firing between tries whose transition, ``of`` the net the words name, is switched
        off, in words."""
        return f"firing {firing} of transition {transition!r}{of} waits between tries for its transition to be switched on"

    @staticmethod
    def tokens(
        net: Net, maps: Optional[tuple[dict, dict, dict]], path: tuple[PathStep, ...],
        name: Callable[[Net], str] = _Refusals.library_name,
    ) -> Optional[FreeTokenWaiting]:
        """The first transition of ``net``, or of a net its deep step enters, at
        ``path`` from the net asked, kept enabled and unable to launch for a token in
        use (``HeldTokens.in_use``): the nets in the order the tree is walked, each
        net's transitions in declaration order. One whose token came free since it
        was worked out, which another thread alone brings about, is passed over: the
        next reading works it out again."""
        for transition, answer in zip(net.transitions, KeptAnswers.all(net, maps).values()):
            if answer.binding is None or answer.launchable:
                continue
            found = HeldTokens.in_use(net, transition, answer.binding)
            if found is not None:
                return Waits.free_token(transition, path, found, name)
        for member in NestedNets.members(net):
            if KeptAnswers.quiet(member.net):
                continue
            inner = Waits.tokens(member.net, None, (*path, member.step), name)
            if inner is not None:
                return inner
        return None

    @staticmethod
    def free_token(
        waiting: Transition, path: tuple[PathStep, ...], found: _InUse, name: Callable[[Net], str] = _Refusals.library_name,
    ) -> FreeTokenWaiting:
        """The transition ``waiting``, at ``path``, waits for the free token ``found``: the words a
        refusal to fire it gives, each net named by ``name``, said where, and the same
        as values."""
        transition = waiting.name
        said = WholeSubnets.said(waiting, cast(str, found.place), found.use) if found.subnet else ""
        why = found.why[:-1] if found.why.endswith(".") else found.why
        who = found.who if found.who_of is None else found.who_of(name)
        if found.subnet:
            token, amount = WaitingToken(place=found.place), None
            words = f"{said}: {who}, and {why}"
        elif found.amount is None:
            assert found.token is not None
            token, amount = WaitingToken(place=found.place, id=found.token), None
            words = f"transition {transition!r} waits for a free token: {who}, and {why}"
        else:
            token, amount = None, WaitingAmount(place=found.place, amount=found.amount.needs)
            words = f"{_AmountArcs.waiting_words(transition, who)}. {why}"
        return FreeTokenWaiting(
            words=f"{words}{Containment.where(path)}",
            transition=transition, path=path, token=token, amount=amount, use=found.use,
            holder=WaitingHolder(
                firing=found.busy if found.carrier else found.firing, transition=found.holder,
                path=None if found.way is None else (*path, *found.way), state=found.state,
                cancel_asked=found.cancel_asked,
            ),
        )

    @staticmethod
    def held_itself(
        net: Net, name: Callable[[Net], str] = _Refusals.library_name, around: Optional[list[Net]] = None,
    ) -> Optional[HeldWaiting]:
        """The firing around ``net`` that holds it (``holder``), its net named by ``name``
        and appended to ``around``, where something there is enabled (``enabled``) or a firing
        reserved waits for its launch (``reserved``); ``None`` where none holds it
        (``held_kinds``)."""
        if not Waits.held_kinds(net):
            return None
        has = "something enabled" if Waits.enabled(net) else "a firing reserved" if Waits.reserved(net) is not None else None
        if has is None:
            return None
        holder, who = Waits.holder(net, net, name, around)
        return HeldWaiting(words=f"the net has {has} and is held by {who}", holder=holder)

    @staticmethod
    def held(net: Net, path: tuple[PathStep, ...]) -> Optional[HeldWaiting]:
        """The first net held still with something enabled, at any depth (``enabled``),
        in a token that a firing of ``net``, at ``path`` from the net asked, holds, it
        or the nets its deep step enters, in walk order: a firing in flight or reserved
        that reads it, or whose abandoned function keeps it (``HeldTokens.holds``); or in a
        subnet that an abandoned function keeps (``WholeSubnets.kept``). A
        driven net is not looked at, nor a subnet a firing holds at a port."""
        holds: dict[tuple[PlaceKey, int], tuple[str, FiringTokenIds]] = {}
        for transition, firing_ids in net._reading:
            for pair in HeldTokens.holds(firing_ids):
                holds.setdefault(pair, (transition, firing_ids))
        driven = {place.name for place in net.places if getattr(place, "autonomous", None) is False}
        still = NestedNets.held_subnets(net)
        for step, inner in NestedNets.walk(net):
            if step.place in driven or step.place in still:
                continue
            holder = next(iter(WholeSubnets.kept(net, step.place)), None) if step.is_subnet \
                else None if step.token is None else holds.get((step.place, step.token))
            if holder is None:
                if KeptAnswers.quiet(inner):
                    continue
                found = Waits.held(inner, (*path, step))
                if found is not None:
                    return found
                continue
            if not Waits.enabled(inner):
                continue
            transition, firing_ids = holder
            keeps = HeldTokens.keeps(firing_ids)
            firing = firing_ids.firing
            who = HeldTokens.holder_said(
                firing, transition, "keeps" if keeps else "reads", NetTimeDeadlines.how(firing_ids),
                "the whole subnet" if step.is_subnet else "the token that carries it", "", HeldTokens.between_tries(firing_ids),
            )
            what = f"the subnet of {step.place!r}" if step.is_subnet else f"a net of token {step.token} of place {step.place!r}"
            return HeldWaiting(
                words=f"{what} has something enabled and is held still: {who}{Containment.where(path)}",
                path=path, token=WaitingToken(place=step.place, id=step.token),
                holder=WaitingHolder(
                    firing=firing, transition=transition, path=path, state="keeps" if keeps else "reads",
                    cancel_asked=HeldTokens.holder(net, transition, firing_ids).cancel_asked,
                ),
            )
        return None

    @staticmethod
    def enabled(net: Net) -> bool:
        """Whether a transition of ``net``, or of a net its deep step would enter, at
        any depth, is enabled as kept; a guard or a filter that raises counts, as the
        net is not at rest."""
        try:
            if any(answer.binding is not None for answer in KeptAnswers.all(net).values()):
                return True
        except Exception:
            return True
        return any(Waits.enabled(member.net) for member in NestedNets.members(net))

    # --- where ---

    @staticmethod
    def path(net: Net, where: Net) -> tuple[PathStep, ...]:
        """The way from ``net`` down to ``where``, as ``Containment.way`` gives it, a net
        whose token a firing has by where that token was taken from
        (``Containment.taken_step``), as far as it goes where a net on the way rests in
        no place."""
        return Waits._up(net, where)[0]

    @staticmethod
    def way_down(net: Net, where: Net) -> Optional[tuple[PathStep, ...]]:
        """``path``, or ``None`` where ``where`` is not ``net`` or a net inside it."""
        path, found = Waits._up(net, where)
        return path if found else None

    @staticmethod
    def _up(net: Net, where: Net) -> tuple[tuple[PathStep, ...], bool]:
        """``path``, and whether the way up from ``where`` came to ``net``."""
        steps: list[PathStep] = []
        while where is not net:
            found = Containment.around_with_step(where) or Containment.taken_step(where)
            if found is None:
                break
            where, step = found
            steps.append(step)
        return tuple(reversed(steps)), where is net



# In one net, at one instant: a timed transition, a recheck, a deadline, a next try (``rules/time.md`` 15).
_DUE_ORDER = {"due": 0, "recheck": 1, "deadline": 2, "try": 3}
# Of one transition, with no instant: in the order of ``rules/time.md`` 20, then the two kinds that
# ``rules/firing.md`` 36 adds.
_UNDATED_ORDER = {"launch": 0, "thread": 1, "switch": 2, "free_token": 3, "abandoned_function": 4, "in_flight": 5}


@dataclass
class _Look:
    """What ``Outstanding`` works with for one run that ends: the ``net`` it was asked of, the
    outermost net ``top``, how a net is named, whether functions may be asked, the instant the
    run was given and the clock's reading, both in milliseconds, the abandoned functions of the
    tree that have not returned, and ``walk``, the place of each net in the walk of the tree by
    the net's ``id``. Then what is worked out once: what each transition that waits for a token
    waits for, in words too, what each net could offer, and by net, transition and firing what
    has a thread that a launch waits for. And what is ``found``, each with its order among the
    others, with the net, the transition and the firing of each thing named with an instant."""

    net: Net
    top: Net
    name: Callable[[Net], str]
    asks: bool
    until: Optional[int]
    reading: int
    abandoned: list[AbandonedFunction]
    walk: dict[int, int]
    tokens: dict[tuple[int, str], Optional[tuple[HeldBackBy, str]]] = field(default_factory=dict)
    offers: dict[int, Optional[Offer]] = field(default_factory=dict)
    threads: dict[tuple[int, str, Optional[int]], HeldBackBy] = field(default_factory=dict)
    dated: set[tuple[int, str, Optional[int]]] = field(default_factory=set)
    found: list[tuple[tuple, WaitedFor]] = field(default_factory=list)


class Outstanding:
    """Functions that list everything that a run which ends waits for (``WaitedFor``), in the
    order of ``rules/firing.md`` 36: what has an instant, the earliest first, at one instant
    net by net in the order the tree is walked, in one net as a refused advance tells it; then
    what has none, net by net, in one net that the net is held, then by transition as declared,
    by kind and by firing id. A transition or a firing with an instant is named with it, and not
    again without."""

    @staticmethod
    def of(
        net: Net, *, until: Optional[int] = None, around: bool = False, asks: bool = True, rechecks: bool = True,
        stuck: Optional[_Next] = None, name: Callable[[Net], str] = _Refusals.library_name,
    ) -> tuple[WaitedFor, ...]:
        """What a run of ``net`` that ends waits for, in a reading begun already
        (``Waits.begin``). ``until`` is the instant it was given, in milliseconds: what is due
        by then and by the clock's reading is named, and nothing later; with none, what is due
        later is named. ``around``: what is due in the whole tree the net is in, for a run that
        goes by it (``rules/time.md`` 26). ``stuck`` is what the run ended at, named whenever
        it is due. With ``rechecks`` off, a recheck due by ``until`` is not named, which a round
        more would make. With ``asks`` off nothing is asked of a function: no transition that
        waits for a token or a thread is named, no net held for what is enabled in it, and
        nothing as outranked. ``name`` names a net in the words. Where nothing in the tree is
        timed, reserved, between tries, in flight or abandoned, no net is looked at."""
        top = net if net._inside is None else Containment.outermost(net)
        tree = KeptAnswers.tree(top)
        in_use = tree.in_flight or tree.reserved or tree.between or tree.abandoned
        if not (in_use or tree.timed or tree.external):
            return ()
        asks_more = asks and in_use
        abandoned = [
            record for record in AbandonedFunctions.in_tree(net, sweep=False) if not AbandonedFunctions._has_returned(record)
        ] if tree.abandoned else []

        def enters(inner: Net) -> bool:
            if asks_more:
                return True
            below = KeptAnswers.tree(inner)
            return below.external or below.timed or KeptAnswers.has_firings(inner) or below.abandoned

        nets = KeptAnswers.depth_first(
            top if around or abandoned else net,
            KeptAnswers._inside if asks_more else lambda current: KeptAnswers._inside_of(current, Within.lively(current)),
            enters,
        )
        look = _Look(
            net, top, name, asks_more, until, ClockStates.reading(net._clock), abandoned,
            {id(each): place for place, each in enumerate(nets)},
        )
        if asks_more:
            Outstanding._threads(look)
        Outstanding._due(look, top if around else net, asks, rechecks, stuck)
        if in_use:
            for each in nets:
                if each is net or Waits.way_down(net, each) is not None:
                    Outstanding._undated(look, each)
            Outstanding._abandoned(look)
        return tuple(waited for _order, waited in sorted(look.found, key=lambda each: each[0]))

    # --- what has an instant ---

    @staticmethod
    def _due(look: _Look, among: Net, asks: bool, rechecks: bool, stuck: Optional[_Next]) -> None:
        """What is due in ``among`` or a net inside it (``KeptAnswers.every_due``) that the run
        waits for (``of``): by its instant and the reading; what waits in a held net
        (``Waits.held_kinds``); and, for a run given no instant, later, in a net it fires in or,
        a try or a deadline between tries, in a driven one, with the rechecks that come
        sooner than all of those."""
        later: list[_Next] = []
        asked_again: list[_Next] = []
        for due in KeptAnswers.every_due(among, asks=asks):
            if due == stuck:
                Outstanding._add_due(look, due)
                continue
            if look.until is not None and due.at > look.until:
                continue
            flight = None if due.firing is None else due.net._live.get(due.firing)
            in_flight = due.kind == "deadline" and flight is not None and flight.firing_ids.next_try_ms is None
            held = Waits.held_kinds(due.net)
            if due.at <= look.reading:
                if in_flight and flight is not None:
                    named = "deadline" in held and (flight.done is None or NetTimeDeadlines._out_of_time(flight))
                else:
                    named = due.kind in held or look.until is not None and (rechecks or due.kind != "recheck")
                if named:
                    Outstanding._add_due(look, due)
            elif look.until is None and not in_flight and not held:
                if due.kind in ("try", "deadline") or not NestedNets.in_driven(due.net, look.net):
                    (asked_again if due.kind == "recheck" else later).append(due)
        if later:
            first = min(due.at for due in later)
            for due in (*later, *(due for due in asked_again if due.at < first)):
                Outstanding._add_due(look, due)

    @staticmethod
    def _add_due(look: _Look, due: _Next) -> None:
        """``due``, named with what holds it back."""
        said = Waits.due(look.top, due, look.reading, look.name)
        position = KeptAnswers.index(due.net).position.get(due.transition, 0) if due.firing is None else due.firing
        order = (0, due.at, look.walk.get(id(due.net), len(look.walk)), _DUE_ORDER[due.kind], position)
        look.dated.add((id(due.net), due.transition, due.firing))
        look.found.append((order, WaitedFor(
            kind="clock", words=said.words, path=said.path, transition=due.transition, firing=due.firing, at=said.at,
            what=said.what, held_back_by=tuple(Outstanding._holding_back(look, due, said.switched_off)),
        )))

    @staticmethod
    def _holding_back(look: _Look, due: _Next, switched_off: bool) -> Iterator[HeldBackBy]:
        """What holds ``due`` back where it is due by now and has not happened: the firing that
        holds its net; the token, the amount or the thread it waits for; that the run launches
        nothing new in its net; what outranks it; and each abandoned function of the tree. And,
        whenever it is due, that its transition is ``switched_off``."""
        if due.at <= look.reading:
            net, fires = due.net, due.kind == "due"
            held = due.kind in Waits.held_kinds(net)
            if held:
                yield Outstanding._held_by(look, net)
            token = Outstanding._token(look, net, due.transition) if fires else None
            if token is not None:
                yield token[0]
            thread = look.threads.get((id(net), due.transition, due.firing))
            if thread is not None and (fires or due.kind == "try"):
                yield thread
            why = Outstanding._not_fired(look, net) if fires or due.kind == "recheck" else None
            if why is not None:
                yield HeldBackBy(kind="not_fired_here", why=why)
            elif fires and not held:
                outranker = Outstanding._outranker(look, net, due.transition)
                if outranker is not None:
                    yield HeldBackBy(kind="outranked", outranker=outranker)
            if fires or due.kind == "try":
                for record in look.abandoned:
                    yield HeldBackBy(kind="abandoned_function", holder=WaitingHolder(
                        firing=record.firing, transition=record.transition, path=Waits.path(look.top, record.net),
                        state="keeps",
                    ))
        if switched_off:
            yield HeldBackBy(kind="switched_off")

    # --- what has none ---

    @staticmethod
    def _add(look: _Look, net: Net, waited: WaitedFor) -> None:
        """``waited``, of ``net`` or of a transition of it, with no instant."""
        walk = look.walk.get(id(net), len(look.walk))
        if waited.transition is None:
            look.found.append(((1, walk, 0), waited))
            return
        position = KeptAnswers.index(net).position.get(waited.transition, len(net.transitions))
        look.found.append(((1, walk, 1, position, _UNDATED_ORDER[waited.kind], waited.firing or 0), waited))

    @staticmethod
    def _threads(look: _Look) -> None:
        """Every launch that waits for a thread that a firing outside the run's net has
        (``Waits.thread``), whether or not another would launch: noted for what has an instant,
        a try or a timed transition, which a run given none names here, and named for the rest."""
        net = look.net
        if net._inside is None or look.abandoned or KeptAnswers.tree(net).in_flight:
            return
        elsewhere = Waits._threads_elsewhere(net)
        holder = None if elsewhere is None else Waits.thread_holder(net)
        if holder is None:
            return
        whose, has = holder
        by = HeldBackBy(kind="thread", holder=WaitingHolder(
            firing=has.handle.id, transition=has.transition.name, path=Waits.path(look.top, whose), state="in_flight",
            cancel_asked=has.cancel_asked,
        ))
        kept_back: list[tuple[Net, Transition, Optional[int], int]] = []
        Waits.would_launch(net, elsewhere, kept_back, every=True)
        for where, transition, firing, at in kept_back:
            look.threads[id(where), transition.name, firing] = by
            state = where._timed.get(transition.name) if firing is None and transition.timing is not None else None
            if state is not None and state.due is not None:
                at = state.due
            if firing is None and state is None:
                path = Waits.path(look.top, where)
                Outstanding._add(look, where, WaitedFor(
                    kind="thread", words=Waits.thread_words(transition.name, None, whose, has, look.name, path), path=path,
                    transition=transition.name, held_back_by=(by,),
                ))
            elif look.until is None:
                Outstanding._add_due(look, _Next(at, where, transition.name, "due" if firing is None else "try", firing))

    @staticmethod
    def _undated(look: _Look, net: Net) -> None:
        """What is waited for in ``net``, the run's net or one inside it, and has no instant."""
        path = Waits.path(look.top, net)
        held = (Outstanding._held_by(look, net),) if Waits.held_kinds(net) else ()
        if look.asks:
            Outstanding._enabled(look, net, path, held)
        where = Containment.where(path)
        for firing, flight in net._live.items():
            transition = flight.transition.name
            if flight.cancel_asked and flight.reserved or (id(net), transition, firing) in look.dated:
                continue
            switched_off = transition in net.switched_off
            by = held
            if not flight.reserved:
                if not (flight.started and HeldTokens.lands_nothing(net)):
                    continue
                kind: Literal["in_flight", "switch", "launch"] = "in_flight"
                who = Waits.holder(look.top, net, look.name, None)[1]
                words = f"firing {firing} of transition {transition!r} is in flight, its net held by {who}"
            elif flight.firing_ids.next_try_ms is not None:
                if not switched_off:
                    continue
                kind, words = "switch", Waits.switch_words(firing, transition)
            else:
                kind, words = "launch", f"firing {firing} of transition {transition!r} waits for a launch"
                if switched_off:
                    by = (*held, HeldBackBy(kind="switched_off"))
            Outstanding._add(look, net, WaitedFor(
                kind=kind, words=f"{words}{where}", path=path, transition=transition, firing=firing, held_back_by=by,
            ))

    @staticmethod
    def _enabled(look: _Look, net: Net, path: tuple[PathStep, ...], held: tuple[HeldBackBy, ...]) -> None:
        """What rests on what is enabled in ``net``: that the net is held (``Waits.held_itself``,
        ``Waits.held``); and each transition that waits for a token in use or an amount being
        read, in a net the run fires in or one held so. A driven net is not looked
        at, nor one that a firing inside the run's net has with its token, or holds at a port."""
        itself = net is look.net
        if not itself and (
            KeptAnswers.quiet(net) or NestedNets.in_driven(net, look.net) or Containment.way(look.net, net) is None
            or any(Waits.way_down(look.net, side) is not None for side, *_how in EncapsulatedNets._held_at_ports(net))
        ):
            return
        if held and (itself or any(hold.own for hold in HeldTokens.net_holds(net))):
            has = "something enabled" if Waits.enabled(net) else \
                "a firing reserved" if itself and Waits.reserved(net) is not None else None
            if has is not None:
                who = Waits.holder(look.top, net, look.name, None)[1]
                Outstanding._add(look, net, WaitedFor(
                    kind="held", words=f"the net has {has} and is held by {who}{Containment.where(path)}", path=path,
                    held_back_by=held,
                ))
        for transition in net.transitions:
            if (id(net), transition.name, None) in look.dated:
                continue
            found = Outstanding._token(look, net, transition.name)
            if found is None:
                continue
            state = net._timed.get(transition.name) if transition.timing is not None else None
            if state is None or state.due is None:
                Outstanding._add(look, net, WaitedFor(
                    kind="free_token", words=found[1], path=path, transition=transition.name,
                    held_back_by=(*held, found[0]),
                ))
            elif look.until is None and state.due <= look.reading:
                Outstanding._add_due(look, _Next(state.due, net, transition.name, "due"))

    @staticmethod
    def _abandoned(look: _Look) -> None:
        """Each abandoned function of the tree that has not returned."""
        for record in look.abandoned:
            path = Waits.path(look.top, record.net)
            Outstanding._add(look, record.net, WaitedFor(
                kind="abandoned_function", path=path, transition=record.transition, firing=record.firing,
                words=(
                    f"the function of firing {record.firing} of transition {record.transition!r}, abandoned when "
                    f"{AbandonedFunctions.why(record.kind)}, has not returned{Containment.where(path)}"
                ),
            ))

    # --- what holds it back ---

    @staticmethod
    def _held_by(look: _Look, net: Net) -> HeldBackBy:
        """The firing that holds ``net`` (``Waits.held_kinds``), with when it is tried again."""
        side, _transition, _firing, _state, _how, flight = Waits.first_holder(net)
        at = None if flight is None else Retries.due_at(side, flight)
        return HeldBackBy(
            kind="held_net", holder=Waits.holder(look.top, net, look.name, None)[0],
            next_try_at=None if at is None else ClockStates.instant(at),
        )

    @staticmethod
    def _token(look: _Look, net: Net, transition: str) -> Optional[tuple[HeldBackBy, str]]:
        """The token in use, or the amount being read, that ``transition`` of ``net``, enabled,
        waits for (``Waits.free_token``), and the words that say so; ``None`` where there is
        none, where a function that says whether it is enabled fails, and where none is asked."""
        key = (id(net), transition)
        if not look.asks or key in look.tokens:
            return look.tokens.get(key)
        node = net.transition_named(transition)
        found = None
        try:
            answer = None if node is None else KeptAnswers.answer(net, node)
        except KeptAnswerError:
            raise
        except Exception:
            answer = None
        if node is not None and answer is not None and answer.binding is not None and not answer.launchable:
            in_use = HeldTokens.in_use(net, node, answer.binding)
            if in_use is not None:
                path = Waits.path(look.top, net)
                said = Waits.free_token(node, path, in_use, look.name)
                holder = said.holder
                if holder.path is None:  # the net around a subnet, across one of its ports
                    holder = holder.model_copy(update={"path": path[:-1]})
                assert holder.path is not None
                side = Containment.at(look.top, holder.path)
                flight = None if side is None or holder.firing is None else side._live.get(holder.firing)
                at = None if side is None or flight is None else Retries.due_at(side, flight)
                found = HeldBackBy(
                    kind="token", holder=holder, token=said.token, amount=said.amount, use=said.use,
                    next_try_at=None if at is None else ClockStates.instant(at),
                ), said.words
        look.tokens[key] = found
        return found

    @staticmethod
    def _not_fired(look: _Look, net: Net) -> Optional[Literal["around", "driven", "held_still"]]:
        """Why the run launches nothing new in ``net``, but for a firing that holds it; ``None``
        where it does."""
        if net is not look.net:
            if Waits.way_down(look.net, net) is None:
                return "around"
            if NestedNets.in_driven(net, look.net):
                return "driven"
        return None if net._inside is None or Firable.holding_it(net) is None else "held_still"

    @staticmethod
    def _outranker(look: _Look, net: Net, transition: str) -> Optional[Outranker]:
        """What outranks ``transition`` of ``net``, due; ``None`` where nothing does, where a
        function that would say so fails, and where none is asked."""
        if not look.asks:
            return None
        if id(net) not in look.offers:
            try:
                look.offers[id(net)] = Firable._offer(net, held_still=False, due_by=look.until)
            except KeptAnswerError:
                raise
            except Exception:
                look.offers[id(net)] = None
        offer = look.offers[id(net)]
        return None if offer is None else Firable._outranker(net, offer.priorities, offer.level, offer.priorities.get(transition))
