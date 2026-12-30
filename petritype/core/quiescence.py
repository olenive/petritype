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
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence

from petritype.core.filters import QUIESCENT, KeyValue
from petritype.core.net_components import (
    _NETS_BY_ID, _piece_numbers, Containment, HeldTokens, InputArc, KeptAnswerError, KeptAnswers, NestedNets, Net,
    NetOperations, Place, Port, QuantitativePlace,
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
    ``index`` of ``place``, and what was found of it."""

    place: Place
    index: int
    token: Any
    verdict: Verdict


class WithQuiescent(Mapping[str, KeyValue]):
    """A token's ``keys`` with the key ``quiescent``, which ``read`` works out only when a
    filter asks for its value."""

    __slots__ = ("_declared", "_read")

    def __init__(self, declared: Mapping[str, KeyValue], read: Callable[[], bool]) -> None:
        self._declared = declared
        self._read = read

    def __getitem__(self, name: str) -> KeyValue:
        return self._read() if name == QUIESCENT else self._declared[name]

    def __contains__(self, name: object) -> bool:
        return name == QUIESCENT or name in self._declared

    def __iter__(self) -> Iterator[str]:
        yield from self._declared
        yield QUIESCENT

    def __len__(self) -> int:
        return len(self._declared) + 1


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
    def shown(place: Place) -> bool:
        """Whether a state shows the key at ``place``: an arc of the place's own net has a
        filter there that names it."""
        owner = None if not place.nested or place._net is None else _NETS_BY_ID.get(place._net)
        return owner is not None and id(place) in KeptAnswers.index(owner).by_quiescent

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
    def read(notes: Optional[dict], arc: InputArc, place: Place, index: int) -> bool:
        """The key of the token at ``index`` of ``place``, asked by the filter of ``arc`` in the
        piece of work under way of its net, and noted in ``notes`` where given."""
        net, token = Reads.reader(arc, place), place._tokens[index]
        verdict = Quiescence.of_token(place, token, 0 if net is None else net._piece)
        if notes is not None:
            notes.setdefault(Reads.NOTED, {})[(id(arc.filter), id(place), index)] = Read(place, index, token, verdict)
        return verdict.quiescent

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
