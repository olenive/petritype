"""The one ordered check of a write (``rules/from-outside.md`` 2): a call of the library's, a
runtime command or a control's press that puts tokens into a place, takes them out or
replaces them, sets a parameter or moves a switch, from outside a firing; and a transition
function's into a net its firing took (``rules/nets-inside-nets.md`` 15). An accepted write is
checked whole before anything changes; a refused one tells every reason that holds, the
first leading (``PetritypeError.also``). A load is held to the same steps
(``petritype.core.serialisation.NetJson``)."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Optional, Union

from petritype.core.events import PlaceKey, Port
from petritype.core.net_components import (
    _ACTIVE_FIRING_IDS, _ASKED, _PRESS_WHY, CarriedWrites, Containment, EncapsulatedNetError, EncapsulatedNets,
    FiringTokenIds, HeldByFiringError, HeldTokens, Net, NetCheck, NetClocks, NestedNets, PetritypeError, Place, PlaceLimits, RemovedAlreadyError, TypeMismatchError, _Holds,
    _AmountRefusals, _Kept, _KeptKeys, _QuantitativePlaces, _Refusals, _place_words, QuantitativePlace,
    UnfitAmountError,
)
from petritype.core.pass_on import PassOn
from petritype.core.quantities import Quantity, QuantityKinds, QuantityWrites


@dataclass(frozen=True, eq=False)
class OutsideWrite:
    """A write of tokens, as ``OutsideWrites`` checks it. ``net`` is
    the net written, ``place`` its place and ``key`` that place as the write names it.
    ``name`` is the write in a few words (``"a put"``) and ``act`` the same with its place.
    ``tokens`` are what it gives, ``unread`` a refusal for each token given that is none
    of the place's, already known to be so, and ``token_ids`` the tokens there it takes
    out. ``missing`` is the refusal where the place does not hold a token it names, or as
    many as it asks for. ``pass_on`` says why a ``PassOn`` is not taken, where the write
    judges one apart. ``inside``: a control of the net's own gives it. ``removing`` is how
    many tokens it asks to take out, held there or not, as an arc's reach counts them.
    ``firing`` is the firing whose transition function makes it, into a net it took with its
    token; ``None`` for a write from outside a firing."""

    net: Net
    place: Place
    key: PlaceKey
    name: str
    act: str
    tokens: Sequence[Any] = ()
    unread: Sequence[PetritypeError] = ()
    token_ids: Sequence[int] = ()
    missing: Optional[PetritypeError] = None
    pass_on: Optional[str] = None
    inside: bool = False
    removing: int = 0
    firing: Optional[FiringTokenIds] = None


@dataclass(frozen=True, eq=False)
class AmountWrite:
    """A write of a quantitative place's number from outside a firing, as ``AmountWrites``
    checks it: ``net``, ``place``, ``key``, ``name``, ``act`` and ``inside`` as for
    ``OutsideWrite``; what it ``does``; and ``amount``, what it adds or removes, or the number
    it sets, as given."""

    net: Net
    place: QuantitativePlace
    key: PlaceKey
    name: str
    act: str
    does: Literal["add", "remove", "set"]
    amount: Any
    inside: bool = False


class OutsideWrites:
    """Functions of the ordered check of a write.

    The reasons, from what never changes to what soon does (``rules/from-outside.md`` 2):

    1. the caller may change nothing there (``writer``), or what is named does not exist:
       told alone, by whoever asks this check, before it;
    2. what is given cannot stand in the place: its type, its keys, the nets it carries;
    3. the net's definition does not let the write in: a place that is no port, each net
       around that is encapsulated; for a transition function's, a place its arc's reach
       does not name, or more than the reach puts or removes there;
    4. the place as it stands: a token it does not hold, or that this transition function
       removed already, its capacity, its minimum;
    5. what a firing holds: the net, a subnet, a token, a net a token carries, one that
       would enter before one that would leave.

    A transition function writes into a net its own firing holds, so no net around and no
    holder of the net is asked about. The place's minimum, a reach's least and whether a net
    it gives rests in a place are judged on the whole of its writes, as its firing lands
    (``CarriedWrites.planned``, ``ensure_nets_land_once``).

    A reason leaves out only what it makes meaningless: a token of another type is told
    for its type alone, and is asked for no key and none of the nets it carries; a token the
    place does not hold has no reader, and its removal breaks no minimum. Each designer's
    function an accepted write asks is asked once, refused or not."""

    @staticmethod
    def judges(net: Net) -> bool:
        """Whether a write into ``net`` now is from outside a firing: no question is being
        asked, no observer of its tree is being called (``EncapsulatedNets.told``), and no
        transition function runs that holds the net or whose tree the net is in: that one
        writes into a net its firing took alone (``writer``)."""
        if _ASKED.get() is not None or EncapsulatedNets.told(net):
            return False
        active = _ACTIVE_FIRING_IDS.get()
        return active is None or not (
            EncapsulatedNets.holding(net) is not None or EncapsulatedNets.in_its_tree(net, active)
        )

    @staticmethod
    def writer(net: Net, place: PlaceKey, act: str) -> Optional[FiringTokenIds]:
        """The firing that records ``act``, a write of tokens at ``place`` of ``net``, for it
        to land with (``CarriedWrites.writer``), or ``None`` for a write from outside a firing.
        Whoever may change nothing there is refused first, told that alone, whatever else the
        write could be refused for (``EncapsulatedNets.ensure_may_write``)."""
        if OutsideWrites.judges(net):
            return None
        EncapsulatedNets.ensure_may_write(net, place, act)
        return CarriedWrites.writer(net, f"{act} at {_place_words(place)}")

    @staticmethod
    def no_replacement(net: Net, place: PlaceKey, act: str) -> ValueError:
        """The refusal of ``act``, a replacement at ``place`` of ``net`` by the transition
        function that took the net: it makes none anywhere, so it is told that alone. Kept
        for its firing's try to fail with."""
        refusal = ValueError(
            f"{act} at {_place_words(place)} by a transition function: a transition function changes a token of a net it "
            f"took by taking it and putting a new one, which land with its firing"
        )
        EncapsulatedNets.note(net, refusal)
        return refusal

    @staticmethod
    def ensure(write: OutsideWrite) -> list[_Kept]:
        """The keys of what ``write`` gives, worked out for it to land with, or, refused,
        the refusal raised (``refusal``)."""
        found, keys = OutsideWrites.reasons(write)
        if found:
            raise OutsideWrites.refusal(write.net, found, write.firing)
        return keys

    @staticmethod
    def refusal(net: Net, found: Sequence[PetritypeError], firing: Optional[FiringTokenIds] = None) -> PetritypeError:
        """The first of ``found``, the reasons in their order, telling the others. One of a
        write by the transition function of ``firing`` is kept for its try to fail with, and
        one a transition function meets on a net of another tree as each of its reasons would
        be alone (``EncapsulatedNets.note``)."""
        first, *others = found
        first.also = tuple(others)
        if firing is not None or any(isinstance(each, (EncapsulatedNetError, HeldByFiringError)) for each in found):
            EncapsulatedNets.note(net, first)
        return first

    @staticmethod
    def reasons(write: OutsideWrite) -> tuple[list[PetritypeError], list[_Kept]]:
        """Every reason that ``write`` is refused for, in order, none for one that lands,
        and the keys of its tokens, worked out as it lands (``_KeptKeys.landed``)."""
        found, keys, fitting = OutsideWrites._given(write)
        found += OutsideWrites._definition(write)
        found += OutsideWrites._as_it_stands(write)
        found += OutsideWrites._held(write, fitting)
        return found, keys

    @staticmethod
    def _given(write: OutsideWrite) -> tuple[list[PetritypeError], list[_Kept], list[Any]]:
        """What is given and cannot stand in the place: the type of each token, then each key
        of each, then the nets each carries. Then the keys of the tokens of the place's type,
        and those tokens, the only ones whose keys and nets are asked."""
        found: list[PetritypeError] = list(write.unread)
        if not write.tokens:
            return found, [], []
        place, key, act = write.place, write.key, write.act
        fitting: list[Any] = []
        for token in write.tokens:
            if write.pass_on is not None and isinstance(token, PassOn):
                misfit: Optional[TypeMismatchError] = TypeMismatchError(key, place.type, PassOn, write.pass_on, act)
            else:
                misfit = NetCheck.misfit(token, place, key, act)
            if misfit is None:
                fitting.append(token)
            else:
                found.append(misfit)
        keys, failures = _KeptKeys.answered(place, fitting, act)
        found += failures
        if place.nested:
            for token in fitting:
                found += NetCheck.reaches_without_most(token, place, act=act, key=key)
            if write.firing is not None:
                return found, keys, fitting
            leaving: set[int] = set()
            if write.token_ids:
                going = set(write.token_ids)
                leaving = {
                    id(inner) for token_id, token in zip(place._token_ids, place.tokens) if token_id in going
                    for inner in Containment.carried(token)
                }
            found += Containment.in_two_places(fitting, act, place, set(), leaving, key)
        return found, keys, fitting

    @staticmethod
    def _definition(write: Union[OutsideWrite, AmountWrite]) -> list[PetritypeError]:
        """What the net's definition does not let in: a place of an encapsulated net that
        is not one of its ports, a port of a subnet place included, then each encapsulated
        net around, the nearest first; or, for a transition function's write, what its arc's
        reach does not allow there, its puts first. A control's write is from inside the
        net."""
        if write.inside:
            return []
        net, key = write.net, write.key
        found: list[PetritypeError] = []
        if net.is_encapsulated and (isinstance(key, Port) or not write.place.port):
            found.append(_Refusals.encapsulated_net(net, key, write.name))
        if isinstance(write, OutsideWrite) and write.firing is not None:
            return found + OutsideWrites._beyond_reach(write, write.firing)
        active = _ACTIVE_FIRING_IDS.get()
        held = () if active is None else tuple(hold.net for hold in active.held)
        for around in Containment.encapsulated_nets_around(net, held):
            found.append(_Refusals.encapsulated_net(net, key, write.name, around=around))
        return found

    @staticmethod
    def _beyond_reach(write: OutsideWrite, firing: FiringTokenIds) -> list[PetritypeError]:
        """What the reach of the arc that took the net does not allow ``write``, one the
        transition function of ``firing`` makes: the place, or else more than it puts there,
        then more than it removes, its earlier writes counted."""
        net, key, act = write.net, write.key, write.act
        unreached = EncapsulatedNets.unreached(firing, net, key, write.name)
        if unreached is not None:
            return [unreached]
        adding = len(write.tokens) + len(write.unread)
        found = (
            CarriedWrites.beyond_reach(firing, net, key, write.place, adding, act),
            CarriedWrites.removal_beyond_reach(firing, net, key, write.removing, act),
        )
        return [each for each in found if each is not None]

    @staticmethod
    def _as_it_stands(write: OutsideWrite) -> list[PetritypeError]:
        """What the place as it stands does not allow: a token it does not hold, or else
        its capacity or its minimum, never both. For a transition function's write, whose
        earlier ones count, each token it removed already too, and no minimum."""
        found: list[PetritypeError] = [] if write.missing is None else [write.missing]
        adding, removing = len(write.tokens) + len(write.unread), len(write.token_ids)
        if write.firing is not None:
            again = CarriedWrites.removed_already(write.firing, write.place, write.token_ids)
            found += [RemovedAlreadyError(write.key, token_id, write.act) for token_id in again]
            limit = CarriedWrites.over_capacity(
                write.firing, write.key, write.place, adding, removing - len(again), write.act,
            )
        else:
            limit = PlaceLimits.write_refused(write.place, write.key, adding, removing, write.act)
        return found if limit is None or write.missing is not None else [*found, limit]

    @staticmethod
    def _held(write: OutsideWrite, fitting: Sequence[Any]) -> list[PetritypeError]:
        """What a firing other than the writer's holds: the net, a subnet, each token the write
        takes out, each net that ``fitting``, the tokens given that are of the place's type,
        bring in, and each net of a token it takes out."""
        net, place, key, act = write.net, write.place, write.key, write.act
        found: list[PetritypeError] = []
        if write.firing is None:
            found += OutsideWrites._holders(write)
        if write.token_ids:
            found += HeldTokens.being_read(net, key, write.token_ids, write.name)
        if place.nested and fitting:
            found += NetClocks.may_not_enter(net, fitting, act, key)
        if place.nested and write.token_ids:
            found += NetClocks.may_not_leave(place, write.token_ids, act, key)
        return found

    @staticmethod
    def _holders(write: Union[OutsideWrite, AmountWrite]) -> Iterator[HeldByFiringError]:
        """The refusal of ``write``, one from outside a firing, for each firing that holds the
        net or the subnet it writes to (``held``)."""
        return OutsideWrites.held(
            write.net, f"{write.name} at {_place_words(write.key)}", write.key,
            by_control=f"{write.name} by a control" if write.inside else None,
        )

    @staticmethod
    def held(
        net: Net, act: str, place: Optional[PlaceKey] = None, *, knob: bool = False, by_control: Optional[str] = None,
        whole_state: bool = False,
    ) -> Iterator[HeldByFiringError]:
        """The refusal of ``act`` for each firing that holds ``net``, or a net it is
        inside, in the order holders are listed (``HeldTokens.holding_still``), then for
        each that holds a subnet still which ``net`` is or is inside, the nearest first,
        or that of ``place``, a ``Port`` pair. A ``knob``, a parameter or a switch, what a
        control does, named ``by_control``, and a load, ``whole_state``, are refused in words
        of their own on the very net a firing holds."""
        itself = bool(net._holds) and (knob or whole_state or by_control is not None)
        why = None if by_control is None else _PRESS_WHY
        said = act if by_control is None or not itself else by_control
        holds = HeldTokens.holding_still(net)
        for hold in holds:
            yield OutsideWrites._held_by(net, said, hold, place, itself, why, whole_state)
        if itself and not holds:
            yield _Refusals.held_by_firing(net, said, "other", whole_state, why=why, place=place)
        for around, subnet_place, _transition, _waits, inside in EncapsulatedNets._held_at_ports(net):
            yield from OutsideWrites._held_subnet(net, act, around, subnet_place, inside)
        if isinstance(place, Port):
            yield from OutsideWrites._held_subnet(net, act, net, place.place, False)

    @staticmethod
    def _held_by(
        net: Net, act: str, hold: _Holds, place: Optional[PlaceKey], itself: bool, itself_why: Optional[str],
        whole_state: bool = False,
    ) -> HeldByFiringError:
        """The refusal of ``act`` for the one firing ``hold`` (``held``)."""
        who, why = HeldTokens.still_words([hold])
        if itself:
            return _Refusals.held_by_firing(
                net, act, "other", whole_state, why=itself_why, reason_of=who, place=place, firing=hold.firing,
                transition=hold.transition,
            )
        return _Refusals.held_by_firing(
            net, act, "other", why=why, who=who, place=place, firing=hold.firing, transition=hold.transition,
        )

    @staticmethod
    def _held_subnet(net: Net, act: str, around: Net, place: str, inside: bool) -> Iterator[HeldByFiringError]:
        """The refusal of ``act`` for each firing of ``around`` that holds the subnet of
        ``place`` still (``NestedNets.holding_subnet``)."""
        for transition, state, firing in NestedNets.holding_subnet(around, place):
            yield _Refusals.subnet_held(
                net, act, place, transition, state == "reserved", inside, state == "between_tries", firing,
            )


class AmountWrites:
    """Functions of the ordered check of a write to a quantitative place, in the steps of
    ``OutsideWrites``: what is given is no number the place takes; the net's definition does not
    let the write in; the place as it stands, its capacity or its minimum; and what a firing
    holds, the net or a subnet, then the amount it reads. The arithmetic judges the amount
    (``QuantityWrites``), given what each firing holds at the place
    (``_QuantitativePlaces.holds``)."""

    @staticmethod
    def by_a_function(net: Net, place: PlaceKey, name: str) -> ValueError:
        """The refusal of ``name``, a write at the quantitative place ``place`` of ``net``, by the
        transition function that took the net: it changes no amount there, so it is told that
        alone. Kept for its firing's try to fail with."""
        refusal = ValueError(
            f"{name} at {_place_words(place)} by a transition function: a transition function changes no amount in a net "
            f"it took. Put a token at a port of that net, for a transition of its own to act on"
        )
        EncapsulatedNets.note(net, refusal)
        return refusal

    @staticmethod
    def judged(write: AmountWrite) -> tuple[list[PetritypeError], Quantity, Quantity]:
        """Every reason that ``write`` is refused for, in order, none for one that is done; its
        amount as the place's kind keeps it; and the number the place then keeps. Either is 0
        where the write is refused. An amount within the place's tolerance is told in place of
        what the place's limits and reads would say, and what is no such number is compared with nothing."""
        place, amount, sets = write.place, write.amount, write.does == "set"
        kind, zero = place.kind, QuantityKinds.zero(place.kind)
        unfit = QuantityKinds.contradiction(kind, amount) if sets else QuantityWrites.contradiction(kind, amount)
        if unfit is not None:
            return [
                UnfitAmountError(write.key, write.act, amount, unfit), *OutsideWrites._definition(write),
                *OutsideWrites._holders(write),
            ], zero, zero
        amount = QuantityKinds.settled(kind, amount)
        judge = {"add": QuantityWrites.added, "remove": QuantityWrites.removed, "set": QuantityWrites.set_to}[write.does]
        outcome = judge(place._limits, place._number, _QuantitativePlaces.holds(place), amount)
        told = {
            refusal.reason: _AmountRefusals.of(refusal, place, write.key, write.act, amount, sets)
            for refusal in outcome.refused
        }
        if "within_tolerance" in told:
            return [
                told["within_tolerance"], *OutsideWrites._definition(write), *OutsideWrites._holders(write),
            ], zero, zero
        being_read = told.pop("amount_being_read", None)
        found = [
            *OutsideWrites._definition(write), *told.values(), *OutsideWrites._holders(write),
            *([] if being_read is None else [being_read]),
        ]
        return found, amount, zero if outcome.number is None else outcome.number
