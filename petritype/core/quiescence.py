"""The key ``quiescent`` of a token at a place that holds nets (``rules/nets-inside-nets.md``
24): true when every net the token carries is quiescent.

A net is quiescent when no transition is enabled and no firing is under way in it and in
every net inside it, at any depth. A firing is under way while it is reserved, in flight or
between tries, and while a function it abandoned has not been told returned. In a net in a
passive place, or in any net inside that one, enabled transitions do not count, since only
the program fires them. The key is judged from the place the token rests in and the places
deeper down: a passive place further out changes nothing.

The key is worked out only when something reads it: the filter of an arc as the search comes
to a token, a query, and a reader of a state at a place that shows it (``Quiescence.shown``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence

from petritype.core.filters import QUIESCENT, GuardParts
from petritype.core.net_components import (
    _ArcLimits, _Asks, _NETS_BY_ID, _piece_numbers, _place_words, Arcs, Batches, Containment, FailureInside, HeldTokens, InputArc,
    KeptAnswerError, KeptAnswers, NestedNets, Net, NetOperations, Place, Port, QuantitativePlace, Transition,
)


@dataclass(frozen=True)
class Failed:
    """The function that failed as a net inside was judged: the net, its transition and
    what the function raised."""

    net: Net
    transition: str
    error: Exception


@dataclass(frozen=True)
class Verdict:
    """Whether a net, or every net of a token, is ``quiescent``. ``lasting``: until a change
    of one of the nets; otherwise the verdict rests on a function that reads external state or
    on one that failed, and holds within one piece of work. ``failed`` is the first function
    that failed, where that alone makes the key false."""

    quiescent: bool
    lasting: bool = True
    failed: Optional[Failed] = None


@dataclass
class Read:
    """One reading of the key in the working out of an answer (``Reads``): the token at
    ``index`` of ``place``, what was found of it, and whether the filter ``refused`` the token
    for that."""

    place: Place
    index: int
    token: Any
    verdict: Verdict
    refused: bool


class Quiescence:
    """Functions that work out whether nets are quiescent. A verdict is kept with the net it is
    of, for as long as its count of changes stands (``Net._gen``), which moves with each
    change in it or in a net inside it, a place that becomes passive or stops being so among
    them (``KeptAnswers.passive_changed``)."""

    @staticmethod
    def new_piece() -> int:
        """The number of a piece of work that begins now (``Net._piece``), for a reading that
        begins none of its own net: a query, or a program's own look at a token's keys."""
        return next(_piece_numbers)

    @staticmethod
    def shown(net: Optional[Net], place: Place) -> bool:
        """Whether the state of ``net`` shows the key at ``place``, a place of its own or a port of
        one of its subnets: an arc of ``net`` itself has a filter there that names it."""
        return place.nested and net is not None and id(place) in KeptAnswers.index(net).by_quiescent

    @staticmethod
    def of_token(place: Place, token: Any, piece: int) -> Verdict:
        """The key of ``token``, which rests in ``place`` or was taken from it, read in the piece
        of work numbered ``piece``: a function that reads external state, or that failed, is
        asked once in it. No function is asked while a firing is under way in one of the
        token's nets, nor where the place is passive."""
        carried = list(Containment.carried(token))
        if any([Quiescence._under_way(inner) for inner in carried]):
            return Verdict(False)
        if place.stepping == "passive":
            return Verdict(True)
        return Quiescence._together(carried, piece)

    @staticmethod
    def value(place: Place, token: Any, piece: int) -> bool:
        """The key itself (``of_token``)."""
        return Quiescence.of_token(place, token, piece).quiescent

    @staticmethod
    def passes(place: Place, token: Any, piece: int, wanted: bool) -> bool:
        """Whether the key is ``wanted`` (``of_token``)."""
        return Quiescence.of_token(place, token, piece).quiescent == wanted

    @staticmethod
    def _under_way(net: Net) -> bool:
        """Whether a firing is under way in ``net`` or a net inside it, passive places included."""
        tree = KeptAnswers.tree(net)
        return tree.in_flight or tree.reserved or tree.abandoned

    @staticmethod
    def _together(nets: Sequence[Net], piece: int) -> Verdict:
        """The verdict of ``nets``, in none of which a firing is under way. What makes one of
        them other than quiescent for certain ends the look; a function that failed does not,
        since the answer of another may make its own unneeded."""
        lasting = True
        failed: Optional[Failed] = None
        for net in nets:
            verdict = Quiescence._of_net(net, piece)
            if not verdict.quiescent and verdict.failed is None:
                return verdict
            lasting = lasting and verdict.lasting
            failed = failed or verdict.failed
        return Verdict(True) if lasting else Verdict(failed is None, False, failed)

    @staticmethod
    def _of_net(net: Net, piece: int) -> Verdict:
        """The verdict of ``net``, from what it keeps where that still holds."""
        kept = net._quiescent
        holds = kept is not None and kept[0] == net._gen and (kept[2].lasting or kept[1] >= piece)
        if kept is not None and holds and not net._check:
            return kept[2]
        before = net._gen
        verdict = Quiescence._worked_out(net, piece)
        if kept is not None and holds:
            KeptAnswers.agrees(net, "whether it is quiescent", kept[2].quiescent, verdict.quiescent)
        if net._gen == before:  # nothing changed meanwhile, from another thread say
            net._quiescent = (before, piece, verdict)
        return verdict

    @staticmethod
    def _worked_out(net: Net, piece: int) -> Verdict:
        """The verdict of ``net``: its own transitions in the order declared, then the nets
        inside it that rest in places other than passive ones, in walk order. The net's part of
        the piece of work begins here unless it has begun already."""
        if net._piece < piece:
            KeptAnswers.begin(net, piece=piece)
        maps = NetOperations.maps(net)
        held = None
        lasting = True
        failed: Optional[Failed] = None
        for transition in net.transitions:
            kept = net._kept.get(transition.name)
            if held is None and (kept is None or not KeptAnswers._holds(net, kept)):
                held = HeldTokens.by_place(net, maps[0])
            try:
                answer = KeptAnswers.answer(net, transition, maps, held, ranked=False)
            except KeptAnswerError:
                raise
            except Exception as error:
                lasting = False
                failed = failed or Failed(net, transition.name, error)
                continue
            if answer.binding is not None:
                return Verdict(False, answer.epoch is None)
            lasting = lasting and answer.epoch is None
        if KeptAnswers.index(net).holds_nets:
            below = Quiescence._together([
                inner for _step, inner in NestedNets._walk_places([
                    place for place in net.places
                    if not isinstance(place, QuantitativePlace) and NestedNets.holds_nets_in(place) and place.stepping != "passive"
                ])
            ], piece)
            if not below.quiescent and below.failed is None:
                return below
            lasting = lasting and below.lasting
            failed = failed or below.failed
        return Verdict(True) if lasting else Verdict(failed is None, False, failed)


class Reads:
    """Functions over the readings of the key that an answer of a transition rests on, which
    its notes hold (``_Answer.notes``). A change in a carried net drops the answer
    (``KeptAnswers.changed``). A verdict that is not lasting holds within one piece of work, so
    such an answer is one of its piece of work alone, and stands in the next if each token
    reads the same there: then no function of the transition itself is asked again."""

    NOTED = "quiescent"

    @staticmethod
    def reader(arc: InputArc, place: Place) -> Optional[Net]:
        """The net whose arc ``arc`` is on ``place``: the place's own, or for a port that an arc
        of the net around names, that net."""
        owner = None if place._net is None else _NETS_BY_ID.get(place._net)
        return KeptAnswers._around_the_port(owner) if owner is not None and isinstance(arc.place, Port) else owner

    @staticmethod
    def read(notes: Optional[dict], arc: InputArc, place: Place, index: int, wanted: bool) -> bool:
        """Whether the key of the token at ``index`` of ``place`` is ``wanted``, asked by a part of
        the filter of ``arc`` that refuses the token otherwise, in the piece of work under way of
        its net, and noted in ``notes`` where given."""
        net, token = Reads.reader(arc, place), place._tokens[index]
        verdict = Quiescence.of_token(place, token, 0 if net is None else net._piece)
        if notes is not None:
            notes.setdefault(Reads.NOTED, {})[(id(arc.filter), id(place), index)] = Read(
                place, index, token, verdict, verdict.quiescent != wanted,
            )
        return verdict.quiescent == wanted

    @staticmethod
    def pass_with_the_piece(notes: Mapping[Any, Any]) -> bool:
        """Whether a reading in ``notes`` holds within one piece of work alone."""
        reads = notes.get(Reads.NOTED)
        return reads is not None and any([not read.verdict.lasting for read in reads.values()])

    @staticmethod
    def stand(net: Net, notes: Mapping[Any, Any]) -> bool:
        """Whether each token reads the same in the piece of work ``net`` has begun since; what
        is found of it is noted in place of what was."""
        for read in (notes.get(Reads.NOTED) or {}).values():
            if read.verdict.lasting:
                continue
            verdict = Quiescence.of_token(read.place, read.token, net._piece)
            if verdict.quiescent != read.verdict.quiescent:
                return False
            read.verdict = verdict
        return True

    @staticmethod
    def failure(net: Net, transition: Transition, notes: Mapping[Any, Any]) -> Optional[FailureInside]:
        """The token whose key is false on account of a function that failed, where that holds
        ``transition`` back: the first of the first of its arcs, in declaration order, that is short
        of tokens for it (``_keeps_short``) or, an inhibitor arc, closed by it (``_closes``). Read
        from the ``notes`` of an answer with no binding, and a filter is asked only of tokens that
        no search came to. Where it fails of one, nothing says whether the key is the reason:
        ``None``."""
        reads = notes.get(Reads.NOTED)
        if not reads:
            return None
        places = NetOperations.maps(net)[0]
        for arc in transition._token_inputs:
            if arc.filter is None or not arc.filter.names_quiescent:
                continue
            place = places[arc.place]
            holds_back = Reads._closes if arc.does == "inhibit" else Reads._keeps_short
            try:
                index = holds_back(net, transition, arc, place, notes)
            except KeptAnswerError:
                raise
            except Exception:
                return None
            if index is None:
                continue
            failed, token = reads[id(arc.filter), id(place), index].verdict.failed, place._tokens[index]
            carried = next(
                inner for inner in Containment.carried(token) if Containment.way(inner, failed.net) is not None
            )
            below = Containment.way(carried, failed.net) or ()
            token_id = place._token_ids[index]
            return FailureInside(
                place=arc.place, token=token_id,
                path=(*Containment.way_into(arc.place, token_id, Containment.name_in(token, carried)), *below),
                transition=failed.transition, error=failed.error,
            )
        return None

    @staticmethod
    def _failed(arc: InputArc, place: Place, notes: Mapping[Any, Any], refused: bool) -> set[int]:
        """The index of each token of ``place`` whose key is false on account of a function that
        failed, and that the filter of ``arc`` ``refused`` for it, or did not."""
        return {
            index for (filter, at, index), read in notes[Reads.NOTED].items()
            if filter == id(arc.filter) and at == id(place) and read.refused is refused and read.verdict.failed is not None
        }

    @staticmethod
    def _keeps_short(net: Net, transition: Transition, arc: InputArc, place: Place, notes: Mapping[Any, Any]) -> Optional[int]:
        """The first token ``arc``, which takes or reads, refused for such a key as the search came
        to it, where its filter accepts fewer tokens than the arcs with that filter at the place
        need together (``_needs``): no token is given to two arcs. For an arc that ``same_key``
        pairs, the tokens of one key are judged first, by what it needs together with the arc it
        is paired with, if that one shares its place and its filter. A search may end before it has
        come to each token, so the filter is asked of the rest, until it has accepted enough."""
        refused = Reads._failed(arc, place, notes, True)
        if not refused:
            return None
        sharing = [
            each for each in transition._token_inputs
            if each.does != "inhibit" and each.place == arc.place and each.filter == arc.filter
        ]
        pairs = [
            {side.arc for side in part.arcs or ()} for part in GuardParts.of(transition.guard) if part.function == "same_key"
        ] if transition.guard is not None else []
        tied = [each for each in sharing if each is arc or any([{arc.name, each.name} == pair for pair in pairs])]
        filters = {id(each.filter) for each in tied}
        offered: list[Any] = [
            each for key, found in notes.items()
            if isinstance(key, tuple) and key[0] == "looked up" and key[1] in filters and key[2] == id(place)
            for each in found.offered.values()
        ] if any([arc.name in pair for pair in pairs]) else []
        if offered:
            needs = sum([Reads._needs(net, transition, each) for each in tied])
            of_the_keys = refused.intersection([index for each in offered for index in each.listed])
            if of_the_keys and all([each.at(needs - 1) is None for each in offered]):
                return min(of_the_keys)
            if len(tied) == len(sharing):
                return None
        needs = sum([Reads._needs(net, transition, each) for each in sharing])
        accepted = _Asks.accepted(notes, arc, place, net.params)
        return min(refused) if needs and accepted.at(needs - 1) is None else None

    @staticmethod
    def _closes(net: Net, transition: Transition, arc: InputArc, place: Place, notes: Mapping[Any, Any]) -> Optional[int]:
        """The first token the inhibitor arc ``arc`` counts for such a key, where the arc is closed
        and would be met were each such key true. The search left off at the token that closed it, so
        the filter is asked of the rest, until enough others close it."""
        if not Reads._failed(arc, place, notes, False):
            return None
        threshold = Arcs.weight(arc)
        assert threshold != "all", "an inhibitor arc's count is a number"
        accepted = _Asks.accepted(notes, arc, place, net.params)
        counted: list[int] = []
        others = 0
        while others < threshold and (index := accepted.at(len(counted) + others)) is not None:
            if notes[Reads.NOTED][id(arc.filter), id(place), index].verdict.failed is None:
                others += 1
            else:
                counted.append(index)
        return counted[0] if counted and others < threshold <= others + len(counted) else None

    @staticmethod
    def _needs(net: Net, transition: Transition, arc: InputArc) -> int:
        """The fewest tokens ``arc`` of ``transition``, which takes or reads, must be handed: for
        one that takes along a batch transition, those of its least times."""
        weight = Arcs.weight(arc)
        least = _ArcLimits.least(arc, net.params) if weight == "all" else weight
        return least * (Batches.least(transition) if arc.does == "take" else 1)

    @staticmethod
    def words(failure: FailureInside) -> str:
        """``failure`` in the words that end a refusal to fire the transition it holds back."""
        return (
            f"key {QUIESCENT!r} of token {failure.token} at {_place_words(failure.place)} is false because transition "
            f"{failure.transition!r} in its net could not be judged: {type(failure.error).__name__}: {failure.error}"
        )
