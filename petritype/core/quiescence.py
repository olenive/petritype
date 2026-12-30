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

import collections
import itertools
import typing
from dataclasses import dataclass
from typing import Any, Iterator, Mapping, Optional, Sequence

from petritype.core.filters import QUIESCENT, GuardParts
from petritype.core.net_components import (
    _ArcLimits, _Asks, _ByKey, _NETS_BY_ID, _paired_values, _piece_numbers, _place_words, Arcs, Batches, Containment, FailureInside, HeldTokens, InputArc,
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


class _Pairs:
    """The pairs that the ``same_key`` parts of the guard of ``transition`` make of its arcs, and
    the tokens of ``net`` that pair along them, as ``notes`` have asked the filters of the arcs
    (``Reads._keeps_short``). Of two arcs paired, the one declared later is looked up by the keys
    of a token of the other, its ``source``; it has one source alone."""

    def __init__(self, net: Net, transition: Transition, notes: Mapping[Any, Any]) -> None:
        self.net, self.transition, self.notes = net, transition, notes
        self.arcs = {arc.name: arc for arc in transition.inputs}
        self.places = NetOperations.maps(net)[0]
        order = {arc.name: at for at, arc in enumerate(transition.inputs)}
        self.keys: dict[str, tuple[str, list[tuple[str, str]]]] = {}  # by a later arc, its source and both keys
        for part in GuardParts.of(transition.guard) if transition.guard is not None else ():
            if part.function == "same_key":
                first, second = sorted(part.arcs or (), key=lambda side: order[side.arc])
                self.keys.setdefault(second.arc, (first.arc, []))[1].append((first.key, second.key))

    def _values(self, place: Place, index: int, keys: list[str]) -> Optional[tuple]:
        from petritype.core.keys import Keys  # the module imports this one

        return _paired_values(place, index, place._tokens[index], keys, Keys)

    def source(self, arc: InputArc) -> Optional[InputArc]:
        found = self.keys.get(arc.name)
        return None if found is None else self.arcs[found[0]]

    def later(self, arc: InputArc) -> list[InputArc]:
        """The arcs whose source ``arc`` is."""
        return [self.arcs[name] for name, (source, _keys) in self.keys.items() if source == arc.name]

    def looked_up(self, arc: InputArc) -> Any:
        """By what ``arc`` is looked up: its source and the keys of both."""
        return self.keys.get(arc.name)

    def _with(self, arc: InputArc, index: int, other: InputArc) -> Iterator[int]:
        """The tokens that the filter of ``other`` accepts and that pair with the token of ``arc``
        at ``index``, oldest first. No token pairs with itself."""
        found_of_arc = self.keys.get(arc.name)
        if found_of_arc is not None and found_of_arc[0] == other.name:
            keys = [(mine, theirs) for theirs, mine in found_of_arc[1]]
        else:
            keys = self.keys[other.name][1]
        place, on = self.places[arc.place], self.places[other.place]
        values = self._values(place, index, [mine for mine, _theirs in keys])
        if values is None:
            return
        offered = self._by_key(other, on, [theirs for _mine, theirs in keys]).of(values)
        at = 0
        while (found := offered.at(at)) is not None:
            if on is not place or found != index:
                yield found
            at += 1

    def _by_key(self, arc: InputArc, place: Place, keys: list[str]) -> _ByKey:
        """What the search has looked up of ``arc`` by ``keys``, or else will."""
        noted = typing.cast(dict, self.notes)
        key = ("looked up", id(arc.filter), id(place), *keys)
        found = noted.get(key)
        if found is None:
            found = noted[key] = _ByKey(_Asks.accepted(noted, arc, place, self.net.params), keys)
        return found

    def has_one(self, arc: InputArc, index: int, other: InputArc) -> bool:
        return next(self._with(arc, index, other), None) is not None

    def _accepted(self, arc: InputArc) -> Iterator[int]:
        accepted, at = _Asks.accepted(typing.cast(dict, self.notes), arc, self.places[arc.place], self.net.params), 0
        while (found := accepted.at(at)) is not None:
            yield found
            at += 1

    def enough_for_later(self, source: InputArc, arc: InputArc, needs: int) -> bool:
        """Whether ``arc`` finds ``needs`` tokens beside those of its ``source``: of the key of one
        of them, or, in a batch firing, whose each time has a token of its own along a source that
        takes, of the keys of them all."""
        a_key_each_time = self.transition.batch and source.does == "take"
        found: set[int] = set()
        for index in self._accepted(source):
            if not a_key_each_time:
                found.clear()
            found.update(itertools.islice(self._with(source, index, arc), needs))
            if len(found) >= needs:
                return True
        return False

    def enough_for_earlier(self, arc: InputArc, later: Sequence[InputArc], needs: int) -> bool:
        """Whether ``arc`` finds ``needs`` tokens that each ``later`` arc has one to pair with, and
        of one key where that one reads, since it has one token for every time of a batch firing."""
        place, found = self.places[arc.place], collections.Counter[Any]()
        read = [theirs for each in later if each.does != "take" for theirs, _mine in self.keys[each.name][1]]
        for index in self._accepted(arc):
            if not all([self.has_one(arc, index, each) for each in later]):
                continue
            key = self._values(place, index, read) if read else ()
            found[key] += 1
            if found[key] >= needs:
                return True
        return False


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
        to it, where its filter accepts fewer tokens than the arc needs (``_needs``), or than it
        needs together with the other arcs that have the same filter at the place: no token is
        given to two arcs. A search may end before it has come to each token, so the filter is
        asked of the rest, until it has accepted enough.

        Of an arc that ``same_key`` pairs only the tokens with one to pair with count
        (``_Pairs``), since no other is of use to it, whichever of the two arcs is declared
        first. Where none of the tokens refused has one, the other arc is short too, and an arc
        declared first is judged by itself."""
        refused = sorted(Reads._failed(arc, place, notes, True))
        if not refused:
            return None
        alike = [
            each for each in transition._token_inputs
            if each.does != "inhibit" and each.place == arc.place and each.filter == arc.filter
        ]
        pairs = _Pairs(net, transition, notes)
        needs = Reads._needs(net, transition, arc)
        together = sum([Reads._needs(net, transition, each) for each in alike])

        def short_together() -> bool:
            return together > 0 and _Asks.accepted(notes, arc, place, net.params).at(together - 1) is None

        source = pairs.source(arc)
        if source is not None:
            refused = [index for index in refused if pairs.has_one(arc, index, source)]
            # The arcs that are looked up by the same keys of the same token share its tokens.
            by = pairs.looked_up(arc)
            shared = sum([Reads._needs(net, transition, each) for each in alike if pairs.looked_up(each) == by])
            if not refused:
                return None
            short = not pairs.enough_for_later(source, arc, shared) or (together > shared and short_together())
            return refused[0] if short else None
        later = pairs.later(arc)
        paired = [index for index in refused if all([pairs.has_one(arc, index, each) for each in later])] if later else []
        if paired:
            short = not pairs.enough_for_earlier(arc, later, needs) or (together > needs and short_together())
            return paired[0] if short else None
        return refused[0] if short_together() else None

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
