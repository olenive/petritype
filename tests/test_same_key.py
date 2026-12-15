"""``Guards.same_key``, a transition's guard that pairs two input arcs by a key
of each: a firing takes or reads the token of one arc whose key equals
a key of the token of the other. The arc declared later is looked up by the
earlier arc's token, so the oldest token of the earlier arc that has a match
fires, with the oldest match for it; every other token keeps its place and its
id. It holds in every execution mode and over the wire. How a guard is made, its
JSON form and the drawing of a guard are ``tests/test_guards.py``."""

from unittest.mock import ANY
import asyncio
from dataclasses import dataclass, replace

import pytest

from petritype import Counts, Guards, PassOn, Results, petri_net
from petritype.core.events import ArcToken, Failed, Landed, Launched, LaunchedToken, Port
from petritype.core.filters import Filters, Parameter
from petritype.core.keys import Key
from petritype.core.net_components import (
    Arcs,
    NestedNets,
    Net,
    NetCheck,
    NetOperations,
    NetParams,
    Place,
    SubnetPlace,
    Transition,
    TransitionFailedError,
)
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
    team: str = "red"


@dataclass
class Order:
    unit: str
    medic: str = ""
    urgent: bool = False
    note: str = ""


UNIT_KEYS = ("name", "team", "hp")
ORDER_KEYS = ("unit", "medic", "urgent")
# The unit an order names: the order's key "unit" equals the unit's key "name".
BY_ORDER = Guards.same_key(("order", "unit"), ("unit", "name"))


def build(*nodes, units=(), orders=(), params=None, places=(), exposed=False):
    """Units and orders, the nodes given, and a ``Done`` place for units and one for orders."""
    return NetOperations.build([
        Place("Units", Unit, list(units), keys=UNIT_KEYS),
        Place("Orders", Order, list(orders), keys=ORDER_KEYS),
        Place("Done", Unit),
        Place("Filed", Order),
        *places,
        *nodes,
    ], params=params, record_events=True, exposed=exposed)


def send(order: Order, unit: Unit) -> Unit:
    return unit


def send_net(units, orders, **rest):
    """``Send`` takes an order and the unit it names, and puts the unit in ``Done``."""
    return build(
        Transition(
            "Send", send, guard=BY_ORDER,
            inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Units")],
            outputs=[Arcs.output("done", "Done")],
        ),
        units=units, orders=orders, **rest,
    )


def fire(net) -> int:
    fired = run(fire_and_land(net, times=1))
    return fired


def names(net, place):
    return [token.name for token in net.place_named(place).tokens]


def ids(net, place):
    return list(net.place_named(place).token_ids)


def timeless(events):
    """The events with every landing's ``duration_ms``, the one value that varies
    from run to run, set to zero, so a whole log compares by equality."""
    return [replace(event, duration_ms=0.0) if isinstance(event, Landed) else event for event in events]


def taken(*tokens):
    """What a launch lists for tokens its taking arcs took, given as ``(arc, place, id)``."""
    return tuple(LaunchedToken(arc, place, token_id, "take") for arc, place, token_id in tokens)


def enabled(net, name) -> bool:
    places, incoming, reads = NetOperations.maps(net)
    return NetCheck.transition_is_enabled(net.transition_named(name), net, incoming, places, reads)


# --- the take form, and tokens put back --------------------------------------------------------------


class TestTheTakeForm:

    def test_the_unit_an_order_names_and_an_order_with_no_match_waits(self):
        net = send_net([Unit("Ada"), Unit("Ben"), Unit("Cy")], [Order("Zed"), Order("Ben"), Order("Ada")])
        (ada, ben, cy), (zed_order, ben_order, ada_order) = ids(net, "Units"), ids(net, "Orders")
        net.drain_events()
        assert fire(net) == 1
        assert timeless(net.drain_events()) == [
            Launched(1, "Send", ANY, taken(("order", "Orders", ben_order), ("unit", "Units", ben))),
            Landed(1, "Send", (ArcToken("done", "Done", ids(net, "Done")[0]),), 0.0),
        ], "the launch lists the tokens in the order the arcs are declared"
        assert names(net, "Done") == ["Ben"]
        assert ids(net, "Orders") == [zed_order, ada_order], "Zed's order waits where it was, with its id"
        assert ids(net, "Units") == [ada, cy], "the others never moved"
        assert fire(net) == 1 and names(net, "Done") == ["Ben", "Ada"]
        assert fire(net) == 0, "Zed has no unit here"
        assert ids(net, "Orders") == [zed_order] and ids(net, "Units") == [cy]

    def test_the_oldest_match_for_the_oldest_order_that_has_one(self):
        net = send_net([Unit("Ben", hp=1), Unit("Ada", hp=2), Unit("Ada", hp=3)], [Order("Ada"), Order("Ben")])
        fire(net)
        assert [unit.hp for unit in net.place_named("Done").tokens] == [2], "Ada's order first, the oldest Ada"
        assert [order.unit for order in net.place_named("Orders").tokens] == ["Ben"]

    def test_a_later_unit_brings_a_waiting_order_back(self):
        net = send_net([], [Order("Ada")], exposed=True)
        assert not enabled(net, "Send")
        NestedNets.put(net, "Units", [Unit("Ada")])
        assert fire(net) == 1 and names(net, "Done") == ["Ada"]

    def test_a_unit_and_an_order_that_do_not_match_are_not_enabled(self):
        assert not enabled(send_net([Unit("Ben")], [Order("Ada")]), "Send")


class TestTokensPutBack:

    def test_the_unit_an_order_names_goes_back_as_a_new_token(self):
        def wound(order: Order, unit: Unit) -> Results:
            return Results(filed=order, unit=replace(unit, hp=unit.hp - 1))

        net = build(
            Transition(
                "Wound", wound, guard=BY_ORDER,
                inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Units")],
                outputs=[Arcs.output("filed", "Filed"), Arcs.output("unit", "Units")],
            ),
            units=[Unit("Ada"), Unit("Ben"), Unit("Cy")], orders=[Order("Zed"), Order("Ben")],
        )
        (ada, ben, cy), (zed_order, ben_order) = ids(net, "Units"), ids(net, "Orders")
        net.drain_events()
        assert fire(net) == 1
        assert [(unit.name, unit.hp) for unit in net.place_named("Units").tokens] == [
            ("Ada", 10), ("Cy", 10), ("Ben", 9),
        ]
        *others, wounded = ids(net, "Units")
        assert others == [ada, cy], "the others keep their places and their ids"
        assert wounded not in (ada, ben, cy), "the wounded unit is a new token, the newest"
        assert ids(net, "Orders") == [zed_order]
        assert timeless(net.drain_events()) == [
            Launched(1, "Wound", ANY, taken(("order", "Orders", ben_order), ("unit", "Units", ben))),
            Landed(1, "Wound", (
                ArcToken("filed", "Filed", ids(net, "Filed")[0]), ArcToken("unit", "Units", wounded),
            ), 0.0),
        ]

    def test_either_side_may_go_back_new_or_passed_on(self):
        """The order goes back as a new token, the newest; the unit is passed on and
        keeps its id and its place among the others."""
        def note(order: Order, unit: Unit) -> Results:
            return Results(order=replace(order, note=f"seen {unit.name}"), unit=PassOn(unit))

        net = build(
            Transition(
                "Note", note, guard=BY_ORDER,
                inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Units")],
                outputs=[Arcs.output("order", "Orders"), Arcs.output("unit", "Units", passes_on="unit")],
            ),
            units=[Unit("Ada"), Unit("Ben"), Unit("Cy")], orders=[Order("Ben"), Order("Zed")],
        )
        units, (ben_order, zed_order) = ids(net, "Units"), ids(net, "Orders")
        net.drain_events()
        assert fire(net) == 1
        assert [(order.unit, order.note) for order in net.place_named("Orders").tokens] == [
            ("Zed", ""), ("Ben", "seen Ben"),
        ]
        assert ids(net, "Orders")[0] == zed_order and ids(net, "Orders")[1] not in (ben_order, zed_order)
        assert names(net, "Units") == ["Ada", "Ben", "Cy"] and ids(net, "Units") == units
        assert timeless(net.drain_events()) == [
            Launched(1, "Note", ANY, taken(("order", "Orders", ben_order), ("unit", "Units", units[1]))),
            Landed(1, "Note", (
                ArcToken("order", "Orders", ids(net, "Orders")[1]), ArcToken("unit", "Units", units[1]),
            ), 0.0),
        ]


# --- several pairings, and filters beside them -------------------------------------------------------


class TestTwoArcsPairedWithOne:

    def test_the_order_needs_a_match_in_both(self):
        def treat(order: Order, unit: Unit, medic: Unit) -> Results:
            return Results(done=unit, medic=replace(medic, hp=medic.hp - 1))

        net = build(
            Transition(
                "Treat", treat,
                guard=Guards.all_of(BY_ORDER, Guards.same_key(("order", "medic"), ("medic", "name"))),
                inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Units"), Arcs.take("medic", "Medics")],
                outputs=[Arcs.output("done", "Done"), Arcs.output("medic", "Medics")],
            ),
            units=[Unit("Ada"), Unit("Ben")], orders=[Order("Ada", medic="Zed"), Order("Ben", medic="Mo")],
            places=[Place("Medics", Unit, [Unit("Mo"), Unit("Kay")], keys=("name",))],
        )
        assert fire(net) == 1
        assert names(net, "Done") == ["Ben"], "Ada's order names a medic who is not there"
        assert [(m.name, m.hp) for m in net.place_named("Medics").tokens] == [("Kay", 10), ("Mo", 9)]
        assert fire(net) == 0


class TestFiltersBesideIt:

    def test_only_the_orders_its_own_filter_accepts_are_paired(self):
        net = build(
            Transition(
                "Send", send, guard=BY_ORDER,
                inputs=[Arcs.take("order", "Orders", filter=Filters.equal("urgent", True)), Arcs.take("unit", "Units")],
                outputs=[Arcs.output("done", "Done")],
            ),
            units=[Unit("Ada"), Unit("Ben")],
            orders=[Order("Ada"), Order("Zed", urgent=True), Order("Ben", urgent=True)],
        )
        assert fire(net) == 1
        assert names(net, "Done") == ["Ben"], "Ada's order is not urgent; Zed's has no unit"
        assert [order.unit for order in net.place_named("Orders").tokens] == ["Ada", "Zed"]
        assert fire(net) == 0, "Ada's order and unit are both there, but the order is not urgent"

    def test_the_looked_up_arc_keeps_a_filter_of_a_parameter_and_a_fixed_value(self):
        net = build(
            Transition(
                "Send", send, guard=BY_ORDER,
                inputs=[
                    Arcs.take("order", "Orders"),
                    Arcs.take("unit", "Units", filter=Filters.all_of(
                        Filters.equal("team", Parameter("side")), Filters.equal("hp", 10),
                    )),
                ],
                outputs=[Arcs.output("done", "Done")],
            ),
            units=[Unit("Ada", team="blue"), Unit("Ada", hp=5), Unit("Ben"), Unit("Ada")],
            orders=[Order("Ada"), Order("Ada")], params={"side": "red"},
        )
        fire(net)
        assert [(unit.team, unit.hp) for unit in net.place_named("Done").tokens] == [("red", 10)]
        assert [unit.name for unit in net.place_named("Units").tokens] == ["Ada", "Ada", "Ben"]
        NetParams.set(net, "side", "blue")
        fire(net)
        assert [unit.team for unit in net.place_named("Done").tokens] == ["red", "blue"]

    def test_two_keys_pair_one_couple(self):
        net = build(
            Transition(
                "Send", send,
                guard=Guards.all_of(BY_ORDER, Guards.same_key(("order", "medic"), ("unit", "team"))),
                inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Units")],
                outputs=[Arcs.output("done", "Done")],
            ),
            units=[Unit("Ada", team="red"), Unit("Ada", team="blue")], orders=[Order("Ada", medic="blue")],
        )
        fire(net)
        assert [unit.team for unit in net.place_named("Done").tokens] == ["blue"]

    def test_one_is_not_true(self):
        """A whole number and true or false are keys of two kinds, never equal, so a
        pairing of the two is refused when the net is built; a whole number pairs
        with a whole number."""
        def net(flag) -> Net:
            return NetOperations.build([
                Place("Flags", Unit, [Unit("Ada")], keys={"on": flag}),
                Place("Orders", Order, [Order("one")], keys={"on": Key(lambda order: 1, kind=int)}),
                Place("Done", Unit),
                Transition(
                    "Send", send, guard=Guards.same_key(("order", "on"), ("unit", "on")),
                    inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Flags")],
                    outputs=[Arcs.output("done", "Done")],
                ),
            ])
        with pytest.raises(ValueError, match="the guard of transition 'Send' pairs key 'on' of arc 'order', a whole "
                                             "number, with key 'on' of arc 'unit', true or false; keys of two kinds "
                                             "are never equal"):
            net(Key(lambda unit: True, kind=bool))
        assert fire(net(Key(lambda unit: 1, kind=int))) == 1, "1 pairs with 1"


# --- ports, a failed firing ------------------------------------------------------------------------


def depot(port: str, place_type, tokens, keys):
    return SubnetPlace("Depot", NetOperations.build([
        Place(port, place_type, tokens, keys=keys, port=True),
    ]))


class TestPorts:

    def test_the_looked_up_arc_on_a_port(self):
        net = build(
            Transition(
                "Send", send, guard=BY_ORDER,
                inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", Port("Depot", "Yard"))],
                outputs=[Arcs.output("done", "Done")],
            ),
            orders=[Order("Zed"), Order("Ben")],
            places=[depot("Yard", Unit, [Unit("Ada"), Unit("Ben")], UNIT_KEYS)],
        )
        assert fire(net) == 1 and names(net, "Done") == ["Ben"]
        assert [unit.name for unit in net.subnet("Depot").place_named("Yard").tokens] == ["Ada"]

    def test_the_earlier_arc_on_a_port(self):
        net = build(
            Transition(
                "Send", send, guard=BY_ORDER,
                inputs=[Arcs.take("order", Port("Depot", "Inbox")), Arcs.take("unit", "Units")],
                outputs=[Arcs.output("done", "Done")],
            ),
            units=[Unit("Ada"), Unit("Ben")],
            places=[depot("Inbox", Order, [Order("Zed"), Order("Ada")], ORDER_KEYS)],
        )
        zed = net.subnet("Depot").place_named("Inbox").token_ids[0]
        assert fire(net) == 1 and names(net, "Done") == ["Ada"]
        assert net.subnet("Depot").place_named("Inbox").token_ids == (zed,)


class TestAFailedFiring:

    def test_both_tokens_go_back_where_they_were_with_their_ids(self):
        def refuse(order: Order, unit: Unit) -> Unit:
            raise RuntimeError(f"{unit.name} refuses")

        net = build(
            Transition(
                "Send", refuse, guard=BY_ORDER,
                inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Units")],
                outputs=[Arcs.output("done", "Done")],
            ),
            units=[Unit("Ada"), Unit("Ben"), Unit("Cy")], orders=[Order("Zed"), Order("Ben")],
        )
        (ada, ben, cy), (zed_order, ben_order) = ids(net, "Units"), ids(net, "Orders")
        net.drain_events()
        with pytest.raises(TransitionFailedError) as raised:
            fire(net)
        assert set(raised.value.consumed) == {"order", "unit"}
        assert ids(net, "Units") == [ada, ben, cy] and names(net, "Units") == ["Ada", "Ben", "Cy"]
        assert ids(net, "Orders") == [zed_order, ben_order]
        assert net.drain_events() == [
            Launched(1, "Send", ANY, taken(("order", "Orders", ben_order), ("unit", "Units", ben))),
            Failed(1, "Send", "body", "RuntimeError: Ben refuses", (
                ArcToken("order", "Orders", ben_order), ArcToken("unit", "Units", ben),
            )),
        ]


# --- the runner ------------------------------------------------------------------------------------------


class TestTheRunner:

    @pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
    def test_it_fires_the_same_pairs(self, mode):
        net = build(
            Transition(
                "Send", send, guard=BY_ORDER,
                inputs=[
                    Arcs.take("order", "Orders"),
                    Arcs.take("unit", "Units", filter=Filters.equal("team", Parameter("side"))),
                ],
                outputs=[Arcs.output("done", "Done")],
            ),
            units=[Unit("Ada", team="blue"), Unit("Ben"), Unit("Ada")],
            orders=[Order("Zed"), Order("Ada"), Order("Ben")], params={"side": "red"},
        )
        summary = run(Runner.run(RunContext(net=net, mode=mode)))
        assert summary.quiesced and summary.transition_counts == {"Send": Counts(reserved=2, launched=2, landed=2)}
        assert sorted((unit.name, unit.team) for unit in net.place_named("Done").tokens) == [
            ("Ada", "red"), ("Ben", "red"),
        ]
        assert [order.unit for order in net.place_named("Orders").tokens] == ["Zed"]


# --- over the wire ----------------------------------------------------------------------------------------


@petri_net(name="send", description="Orders send the unit they name")
def send_factory() -> Net:
    return send_net([Unit("Ada"), Unit("Ben"), Unit("Cy")], [Order("Zed"), Order("Ben")])


@petri_net(name="depot", description="Orders in a port send the unit they name from another port")
def depot_factory() -> Net:
    return NetOperations.build([
        SubnetPlace("Depot", NetOperations.build([
            Place("Inbox", Order, [Order("Ada")], keys=ORDER_KEYS, port=True),
            Place("Yard", Unit, [Unit("Ada")], keys=UNIT_KEYS, port=True),
        ])),
        Place("Done", Unit),
        Transition(
            "Send", send, guard=BY_ORDER,
            inputs=[Arcs.take("order", Port("Depot", "Inbox")), Arcs.take("unit", Port("Depot", "Yard"))],
            outputs=[Arcs.output("done", "Done")],
        ),
    ])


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


def inputs_of(state, transition):
    return [arc for arc in state["topology"]["arcs"] if arc["transition"] == transition and arc["direction"] == "in"]


def guard_of(state, transition):
    return next(each for each in state["topology"]["transitions"] if each["name"] == transition).get("guard")


PAIRED = {"function": "same_key", "arcs": [{"arc": "order", "key": "unit"}, {"arc": "unit", "key": "name"}]}


class TestOverTheWire:

    @pytest.mark.asyncio
    async def test_the_topology_shows_the_guard_on_the_transition_and_the_arcs_as_declared(self):
        wire = Wire(send_factory)
        await wire.send("load", {"net": "send"})
        state = (await wire.send("get_state"))[-1]["result"]
        assert guard_of(state, "Send") == PAIRED
        assert inputs_of(state, "Send") == [
            {"name": "order", "place": "Orders", "transition": "Send", "direction": "in", "does": "take"},
            {"name": "unit", "place": "Units", "transition": "Send", "direction": "in", "does": "take"},
        ]
        assert state["transitions"]["Send"]["enabled"] is True

    @pytest.mark.asyncio
    async def test_an_arc_on_a_port_is_named_by_its_pair(self):
        wire = Wire(depot_factory)
        await wire.send("load", {"net": "depot"})
        state = (await wire.send("get_state"))[-1]["result"]
        assert guard_of(state, "Send") == PAIRED
        assert inputs_of(state, "Send")[1] == {
            "name": "unit", "place": "Depot", "port": "Yard", "transition": "Send", "direction": "in", "does": "take",
        }
        lines = await wire.send("fire", {"wait": True})
        [firing] = lines[-1]["result"]["firings"]
        assert firing["transition"] == "Send" and firing["status"] == "landed"

    @pytest.mark.asyncio
    async def test_launched_names_the_pair_and_the_others_keep_their_ids(self):
        wire = Wire(send_factory)
        await wire.send("load", {"net": "send"})
        state = (await wire.send("get_state"))[-1]["result"]
        ada, ben, cy = (token["id"] for token in state["marking"]["places"]["Units"]["tokens"])
        zed_order, ben_order = (token["id"] for token in state["marking"]["places"]["Orders"]["tokens"])
        lines = await wire.send("fire", {"wait": True})
        assert lines[0]["method"] == "launched"
        assert lines[0]["params"]["firing"] == 1 and lines[0]["params"]["transition"] == "Send"
        assert lines[0]["params"]["tokens"] == [
            {"arc": "order", "place": "Orders", "id": ben_order, "does": "take"},
            {"arc": "unit", "place": "Units", "id": ben, "does": "take"},
        ]
        after = (await wire.send("get_state"))[-1]["result"]["marking"]["places"]
        assert [token["id"] for token in after["Units"]["tokens"]] == [ada, cy]
        assert [token["id"] for token in after["Orders"]["tokens"]] == [zed_order]


# --- the drawing ------------------------------------------------------------------------------------------


class TestTheDrawing:

    def test_the_pairing_is_drawn_on_the_transition_and_each_arc_keeps_its_own_filter(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        def wound(order: Order, unit: Unit) -> Unit:
            return unit

        net = build(
            Transition(
                "Send", send, guard=BY_ORDER,
                inputs=[
                    Arcs.take("order", "Orders"), Arcs.take("unit", "Units", filter=Filters.equal("team", 'say "red"')),
                ],
                outputs=[Arcs.output("done", "Done")],
            ),
            Transition(
                "Wound", wound, guard=BY_ORDER,
                inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Units")],
                outputs=[Arcs.output("unit", "Units")],
            ),
        )
        pydigraph = RustworkxGraph.from_net(net)
        node_attrs, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        drawn = {
            (pydigraph[source].name, pydigraph[target].name): arc_attrs(data)
            for source, target, data in pydigraph.weighted_edge_list()
        }
        assert node_attrs(net.transition_named("Send"))["label"] == "Send\n[order.unit = unit.name]\n(send)"
        assert node_attrs(net.transition_named("Wound"))["label"].splitlines()[:2] == [
            "Wound", "[order.unit = unit.name]",
        ]
        said = 'team = \\"say \\\\\\"red\\\\\\"\\"'
        assert drawn[("Units", "Send")]["tooltip"] == said, "its own filter, not the pairing"
        assert "label" not in drawn[("Units", "Send")], "no words on an arc that takes"
        assert "label" not in drawn[("Units", "Wound")] and "tooltip" not in drawn[("Units", "Wound")]
        for plain in (("Orders", "Send"), ("Send", "Done"), ("Orders", "Wound"), ("Wound", "Units")):
            assert "label" not in drawn[plain] and "tooltip" not in drawn[plain]
        source = RustworkxToGraphviz.dot_source(pydigraph, node_attrs, arc_attrs)
        assert f'tooltip="{said}"' in source and "[order.unit = unit.name]" in source


# --- what the build refuses ---------------------------------------------------------------------------


def refused(*nodes, match, **rest):
    with pytest.raises(ValueError, match=match):
        build(*nodes, **rest)


def sending(*inputs, guard=BY_ORDER, body=lambda **arcs: None):
    return Transition("Send", body, guard=guard, inputs=list(inputs))


class TestTheBuildRefuses:

    def test_an_arc_the_transition_does_not_have(self):
        refused(
            sending(Arcs.take("unit", "Units")),
            match="the guard of transition 'Send' pairs arc 'order' by key 'unit', but the transition has no input "
                  "arc 'order'",
        )

    @pytest.mark.parametrize("arc, said", [
        (Arcs.take("order", "Orders", list_of="all"), "which declares list_of='all'; same_key pairs one token with "
                                                    "one token, each handed as itself, so neither arc declares "
                                                    "list_of. Leave list_of out"),
        (Arcs.take("order", "Orders", list_of="all", at_least=1), "which declares list_of='all'"),
        (Arcs.read("order", "Orders", list_of=2), "which declares list_of=2"),
        (Arcs.read("order", "Orders", list_of="all"), "which declares list_of='all'; same_key pairs one token"),
        (Arcs.take("order", "Orders", list_of=1), "which declares list_of=1; same_key pairs one token with one "
                                                 "token, each handed as itself, so neither arc declares list_of. "
                                                 "Leave list_of out"),
        (Arcs.read("order", "Orders", list_of=1), "which declares list_of=1"),
    ], ids=["a reset arc", "a reset arc with a least", "a weight", "a survey arc", "a list of one taken",
            "a list of one read"])
    def test_an_arc_that_gives_no_one_token_to_pair(self, arc, said):
        def every(order: list[Order], unit: Unit) -> None:
            pass

        def one(order: Order, unit: Unit) -> None:
            pass

        refused(
            sending(Arcs.take("unit", "Units"), arc, body=one if arc.list_of is None else every),
            match=f"the guard of transition 'Send' pairs arc 'order' by key 'unit', {said}",
        )

    def test_a_chain(self):
        refused(
            sending(
                Arcs.take("call", "Calls"), Arcs.take("order", "Orders"), Arcs.take("unit", "Units"),
                guard=Guards.all_of(Guards.same_key(("call", "unit"), ("order", "unit")), BY_ORDER),
            ),
            places=[Place("Calls", Order, keys=("unit",))],
            match="the guard of transition 'Send' pairs arc 'order' on arc 'call' and pairs another arc on it, a "
                  "chain; the arc declared later of a pair is looked up by the token of the one before it, and pairs "
                  "none itself. Pair each arc with 'call' instead",
        )

    def test_an_arc_paired_with_itself_is_refused_as_the_guard_is_made(self):
        with pytest.raises(ValueError, match="guard 'same_key' pairs arc 'unit' with itself; it pairs the tokens of "
                                             "two arcs: name another arc, or compare the token's keys in a filter"):
            Guards.same_key(("unit", "name"), ("unit", "team"))

    def test_an_arc_paired_on_two_arcs(self):
        refused(
            sending(
                Arcs.take("order", "Orders"), Arcs.take("call", "Calls"), Arcs.take("unit", "Units"),
                guard=Guards.all_of(BY_ORDER, Guards.same_key(("call", "unit"), ("unit", "team"))),
            ),
            places=[Place("Calls", Order, keys=("unit",))],
            match="the guard of transition 'Send' pairs arc 'unit' on two arcs, 'order' and 'call'; the arc declared "
                  "later of a pair is looked up by the token of the one before it, so it is paired on one arc only. "
                  "Pair the other arc with 'order' instead",
        )

    def test_a_key_either_place_does_not_declare(self):
        refused(
            sending(Arcs.take("order", "Orders"), Arcs.take("unit", "Units"),
                    guard=Guards.same_key(("order", "unit"), ("unit", "rank"))),
            match="the guard of transition 'Send' pairs arc 'unit' by key 'rank', which 'Units' does not declare",
        )
        refused(
            sending(Arcs.take("order", "Orders"), Arcs.take("unit", "Units"),
                    guard=Guards.same_key(("order", "who"), ("unit", "name"))),
            match="the guard of transition 'Send' pairs arc 'order' by key 'who', which 'Orders' does not declare",
        )

    def test_a_key_a_port_does_not_declare_names_the_port_by_its_pair(self):
        refused(
            sending(Arcs.take("order", "Orders"), Arcs.take("unit", Port("Depot", "Yard")),
                    guard=Guards.same_key(("order", "unit"), ("unit", "rank"))),
            places=[depot("Yard", Unit, [], UNIT_KEYS)],
            match="pairs arc 'unit' by key 'rank', which port 'Yard' of 'Depot' does not declare",
        )

    def test_another_arc_on_the_place_of_either_arc_of_the_pair(self):
        refused(
            sending(Arcs.take("order", "Orders"), Arcs.take("again", "Orders"), Arcs.take("unit", "Units")),
            match="the guard of transition 'Send' pairs arc 'order' on 'Orders', which input arc 'again' takes or "
                  "reads too; an arc same_key pairs is the one arc of its transition on its place, but for inhibitor "
                  "arcs",
        )
        refused(
            sending(Arcs.take("order", "Orders"), Arcs.take("unit", "Units"), Arcs.take("other", "Units")),
            match="the guard of transition 'Send' pairs arc 'unit' on 'Units', which input arc 'other' takes or reads "
                  "too",
        )

    def test_an_arc_that_may_not_share_is_refused_before_the_pairing_is_asked(self):
        refused(
            sending(Arcs.take("order", "Orders"), Arcs.read("again", "Orders"), Arcs.take("unit", "Units")),
            match="transition 'Send' has input arc 'order' and read arc 'again' on 'Orders'",
        )

    def test_two_arcs_on_one_place_build_when_neither_is_paired(self):
        build(
            Transition(
                "Pair", lambda first, second: None,
                inputs=[Arcs.take("first", "Units"), Arcs.take("second", "Units")],
            ),
        )
