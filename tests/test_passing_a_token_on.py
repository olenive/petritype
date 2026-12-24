"""Passing a token on: a transition function hands back the very object it was
handed for a token it took, wrapped in ``PassOn``, wherever a result holds a token,
and the engine moves the token it kept to the output's place, where it lands as the
newest token with the id it had, or, passed on to the place it was taken from,
keeps the position it had there; through a port into another
net it takes an id of that net. A copy the transition function changed fails the firing, where
its class can be compared, and so does every misuse. A place keeps its order of arrival apart
from ids: a failed firing puts a token back by when it arrived, and every listing of a
place, query, save and load keeps that order."""

from unittest.mock import ANY
import asyncio
from dataclasses import dataclass, field
from typing import Any, Optional

import pytest
from pydantic import BaseModel

from petritype import PassOn, Placement, Placements, Results, Shared, petri_net
from petritype.core.events import ArcToken, Landed, Launched, LaunchedToken, Port
from petritype.core.filters import Filters
from petritype.core.keys import Query
from petritype.core.net_components import (
    Arcs,
    FiringTokenIds,
    Net,
    NetOperations,
    Place,
    SubnetPlace,
    TokenIds,
    Transition,
    TransitionFailedError,
)
from petritype.core.serialisation import NetJson
from petritype.core.type_comparisons import CompareTypes
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, RunContext, Runner
from firing_helpers import fire_and_land


HOW = ["execute_net", "sequential", "concurrent"]


async def fire(net: Net, how: str, firings: Optional[int] = None) -> None:
    if how == "execute_net":
        await fire_and_land(net, times=firings)
    else:
        await Runner.run(RunContext(net=net, mode=ExecutionMode(how)), stop_after_n_firings=firings)


def tokens_and_ids(net: Net, place: str) -> list[tuple[Any, int]]:
    return list(zip(net.place(place).tokens, net.place(place).token_ids))


class Parcel(BaseModel):
    id: int
    note: str = ""


def pass_on(parcel: Parcel) -> PassOn[Parcel]:
    return PassOn(parcel)


def a_net(
    function, *, a: Optional[list] = None, b: Optional[list] = None, kind: Any = Parcel, output: Optional[dict] = None,
    **settings,
) -> Net:
    """``A -Move-> B``: ``A`` declared first, so that its seed has the lower ids. The
    arc to ``B`` passes on the parcel unless ``output`` declares it otherwise."""
    return NetOperations.build([
        Place("A", kind, a if a is not None else [Parcel(id=1)]),
        Place("B", kind, b or []),
        Transition("Move", function, inputs=[Arcs.take("parcel", "A")],
                   outputs=[Arcs.output("b", "B", **(output if output is not None else {"passes_on": "parcel"}))]),
    ], **settings)


def ids_of(net: Net, place: str) -> list[int]:
    return list(net.place(place).token_ids)


# --- where a result holds a token --------------------------------------------------------------


class TestWhereAResultHoldsAToken:

    @pytest.mark.parametrize("how", HOW)
    def test_alone_it_keeps_its_id_and_lands_as_the_newest(self, how):
        net = a_net(pass_on, b=[Parcel(id=7)], a=[Parcel(id=1)])
        [seven], [one] = ids_of(net, "B"), ids_of(net, "A")
        counter = net.next_token_id
        asyncio.run(fire(net, how, firings=1))
        assert tokens_and_ids(net, "B") == [(Parcel(id=7), seven), (Parcel(id=1), one)]
        assert one < seven, "the newest of its place, though its id is the lower"
        assert net.next_token_id == counter, "no id is minted for it"

    @pytest.mark.parametrize("how", HOW)
    def test_the_token_kept_lands_not_the_transition_function_s_copy(self, how):
        kept = Parcel(id=1)
        handed = []

        def function(parcel: Parcel) -> PassOn[Parcel]:
            handed.append(parcel)
            return PassOn(parcel)

        net = a_net(function, a=[kept])
        asyncio.run(fire(net, how, firings=1))
        [landed] = net.place("B").tokens
        assert landed is kept and handed[0] is not kept

    @pytest.mark.parametrize("how", HOW)
    def test_as_a_value_of_results(self, how):
        def split(parcel: Parcel) -> Results:
            return Results(out=PassOn(parcel), receipts=Parcel(id=parcel.id, note="receipt"))

        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=1)]),
            Place("Out", Parcel),
            Place("Receipts", Parcel),
            Transition("Split", split, inputs=[Arcs.take("parcel", "A")], outputs=[
                Arcs.output("out", "Out", passes_on="parcel"), Arcs.output("receipts", "Receipts"),
            ]),
        ])
        [one] = ids_of(net, "A")
        asyncio.run(fire(net, how))
        assert tokens_and_ids(net, "Out") == [(Parcel(id=1), one)]
        [(receipt, receipt_id)] = tokens_and_ids(net, "Receipts")
        assert receipt == Parcel(id=1, note="receipt") and receipt_id != one

    @pytest.mark.parametrize("how", HOW)
    def test_part_of_a_taken_list_beside_a_new_token_along_another_arc(self, how):
        """Every parcel taken, the odd ones passed on, in the order given, with their
        ids, and a new one along an arc of its own."""
        def sift(parcels: list[Parcel]) -> Results:
            odd = [PassOn(parcel) for parcel in parcels if parcel.id % 2]
            return Results(b=[odd[1], odd[0], *odd[2:]], c=Parcel(id=10))

        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=n) for n in (1, 2, 3, 5)]),
            Place("B", Parcel),
            Place("C", Parcel),
            Transition("Sift", sift, inputs=[Arcs.take("parcels", "A", list_of="all", at_least=1)],
                       outputs=[Arcs.output("b", "B", passes_on="parcels", at_least=0), Arcs.output("c", "C")]),
        ])
        one, _two, three, five = ids_of(net, "A")
        asyncio.run(fire(net, how, firings=1))
        assert tokens_and_ids(net, "B") == [(Parcel(id=3), three), (Parcel(id=1), one), (Parcel(id=5), five)]
        [(new, new_id)] = tokens_and_ids(net, "C")
        assert new == Parcel(id=10) and new_id not in (one, three, five)
        assert net.place("A").tokens == [], "the one not returned is consumed"

    @pytest.mark.parametrize("how", HOW)
    def test_a_new_token_beside_those_passed_on_along_one_arc_fails_the_firing(self, how):
        """An arc passes on, or carries new tokens: a list that mixes the two fails as
        it lands, the parcels back where they were."""
        def sift(parcels: list[Parcel]):
            odd = [PassOn(parcel) for parcel in parcels if parcel.id % 2]
            return [odd[0], Parcel(id=10), *odd[1:]]

        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=n) for n in (1, 2, 3, 5)]),
            Place("B", Parcel),
            Transition("Sift", sift, inputs=[Arcs.take("parcels", "A", list_of="all", at_least=1)],
                       outputs=[Arcs.output("b", "B", passes_on="parcels", at_least=0)]),
        ])
        before = tokens_and_ids(net, "A")
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(fire(net, how, firings=1))
        assert "passes on the tokens of input arc 'parcels', but the firing gave it a new token" in str(
            failed.value.__cause__
        )
        assert tokens_and_ids(net, "A") == before and net.place("B").tokens == []

    @pytest.mark.parametrize("how", HOW)
    def test_through_a_placement_function(self, how):
        def function(parcel: Parcel) -> Parcel:
            return parcel

        def route(parcel: Parcel) -> Placement:
            return Placement([("even" if parcel.id % 2 == 0 else "odd", PassOn(parcel))])

        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=2)]),
            Place("Even", Parcel),
            Place("Odd", Parcel),
            Transition("Route", function, placement_function=route,
                       inputs=[Arcs.take("parcel", "A")],
                       outputs=[Arcs.output("even", "Even", passes_on="parcel", at_least=0, at_most=1),
                                Arcs.output("odd", "Odd", passes_on="parcel", at_least=0, at_most=1)]),
        ])
        [two] = ids_of(net, "A")
        asyncio.run(fire(net, how))
        assert tokens_and_ids(net, "Even") == [(Parcel(id=2), two)]

    def test_frozen_tokens_that_are_one_object_are_passed_on_once_each(self):
        """Two ``1``s are one object to Python; each ``PassOn`` of it passes on the next."""
        def keep_all(ns: list[int]) -> list[PassOn[int]]:
            return [PassOn(n) for n in ns]

        net = NetOperations.build([
            Place("A", int, [1, 1]),
            Place("B", int),
            Transition("Keep", keep_all, inputs=[Arcs.take("ns", "A", list_of="all", at_least=1)],
                       outputs=[Arcs.output("b", "B", passes_on="ns")]),
        ])
        ids = ids_of(net, "A")
        asyncio.run(fire(net, "execute_net", firings=1))
        assert tokens_and_ids(net, "B") == [(1, ids[0]), (1, ids[1])]

    def test_its_launch_and_its_landing_name_it_under_one_id(self):
        net = a_net(pass_on, record_events=True)
        [one] = ids_of(net, "A")
        asyncio.run(fire(net, "execute_net"))
        launched, landed = net.drain_events()
        assert launched == Launched(1, "Move", ANY, (LaunchedToken("parcel", "A", one, "take"),))
        assert isinstance(landed, Landed)
        assert (landed.firing, landed.transition, landed.produced) == (1, "Move", (ArcToken("b", "B", one),))


# --- back to the place it was taken from ---------------------------------------------------------


def is_seven(parcel: Parcel) -> bool:
    return parcel.id == 7


def is_odd(parcel: Parcel) -> bool:
    return parcel.id % 2 == 1


class TestToThePlaceItWasTakenFrom:
    """A token passed on to the place it was taken from never left: it keeps the
    position it had among the others, each token of a list its own, while a new
    token lands as the newest."""

    @pytest.mark.parametrize("how", HOW)
    def test_alone_it_keeps_its_position(self, how):
        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=n) for n in (1, 7, 9)]),
            Transition("Turn", pass_on, inputs=[Arcs.take("parcel", "A", filter=Filters.function(is_seven))],
                       outputs=[Arcs.output("a", "A", passes_on="parcel")]),
        ])
        before = tokens_and_ids(net, "A")
        asyncio.run(fire(net, how, firings=1))
        assert tokens_and_ids(net, "A") == before

    @pytest.mark.parametrize("how", HOW)
    def test_part_of_a_list_each_keeps_its_own(self, how):
        def turn(parcels: list[Parcel]) -> list[PassOn[Parcel]]:
            return [PassOn(parcels[1]), PassOn(parcels[0])]

        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=n) for n in (1, 2, 3, 5)]),
            Transition("Turn", turn, inputs=[Arcs.take("parcels", "A", list_of=2, filter=Filters.function(is_odd))],
                       outputs=[Arcs.output("a", "A", passes_on="parcels")]),
        ])
        before = tokens_and_ids(net, "A")
        asyncio.run(fire(net, how, firings=1))
        assert tokens_and_ids(net, "A") == before, "1 and 3 where they stood, whatever order the transition function named them in"

    @pytest.mark.parametrize("how", HOW)
    def test_a_new_token_beside_those_passed_back_fails_the_firing(self, how):
        """A new token and tokens passed on go to one place along one arc only if it
        both passes on and makes new tokens, which no arc declares: the firing fails,
        the parcels back where they stood."""
        def turn(parcels: list[Parcel]):
            return [PassOn(parcels[1]), Parcel(id=11), PassOn(parcels[0])]

        for declared, why in (
            ({"passes_on": "parcels"}, "but the firing gave it a new token"),
            ({"at_least": 0, "at_most": 3}, "does not declare passing on"),
        ):
            net = NetOperations.build([
                Place("A", Parcel, [Parcel(id=n) for n in (1, 2, 3, 5)]),
                Transition("Turn", turn, inputs=[Arcs.take("parcels", "A", list_of=2, filter=Filters.function(is_odd))],
                           outputs=[Arcs.output("a", "A", **declared)]),
            ])
            before = tokens_and_ids(net, "A")
            with pytest.raises(TransitionFailedError) as failed:
                asyncio.run(fire(net, how, firings=1))
            assert why in str(failed.value.__cause__)
            assert tokens_and_ids(net, "A") == before

    @pytest.mark.parametrize("how", HOW)
    def test_with_ids_out_of_order_it_keeps_its_position_by_arrival(self, how):
        """The 1 is passed on into ``B`` after the 7, with the lower id: passed back
        to ``B``, each keeps its place in ``B``'s order of arrival."""
        def turn(parcels: list[Parcel]) -> list[PassOn[Parcel]]:
            return [PassOn(parcel) for parcel in reversed(parcels)]

        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=1)]),
            Place("B", Parcel, [Parcel(id=7)]),
            Transition("Move", pass_on, inputs=[Arcs.take("parcel", "A")],
                       outputs=[Arcs.output("b", "B", passes_on="parcel")]),
            Transition("Turn", turn, inputs=[Arcs.take("parcels", "B", list_of="all", at_least=2)],
                       outputs=[Arcs.output("b", "B", passes_on="parcels")]),
        ])
        asyncio.run(fire(net, "execute_net", firings=1))
        before = tokens_and_ids(net, "B")
        [(seven, seven_id), (one, one_id)] = before
        assert (seven.id, one.id) == (7, 1) and one_id < seven_id
        asyncio.run(fire(net, how, firings=1))
        assert tokens_and_ids(net, "B") == before


# --- across nets ---------------------------------------------------------------------------------


def a_level() -> Net:
    return NetOperations.build([
        Place("Lobby", Parcel, port=True),
        Place("Hall", Parcel, port=True),
    ])


def levelled(inputs: list, outputs: list) -> Net:
    return NetOperations.build([
        Place("Door", Parcel, [Parcel(id=1)]),
        SubnetPlace("Level", a_level()),
        Place("Outside", Parcel),
        Transition("Move", pass_on, inputs=inputs, outputs=outputs),
    ])


class TestAcrossNets:

    @pytest.mark.parametrize("how", HOW)
    def test_through_a_port_into_another_net_it_takes_an_id_of_that_net(self, how):
        net = levelled([Arcs.take("parcel", "Door")],
                       [Arcs.output("lobby", Port("Level", "Lobby"), passes_on="parcel")])
        level = net.subnet("Level")
        assert level is not None
        own, theirs = net.next_token_id, level.next_token_id
        asyncio.run(fire(net, how))
        assert level.place("Lobby").token_ids == (theirs,), "minted by the subnet"
        assert (net.next_token_id, level.next_token_id) == (own, theirs + 1)

    @pytest.mark.parametrize("how", HOW)
    def test_out_of_a_port_into_the_net_around_it_it_takes_an_id_of_that_net(self, how):
        net = levelled([Arcs.take("parcel", Port("Level", "Hall"))],
                       [Arcs.output("outside", "Outside", passes_on="parcel")])
        level = net.subnet("Level")
        assert level is not None
        TokenIds._append(level, level.place("Hall"), [Parcel(id=4)])
        own = net.next_token_id
        asyncio.run(fire(net, how))
        assert net.place("Outside").token_ids == (own,)

    @pytest.mark.parametrize("how", HOW)
    def test_from_one_port_to_another_of_the_same_net_it_keeps_its_id(self, how):
        net = levelled([Arcs.take("parcel", Port("Level", "Lobby"))],
                       [Arcs.output("hall", Port("Level", "Hall"), passes_on="parcel")])
        level = net.subnet("Level")
        assert level is not None
        [kept] = TokenIds._append(level, level.place("Lobby"), [Parcel(id=4)])
        asyncio.run(fire(net, how))
        assert level.place("Hall").token_ids == (kept,)


# --- the comparison ------------------------------------------------------------------------------


@dataclass
class Crate:
    label: str
    items: list = field(default_factory=list)


@dataclass(frozen=True)
class Seal:
    """Frozen, and its ``==`` raises: handed over as itself, never compared."""
    name: str

    def __eq__(self, other: object) -> bool:
        raise RuntimeError("never compare a seal")

    __hash__ = object.__hash__


class Tangled:
    """Copied, and its ``==`` raises."""

    def __init__(self, n: int) -> None:
        self.n = n

    def __eq__(self, other: object) -> bool:
        raise RuntimeError("cannot compare")

    __hash__ = object.__hash__


class Murky:
    """An answer with no truth value, as an array's ``==`` gives."""

    def __bool__(self) -> bool:
        raise ValueError("the truth value is ambiguous")


class Vague:
    def __init__(self, n: int) -> None:
        self.n = n

    def __eq__(self, other: object) -> Any:
        return Murky()

    __hash__ = object.__hash__


class Plain:
    """Neither frozen nor with an ``==`` other than ``object``'s: it cannot be passed on."""

    def __init__(self, n: int) -> None:
        self.n = n


class Equal(Plain):
    """The first way out: an ``==`` of its own."""

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Plain) and self.n == other.n

    __hash__ = object.__hash__


@dataclass(frozen=True, eq=False)
class FrozenPlain:
    """The second: frozen, so handed over as itself, its ``==`` still ``object``'s."""
    n: int


class Opaque:
    """What a ``Shared`` may hold: its ``==`` raises."""

    def __eq__(self, other: object) -> bool:
        raise RuntimeError("never compare what is shared")

    __hash__ = object.__hash__


@dataclass(frozen=True, eq=False)
class Bulky:
    """Its data in a plain field, which is not frozen: it cannot be passed on."""
    data: Opaque


@dataclass(frozen=True, eq=False)
class Holder:
    """The third way out: the same data in a ``Shared`` field, so frozen."""
    data: Shared[Opaque]


class Batch(BaseModel):
    """Not frozen, so copied; its frame is shared, and compares by identity."""
    name: str
    frame: Shared[Opaque]


class Carrier:
    """A token that carries a net, equal to another that carries the same net: a
    transition function is handed a copy that shares the net."""

    def __init__(self) -> None:
        self.net = NetOperations.build([Place("Inside", int)])

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"inside": self.net}

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Carrier) and other.net is self.net

    __hash__ = object.__hash__


def changes(token: Crate) -> PassOn[Crate]:
    token.items.append("extra")
    return PassOn(token)


def keeps(token: Any) -> PassOn[Any]:
    return PassOn(token)


def of(kind: type, token: Any, function, **settings) -> Net:
    return NetOperations.build([
        Place("A", kind, [token], **settings),
        Place("B", kind, **settings),
        Transition("Move", function, inputs=[Arcs.take("token", "A")], outputs=[Arcs.output("b", "B", passes_on="token")]),
    ])


class TestTheComparison:

    @pytest.mark.parametrize("how", HOW)
    def test_a_changed_copy_fails_the_firing_and_the_token_is_back(self, how):
        net = of(Crate, Crate("box", ["one"]), changes)
        before = tokens_and_ids(net, "A")
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(fire(net, how))
        assert "as it landed" in str(failed.value) and "changed" in str(failed.value.__cause__)
        assert tokens_and_ids(net, "A") == before and before[0][0] == Crate("box", ["one"])
        assert net.place("B").tokens == []

    @pytest.mark.parametrize("how", HOW)
    def test_an_unchanged_copy_is_passed_on(self, how):
        net = of(Crate, Crate("box", ["one"]), keeps)
        [kept] = ids_of(net, "A")
        asyncio.run(fire(net, how))
        assert tokens_and_ids(net, "B") == [(Crate("box", ["one"]), kept)]

    @pytest.mark.parametrize("token, kind, settings", [
        (Seal("wax"), Seal, {}),
        (NetOperations.build([Place("Inside", int)]), Net, {"nested": True}),
        (Batch(name="May", frame=Shared(Opaque())), Batch, {}),
    ], ids=["frozen", "a net", "shared"])
    def test_skipped_for_a_token_handed_as_itself_and_for_what_is_shared(self, token, kind, settings):
        net = of(kind, token, keeps, **settings)
        [kept] = ids_of(net, "A")
        asyncio.run(fire(net, "execute_net"))
        [(landed, landed_id)] = tokens_and_ids(net, "B")
        assert landed is token and landed_id == kept

    @pytest.mark.parametrize("kind, cause", [(Tangled, "cannot compare"), (Vague, "ambiguous")])
    def test_a_comparison_that_raises_or_has_no_truth_value_fails_the_firing(self, kind, cause):
        net = of(kind, kind(1), keeps)
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(fire(net, "execute_net"))
        assert cause in str(failed.value.__cause__.__cause__)
        assert len(net.place("A").tokens) == 1 and net.place("B").tokens == []

    def test_a_pydantic_model_is_compared(self):
        def renote(parcel: Parcel) -> PassOn[Parcel]:
            parcel.note = "opened"
            return PassOn(parcel)

        net = a_net(renote)
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(fire(net, "execute_net"))
        assert "changed" in str(failed.value.__cause__)
        assert net.place("A").tokens == [Parcel(id=1)] and net.place("B").tokens == []


# --- a token that cannot be compared -------------------------------------------------------------


def lands_back(net: Net, place: str = "A") -> TransitionFailedError:
    """Fire ``net`` and fail as it lands, its tokens back in ``place`` and nothing deposited."""
    before = tokens_and_ids(net, place)
    with pytest.raises(TransitionFailedError) as failed:
        asyncio.run(fire(net, "execute_net"))
    assert "as it landed" in str(failed.value)
    assert tokens_and_ids(net, place) == before
    assert all(not p.tokens for p in net.places if isinstance(p, Place) and p.name != place)
    return failed.value


def ways_out(error: BaseException) -> None:
    message = str(error)
    assert "Plain" in message and "Define __eq__" in message and "frozen" in message and "Shared" in message


class TestATokenThatCannotBeComparedIsNotPassedOn:
    """Neither frozen nor with an ``==`` other than ``object``'s, nor carrying a net:
    the engine could not tell a changed copy, so ``PassOn`` of it fails the firing,
    and a return annotation that says so is refused at build."""

    @pytest.mark.parametrize("how", HOW)
    def test_alone_it_fails_as_it_lands(self, how):
        net = of(Plain, Plain(1), keeps)
        before = tokens_and_ids(net, "A")
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(fire(net, how))
        ways_out(failed.value.__cause__)
        assert tokens_and_ids(net, "A") == before and net.place("B").tokens == []

    def test_in_a_list(self):
        def every(tokens: list[Plain]) -> list[PassOn[Any]]:
            return [PassOn(token) for token in tokens]

        net = NetOperations.build([
            Place("A", Plain, [Plain(1), Plain(2)]),
            Place("B", Plain),
            Transition("Move", every, inputs=[Arcs.take("tokens", "A", list_of="all", at_least=1)],
                       outputs=[Arcs.output("b", "B", passes_on="tokens")]),
        ])
        ways_out(lands_back(net).__cause__)

    def test_through_a_placement_function(self):
        def function(token: Plain) -> Plain:
            return token

        net = NetOperations.build([
            Place("A", Plain, [Plain(1)]),
            Place("B", Plain),
            Transition("Move", function, placement_function=Placements.function(
                lambda token: Placement([("b", PassOn(token))]), name="to_b"),
                       inputs=[Arcs.take("token", "A")], outputs=[Arcs.output("b", "B", passes_on="token")]),
        ])
        ways_out(lands_back(net).__cause__)

    @pytest.mark.parametrize("token, passes", [
        (Plain(1), False),
        (Equal(1), True),
        (FrozenPlain(1), True),
        (Bulky(Opaque()), False),
        (Holder(Shared(Opaque())), True),
    ], ids=["plain", "with ==", "frozen", "plain field", "shared field"])
    def test_each_way_out_makes_the_same_net_pass(self, token, passes):
        net = of(type(token), token, keeps)
        [kept] = ids_of(net, "A")
        if passes:
            asyncio.run(fire(net, "execute_net"))
            assert tokens_and_ids(net, "B") == [(token, kept)]
        else:
            assert "cannot tell" in str(lands_back(net).__cause__)

    @pytest.mark.parametrize("annotation, outputs", [
        (PassOn[Plain], [Arcs.output("b", "B")]),
        (list[PassOn[Plain]], [Arcs.output("b", "B")]),
        (list[PassOn[Plain] | Equal], [Arcs.output("b", "B")]),
        (Optional[PassOn[Plain]], [Arcs.output("b", "B")]),
        (PassOn[Plain | Equal], [Arcs.output("b", "B")]),
    ], ids=["alone", "in a list", "beside a new token", "in a union", "a union inside"])
    def test_a_return_annotation_that_passes_one_on_is_refused_at_build(self, annotation, outputs):
        def function(token: Plain):
            return PassOn(token)

        function.__annotations__ = {"token": Plain, "return": annotation}
        with pytest.raises(TypeError) as refused:
            NetOperations.build([
                Place("A", Plain, [Plain(1)]), Place("B", Plain), Place("C", Plain),
                Transition("Move", function, inputs=[Arcs.take("token", "A")], outputs=outputs),
            ])
        assert "'Move'" in str(refused.value)
        ways_out(refused.value)

    @pytest.mark.parametrize("kind", [Equal, FrozenPlain, Holder, Carrier])
    def test_a_return_annotation_of_a_way_out_builds(self, kind):
        def function(token):
            return PassOn(token)

        function.__annotations__ = {"token": kind, "return": PassOn[kind]}
        NetOperations.build([
            Place("A", kind, nested=kind is Carrier), Place("B", kind, nested=kind is Carrier),
            Transition("Move", function, inputs=[Arcs.take("token", "A")],
                       outputs=[Arcs.output("b", "B", passes_on="token")]),
        ])

    @pytest.mark.parametrize("annotation", [PassOn[Any], PassOn, list[PassOn[Any]]])
    def test_an_annotation_that_names_no_class_is_left_to_the_landing(self, annotation):
        def function(token: Plain):
            return PassOn(token)

        function.__annotations__ = {"token": Plain, "return": annotation}
        net = NetOperations.build([
            Place("A", Plain, [Plain(1)]), Place("B", Plain),
            Transition("Move", function, inputs=[Arcs.take("token", "A")],
                       outputs=[Arcs.output("b", "B", passes_on="token")]),
        ])
        ways_out(lands_back(net).__cause__)


# --- misuse --------------------------------------------------------------------------------------


class TestMisuseFailsTheFiring:

    def fails(self, net: Net, why: str, how: str = "execute_net") -> TransitionFailedError:
        before = {place.name: tokens_and_ids(net, place.name) for place in net.places if isinstance(place, Place)}
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(fire(net, how))
        assert "as it landed" in str(failed.value), "it fails as it lands"
        assert why in str(failed.value.__cause__)
        after = {place.name: tokens_and_ids(net, place.name) for place in net.places if isinstance(place, Place)}
        assert after == before, "the tokens are back and nothing landed"
        return failed.value

    @pytest.mark.parametrize("how", HOW)
    def test_an_object_the_firing_did_not_take(self, how):
        def forge(parcel: Parcel) -> PassOn[Parcel]:
            return PassOn(Parcel(id=parcel.id))

        self.fails(a_net(forge), "did not take", how)

    def test_a_token_it_only_read(self):
        def function(parcel: Parcel, label: Parcel) -> PassOn[Parcel]:
            return PassOn(label)

        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=1)]),
            Place("Labels", Parcel, [Parcel(id=9)]),
            Place("B", Parcel),
            Transition("Move", function, inputs=[Arcs.take("parcel", "A"), Arcs.read("label", "Labels")],
                       outputs=[Arcs.output("b", "B", passes_on="parcel")]),
        ])
        self.fails(net, "did not take")

    def test_one_token_twice_in_one_list(self):
        def twice(parcel: Parcel) -> list[PassOn[Parcel]]:
            return [PassOn(parcel), PassOn(parcel)]

        self.fails(a_net(twice), "a second time")

    def along_b_and_c(self, function, kind: Any = Parcel, token: Any = None, passing: tuple[str, ...] = ("b", "c")) -> Net:
        """``A -Move-> B, C``, the arcs named in ``passing`` passing on the token."""
        nested = kind is Carrier
        return NetOperations.build([
            Place("A", kind, [token if token is not None else Parcel(id=1)], nested=nested),
            Place("B", kind, nested=nested),
            Place("C", kind, nested=nested),
            Transition("Move", function, inputs=[Arcs.take("token", "A")], outputs=[
                Arcs.output(name, name.upper(), **({"passes_on": "token"} if name in passing else {}))
                for name in ("b", "c")
            ]),
        ])

    def test_one_token_along_two_arcs(self):
        def twice(token: Parcel) -> Results:
            return Results(b=PassOn(token), c=PassOn(token))

        self.fails(self.along_b_and_c(twice), "a second time")

    def test_one_passed_on_object_named_for_a_second_arc(self):
        def twice(token: Parcel) -> Results:
            passed = PassOn(token)
            return Results(b=passed, c=passed)

        self.fails(self.along_b_and_c(twice), "along a second arc")

    def test_a_token_that_carries_a_net_passed_on_and_sent_as_new(self):
        def both(token: Carrier) -> Results:
            return Results(b=PassOn(token), c=token)

        self.fails(self.along_b_and_c(both, Carrier, Carrier(), passing=("b",)), "carries a net")

    def test_a_token_that_carries_a_net_named_for_two_arcs(self):
        def same(token: Carrier) -> Results:
            return Results(b=token, c=token)

        self.fails(self.along_b_and_c(same, Carrier, Carrier(), passing=()), "carries a net")

    def test_inside_a_list_that_lands_as_one_token(self):
        def wrapped(parcels: list[Parcel]) -> list[PassOn[Parcel]]:
            return [PassOn(parcel) for parcel in parcels]

        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=1)]),
            Place("Lists", list[Parcel]),
            Transition("Move", wrapped, inputs=[Arcs.take("parcels", "A", list_of="all", at_least=1)],
                       outputs=[Arcs.output("lists", "Lists", passes_on="parcels", count=1)]),
        ])
        self.fails(net, "lands as one token")

    def test_inside_a_tuple_which_is_always_one_token(self):
        def paired(parcel: Parcel) -> tuple[PassOn[Parcel], int]:
            return PassOn(parcel), parcel.id

        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=1)]),
            Place("Pairs", Any),
            Transition("Move", paired, inputs=[Arcs.take("parcel", "A")], outputs=[Arcs.output("pairs", "Pairs")]),
        ])
        self.fails(net, "a PassOn inside the tuple that lands as one token in place 'Pairs'")

    def test_a_return_annotation_with_one_inside_a_tuple_fits_no_place_of_the_token_s_type(self):
        def paired(parcel: Parcel) -> tuple[PassOn[Parcel], int]:
            return PassOn(parcel), parcel.id

        with pytest.raises(TypeError, match="does not match return type"):
            NetOperations.build([
                Place("A", Parcel, [Parcel(id=1)]),
                Place("Pairs", tuple[Parcel, int]),
                Transition("Move", paired, inputs=[Arcs.take("parcel", "A")],
                           outputs=[Arcs.output("pairs", "Pairs")]),
            ])


# --- a place keeps its order of arrival ----------------------------------------------------------


def refuse(parcel: Parcel) -> Parcel:
    raise RuntimeError("refused")


def is_one(parcel: Parcel) -> bool:
    return parcel.id == 1


def refusal(net: Net) -> Transition:
    return next(transition for transition in net.transitions if transition.name == "Refuse")


class TestAPlaceKeepsItsOrderOfArrival:
    """``B`` holds a 7 when the 1 is passed on into it with an id lower than the 7's,
    then a 9 comes: the place is 7, 1, 9 by arrival, which its ids do not say."""

    def arrived(self) -> Net:
        net = NetOperations.build([
            Place("A", Parcel, [Parcel(id=1)]),
            Place("B", Parcel, [Parcel(id=7)]),
            Place("Out", Parcel),
            Transition("Move", pass_on, inputs=[Arcs.take("parcel", "A")],
                       outputs=[Arcs.output("b", "B", passes_on="parcel")]),
            Transition("Refuse", refuse, inputs=[Arcs.take("parcel", "B", filter=Filters.function(is_one))],
                       outputs=[Arcs.output("out", "Out")]),
        ])
        NetOperations.switch_off(net, "Refuse")
        asyncio.run(fire(net, "execute_net"))
        TokenIds._append(net, net.place("B"), [Parcel(id=9)])
        seven, one, nine = ids_of(net, "B")
        assert [parcel.id for parcel in net.place("B").tokens] == [7, 1, 9] and one < seven < nine
        NetOperations.switch_on(net, "Refuse")
        NetOperations.switch_off(net, "Move")
        return net

    @pytest.mark.parametrize("how", HOW)
    def test_a_failed_firing_puts_a_token_back_where_it_stood(self, how):
        net = self.arrived()
        before = tokens_and_ids(net, "B")
        with pytest.raises(TransitionFailedError):
            asyncio.run(fire(net, how))
        assert tokens_and_ids(net, "B") == before

    def test_a_token_goes_back_before_one_that_came_while_it_was_out(self):
        net = self.arrived()
        place = net.place("B")
        names_to_nodes = {p.name: p for p in net.places}
        firing_ids = FiringTokenIds()
        NetOperations._stage_1_extract_argument_tokens_from_places(
            transition=refusal(net),
            transition_names_to_incoming_arcs={"Refuse": tuple(refusal(net).inputs)},
            place_names_to_nodes=names_to_nodes, firing_ids=firing_ids, net=net,
        )
        moved = net.next_token_id - 3  # an old id, passed on into the place
        TokenIds._append(net, place, [Parcel(id=5)], [moved])
        NetOperations._put_back_taken(firing_ids, names_to_nodes, net)
        assert [parcel.id for parcel in place.tokens] == [7, 1, 9, 5]

    def test_a_query_lists_the_place_in_its_order(self):
        net = self.arrived()
        seven, one, nine = ids_of(net, "B")
        assert [match.token_id for match in Query.matches(net, places=["B"])] == [seven, one, nine]

    def test_a_save_and_a_load_keep_the_place_s_order(self):
        net = self.arrived()
        saved = NetJson.save(net)
        assert [parcel["id"] for parcel in saved["marking"]["B"]] == [7, 1, 9]
        fresh = self.arrived()
        NetJson.load_into(fresh, saved)
        assert [parcel.id for parcel in fresh.place("B").tokens] == [7, 1, 9]
        before = tokens_and_ids(fresh, "B")
        with pytest.raises(TransitionFailedError):
            asyncio.run(fire(fresh, "execute_net"))
        assert tokens_and_ids(fresh, "B") == before, "a token taken after a load goes back where it stood"

    def test_while_a_token_is_taken_the_place_lists_the_others(self):
        net = self.arrived()
        names_to_nodes = {p.name: p for p in net.places}
        NetOperations._stage_1_extract_argument_tokens_from_places(
            transition=refusal(net),
            transition_names_to_incoming_arcs={"Refuse": tuple(refusal(net).inputs)},
            place_names_to_nodes=names_to_nodes, firing_ids=FiringTokenIds(), net=net,
        )
        seven, nine = ids_of(net, "B")
        assert [parcel.id for parcel in net.place("B").tokens] == [7, 9] and seven < nine


# --- types ---------------------------------------------------------------------------------------


class TestTypes:

    @pytest.mark.parametrize("annotation, read", [
        (PassOn[Parcel], Parcel),
        (PassOn, Any),
        (list[PassOn[Parcel]], list[Parcel]),
        (list[PassOn[Parcel] | Parcel], list[Parcel]),
        (tuple[PassOn[Parcel], list[int]], tuple[PassOn[Parcel], list[int]]),
        (list[tuple[PassOn[int], ...]], list[tuple[PassOn[int], ...]]),
        (Optional[PassOn[Parcel]], Optional[Parcel]),
        (Parcel, Parcel),
    ])
    def test_a_return_annotation_reads_what_is_passed_on_as_its_token(self, annotation, read):
        assert CompareTypes.passed_on_as_tokens(annotation) == read

    def test_a_net_whose_transition_function_passes_on_another_type_is_refused(self):
        def wrong(parcel: Parcel) -> PassOn[int]:
            return PassOn(parcel.id)

        with pytest.raises(TypeError, match="does not match return type"):
            a_net(wrong)

    def test_a_pass_on_is_routed_by_its_token_s_type(self):
        def function(n: int) -> PassOn[int] | str:
            return PassOn(n)

        net = NetOperations.build([
            Place("A", int, [3]),
            Place("Words", str),
            Place("Numbers", int),
            Transition("Move", function, inputs=[Arcs.take("n", "A")],
                       outputs=[Arcs.output("words", "Words", at_least=0, at_most=1),
                                Arcs.output("numbers", "Numbers", passes_on="n", at_least=0, at_most=1)]),
        ])
        [kept] = ids_of(net, "A")
        asyncio.run(fire(net, "execute_net"))
        assert tokens_and_ids(net, "Numbers") == [(3, kept)]

    def test_a_pass_on_cannot_be_changed_or_subclassed(self):
        passed = PassOn(3)
        with pytest.raises(AttributeError):
            passed.token = 4  # type: ignore[misc]
        with pytest.raises(TypeError):
            type("Mine", (PassOn,), {})
        assert repr(passed) == "PassOn(3)"


# --- the wire ------------------------------------------------------------------------------------


@petri_net(name="passing-on", description="A parcel passed on, and one through a port")
def passing_on() -> Net:
    return NetOperations.build([
        Place("Out", Parcel, [Parcel(id=7)]),
        Place("In", Parcel, [Parcel(id=1)]),
        Place("Gate", Parcel, [Parcel(id=2)]),
        SubnetPlace("Level", a_level()),
        Transition("Move", pass_on, inputs=[Arcs.take("parcel", "In")],
                   outputs=[Arcs.output("out", "Out", passes_on="parcel")]),
        Transition("Enter", pass_on, inputs=[Arcs.take("parcel", "Gate")],
                   outputs=[Arcs.output("lobby", Port("Level", "Lobby"), passes_on="parcel")]),
    ], exposed=True)


class TestTheWire:

    async def send(self, owner: Owner, method: str, params: Optional[dict] = None) -> list[dict]:
        self.sent = getattr(self, "sent", 0) + 1
        out = await owner.handle({"id": str(self.sent), "method": method, "params": params or {}})
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        return lines

    async def run(self) -> tuple[list[dict], list[dict], dict, list[dict]]:
        owner = Owner(Registry.from_factories([passing_on]))
        loaded = await self.send(owner, "load", {"net": "passing-on"})
        state = loaded[-1]["result"]["state"] if "state" in loaded[-1]["result"] else (
            (await self.send(owner, "get_state"))[-1]["result"])
        moved = await self.send(owner, "fire", {"wait": True})
        entered = await self.send(owner, "fire", {"wait": True})
        after = (await self.send(owner, "get_state"))[-1]["result"]
        log = (await self.send(owner, "get_log"))[-1]["result"]["entries"]
        return [state, after], moved + entered, after, log

    def test_a_passed_on_token_is_consumed_and_produced_under_one_id(self):
        [before, after], lines, _, log = asyncio.run(self.run())
        [first_in] = (token["id"] for token in before["marking"]["places"]["In"]["tokens"])
        [second_in] = (token["id"] for token in before["marking"]["places"]["Gate"]["tokens"])
        launched = [line["params"] for line in lines if line.get("method") == "launched"]
        landed = [line["params"] for line in lines if line.get("method") == "landed"]
        assert [(line["firing"], line["transition"]) for line in launched] == [(1, "Move"), (2, "Enter")]
        assert [(line["firing"], line["transition"]) for line in landed] == [(1, "Move"), (2, "Enter")]
        assert launched[0]["tokens"] == [{"arc": "parcel", "place": "In", "id": first_in, "does": "take"}]
        assert [(token["arc"], token["place"], token.get("port"), token["id"]) for token in landed[0]["produced"]] == [
            ("out", "Out", None, first_in),
        ]
        assert [token["id"] for token in after["marking"]["places"]["Out"]["tokens"]][-1] == first_in
        assert log[0]["consumed"] == [{"arc": "parcel", "place": "In", "id": first_in}]
        assert log[0]["produced"] == [{"arc": "out", "place": "Out", "id": first_in}]
        # Through a port into the subnet: an id of the subnet's.
        assert launched[1]["tokens"] == [{"arc": "parcel", "place": "Gate", "id": second_in, "does": "take"}]
        [produced] = landed[1]["produced"]
        assert (produced["arc"], produced["place"], produced.get("port")) == ("lobby", "Level", "Lobby")
        assert produced["id"] != second_in
