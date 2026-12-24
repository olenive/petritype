"""What a transition function is handed along an arc that takes or reads: a copy
of each token unless its type is frozen, sharing the nets the token carries, so
that the token itself stays the engine's, to be put back if the firing fails or
left as it was by a read (``Copies``). Frozen is judged from the token's own class
through every field, once per class and per net. A guard, a filter and a key
function are handed the tokens themselves."""

from unittest.mock import ANY
import asyncio
import datetime
import enum
import pickle
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Any, Literal, NamedTuple, NewType, Optional, Tuple
from uuid import UUID

import pytest
from pydantic import BaseModel, ConfigDict, PrivateAttr

from petritype import Guards
from petritype.core.events import ArcToken, Landed, Launched, LaunchedToken
from petritype.core.filters import Filters
from petritype.core.keys import Key
from petritype.core.net_components import (
    Arcs,
    Copies,
    Net,
    NetOperations,
    Place,
    Transition,
    TransitionFailedError,
)
from petritype.runtime import ExecutionMode, RunContext, Runner
from firing_helpers import fire_and_land


HOW = ["execute_net", "sequential", "concurrent"]


async def fire(net: Net, how: str) -> None:
    if how == "execute_net":
        await fire_and_land(net, times=None)
    else:
        await Runner.run(RunContext(net=net, mode=ExecutionMode(how)))


# --- token types ------------------------------------------------------------------------------


@dataclass
class Crate:
    label: str
    items: list = field(default_factory=list)


@dataclass(frozen=True)
class Badge:
    name: str
    rank: int


@dataclass(frozen=True)
class Roster:
    names: list


class Colour(enum.Enum):
    RED = "red"
    BLUE = [1, 2]  # a member's value may change; the member is still itself when copied


class Point(NamedTuple):
    x: int
    y: int


class Pair(NamedTuple):
    first: int
    rest: list


class LooseTuple(tuple):
    """A tuple subclass whose instances carry attributes of their own."""


class Score(int):
    """An int subclass, which may carry attributes of its own."""


class Plain:
    """An object hashed by its identity, whose attributes may change."""


Name = NewType("Name", str)


@dataclass(frozen=True)
class Everything:
    nothing: None
    flag: bool
    count: int
    share: float
    turn: complex
    name: str
    blob: bytes
    price: Decimal
    part: Fraction
    key: UUID
    day: datetime.date
    moment: datetime.datetime
    hour: datetime.time
    span: datetime.timedelta
    zone: datetime.timezone
    colour: Colour
    maybe: Optional[int]
    either: int | str
    many: tuple[int, ...]
    two: Tuple[str, int]
    none: tuple[()]
    tags: frozenset[str]
    size: Literal["small", "large"]
    badge: Badge
    point: Point
    alias: Name


@dataclass(frozen=True)
class Node:
    """A frozen class that refers to itself."""
    value: int
    next: Optional["Node"]


@dataclass(frozen=True)
class Outer:
    """Not frozen, for its list; ``Inner`` refers back to it and is frozen only if it is."""
    inner: "Inner"
    notes: list


@dataclass(frozen=True)
class Inner:
    outer: Optional[Outer]


class FrozenTicket(BaseModel):
    model_config = ConfigDict(frozen=True)
    code: str
    seat: int
    badge: Badge


class FrozenWithAList(BaseModel):
    model_config = ConfigDict(frozen=True)
    code: str
    stops: list[str]


class Ticket(BaseModel):
    code: str


class FrozenOpenTicket(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow")
    code: str


class FrozenTicketWithANote(BaseModel):
    model_config = ConfigDict(frozen=True)
    code: str
    _note: list = PrivateAttr(default_factory=list)


@dataclass(frozen=True)
class Untyped:
    anything: Any


@dataclass(frozen=True)
class BareTuple:
    members: tuple


@dataclass(frozen=True)
class BareTypingTuple:
    members: Tuple


class Fragile:
    """A token that cannot be copied."""

    def __deepcopy__(self, memo):
        raise RuntimeError("this token cannot be copied")


# --- the judgement ----------------------------------------------------------------------------


FROZEN = {
    "None": None, "bool": True, "int": 3, "float": 2.5, "complex": 1j, "str": "a", "bytes": b"a",
    "Decimal": Decimal("1.5"), "Fraction": Fraction(1, 3), "UUID": UUID(int=7),
    "date": datetime.date(2026, 12, 4), "datetime": datetime.datetime(2026, 12, 4, 9),
    "time": datetime.time(9), "timedelta": datetime.timedelta(1), "timezone": datetime.timezone.utc,
    "an Enum member": Colour.BLUE,
    "a tuple of frozen things": (1, "a", (2.5, None)), "the empty tuple": (),
    "a frozenset of frozen things": frozenset({"a", (1, 2)}), "a named tuple of frozen things": Point(1, 2),
    "a frozen dataclass": Badge("Ada", 3),
    "a frozen dataclass of every frozen field": Everything(
        None, True, 1, 1.5, 1j, "a", b"a", Decimal(1), Fraction(1), UUID(int=1), datetime.date(2026, 1, 1),
        datetime.datetime(2026, 1, 1), datetime.time(1), datetime.timedelta(1), datetime.timezone.utc, Colour.RED,
        None, "b", (1, 2), ("a", 1), (), frozenset({"t"}), "small", Badge("Ada", 3), Point(1, 2), Name("Ada"),
    ),
    "a frozen class that refers to itself": Node(1, Node(2, None)),
    "a frozen pydantic model": FrozenTicket(code="A1", seat=3, badge=Badge("Ada", 3)),
}

NOT_FROZEN = {
    "a list": [1, 2], "a dict": {"a": 1}, "a set": {1}, "a bytearray": bytearray(b"a"),
    "an int subclass": Score(3), "a tuple subclass with attributes": LooseTuple((1, 2)),
    "a tuple holding a list": (1, [2]), "a frozenset holding a non-frozen object": frozenset({Plain()}),
    "a named tuple holding a list": Pair(1, [2]),
    "a dataclass": Crate("a"), "a frozen dataclass with a list field": Roster(["Ada"]),
    "a frozen dataclass with a field of any type": Untyped(1), "a frozen dataclass with a bare tuple": BareTuple((1,)),
    "a frozen dataclass with a bare typing.Tuple": BareTypingTuple((1,)),
    "a frozen class that holds a list": Outer(Inner(None), []),
    "a frozen class whose field's class holds a list": Inner(Outer(Inner(None), [])),
    "a pydantic model": Ticket(code="A1"),
    "a frozen pydantic model with an unfrozen field": FrozenWithAList(code="A1", stops=["Depot"]),
    "a frozen pydantic model that allows extra fields": FrozenOpenTicket(code="A1"),
    "a frozen pydantic model with a private attribute": FrozenTicketWithANote(code="A1"),
    "an object": object(),
}


class TestTheJudgement:

    @pytest.mark.parametrize("token", FROZEN.values(), ids=list(FROZEN))
    def test_a_frozen_token_is_handed_as_itself(self, token):
        judged: dict = {}
        assert Copies.frozen(token, judged)
        assert Copies.handed(token, judged, {}) is token

    @pytest.mark.parametrize("token", NOT_FROZEN.values(), ids=list(NOT_FROZEN))
    def test_any_other_token_is_handed_as_a_copy(self, token):
        judged: dict = {}
        assert not Copies.frozen(token, judged)
        handed = Copies.handed(token, judged, {})
        assert handed is not token and type(handed) is type(token)

    def test_a_class_is_judged_once_and_remembered(self):
        judged: dict = {}
        assert Copies.frozen(Badge("Ada", 3), judged) and judged[Badge] is True
        assert not Copies.frozen(Crate("a"), judged) and judged[Crate] is False
        judged[Badge] = False  # what is remembered is what is believed
        assert not Copies.frozen(Badge("Ada", 3), judged)

    def test_a_tuple_is_judged_by_its_members_each_time(self):
        judged: dict = {}
        assert Copies.frozen((1, 2), judged) and not Copies.frozen((1, [2]), judged)
        assert tuple not in judged

    def test_a_verdict_made_while_a_class_was_being_judged_is_kept_only_when_it_holds(self):
        """``Inner`` refers back to ``Outer``, assumed frozen while ``Outer`` is judged,
        so ``Inner`` is found frozen on that assumption; ``Outer`` is not, for its list,
        so ``Inner`` is not remembered as frozen, and is judged not frozen after."""
        judged: dict = {}
        assert not Copies.frozen_class(Outer, judged)
        assert judged.get(Inner) is not True
        assert not Copies.frozen_class(Inner, judged)
        judged = {}
        assert Copies.frozen_class(Node, judged) and judged == {Node: True}

    def test_a_token_that_carries_a_net_is_handed_as_itself(self):
        net = NetOperations.build([Place("Members", str, ["Ada"])])
        assert not Copies.frozen(net, {})
        assert Copies.handed(net, {}, {}) is net

    def test_what_the_copies_of_one_firing_share_they_share(self):
        shared = Crate("shared")
        memo: dict = {}
        first, second = (Copies.handed(Crate("a", [shared]), {}, memo), Copies.handed(Crate("b", [shared]), {}, memo))
        assert first.items[0] is second.items[0] and first.items[0] is not shared


# --- in a firing ------------------------------------------------------------------------------


def failing(crate: Crate) -> Crate:
    crate.items.append("broken")
    crate.label = "changed"
    raise RuntimeError("dropped")


def failing_many(crates: list[Crate]) -> Crate:
    for crate in crates:
        crate.items.append("broken")
    crates.clear()
    raise RuntimeError("dropped")


class TestATransitionFunctionHandedCopies:

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("list_of", [None, 1, 2, "all"])
    def test_a_transition_function_that_changes_what_it_took_and_fails_leaves_the_token_unchanged(self, how, list_of):
        crates = [Crate("a", ["apple"]), Crate("b"), Crate("c")]
        net = NetOperations.build([
            Place("Crates", Crate, crates),
            Place("Out", Crate),
            Transition(
                "Pack", failing if list_of is None else failing_many,
                inputs=[Arcs.take("crate" if list_of is None else "crates", "Crates", list_of=list_of)],
                outputs=[Arcs.output("out", "Out")],
            ),
        ])
        ids = net.place("Crates").token_ids
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(fire(net, how))
        assert net.place("Crates").tokens == [Crate("a", ["apple"]), Crate("b"), Crate("c")]
        assert all(a is b for a, b in zip(net.place("Crates").tokens, crates)), "the tokens themselves are back"
        assert net.place("Crates").token_ids == ids
        taken = failed.value.consumed["crate" if list_of is None else "crates"]
        if list_of is None:
            assert taken is crates[0], "one token, as itself"
        else:
            assert isinstance(taken, list) and all(a is b for a, b in zip(taken, crates)), "a list, a 1 included"

    def test_a_transition_function_handed_a_frozen_token_is_handed_the_token_itself(self):
        seen = []

        def look(badge: Badge, ticket: FrozenTicket, point: Point) -> str:
            seen.extend([badge, ticket, point])
            return badge.name

        badge, ticket, point = Badge("Ada", 3), FrozenTicket(code="A1", seat=3, badge=Badge("Ada", 3)), Point(1, 2)
        net = NetOperations.build([
            Place("Badges", Badge, [badge]),
            Place("Tickets", FrozenTicket, [ticket]),
            Place("Points", Point, [point]),
            Place("Seen", str),
            Transition(
                "Look", look,
                inputs=[Arcs.take("badge", "Badges"), Arcs.read("ticket", "Tickets"), Arcs.read("point", "Points")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
        ])
        asyncio.run(fire(net, "execute_net"))
        assert seen[0] is badge and seen[1] is ticket and seen[2] is point

    def test_a_frozen_pydantic_model_with_an_unfrozen_field_is_handed_a_copy(self):
        seen = []

        def ride(ticket: FrozenWithAList) -> str:
            seen.append(ticket)
            ticket.stops.append("Harbour")
            return ticket.code

        ticket = FrozenWithAList(code="A1", stops=["Depot"])
        net = NetOperations.build([
            Place("Tickets", FrozenWithAList, [ticket]),
            Place("Seen", str),
            Transition("Ride", ride, inputs=[Arcs.read("ticket", "Tickets")], outputs=[Arcs.output("seen", "Seen")]),
        ])
        asyncio.run(fire_and_land(net))
        assert seen[0] is not ticket and ticket.stops == ["Depot"]

    @pytest.mark.parametrize("does", ["take", "read"])
    def test_a_token_that_carries_a_net_is_handed_as_itself(self, does):
        seen = []

        def call(squad: Net) -> str:
            seen.append(squad)
            return "called"

        squad = NetOperations.build([Place("Members", str, ["Ada"])])
        net = NetOperations.build([
            Place("Barracks", Net, [squad], nested=True),
            Place("Roll", str),
            Transition(
                "Call", call, inputs=[Arcs.take("squad", "Barracks") if does == "take" else Arcs.read("squad", "Barracks")],
                outputs=[Arcs.output("roll", "Roll")],
            ),
        ])
        asyncio.run(fire_and_land(net))
        assert seen == [squad] and seen[0] is squad

    def test_a_transition_function_that_returns_its_copy_makes_a_new_token(self):
        def keep(crate: Crate) -> Crate:
            return crate

        crate = Crate("a")
        net = NetOperations.build([
            Place("Crates", Crate, [crate]),
            Place("Out", Crate),
            Transition("Keep", keep, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("out", "Out")]),
        ], record_events=True)
        asyncio.run(fire_and_land(net))
        [kept] = net.place("Out").tokens
        assert kept == crate and kept is not crate
        launched, landed = net.drain_events()
        assert launched == Launched(1, "Keep", ANY, (LaunchedToken("crate", "Crates", 1, "take"),))
        assert isinstance(landed, Landed)
        assert (landed.firing, landed.transition, landed.produced) == (1, "Keep", (ArcToken("out", "Out", 2),))

    def test_a_read_hands_a_copy_and_the_place_keeps_the_token_itself(self):
        seen = []

        def look(order: str, view: Crate) -> str:
            seen.append(view)
            return order

        view = Crate("v")
        net = NetOperations.build([
            Place("Orders", str, ["x"]),
            Place("Views", Crate, [view]),
            Place("Done", str),
            Transition(
                "Look", look,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("view", "Views")],
                outputs=[Arcs.output("done", "Done")],
            ),
        ])
        asyncio.run(fire_and_land(net))
        assert seen[0] is not view and seen[0] == view
        assert net.place("Views").tokens[0] is view

    @pytest.mark.parametrize("how", HOW)
    @pytest.mark.parametrize("does", ["take", "read"])
    def test_a_token_that_cannot_be_copied_is_an_error_before_launch_and_every_token_stays(self, how, does):
        """As for a guard that raises: the copy's own error reaches the caller, with a
        note naming the transition and the token, and no firing is recorded."""
        fragile = Fragile()

        def use(order: str, token: Fragile) -> str:
            return order

        net = NetOperations.build([
            Place("Orders", str, ["Order"]),
            Place("Fragile", Fragile, [fragile]),
            Place("Done", str),
            Transition(
                "Use", use,
                inputs=[Arcs.take("order", "Orders"),
                        Arcs.take("token", "Fragile") if does == "take" else Arcs.read("token", "Fragile")],
                outputs=[Arcs.output("done", "Done")],
            ),
        ], record_events=True)
        orders, fragiles = net.place("Orders").token_ids, net.place("Fragile").token_ids
        with pytest.raises(RuntimeError) as raised:
            asyncio.run(fire(net, how))
        assert type(raised.value) is RuntimeError and str(raised.value) == "this token cannot be copied"
        assert raised.value.__notes__ == [
            f"Transition 'Use' did not launch: copying the token {fragiles[0]} of place 'Fragile', which its arc "
            f"'token' {does}s, raised this before any token was taken, so nothing changed and no firing was recorded."
        ]
        assert net.place("Orders").tokens == ["Order"] and net.place("Orders").token_ids == orders
        assert net.place("Fragile").tokens == [fragile] and net.place("Fragile").token_ids == fragiles
        assert net.place("Done").tokens == [] and not net.in_flight
        assert net.drain_events() == [], "no firing launched, so none is recorded"


# --- remembered per net -----------------------------------------------------------------------


def pack(crate: Crate) -> str:
    return crate.label


def packing(*crates: Crate) -> Net:
    return NetOperations.build([
        Place("Crates", Crate, list(crates)),
        Place("Labels", str),
        Transition("Pack", pack, inputs=[Arcs.take("crate", "Crates")], outputs=[Arcs.output("labels", "Labels")]),
    ])


class TestTheJudgementIsRememberedPerNet:

    def test_each_net_judges_for_itself(self):
        first, second = packing(Crate("a")), packing(Crate("b"))
        assert first._frozen == {} and second._frozen == {}
        asyncio.run(fire_and_land(first))
        assert first._frozen == {Crate: False} and second._frozen == {}, "no state outside the net"

    def test_a_net_judges_by_what_it_remembers(self):
        """What a net remembers is what it believes: told that a class is frozen,
        it hands that class's tokens over as themselves."""
        seen = []

        def look(crate: Crate) -> str:
            seen.append(crate)
            return crate.label

        crate = Crate("a")
        net = NetOperations.build([
            Place("Crates", Crate, [crate]),
            Place("Labels", str),
            Transition("Look", look, inputs=[Arcs.read("crate", "Crates")], outputs=[Arcs.output("labels", "Labels")]),
        ])
        net._frozen[Crate] = True
        asyncio.run(fire_and_land(net))
        assert seen[0] is crate
        assert packing(Crate("b"))._frozen == {}

    def test_a_pickle_leaves_out_what_a_net_judged(self):
        """A class defined in a function cannot be pickled, so a net that judged one
        is pickled without the judgement, and judges again."""
        @dataclass
        class Local:
            label: str

        net = NetOperations.build([Place("Crates", Crate, [Crate("a")])])
        net._frozen.update({Local: False, Crate: False})
        again = pickle.loads(pickle.dumps(net))
        assert again._frozen == {} and again.place("Crates").tokens == [Crate("a")]
        assert net._frozen == {Local: False, Crate: False}, "the net pickled keeps its own"

    def test_a_copy_of_a_net_keeps_what_it_judged_apart(self):
        net = packing(Crate("a"), Crate("b"))
        asyncio.run(fire_and_land(net))
        copied = deepcopy(net)
        assert copied._frozen == net._frozen and copied._frozen is not net._frozen


# --- questions are handed the tokens themselves -----------------------------------------------


class TestQuestionsAreHandedTheTokensThemselves:

    def test_a_guard_a_filter_and_a_key_function_see_the_token_itself(self):
        crate = Crate("a")
        guarded, filtered, keyed = [], [], []

        def fits(crate: Crate) -> bool:
            guarded.append(crate)
            return True

        def labelled(crate: Crate) -> bool:
            filtered.append(crate)
            return True

        def label_of(crate: Crate) -> str:
            keyed.append(crate)
            return crate.label

        net = NetOperations.build([
            Place("Crates", Crate, [crate], keys={"label": Key(label_of, kind=str)}),
            Place("Labels", str),
            Transition(
                "Pack", pack, guard=Guards.function(fits),
                inputs=[Arcs.take("crate", "Crates", filter=Filters.all_of(
                    Filters.function(labelled), Filters.equal("label", "a"),
                ))],
                outputs=[Arcs.output("labels", "Labels")],
            ),
        ])
        asyncio.run(fire_and_land(net))
        assert guarded and filtered and keyed
        assert all(seen is crate for seen in (*guarded, *filtered, *keyed))
