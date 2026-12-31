"""
Simple Graphviz Visualization used in examples.
"""

import logging
from typing import AbstractSet, Mapping, Optional, Sequence

from petritype._optional import require

require("rustworkx", "viz")

from petritype.core.net_components import (
    Place, QuantitativePlace, Transition, Net, NetOperations, SubnetPlace,
)
from petritype.core.events import PlaceKey
from petritype.core.timings import Timing
from petritype.core.type_names import TypeNames
from petritype.plotting.rustworkx_graph import RustworkxGraph
from petritype.plotting.rustworkx_to_graphviz import ArcMarks, NodeLabel, RustworkxToGraphviz

_log = logging.getLogger(__name__)


class SimpleGraphvizVisualization:

    @staticmethod
    def place_node_label(node: Place) -> str:
        """A place's name and type, its limits each on a line (``NodeLabel.limit_lines``),
        then its tokens, escaped for a quoted string (``NodeLabel.escape_quoted``)."""
        return NodeLabel.escape_quoted(SimpleGraphvizVisualization.place_node_text(node))

    @staticmethod
    def place_node_text(node: Place) -> str:
        """The text of ``place_node_label``, not yet escaped."""
        label = "\n".join([node.name, f"({TypeNames.of(node.type)})", *NodeLabel.limit_lines(node)])
        ids = node.token_ids
        value_strings = [
            NodeLabel.whole(str(x), f"token {ids[at]} of" if at < len(ids) else "a token of", node.name)
            for at, x in enumerate(node.tokens)
        ]
        tokens_string = "\n".join(value_strings)
        return f"{label}\n{tokens_string}"


    @staticmethod
    def transition_node_label(node: Transition, failing: Optional[tuple[int, Timing, bool]] = None) -> str:
        """Its rows, its transition function's name the last
        (``NodeLabel.default_transition``); ``failing`` what a firing of it does when it
        fails, as its net resolves it."""
        return NodeLabel.default_transition(node, failing)


    @staticmethod
    def flow_node_attr_fn(
        node, exposed: bool = False, failing: Optional[Mapping[str, tuple[int, Timing, bool]]] = None,
        reached: Optional[Mapping[PlaceKey, Sequence[str]]] = None, read_whole: AbstractSet[str] = frozenset(),
    ):
        """A node's Graphviz attributes. A port, a place its net marks ``port=True``, has
        ``dotted`` added to its style (``NodeLabel.add_style``), drawn ``"filled,dotted"``
        with one ring. ``exposed`` says the node's net is declared exposed: a place
        of it that is no port then has ``dashed`` added, drawn ``"filled,dashed"``,
        while a port stays dotted and not dashed; a subnet place's box and a
        transition are drawn as for an encapsulated net. ``failing`` is what a firing of
        each transition does when it fails, by its name, as its net resolves it
        (``RustworkxGraph.failing``). ``reached`` is the places of the nets a place's
        tokens carry that an arc's reach names (``NodeLabel.reached_places``): such a
        place is a box with rounded corners holding a cell for each, and so is a
        port's cell on a subnet place (``NodeLabel.with_cells``). ``read_whole`` names the subnet places whose
        whole subnet an arc reads (``NodeLabel.read_whole``)."""
        if isinstance(node, Place):
            attrs = {
                "label": SimpleGraphvizVisualization.place_node_label(node),
                'color': 'deepskyblue',
                'style': 'filled',
                'shape': 'oval'
            }
            inner = (reached or {}).get(node.name, ())
            if inner:
                attrs["label"] = NodeLabel.with_cells(
                    SimpleGraphvizVisualization.place_node_text(node),
                    [(f"reach{at}", name) for at, name in enumerate(inner)],
                )
                attrs["shape"] = "Mrecord"
            if node.port:
                NodeLabel.add_style(attrs, 'dotted')  # a port of this net, dotted in an exposed net too
            elif exposed:
                NodeLabel.add_style(attrs, 'dashed')  # an exposed net: written from outside at any place
            return attrs
        elif isinstance(node, QuantitativePlace):
            # A circle that fills as a level where it declares a capacity.
            return {**NodeLabel.quantitative_place(node, exposed), "color": "deepskyblue"}
        elif isinstance(node, SubnetPlace):
            # Closed: a box with rounded corners, a cell per port (NodeLabel.subnet_place).
            return {
                "label": NodeLabel.subnet_place(node, reached, read_whole=read_whole),
                'color': 'lightskyblue',
                'style': 'filled',
                'shape': 'Mrecord'
            }
        elif isinstance(node, Transition):
            resolved = None if failing is None else failing.get(node.name)
            return {
                "label": SimpleGraphvizVisualization.transition_node_label(node, resolved),
                "tooltip": NodeLabel.transition_tooltip(node, resolved),
                'color': 'lightgreen',
                'style': 'filled',
                'shape': 'box'
            }
        else:
            raise ValueError("Invalid node data type.")

    @staticmethod
    def graph(executable_pydigraph, method: str = 'dot'):
        """The drawing of a net's rustworkx graph; an input arc that takes, reads
        or inhibits is drawn by its head, its line and its tail (``ArcMarks``), an
        arc on a port of a subnet place ends at the port's cell, each group is a
        dotted frame titled with its name (``RustworkxToGraphviz.draw``), a port is
        dotted, and the places of a net declared exposed that are no ports are
        dashed (``RustworkxGraph.is_exposed``). An arc's reach is drawn as arrows to
        and from a cell on its place for each place reached (``ArcMarks.of_reach``). A
        transition's box ends with the net parameters its function is handed
        (``NodeLabel._name_params``)."""
        cells = NodeLabel.port_cells(executable_pydigraph.nodes())
        reached = NodeLabel.reached_places(executable_pydigraph.nodes())
        exposed_net = RustworkxGraph.is_exposed(executable_pydigraph)
        attrs = getattr(executable_pydigraph, "attrs", None)
        read_whole = NodeLabel.read_whole(executable_pydigraph.nodes())
        failing = attrs.get("failing") if isinstance(attrs, dict) else None
        params = attrs.get("params", {}) if isinstance(attrs, dict) else {}

        def node_attr_fn(node):
            drawn = SimpleGraphvizVisualization.flow_node_attr_fn(
                node, exposed=exposed_net, failing=failing, reached=reached, read_whole=read_whole,
            )
            return NodeLabel._name_params(drawn, params.get(node.name, ())) if isinstance(node, Transition) else drawn

        return RustworkxToGraphviz.draw(
            executable_pydigraph,
            node_attr_fn=node_attr_fn,
            edge_attr_fn=lambda arc: {**ArcMarks.of_edge(arc), **NodeLabel.arc_port(arc, cells, reached)},
            method=method,
        )

    @staticmethod
    async def animate_execution_generator(
        net: Net,
        executable_pydigraph,
        max_iterations: int = 100,
        max_transitions_per_step: int = 1,
        verbose: bool = True,
        method: str = 'dot'
    ):
        """
        Generator that executes a net step by step and yields diagrams.

        This is an async generator that yields tuples of (step_number, diagram, transitions_fired)
        for use in Jupyter notebooks with display() and clear_output().

        Example usage in Jupyter:
            async for step, diagram, fired in SimpleGraphvizVisualization.animate_execution_generator(...):
                clear_output(wait=True)
                print(f"Step {step}")
                display(diagram)
                print(f"Transitions fired: {fired}")
                if not fired:
                    break
                await asyncio.sleep(1.0)
        """
        for i in range(max_iterations):
            # Up to ``max_transitions_per_step`` firings, the net's choice, one at a time,
            # each launched and landed.
            transitions_fired = 0
            while transitions_fired < max_transitions_per_step:
                firing = await NetOperations.fire(net, wait=True)
                if firing is None:
                    break
                transitions_fired += 1
            if verbose:
                _log.info("step %d: %d transitions fired", i, transitions_fired)

            node_attr_fn, edge_attr_fn = RustworkxToGraphviz.activation_coloured_attr_functions(
                net
            )
            diagram = RustworkxToGraphviz.draw(
                executable_pydigraph,
                node_attr_fn=node_attr_fn,
                edge_attr_fn=edge_attr_fn,
                method=method,
            )

            yield (i, diagram, transitions_fired)

            if not transitions_fired:
                break
