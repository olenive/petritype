import functools
import logging
import typing
from collections import Counter
from typing import Iterable, Mapping, Optional, Sequence, Union

from pydantic import BaseModel
from petritype._optional import require

require("rustworkx", "viz")

from rustworkx import PyDiGraph

from petritype.core.data_structures import (
    FunctionFullName, NodeIndex, TransitionNodeName, TypeName, TypeRelationship
)
from petritype.core.binding_functions import BindingFunctions
from petritype.core.events import PlaceKey, Port
from petritype.core.filters import Parameter
from petritype.core.net_components import (
    _AmountArcs,
    Arcs, EncapsulatedNets, InputArc, Net, NetOperations, OutputArc, QuantitativePlace, Reach, Retries, SubnetPlace,
    Transition,
)
from petritype.core.quantities import Quantity, QuantityKind, QuantityKinds
from petritype.core.timings import Timing
from petritype.core.relationship_graph_components import TypeToTypeEdges, TypeToFunctionEdges, FunctionToTypeEdges

logger = logging.getLogger(__name__)


class RustworkxInputArcData(BaseModel):
    """An input arc as an edge of a net's drawing: the transition it leads to, the
    arc as its transition declares it, which says how it is drawn, whether it
    takes or reads and shares its place with another arc of its transition that
    takes or reads (``shares_its_place``), so that its name is written at it, and
    whether its transition's binding function chooses its tokens (``chosen``), so
    that ``chosen`` is written at it."""

    model_config = {"frozen": True}

    transition: TransitionNodeName
    arc: InputArc
    shares_its_place: bool = False
    chosen: bool = False

    @property
    def place(self) -> PlaceKey:
        return self.arc.place


class RustworkxReachArcData(BaseModel):
    """An arrow of a reach entry in a net's drawing, between the transition and the
    cell of the entry's place on the place that holds the nets: ``puts``, from the
    transition to the cell, for what the transition function puts there, and
    otherwise from the cell to the transition, for what it removes (``Reach``).
    ``arc`` is the input arc that takes the tokens whose nets the entry reaches,
    and ``passes_on_arc`` the input arc whose tokens the entry passes on, as
    declared, ``None`` where it passes none on: what that arc takes says whether a
    count of 1 is drawn."""

    model_config = {"frozen": True}

    transition: TransitionNodeName
    arc: InputArc
    entry: Reach
    puts: bool
    passes_on_arc: Optional[InputArc] = None

    @property
    def place(self) -> PlaceKey:
        return self.arc.place


class RustworkxOutputArcData(BaseModel):
    """An output arc as an edge of a net's drawing: the transition it leads from,
    the arc as its transition declares it, and the input arc whose tokens it
    passes on (``passes_on``), as declared too, ``None`` for an arc that passes
    nothing on. What that arc takes says whether a count of 1 is drawn.
    ``shares_its_place`` says another output arc of its transition goes into its
    place, so that its name is written at it."""

    model_config = {"frozen": True}

    transition: TransitionNodeName
    arc: OutputArc
    passes_on_arc: Optional[InputArc]
    shares_its_place: bool = False

    @property
    def place(self) -> PlaceKey:
        return self.arc.place


class RustworkxGraph:

    @staticmethod
    def type_relationship_edges(
        node_names_to_type_relationships: TypeToTypeEdges | TypeToFunctionEdges | FunctionToTypeEdges,
        node_names_to_node_indices: dict[Union[TypeName, FunctionFullName], int]
    ) -> Sequence[tuple[NodeIndex, NodeIndex, TypeRelationship]]:
        out = []
        for (name_from, name_to), relationship in node_names_to_type_relationships.items():
            try:
                index_from: NodeIndex = node_names_to_node_indices[name_from]
            except KeyError:
                # NOTE: This often occurs when name_from is a common type that is not included in COMMON_TYPES.
                logger.debug("KeyError: %s", name_from)
                continue
            try:
                index_to: NodeIndex = node_names_to_node_indices[name_to]
            except KeyError:
                # NOTE: This often occurs when name_to is a common type that is not included in COMMON_TYPES.
                logger.debug("KeyError: %s", name_to)
                continue
            out.append((index_from, index_to, relationship))
        return tuple(out)

    @staticmethod
    def arcs(
        transitions: Iterable[Transition],
        place_names_to_indices: dict[PlaceKey, NodeIndex],
        transition_names_to_indices: dict[TransitionNodeName, NodeIndex],
        kinds: Optional[Mapping[PlaceKey, QuantityKind]] = None,
    ) -> Sequence[tuple[
        NodeIndex, NodeIndex, Union[RustworkxInputArcData, RustworkxOutputArcData, RustworkxReachArcData],
    ]]:
        """The arcs of the transitions as rustworkx edges, in the topology's order
        (``Arcs.in_order``): transition by transition in declaration order, its
        input arcs as declared with its inhibitor arcs after the others, then its
        outputs. An input arc with a reach is followed by its entries' arrows, in
        the order declared, each entry's arrow for what it puts before the one for
        what it removes: an entry puts unless it states a removal and no put
        (``RustworkxReachArcData``). An arc that takes or reads and shares its place
        with another arc of its transition that takes or reads says so
        (``shares_its_place``), as does an output arc that shares its place with
        another output arc of its transition; an inhibitor arc is neither counted
        nor named. An arc its transition's binding function decides says so
        (``chosen``, ``BindingFunctions.arcs_of``). An arc that moves an amount has it as
        its quantitative place keeps it, ``2.0`` for a 2 at a place of reals, and so has a
        survey of one its least and an arc that leaves its amount to the transition function
        both its limits, ``0.0..2.0``: ``kinds`` is the kind of each such place."""
        out: list = []
        for transition in transitions:
            here = transition_names_to_indices[transition.name]
            inputs = {arc.name: arc for arc in transition.inputs}
            decided = BindingFunctions.arcs_of(transition)
            ins = Counter(arc.place for arc in transition.inputs if arc.does != "inhibit")
            outs = Counter(arc.place for arc in transition.outputs)
            for arc in Arcs.in_order(transition):
                if kinds is not None and _AmountArcs.names_its_amount(arc):
                    settled = functools.partial(QuantityKinds.settled, kinds[arc.place])
                    arc = arc.model_copy(update={
                        name: limit if limit is None or isinstance(limit, Parameter) else settled(limit)
                        for name, limit in (("at_least", arc.at_least or 0), ("at_most", arc.at_most))
                    })
                elif arc.amount is not None and kinds is not None:
                    what = "at_least" if arc.amount == "all" else "amount"
                    number = getattr(arc, what)
                    if number is not None:
                        arc = arc.model_copy(update={what: QuantityKinds.settled(kinds[arc.place], number)})
                elif isinstance(arc, OutputArc) and arc.at_most is not None and arc.place in (kinds or {}):
                    settled = functools.partial(QuantityKinds.settled, (kinds or {})[arc.place])
                    arc = arc.model_copy(update={
                        name: limit if limit == "any" or isinstance(limit, Parameter) else settled(typing.cast(Quantity, limit))
                        for name, limit in (("at_least", arc.at_least or 0), ("at_most", arc.at_most))
                    })
                if isinstance(arc, OutputArc):
                    passes_on_arc = inputs[arc.passes_on] if arc.passes_on is not None else None
                    out.append((here, place_names_to_indices[arc.place], RustworkxOutputArcData(
                        transition=transition.name, arc=arc, passes_on_arc=passes_on_arc,
                        shares_its_place=outs[arc.place] > 1,
                    )))
                    continue
                there = place_names_to_indices[arc.place]
                out.append((there, here, RustworkxInputArcData(
                    transition=transition.name, arc=arc, shares_its_place=arc.does != "inhibit" and ins[arc.place] > 1,
                    chosen=arc.name in decided,
                )))
                for entry in arc.reaches:
                    passes_on_arc = inputs[entry.passes_on] if entry.passes_on is not None else None
                    if entry.states_a_put() or not entry.states_a_removal():
                        out.append((here, there, RustworkxReachArcData(
                            transition=transition.name, arc=arc, entry=entry, puts=True, passes_on_arc=passes_on_arc,
                        )))
                    if entry.states_a_removal():
                        out.append((there, here, RustworkxReachArcData(
                            transition=transition.name, arc=arc, entry=entry, puts=False,
                        )))
        return tuple(out)

    @staticmethod
    def failing(pydigraph: PyDiGraph, transition: str) -> Optional[tuple[int, Timing, bool]]:
        """What a firing of ``transition`` does when it fails, as ``from_net`` records
        it from its net (``Retries``): its tries, its wait between tries and whether
        it is switched off; ``None`` for a graph built any other way."""
        attrs = getattr(pydigraph, "attrs", None)
        failing = attrs.get("failing") if isinstance(attrs, dict) else None
        return failing.get(transition) if isinstance(failing, dict) else None

    @staticmethod
    def is_exposed(pydigraph: PyDiGraph) -> bool:
        """Whether the net a rustworkx graph shows is declared exposed, as
        ``from_net`` records it in the graph's ``attrs``; False for a
        graph built any other way."""
        attrs = getattr(pydigraph, "attrs", None)
        return isinstance(attrs, dict) and attrs.get("exposed") is True

    @staticmethod
    def from_net(net: Net) -> PyDiGraph:
        """The net as a rustworkx graph: one node per place and per transition, one
        edge per arc and per arrow of a reach entry, which joins the place the arc
        takes from (``arcs``). A subnet place is one node, its ports are not nodes of their
        own: an arc on a port joins the subnet place's node, and its data keeps the
        port's ``Port`` pair, so a drawing can end it at the port's cell. The graph's
        ``attrs`` are ``{"exposed": net.exposed, "tie_break": net.tie_break,
        "selector": its selector's name or None, "failing": {transition: (tries,
        wait, switched off when failed)}, "params": {transition: the net parameters its
        function names}}``, so a drawing made from it
        alone can draw an exposed net's places, its ports apart, dashed
        (``is_exposed``), the caption line of a net that settles a
        conflict other than by its first declared transition, what each
        transition does when a firing fails as its net resolves it (``failing``), and
        the parameters its transition function is handed."""
        EncapsulatedNets.ensure_may_read(net, "drawing it")
        selector = net.transition_selector
        graph = PyDiGraph(attrs={
            "exposed": net.exposed,
            "tie_break": net.tie_break,
            "selector": selector.function if selector is not None else None,
            "failing": {transition.name: Retries._resolved(net, transition) for transition in net.transitions},
            "params": {
                transition.name: NetOperations._params_named(net, transition) for transition in net.transitions
            },
        })
        place_node_indices = graph.add_nodes_from(net.places)
        transition_node_indices = graph.add_nodes_from(net.transitions)
        place_names_to_indices: dict[PlaceKey, NodeIndex] = {}
        for index, place in zip(place_node_indices, net.places):
            place_names_to_indices[place.name] = index
            if isinstance(place, SubnetPlace):
                for port in place.ports:
                    place_names_to_indices[Port(place.name, port.name)] = index
        transition_names_to_indices = {
            transition.name: index
            for index, transition in zip(transition_node_indices, net.transitions)
        }
        graph.add_edges_from(RustworkxGraph.arcs(
            net.transitions, place_names_to_indices, transition_names_to_indices,
            {place.name: place.kind for place in net.places if isinstance(place, QuantitativePlace)},
        ))
        return graph
