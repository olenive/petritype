"""Ports on every net, and the reach an arc declares.

A net's topology shows ``port`` on its port places whichever net it is: the
loaded net, a net a token carries, a subnet (PROTOCOL.md §5.1, §12.7). A place of
net-carrying tokens declares no ports of its own: each token's net shows its own
when it is read by path or nested id. The Graphviz drawing gives a port one dotted
ring in the drawing of its own net, whichever net that is.

An arc that takes from a place of net-carrying tokens may name the ports its transition
function reaches in those tokens' nets, ``reaches=("Orders In",)``. A read or survey arc
reaches no port, since a transition function that reads a token only reads the net it
carries: it is refused a reach as it is made. The build
refuses one on a place that holds no nets and for an empty name. The reach is
enforced, so that the drawing shows every way a transition function reaches into an
encapsulated net (every net not declared exposed): a transition function puts tokens in,
or takes them from, a port of an encapsulated net it holds only if its arc names the
port. A write at another port is refused with ``UndeclaredReachError`` and fails the
firing; a write at a port of an encapsulated net inside the net it holds is refused
whatever the arc names (``deeper``, ``tests/test_encapsulated_nets.py``). The program,
the runner, a transition function writing a net it built and a net declared exposed are
not affected, and naming a port the transition function never uses, or one the net
lacks, changes nothing. The program and the runner write a unit's port only when the
field around it is declared exposed, an encapsulated net shielding the nets inside it.
"""

import asyncio
import threading

import pytest

from petritype import PassOn, Results, petri_net
from petritype.core.events import Port
from petritype.core.net_components import (
    Key,
    Arcs,
    EncapsulatedNetError,
    FiringCounts,
    HeldByFiringError,
    InputArc,
    Net,
    NetOperations,
    Transition,
    Place,
    NestedNets,
    OutputArc,
    SubnetPlace,
    TransitionFailedError,
    UndeclaredReachError,
)
from petritype.core.filters import Filters
from petritype.runner import protocol as wire
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from petritype.runtime import ExecutionMode, Extend, Remove, Replace, RunContext, Runner, SetTokens
from firing_helpers import fire_and_land


def shoot(order: str) -> str:
    return f"Shot: {order}"


def unit(shots: tuple[str, ...] = (), ports: bool = True, exposed: bool = False) -> Net:
    """A unit: an order comes in through one tray and its shot goes out through
    another, both ports unless ``ports`` is false, with ``Fire`` between them and a
    ``Log`` of its own. ``shots`` start in ``Shots Out``; ``exposed`` declares it exposed."""
    return NetOperations.build([
        Place("Orders In", str, port=ports),
        Place("Shots Out", str, list(shots), port=ports),
        Place("Log", str),
        Transition(
            "Fire", shoot,
            inputs=[Arcs.take("order", "Orders In")],
            outputs=[Arcs.output("shots_out", "Shots Out")],
        ),
    ], exposed=exposed)


@petri_net(name="unit", description="A unit loaded on its own")
def unit_on_its_own() -> Net:
    return unit()


@petri_net(name="field", description="Units carried by tokens, and one in a subnet place")
def field() -> Net:
    return NetOperations.build([
        Place("Field", Net, [unit()], nested=True),
        SubnetPlace("Reserve", unit()),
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

    async def state(self, **address) -> dict:
        lines = await self.send("get_state", address)
        assert "result" in lines[-1], lines
        return lines[-1]["result"]


async def loaded(factory, name: str) -> Wire:
    wire_ = Wire(factory)
    assert "result" in (await wire_.send("load", {"net": name}))[-1]
    return wire_


def places(topology) -> dict:
    return {place["name"]: place for place in topology["places"]}


# --- 3a: every net shows its ports ------------------------------------------------------------------------


class TestPortsShown:

    @pytest.mark.asyncio
    async def test_the_loaded_net_shows_its_ports(self):
        """A net loaded on its own has no net around it, and shows its ports all the same."""
        shown = places((await (await loaded(unit_on_its_own, "unit")).state())["topology"])
        assert shown["Orders In"]["port"] is True and shown["Shots Out"]["port"] is True
        assert "port" not in shown["Log"]

    @pytest.mark.asyncio
    async def test_a_tokens_net_read_by_path_and_by_nested_id_shows_its_ports(self):
        wire_ = await loaded(field, "field")
        outer = await wire_.state()
        [held] = outer["marking"]["places"]["Field"]["tokens"][0]["nets"]
        for address in ({"path": held["path"]}, {"nested_id": held["nested_id"]}):
            shown = places((await wire_.state(**address))["topology"])
            assert shown["Orders In"]["port"] is True and shown["Shots Out"]["port"] is True
            assert "port" not in shown["Log"]

    @pytest.mark.asyncio
    async def test_a_place_of_nets_declares_no_ports(self):
        """Nets arrive in tokens at run time and may differ: the place of nets says
        nothing of the ports its tokens' nets offer."""
        outer = await (await loaded(field, "field")).state()
        assert places(outer["topology"])["Field"] == {
            "name": "Field", "type_name": "Net", "serializable": True, "nested": True,
            "stepping": "inner_first",
        }

    @pytest.mark.asyncio
    async def test_a_subnet_shows_its_ports_and_its_place_lists_them_without_port(self):
        wire_ = await loaded(field, "field")
        outer = await wire_.state()
        reserve = places(outer["topology"])["Reserve"]
        assert [port["name"] for port in reserve["ports"]] == ["Orders In", "Shots Out"]
        assert all("port" not in port for port in reserve["ports"])
        shown = places((await wire_.state(path=[{"place": "Reserve"}]))["topology"])
        assert shown["Orders In"]["port"] is True and shown["Shots Out"]["port"] is True
        assert "port" not in shown["Log"]


class TestPortsDrawn:

    def test_a_net_drawn_on_its_own_dots_its_ports(self):
        """The Graphviz drawing gives a port one dotted ring in the drawing of its own net,
        whether that net is loaded on its own, carried by a token or a subnet."""
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        outer = field()
        carried = outer.place_named("Field").tokens[0]
        for net in (unit(), carried, outer.subnet("Reserve")):
            node_attrs, _ = RustworkxToGraphviz.activation_coloured_attr_functions(net)
            for port in ("Orders In", "Shots Out"):
                attrs = node_attrs(net.place_named(port))
                assert attrs["style"] == '"filled,dotted"' and "peripheries" not in attrs
            log = node_attrs(net.place_named("Log"))
            assert log["style"] == "filled" and "peripheries" not in log

    def test_the_simple_drawing_dots_them_too(self):
        pytest.importorskip("rustworkx")
        pytest.importorskip("matplotlib")
        from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

        net = field().place_named("Field").tokens[0]
        orders_in = SimpleGraphvizVisualization.flow_node_attr_fn(net.place_named("Orders In"))
        assert orders_in["style"] == '"filled,dotted"' and "peripheries" not in orders_in
        assert SimpleGraphvizVisualization.flow_node_attr_fn(net.place_named("Log"))["style"] == "filled"


# --- 3b: the reach declared -------------------------------------------------------------------------------


SIZE_KEYS = {"size": Key(lambda net: len(net.place_named("Log").tokens), kind=int)}
ANY_SIZE = Filters.equal("size", 0)


def one(order: str, unit: Net) -> str:
    return order


def every(order: str, units: list[Net]) -> str:
    return order


# Each input arc, as it stands on the place of units ``Field``, with the transition function
# it needs; the first four take, and only an arc that takes reaches a port.
INPUT_ARCS = (
    (lambda **reach: Arcs.take("unit", "Field", **reach), one, "take"),
    (lambda **reach: Arcs.take("units", "Field", list_of="all", at_least=1, **reach), every, "take all, at least 1"),
    (lambda **reach: Arcs.take("unit", "Field", filter=ANY_SIZE, **reach), one, "take with a filter"),
    (lambda **reach: Arcs.take("units", "Field", list_of="all", **reach), every, "reset"),
    (lambda: Arcs.read("unit", "Field"), one, "read"),
    (lambda: Arcs.read("unit", "Field", filter=ANY_SIZE), one, "read with a filter"),
    (lambda: Arcs.read("units", "Field", list_of="all"), every, "survey"),
)
LABELS = [label for _, _, label in INPUT_ARCS]
TAKING_ARCS = INPUT_ARCS[:4]
TAKING_IDS = LABELS[:4]
# Each of them as the topology lists it (§5.1), without its reach.
ON_THE_WIRE = {
    "take": {"name": "unit", "does": "take"},
    "take all, at least 1": {"name": "units", "does": "take", "list_of": "all", "at_least": 1},
    "take with a filter": {"name": "unit", "does": "take"},
    "reset": {"name": "units", "does": "take", "list_of": "all", "at_least": 0},
    "read": {"name": "unit", "does": "read"},
    "read with a filter": {"name": "unit", "does": "read"},
    "survey": {"name": "units", "does": "read", "list_of": "all", "at_least": 0},
}


def field_with(arc, function, nested: bool = True, net: Net | None = None,
               inline: bool = False, exposed: bool = False, back: bool = False) -> Net:
    """A place of units, ``Field``, holding ``net`` (a new unit by default), read by
    ``Use`` through ``arc``, which also takes an order and produces it into ``Done``;
    ``Use`` runs its transition function inline when ``inline`` says so, on a thread
    otherwise, and ``exposed`` declares the field exposed.
    With ``back``, ``Use`` has an output arc back to ``Field`` named as ``arc`` is,
    which passes on what ``arc`` took."""
    return NetOperations.build([
        Place("Field", Net, [net if net is not None else unit()] if nested else [], nested=nested, keys=SIZE_KEYS),
        Place("Orders", str, ["Hold"]),
        Place("Done", str),
        Transition(
            "Use", function, inline=inline,
            inputs=[Arcs.take("order", "Orders"), arc],
            outputs=[
                Arcs.output("done", "Done"),
                *([Arcs.output(arc.name, "Field", passes_on=arc.name)] if back else []),
            ],
        ),
    ], exposed=exposed)


class TestTheReachDeclared:

    @pytest.mark.parametrize("make, function, label", TAKING_ARCS, ids=TAKING_IDS)
    def test_every_arc_that_takes_declares_it_in_order(self, make, function, label):
        arc = make(reaches=("Shots Out", "Orders In"))
        assert arc.reaches == (Arcs.reach("Shots Out"), Arcs.reach("Orders In")), "kept in the order declared"
        assert make().reaches == (), "empty by default"
        field_with(arc, function)

    def test_it_is_given_by_keyword_alone(self):
        """An arc takes its name and its place by position, and the rest, its filter
        and its reach among them, by keyword alone."""
        arc = Arcs.take("unit", "Field", filter=ANY_SIZE, reaches=("Orders In",))
        assert arc.filter is ANY_SIZE and arc.reaches == (Arcs.reach("Orders In"),)
        assert Arcs.take("units", "Field", list_of="all", reaches=["Orders In"]).reaches == (Arcs.reach("Orders In"),)
        with pytest.raises(TypeError):
            Arcs.take("unit", "Field", ANY_SIZE)  # type: ignore[misc]

    @pytest.mark.parametrize("make, function, label", TAKING_ARCS, ids=TAKING_IDS)
    def test_it_is_a_tuple_or_a_list_of_names_and_never_a_bare_string(self, make, function, label):
        """A list is kept as the tuple. A string alone is refused, so that
        ``reaches=("Orders In")``, a string for want of a comma, does not pass as
        the ports ``"O"``, ``"r"`` and so on."""
        assert make(reaches=["Orders In", "Shots Out"]).reaches == (Arcs.reach("Orders In"), Arcs.reach("Shots Out"))
        assert make(reaches=("Orders In",)).reaches == (Arcs.reach("Orders In"),)
        with pytest.raises(ValueError, match="valid tuple"):
            make(reaches="Orders In")

    @pytest.mark.parametrize("make, function, label", TAKING_ARCS, ids=TAKING_IDS)
    def test_the_build_refuses_it_on_a_place_that_holds_no_nets(self, make, function, label):
        with pytest.raises(ValueError, match="holds no nets"):
            field_with(make(reaches=("Orders In",)), function, nested=False)

    def test_a_port_of_a_subnet_place_counts_by_its_own_nested(self):
        def subnet(nested: bool) -> Net:
            return NetOperations.build([
                Place("Bay", Net, [unit()] if nested else [], nested=nested, port=True),
            ])

        def around(nested: bool) -> Net:
            return NetOperations.build([
                SubnetPlace("Hangar", subnet(nested)),
                Place("Done", str),
                Transition(
                    "Use", lambda unit: "used",
                    inputs=[Arcs.take("unit", Port("Hangar", "Bay"), reaches=("Orders In",))],
                    outputs=[Arcs.output("done", "Done")],
                ),
            ])

        assert around(nested=True).transitions[0].inputs[0].reaches == (Arcs.reach("Orders In"),)
        with pytest.raises(ValueError, match="port 'Bay' of 'Hangar'.*holds no nets"):
            around(nested=False)

    @pytest.mark.parametrize("names", [("",), ("Orders In", "")])
    def test_the_build_refuses_an_empty_name(self, names):
        with pytest.raises(ValueError, match="empty string"):
            field_with(Arcs.take("unit", "Field", reaches=names), one)

    def test_a_name_is_a_string(self):
        with pytest.raises(ValueError):
            Arcs.take("unit", "Field", reaches="Orders In")

    def test_an_output_arc_has_none(self):
        with pytest.raises(TypeError):
            Arcs.output("field", "Field", reaches=("Orders In",))  # type: ignore[call-arg]
        with pytest.raises(ValueError):
            OutputArc(name="field", place="Field", reaches=("Orders In",))  # type: ignore[call-arg]


class TestOnlyAnArcThatTakesReaches:
    """A transition function that reads a token only reads the net it carries, so a
    read or survey arc reaches no port: it is refused a reach as it is made, and
    ``Arcs.read`` takes none."""

    @pytest.mark.parametrize("does, list_of, words", [
        ("read", None, "read arc 'unit'"),
        ("read", 1, "read arc 'unit'"),
        ("read", "all", "survey arc 'unit'"),
    ], ids=["read", "read a list of one", "survey"])
    def test_an_arc_that_reads_is_refused_a_reach_as_it_is_made_saying_why(self, does, list_of, words):
        with pytest.raises(ValueError) as refused:
            InputArc(name="unit", place="Field", does=does, list_of=list_of, reaches=("Orders In",))
        message = str(refused.value)
        assert f"{words} on 'Field' reaches ['Orders In']" in message, "names the arc"
        assert "a transition function that reads a token only reads the net it carries" in message, "says why"
        assert "Arcs.take with the reach" in message and "PassOn" in message, "says what to write instead"
        assert InputArc(name="unit", place="Field", does=does, list_of=list_of).reaches == (), "made without one"

    def test_arcs_read_takes_no_reach(self):
        with pytest.raises(TypeError):
            Arcs.read("unit", "Field", reaches=("Orders In",))  # type: ignore[call-arg]

    @pytest.mark.parametrize("list_of, function", [(None, one), ("all", every)], ids=["take", "take all"])
    def test_an_arc_that_takes_keeps_its_reach_and_its_net_builds(self, list_of, function):
        arc = InputArc(name="unit" if list_of is None else "units", place="Field", does="take", list_of=list_of,
                       reaches=("Orders In",))
        assert arc.reaches == (Arcs.reach("Orders In"),)
        assert field_with(arc, function).transition_named("Use").inputs[1].reaches == (Arcs.reach("Orders In"),)


def hand_over(order: str, unit: Net) -> PassOn[Net]:
    NestedNets.put(unit, "Orders In", [order])
    return PassOn(unit)


def trays(reaches: tuple[str, ...]) -> Net:
    """An order handed to the unit in ``Field`` through its ``Orders In``, by an
    arc that takes the unit, declares ``reaches`` and passes it on back; the unit's
    ``Fire`` then shoots it out."""
    return NetOperations.build([
        Place("Orders", str, ["Hold the bridge"]),
        Place("Field", Net, [unit()], nested=True),
        Transition(
            "Hand Over", hand_over,
            inputs=[Arcs.take("order", "Orders"), Arcs.take("unit", "Field", reaches=reaches)],
            outputs=[Arcs.output("unit", "Field", passes_on="unit")],
        ),
    ], record_events=True)


# --- the reach enforced ---------------------------------------------------------------------------------


REACHES_ORDERS_IN = ("Orders In",)
READING_ARCS = [entry for entry in INPUT_ARCS if entry[2] in ("read", "survey")]


def putting(port: str, catch: bool = False):
    """An action that puts the order ``"Hold"`` at ``port`` of the net it is given;
    with ``catch``, it catches a refusal itself and carries on."""
    def act(net: Net) -> None:
        try:
            NestedNets.put(net, port, ["Hold"])
        except UndeclaredReachError:
            if not catch:
                raise
    return act


def function_doing(action, many: bool = False):
    """A transition function that hands ``action`` the unit it is given (the first,
    for a list) and produces its order."""
    if many:
        def use_every(order: str, units: list[Net]) -> str:
            action(units[0])
            return order
        return use_every

    def use_one(order: str, unit: Net) -> str:
        action(unit)
        return order
    return use_one


def passing_on(action):
    """A transition function that hands ``action`` the unit it took, produces its
    order and passes the unit on back along the output arc ``unit``."""
    def use(order: str, unit: Net) -> Results:
        action(unit)
        return Results(done=order, unit=PassOn(unit))
    return use


def field_passing_on(action, reaches: tuple[str, ...] = (), **field) -> Net:
    """``field_with`` whose ``Use`` takes the unit through an arc that reaches
    ``reaches``, hands it to ``action`` and passes it on back into ``Field``."""
    return field_with(Arcs.take("unit", "Field", reaches=reaches), passing_on(action), back=True, **field)


def run(net: Net) -> Net:
    """One firing of ``net``: its outer transition's, since no unit can fire before it."""
    asyncio.run(fire_and_land(net, times=1))
    return net


def fails(net: Net) -> TransitionFailedError:
    """The failure of the one firing of ``net``, whose cause is an ``UndeclaredReachError``
    for a port the arc does not reach, as a refusal fails any firing."""
    with pytest.raises(TransitionFailedError) as failed:
        run(net)
    refusal = failed.value.__cause__
    assert isinstance(refusal, UndeclaredReachError), refusal
    return failed.value


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


class TestTheReachIsEnforced:

    def test_a_put_lands_at_a_port_the_arc_reaches_and_is_refused_at_another(self):
        unit_net = unit()
        net = field_passing_on(putting("Orders In"), REACHES_ORDERS_IN, net=unit_net)
        ids = net.place_named("Field").token_ids
        run(net)
        assert tokens(unit_net, "Orders In") == ["Hold"] and tokens(net, "Done") == ["Hold"]
        assert tokens(net, "Field")[0] is unit_net and net.place_named("Field").token_ids == ids, "passed on"
        assert not unit_net._held_by_firing
        other = unit()
        fails(field_passing_on(putting("Shots Out"), REACHES_ORDERS_IN, net=other))
        assert tokens(other, "Shots Out") == [], "nothing was put"

    def test_the_refusal_names_the_port_and_how_to_name_it_and_fails_the_firing_as_any_refusal(self):
        unit_net = unit()
        net = field_passing_on(putting("Shots Out"), REACHES_ORDERS_IN, net=unit_net)
        failure = fails(net)
        refusal = failure.__cause__
        assert isinstance(refusal, UndeclaredReachError) and not isinstance(refusal, EncapsulatedNetError)
        assert (refusal.net, refusal.place, refusal.act, refusal.transition, refusal.arc) == (
            f"#{unit_net.net_id}", "Shots Out", "a put", "Use", "unit",
        )
        assert isinstance(refusal, ValueError) and str(refusal) == (
            f"a put at place 'Shots Out' of net '#{unit_net.net_id}' is refused: input arc 'unit' of transition 'Use', "
            "which hands the transition function this net, does not name the place in its reaches, and a transition "
            "function changes only the places its arc reaches. Name it in the arc's reaches, reaches=('Shots Out',), "
            "beside any it names already."
        ), "names the transition, the arc, the net and the place, and says what to name"
        assert tokens(net, "Orders") == ["Hold"] and tokens(net, "Done") == []
        assert tokens(net, "Field") == [unit_net] and not unit_net._held_by_firing

    def test_a_refusal_the_transition_function_caught_fails_the_firing_all_the_same(self):
        unit_net = unit()
        fails(field_passing_on(putting("Shots Out", catch=True), REACHES_ORDERS_IN, net=unit_net))
        assert tokens(unit_net, "Shots Out") == []

    @pytest.mark.parametrize("port", ["Orders In", "Shots Out"])
    def test_an_arc_that_reaches_nothing_may_write_no_port(self, port):
        unit_net = unit()
        failure = fails(field_passing_on(putting(port), net=unit_net))
        assert failure.__cause__.place == port and tokens(unit_net, port) == []

    def test_a_take_is_refused_at_a_port_the_arc_does_not_reach_and_lands_at_one_it_does(self):
        taken = []

        def take_a_shot(net: Net) -> None:
            taken.extend(NestedNets.take(net, "Shots Out"))

        unit_net = unit(shots=("Shot: Ready",))
        failure = fails(field_passing_on(take_a_shot, REACHES_ORDERS_IN, net=unit_net))
        assert failure.__cause__.act == "a take" and tokens(unit_net, "Shots Out") == ["Shot: Ready"] and taken == []
        unit_net = unit(shots=("Shot: Ready",))
        run(field_passing_on(take_a_shot, (Arcs.reach("Shots Out", removes_at_most="any"),), net=unit_net))
        assert taken == ["Shot: Ready"] and tokens(unit_net, "Shots Out") == []

    @pytest.mark.parametrize("command", [Extend("Shots Out", ["Hold"]), SetTokens("Shots Out", ["Hold"])],
                             ids=["Extend", "SetTokens"])
    def test_the_runtimes_commands_from_a_transition_function_are_held_to_it_even_when_dropped(self, command):
        """A context that is not strict drops the refused command and logs it, and
        the firing fails all the same."""
        def command_it(net: Net) -> None:
            ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=False)
            ctx.inbox.put_nowait(command)
            Runner.drain_inbox(ctx)

        unit_net = unit()
        run(field_passing_on(command_it, ("Shots Out",), net=unit_net))
        assert tokens(unit_net, "Shots Out") == ["Hold"]
        other = unit()
        fails(field_passing_on(command_it, REACHES_ORDERS_IN, net=other))
        assert tokens(other, "Shots Out") == []

    def test_the_runtimes_remove_from_a_transition_function_lands_with_its_firing_at_a_port_it_reaches(self):
        """A ``Remove`` from a transition function is held to its arc's reach, as a
        take is, and the token leaves as the firing lands."""
        def remove_it(net: Net) -> None:
            ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=False)
            ctx.inbox.put_nowait(Remove("Shots Out", net.place("Shots Out").token_ids[0]))
            Runner.drain_inbox(ctx)
            assert tokens(net, "Shots Out") == ["Shot: Ready"], "the removal lands with the firing"

        unit_net = unit(shots=("Shot: Ready",))
        run(field_passing_on(remove_it, (Arcs.reach("Shots Out", removes_at_most="any"),), net=unit_net))
        assert tokens(unit_net, "Shots Out") == []
        other = unit(shots=("Shot: Ready",))
        fails(field_passing_on(remove_it, REACHES_ORDERS_IN, net=other))
        assert tokens(other, "Shots Out") == ["Shot: Ready"]

    def test_a_transition_function_replaces_no_token_of_a_net_its_firing_took(self):
        """A transition function changes such a token by taking it and putting a
        new one, so its ``Replace`` fails its firing, dropped or not, and the
        token stays."""
        def replace_it(net: Net) -> None:
            ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=False)
            ctx.inbox.put_nowait(Replace("Shots Out", net.place("Shots Out").token_ids[0], "Shot: Spent"))
            Runner.drain_inbox(ctx)

        unit_net = unit(shots=("Shot: Ready",))
        with pytest.raises(TransitionFailedError) as failed:
            run(field_passing_on(replace_it, ("Shots Out",), net=unit_net))
        refusal = failed.value.__cause__
        assert isinstance(refusal, ValueError) \
            and "a transition function changes a token of a net it took by taking it" in str(refusal)
        assert tokens(unit_net, "Shots Out") == ["Shot: Ready"]

    @pytest.mark.parametrize("make, function, label", TAKING_ARCS, ids=TAKING_IDS)
    def test_every_arc_that_takes_is_held_to_its_reach(self, make, function, label):
        many = function is every
        unit_net = unit()
        run(field_with(make(reaches=REACHES_ORDERS_IN), function_doing(putting("Orders In"), many), net=unit_net))
        assert tokens(unit_net, "Orders In") == ["Hold"] and not unit_net._held_by_firing
        other = unit()
        fails(field_with(make(reaches=REACHES_ORDERS_IN), function_doing(putting("Shots Out"), many), net=other))
        assert tokens(other, "Shots Out") == [] and not other._held_by_firing

    @pytest.mark.parametrize("make, function, label", READING_ARCS, ids=["read", "survey"])
    def test_a_read_and_a_survey_hand_over_the_net_itself_which_no_reach_opens(self, make, function, label):
        """The transition function is handed the net in the place and only reads it,
        so a write at any port fails the firing and the net is untouched. The same
        transition function handed the net by an arc that takes it is held to that
        arc's reach."""
        handed = []

        def keep_and_put(net: Net) -> None:
            handed.append(net)
            NestedNets.put(net, "Shots Out", ["Hold"])

        unit_net = unit()
        net = field_with(make(), function_doing(keep_and_put, function is every), net=unit_net)
        with pytest.raises(TransitionFailedError) as failed:
            run(net)
        assert isinstance(failed.value.__cause__, HeldByFiringError), failed.value.__cause__
        [given] = handed
        assert given is unit_net and not unit_net._held_by_firing
        assert tokens(unit_net, "Shots Out") == [] and tokens(net, "Done") == []
        fails(field_passing_on(keep_and_put, REACHES_ORDERS_IN, net=unit()))

    def test_each_arc_of_a_firing_reaches_only_its_own_tokens_nets_ports(self):
        def writing(**ports: str):
            def use(order: str, front: Net, back: Net) -> Results:
                for name, net in (("front", front), ("back", back)):
                    if name in ports:
                        NestedNets.put(net, ports[name], [order])
                return Results(done=order, front=PassOn(front), back=PassOn(back))
            return use

        def two_fields(function, front: Net, back: Net) -> Net:
            return NetOperations.build([
                Place("Orders", str, ["Hold"]),
                Place("Front", Net, [front], nested=True),
                Place("Back", Net, [back], nested=True),
                Place("Done", str),
                Transition(
                    "Use", function,
                    inputs=[
                        Arcs.take("order", "Orders"),
                        Arcs.take("front", "Front", reaches=("Orders In",)),
                        Arcs.take("back", "Back", reaches=("Shots Out",)),
                    ],
                    outputs=[
                        Arcs.output("done", "Done"),
                        Arcs.output("front", "Front", passes_on="front"),
                        Arcs.output("back", "Back", passes_on="back"),
                    ],
                ),
            ])

        front, back = unit(), unit()
        net = run(two_fields(writing(front="Orders In", back="Shots Out"), front, back))
        assert tokens(front, "Orders In") == ["Hold"] and tokens(back, "Shots Out") == ["Hold"]
        assert tokens(net, "Front")[0] is front and tokens(net, "Back")[0] is back
        for crossed in ({"front": "Shots Out"}, {"back": "Orders In"}):
            front, back = unit(), unit()
            failure = fails(two_fields(writing(**crossed), front, back))
            [port] = crossed.values()
            assert failure.__cause__.place == port
            assert tokens(front, port) == [] and tokens(back, port) == [], crossed

    @pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
    @pytest.mark.parametrize("catch", [False, True], ids=["raised", "caught"])
    def test_a_transition_function_on_a_thread_or_inline_is_held_to_it(self, catch, inline):
        threads = []

        def recording(action):
            def act(net: Net) -> None:
                threads.append(threading.current_thread())
                action(net)
            return act

        unit_net = unit()
        run(field_passing_on(recording(putting("Orders In")), REACHES_ORDERS_IN, net=unit_net, inline=inline))
        assert tokens(unit_net, "Orders In") == ["Hold"]
        other = unit()
        fails(field_passing_on(recording(putting("Shots Out", catch)), REACHES_ORDERS_IN, net=other, inline=inline))
        assert tokens(other, "Shots Out") == []
        assert len(threads) == 2
        assert all(thread is threading.main_thread() for thread in threads) == inline

    def test_the_concurrent_runner_holds_a_transition_function_to_it(self):
        unit_net = unit()
        net = field_passing_on(putting("Shots Out"), REACHES_ORDERS_IN, net=unit_net)
        with pytest.raises(TransitionFailedError) as failed:
            asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)))
        assert isinstance(failed.value.__cause__, UndeclaredReachError)
        assert tokens(unit_net, "Shots Out") == [] and not unit_net._held_by_firing
        assert tokens(net, "Field")[0] is unit_net, "the failed firing put the unit back"

    def test_a_transition_function_seeds_a_net_it_builds_at_any_port_but_not_the_net_it_holds(self):
        """A net the transition function built is a new net, which no hold covers."""
        def built_beside(seed_the_held_one: bool) -> Net:
            def build(order: str, held: Net) -> Results:
                fresh = unit()
                NestedNets.put(held if seed_the_held_one else fresh, "Orders In", [order])
                return Results(built=fresh, held=PassOn(held))

            return NetOperations.build([
                Place("Orders", str, ["Hold"]),
                Place("Field", Net, [unit()], nested=True),
                Place("Built", Net, nested=True),
                Transition(
                    "Use", build,
                    inputs=[Arcs.take("order", "Orders"), Arcs.take("held", "Field")],
                    outputs=[Arcs.output("built", "Built"), Arcs.output("held", "Field", passes_on="held")],
                ),
            ])

        [fresh] = tokens(run(built_beside(False)), "Built")
        assert fresh.is_encapsulated and tokens(fresh, "Orders In") == ["Hold"]
        net = built_beside(True)
        fails(net)
        assert tokens(tokens(net, "Field")[0], "Orders In") == []

    def test_the_program_writes_any_port_where_the_transition_function_was_refused(self):
        """Once the field around the unit is declared exposed: an encapsulated field shields
        the unit from the program too, which is refused there
        as the net around, ``around``, not as a place its arc's reach leaves out."""
        unit_net = unit(shots=("Shot: Ready",))
        net = field_passing_on(putting("Orders In"), net=unit_net)
        fails(net)
        with pytest.raises(EncapsulatedNetError) as refused:
            NestedNets.put(unit_net, "Orders In", ["From the program"])
        assert refused.value.around == f"#{net.net_id}" and type(refused.value) is EncapsulatedNetError
        assert tokens(unit_net, "Orders In") == []
        unit_net = unit(shots=("Shot: Ready",))
        net = field_passing_on(putting("Orders In"), net=unit_net, exposed=True)
        fails(net)
        NestedNets.put(unit_net, "Orders In", ["From the program"])
        assert NestedNets.take(unit_net, "Shots Out") == ["Shot: Ready"]
        ctx = RunContext(net=unit_net, inbox=asyncio.Queue(), strict=True)
        ctx.inbox.put_nowait(Extend("Shots Out", ["Shot: Again"]))
        assert Runner.drain_inbox(ctx) == 1
        assert tokens(unit_net, "Orders In") == ["From the program"] and tokens(unit_net, "Shots Out") == ["Shot: Again"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("exposed", [False, True], ids=["encapsulated field", "exposed field"])
    async def test_the_runner_fails_the_transition_function_s_write_and_injects_at_the_same_port(self, exposed):
        """The inject lands when the field around the unit is declared exposed, and is
        refused, ``encapsulated_net``, inside an encapsulated field."""
        arc = Arcs.take("unit", "Field", reaches=REACHES_ORDERS_IN)
        wire_ = await loaded(served(arc, passing_on(putting("Shots Out")), exposed=exposed, back=True), "use")
        [failed] = [line for line in await wire_.send("fire", {"wait": True}) if line.get("method") == "failed"]
        [held] = (await wire_.state())["marking"]["places"]["Field"]["tokens"][0]["nets"]
        named = f"the net with nested_id {held['nested_id']}"
        assert failed["params"]["kind"] == "transition_function" and failed["params"]["error"] == (
            f"UndeclaredReachError: a put at place 'Shots Out' of {named} is refused: input arc 'unit' of transition "
            "'Use', which hands the transition function this net, does not name the place in its reaches, and a "
            "transition function changes only the places its arc reaches. Name it in the arc's reaches, "
            "reaches=('Shots Out',), beside any it names already."
        ), "the net named as the runner's requests address it"
        answer = (await wire_.send("inject", {"place": "Shots Out", "path": held["path"], "token": "Shot"}))[-1]
        if exposed:
            assert answer["result"]["status"] == "injected"
        else:
            assert answer["error"]["code"] == "encapsulated_net" and "is inside net" in answer["error"]["message"]
        assert (await wire_.state(path=held["path"]))["marking"]["places"]["Shots Out"]["count"] == (1 if exposed else 0)

    def test_a_net_declared_exposed_is_written_at_every_place_its_arc_reaches_and_at_no_other(self):
        """A net declared exposed, whether it marks ports or not, is written by a transition
        function at every place its arc's reach names, a port or not, and refused
        (``UndeclaredReachError``) at a place it does not name, nothing landing; the same
        transition function is refused at a port of an encapsulated net its arc does not name, and
        at a place of a net that marks no port, which is encapsulated with nothing an arc could
        name."""
        def everywhere(net: Net) -> None:
            for place in ("Orders In", "Shots Out", "Log"):
                NestedNets.put(net, place, ["Hold"])

        for net in (unit(exposed=True), unit(ports=False, exposed=True)):
            run(field_passing_on(everywhere, ("Orders In", "Shots Out", "Log"), net=net))
            assert [tokens(net, place) for place in ("Orders In", "Shots Out", "Log")] == [["Hold"]] * 3
        for net in (unit(exposed=True), unit(ports=False, exposed=True)):
            failure = fails(field_passing_on(everywhere, ("Orders In", "Shots Out"), net=net))
            assert failure.__cause__.place == "Log"
            assert [tokens(net, place) for place in ("Orders In", "Shots Out", "Log")] == [[]] * 3
        encapsulated = unit()
        failure = fails(field_passing_on(everywhere, net=encapsulated))
        assert failure.__cause__.place == "Orders In" and tokens(encapsulated, "Orders In") == []
        portless = unit(ports=False)
        with pytest.raises(TransitionFailedError) as failed:
            run(field_passing_on(everywhere, REACHES_ORDERS_IN, net=portless))
        refusal = failed.value.__cause__
        assert type(refusal) is EncapsulatedNetError and refusal.place == "Orders In"
        assert tokens(portless, "Orders In") == []

    def test_a_place_that_is_no_port_stays_private_whatever_the_arc_names(self):
        """A reach lets a transition function in at ports alone: naming a private place lets
        nothing in, and the write is refused as any write there is, not as a place its arc's
        reach leaves out."""
        unit_net = unit()
        net = field_passing_on(putting("Log"), ("Log",), net=unit_net)
        with pytest.raises(TransitionFailedError) as failed:
            run(net)
        refusal = failed.value.__cause__
        assert type(refusal) is EncapsulatedNetError and tokens(unit_net, "Log") == []
        fails(field_passing_on(putting("Orders In"), ("Log",), net=unit()))

    def test_naming_a_port_the_transition_function_never_uses_or_one_the_net_lacks_changes_nothing(self):
        """``reaches`` is an upper bound on what the transition function may write:
        naming more fires exactly as naming what it writes, with the same firings,
        marking, ids and events, and leaving out what it writes is refused."""

        def outcome(net: Net):
            asyncio.run(fire_and_land(net, times=10))
            inner = net.place_named("Field").tokens[0]
            return (
                net.place_named("Orders").tokens, net.place_named("Field").token_ids, FiringCounts.by_transition(net),
                inner.export_marking(), inner.place_named("Shots Out").token_ids,
                FiringCounts.by_transition(inner),
                [type(event).__name__ for event in net.drain_events()],
            )

        exact = outcome(trays(("Orders In",)))
        assert exact[3]["Shots Out"] == ["Shot: Hold the bridge"]
        for reaches in (("Orders In", "Shots Out"), ("Orders In", "Nowhere"), ("Nowhere", "Orders In")):
            assert outcome(trays(reaches)) == exact, reaches
        failure = fails(trays(("Shots Out", "Nowhere")))
        assert failure.__cause__.place == "Orders In"


# --- 3b: the reach on the wire ----------------------------------------------------------------------------


def served(arc, function, exposed: bool = False, back: bool = False):
    """A net ``use`` whose ``Use`` reads the place of units through ``arc``; ``exposed``
    declares it exposed, and ``back`` gives ``Use`` an output arc back to the place."""

    @petri_net(name="use", description="One arc on a place of units")
    def use() -> Net:
        return field_with(arc, function, exposed=exposed, back=back)

    return use


class TestTheReachOnTheWire:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("make, function, label", INPUT_ARCS, ids=LABELS)
    async def test_an_input_arc_writes_it_in_order_and_leaves_it_out_when_empty(self, make, function, label):
        """An arc that takes, with a reach and without; any other arc, which has none."""
        expected = {"place": "Field", "transition": "Use", "direction": "in", **ON_THE_WIRE[label]}
        if label.endswith("with a filter"):
            expected["filter"] = {"function": "equal", "key": "size", "value": 0}
        arcs_and_written = [(make(), {})]
        if label in TAKING_IDS:
            arcs_and_written.insert(0, (make(reaches=("Shots Out", "Orders In")), {"reaches": [{"place": "Shots Out"}, {"place": "Orders In"}]}))
        for arc, written in arcs_and_written:
            arcs = (await (await loaded(served(arc, function), "use")).state())["topology"]["arcs"]
            assert [arc for arc in arcs if arc["place"] == "Field"] == [{**expected, **written}]
            assert all("reaches" not in arc for arc in arcs if arc["place"] != "Field")

    @pytest.mark.asyncio
    async def test_an_arc_on_a_port_writes_it_beside_the_port(self):
        @petri_net(name="hangar", description="Units in the bay of a hangar")
        def hangar() -> Net:
            return NetOperations.build([
                SubnetPlace("Hangar", NetOperations.build([
                    Place("Bay", Net, [unit()], nested=True, port=True),
                ])),
                Place("Done", str),
                Transition(
                    "Use", lambda unit: "used",
                    inputs=[Arcs.take("unit", Port("Hangar", "Bay"), reaches=("Orders In",))],
                    outputs=[Arcs.output("done", "Done")],
                ),
            ])

        arcs = (await (await loaded(hangar, "hangar")).state())["topology"]["arcs"]
        assert {"name": "unit", "place": "Hangar", "port": "Bay", "transition": "Use", "direction": "in",
                "does": "take", "reaches": [{"place": "Orders In"}]} in arcs


class TestTolerantReading:

    def test_a_topology_with_reaches_and_fields_it_does_not_know_is_read_whole(self):
        """The topology's models keep a field they do not know as it came and read the
        rest; ``reaches`` is read into ``Arc.reaches``, an entry's own unknown field
        kept too."""
        raw = {
            "places": [
                {"name": "Field", "type_name": "Unit", "serializable": True, "nested": True,
                 "stepping": "inner_first", "shade": "olive"},
                {"name": "Hangar", "type_name": "Hangar", "subnet": True, "stepping": "inner_first",
                 "ports": [{"name": "Bay", "type_name": "Unit", "serializable": True, "depth": 2}], "doors": 2},
            ],
            "transitions": [{"name": "Hand Over", "runs": "thread", "waits_for_launch": False, "real_time_limit": 300.0,
                             "auto_concurrency": 1, "per_thread": 1, "priority": 0.0, "cost": 1, "tries": 1,
                             "switched_off_when_failed": False}],
            "arcs": [
                {"name": "unit", "place": "Field", "transition": "Hand Over", "direction": "in", "does": "take",
                 "reaches": [{"place": "Orders In", "count": 1, "passes_on": "unit", "tray": "left"}],
                 "weight": 3},
                {"name": "unit", "place": "Field", "transition": "Hand Over", "direction": "out", "count": 1},
            ],
            "tie_break": "first_declared",
            "layers": ["ground"],
        }
        topology = wire.Topology.model_validate(raw)
        first = topology.arcs[0]
        assert first.model_extra == {"weight": 3} and first.reaches is not None
        [entry] = first.reaches
        assert (entry.place, entry.count, entry.passes_on, entry.model_extra) == ("Orders In", 1, "unit", {"tray": "left"})
        assert topology.arcs[1].reaches is None
        assert isinstance(topology.places[1], wire.TopologySubnetPlace) and topology.places[1].ports[0].model_extra == {
            "depth": 2,
        }
        assert topology.wire() == raw

    @pytest.mark.asyncio
    async def test_a_state_whose_arc_has_a_field_it_does_not_know_is_read_whole(self):
        state = await (await loaded(served(Arcs.take("unit", "Field", reaches=("Orders In",)), one), "use")).state()
        for arc in state["topology"]["arcs"]:
            arc["weight"] = 3
        assert wire.State.model_validate(state).wire() == state

    def test_the_other_models_read_a_field_they_do_not_know_as_absent(self):
        """A reader ignores a field it does not know (PROTOCOL.md §2)."""
        read = wire.Token.model_validate({"id": "1", "label": "Ada", "weight": 3})
        assert read == wire.Token.model_validate({"id": "1", "label": "Ada"})
        assert read.wire() == {"id": "1", "label": "Ada"}


# --- 3b: the reach drawn ----------------------------------------------------------------------------------


def drawn_arc(net: Net, place: str = "Field") -> dict:
    """The Graphviz attributes of the one arc from ``place`` to ``Use``."""
    [attributes] = [attrs for kind, attrs in drawn_edges(net, place) if kind == "arc"]
    return attributes


def drawn_edges(net: Net, place: str = "Field") -> list[tuple[str, dict]]:
    """The Graphviz attributes of every edge between ``place`` and ``Use``, in the
    drawing's order, each named ``arc`` for the arc that takes, ``put`` and
    ``remove`` for a reach entry's arrows."""
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph, RustworkxReachArcData
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    pydigraph = RustworkxGraph.from_net(net)
    _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    return [
        (("put" if data.puts else "remove") if isinstance(data, RustworkxReachArcData) else "arc", arc_attrs(data))
        for source, target, data in pydigraph.weighted_edge_list()
        if {pydigraph[source].name, pydigraph[target].name} == {place, "Use"} and data.transition == "Use"
        and data.place == place
    ]


class TestTheReachDrawn:

    @pytest.mark.parametrize("make, function, label", TAKING_ARCS, ids=TAKING_IDS)
    def test_every_arc_that_takes_draws_an_arrow_into_a_cell_for_each_place_it_reaches(self, make, function, label):
        """The arc is drawn as it would be with no reach, with no words and no
        diamond, its tooltip its filter alone; each entry, a place's name that puts
        any number, is an arrow from the transition into its cell on ``Field``,
        writing ``0..any``."""
        first = "size = 0" if label.endswith("with a filter") else None
        declared = drawn_edges(field_with(make(reaches=("Orders In", "Shots Out")), function))
        plain = drawn_arc(field_with(make(), function))
        assert declared[0] == ("arc", plain)
        assert plain.get("tooltip") == first and "label" not in plain
        assert plain.get("arrowhead", "normal") == "normal"
        assert declared[1:] == [
            ("put", {"color": "black", "penwidth": "1", "headlabel": '"0..any"', "headport": "reach0"}),
            ("put", {"color": "black", "penwidth": "1", "headlabel": '"0..any"', "headport": "reach1"}),
        ]

    def test_a_name_is_written_as_it_is(self):
        """A cell's name is escaped for a record, whatever characters it holds."""
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        net = field_with(Arcs.take("unit", "Field", reaches=('Tray "A"', "In\\Out", "{x|y}")), one)
        node_attrs, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), node_attrs, arc_attrs)
        assert '|{<reach0> Tray \\"A\\"|<reach1> In\\\\Out|<reach2> \\{x\\|y\\}}}"' in source

    def test_the_dot_source_carries_the_cells_and_the_arrows(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        net = field_with(Arcs.take("unit", "Field", filter=ANY_SIZE, reaches=(
            "Orders In", Arcs.reach("Shots Out", removes_at_least=1),
        )), one)
        node_attrs, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), node_attrs, arc_attrs)
        assert 'tooltip="size = 0"' in source and "reaches" not in source and "diamond" not in source
        assert "{<reach0> Orders In|<reach1> Shots Out}}" in source and "shape=Mrecord" in source
        assert 'headlabel="0..any", headport=reach0' in source
        assert 'taillabel="1..any", tailport=reach1' in source

    def test_a_port_whose_tokens_carry_nets_holds_the_cells_under_its_name(self):
        """On a subnet place's box, the port's cell holds a cell for each place its
        tokens' nets are reached at, and the arrows end there."""
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

        level = NetOperations.build([Place("Lobby", str, port=True), Place("Field", Net, [unit()], nested=True, port=True)])
        net = NetOperations.build([
            SubnetPlace("Level", level),
            Transition(
                "Use", lambda unit: PassOn(unit),
                inputs=[Arcs.take("unit", Port("Level", "Field"), reaches=[Arcs.reach("Shots Out", removes=1)])],
                outputs=[Arcs.output("unit", Port("Level", "Field"), passes_on="unit")],
            ),
        ], exposed=True)
        node_attrs, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), node_attrs, arc_attrs)
        assert 'label="{Level|{<port0> Lobby\\n0|{<port1> Field\\n1|{<port1reach0> Shots Out}}}}"' in source
        assert "0 -> 1 [color=black, penwidth=1, tailport=port1reach0];" in source

    def test_the_simple_drawing_draws_the_same_cells_and_arrows(self):
        pytest.importorskip("rustworkx")
        from petritype.plotting.rustworkx_graph import RustworkxGraph
        from petritype.plotting.rustworkx_to_graphviz import ArcMarks, NodeLabel
        from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

        net = field_with(Arcs.take("unit", "Field", reaches=(Arcs.reach("Shots Out", removes=1), "Orders In")), one)
        pydigraph = RustworkxGraph.from_net(net)
        reached = NodeLabel.reached_places(pydigraph.nodes())
        assert reached == {"Field": ("Shots Out", "Orders In")}
        field = net.place_named("Field")
        attrs = SimpleGraphvizVisualization.flow_node_attr_fn(field, reached=reached)
        assert attrs["shape"] == "Mrecord" and attrs["label"].endswith("|{<reach0> Shots Out|<reach1> Orders In}}")
        cells = NodeLabel.port_cells(pydigraph.nodes())
        drawn = [
            {**ArcMarks.of_edge(data), **NodeLabel.arc_port(data, cells, reached)}
            for _source, _target, data in pydigraph.weighted_edge_list() if getattr(data, "entry", None) is not None
        ]
        assert drawn == [
            {"color": "black", "penwidth": "1", "tailport": "reach0"},
            {"color": "black", "penwidth": "1", "headlabel": '"0..any"', "headport": "reach1"},
        ]
