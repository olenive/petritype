"""A fixed amount is written at its arc's place end, as its place keeps it: nothing for 1. The
line is that of an arc of tokens."""

import pytest

pytest.importorskip("rustworkx")

from petritype import Arcs, NetOperations, Port, QuantitativePlace, SubnetPlace, Transition  # noqa: E402
from petritype.plotting.rustworkx_graph import RustworkxGraph, RustworkxInputArcData  # noqa: E402
from petritype.plotting.rustworkx_to_graphviz import ArcMarks, NodeLabel, RustworkxToGraphviz  # noqa: E402


@pytest.mark.parametrize("kind, amount, label", [
    ("whole", 1, None), ("whole", 2, '"2"'), ("real", 1, None), ("real", 1.0, None), ("real", 2, '"2.0"'),
    ("real", 0.25, '"0.25"'), ("real", 1e-7, '"1e-07"'),
])
def test_an_amount_is_written_where_it_is_not_1(kind, amount, label):
    net = NetOperations.build([
        QuantitativePlace("Vat", kind, 5), QuantitativePlace("Tank", kind),
        Transition("Pour", lambda: None, inputs=[Arcs.take("syrup", "Vat", amount=amount)],
                   outputs=[Arcs.output("mix", "Tank", amount=amount)]),
    ])
    taking, putting = RustworkxGraph.from_net(net).edges()
    assert isinstance(taking, RustworkxInputArcData)
    plain = {"color": "black", "penwidth": "1"}
    assert ArcMarks.of_edge(taking) == ({**plain} if label is None else {**plain, "taillabel": label})
    assert ArcMarks.of_edge(putting) == ({} if label is None else {"headlabel": label})
    _, live = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    assert live(taking).get("taillabel") == live(putting).get("headlabel") == label


def test_an_arc_is_named_only_where_another_of_its_transition_goes_the_same_way_at_its_place():
    net = NetOperations.build([QuantitativePlace("Mix", "whole", 5), Transition(
        "Stir", lambda: None, inputs=[Arcs.take("old", "Mix", amount=2)], outputs=[Arcs.output("new", "Mix", amount=3)],
    )])
    assert [ArcMarks.name_of(edge) for edge in RustworkxGraph.from_net(net).edges()] == [{}, {}]


def test_an_arc_of_a_batch_transition_draws_the_amount_of_one_time_and_the_box_says_batch():
    net = NetOperations.build([
        QuantitativePlace("Vat", "whole", 50), QuantitativePlace("Crates", "whole"),
        Transition("Bottle", lambda: None, inputs=[Arcs.take("syrup", "Vat", amount=3)],
                   outputs=[Arcs.output("crate", "Crates", amount=2)], batch_at_least=5, batch_at_most=10),
    ])
    taking, putting = RustworkxGraph.from_net(net).edges()
    assert (ArcMarks.of_edge(taking)["taillabel"], ArcMarks.of_edge(putting)["headlabel"]) == ('"3"', '"2"')
    assert NodeLabel.default_transition(net.transitions[0]).splitlines()[1] == "batch 5..10"
    assert "as many times as its tokens, amounts and limits allow" in NodeLabel.transition_tooltip(net.transitions[0])


def test_an_arc_at_a_port_of_a_net_inside_draws_its_amount_and_ends_at_the_port_s_cell():
    cellar = NetOperations.build([QuantitativePlace("Keg", "real", 5, port=True, capacity=8)])
    keg = Port("Cellar", "Keg")
    net = NetOperations.build([SubnetPlace("Cellar", cellar), Transition(
        "Serve", lambda beer: 1.0, inputs=[Arcs.take("beer", keg, amount=3), Arcs.read("rest", keg, amount="all", at_least=2)],
        outputs=[Arcs.output("back", keg, at_most=2)],
    )])
    taking, surveying, putting = [ArcMarks.of_edge(edge) for edge in RustworkxGraph.from_net(net).edges()]
    assert (taking["taillabel"], surveying["taillabel"], putting["headlabel"]) == ('"3.0"', '"2.0"', '"0.0..2.0"')
    source = RustworkxToGraphviz.dot_source(
        RustworkxGraph.from_net(net), *RustworkxToGraphviz.activation_coloured_attr_functions(net),
    )
    assert "Keg" in source and source.count("port0") >= 4, "the cell, and an end of each arc"
