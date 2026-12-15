"""Groups (PROTOCOL.md §5.1): a named set of places and transitions of one net, set
in the net's definition with ``group=`` on the node, that only drawings read.

These tests are, in turn: declaring and reading; the order of the groups; a subnet's
own groups and a token's net's; what the build accepts; copies, templates and saving;
a net built twice, with and without groups, stepping the same; the Graphviz frames;
and the example. The protocol runner's topology fields are
``tests/test_runner_groups.py``.
"""

import asyncio
import dataclasses
import datetime
import json
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from petritype.core.events import Landed, Launched, Nested, Port
from petritype.core.net_components import (
    Arcs,
    Firable,
    FiringCounts,
    Net,
    NetOperations,
    Transition,
    Place,
    SubnetPlace,
)
from petritype.core.nested import NestedNets
from petritype.core.serialisation import NetJson, Templates
from firing_helpers import fire_one

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TIE_BREAKS = ("first_declared", "last_declared", "round_robin")


def run(coroutine):
    return asyncio.run(coroutine)


def same(x: int) -> int:
    return x


def grind(grain: int) -> int:
    return grain * 10


def named(grouped: bool):
    """The group a node names when the net is built with groups, else none."""
    return (lambda name: name) if grouped else (lambda name: None)


def mill(grouped: bool = True, tie_break: str = "first_declared") -> Net:
    """A subnet: ``Hopper`` (a port) -Grind-> ``Flour`` (a port), each grain ground
    tenfold; ``Hopper`` and ``Grind`` in the subnet's own group ``Grinding``."""
    g = named(grouped)
    return NetOperations.build([
        Place("Hopper", int, port=True, group=g("Grinding")),
        Place("Flour", int, port=True),
        Transition(
            "Grind", grind, group=g("Grinding"),
            inputs=[Arcs.take("grain", "Hopper")],
            outputs=[Arcs.output("flour", "Flour")],
        ),
    ], tie_break=tie_break, record_events=True, template="Test Groups Mill")


def farm(grouped: bool = True, tie_break: str = "first_declared") -> Net:
    """A farm whose ``Reap`` and ``Glean`` compete for the field, so the tie-break
    decides, with a mill as a subnet place in the group ``Milling``. ``Selling``
    is named first in the list, by a transition, and comes last in the order: the
    places are read before the transitions."""
    g = named(grouped)
    return NetOperations.build([
        Place("Field", int, [1, 2, 3, 4], group=g("Harvest")),
        Place("Barn", int, group=g("Harvest")),
        SubnetPlace("Mill", mill(grouped, tie_break), group=g("Milling")),
        Place("Market", int),
        Transition(
            "Sell", same, group=g("Selling"),
            inputs=[Arcs.take("x", Port("Mill", "Flour"))],
            outputs=[Arcs.output("market", "Market")],
        ),
        Transition(
            "Reap", same, group=g("Harvest"),
            inputs=[Arcs.take("x", "Field")],
            outputs=[Arcs.output("barn", "Barn")],
        ),
        Transition("Glean", same, inputs=[Arcs.take("x", "Field")], outputs=[Arcs.output("market", "Market")]),
        Transition(
            "Cart", same, group=g("Milling"),
            inputs=[Arcs.take("x", "Barn")],
            outputs=[Arcs.output("hopper", Port("Mill", "Hopper"))],
        ),
    ], tie_break=tie_break, record_events=True)


def members(net: Net, group: str) -> list[str]:
    return [node.name for node in (*net.places, *net.transitions) if node.group == group]


# --- declaring and reading -----------------------------------------------------------------------


def test_a_node_names_its_group_and_the_net_lists_its_groups():
    f = farm()
    assert f.groups == ("Harvest", "Milling", "Selling")
    assert members(f, "Harvest") == ["Field", "Barn", "Reap"]
    assert members(f, "Milling") == ["Mill", "Cart"]
    assert members(f, "Selling") == ["Sell"]
    assert f.place_named("Market").group is None, "a place in no group"
    assert f.transition_named("Glean").group is None, "a transition in no group"
    assert [p.name for p in f.places] == ["Field", "Barn", "Mill", "Market"], "declaration order untouched"
    assert [t.name for t in f.transitions] == ["Sell", "Reap", "Glean", "Cart"]


def test_a_group_comes_in_the_order_of_its_first_mention_places_first():
    """``Selling`` is mentioned first in the list given to ``build``, by a
    transition, and comes after the groups of the places, which are read first."""
    assert farm().groups[-1] == "Selling"
    lone = NetOperations.build([
        Place("A", int, group="Second"),
        Place("B", int, group="First"),
        Place("C", int, group="Second"),
    ])
    assert lone.groups == ("Second", "First")


def test_a_net_with_no_groups_lists_none():
    assert farm(grouped=False).groups == ()
    assert farm(grouped=False).subnet("Mill").groups == ()


def test_a_subnet_and_a_tokens_net_have_groups_of_their_own():
    f = farm()
    assert "Grinding" not in f.groups, "the subnet's group is not the outer net's"
    inside = f.subnet("Mill")
    assert inside.groups == ("Grinding",)
    assert members(inside, "Grinding") == ["Hopper", "Grind"]
    assert f.place_named(Port("Mill", "Hopper")).group == "Grinding", "a port's group is its subnet's"
    assert f.place_named("Mill").group == "Milling", "the subnet place is in the outer net's group"
    carrier = NetOperations.build([
        Place("Crates", Net, [mill()], nested=True, group="Storage"),
    ])
    assert carrier.groups == ("Storage",)
    assert carrier.place_named("Crates").tokens[0].groups == ("Grinding",)


# --- what the build accepts --------------------------------------------------------------------


def test_a_group_name_may_hold_any_character_and_a_node_keeps_its_name():
    """No character of a name has a meaning: a name that looks like a path or a
    prefix, or that is one space, is a name like any other. A group may share a
    name with a node. The empty string is no name (``tests/test_empty_names.py``)."""
    odd = NetOperations.build([
        Place("Walk", int, group="Walk"),
        Place("B", int, group="a/b: c|d"),
        Place("C", int, group=" "),
        Transition("T", same, group="Walk", inputs=[Arcs.take("x", "Walk")], outputs=[Arcs.output("b", "B")]),
    ])
    assert odd.groups == ("Walk", "a/b: c|d", " ")
    assert odd.place_named("Walk").name == "Walk"
    with pytest.raises(ValidationError, match="empty string"):
        Place("C", int, group="")


def test_the_group_is_a_string_or_none():
    """The spec's build errors cannot arise here: a node names one group, so it is
    never in two; a group is its name, so two of one name are one group; there are
    no handles to bring from another net; and an outer net has no node for a port,
    whose place in its subnet names a group of the subnet's. What remains is the
    type of the name."""
    with pytest.raises(ValidationError):
        Place("A", int, group=3)
    with pytest.raises(ValidationError):
        Transition("T", same, group=["One", "Two"])
    with pytest.raises(ValidationError):
        SubnetPlace("M", mill(), group=1.5)
    assert Place("A", int).group is None


# --- copies, templates and saving --------------------------------------------------------------


def test_a_copy_carries_the_groups():
    f = farm()
    copy = deepcopy(f)
    assert copy.groups == f.groups and copy.subnet("Mill").groups == ("Grinding",)
    assert members(copy, "Milling") == ["Mill", "Cart"]
    assert NestedNets.duplicate(mill()).groups == ("Grinding",)


def test_a_template_carries_the_groups_and_the_saved_form_never_names_them():
    stamped = Templates.register("Test Groups Mill", lambda: mill())
    try:
        built = stamped()
        NestedNets.put(built, "Hopper", [5])
        restored = NetJson.restore(json.loads(json.dumps(NetJson.save(built))))
        assert restored.groups == ("Grinding",)
        assert members(restored, "Grinding") == ["Hopper", "Grind"]
        assert restored.place_named("Hopper").tokens == [5]
    finally:
        Templates.forget("Test Groups Mill")


def test_a_net_saves_to_the_same_text_with_and_without_groups():
    grouped, plain = farm(), farm(grouped=False)
    assert json.dumps(NetJson.save(grouped)) == json.dumps(NetJson.save(plain))
    assert "Harvest" not in json.dumps(NetJson.save(grouped))
    loaded = NetJson.load_into(farm(), NetJson.save(plain))
    assert loaded.groups == ("Harvest", "Milling", "Selling"), "loading keeps the definition's groups"


# --- groups change nothing about how a net runs ------------------------------------------------


LAUNCH_TIME = datetime.datetime(2026, 12, 8, tzinfo=datetime.timezone.utc)


def normalised(events: list) -> list:
    """Events with what differs between two builds of one net made equal: each
    nested id by the order it first appears, every launch time and every duration."""
    ids: dict[int, int] = {}

    def one(event):
        if isinstance(event, Nested):
            return dataclasses.replace(event, nested_id=ids.setdefault(event.nested_id, len(ids)), event=one(event.event))
        if isinstance(event, Landed):
            return dataclasses.replace(event, duration_ms=0.0)
        if isinstance(event, Launched):
            return dataclasses.replace(event, launched_at=LAUNCH_TIME)
        return event

    return [one(event) for event in events]


def marking(net: Net) -> dict:
    """Every place's tokens and ids, the subnets' at every depth included."""
    out = {}
    for place in net.places:
        if isinstance(place, SubnetPlace):
            out[place.name] = marking(place.subnet)
        else:
            out[place.name] = (list(place.tokens), place.token_ids)
    return out


def counts(net: Net) -> dict:
    """Every transition's counts, by net: the net's own under ``""``, and the
    subnets' at every depth under their places' names."""
    out: dict = {"": FiringCounts.by_transition(net)}
    for place in net.places:
        if isinstance(place, SubnetPlace):
            out[place.name] = counts(place.subnet)
    return out


def journey(net: Net, budget: int = 100) -> tuple:
    """Step until nothing can fire; what fired, the marking, the saved text, the
    counts and the events, each as the net left them."""
    fired = []
    for _ in range(budget):
        what = run(fire_one(net))
        if what is None:
            break
        fired.append(what)
    return (
        fired, marking(net), json.dumps(NetJson.export_marking(net)), counts(net),
        normalised(net.drain_events()),
    )


@pytest.mark.parametrize("tie_break", TIE_BREAKS)
def test_a_net_built_twice_with_and_without_groups_steps_the_same(tie_break):
    grouped = journey(farm(True, tie_break))
    plain = journey(farm(False, tie_break))
    assert grouped[0], "something fired"
    assert grouped == plain
    assert len(set(map(tuple, (journey(farm(True, other))[0] for other in TIE_BREAKS)))) > 1, \
        "the tie-breaks give different schedules, so each is a test of its own"


def test_the_example_steps_the_same_with_its_groups_cleared():
    from examples.groups.hike import build_hike

    def cleared(net: Net) -> Net:
        """The net built again from a copy of its nodes, each built again with no
        group, since a built transition cannot be changed."""
        copy = deepcopy(net)
        plain = NetOperations.build(
            [
                type(node)(**{**{name: getattr(node, name) for name in node.model_fields_set}, "group": None})
                for node in (*copy.places, *copy.transitions)
            ],
            tie_break=copy.tie_break, transition_selector=copy.transition_selector,
            record_events=copy.record_events, params=copy.params, template=copy.template,
            exposed=copy.exposed, real_time_limit=copy.real_time_limit,
        )
        assert plain.groups == () and [node.name for node in (*plain.places, *plain.transitions)] == [
            node.name for node in (*net.places, *net.transitions)
        ]
        return plain

    original = build_hike()
    plain = cleared(original)
    assert journey(original) == journey(plain)


# --- the Graphviz frames -----------------------------------------------------------------------


def drawing(net: Net):
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    pydigraph = RustworkxGraph.from_net(net)
    node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    index = {pydigraph[i].name: i for i in pydigraph.node_indices()}
    return pydigraph, node_attr_fn, edge_attr_fn, index


def frame(position: int, name: str, indices: list[int]) -> str:
    return f'subgraph cluster_{position} {{\nlabel="{name}";\nstyle=dotted;\n' + "".join(f"{i};\n" for i in indices) + "}\n"


def test_a_net_with_no_groups_draws_the_source_it_drew_before():
    from examples.subnet_places.levels import levels
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    for net in (farm(grouped=False), levels()):
        pydigraph, node_attr_fn, edge_attr_fn, _ = drawing(net)
        assert RustworkxToGraphviz.group_frames(pydigraph) == []
        assert RustworkxToGraphviz.dot_source(pydigraph, node_attr_fn, edge_attr_fn) == \
            pydigraph.to_dot(node_attr_fn, edge_attr_fn)


def test_each_group_is_a_dotted_frame_with_its_name_in_order_holding_its_members():
    """Dotted, so that a frame is not taken for the longer dashes of an exposed net's
    places."""
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    f = farm()
    pydigraph, node_attr_fn, edge_attr_fn, index = drawing(f)
    source = RustworkxToGraphviz.dot_source(pydigraph, node_attr_fn, edge_attr_fn)
    plain = pydigraph.to_dot(node_attr_fn, edge_attr_fn)
    frames = (
        frame(0, "Harvest", [index["Field"], index["Barn"], index["Reap"]])
        + frame(1, "Milling", [index["Mill"], index["Cart"]])
        + frame(2, "Selling", [index["Sell"]])
    )
    assert source == plain.rstrip()[:-1] + frames + "}\n", "the frames, in order, before the closing brace"
    assert "Market" in plain and index["Market"] not in [i for _, m in RustworkxToGraphviz.group_frames(pydigraph) for i in m]


def test_a_subnet_place_in_a_group_is_drawn_in_its_frame_and_the_subnet_draws_its_own():
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    f = farm()
    pydigraph, _, _, index = drawing(f)
    assert ("Milling", [index["Mill"], index["Cart"]]) in RustworkxToGraphviz.group_frames(pydigraph)
    inside, _, _, inner = drawing(f.subnet("Mill"))
    assert RustworkxToGraphviz.group_frames(inside) == [("Grinding", [inner["Hopper"], inner["Grind"]])]


def test_a_port_in_a_group_has_one_dotted_ring_inside_the_dotted_frame():
    """The mill's own drawing: ``Hopper``, a port in the group ``Grinding``, is drawn
    as every port is, one dotted ring and no second one, and the
    frame around it is dotted as every frame is; neither changes the other."""
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    inside, node_attr_fn, edge_attr_fn, inner = drawing(farm().subnet("Mill"))
    source = RustworkxToGraphviz.dot_source(inside, node_attr_fn, edge_attr_fn)
    assert frame(0, "Grinding", [inner["Hopper"], inner["Grind"]]) in source
    assert "peripheries" not in source
    for port in ("Hopper", "Flour"):
        assert node_attr_fn(inside[inner[port]])["style"] == '"filled,dotted"'


def test_a_frame_title_draws_any_name_as_it_is():
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz
    assert NodeLabel.quoted_text('a "b" \\ c\nd {e|f}') == 'a \\"b\\" \\\\ c\\nd {e|f}'
    odd = NetOperations.build([Place("A", int, group='say "hi" \\o/')])
    pydigraph, _, _, _ = drawing(odd)
    assert 'label="say \\"hi\\" \\\\o/";' in RustworkxToGraphviz.dot_source(pydigraph)


@pytest.mark.skipif(shutil.which("dot") is None, reason="needs the Graphviz dot program")
def test_graphviz_puts_each_member_inside_its_frame():
    """Read back from Graphviz itself: each cluster is dotted, titled with its
    group's name, and holds exactly its members; the nodes in no group stand
    outside every frame."""
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization
    f = farm()
    pydigraph, node_attr_fn, edge_attr_fn, index = drawing(f)
    source = RustworkxToGraphviz.dot_source(pydigraph, node_attr_fn, edge_attr_fn)
    laid_out = json.loads(subprocess.run(["dot", "-Tjson"], input=source.encode(), capture_output=True, check=True).stdout)
    objects = laid_out["objects"]
    names = {obj["_gvid"]: obj["name"] for obj in objects if "nodes" not in obj}
    clusters = {
        obj["label"]: sorted(int(names[gvid]) for gvid in obj["nodes"])
        for obj in objects if obj.get("name", "").startswith("cluster_")
    }
    assert clusters == {
        "Harvest": sorted([index["Field"], index["Barn"], index["Reap"]]),
        "Milling": sorted([index["Mill"], index["Cart"]]),
        "Selling": [index["Sell"]],
    }
    assert all(obj["style"] == "dotted" for obj in objects if obj.get("name", "").startswith("cluster_"))
    image = RustworkxToGraphviz.draw(pydigraph, node_attr_fn, edge_attr_fn)
    assert image.width > 0 and image.height > 0
    assert SimpleGraphvizVisualization.graph(pydigraph).width > 0


# --- the example -------------------------------------------------------------------------------


def test_the_hike_example_runs_its_own_day():
    from examples.groups.hike import Energy, build_hike, day
    net = build_hike()
    assert net.groups == ("Walk", "Eat", "Rest")
    assert net.place_named("Energy").group is None, "the shared place is in no group"
    assert run(day(net)) == ["Walk", "Eat", "Walk", "Walk", "Rest", "Rest", "Walk"]
    assert {place.name: place.tokens for place in net.places} == {
        "Energy": [Energy(level=0)],
        "Trail": [],
        "Walked": ["Leg 1", "Leg 2", "Leg 3", "Leg 4"],
        "Pack": [],
        "Eaten": ["Apple"],
        "Benches": [],
        "Rested At": ["Bench 1", "Bench 2"],
    }


@pytest.mark.parametrize("tie_break", TIE_BREAKS)
def test_the_hike_goes_the_same_way_under_every_tie_break(tie_break):
    """A tie-break is fixed when a net is built: the hike is built
    again from its nodes with each."""
    from examples.groups.hike import build_hike, day
    hike = build_hike()
    net = NetOperations.build(
        [*(deepcopy(place) for place in hike.places), *hike.transitions], tie_break=tie_break,
        record_events=hike.record_events,
    )
    assert net.tie_break == tie_break
    assert run(day(net)) == [name for name, _changed in HIKE_RUN], "the stated run, by the engine's own stepping"


# The one stated run the Python and Rust hikes are both held to: the
# transition fired, by name, and the marking after it. At each marking exactly one
# transition is enabled, so the run needs no seed, selector or tie-break.
HIKE_START = {
    "Energy": [3], "Trail": ["Leg 1", "Leg 2", "Leg 3", "Leg 4"], "Walked": [],
    "Pack": ["Apple"], "Eaten": [], "Benches": ["Bench 1", "Bench 2"], "Rested At": [],
}
HIKE_RUN = (
    ("Walk", {"Energy": [1], "Trail": ["Leg 2", "Leg 3", "Leg 4"], "Walked": ["Leg 1"]}),
    ("Eat", {"Energy": [4], "Pack": [], "Eaten": ["Apple"]}),
    ("Walk", {"Energy": [2], "Trail": ["Leg 3", "Leg 4"], "Walked": ["Leg 1", "Leg 2"]}),
    ("Walk", {"Energy": [0], "Trail": ["Leg 4"], "Walked": ["Leg 1", "Leg 2", "Leg 3"]}),
    ("Rest", {"Energy": [1], "Benches": ["Bench 2"], "Rested At": ["Bench 1"]}),
    ("Rest", {"Energy": [2], "Benches": [], "Rested At": ["Bench 1", "Bench 2"]}),
    ("Walk", {"Energy": [0], "Trail": [], "Walked": ["Leg 1", "Leg 2", "Leg 3", "Leg 4"]}),
)


def test_the_hike_follows_its_stated_run():
    """Each transition of the stated run, fired by name, is the only one enabled, and
    leaves the stated marking; the leg, snack or bench it moves keeps its id, and the
    energy it puts back is a new token. Then nothing is enabled."""
    from examples.groups.hike import Energy, build_hike
    net = build_hike()

    def marking() -> dict:
        return {
            place.name: [token.level for token in place.tokens] if place.name == "Energy" else list(place.tokens)
            for place in net.places
        }

    def ids() -> dict:
        return {place.name: dict(zip(map(str, place.tokens), place.token_ids)) for place in net.places}

    assert marking() == HIKE_START
    expected = dict(HIKE_START)
    for name, changed in HIKE_RUN:
        before = ids()
        newest = max(token_id for place in net.places for token_id in place.token_ids)
        offered = [transition.name for transition in Firable.offer(net).offered]
        assert offered == [name], f"{name} is the one transition that can fire"
        assert run(fire_one(net)) == name
        expected.update(changed)
        assert marking() == expected, f"the marking after {name}"
        (moved_from, moved_to), = [
            (place, to) for place, to in (("Trail", "Walked"), ("Pack", "Eaten"), ("Benches", "Rested At"))
            if place in changed
        ]
        moved = changed[moved_to][-1]
        assert ids()[moved_to][moved] == before[moved_from][moved], f"{moved} keeps its id"
        assert net.place_named("Energy").token_ids[0] > newest, "the energy put back is a new token"
    assert run(fire_one(net)) is None, "nothing is enabled at the end"
    assert net.place_named("Energy").tokens == [Energy(level=0)]

