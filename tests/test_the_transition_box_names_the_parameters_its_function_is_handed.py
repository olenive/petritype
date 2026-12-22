"""The last row of a transition's box names the net parameters its transition function is
handed, in angle brackets and in the function's order, as petritype-dot writes it, in the
drawing made from a net's graph and in the one that follows its firings alike. What is
drawn is what a firing hands."""

import asyncio
import functools
import shutil
from typing import Any

import pytest

pytest.importorskip("rustworkx")

from petritype import Arcs, FiringInfo, Net, NetOperations, Place, Timings, Transition
from petritype.core.timings import Parameter
from petritype.plotting.rustworkx_graph import RustworkxGraph
from petritype.plotting.rustworkx_to_graphviz import RustworkxToGraphviz
from petritype.plotting.simple_graphviz import SimpleGraphvizVisualization

WHAT = "parameters the transition function reads"
handed: list[dict[str, Any]] = []


def cook(order: int, rush: bool, spice: str, firing: FiringInfo, heat: int = 3, plates: int = 2) -> None:
    """``spice`` is a constant, and ``plates`` no parameter of the net."""
    handed.append({"rush": rush, "heat": heat})


def plain(order: int) -> None:
    pass


def swallow(**everything: Any) -> None:
    pass


class Oven:
    def __call__(self, order: int, heat: int) -> None:
        pass


def kitchen(function: Any, **declared: Any) -> Net:
    return NetOperations.build([
        Place("Orders", int, [1]),
        Transition("Cook", function, inputs=[Arcs.take("order", "Orders")], inline=True, **declared),
    ], params={"heat": 5, "unused": 0, "rush": True, "pause": 4})


def drawn(net: Net, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The label and the tooltip of ``Cook``, by each of the two drawings."""
    follows, _ = RustworkxToGraphviz.activation_coloured_attr_functions(net)
    captured: dict[str, Any] = {}
    monkeypatch.setattr(RustworkxToGraphviz, "draw", lambda _graph, **attrs: captured.update(attrs))
    SimpleGraphvizVisualization.graph(RustworkxGraph.from_net(net))
    [cook_node] = net.transitions
    return [(attrs["label"], attrs["tooltip"]) for attrs in (captured["node_attr_fn"](cook_node), follows(cook_node))]


def test_the_row_is_the_last_and_names_them_in_the_function_s_order(monkeypatch: pytest.MonkeyPatch):
    net = kitchen(cook, kwargs={"spice": "salt"}, waits_for_launch=True)
    for label, tooltip in drawn(net, monkeypatch):
        assert label.split("\n") == ["Cook", "waits for launch", "(cook)", "<rush, heat>"]
        assert tooltip.split("\\n")[-1] == f"<rush, heat>: {WHAT}"
        assert len(tooltip.split("\\n")) == 4, "a line for each row"


def test_it_names_what_a_firing_hands(monkeypatch: pytest.MonkeyPatch):
    handed.clear()
    net = kitchen(cook, kwargs={"spice": "salt"})
    firing = asyncio.run(NetOperations.fire(net, "Cook"))
    assert firing is not None and firing.outcome is not None and firing.outcome.landed
    assert handed == [{"rush": True, "heat": 5}]
    assert all(label.endswith("\n<rush, heat>") for label, _tooltip in drawn(net, monkeypatch))


@pytest.mark.parametrize("function, row", [
    (functools.partial(cook, rush=False), "<rush, heat>"),
    (Oven(), "<heat>"),
    (lambda order, heat: None, "<heat>"),
], ids=["a partial", "a callable object", "a lambda"])
def test_any_function_whose_signature_is_read_has_the_row(function: Any, row: str, monkeypatch: pytest.MonkeyPatch):
    more = {"kwargs": {"spice": "salt"}} if isinstance(function, functools.partial) else {}
    for label, _tooltip in drawn(kitchen(function, **more), monkeypatch):
        assert label.split("\n")[-1] == row


@pytest.mark.parametrize("function", [plain, swallow])
def test_there_is_no_row_where_the_function_names_no_parameter(function: Any, monkeypatch: pytest.MonkeyPatch):
    """Nor for one a timing alone reads, nor for a function that takes any keyword."""
    net = kitchen(function, timing=Timings.after(Parameter("pause")))
    for label, tooltip in drawn(net, monkeypatch):
        assert label.split("\n") == ["Cook", "after <pause>", f"({function.__name__})"]
        assert WHAT not in tooltip


def test_graphviz_draws_it():
    if shutil.which("dot") is None:
        pytest.skip("Graphviz is not installed")
    graph = RustworkxGraph.from_net(kitchen(lambda order, heat: None))
    assert SimpleGraphvizVisualization.graph(graph).width > 0
