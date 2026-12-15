"""``petritype.plotting``: the labels the drawings give places and transitions.

A place's label names its type as ``TypeNames`` spells it (``int | str``,
``int | None``, ``Literal['ok']``) and a transition's names its callable, a
partial and a callable instance included. Quotes and backslashes in a name or a
token are escaped, so a label cannot inject Graphviz attributes; Graphviz's own
``dot`` parses the result. The callables drawn are ``test_type_names``'s samples.
"""

from __future__ import annotations

import asyncio
import functools
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal, Optional, Union

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from petritype.core.net_components import (  # noqa: E402
    Key,
    Arcs,
    NetOperations,
    Transition,
    Place,
)
from petritype.core.filters import Filters  # noqa: E402
from petritype.core.results import Results  # noqa: E402
from firing_helpers import fire_and_land
from tests.test_type_names import CallableProcessor, add_offset, top_level_step  # noqa: E402


# --- rustworkx_to_graphviz: NodeLabel ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("place_type", "expected"),
    [
        (int | str, "int | str"),
        (Optional[int], "int | None"),
        (Union[int, str], "int | str"),
        (list[int], "list[int]"),
        (Any, "Any"),
        (Literal["ok"], "Literal['ok']"),
    ],
)
def test_default_place_renders_complex_types(place_type, expected):
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel

    place = Place("Inbox", place_type, tokens=[])
    assert NodeLabel.default_place(place).splitlines()[:2] == ["Inbox", f"({expected})"]
    filtered = NodeLabel.default_place(place, filter=Filters.function(lambda token: True, name="every"))
    assert filtered.splitlines()[:2] == ["Inbox", f"({expected}) 0 / 0"]


def test_default_transition_renders_partials_and_callable_instances():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel

    partial_node = Transition("Add", functools.partial(add_offset, 10))
    callable_node = Transition("Run", CallableProcessor())
    method_node = Transition("Method", CallableProcessor().process)

    assert NodeLabel.default_transition(partial_node) == "Add\n(partial(add_offset))"
    assert NodeLabel.default_transition(callable_node) == "Run\n(CallableProcessor)"
    assert NodeLabel.default_transition(method_node) == "Method\n(CallableProcessor.process)"


def test_default_place_and_transition_escape_quotes_and_backslashes():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel

    place = Place(
        'Place "A" \\ raw',
        str,
        tokens=['say "hi"', "path\\to\\file", 'inject", fillcolor="red', "trailing\\"],
    )
    label = NodeLabel.default_place(place)
    assert label.splitlines() == [
        'Place \\"A\\" \\\\ raw',
        "(str)",
        'say \\"hi\\"',
        "path\\\\to\\\\file",
        'inject\\", fillcolor=\\"red',
        "trailing\\\\",
    ]

    transition = Transition('Step "1" \\ "x", shape="diamond', top_level_step)
    t_label = NodeLabel.default_transition(transition)
    assert t_label == 'Step \\"1\\" \\\\ \\"x\\", shape=\\"diamond\n(top_level_step)'


def test_default_place_preserves_plain_multiline_format():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel

    place = Place("Queue", int, tokens=[1, 2])
    assert NodeLabel.default_place(place) == "Queue\n(int)\n1\n2"


# --- simple_graphviz: SimpleGraphvizVisualization ----------------------------------------------------------


def test_simple_graphviz_labels_handle_complex_types_callables_and_escaping():
    pytest.importorskip("rustworkx")
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    place = Place('In "box" \\', int | str, tokens=['a"b', "c\\d", 42])
    assert SimpleGraphvizVisualization.place_node_label(place).splitlines() == [
        'In \\"box\\" \\\\',
        "(int | str)",
        'a\\"b',
        "c\\\\d",
        "42",
    ]

    optional_place = Place("Opt", Optional[int], tokens=[None])
    assert SimpleGraphvizVisualization.place_node_label(optional_place).splitlines()[:2] == [
        "Opt",
        "(int | None)",
    ]

    any_place = Place("AnyPlace", Any, tokens=[])
    assert SimpleGraphvizVisualization.place_node_label(any_place).splitlines()[:2] == [
        "AnyPlace",
        "(Any)",
    ]

    partial_transition = Transition('T "1" \\', functools.partial(add_offset, 5))
    assert SimpleGraphvizVisualization.transition_node_label(partial_transition) == (
        'T \\"1\\" \\\\\n(partial(add_offset))'
    )

    callable_transition = Transition("T2", CallableProcessor())
    assert SimpleGraphvizVisualization.transition_node_label(callable_transition) == "T2\n(CallableProcessor)"

    # flow_node_attr_fn delegates cleanly without raising
    assert SimpleGraphvizVisualization.flow_node_attr_fn(place)["label"].startswith('In \\"box\\" \\\\\n(int | str)')
    assert SimpleGraphvizVisualization.flow_node_attr_fn(callable_transition)["label"] == "T2\n(CallableProcessor)"


# --- the labels through Graphviz's own parser ---------------------------------------------------------------


@pytest.mark.skipif(shutil.which("dot") is None, reason="needs the Graphviz dot program")
def test_graphviz_parses_tricky_types_callables_and_escaped_labels():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    net = NetOperations.build([
        Place(
            'Input "1" \\',
            int | str,
            tokens=['hello "world"', 'inject", shape="diamond', "end\\"],
        ),
        # A partial and a callable object show no return annotation, so their arcs into a place
        # that admits None may carry none (NetCheck.ensure_none_token_is_annotated).
        Place("Out", Optional[list[int | str]], tokens=[]),
        Transition(
            'Work "A" \\, fillcolor="red', functools.partial(add_offset, 1),
            inputs=[Arcs.take("value", 'Input "1" \\')],
            outputs=[Arcs.output("out", "Out", at_least=0, at_most=1)],
        ),
        Transition(
            "Work B", CallableProcessor(),
            inputs=[Arcs.take("x", 'Input "1" \\')],
            outputs=[Arcs.output("out", "Out", at_least=0, at_most=1)],
        ),
    ])
    pydigraph = RustworkxGraph.from_net(net)
    node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    source = RustworkxToGraphviz.dot_source(pydigraph, node_attr_fn, edge_attr_fn)

    result = subprocess.run(["dot", "-Tjson"], input=source.encode("utf-8"), capture_output=True, check=True)
    objects = json.loads(result.stdout)["objects"]
    assert len(objects) == 4
    # Confirm no attribute injection occurred: shapes remain oval/box and fillcolors remain deepskyblue/lightgreen.
    assert {obj["shape"] for obj in objects} == {"oval", "box"}
    assert {obj["fillcolor"] for obj in objects} == {"deepskyblue", "lightgreen"}
    labels = [obj["label"] for obj in objects]
    assert any("(int | str)" in lbl and 'hello "world"' in lbl for lbl in labels)
    assert any("(list[int | str] | None)" in lbl for lbl in labels)
    assert any("(partial(add_offset))" in lbl for lbl in labels)
    assert any("(CallableProcessor)" in lbl for lbl in labels)

    # Also verify SimpleGraphvizVisualization.graph renders cleanly end-to-end.
    image = SimpleGraphvizVisualization.graph(pydigraph)
    assert image.width > 0 and image.height > 0


# --- tab, carriage return and NUL ---------------------------------------------------------------------------


ODD = {"tab": "\t", "carriage return": "\r", "carriage return and line feed": "\r\n", "NUL": "\0"}
DRAWN = {"tab": "    ", "carriage return": "\n", "carriage return and line feed": "\n", "NUL": ""}


def odd_net(odd: str):
    """Every kind of name a drawing writes holding ``odd``: a place, its token and
    its group, a transition, a subnet place, its port and its template, and a
    keyed arc's filter and ``reaches``."""
    from petritype.core.events import Port
    from petritype.core.net_components import SubnetPlace

    inner = NetOperations.build([
        Place(f"In{odd}", str, port=True), Place("Out", str, port=True),
    ], template=f"Odd{odd}Template")
    return NetOperations.build([
        Place(f"A{odd}B", int | str, [f"to{odd}ken"], group=f"G{odd}", keys={f"k{odd}": Key(lambda token: token, kind=str)}),
        SubnetPlace(f"S{odd}", inner),
        Transition(
            f"T{odd}", top_level_step,
            inputs=[Arcs.take("x", f"A{odd}B", filter=Filters.equal(f"k{odd}", f"v{odd}"))],
            outputs=[Arcs.output("in", Port(f"S{odd}", f"In{odd}"))],
        ),
    ], exposed=True)


@pytest.mark.parametrize("odd", ODD.values(), ids=ODD)
def test_the_labels_make_a_tab_a_carriage_return_and_a_nul_drawable(odd):
    """A tab becomes four spaces, a carriage return a line break (with its line
    feed, one), and a NUL is left out, in every label: Graphviz draws the first two
    in ways of its own, and ``dot`` failed on the third. The names in the net are
    untouched."""
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz

    drawn = DRAWN[next(name for name, value in ODD.items() if value == odd)]
    assert NodeLabel.drawable(f"a{odd}b") == f"a{drawn}b"
    assert NodeLabel.escape_quoted(f'"{odd}"') == f'\\"{drawn}\\"'
    assert NodeLabel.record_text(f"{{{odd}}}") == "\\{" + drawn.replace("\n", "\\n") + "\\}"
    assert NodeLabel.quoted_text(f"x{odd}") == "x" + drawn.replace("\n", "\\n")
    net = odd_net(odd)
    pydigraph = RustworkxGraph.from_net(net)
    node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    source = RustworkxToGraphviz.dot_source(pydigraph, node_attr_fn, edge_attr_fn)
    assert not {"\t", "\r", "\0"} & set(source)
    assert net.places[0].name == f"A{odd}B" and net.places[0].tokens == [f"to{odd}ken"]
    assert net.groups == (f"G{odd}",)


@pytest.mark.skipif(shutil.which("dot") is None, reason="needs the Graphviz dot program")
@pytest.mark.parametrize("odd", ODD.values(), ids=ODD)
def test_graphviz_draws_a_net_whose_names_hold_them(odd):
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    net = odd_net(odd)
    pydigraph = RustworkxGraph.from_net(net)
    node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    source = RustworkxToGraphviz.dot_source(pydigraph, node_attr_fn, edge_attr_fn)
    result = subprocess.run(["dot", "-Tjson"], input=source.encode("utf-8"), capture_output=True)
    assert result.returncode == 0, result.stderr.decode()
    labels = [obj.get("label", "") for obj in json.loads(result.stdout)["objects"]]
    drawn = DRAWN[next(name for name, value in ODD.items() if value == odd)]
    assert f"A{drawn}B\n(int | str)\nto{drawn}ken" in labels, "the place, a quoted label with its line breaks"
    assert "G" + drawn.replace("\n", "\\n") in labels, "the group's frame, a title with Graphviz's line break"
    image = SimpleGraphvizVisualization.graph(pydigraph)
    assert image.width > 0 and image.height > 0


# --- an exposed net's places, and the groups' frames ---------------------------------------------------------


def upper(x: str) -> str:
    return x.upper()


def depot(exposed: bool, inner_exposed: bool = False):
    """``Inbox``, a port, and ``Sorted``, in the group ``Sorting``, ``Sort`` between
    them; a subnet place ``Locker`` and a place ``Carts`` whose token is a net, each
    net ``inner_exposed`` or not; the whole declared ``exposed`` or not."""
    from petritype.core.net_components import Net, SubnetPlace

    def inner():
        return NetOperations.build([
            Place("Slot", str, port=True), Place("Kept", str),
        ], exposed=inner_exposed)

    return NetOperations.build([
        Place("Inbox", str, ["parcel"], port=True),
        Place("Sorted", str, group="Sorting"),
        SubnetPlace("Locker", inner()),
        Place("Carts", Net, [inner()], nested=True),
        Transition(
            "Sort", upper, group="Sorting",
            inputs=[Arcs.take("x", "Inbox")],
            outputs=[Arcs.output("sorted", "Sorted")],
        ),
    ], exposed=exposed)


DASHED = '"filled,dashed"'
DOTTED = '"filled,dotted"'


@pytest.mark.parametrize("exposed", [True, False], ids=["exposed", "encapsulated"])
def test_a_port_is_dotted_and_an_exposed_nets_other_places_are_dashed(exposed):
    """A port has ``dotted`` added to its style, one ring and no ``peripheries``,
    in an encapsulated net and an exposed one alike, and never ``dashed`` beside it; every
    other ordinary place of a net declared exposed has ``dashed`` added. A subnet
    place's box, a transition and every other place of an encapsulated net are drawn as
    before, and every place stays filled."""
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    net = depot(exposed)
    node_attrs, _ = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    place = DASHED if exposed else "filled"
    inbox, sorted_ = node_attrs(net.place_named("Inbox")), node_attrs(net.place_named("Sorted"))
    assert (inbox["style"], inbox["fillcolor"]) == (DOTTED, "deepskyblue") and "peripheries" not in inbox
    assert "dashed" not in inbox["style"], "the port's mark wins"
    assert (sorted_["style"], sorted_["fillcolor"]) == (place, "deepskyblue") and "peripheries" not in sorted_
    assert node_attrs(net.place_named("Carts"))["style"] == place
    assert node_attrs(net.place_named("Locker"))["style"] == "filled", "a subnet place's box is unchanged"
    assert node_attrs(net.transition_named("Sort"))["style"] == "filled"


def test_the_outline_of_the_last_firing_keeps_the_dots_and_the_dashes():
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    net = depot(exposed=True)
    asyncio.run(fire_and_land(net, times=1))
    node_attrs, _ = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    inbox, sorted_ = node_attrs(net.place_named("Inbox")), node_attrs(net.place_named("Sorted"))
    assert (inbox["style"], inbox["color"], inbox["penwidth"]) == (DOTTED, "magenta", "2")
    assert (sorted_["style"], sorted_["color"], sorted_["penwidth"]) == (DASHED, "magenta", "2")


# --- the outline of the last landing --------------------------------------------------------------------------


def small_or_large(x: int) -> Results:
    return Results(small=x) if x < 10 else Results(large=x)


def sorter(numbers: list[int]):
    """``Sort`` takes a number from ``In`` and puts it to ``Small`` or to ``Large``,
    never to both; ``Spare`` is on no arc of it."""
    return NetOperations.build([
        Place("In", int, numbers), Place("Small", int), Place("Large", int), Place("Spare", int, [0]),
        Transition(
            "Sort", small_or_large,
            inputs=[Arcs.take("x", "In")],
            outputs=[Arcs.output("small", "Small", at_least=0, at_most=1),
                     Arcs.output("large", "Large", at_least=0, at_most=1)],
        ),
    ])


def outlined(net) -> tuple[set[str], set[tuple[str, str]]]:
    """The places and transitions the drawing of ``net`` outlines in magenta, by name,
    and its arcs it draws magenta, each as its transition and its place."""
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    node_attrs, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    nodes = {node.name for node in (*net.places, *net.transitions) if node_attrs(node)["color"] == "magenta"}
    arcs = {
        (data.transition, data.arc.place)
        for _source, _target, data in RustworkxGraph.from_net(net).weighted_edge_list()
        if "magenta" in str(arc_attrs(data)["color"])
    }
    return nodes, arcs


async def step_and_land(net) -> None:
    await NetOperations.step(net, wait=True)


async def run_to_rest(net, mode) -> None:
    from petritype.runtime import RunContext, Runner

    await Runner.run(RunContext(net=net, mode=mode))


def the_ways_to_land():
    from petritype.runtime import ExecutionMode

    return {
        "fire": lambda net: fire_and_land(net, times=None),
        "step": step_and_land,
        "sequential run": lambda net: run_to_rest(net, ExecutionMode.SEQUENTIAL),
        "concurrent run": lambda net: run_to_rest(net, ExecutionMode.CONCURRENT),
    }


@pytest.mark.parametrize("way", the_ways_to_land().keys())
def test_the_drawing_outlines_the_last_landed_transition_and_the_places_of_its_arcs(way):
    """However a firing lands, the drawing outlines the transition ``last_landed``
    names and the place of each of its arcs, with the arcs: every output place,
    ``Large`` too, which this firing did not put to. Nothing is outlined before a
    landing."""
    pytest.importorskip("rustworkx")
    net = sorter([3])
    assert outlined(net) == (set(), set())
    asyncio.run(the_ways_to_land()[way](net))
    assert net.place_named("Small").tokens == [3] and net.place_named("Large").tokens == []
    assert net.last_landed == "Sort"
    assert outlined(net) == (
        {"Sort", "In", "Small", "Large"},
        {("Sort", "In"), ("Sort", "Small"), ("Sort", "Large")},
    )


def test_a_firing_in_a_net_inside_is_outlined_in_that_nets_drawing_alone():
    pytest.importorskip("rustworkx")
    from petritype.core.net_components import Net

    outer = NetOperations.build([Place("Yard", Net, [sorter([30])], nested=True)])
    asyncio.run(fire_and_land(outer, times=None))
    inner = outer.place_named("Yard").tokens[0]
    assert (outer.last_landed, inner.last_landed) == (None, "Sort")
    assert outlined(outer) == (set(), set())
    assert outlined(inner) == ({"Sort", "In", "Small", "Large"}, {("Sort", "In"), ("Sort", "Small"), ("Sort", "Large")})


@pytest.mark.parametrize("inner_exposed", [True, False], ids=["exposed", "encapsulated"])
def test_a_subnet_and_a_net_a_token_carries_are_drawn_by_whether_each_is_exposed(inner_exposed):
    """Whichever net is drawn: a subnet or a token's net is dashed when it is exposed
    itself, whether or not the net around it is, and its port is dotted either way."""
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    net = depot(exposed=not inner_exposed, inner_exposed=inner_exposed)
    place = DASHED if inner_exposed else "filled"
    for inner in (net.subnet("Locker"), net.place("Carts").tokens[0]):
        node_attrs, _ = RustworkxToGraphviz.activation_coloured_attr_functions(inner)
        assert [node_attrs(p)["style"] for p in inner.places] == [DOTTED, place], "Slot, the port, and Kept"
        assert RustworkxGraph.is_exposed(RustworkxGraph.from_net(inner)) is inner_exposed
        slot = SimpleGraphvizVisualization.flow_node_attr_fn(inner.place_named("Slot"), exposed=inner_exposed)
        assert slot["style"] == DOTTED and "peripheries" not in slot
        assert SimpleGraphvizVisualization.flow_node_attr_fn(inner.place_named("Kept"), exposed=inner_exposed)["style"] == place


def test_the_simple_drawing_reads_whether_the_net_is_exposed_off_the_rustworkx_graph():
    pytest.importorskip("rustworkx")
    from rustworkx import PyDiGraph

    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    assert RustworkxGraph.is_exposed(RustworkxGraph.from_net(depot(exposed=True)))
    assert not RustworkxGraph.is_exposed(RustworkxGraph.from_net(depot(exposed=False)))
    assert not RustworkxGraph.is_exposed(PyDiGraph()), "a net built otherwise is drawn as an encapsulated net"
    sorted_, inbox = depot(exposed=True).place_named("Sorted"), depot(exposed=True).place_named("Inbox")
    assert SimpleGraphvizVisualization.flow_node_attr_fn(sorted_)["style"] == "filled", "encapsulated unless told"
    assert SimpleGraphvizVisualization.flow_node_attr_fn(sorted_, exposed=True)["style"] == DASHED
    assert SimpleGraphvizVisualization.flow_node_attr_fn(inbox)["style"] == DOTTED
    assert SimpleGraphvizVisualization.flow_node_attr_fn(inbox, exposed=True)["style"] == DOTTED


def test_a_style_of_your_own_joins_the_dots_and_the_dashes():
    """``NodeLabel.add_style`` adds a keyword to a style, quoted once it holds two,
    since rustworkx writes the value as given; a keyword already there is kept once."""
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel

    assert NodeLabel.add_style({}, "dashed") == {"style": "dashed"}
    assert NodeLabel.add_style({"style": "filled"}, "dashed") == {"style": DASHED}
    assert NodeLabel.add_style({"style": "filled"}, "dotted") == {"style": DOTTED}
    assert NodeLabel.add_style({"style": DASHED}, "bold") == {"style": '"filled,dashed,bold"'}
    assert NodeLabel.add_style({"style": DOTTED}, "bold") == {"style": '"filled,dotted,bold"'}
    assert NodeLabel.add_style({"style": DASHED}, "dashed") == {"style": DASHED}
    assert NodeLabel.add_style({"style": '"filled, bold"'}, "dashed") == {"style": '"filled,bold,dashed"'}


def svg_node(svg: str, first_line: str) -> str:
    """The SVG group Graphviz draws for the node whose label's first line is
    ``first_line``: its outline, one ``<ellipse>`` per ring, and its text."""
    groups = [group.split("</g>")[0] for group in svg.split('<g id="node')[1:]]
    found = [group for group in groups if f">{first_line}</text>" in group]
    assert len(found) == 1, f"one node drawn for {first_line}"
    return found[0]


@pytest.mark.skipif(shutil.which("dot") is None, reason="needs the Graphviz dot program")
def test_graphviz_reads_dotted_ports_dashed_places_and_dotted_frames():
    """Read back from Graphviz itself: an exposed net's port is filled and dotted,
    Graphviz's 1,5 pattern, with one ring; its other places are filled and dashed,
    the 5,2 pattern; and a group's frame is dotted, the shorter of Graphviz's two
    patterns, so it is not taken for an exposed net's place."""
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    net = depot(exposed=True)
    pydigraph = RustworkxGraph.from_net(net)
    node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(net)

    def bold(node):
        return NodeLabel.add_style(node_attr_fn(node), "bold")

    for attrs, bolded in ((node_attr_fn, ""), (bold, ",bold")):
        source = RustworkxToGraphviz.dot_source(pydigraph, attrs, edge_attr_fn)
        objects = json.loads(subprocess.run(["dot", "-Tjson"], input=source.encode(), capture_output=True, check=True).stdout)["objects"]
        styles = {obj["label"].split("\n")[0].split("|")[0].strip("{"): obj["style"] for obj in objects if "style" in obj}
        assert styles["Sorting"] == "dotted"
        assert styles["Inbox"] == "filled,dotted" + bolded
        assert styles["Sorted"] == styles["Carts"] == "filled,dashed" + bolded
        assert styles["Locker"] == "filled" + bolded
    svg = subprocess.run(["dot", "-Tsvg"], input=source.encode(), capture_output=True, check=True).stdout.decode()
    inbox = svg_node(svg, "Inbox")
    assert inbox.count("<ellipse") == 1 and 'stroke-dasharray="1,5"' in inbox, "the port: one dotted ring"
    for place in ("Sorted", "Carts"):
        drawn = svg_node(svg, place)
        assert drawn.count("<ellipse") == 1 and 'stroke-dasharray="5,2"' in drawn
    assert svg.count('stroke-dasharray="5,2"') == 2, "Sorted and Carts"
    assert svg.count('stroke-dasharray="1,5"') == 2, "Inbox and the frame"
    assert SimpleGraphvizVisualization.graph(pydigraph).width > 0


@pytest.mark.skipif(shutil.which("dot") is None, reason="needs the Graphviz dot program")
def test_graphviz_draws_an_encapsulated_nets_port_with_one_dotted_ring():
    """Read back from Graphviz itself: an encapsulated net's port is one ring, dotted, where
    it had a second ring; its other places are one plain ring, dashed nowhere."""
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz

    net = depot(exposed=False)
    node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), node_attr_fn, edge_attr_fn)
    assert "peripheries" not in source
    svg = subprocess.run(["dot", "-Tsvg"], input=source.encode(), capture_output=True, check=True).stdout.decode()
    inbox = svg_node(svg, "Inbox")
    assert inbox.count("<ellipse") == 1 and 'stroke-dasharray="1,5"' in inbox, "the port: one dotted ring"
    for place in ("Sorted", "Carts"):
        drawn = svg_node(svg, place)
        assert drawn.count("<ellipse") == 1 and "stroke-dasharray" not in drawn
    assert 'stroke-dasharray="5,2"' not in svg


@pytest.mark.skipif(shutil.which("dot") is None, reason="needs the Graphviz dot program")
def test_the_animation_fires_the_nets_choice_one_at_a_time_until_nothing_fires():
    """``animate_execution_generator`` fires and lands (``NetOperations.fire``), up to
    ``max_transitions_per_step`` a step, and stops after a step that fired nothing."""
    pytest.importorskip("rustworkx")
    from petritype.plotting.rustworkx_graph import RustworkxGraph
    from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

    net = NetOperations.build([
        Place("In", int, [1, 2, 3]), Place("Out", int),
        Transition("Double", lambda x: x * 2, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])

    async def animate() -> list[int]:
        steps = SimpleGraphvizVisualization.animate_execution_generator(
            net, RustworkxGraph.from_net(net), max_transitions_per_step=2, verbose=False,
        )
        return [fired async for _step, _diagram, fired in steps]

    assert asyncio.run(animate()) == [2, 1, 0]
    assert net.place_named("Out").tokens == [2, 4, 6]
