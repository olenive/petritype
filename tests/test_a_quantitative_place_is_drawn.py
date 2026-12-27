"""The drawing of a quantitative place: a circle that fills as a level where the place
declares a capacity, and its number alone where it declares none, in both drawings
(``NodeLabel.quantitative_place``)."""

import re
import subprocess

import pytest

from petritype import Filters, NetOperations, Place, QuantitativePlace, SubnetPlace
from petritype.core.quantities import QuantityHolds
from petritype.plotting.rustworkx_graph import RustworkxGraph
from petritype.plotting.rustworkx_to_graphviz import NodeLabel, RustworkxToGraphviz
from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization


def drawn(net, name: str, **how) -> tuple[dict, dict]:
    """The node ``name`` as the drawing of a net's run has it, and as the simple one has."""
    node = net.place_named(name)
    live, _ = RustworkxToGraphviz.activation_coloured_attr_functions(net, **how)
    return live(node), SimpleGraphvizVisualization.flow_node_attr_fn(node, exposed=net.exposed)


def net_of(*given, exposed: bool = False, **declared):
    return NetOperations.build([QuantitativePlace(*given, **declared)], exposed=exposed)


@pytest.mark.parametrize("given, declared, label", [
    (("Water", "real", 1.2), {"capacity": 2.0, "minimum": 0.5}, "Water\nreal\ncapacity 2.0\nkeeps 0.5\n1.2"),
    (("Escaped", "real", 1e16), {}, "Escaped\nreal\n1e+16"),
    (("Syrup", "real", 0.7), {"relative_tolerance": 0.000001}, "Syrup\nreal\nrelative tolerance 1e-06\n0.7"),
    (("Syrup", "real", 0.7), {"absolute_tolerance": 0, "relative_tolerance": 1e-9}, "Syrup\nreal\n0.7"),
    (("Water", "real", 1.2), {"capacity": 2.0, "minimum": 0.5, "absolute_tolerance": 0.01},
     "Water\nreal\ncapacity 2.0\nkeeps 0.5\nabsolute tolerance 0.01\n1.2"),
    (("Account", "whole", -20), {"capacity": 0, "minimum": -500}, "Account\nwhole\ncapacity 0\nkeeps -500\n-20"),
    (('A "tall" one', "whole", 0), {}, 'A \\"tall\\" one\nwhole\n0'),
])
def test_its_label_is_its_name_its_kind_its_limits_and_its_number(given, declared, label):
    for attrs in drawn(net_of(*given, **declared), given[0]):
        assert attrs["label"] == label
        assert attrs["shape"] == "circle"


def test_what_is_out_and_coming_is_told_at_a_capacity_alone():
    of_firing = QuantityHolds.of_firing
    net = NetOperations.build([
        QuantitativePlace("Water", "real", 1.75, capacity=4.0), QuantitativePlace("Stock", "whole", 5),
    ])
    net.place_named("Water")._holds = {(0, 1): of_firing("real", take=0.5), (0, 2): of_firing("real", put=0.25)}
    net.place_named("Stock")._holds = {(0, 1): of_firing("whole", take=2)}
    for attrs in drawn(net, "Water"):
        assert attrs["label"] == "Water\nreal\ncapacity 4.0\n1.25 here, 0.5 out, 0.25 coming"
        assert attrs["fillcolor"] == '"deepskyblue;0.312:white"', "what is present fills it"
    for attrs in drawn(net, "Stock"):
        assert attrs["label"] == "Stock\nwhole\n3"
    net.place_named("Water")._holds = {(0, 1): of_firing("real", take=0.5)}
    assert drawn(net, "Water")[0]["label"].endswith("\n1.25 here, 0.5 out"), "a part that is 0 is left out"


@pytest.mark.parametrize("amount, limits, fill", [
    (0.5, {"capacity": 2.0}, '"deepskyblue;0.25:white"'),
    (1.0, {"capacity": 2.0, "minimum": 0.5}, '"deepskyblue;0.333:white"'),
    (-5.0, {"capacity": 5.0, "minimum": -15.0}, '"deepskyblue;0.5:white"'),
    (2.0, {"capacity": 2.0}, "deepskyblue"),
    (0.0, {"capacity": 2.0}, "white"),
    (0.2, {"capacity": 2.0, "minimum": 0.5}, "white"),
    (1e-9, {"capacity": 2.0}, '"deepskyblue;0.001:white"'),
    (1.9999999, {"capacity": 2.0}, '"deepskyblue;0.999:white"'),
    (3.0, {"capacity": 3.0, "minimum": 3.0}, "deepskyblue"),
    (2.0, {"capacity": 3.0, "minimum": 3.0}, "deepskyblue"),
    (0.0, {"capacity": 1.7e308, "minimum": -1.7e308}, '"deepskyblue;0.5:white"'),
    (1.0, {}, "white"),
])
def test_it_fills_from_its_minimum_to_its_capacity_and_not_without_one(amount, limits, fill):
    for attrs in drawn(net_of("Water", "real", amount, **limits), "Water"):
        assert attrs["fillcolor"] == fill
        assert attrs["style"] == "filled"
        assert attrs.get("gradientangle") == ("90" if ":" in fill else None), "from the bottom up"


def test_a_port_is_dotted_and_a_place_of_an_exposed_net_dashed():
    for attrs in drawn(net_of("Water", "real", port=True, exposed=True), "Water"):
        assert attrs["style"] == '"filled,dotted"'
    for attrs in drawn(net_of("Water", "real", exposed=True), "Water"):
        assert attrs["style"] == '"filled,dashed"'


def test_a_filter_hides_no_number():
    live, _ = drawn(net_of("Water", "real", 1.5), "Water", filter=Filters.equal("name", "Ada"))
    assert live["label"] == "Water\nreal\n1.5"


def test_a_port_s_cell_on_a_subnet_place_shows_its_kind_and_number():
    """Its limits are its own net's drawing to show, as a token place's are."""
    keg = QuantitativePlace("Keg", "real", 1.5, capacity=2.0, minimum=0.5, absolute_tolerance=0.01, port=True)
    cellar = NetOperations.build([keg, Place("Orders", str, ["ale"], port=True)])
    net = NetOperations.build([SubnetPlace("Cellar", cellar)])
    assert NodeLabel.subnet_place(net.places[0]) == "{Cellar|{<port0> Keg\\nreal\\n1.5|<port1> Orders\\n1}}"


def test_graphviz_draws_it():
    """The source as written is one ``dot`` reads, with the place in its group's frame, and
    the level's edge where its fraction says."""
    net = NetOperations.build([
        QuantitativePlace("Water", "real", 0.5, capacity=2.0, group="Lab"), QuantitativePlace("Air", "real", port=True),
        Place("Orders", str),
    ])
    nodes, edges = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    source = RustworkxToGraphviz.dot_source(RustworkxGraph.from_net(net), nodes, edges)
    svg = subprocess.run(["dot", "-Tsvg"], input=source, capture_output=True, text=True, check=True, timeout=60)
    assert svg.stderr == ""
    assert 'label="Lab"' in source
    stops = [float(offset) for offset in re.findall(r'<stop offset="([\d.]+)"', svg.stdout)]
    assert stops == pytest.approx([0.25, 0.25], abs=0.002), "one place filled, to a quarter, with a sharp edge"
