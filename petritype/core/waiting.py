"""What a net waits for, as one typed answer (``Waiting``): ``NetOperations.waiting``
at any time, and ``RunSummary.waiting`` for a run that ended short of quiescence.

Each kind is a frozen value, as ``Standing`` and ``Outranker`` are, so that a program
reads the kind, the instant and the names from fields and never from the sentence,
``words``, which is for people. ``Waiting`` is their union, told apart by ``kind``.
"""

import datetime
from typing import Annotated, Callable, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

from petritype.core.clock import ClockStates
from petritype.core.events import PathStep, PlaceKey, Port
from petritype.core.net_components import (
    Containment, Firable, FiringTokenIds, HeldTokens, KeptAnswers, Net, NestedNets, NetOperations,
    NetTimeDeadlines, Retries, TimedTransitions, _InUse, _Next, _Refusals,
)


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
    at any depth. A frozen value."""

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
    marks a run given an instant on a clock that stands still that ended at something
    due it could not bring about. ``words`` says it for people."""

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


class NoBindingWaiting(BaseModel):
    """A transition enabled as last asked for which a search for a launch finds no
    binding, nothing at its places in use: a guard or a filter that reads external
    state answered otherwise when asked again (``kind`` ``"no_binding"``).
    ``transition`` and ``path``, the way from the net asked down to its net. ``words``
    says it for people."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["no_binding"] = "no_binding"
    words: str
    transition: str
    path: tuple[PathStep, ...] = ()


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
    Union[LaunchWaiting, ClockWaiting, SwitchWaiting, FreeTokenWaiting, NoBindingWaiting, HeldWaiting],
    Field(discriminator="kind"),
]

# What is due, as ``ClockWaiting.what`` names it, by the library's own name (``_Next``).
_WHAT = {"due": "fire", "recheck": "recheck", "try": "try", "deadline": "deadline"}


class Waits:
    """Functions that work out what a net waits for (``Waiting``), the first of these
    that holds:

    1. ``launch``: a firing reserved, here or in a net inside, the first in the order
       the tree is walked, waits for its launch;
    2. ``clock``: nothing is in flight in the tree and something a run wakes for is
       due later (``TimedTransitions.earliest``), or a recheck in a net a deep step
       enters comes sooner; of things due at one instant, the one a run does first;
    3. ``switch``: a firing between tries whose transition is switched off;
    4. ``free_token``: a transition kept enabled, here or in a net a deep step enters,
       that cannot launch for a token in use (``HeldTokens.in_use``);
    5. ``no_binding``: one kept enabled for which no token at its places is in use;
    6. ``held``: a net in a token a firing of the net it rests in holds, which a deep
       step does not enter, has something enabled.

    Each says where it is, from the net asked down, and its words end so, innermost
    first: ``" (in the net 'cabin' of token 1 of place 'Depot')"``, ``" (in the net
    of token 1 of place 'Tills')"`` for a token that is itself a net, ``" (in the net
    of the subnet place 'Desk')"``. A net the words name otherwise, one a token in use
    carries or one across a port, is named by ``name``: as the library's messages name
    it, ``net 'Cabin'`` or ``net '#7'``, unless a caller names nets otherwise (the
    protocol runner, by its nested id)."""

    @staticmethod
    def now(
        net: Net, begun: bool = False, name: Callable[[Net], str] = _Refusals.library_name,
    ) -> Optional[Waiting]:
        """``NetOperations.waiting``: ``None`` where something can launch
        (``can_launch``), else the first kind that holds (``first``). One reading of
        the tree: each net in it begins one (``KeptAnswers.begin``), ``net`` itself
        unless ``begun``, a caller having begun it already."""
        Waits.begin(net, begun)
        if Waits.can_launch(net):
            return None
        return Waits.first(net, name=name)

    @staticmethod
    def at_rest(
        net: Net, maps: Optional[tuple[dict, dict, dict]] = None, stuck: Optional[_Next] = None, begun: bool = False,
        name: Callable[[Net], str] = _Refusals.library_name,
    ) -> Optional[Waiting]:
        """What a run that ends with nothing to launch and nothing in flight in its tree
        waits for (``first``), one reading of the tree begun first, so that a
        transition that reads external state is asked again, of ``net`` itself unless
        ``begun``, the choice that launched nothing having begun it; ``stuck``,
        something due on a clock that stands still that a run given an instant could
        not bring about (``KeptAnswers.due``), is the clock's answer then. ``maps`` are
        the net's (``NetOperations.maps``), when the caller has them."""
        Waits.begin(net, begun)
        return Waits.first(net, maps, stuck, name)

    @staticmethod
    def begin(net: Net, begun: bool) -> None:
        """Begin a reading of ``net``, unless ``begun``, and of every net inside it, at
        any depth (``KeptAnswers._every``)."""
        for each in KeptAnswers._every(net):
            if each is not net or not begun:
                KeptAnswers.begin(each)

    @staticmethod
    def first(
        net: Net, maps: Optional[tuple[dict, dict, dict]] = None, stuck: Optional[_Next] = None,
        name: Callable[[Net], str] = _Refusals.library_name,
    ) -> Optional[Waiting]:
        """The first kind that holds (``Waits``), in a reading begun already."""
        clock = Waits.clock(net, stuck)
        launch = Waits.launch(net, clock)
        if launch is not None:
            return launch
        if clock is not None:
            return clock
        switch = Waits.switch(net)
        if switch is not None:
            return switch
        free, unbound = Waits.tokens(net, maps, (), name)
        if free is not None:
            return free
        if unbound is not None:
            return unbound
        return Waits.held(net, ())

    @staticmethod
    def can_launch(net: Net) -> bool:
        """Whether something can launch now in ``net`` or a net its deep step enters
        (``NestedNets.members``), as its choice would find it: a transition offered
        (``Firable.offer``), one that would be reserved included, or a try due there.
        A net whose choice meets an error counts: a step meets it rather than waits.
        The thread limit and an abandoned function, which refuse a launch where it is
        tried, are not asked."""
        stack, seen = [net], {id(net)}
        while stack:
            current = stack.pop()
            try:
                if Firable._offer(current, NetOperations.maps(current)).offered:
                    return True
            except Exception:
                return True
            reading = ClockStates.reading(current._clock)
            if any(
                (at := Retries.due_at(current, flight)) is not None and at <= reading
                for flight in Retries.between(current)
            ):
                return True
            for member in NestedNets.members(current):
                if id(member.net) not in seen and not KeptAnswers.quiet(member.net):
                    seen.add(id(member.net))
                    stack.append(member.net)
        return False

    # --- the kinds ---

    @staticmethod
    def launch(net: Net, clock: Optional[ClockWaiting]) -> Optional[LaunchWaiting]:
        """The first firing reserved in ``net``, or else in a net inside it, in the order
        the tree is walked, each net's in the order reserved, a firing between tries
        not among them; ``clock`` beside it."""
        from petritype.core.firings import Flights
        for each in Flights.tree(net):
            reserved = Flights.reserved(each)
            if not reserved:
                continue
            first = reserved[0]
            path = Waits.path(net, each)
            firing, transition = first.handle.id, first.transition.name
            return LaunchWaiting(
                words=f"firing {firing} of transition {transition!r} waits for a launch{Waits.where(path)}",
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
        waiting on its own. ``None`` where nothing is."""
        due = stuck
        if due is None:
            if KeptAnswers.tree(net).in_flight:
                return None
            reading = ClockStates.reading(net._clock)
            found = TimedTransitions.earliest(net, after=reading, passive=True)
            if found is None:
                return None
            recheck = KeptAnswers.recheck_first(net, after=reading)
            due = recheck if recheck is not None and recheck.at < found.at else found
        path = Waits.path(net, due.net)
        name = due.transition
        when = ClockStates.words(ClockStates.instant(due.at))
        switched_off = False
        if due.kind == "due":
            words = f"transition {name!r} is due to fire at {when}"
        elif due.kind == "recheck":
            words = f"transition {name!r} is due to be asked again at {when}"
        elif due.kind == "try":
            words = f"the next try of firing {due.firing} of transition {name!r} is due at {when}"
        else:
            flight = due.net._live.get(due.firing) if due.firing is not None else None
            switched_off = flight is not None and flight.firing_ids.next_try_ms is not None \
                and name in due.net.switched_off
            if switched_off:
                words = f"{Waits.switch_words(due.firing, name)}, and reaches its net_time_deadline at {when}"
            else:
                words = f"firing {due.firing} of transition {name!r} reaches its net_time_deadline at {when}"
        return ClockWaiting(
            words=f"waits for the clock: {words}{Waits.where(path)}", at=ClockStates.instant(due.at),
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
                        words=f"{Waits.switch_words(firing, transition)}{Waits.where(path)}",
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
    ) -> tuple[Optional[FreeTokenWaiting], Optional[NoBindingWaiting]]:
        """The first transition of ``net``, or of a net its deep step enters, at
        ``path`` from the net asked, kept enabled and unable to launch for a token in
        use (``HeldTokens.in_use``), and the first so kept for which no token at its
        places is in use, a search for a launch finding no binding: the nets in the
        order the tree is walked, each net's transitions in declaration order. A
        token in use anywhere comes before no binding anywhere."""
        unbound: Optional[NoBindingWaiting] = None
        for transition, answer in zip(net.transitions, KeptAnswers.all(net, maps).values()):
            if answer.binding is None or answer.launchable:
                continue
            found = HeldTokens.in_use(net, transition, answer.binding)
            if found is not None:
                return Waits.free_token(transition.name, path, found, name), unbound
            if unbound is None:
                unbound = NoBindingWaiting(
                    words=(
                        f"transition {transition.name!r} is enabled as last asked, but a search for a launch finds no "
                        f"binding{Waits.where(path)}"
                    ),
                    transition=transition.name, path=path,
                )
        for member in NestedNets.members(net):
            if KeptAnswers.quiet(member.net):
                continue
            inner_free, inner_unbound = Waits.tokens(member.net, None, (*path, member.step), name)
            if inner_free is not None:
                return inner_free, None
            unbound = unbound or inner_unbound
        return None, unbound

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
            words=f"transition {transition!r} waits for a free token: {who}, and {why}{Waits.where(path)}",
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
                    f"{who}{Waits.where(path)}"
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
        """The way from ``net`` down to ``where`` (``Containment.way``), as far as it
        goes where a net on the way rests in no place."""
        found = Containment.way(net, where, partial=True)
        assert found is not None
        return found

    @staticmethod
    def where(path: tuple[PathStep, ...]) -> str:
        """Where ``path`` leads, said after words about the net it leads to, innermost
        first, once for each step."""
        words = ""
        for step in reversed(path):
            if step.is_subnet:
                at = f"the net of the subnet place {step.place!r}"
            elif step.net:
                at = f"the net {step.net!r} of token {step.token} of place {step.place!r}"
            else:
                at = f"the net of token {step.token} of place {step.place!r}"
            words += f" (in {at})"
        return words
