"""A read of an amount and an inhibitor arc write the amount at the place, nothing for 1; a survey is a
square there, hollow, or filled with its least beside it. The lines are those of arcs of tokens."""

import pytest

pytest.importorskip("rustworkx")

from petritype import Arcs, NetOperations, QuantitativePlace, Transition  # noqa: E402
from petritype.plotting.rustworkx_graph import RustworkxGraph  # noqa: E402
from petritype.plotting.rustworkx_to_graphviz import ArcMarks, RustworkxToGraphviz  # noqa: E402

READS = {"color": "dimgray", "style": "dotted", "penwidth": "1", "arrowhead": "normal"}
INHIBITS = {**READS, "arrowhead": "odot"}
SURVEYS = {**READS, "dir": "both"}


@pytest.mark.parametrize("kind, arc, drawn", [
    ("whole", Arcs.read("gauge", "Vat", amount=1), READS),
    ("whole", Arcs.read("gauge", "Vat", amount=5), {**READS, "taillabel": '"5"'}),
    ("real", Arcs.read("gauge", "Vat", amount=5), {**READS, "taillabel": '"5.0"'}),
    ("real", Arcs.read("gauge", "Vat", amount=1.0), READS),
    ("whole", Arcs.inhibit("gauge", "Vat"), INHIBITS),
    ("whole", Arcs.inhibit("gauge", "Vat", amount=1), INHIBITS),
    ("real", Arcs.inhibit("gauge", "Vat", amount=1.5), {**INHIBITS, "taillabel": '"1.5"'}),
    ("whole", Arcs.read("gauge", "Vat", amount="all"), {**SURVEYS, "arrowtail": "obox"}),
    ("whole", Arcs.read("gauge", "Vat", amount="all", at_least=0), {**SURVEYS, "arrowtail": "box", "taillabel": '"0"'}),
    ("whole", Arcs.read("gauge", "Vat", amount="all", at_least=1), {**SURVEYS, "arrowtail": "box", "taillabel": '"1"'}),
    ("real", Arcs.read("gauge", "Vat", amount="all", at_least=2), {**SURVEYS, "arrowtail": "box", "taillabel": '"2.0"'}),
])
def test_what_the_arc_declares_is_written_at_the_place(kind, arc, drawn):
    net = NetOperations.build([
        QuantitativePlace("Vat", kind, 5), Transition("Look", lambda: None, inputs=[arc]),
    ])
    [edge] = RustworkxGraph.from_net(net).edges()
    assert ArcMarks.of_edge(edge) == drawn
    _, live = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    assert live(edge).get("taillabel") == drawn.get("taillabel")


def test_arcs_that_take_read_and_survey_at_one_place_are_named_and_an_inhibitor_arc_is_not():
    net = NetOperations.build([QuantitativePlace("Vat", "whole", 5), Transition("Taste", lambda: None, inputs=[
        Arcs.take("taken", "Vat", amount=2), Arcs.read("gauge", "Vat", amount=3), Arcs.read("rest", "Vat", amount="all"),
        Arcs.inhibit("full", "Vat", amount=9),
    ])])
    names = [ArcMarks.name_of(edge) for edge in RustworkxGraph.from_net(net).edges()]
    assert ["taken" in str(names[0]), "gauge" in str(names[1]), "rest" in str(names[2]), names[3]] == [True, True, True, {}]
