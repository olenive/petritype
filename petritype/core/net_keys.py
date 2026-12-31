"""The keys that the library gives a token at a place that holds nets
(``rules/nets-inside-nets.md`` 24 and 25): ``quiescent``, true when every net the token carries is
quiescent (``Quiescence``), and ``completed``, true when every net it carries that declares
completion criteria meets them, and absent where none declares any (``Completion``).

Both are worked out, kept and told of in one way (``NetKeys``), and each is worked out only when
something reads it: the filter of an arc as the search comes to a token, that of a completion
criterion, a query, and a reader of a state at a place that shows it (``NetKeys.shown``).
"""

from __future__ import annotations

import collections
import functools
import itertools
import typing
from collections.abc import Hashable
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional, Sequence

from petritype.core.filters import COMPLETED, QUIESCENT, GuardParts
from petritype.core.net_components import (
    _ArcLimits, _Asks, _ByKey, _Holdings, _KeptKeys, _named, _NETS_BY_ID, _paired_values, _piece_numbers, _place_words, _ReachedInto, Arcs, Batches, CompletionCriterion,
    Containment, FailureInside, HeldTokens, InputArc, KeptAnswerError, KeptAnswers, NestedNets, Net, NetOperations, Place, PlaceKey,
    PlaceLimits, Port, QuantitativePlace, SubnetPlace, Transition, WaitingToken, WholeSubnets,
)
from petritype.core.quantities import QuantityJudging


@dataclass(frozen=True)
class Failed:
    """The function that failed as a net was judged: the net, what the function raised, and
    whose it is: the ``transition``'s, by name, or that of the completion criterion on the place
    ``criterion``."""

    net: Net
    error: Exception
    transition: Optional[str] = None
    criterion: Optional[PlaceKey] = None


@dataclass(frozen=True)
class Verdict:
    """One of the library's keys, of a net or of a token: its ``value``, ``None`` where it is
    absent. ``lasting``: until a change of one of the nets; otherwise the verdict rests on a
    function that reads external state or on one that failed, and holds within one piece of work.
    ``failed`` is the first function that failed, where that alone makes the key false."""

    value: Optional[bool]
    lasting: bool = True
    failed: Optional[Failed] = None


# Of each value a key may have, ``None`` where it is absent, whether what asks for it takes the token.
Taken = Mapping[Optional[bool], bool]


@dataclass
class Read:
    """One reading of a key in the working out of an answer (``Reads``): the token at
    ``index`` of ``place``, what was found of it, which values the filter takes, and so whether it
    ``refused`` the token for that."""

    place: Place
    index: int
    token: Any
    verdict: Verdict
    takes: Taken

    @property
    def refused(self) -> bool:
        return not self.takes[self.verdict.value]


class NetKeys:
    """Functions that work out the library's keys (``NET_KEYS``). A verdict is kept with the net it
    is of, for as long as its count of changes stands (``Net._gen``), which moves with each
    change in it or in a net inside it, a place whose nets become driven or stop being so
    among them (``KeptAnswers.driven_changed``)."""

    @staticmethod
    def new_piece() -> int:
        """The number of a piece of work that begins now (``Net._piece``), for a reading that
        begins none of its own net: a query, or a program's own look at a token's keys."""
        return next(_piece_numbers)

    @staticmethod
    def shown(net: Optional[Net], place: Place) -> tuple[str, ...]:
        """The keys that the state of ``net`` shows at ``place``, a place of its own or a port of
        one of its subnets: those that a filter of an arc of ``net`` itself names there."""
        return () if net is None or not place.nested else KeptAnswers.index(net).net_keys_shown.get(id(place), ())

    @staticmethod
    def of_token(name: str, place: Place, token: Any, piece: int) -> Verdict:
        """The key ``name`` of ``token``, which rests in ``place`` or was taken from it, read in the
        piece of work numbered ``piece``: a function that reads external state, or that failed, is
        asked once in it."""
        carried = Containment.carried(token)
        return Completion.of_nets(carried, piece) if name == COMPLETED else Quiescence.of_nets(carried, place, piece)

    @staticmethod
    def value(name: str, place: Place, token: Any, piece: int) -> Optional[bool]:
        """The key itself (``of_token``), ``None`` where it is absent."""
        return NetKeys.of_token(name, place, token, piece).value

    @staticmethod
    def values(names: Iterable[str], place: Place, token: Any, piece: int) -> dict[str, bool]:
        """The keys ``names``, each absent one left out."""
        found = {name: NetKeys.value(name, place, token, piece) for name in names}
        return {name: value for name, value in found.items() if value is not None}

    @staticmethod
    def passes(place: Place, token: Any, piece: int, name: str, takes: Taken) -> bool:
        """Whether the key ``name`` is one of the values that ``takes`` (``read``)."""
        return takes[NetKeys.read(name, place, token, piece, takes).value]

    @staticmethod
    def read(name: str, place: Place, token: Any, piece: int, takes: Taken) -> Verdict:
        """The key ``name``, for something that ``takes`` only some of its values: where it takes true
        and false alike, whether the key is there at all is told without working it out."""
        if takes[True] is takes[False] and not Completion.absent(name, token):
            return Verdict(True)
        return NetKeys.of_token(name, place, token, piece)

    @staticmethod
    def together(verdicts: Iterable[Verdict]) -> Verdict:
        """The verdict of all of ``verdicts``, each worked out as it is come to: true where each is.
        One that is false for certain ends the look; a function that failed does not,
        since another may make its answer unneeded."""
        lasting = True
        failed: Optional[Failed] = None
        for verdict in verdicts:
            if verdict.value is False and verdict.failed is None:
                return verdict
            lasting = lasting and verdict.lasting
            failed = failed or verdict.failed
        return Verdict(failed is None, lasting and failed is None, failed)

    @staticmethod
    def of_net(name: str, net: Net, piece: int) -> Verdict:
        """The verdict of ``net``, from what it keeps where that still holds."""
        stamp = Completion.stamp(net) if name == COMPLETED else net._gen
        kept = net._net_keys.get(name)
        holds = kept is not None and kept[0] == stamp and (kept[2].lasting or kept[1] >= piece)
        if kept is not None and holds and not net._check:
            return kept[2]
        if net._piece < piece:
            KeptAnswers.begin(net, piece=piece)  # its part of the piece of work
        worked_out = Completion.worked_out if name == COMPLETED else Quiescence.worked_out
        verdict = worked_out(net, piece)
        if kept is not None and holds:
            KeptAnswers.agrees(net, f"whether it is {name}", kept[2].value, verdict.value)
        if stamp == (Completion.stamp(net) if name == COMPLETED else net._gen):  # nothing changed meanwhile, from another thread say
            net._net_keys[name] = (stamp, piece, verdict)
        return verdict


class Quiescence:
    """Functions that work out whether nets are quiescent (``rules/nets-inside-nets.md`` 24).

    A net is quiescent when no transition is enabled and no firing is under way in it and in
    every net inside it, at any depth. A firing is under way while it is reserved, in flight or
    between tries, and while a function it abandoned has not been told returned. In a driven
    net, or in any net inside it, enabled transitions do not count, since only
    the program fires them. The key is judged from the place the token rests in and the places
    deeper down: a driven place further out changes nothing."""

    @staticmethod
    def of_nets(nets: Sequence[Net], place: Place, piece: int) -> Verdict:
        """The key of a token at ``place`` that carries ``nets``. No function is asked while a
        firing is under way in one of them, nor where they are driven."""
        if any([Quiescence._under_way(inner) for inner in nets]):
            return Verdict(False)
        if place.autonomous is False:
            return Verdict(True)
        return NetKeys.together(NetKeys.of_net(QUIESCENT, inner, piece) for inner in nets)

    @staticmethod
    def _under_way(net: Net) -> bool:
        """Whether a firing is under way in ``net`` or a net inside it, driven ones included."""
        tree = KeptAnswers.tree(net)
        return tree.in_flight or tree.reserved or tree.abandoned

    @staticmethod
    def worked_out(net: Net, piece: int) -> Verdict:
        """The verdict of ``net``, in which no firing is under way: its own transitions in the
        order declared, then the nets inside it that are autonomous, in walk order."""
        return NetKeys.together(itertools.chain(Quiescence._of_transitions(net), Quiescence._of_nets_inside(net, piece)))

    @staticmethod
    def _of_transitions(net: Net) -> Iterator[Verdict]:
        """Of each transition of ``net``, whether it leaves the net quiescent."""
        maps = NetOperations.maps(net)
        held = None
        for transition in net.transitions:
            kept = net._kept.get(transition.name)
            if held is None and (kept is None or not KeptAnswers._holds(net, kept)):
                held = HeldTokens.by_place(net, maps[0])
            try:
                answer = KeptAnswers.answer(net, transition, maps, held, ranked=False)
            except KeptAnswerError:
                raise
            except Exception as error:
                yield Verdict(False, False, Failed(net, error, transition=transition.name))
                continue
            yield Verdict(answer.binding is None, answer.epoch is None)

    @staticmethod
    def _of_nets_inside(net: Net, piece: int) -> Iterator[Verdict]:
        if KeptAnswers.index(net).holds_nets:
            for _step, inner in NestedNets._walk_places([
                place for place in net.places
                if not isinstance(place, QuantitativePlace) and NestedNets.holds_nets_in(place) and place.autonomous
            ]):
                yield NetKeys.of_net(QUIESCENT, inner, piece)


@dataclass
class _Answered:
    """What the filter of a completion criterion answered of one token, kept by the net under the
    token's id until a change reaches the criterion's place, a net that a token there carries, or a
    parameter that the filter names (``KeptAnswers.criterion``): whether it ``accepts`` the token,
    and where it failed, or read a key that rests on a function that did, what ``failed``. An answer
    that is not ``lasting`` holds within ``piece``."""

    accepts: bool
    lasting: bool
    piece: int
    failed: Optional[Failed] = None


class _Counts:
    """What ``at_most`` of a criterion counts at a place: the tokens present that its filter accepts, and,
    of each firing under way, the most tokens it may leave there that the filter accepts or that it has not seen
    (``_Holdings.at_most``), and of the firing around that took the net, the most it may add to them (``_ReachedInto.at_most``).
    Of the tokens that firings took, only those told to it (``accepted``) count as accepted."""

    def __init__(
        self, holdings: Sequence[_Holdings], reached: Sequence[_ReachedInto], present: int,
        seen: Optional[Sequence[dict[str, int]]] = None,
    ) -> None:
        self.holdings, self.reached, self.present = holdings, reached, present
        self.seen = [{} for _each in holdings] if seen is None else [dict(each) for each in seen]
        self.left = [each.at_most(counted) for each, counted in zip(holdings, self.seen)]
        self.total = None if any([left is None for left in self.left]) else sum([left or 0 for left in self.left])

    def copy(self) -> "_Counts":
        return _Counts(self.holdings, self.reached, self.present, self.seen)

    def all(self) -> "_Counts":
        """With every token that a firing took accepted."""
        return _Counts(self.holdings, self.reached, self.present, [each.out for each in self.holdings])

    def accepted(self, position: int, arc: str) -> None:
        """The filter accepts one more of the tokens that ``arc`` of the firing at ``position`` took."""
        counted, before = self.seen[position], self.left[position]
        counted[arc] = counted.get(arc, 0) + 1
        after = self.left[position] = self.holdings[position].at_most(counted)
        if self.total is not None and before is not None and after is not None:
            self.total += after - before

    def above(self, accepted: int, most: int) -> bool:
        """Whether more than ``most`` count, with ``accepted`` of the tokens present accepted."""
        added = [each.at_most(self.present, accepted) for each in self.reached]
        return self.total is None or any([each is None for each in added]) or accepted + self.total + sum([each or 0 for each in added]) > most


class Completion:
    """Functions that work out whether nets are completed (``rules/nets-inside-nets.md`` 25).

    A net is completed while every criterion it declares is met. A criterion goes by the three
    counts of ``rules/places.md`` 4. ``at_least`` is met by what is present alone, and ``at_most``
    counts what is present, out and coming. So a net is never told completed while a firing under
    way may still undo it. What is coming is the most that a firing may still put, beyond what it
    took from the place, also where the place has no capacity and so no room is reserved; a firing
    that may put any number leaves no ``at_most`` met. A criterion's filter is asked of the tokens
    present and of those that firings took, and what is coming counts as if it accepted that. So what a
    firing took makes up for what it may put only as far as the filter accepts it, but for a token that it
    passes back unchanged, which is no other (``_Counts``)."""

    @staticmethod
    def absent(name: str, token: Any) -> bool:
        """Whether the key ``name`` is absent from ``token``: ``completed`` alone is, where no net it carries
        declares criteria."""
        return name == COMPLETED and not any([inner.completion_criteria for inner in Containment.carried(token)])

    @staticmethod
    def of_nets(nets: Sequence[Net], piece: int) -> Verdict:
        """The key of a token that carries ``nets``: absent where none declares criteria."""
        declare = [inner for inner in nets if inner.completion_criteria]
        return NetKeys.together(NetKeys.of_net(COMPLETED, inner, piece) for inner in declare) if declare else Verdict(None)

    @staticmethod
    def of_the_net(net: Net) -> Optional[bool]:
        """Whether ``net`` is completed, ``None`` where it declares no criteria, in a piece of work of
        its own (``NetOperations.completed``)."""
        return NetKeys.of_net(COMPLETED, net, NetKeys.new_piece()).value if net.completion_criteria else None

    @staticmethod
    def stamp(net: Net) -> Hashable:
        """The state that a verdict of ``net`` holds for: its count of changes, and that of the net
        around where a firing there may have something coming here without a change here: at a port,
        ``net`` being a subnet, or in the net it took with its token (``Reach``)."""
        inside = net._inside
        outer = None if inside is None else _NETS_BY_ID.get(inside[0])
        if inside is None or outer is None or not (net._holds or isinstance(outer.place_named(inside[1]), SubnetPlace)):
            return net._gen
        return net._gen, outer.net_id, outer._gen

    @staticmethod
    def worked_out(net: Net, piece: int) -> Verdict:
        """The verdict of ``net``: its criteria in the order declared. Where the net checks what it keeps
        (``NetOperations.check_kept_answers``), what their filters answered before is compared with what
        they answer afresh."""
        def met(kept: bool) -> Verdict:
            return NetKeys.together(
                Completion._of_criterion(net, criterion, KeptAnswers.criterion(net, position) if kept else {}, piece)
                for position, criterion in enumerate(net.completion_criteria)
            )

        verdict = met(True)
        if net._check:
            KeptAnswers.agrees(net, "whether it is completed, by what its criteria's filters answered,", verdict.value, met(False).value)
        return verdict

    @staticmethod
    def _of_criterion(net: Net, criterion: CompletionCriterion, notes: dict[int, _Answered], piece: int) -> Verdict:
        """Whether ``criterion`` of ``net`` is met; ``notes`` is what its filter answered of each token."""
        place = net.place_named(criterion.place)
        if isinstance(place, QuantitativePlace):
            return Verdict(Completion._amount_meets(criterion, place))
        assert isinstance(place, Place), "a criterion names a place of its net or a port, checked as the net was built"
        firings, reached = PlaceLimits._under_way(place) if criterion.at_most is not None else ([], [])
        present = list(zip(list(place._token_ids), list(place._tokens)))
        least = int(criterion.at_least or 0)
        most = None if criterion.at_most is None else int(criterion.at_most)
        # What ``at_most`` counts at least, whatever the filter says of the tokens it is still to be asked of.
        counts = _Counts([holdings for holdings, _out in firings], reached, len(present))
        if len(present) < least or (most is not None and counts.above(0, most)):
            return Verdict(False)
        if criterion.filter is None or not least:
            fits = most is None or not counts.all().above(len(present), most)
            if criterion.filter is None or fits:
                return Verdict(fits)
        from petritype.core.keys import Keys  # the module imports this one
        # What the filter says of each token, those present first, as far as it bears on the criterion.
        answered = functools.partial(Completion._answered, net, criterion, place, notes, piece)
        sure, doubtful, lasting, failed = 0, 0, True, None
        left = len(present)
        for index, (token_id, token) in enumerate(present):
            if most is None and sure >= least:
                break
            if sure + doubtful + left < least or (most is not None and counts.above(sure, most)):
                return Verdict(False, lasting)
            answer = answered(token_id, token, functools.partial(Keys.kept_at, place, index, token))
            left, lasting, failed = left - 1, lasting and answer.lasting, failed or answer.failed
            sure, doubtful = sure + (answer.failed is None and answer.accepts), doubtful + (answer.failed is not None)
        if most is None:
            return Completion._judged(sure >= least, sure + doubtful >= least, lasting, failed)
        at_worst = counts.copy()  # with each token that no answer was had of accepted
        for position, each in ((position, each) for position, (_holdings, out) in enumerate(firings) for each in out):
            if counts.above(sure, most):
                break
            held = functools.partial(_KeptKeys.held, place, each.firing_ids, each.arc, each.position)
            answer = answered(each.token_id, each.token, held)
            lasting, failed = lasting and answer.lasting, failed or answer.failed
            if answer.failed is None and answer.accepts:
                counts.accepted(position, each.arc)
            if answer.failed is not None or answer.accepts:
                at_worst.accepted(position, each.arc)
        # Of the tokens present that no answer was had of, ``at_least`` needs so many accepted.
        needed = max(least - sure, 0)
        return Completion._judged(
            not needed and not counts.above(sure, most) and not at_worst.above(sure + doubtful, most),
            needed <= doubtful and not counts.above(sure + needed, most), lasting, failed,
        )

    @staticmethod
    def _judged(met: bool, may_be: bool, lasting: bool, failed: Optional[Failed]) -> Verdict:
        """The verdict of a criterion that is ``met``, whatever the calls that failed would have
        answered, or else ``may_be``, had they answered so."""
        if met or not may_be:
            return Verdict(met, lasting)
        return Verdict(False, False, failed)

    @staticmethod
    def _amount_meets(criterion: CompletionCriterion, place: QuantitativePlace) -> bool:
        """Whether ``criterion`` is met by the amounts at ``place``, judged with its tolerances
        (``QuantityJudging.criterion``)."""
        amounts, unbounded = PlaceLimits._amounts_under_way(place)
        return not (unbounded and criterion.at_most is not None) and QuantityJudging.criterion(amounts, criterion.at_least, criterion.at_most)

    @staticmethod
    def _answered(
        net: Net, criterion: CompletionCriterion, place: Place, notes: dict[int, _Answered], piece: int, token_id: int, token: Any,
        keys: Callable[[], Optional[Mapping[str, Any]]],
    ) -> _Answered:
        """What the filter of ``criterion`` says of ``token``, which rests in ``place`` or was taken from it by
        a firing, with ``keys`` what gives its keys: from ``notes`` where that still holds."""
        kept = notes.get(token_id)
        if kept is None or not (kept.lasting or kept.piece >= piece):
            kept = notes[token_id] = Completion._asked(net, criterion, place, piece, token_id, token, keys)
        return kept

    @staticmethod
    def _asked(
        net: Net, criterion: CompletionCriterion, place: Place, piece: int, token_id: int, token: Any,
        keys: Callable[[], Optional[Mapping[str, Any]]],
    ) -> _Answered:
        """``_answered``, by asking. Where a key of the library that the filter reads is false for a function
        that failed, the filter is judged with that key true as well: only where that changes what it
        says does its answer rest on the failure. A failure in a net that no way down leads to, a
        firing having its token, is told as the criterion's own."""
        from petritype.core.keys import Filtering  # the module imports this one

        filter = criterion.filter
        assert filter is not None
        verdicts: list[Verdict] = []

        def key(doubted: bool, name: str, takes: Taken) -> bool:
            verdict = NetKeys.read(name, place, token, piece, takes)
            verdicts.append(verdict)
            return takes[True if doubted and verdict.failed is not None else verdict.value]

        def accepts(doubted: bool) -> bool:
            once = None if filter.call is None and filter.filters is None else _Asks.once_of(net._asked, place, (token_id,))
            return Filtering.keeps(filter, place, token, net.params, keys(), once, net_key=functools.partial(key, doubted))

        own = functools.partial(Failed, net, criterion=criterion.place)
        try:
            found = accepts(False)
        except KeptAnswerError:
            raise
        except Exception as error:
            return _Answered(False, False, piece, own(error))
        failed = next((verdict.failed for verdict in verdicts if verdict.failed is not None), None)
        if failed is not None:
            try:
                failed = None if accepts(True) is found else failed
            except KeptAnswerError:
                raise
            except Exception:
                pass  # what the first failure hides
        if failed is not None and Containment.way(net, failed.net) is None:
            failed = own(failed.error)
        return _Answered(found, all([verdict.lasting for verdict in verdicts]), piece, failed)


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
    """Functions over the readings of the library's keys that an answer of a transition rests on, which
    its notes hold (``_Answer.notes``), of each token by the key and the values of it that a part of the
    filter takes, since two parts may ask for one key. A change in a carried net drops the answer
    (``KeptAnswers.changed``). A verdict that is not lasting holds within one piece of work, so
    such an answer is one of its piece of work alone, and stands in the next if each token
    reads the same there: then no function of the transition itself is asked again."""

    NOTED = "net keys"

    @staticmethod
    def reader(arc: InputArc, place: Place) -> Optional[Net]:
        """The net whose arc ``arc`` is on ``place``: the place's own, or for a port that an arc
        of the net around names, that net."""
        owner = None if place._net is None else _NETS_BY_ID.get(place._net)
        return KeptAnswers._around_the_port(owner) if owner is not None and isinstance(arc.place, Port) else owner

    @staticmethod
    def read(notes: Optional[dict], arc: InputArc, place: Place, index: int, name: str, takes: Taken) -> bool:
        """Whether the key ``name`` of the token at ``index`` of ``place`` is one that a part of the filter of
        ``arc`` ``takes``, asked in the piece of work under way of its net, and noted in ``notes``
        where given."""
        net, token = Reads.reader(arc, place), place._tokens[index]
        verdict = NetKeys.read(name, place, token, 0 if net is None else net._piece, takes)
        if notes is not None:
            there = notes.setdefault(Reads.NOTED, {}).setdefault((id(arc.filter), id(place), index), {})
            there[name, *takes.items()] = Read(place, index, token, verdict, takes)
        return takes[verdict.value]

    @staticmethod
    def _all(notes: Mapping[Any, Any]) -> Iterator[tuple[str, Read]]:
        for there in (notes.get(Reads.NOTED) or {}).values():
            for (name, *_takes), read in there.items():
                yield name, read

    @staticmethod
    def pass_with_the_piece(notes: Mapping[Any, Any]) -> bool:
        """Whether a reading in ``notes`` holds within one piece of work alone."""
        return any([not read.verdict.lasting for _name, read in Reads._all(notes)])

    @staticmethod
    def stand(net: Net, notes: Mapping[Any, Any]) -> bool:
        """Whether each token reads the same in the piece of work ``net`` has begun since; what
        is found of it is noted in place of what was."""
        for name, read in Reads._all(notes):
            if read.verdict.lasting:
                continue
            verdict = NetKeys.read(name, read.place, read.token, net._piece, read.takes)
            if verdict.value != read.verdict.value:
                return False
            read.verdict = verdict
        return True

    @staticmethod
    def failure(net: Net, transition: Transition, notes: Mapping[Any, Any]) -> Optional[FailureInside]:
        """The token one of whose keys is false on account of a function that failed, where that holds
        ``transition`` back (``_holding_back``)."""
        found = Reads._holding_back(net, transition, notes, lambda verdict: verdict.failed is not None)
        if found is None:
            return None
        arc, place, index, name, verdict = found
        failed, token = verdict.failed, place._tokens[index]
        assert failed is not None
        carried = next(
            inner for inner in Containment.carried(token) if Containment.way(inner, failed.net) is not None
        )
        below = Containment.way(carried, failed.net) or ()
        token_id, within = WholeSubnets.named(place, index, carried)
        return FailureInside(
            key=name, place=arc.place, token=token_id, path=(*Containment.way_into(arc.place, token_id, within), *below),
            transition=failed.transition, criterion=failed.criterion, error=failed.error,
        )

    @staticmethod
    def absent(net: Net, transition: Transition, notes: Mapping[Any, Any]) -> Optional[WaitingToken]:
        """The token from which the key ``completed`` is absent, where that holds ``transition`` back
        (``_holding_back``)."""
        found = Reads._holding_back(net, transition, notes, lambda verdict: verdict.value is None)
        if found is None:
            return None
        arc, place, index, *_rest = found
        return WaitingToken(place=arc.place, id=None if place._whole_subnet else place._token_ids[index])

    @staticmethod
    def _holding_back(
        net: Net, transition: Transition, notes: Mapping[Any, Any], why: Callable[[Verdict], bool],
    ) -> Optional[tuple[InputArc, Place, int, str, Verdict]]:
        """The token a key of which was found as ``why`` asks, where that holds
        ``transition`` back: the first of the first of its arcs, in declaration order, that is short
        of tokens for it (``_keeps_short``) or, an inhibitor arc, closed by it (``_closes``), with
        the arc, the place, the key and what was found of it. Read
        from the ``notes`` of an answer with no binding, and a filter is asked only of tokens that
        no search came to. Where it fails of one, nothing says whether the key is the reason:
        ``None``."""
        if not notes.get(Reads.NOTED):
            return None
        places = NetOperations.maps(net)[0]
        for arc in transition._token_inputs:
            if arc.filter is None or not arc.filter.net_keys:
                continue
            place = places[arc.place]
            holds_back = Reads._closes if arc.does == "inhibit" else Reads._keeps_short
            try:
                index = holds_back(net, transition, arc, place, notes, why)
            except KeptAnswerError:
                raise
            except Exception:
                return None
            if index is None:
                continue
            name, verdict = next(
                (name, read.verdict) for (name, *_takes), read in notes[Reads.NOTED][id(arc.filter), id(place), index].items()
                if why(read.verdict)
            )
            return arc, place, index, name, verdict
        return None

    @staticmethod
    def _found(arc: InputArc, place: Place, notes: Mapping[Any, Any], refused: bool, why: Callable[[Verdict], bool]) -> set[int]:
        """The index of each token of ``place`` a key of which was found as ``why`` asks, and that the filter
        of ``arc`` ``refused`` for it, or did not."""
        return {
            index for (filter, at, index), there in notes[Reads.NOTED].items()
            if filter == id(arc.filter) and at == id(place) and any([read.refused is refused and why(read.verdict) for read in there.values()])
        }

    @staticmethod
    def _keeps_short(
        net: Net, transition: Transition, arc: InputArc, place: Place, notes: Mapping[Any, Any], why: Callable[[Verdict], bool],
    ) -> Optional[int]:
        """The first token ``arc``, which takes or reads, refused for such a key as the search came
        to it, where its filter accepts fewer tokens than the arc needs (``_needs``), or than it
        needs together with the other arcs that have the same filter at the place: no token is
        given to two arcs. A search may end before it has come to each token, so the filter is
        asked of the rest, until it has accepted enough.

        Of an arc that ``same_key`` pairs only the tokens with one to pair with count
        (``_Pairs``), since no other is of use to it, whichever of the two arcs is declared
        first. Where none of the tokens refused has one, the other arc is short too, and an arc
        declared first is judged by itself."""
        refused = sorted(Reads._found(arc, place, notes, True, why))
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
    def _closes(
        net: Net, transition: Transition, arc: InputArc, place: Place, notes: Mapping[Any, Any], why: Callable[[Verdict], bool],
    ) -> Optional[int]:
        """The first token the inhibitor arc ``arc`` counts for such a key, where the arc is closed
        and would be met were each such key true. The search left off at the token that closed it, so
        the filter is asked of the rest, until enough others close it."""
        if not Reads._found(arc, place, notes, False, why):
            return None
        threshold = Arcs.weight(arc)
        assert threshold != "all", "an inhibitor arc's count is a number"
        accepted = _Asks.accepted(notes, arc, place, net.params)
        counted: list[int] = []
        others = 0
        while others < threshold and (index := accepted.at(len(counted) + others)) is not None:
            if not any([why(read.verdict) for read in notes[Reads.NOTED].get((id(arc.filter), id(place), index), {}).values()]):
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
        whose = (
            f"transition {failure.transition!r}" if failure.criterion is None
            else f"the completion criterion on {_named(failure.criterion)}"
        )
        of, there = (
            (f"token {failure.token} at {_place_words(failure.place)}", "its net") if failure.token is not None
            else (f"the subnet of {failure.place!r}", "it")
        )
        return (
            f"key {failure.key!r} of {of} is false because {whose} in {there} could not be judged: "
            f"{type(failure.error).__name__}: {failure.error}"
        )

    @staticmethod
    def absent_words(token: WaitingToken) -> str:
        """That the key ``completed`` is absent from ``token``, in the words that end a refusal to fire
        the transition that holds back."""
        if token.id is None:
            return f"key {COMPLETED!r} of the subnet of {token.place!r} is absent: it declares no completion criteria"
        return f"key {COMPLETED!r} of token {token.id} at {_place_words(token.place)} is absent: its nets declare no completion criteria"
