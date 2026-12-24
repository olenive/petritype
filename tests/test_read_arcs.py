"""Read arcs, the input arcs that ``does="read"``, one token, one a filter keeps or
every token (a survey arc), hand the transition function tokens to look at without
taking them: copies unless a token is frozen, a copy sharing the nets its token
carries, so a change the transition function makes to what it reads never reaches
the place. No token moves and no id changes: the firing's ``Launched`` event lists
each token read, as read, and no other event tells of them; a net is handed over
itself and keeps its ``net_id``."""

from unittest.mock import ANY
import asyncio
from dataclasses import dataclass, replace

import pytest
from pydantic import ValidationError

from petritype import Guards, petri_net
from petritype.core.events import ArcToken, Failed, Landed, Launched, LaunchedToken, Port
from petritype.core.net_components import (
    Arcs,
    Net,
    NetCheck,
    NetOperations,
    FiringTokenIds,
    HeldTokens,
    NestedNets,
    Transition,
    Place,
    MapPlaceNames,
    MapTransitionNames,
    SubnetPlace,
    TransitionFailedError,
)
from petritype.core.filters import Filters
from petritype.runner import protocol as wire
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, RunContext, Runner
from firing_helpers import fire_and_land


def run(coroutine):
    return asyncio.run(coroutine)


@dataclass
class Unit:
    name: str
    hp: int = 10


@dataclass
class Order:
    unit: str


UNIT_KEYS = ("name", "hp")
# The unit an order names: the order's key "unit" equals the unit's key "name".
BY_ORDER = Guards.same_key(("order", "unit"), ("unit", "name"))
STANDING = Filters.at_least("hp", 1)


def build(*nodes, units=(), orders=(), places=(), exposed=False):
    """Units, orders, the nodes given, and a ``Seen`` place for what the transition functions saw."""
    return NetOperations.build([
        Place("Units", Unit, list(units), keys=UNIT_KEYS),
        Place("Orders", Order, list(orders), keys=("unit",)),
        Place("Seen", str),
        *places,
        *nodes,
    ], record_events=True, exposed=exposed)


def fire(net) -> int:
    fired = run(fire_and_land(net, times=1))
    return fired


def tokens(net, place):
    return list(net.place_named(place).tokens)


def ids(net, place):
    return list(net.place_named(place).token_ids)


def timeless(events):
    """The events with every landing's ``duration_ms``, the one value that varies
    from run to run, set to zero, so a whole log compares by equality."""
    return [replace(event, duration_ms=0.0) if isinstance(event, Landed) else event for event in events]


def launched(firing, transition, taken, read):
    """The ``Launched`` event of a firing that took ``taken`` and then read ``read``,
    each given as ``(arc, place, id)``: the taking arc is declared first."""
    return Launched(firing, transition, ANY, (
        *(LaunchedToken(arc, place, token_id, "take") for arc, place, token_id in taken),
        *(LaunchedToken(arc, place, token_id, "read") for arc, place, token_id in read),
    ))


def look(order: Order, unit: Unit) -> str:
    return f"{order.unit} saw {unit.name}"


def look_at_front(order: Order, unit: Unit) -> str:
    return f"front {unit.name}"


def count(order: Order, units: list[Unit]) -> str:
    return ", ".join(unit.name for unit in units) or "nobody"


# --- the three forms ------------------------------------------------------------------------------


class TestTheThreeForms:

    def test_a_read_arc_hands_over_a_copy_of_the_front_token(self):
        seen = []

        def function(order: Order, unit: Unit) -> str:
            seen.append(unit)
            return unit.name

        net = build(
            Transition(
                "Look", function,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("unit", "Units")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            units=[Unit("Ada"), Unit("Ben")], orders=[Order("x")],
        )
        before, (order,) = ids(net, "Units"), ids(net, "Orders")
        assert fire(net) == 1
        assert tokens(net, "Seen") == ["Ada"]
        front = net.place_named("Units").tokens[0]
        assert seen[0] == front and seen[0] is not front, "a copy, since a unit is not frozen"
        assert ids(net, "Units") == before
        assert timeless(net.drain_events()) == [
            launched(1, "Look", [("order", "Orders", order)], [("unit", "Units", before[0])]),
            Landed(1, "Look", (ArcToken("seen", "Seen", ids(net, "Seen")[0]),), 0.0),
        ], "the launch lists the front unit as read"

    def test_a_read_with_a_filter_hands_over_the_oldest_match(self):
        net = build(
            Transition(
                "Look", look,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("unit", "Units", filter=Filters.equal("hp", 3))],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            units=[Unit("Ada"), Unit("Ben", hp=3), Unit("Cy", hp=3)], orders=[Order("x")],
        )
        before, (order,) = ids(net, "Units"), ids(net, "Orders")
        assert fire(net) == 1
        assert tokens(net, "Seen") == ["x saw Ben"]
        assert ids(net, "Units") == before
        assert timeless(net.drain_events()) == [
            launched(1, "Look", [("order", "Orders", order)], [("unit", "Units", before[1])]),
            Landed(1, "Look", (ArcToken("seen", "Seen", ids(net, "Seen")[0]),), 0.0),
        ], "the launch lists Ben, the oldest match, as read"

    def test_a_survey_arc_hands_over_copies_of_every_token_oldest_first(self):
        seen = []

        def function(order: Order, units: list[Unit]) -> str:
            seen.append(units)
            return count(order, units)

        net = build(
            Transition(
                "Count", function,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("units", "Units", list_of="all")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            units=[Unit("Ada"), Unit("Ben")], orders=[Order("x")],
        )
        units, (order,) = ids(net, "Units"), ids(net, "Orders")
        assert fire(net) == 1
        assert tokens(net, "Seen") == ["Ada, Ben"]
        place = net.place_named("Units")
        assert seen[0] == place.tokens and not any(a is b for a, b in zip(seen[0], place.tokens)), "copies"
        assert seen[0] is not place.tokens, "in a list of the transition function's own"
        assert timeless(net.drain_events()) == [
            launched(1, "Count", [("order", "Orders", order)], [("units", "Units", unit) for unit in units]),
            Landed(1, "Count", (ArcToken("seen", "Seen", ids(net, "Seen")[0]),), 0.0),
        ], "the launch lists every unit as read, oldest first"


class TestWhatHoldsATransitionBack:

    def test_a_read_arc_with_a_filter_or_without_waits_for_a_token(self):
        for arc in (Arcs.read("unit", "Units"), Arcs.read("unit", "Units", filter=Filters.equal("hp", 3))):
            net = build(
                Transition("Look", look, inputs=[Arcs.take("order", "Orders"), arc], outputs=[Arcs.output("seen", "Seen")]),
                units=[Unit("Ada")], orders=[Order("x")], exposed=True,
            )
            if arc.filter is not None:
                assert fire(net) == 0, "no unit with hp 3"
                NestedNets.put(net, "Units", [Unit("Ben", hp=3)])
                assert fire(net) == 1
            else:
                NestedNets.take(net, "Units", len(tokens(net, "Units")))
                assert fire(net) == 0, "an empty place"

    def test_a_survey_arc_on_an_empty_place_fires_with_an_empty_list(self):
        seen = []

        def function(order: Order, units: list[Unit]) -> str:
            seen.append(units)
            return count(order, units)

        net = build(
            Transition(
                "Count", function,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("units", "Units", list_of="all")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            orders=[Order("x")],
        )
        (order,) = ids(net, "Orders")
        assert not NetCheck.requires_presence(net.transitions[0].inputs[1])
        assert fire(net) == 1
        assert seen == [[]] and tokens(net, "Seen") == ["nobody"]
        assert timeless(net.drain_events()) == [
            launched(1, "Count", [("order", "Orders", order)], []),
            Landed(1, "Count", (ArcToken("seen", "Seen", ids(net, "Seen")[0]),), 0.0),
        ], "the survey arc, given no token, lists nothing"


# --- a place of tokens that carry nets ----------------------------------------------------------


def squad(*names: str) -> Net:
    return NetOperations.build([Place("Members", str, list(names))])


def barracks(*nodes, calls=("Sarge",), exposed=False):
    return NetOperations.build([
        Place("Barracks", Net, [squad("Ada", "Ben"), squad("Cy")], nested=True),
        Place("Calls", str, list(calls)),
        Place("Roll", str),
        *nodes,
    ], record_events=True, exposed=exposed)


def size(squad: Net) -> int:
    return len(squad.place_named("Members").tokens)


class TestAPlaceOfNets:

    @pytest.mark.parametrize("form", ["read", "survey"])
    def test_the_nets_are_read_where_they_lie_with_their_ids(self, form):
        handed = []

        def one(caller: str, squad: Net) -> str:
            handed.append(squad)
            return f"{caller}: {size(squad)}"

        def every(caller: str, squads: list[Net]) -> str:
            handed.extend(squads)
            return f"{caller}: " + ", ".join(str(size(squad)) for squad in squads)

        function, arc = {
            "read": (one, Arcs.read("squad", "Barracks")),
            "survey": (every, Arcs.read("squads", "Barracks", list_of="all")),
        }[form]
        net = barracks(
            Transition("Call", function, inputs=[Arcs.take("caller", "Calls"), arc], outputs=[Arcs.output("roll", "Roll")]),
        )
        place = net.place_named("Barracks")
        token_ids, net_ids = ids(net, "Barracks"), [token.net_id for token in place.tokens]
        (caller,) = ids(net, "Calls")
        net.drain_events()
        assert fire(net) == 1
        assert tokens(net, "Roll") == (["Sarge: 2"] if form == "read" else ["Sarge: 2, 1"])
        assert all(seen is token for seen, token in zip(handed, place.tokens)), "not copied"
        assert ids(net, "Barracks") == token_ids
        assert [token.net_id for token in place.tokens] == net_ids
        read = [("squad", "Barracks", token_ids[0])] if form == "read" else [
            ("squads", "Barracks", token_id) for token_id in token_ids
        ]
        assert timeless(net.drain_events()) == [
            launched(1, "Call", [("caller", "Calls", caller)], read),
            Landed(1, "Call", (ArcToken("roll", "Roll", ids(net, "Roll")[0]),), 0.0),
        ], "the squads are listed as read, and nothing else is told of them"


class TestAChangeToACopy:

    @pytest.mark.parametrize("list_of", [None, "all"])
    def test_a_transition_function_that_changes_what_it_reads_leaves_the_place_as_it_was(self, list_of):
        """The transition function changes its copy, and nothing is told."""

        def wound(order: Order, unit: Unit) -> str:
            unit.hp -= 1
            return unit.name

        def wound_all(order: Order, units: list[Unit]) -> str:
            for unit in units:
                unit.hp -= 1
            units.clear()
            return "all"

        net = build(
            Transition(
                "Wound", wound if list_of is None else wound_all,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("units" if list_of == "all" else "unit", "Units",
                                                                list_of=list_of)],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            units=[Unit("Ada"), Unit("Ben")], orders=[Order("x")],
        )
        before, (order,) = ids(net, "Units"), ids(net, "Orders")
        net.drain_events()
        assert fire(net) == 1
        assert tokens(net, "Units") == [Unit("Ada"), Unit("Ben")] and ids(net, "Units") == before
        read = [("unit", "Units", before[0])] if list_of is None else [("units", "Units", unit) for unit in before]
        assert timeless(net.drain_events()) == [
            launched(1, "Wound", [("order", "Orders", order)], read),
            Landed(1, "Wound", (ArcToken("seen", "Seen", ids(net, "Seen")[0]),), 0.0),
        ], "the units are listed as read, and no event tells of a change to them"

    def test_a_frozen_token_is_read_as_itself(self):
        @dataclass(frozen=True)
        class Badge:
            name: str
            rank: int

        seen = []

        def look_at(order: Order, badge: Badge) -> str:
            seen.append(badge)
            return badge.name

        net = build(
            Transition(
                "Look", look_at,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("badge", "Badges")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            orders=[Order("x")], places=[Place("Badges", Badge, [Badge("Ada", 3)])],
        )
        assert fire(net) == 1
        assert seen[0] is net.place_named("Badges").tokens[0]


class TestAFailedFiring:

    def test_the_read_token_stays_and_only_the_taken_one_goes_back(self):
        def fail(order: Order, unit: Unit) -> str:
            raise RuntimeError("no")

        net = build(
            Transition(
                "Look", fail,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("unit", "Units")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            units=[Unit("Ada")], orders=[Order("x")],
        )
        unit_ids, order_ids = ids(net, "Units"), ids(net, "Orders")
        with pytest.raises(TransitionFailedError) as caught:
            fire(net)
        assert set(caught.value.consumed) == {"order"}
        assert ids(net, "Units") == unit_ids and ids(net, "Orders") == order_ids
        assert net.drain_events() == [
            launched(1, "Look", [("order", "Orders", order_ids[0])], [("unit", "Units", unit_ids[0])]),
            Failed(1, "Look", "transition_function", "RuntimeError: no", (ArcToken("order", "Orders", order_ids[0]),)),
        ], "the order alone is put back: the unit read never left"


# --- arcs paired by same_key -------------------------------------------------------------------------


class TestPairedArcs:

    def test_a_read_arc_paired_with_a_take(self):
        """An order is read, not taken, and the unit it names is taken."""
        net = build(
            Transition(
                "Send", look, guard=BY_ORDER,
                inputs=[Arcs.read("order", "Orders"), Arcs.take("unit", "Units")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            units=[Unit("Ada"), Unit("Ben")], orders=[Order("Ben"), Order("Ada")],
        )
        order_ids = ids(net, "Orders")
        assert fire(net) == 1
        assert tokens(net, "Seen") == ["Ben saw Ben"]
        assert [unit.name for unit in tokens(net, "Units")] == ["Ada"]
        assert ids(net, "Orders") == order_ids, "the order was read, not taken"

    def test_a_read_arc_with_a_filter_offers_only_its_own_matches(self):
        net = build(
            Transition(
                "Send", look, guard=BY_ORDER,
                inputs=[Arcs.read("order", "Orders", filter=Filters.equal("unit", "Ada")), Arcs.take("unit", "Units")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            units=[Unit("Ada"), Unit("Ben")], orders=[Order("Ben"), Order("Ada")],
        )
        assert fire(net) == 1
        assert tokens(net, "Seen") == ["Ada saw Ada"]

    def test_a_paired_read_arc_reads_the_unit_the_order_names(self):
        net = build(
            Transition(
                "Look", look, guard=BY_ORDER,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("unit", "Units")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            units=[Unit("Ada"), Unit("Ben")], orders=[Order("Zed"), Order("Ben")],
        )
        unit_ids, zed = ids(net, "Units"), ids(net, "Orders")[0]
        assert fire(net) == 1
        assert tokens(net, "Seen") == ["Ben saw Ben"]
        assert ids(net, "Units") == unit_ids, "read, not taken"
        assert ids(net, "Orders") == [zed], "the order with no unit waits"
        assert fire(net) == 0

    def test_a_survey_arc_is_refused_as_a_side_of_the_pairing(self):
        def every(order: list[Order], unit: Unit) -> None:
            pass

        with pytest.raises(ValueError, match="the guard of transition 'Send' pairs arc 'order' by key 'unit', which "
                                             "declares list_of='all'; same_key pairs one token with one token"):
            build(
                Transition(
                    "Send", every, guard=BY_ORDER,
                    inputs=[Arcs.read("order", "Orders", list_of="all"), Arcs.take("unit", "Units")],
                ),
            )


# --- ports ------------------------------------------------------------------------------------------------


def depot(port: str, place_type, tokens_, keys):
    return SubnetPlace("Depot", NetOperations.build([
        Place(port, place_type, tokens_, keys=keys, port=True),
    ]))


class TestPorts:

    @pytest.mark.parametrize("form, seen", [("read", "front Ada"), ("read_paired", "Ben saw Ben"), ("survey", "Ada, Ben")])
    def test_each_form_on_a_port(self, form, seen):
        yard = Port("Depot", "Yard")
        function, arc, guard = {
            "read": (look_at_front, Arcs.read("unit", yard), None),
            "read_paired": (look, Arcs.read("unit", yard), BY_ORDER),
            "survey": (count, Arcs.read("units", yard, list_of="all"), None),
        }[form]
        net = build(
            Transition("Look", function, guard=guard, inputs=[Arcs.take("order", "Orders"), arc],
                       outputs=[Arcs.output("seen", "Seen")]),
            orders=[Order("Ben")],
            places=[depot("Yard", Unit, [Unit("Ada"), Unit("Ben")], UNIT_KEYS)],
        )
        port = net.subnet("Depot").place_named("Yard")
        port_ids, (order,) = list(port.token_ids), ids(net, "Orders")
        assert fire(net) == 1
        assert tokens(net, "Seen") == [seen]
        assert list(port.token_ids) == port_ids
        read = {
            "read": [("unit", yard, port_ids[0])],
            "read_paired": [("unit", yard, port_ids[1])],
            "survey": [("units", yard, token_id) for token_id in port_ids],
        }[form]
        assert timeless(net.drain_events()) == [
            launched(1, "Look", [("order", "Orders", order)], read),
            Landed(1, "Look", (ArcToken("seen", "Seen", ids(net, "Seen")[0]),), 0.0),
        ], "the launch names each port token read by the port's pair"


# --- what the build refuses ------------------------------------------------------------------------------


class TestAnotherArcOnItsPlace:

    @pytest.mark.parametrize("other, seen, left", [
        ("take", "Ada and Ben", ["Ada", "Cy"]),
        ("read", "Ada and Ben", ["Ada", "Ben", "Cy"]),
        ("survey", "Ada and Ben, Cy", ["Ada", "Ben", "Cy"]),
    ])
    def test_each_has_tokens_of_its_own(self, other, seen, left):
        def function(order: Order, unit: Unit, again: Unit) -> str:
            return f"{unit.name} and {again.name}"

        def every(order: Order, unit: Unit, again: list[Unit]) -> str:
            return f"{unit.name} and {', '.join(each.name for each in again)}"

        second = {
            "take": Arcs.take("again", "Units"), "read": Arcs.read("again", "Units"),
            "survey": Arcs.read("again", "Units", list_of="all"),
        }[other]
        net = build(
            Transition(
                "Look", every if other == "survey" else function,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("unit", "Units"), second],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            units=[Unit("Ada"), Unit("Ben"), Unit("Cy")], orders=[Order("Ada")],
        )
        assert fire(net) == 1
        assert tokens(net, "Seen") == [seen]
        assert [unit.name for unit in tokens(net, "Units")] == left


class TestTheBuildRefuses:

    def test_two_survey_arcs_on_a_port_named_by_its_pair(self):
        yard = Port("Depot", "Yard")
        def function(units: list[Unit], again: list[Unit]) -> None:
            pass

        with pytest.raises(ValueError, match="has survey arc 'units' and survey arc 'again' on port 'Yard' of 'Depot'"):
            build(
                Transition("Count", function, inputs=[
                    Arcs.read("units", yard, list_of="all"), Arcs.read("again", yard, list_of="all"),
                ]),
                places=[depot("Yard", Unit, [], UNIT_KEYS)],
            )

    def test_a_place_it_reads_may_be_a_place_it_produces_into(self):
        build(
            Transition(
                "Echo", lambda order, unit: unit,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("unit", "Units")],
                outputs=[Arcs.output("units", "Units")],
            ),
        )

    def test_a_survey_argument_not_annotated_as_a_list(self):
        def function(order: Order, units: Unit) -> None:
            pass

        with pytest.raises(TypeError, match="input arc 'units' .* argument 'units' must be annotated list\\[Unit\\]"):
            build(
                Transition(
                    "Count", function,
                    inputs=[Arcs.take("order", "Orders"), Arcs.read("units", "Units", list_of="all")],
                ),
            )

    def test_a_read_arc_argument_annotated_as_a_list(self):
        def function(order: Order, unit: list[Unit]) -> None:
            pass

        with pytest.raises(TypeError, match="input arc 'unit' .* is annotated list\\[.*Unit\\], a list of the place's "
                                            "tokens, but the arc declares no list_of, so it hands the transition "
                                            "function one token"):
            build(
                Transition("Look", function, inputs=[Arcs.take("order", "Orders"), Arcs.read("unit", "Units")]),
            )

    def test_a_place_of_lists_reads_one_list(self):
        def function(order: Order, row: list[int]) -> str:
            return str(sum(row))

        net = build(
            Transition(
                "Sum", function,
                inputs=[Arcs.take("order", "Orders"), Arcs.read("row", "Rows")],
                outputs=[Arcs.output("seen", "Seen")],
            ),
            orders=[Order("x")], places=[Place("Rows", list[int], [[1, 2], [5]])],
        )
        assert fire(net) == 1 and tokens(net, "Seen") == ["3"]

    def test_a_filter_that_is_not_one(self):
        with pytest.raises(TypeError, match="the filter of input arc 'unit' on 'Units' is a Filter"):
            Arcs.read("unit", "Units", filter="hp = 3")


# --- the concurrent runtime -----------------------------------------------------------------------------


class TestTheConcurrentRuntime:

    def test_it_fires_them_and_holds_the_read_tokens(self):
        def call(caller: str, squads: list[Net]) -> str:
            return f"{caller}: {len(squads)}"

        net = barracks(
            Transition(
                "Call", call,
                inputs=[Arcs.take("caller", "Calls"), Arcs.read("squads", "Barracks", list_of="all")],
                outputs=[Arcs.output("roll", "Roll")],
            ),
            calls=("Sarge", "Corporal"), exposed=True,
        )
        summary = run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        assert summary.quiesced and sorted(tokens(net, "Roll")) == ["Corporal: 2", "Sarge: 2"]
        # A launch notes the read tokens, which the concurrent runtime holds while the transition
        # function runs.
        firing_ids = FiringTokenIds()
        NestedNets.put(net, "Calls", ["Clerk"])
        NetOperations._stage_1_extract_argument_tokens_from_places(
            transition=net.transitions[0],
            transition_names_to_incoming_arcs=MapTransitionNames.to_incoming_arcs(net),
            place_names_to_nodes=MapPlaceNames.to_places(net),
            transition_names_to_read_arcs=MapTransitionNames.to_read_arcs(net),
            firing_ids=firing_ids,
        )
        assert firing_ids.read == [("Barracks", token_id) for token_id in ids(net, "Barracks")]
        # Held until the firing lands, and deep stepping passes over the squads meanwhile.
        HeldTokens._hold(net, "Call", firing_ids)
        places = MapPlaceNames.to_places(net)
        assert HeldTokens.by_place(net, places) == {id(places["Barracks"]): set(ids(net, "Barracks"))}
        assert NestedNets.members(net) == []
        HeldTokens._let_go(net, firing_ids)
        assert len(NestedNets.members(net)) == 2


# --- over the wire ----------------------------------------------------------------------------------------


@petri_net(name="lookout", description="Orders look at units")
def lookout_factory() -> Net:
    """``Look`` takes an order and reads the unit it names, if it is standing;
    ``Front`` and ``Count`` take a call, of which there is none, and read the front
    unit and every unit."""
    return build(
        Transition(
            "Look", look, guard=BY_ORDER,
            inputs=[Arcs.take("order", "Orders"), Arcs.read("unit", "Units", filter=STANDING)],
            outputs=[Arcs.output("seen", "Seen")],
        ),
        Transition(
            "Front", look_at_front,
            inputs=[Arcs.take("order", "Calls"), Arcs.read("unit", "Units")],
            outputs=[Arcs.output("seen", "Seen")],
        ),
        Transition(
            "Count", count,
            inputs=[Arcs.take("order", "Calls"), Arcs.read("units", "Units", list_of="all")],
            outputs=[Arcs.output("seen", "Seen")],
        ),
        units=[Unit("Ada"), Unit("Ben")], orders=[Order("Ben")], places=[Place("Calls", Order)],
    )


class Wire:
    def __init__(self, factory):
        self.owner = Owner(Registry.from_factories([factory]))
        self.next_id = 0

    async def send(self, method, params=None):
        self.next_id += 1
        out = await self.owner.handle({"id": str(self.next_id), "method": method, "params": params or {}})
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        return lines


class TestOverTheWire:

    @pytest.mark.asyncio
    async def test_the_topology_shows_the_three_reads(self):
        wire_ = Wire(lookout_factory)
        await wire_.send("load", {"net": "lookout"})
        state = (await wire_.send("get_state"))[-1]["result"]
        reads = [arc for arc in state["topology"]["arcs"] if arc["place"] == "Units"]
        assert reads == [
            {"name": "unit", "place": "Units", "transition": "Look", "direction": "in", "does": "read",
             "filter": {"function": "at_least", "key": "hp", "value": 1}},
            {"name": "unit", "place": "Units", "transition": "Front", "direction": "in", "does": "read"},
            {"name": "units", "place": "Units", "transition": "Count", "direction": "in", "does": "read",
             "list_of": "all", "at_least": 0},
        ]
        (look_node,) = [transition for transition in state["topology"]["transitions"] if transition["name"] == "Look"]
        assert look_node["guard"] == {
            "function": "same_key", "arcs": [{"arc": "order", "key": "unit"}, {"arc": "unit", "key": "name"}],
        }, "the pairing is the transition's guard"

    @pytest.mark.asyncio
    async def test_a_firing_lists_what_it_took_and_what_it_read_and_tells_no_mutation(self):
        wire_ = Wire(lookout_factory)
        await wire_.send("load", {"net": "lookout"})
        state = (await wire_.send("get_state"))[-1]["result"]
        units = [token["id"] for token in state["marking"]["places"]["Units"]["tokens"]]
        (order,) = [token["id"] for token in state["marking"]["places"]["Orders"]["tokens"]]
        lines = await wire_.send("fire", {"wait": True})
        methods = [line.get("method") for line in lines]
        assert "mutated" not in methods
        launch = next(line for line in lines if line.get("method") == "launched")
        assert launch["params"]["firing"] == 1 and launch["params"]["transition"] == "Look"
        assert launch["params"]["tokens"] == [
            {"arc": "order", "place": "Orders", "id": order, "does": "take"},
            {"arc": "unit", "place": "Units", "id": units[1], "does": "read"},
        ], "Ben, the unit the order names, is read"
        landing = next(line for line in lines if line.get("method") == "landed")
        assert [token["place"] for token in landing["params"]["produced"]] == ["Seen"]
        [firing] = lines[-1]["result"]["firings"]
        assert firing["transition"] == "Look" and firing["status"] == "landed"
        assert firing["produced"] == landing["params"]["produced"]
        after = (await wire_.send("get_state"))[-1]["result"]["marking"]["places"]
        assert [token["id"] for token in after["Units"]["tokens"]] == units


class TestTolerantReading:

    def test_a_topology_with_an_unknown_does_and_a_designers_filter_is_read_whole(self):
        """The wire types read a topology whose arc does what this version does not
        know and whose filter is a designer's this reader does not have: both are
        kept as they came, and the rest of the topology is read (PROTOCOL.md §5.1,
        §13.2)."""
        theirs = {"function": "all_of", "filters": [{"function": "nearest_flag"}, {"function": "equal", "key": "rank",
                                                                                     "value": 1}]}
        raw = {
            "places": [{"name": "Units", "type_name": "Unit", "serializable": True,
                        "keys": [{"name": "rank", "kind": "whole", "optional": True}]}],
            "transitions": [{"name": "Rally", "runs": "thread", "waits_for_launch": False, "real_time_limit": 300.0,
                             "auto_concurrency": 1, "per_thread": 1, "priority": 0.0, "tries": 1,
                             "switched_off_when_failed": False}],
            "arcs": [
                {"name": "unit", "place": "Units", "transition": "Rally", "direction": "in", "does": "teleport",
                 "count": 1, "filter": theirs},
                {"name": "units", "place": "Units", "transition": "Rally", "direction": "in", "does": "read",
                 "list_of": "all", "at_least": 0, "filter": {"function": "best_two", "over": "all"}},
                {"name": "unit", "place": "Units", "transition": "Rally", "direction": "out", "count": 1},
            ],
            "tie_break": "first_declared",
        }
        topology = wire.Topology.model_validate(raw)
        first = topology.arcs[0]
        assert first.does == "teleport" and first.filter == theirs
        assert [(arc.does, arc.list_of, arc.count, arc.at_least) for arc in topology.arcs] == [
            ("teleport", None, 1, None), ("read", "all", None, 0), (None, None, 1, None),
        ]
        assert topology.wire() == raw

    @pytest.mark.parametrize("filter, why", [
        ({"clauses": [{"key": "rank", "values": [1]}]}, 'no "function"'),
        ({"function": "equal", "key": "rank"}, "a value or a parameter, exactly one"),
        ({"function": "equal", "key": "rank", "value": 1, "parameter": "best"}, "exactly one"),
        ({"function": "present"}, "needs its key"),
        ({"function": "all_of", "filters": [{"function": "absent", "key": "rank", "values": [1]}]}, "has no values"),
        ({"function": "best_two", "over": "some"}, 'a filter over all says "all"'),
        ({"function": "best_two", "key": "rank"}, "is its function alone"),
    ])
    def test_a_filter_with_no_function_or_members_that_do_not_fit_it_refuses_the_arc(self, filter, why):
        arc = {"name": "unit", "place": "Units", "transition": "Rally", "direction": "in", "does": "take",
               "filter": filter}
        with pytest.raises(ValidationError, match=why):
            wire.Arc.model_validate(arc)

    def test_an_arc_s_kind_is_no_field_of_it(self):
        """An arc says what it does by ``does``, ``list_of`` and ``at_least``: a
        ``kind`` is a field this version does not know, kept as it came and read as
        nothing."""
        arc = wire.Arc.model_validate(
            {"name": "unit", "place": "Units", "transition": "Rally", "direction": "in", "kind": "take"},
        )
        assert (arc.does, arc.list_of, arc.count, arc.model_extra) == (None, None, None, {"kind": "take"})

    @pytest.mark.parametrize("field, value", [
        ("list_of", 0), ("list_of", -1), ("list_of", 1.5), ("list_of", "some"), ("list_of", True),
        ("at_least", -1), ("at_least", 0.5), ("at_least", "one"),
    ])
    def test_a_list_or_a_least_that_is_no_number_of_tokens_refuses_the_arc(self, field, value):
        """How many tokens an arc hands as a list is a whole number, 1 or more, or
        ``"all"``, and its least a whole number, never below zero: anything else
        refuses the arc, as the Rust runner's types do."""
        arc = {"name": "units", "place": "Units", "transition": "Rally", "direction": "in", "does": "read",
               "list_of": "all", "at_least": 0}
        wire.Arc.model_validate(arc)
        with pytest.raises(ValidationError):
            wire.Arc.model_validate({**arc, field: value})


# --- the drawing ------------------------------------------------------------------------------------------


class TestTheDrawing:

    def test_each_form_is_drawn_by_its_line_and_its_tail_and_recoloured_on_a_firing(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks, RustworkxToGraphviz

        net = lookout_factory()
        pydigraph = RustworkxGraph.from_net(net)

        def attributes():
            _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
            return {
                (pydigraph[source].name, pydigraph[target].name): arc_attrs(data)
                for source, target, data in pydigraph.weighted_edge_list()
            }

        drawn = attributes()
        assert drawn[("Units", "Front")] == {
            "style": "dotted", "color": "dimgray", "arrowhead": "normal", "penwidth": "1",
        }
        assert drawn[("Units", "Look")] == {
            "color": ArcMarks.dash_dot("dimgray"), "arrowhead": "normal", "penwidth": "1",
            "tooltip": "hp >= 1",
        }, "a dash and a dot by turns for a read with a filter, which its tooltip names"
        assert drawn[("Units", "Count")] == {
            "style": "dotted", "color": "dimgray", "arrowhead": "normal", "penwidth": "1",
            "dir": "both", "arrowtail": "obox",
        }, "a survey arc with no least: a hollow square at its place"
        assert fire(net) == 1
        after = attributes()
        assert after[("Units", "Look")]["color"] == ArcMarks.dash_dot("magenta")
        assert after[("Units", "Front")]["color"] == "dimgray"
        _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        assert "style=dotted" in RustworkxToGraphviz.dot_source(pydigraph, None, arc_attrs)
