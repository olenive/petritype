"""A binding function is drawn (``binding_function_rules`` 29; ``rules/enabling.md``
and ``rules/arcs.md``, Drawn): a row in its transition's box, above the guard,
names it, ``binding heaviest_two`` for a designer's, ``binding declaration order``,
``binding even shares`` or ``binding parcels as much as fits, at least 1, up to 4``,
a bound that is a net parameter in angle brackets, ``up to <load>``; and each arc it
decides writes ``chosen`` at its place end, on a line above any number, as
``cancels reserved`` is written. The row and the mark each have a tooltip line."""

import json
import shutil
import subprocess
from typing import Optional

import pytest

from petritype import (
    Arcs, BindingFunction, BindingFunctions, Candidates, ExternalState, Filters, Guards, Net, NetOperations,
    Parameter, Place, Placement, Placements, Transition,
)

pytest.importorskip("rustworkx")

from petritype.plotting.rustworkx_graph import RustworkxGraph, RustworkxInputArcData  # noqa: E402
from petritype.plotting.rustworkx_to_graphviz import ArcMarks, NodeLabel, RustworkxToGraphviz  # noqa: E402
from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization  # noqa: E402


def heaviest_two(parcels: Candidates[int], pallet: int) -> Optional[dict[str, list[int]]]:
    return {"parcels": sorted(parcels, key=lambda weight: -weight)[:2]}


def load(parcels: list[int], spare: list[int], pallet: int) -> int:
    return sum(parcels)


def fits(parcels: list[int], pallet: int) -> bool:
    return sum(parcels) <= pallet


def loading(binding: Optional[BindingFunction], **declared) -> Transition:
    """``Load`` takes two parcels from ``Shelf``, every spare from ``Spares`` and a
    pallet, with a guard, and ``binding`` as its binding function."""
    return Transition(
        "Load", load, binding_function=binding,
        inputs=[Arcs.take("parcels", "Shelf", list_of=2), Arcs.take("spare", "Spares", list_of="all"),
                Arcs.take("pallet", "Pallets")],
        outputs=[Arcs.output("loaded", "Loaded")], **declared,
    )


def rows(transition: Transition) -> list[str]:
    return [row for row, _what in NodeLabel.transition_rows(transition)]


ROW = "binding function, which says what a firing takes from each arc marked chosen"


class TestTheRow:
    @pytest.mark.parametrize("binding, row", [
        (BindingFunctions.function(heaviest_two), "binding heaviest_two"),
        (BindingFunctions.function(heaviest_two, name="pick"), "binding pick"),
        (BindingFunctions.declaration_order(), "binding declaration order"),
        (BindingFunctions.declaration_order("spare"), "binding declaration order"),
        (BindingFunctions.even_shares("spare"), "binding even shares"),
        (BindingFunctions.as_much_as_fits("spare"), "binding spare as much as fits"),
        (BindingFunctions.as_much_as_fits("spare", least=0), "binding spare as much as fits, at least 0"),
        (BindingFunctions.as_much_as_fits("spare", most=4), "binding spare as much as fits, up to 4"),
        (BindingFunctions.as_much_as_fits("spare", least=1, most=4), "binding spare as much as fits, at least 1, up to 4"),
        (BindingFunctions.as_much_as_fits("spare", least=Parameter("low"), most=Parameter("load")),
         "binding spare as much as fits, at least <low>, up to <load>"),
    ])
    def test_it_names_the_function_above_the_guard(self, binding, row):
        placed = Placements.function(lambda result: Placement([("loaded", result)]), name="route")
        transition = loading(binding, guard=Guards.function(fits), placement_function=placed, priority=2)
        assert rows(transition) == ["Load", "priority 2", row, "[fits]", "placement route", "(load)"]
        assert rows(loading(binding)) == ["Load", row, "(load)"]

    def test_none_is_drawn_without_one(self):
        assert rows(loading(None)) == ["Load", "(load)"]
        assert "binding" not in NodeLabel.transition_tooltip(loading(None))

    def test_the_tooltip_says_what_the_row_is(self):
        lines = NodeLabel.transition_tooltip(loading(BindingFunctions.function(heaviest_two))).split("\\n")
        assert lines == [
            "Load: the transition's name", f"binding heaviest_two: {ROW}", "(load): the function the transition runs",
        ]

    def test_where_it_reads_external_state_the_marks_tooltip_line_names_it(self):
        """The transition declares that a function of it reads what the net does not
        hold: its mark is the row of any such transition, and the mark's tooltip line
        names the binding function among the functions that may."""
        transition = loading(
            BindingFunctions.function(heaviest_two), guard=Guards.function(fits),
            reads_external_state=ExternalState(what="the scales"),
        )
        assert rows(transition) == [
            "Load", "binding heaviest_two", "[fits]", "reads external state: the scales", "(load)",
        ]
        assert NodeLabel.transition_tooltip(transition).split("\\n")[3] == (
            "reads external state: the scales: its guard, a filter, its priority or its binding function reads what "
            "the net does not hold, so the net asks again rather than keeping the answer"
        )

    def test_both_drawings_carry_the_row_and_its_tooltip(self):
        net = built(BindingFunctions.function(heaviest_two))
        transition = net.transition_named("Load")
        node_attrs, _ = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        assert node_attrs(transition)["label"] == "Load\nbinding heaviest_two\n(load)"
        assert SimpleGraphvizVisualization.flow_node_attr_fn(transition)["label"] == "Load\nbinding heaviest_two\n(load)"
        assert node_attrs(transition)["tooltip"] == NodeLabel.transition_tooltip(transition)
        assert SimpleGraphvizVisualization.flow_node_attr_fn(transition)["tooltip"] == NodeLabel.transition_tooltip(
            transition,
        )


MARK = "chosen: the transition's binding function chooses the tokens it takes"


class TestTheMark:
    @pytest.mark.parametrize("declared, marks", [
        ({}, {"taillabel": '"chosen"'}),
        ({"list_of": 3}, {"taillabel": '"chosen\\n3"'}),
        ({"list_of": "all"}, {"dir": "both", "arrowtail": "obox", "taillabel": '"chosen"'}),
        ({"list_of": "all", "at_least": 1}, {"dir": "both", "arrowtail": "box", "taillabel": '"chosen"'}),
        ({"list_of": "all", "at_least": 2}, {"dir": "both", "arrowtail": "box", "taillabel": '"chosen\\n2"'}),
    ], ids=["one token", "a number", "all", "all with a least of 1", "all with a least"])
    def test_chosen_at_its_tail_on_a_line_above_any_number(self, declared, marks):
        line = {"color": "black", "penwidth": "1", "tooltip": MARK}
        assert ArcMarks.of(Arcs.take("m", "Dock", **declared), chosen=True) == {**line, **marks}
        plain = ArcMarks.of(Arcs.take("m", "Dock", **declared))
        assert "chosen" not in plain.get("taillabel", "") and "tooltip" not in plain, "nothing where not chosen"

    def test_below_cancels_reserved_where_the_arc_declares_both(self):
        marks = ArcMarks.of(Arcs.take("m", "Dock", list_of=2, cancels_reserved=True), chosen=True)
        assert marks["taillabel"] == '"cancels reserved\\nchosen\\n2"'

    def test_its_tooltip_line_follows_the_filter(self):
        marks = ArcMarks.of(Arcs.take("m", "Dock", list_of=2, filter=Filters.greater_than("weight", 20)), chosen=True)
        assert marks["tooltip"] == f"weight > 20\\n{MARK}"
        assert marks["style"] == "dashed"

    def test_only_the_arcs_it_decides_are_marked_in_the_graph(self):
        net = built(BindingFunctions.function(heaviest_two))
        marked = {
            data.arc.name: data.chosen for _s, _t, data in RustworkxGraph.from_net(net).weighted_edge_list()
            if isinstance(data, RustworkxInputArcData)
        }
        assert marked == {"parcels": True, "spare": False, "pallet": False}

    @pytest.mark.parametrize("binding, chosen", [
        (BindingFunctions.function(heaviest_two), ["parcels"]),
        (BindingFunctions.even_shares(), ["spare"]),
        (None, []),
    ])
    def test_both_drawings_write_it(self, binding, chosen, monkeypatch):
        net = built(binding)
        _, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
        captured: dict = {}
        monkeypatch.setattr(RustworkxToGraphviz, "draw", lambda pydigraph, **attrs: captured.update(attrs))
        pydigraph = RustworkxGraph.from_net(net)
        SimpleGraphvizVisualization.graph(pydigraph)
        written = {
            data.arc.name: (captured["edge_attr_fn"](data).get("taillabel", ""), arc_attrs(data).get("taillabel", ""))
            for _s, _t, data in pydigraph.weighted_edge_list() if isinstance(data, RustworkxInputArcData)
        }
        assert sorted(name for name, (simple, coloured) in written.items() if "chosen" in simple) == chosen
        assert all(simple == coloured for simple, coloured in written.values())


def built(binding: Optional[BindingFunction], params: Optional[dict] = None) -> Net:
    return NetOperations.build([
        Place("Shelf", int, [3, 9, 4, 8]), Place("Spares", int, [1]), Place("Pallets", int, [20]),
        Place("Loaded", int), loading(binding),
    ], params=params)


def test_graphviz_draws_the_row_and_the_mark():
    if shutil.which("dot") is None:
        pytest.skip("Graphviz is not installed")
    net = built(BindingFunctions.as_much_as_fits("spare", least=Parameter("low"), most=3), params={"low": 0})
    node_attrs, arc_attrs = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), node_attrs, arc_attrs)
    result = subprocess.run(["dot", "-Tjson"], input=source.encode(), capture_output=True, check=True)
    assert b"Warning" not in result.stderr, result.stderr
    drawn = json.loads(result.stdout)
    [box] = [node for node in drawn["objects"] if node.get("shape") == "box"]
    assert box["label"] == "Load\nbinding spare as much as fits, at least <low>, up to 3\n(load)"
    assert [edge["taillabel"] for edge in drawn["edges"] if "taillabel" in edge] == ["2", "chosen"]
