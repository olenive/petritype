"""What a net waits for, as one typed answer (``Waiting``): ``NetOperations.waiting``
at any time, and ``RunSummary.waiting`` for a run that ended short of quiescence.

Each kind is a frozen value, as ``TransitionStatus`` and ``Outranker`` are, so that a program
reads the kind, the instant and the names from fields and never from the sentence,
``words``, which is for people. ``Waiting`` is their union, told apart by ``kind``.
"""

import datetime
from itertools import chain
from typing import TYPE_CHECKING, Annotated, Callable, Iterable, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

from petritype.core.clock import ClockStates
from petritype.core.events import PathStep, PlaceKey, Port
from petritype.core.net_components import (
    AbandonedFunctions, Containment, EncapsulatedNets, Firable, FiringTokenIds, HeldTokens, KeptAnswerError, KeptAnswers, Net, NestedNets,
    NetOperations, NetTimeDeadlines, Retries, ThreadLimit, ThreadLimits, TimedTransitions, Transition, _InUse, _Next, _Refusals,
)

if TYPE_CHECKING:
    from petritype.core.firings import _Flight


class WaitingToken(BaseModel):
    """A token a waiting answer names: ``place``, as the net at the answer's ``path``
    names it, a ``Port`` pair for a port of one of its subnet places, whose tokens
    carry the subnet's ids; and ``id``, its id there. A frozen value."""

    model_config = ConfigDict(frozen=True)

    place: Union[str, Port]
    id: int


class WaitingHolder(BaseModel):
    """The firing that holds a token a waiting answer names: ``firing``, its id,
    ``None`` where none is listed; ``transition``; ``path``, the way from the net asked
    down to the net the firing is in, ``None`` for the net around the net asked,
    across one of its ports, which no way down reaches; and ``state``, what holds the
    token: ``"reads"``, the firing reads it, until it lands; ``"keeps"``, the firing's
    function, abandoned, was handed it, until it returns; ``"in_flight"`` and
    ``"reserved"``, the firing is in flight, or reserved, in a net the token carries,
    at any depth. Of a thread (``ThreadWaiting``), the firing that has it, ``"in_flight"``
    in a net around the net asked, or in one beside it, its ``path`` ``None``. A frozen
    value."""

    model_config = ConfigDict(frozen=True)

    firing: Optional[int]
    transition: str
    path: Optional[tuple[PathStep, ...]]
    state: Literal["reads", "keeps", "in_flight", "reserved"]


class ClockWaiting(BaseModel):
    """The net waits for the clock: nothing can launch, nothing is in flight, and
    something a run wakes for is due later, the first of them (``kind`` ``"clock"``).
    ``at``, the instant, on the tree's clock; ``what``, what is due then: ``"fire"``, a
    timed transition enabled and not yet due; ``"recheck"``, a transition that reads
    external state is asked again, where that comes sooner; ``"try"``, a firing's next
    try; ``"deadline"``, a firing's net-time deadline. ``transition``, whose it is;
    ``firing``, the firing's id for a try or a deadline; ``path``, the way from the net
    asked down to its net; ``switched_off``, true for the deadline of a firing between
    tries whose transition is switched off. ``at`` at or before the clock's reading
    marks a run given an instant, on either clock, that ended at something due it
    could not bring about. ``words`` says it for people: what is due at a later
    instant, and what has been due since one at or before the reading."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["clock"] = "clock"
    words: str
    at: datetime.datetime
    what: Literal["fire", "recheck", "try", "deadline"]
    transition: str
    firing: Optional[int] = None
    path: tuple[PathStep, ...] = ()
    switched_off: bool = False


class LaunchWaiting(BaseModel):
    """A firing reserved waits for its launch from outside (``kind`` ``"launch"``):
    ``firing``, its id, ``transition`` and ``path``, the way from the net asked down to
    its net, the first reserved in the order the tree is walked; ``clock``, what the
    net waits for on the clock beside it, where it does (``ClockWaiting``), which a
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
    says it for people, with why and when to fire again."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["free_token"] = "free_token"
    words: str
    transition: str
    path: tuple[PathStep, ...] = ()
    token: WaitingToken
    use: Literal["take", "read", "handed", "at_place"]
    holder: WaitingHolder


class HeldWaiting(BaseModel):
    """A net a token carries has something enabled, at any depth, and is held still
    by a firing that holds the token, which takes no turn of a deep step until that
    firing lands or that function returns (``kind`` ``"held"``). ``path``, the way from
    the net asked down to the net the token rests in; ``token``, the token there
    (``WaitingToken``); ``holder``, the firing that holds it (``WaitingHolder``), which
    reads it or whose abandoned function keeps it. ``words`` says it for people."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["held"] = "held"
    words: str
    path: tuple[PathStep, ...] = ()
    token: WaitingToken
    holder: WaitingHolder


# What a net waits for: one of the kinds, told apart by ``kind``.
Waiting = Annotated[
    Union[LaunchWaiting, ThreadWaiting, ClockWaiting, SwitchWaiting, FreeTokenWaiting, HeldWaiting],
    Field(discriminator="kind"),
]

# What is due, as ``ClockWaiting.what`` names it, by the library's own name (``_Next``).
_WHAT = {"due": "fire", "recheck": "recheck", "try": "try", "deadline": "deadline"}


class Waits:
    """Functions that work out what a net waits for (``Waiting``), the first of these
    that holds:

    1. ``launch``: a firing reserved, here or in a net inside, the first in the order
       the tree is walked, waits for its launch;
    2. ``thread``: nothing is in flight in the tree and all that would launch waits for
       a thread that a firing outside it, in a net around, has; but what was due by a
       run's instant, ``clock``, goes before it;
    3. ``clock``: nothing is in flight in the tree and something a run wakes for is
       due later (``TimedTransitions.earliest``), or a recheck in a net a deep step
       enters comes sooner; of things due at one instant, the one a run does first;
    4. ``switch``: a firing between tries whose transition is switched off;
    5. ``free_token``: a transition kept enabled, here or in a net a deep step enters,
       that cannot launch for a token in use (``HeldTokens.in_use``);
    6. ``held``: a net in a token a firing of the net it rests in holds, which a deep
       step does not enter, has something enabled.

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
        holds (``first``). One reading of the tree (``begin``), but for the nets in
        ``begun``, whose reading a caller began already. ``around`` is as for ``thread``."""
        Waits.begin(net, begun)
        try:
            if Waits.would_launch(net) and Waits.thread(net) is None:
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
        caller began already, so that it asks them nothing again."""
        skip = {id(each) for each in begun}
        for each in KeptAnswers._every(net):
            if id(each) not in skip:
                KeptAnswers.begin(each)

    @staticmethod
    def first(
        net: Net, maps: Optional[tuple[dict, dict, dict]] = None, stuck: Optional[_Next] = None,
        name: Callable[[Net], str] = _Refusals.library_name, around: Optional[list[Net]] = None,
    ) -> Optional[Waiting]:
        """The first kind that holds (``Waits``), in a reading begun already; ``around`` is
        as for ``thread``."""
        clock = Waits.clock(net, stuck)
        launch = Waits.launch(net, clock)
        if launch is not None:
            return launch
        thread = Waits.thread(net, name, around) if stuck is None and net._inside is not None else None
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
        waiting: Optional[list[tuple[Net, Transition, Optional[int], int]]] = None,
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
        - a try due by the clock's reading in any net of the tree, the nets of
          passive places included, but where its net is held still or the try
          fails as it would launch (``Flights.launch_due_in``).

        A guard, a filter, a priority or a timing that raises raises here, as the
        round would meet it. A function abandoned in the tree, which refuses a launch
        where it is tried, is not asked, nor is the thread limit but where
        ``thread_limit`` is given; ``a_round_more`` counts both. ``waiting``, given, has
        appended each launch that ``thread_limit`` alone keeps back: its net and
        transition, and for a try its firing's id and the instant it was due, else
        ``None`` and 0."""
        from petritype.core.firings import Flights
        holds: dict[int, frozenset[int]] = {}  # by a net the run fires in, the nets its next step holds

        def held(each: Net) -> bool:
            inner, seen = each, set()
            while id(inner) not in seen:
                seen.add(id(inner))
                outer = Containment.around(inner)
                if outer is None:
                    return False
                nets = holds.get(id(outer))
                if nets is None:
                    nets = frozenset(chain.from_iterable(outer._holding.values()))
                if inner.net_id in nets:
                    return True
                inner = outer
            return False

        stack = [net]
        while stack:
            current = stack.pop()
            if held(current):
                continue
            offer = Firable._offer(current, NetOperations.maps(current), thread_limit=thread_limit, held_still=False)
            if offer.offered:
                return True
            if waiting is not None:
                waiting.extend((current, transition, None, 0) for transition in offer.waiting_for_thread)
            holds[id(current)] = frozenset(chain.from_iterable(Firable._hold(current, offer, record=False).values()))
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
                held(each) or EncapsulatedNets.held_at_a_port(each) is not None
                or HeldTokens.held_still(each) is not None
            ):
                if any(ThreadLimits.fits_function(thread_limit, transition) for _net, transition, _firing, _at in due):
                    return True
                if waiting is not None:
                    waiting.extend(due)
        return False

    @staticmethod
    def a_round_more(net: Net) -> bool:
        """Whether a round more on ``net`` would launch something as things stand, in a
        reading begun already (``begin``), with nothing in flight in its tree
        (``would_launch``): nothing while a function abandoned in the tree runs
        (``rules/firing.md`` 19), nor what waits for a thread that a firing outside
        ``net``, in a net around it, has (``_threads_elsewhere``). A function that has
        returned holds nothing, since a round more first tells its return, or lands its
        firing."""
        if not Waits.would_launch(net) or not all(
            AbandonedFunctions._has_returned(record) for record in AbandonedFunctions.in_tree(net, sweep=False)
        ):
            return False
        elsewhere = Waits._threads_elsewhere(net)
        return elsewhere is None or Waits.would_launch(net, elsewhere)

    @staticmethod
    def _threads_elsewhere(net: Net) -> Optional[ThreadLimit]:
        """The thread limit in force in the tree ``net`` is in, as a round more on ``net``
        would judge by it, with nothing in flight in ``net`` or inside it and no abandoned
        function running: the threads in use are those of the firings elsewhere in the
        tree, but for one whose function has returned, which the round lands first.
        ``None`` where none is."""
        if Containment.around(net) is None:
            return None
        found = ThreadLimits.of_net(net)
        held: dict[int, int] = {}
        for each in KeptAnswers.with_flights(Containment.outermost(net)):
            for flight in each._live.values():
                if flight.counted:
                    if flight.done is not None:
                        found.refused = False
                    else:
                        held[flight.transition.per_thread] = held.get(flight.transition.per_thread, 0) + 1
        found.in_flight = held
        return found if held else None

    @staticmethod
    def due_by(net: Net, at: int, launches: bool) -> Optional[_Next]:
        """The first thing due at or before ``at``, a run's instant, that has not launched
        (``KeptAnswers.due``), in a reading begun already (``begin``), whether or not a
        round more would launch it; ``None`` where nothing is. With ``launches``, a round
        more launching something, no recheck, which that round would make."""
        found = KeptAnswers.due(net, in_flight=False, rechecks=not launches)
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
        what = f"transition {transition.name!r}" if firing is None \
            else f"the next try of firing {firing} of transition {transition.name!r}"
        who = HeldTokens.holder_said(has.handle.id, has.transition.name, "has", "", "one", f" of {name(whose)}")
        if around is not None:
            around.append(whose)
        return ThreadWaiting(
            words=f"{what} waits for a thread: {who}{Containment.where(path)}", transition=transition.name, path=path,
            firing=firing,
            holder=WaitingHolder(firing=has.handle.id, transition=has.transition.name, path=None, state="in_flight"),
        )

    @staticmethod
    def thread_holder(net: Net) -> Optional[tuple[Net, "_Flight"]]:
        """The first firing of the tree ``net`` is in that has a thread, its function
        running still, and its net, in the order the tree is walked, each net's in the
        order launched."""
        for each in KeptAnswers.with_flights(Containment.outermost(net)):
            for flight in each._live.values():
                if flight.counted and flight.done is None:
                    return each, flight
        return None

    @staticmethod
    def launch(net: Net, clock: Optional[ClockWaiting]) -> Optional[LaunchWaiting]:
        """The first firing reserved in ``net``, or else in a net inside it, one whose
        token a firing took among them (``KeptAnswers.with_firings``), in the order
        the tree is walked, each net's in the order reserved, a firing between tries
        not among them; ``clock`` beside it."""
        from petritype.core.firings import Flights
        for each in KeptAnswers.with_firings(net):
            reserved = Flights.reserved(each)
            if not reserved:
                continue
            first = reserved[0]
            path = Waits.path(net, each)
            firing, transition = first.handle.id, first.transition.name
            return LaunchWaiting(
                words=f"firing {firing} of transition {transition!r} waits for a launch{Containment.where(path)}",
                firing=firing, transition=transition, path=path, clock=clock,
            )
        return None

    @staticmethod
    def clock(net: Net, stuck: Optional[_Next] = None) -> Optional[ClockWaiting]:
        """What ``net`` waits for on the clock, whatever is reserved: ``stuck`` where
        given; else, with nothing in flight in its tree, what a run on a clock that moves
        wakes for first, the first thing due later than the clock's reading in the net
        or a net its deep step enters, a try or a deadline between tries in a passive
        place's net too (``TimedTransitions.earliest``), or a recheck in a net its step
        enters that comes sooner (``KeptAnswers.recheck_first``), which makes no net
        waiting on its own. ``None`` where nothing is. The words say what is due at an
        instant later than the clock's reading, and what has been due since one at or
        before it, a thing ``stuck`` names."""
        due = stuck
        reading = ClockStates.reading(net._clock)
        if due is None:
            if KeptAnswers.tree(net).in_flight:
                return None
            found = TimedTransitions.earliest(net, after=reading, passive=True)
            if found is None:
                return None
            recheck = KeptAnswers.recheck_first(net, after=reading)
            due = recheck if recheck is not None and recheck.at < found.at else found
        path = Waits.path(net, due.net)
        name = due.transition
        when = ClockStates.words(ClockStates.instant(due.at))
        past = due.at <= reading

        def said(what: str) -> str:
            return f"has been {what} since {when}" if past else f"is {what} at {when}"

        switched_off = False
        if due.kind == "due":
            words = f"transition {name!r} {said('due to fire')}"
        elif due.kind == "recheck":
            words = f"transition {name!r} {said('due to be asked again')}"
        elif due.kind == "try":
            words = f"the next try of firing {due.firing} of transition {name!r} {said('due')}"
        else:
            flight = due.net._live.get(due.firing) if due.firing is not None else None
            switched_off = flight is not None and flight.firing_ids.next_try_ms is not None \
                and name in due.net.switched_off
            reaches = f"{'reached' if past else 'reaches'} its net_time_deadline at {when}"
            if switched_off:
                words = f"{Waits.switch_words(due.firing, name)}, and {reaches}"
            else:
                words = f"firing {due.firing} of transition {name!r} {reaches}"
        return ClockWaiting(
            words=f"waits for the clock: {words}{Containment.where(path)}", at=ClockStates.instant(due.at),
            what=_WHAT[due.kind], transition=name, firing=due.firing, path=path, switched_off=switched_off,
        )

    @staticmethod
    def switch(net: Net) -> Optional[SwitchWaiting]:
        """The first firing between tries in ``net``, or else in a net inside it, in the
        order the tree is walked, each net's in the order first launched, whose
        transition is switched off, so that its next try waits for its switch."""
        from petritype.core.firings import Flights
        for each in Flights.tree(net):
            for flight in Flights.between_tries(each):
                if flight.transition.name in each.switched_off:
                    path = Waits.path(net, each)
                    firing, transition = flight.handle.id, flight.transition.name
                    return SwitchWaiting(
                        words=f"{Waits.switch_words(firing, transition)}{Containment.where(path)}",
                        firing=firing, transition=transition, path=path,
                    )
        return None

    @staticmethod
    def switch_words(firing: Optional[int], transition: str) -> str:
        """A firing between tries whose transition is switched off, in words."""
        return f"firing {firing} of transition {transition!r} waits between tries for its transition to be switched on"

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
                return Waits.free_token(transition.name, path, found, name)
        for member in NestedNets.members(net):
            if KeptAnswers.quiet(member.net):
                continue
            inner = Waits.tokens(member.net, None, (*path, member.step), name)
            if inner is not None:
                return inner
        return None

    @staticmethod
    def free_token(
        transition: str, path: tuple[PathStep, ...], found: _InUse, name: Callable[[Net], str] = _Refusals.library_name,
    ) -> FreeTokenWaiting:
        """A transition at ``path`` waits for the free token ``found``: the words a
        refusal to fire it gives, each net named by ``name``, said where, and the same
        as values."""
        assert found.token is not None
        why = found.why[:-1] if found.why.endswith(".") else found.why
        who = found.who if found.who_of is None else found.who_of(name)
        return FreeTokenWaiting(
            words=f"transition {transition!r} waits for a free token: {who}, and {why}{Containment.where(path)}",
            transition=transition, path=path, token=WaitingToken(place=found.place, id=found.token), use=found.use,
            holder=WaitingHolder(
                firing=found.busy if found.carrier else found.firing, transition=found.holder,
                path=None if found.way is None else (*path, *found.way), state=found.state,
            ),
        )

    @staticmethod
    def held(net: Net, path: tuple[PathStep, ...]) -> Optional[HeldWaiting]:
        """The first net held still with something enabled, at any depth (``enabled``),
        in a token that a firing of ``net``, at ``path`` from the net asked, holds, it
        or the nets its deep step enters, in walk order: a firing in flight or reserved
        that reads it, or whose abandoned function keeps it (``HeldTokens.holds``). A
        passive place's nets are not looked at, nor a subnet a firing holds at a port."""
        holds: dict[tuple[PlaceKey, int], tuple[str, FiringTokenIds]] = {}
        for transition, firing_ids in net._reading:
            for pair in HeldTokens.holds(firing_ids):
                holds.setdefault(pair, (transition, firing_ids))
        rules = {place.name: place.stepping for place in net.places if NestedNets.holds_nets_in(place)}
        still = NestedNets.held_subnets(net)
        for step, inner in NestedNets.walk(net):
            if rules[step.place] == "passive" or step.place in still:
                continue
            holder = None if step.is_subnet or step.token is None else holds.get((step.place, step.token))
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
                "the token that carries it", "",
            )
            assert step.token is not None
            return HeldWaiting(
                words=(
                    f"a net of token {step.token} of place {step.place!r} has something enabled and is held still: "
                    f"{who}{Containment.where(path)}"
                ),
                path=path, token=WaitingToken(place=step.place, id=step.token),
                holder=WaitingHolder(firing=firing, transition=transition, path=path, state="keeps" if keeps else "reads"),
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
        steps: list[PathStep] = []
        while where is not net:
            found = Containment.around_with_step(where) or Containment.taken_step(where)
            if found is None:
                break
            where, step = found
            steps.append(step)
        return tuple(reversed(steps))

