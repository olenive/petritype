import io
import subprocess
import json
from fractions import Fraction
from typing import AbstractSet, Any, Callable, Iterable, Mapping, Optional, Sequence, Union
from petritype._optional import require

require("rustworkx", "viz")

from rustworkx import NodeIndices, PyDiGraph

from petritype.core.data_structures import (
    FunctionFullName, FunctionWithAnnotations, NodeIndex, TypeName, TypeRelationship, TypeVariableWithAnnotations
)
from petritype.core.characters import Characters, HalfCharacterError
from petritype.core.events import PlaceKey, Port
from petritype.core.net_components import (
    DEFAULT_WAIT_BETWEEN_TRIES, Arcs, CompletionCriterion, EncapsulatedNets, Firable, InputArc, Net, NetOperations, OutputArc,
    PlaceLimits, QuantitativePlace, Reach, Retries, Transition, Place, NestedNets, SubnetPlace, _QuantitativePlaces,
)
from petritype.core.filters import NOTHING_IN_FLIGHT_INSIDE, Filter, Guard, Parameter
from petritype.core.timings import Timing
from petritype.core.priorities import Priority
from petritype.core.quantities import QuantityKinds, QuantityLevels, QuantityPlaces
from petritype.core.keys import Filtering, Keys
from petritype.core.relationship_graph_components import (
    FunctionToTypeEdges, TypeToFunctionEdges, TypeToTypeEdges
)
from petritype.core.type_names import TypeNames
from petritype.plotting.rustworkx_graph import (
    RustworkxGraph, RustworkxInputArcData, RustworkxOutputArcData, RustworkxReachArcData,
)
from petritype.helpers.structures import SafeMerge


# What ``Filters.nothing_in_flight_inside`` is called at its arc (``ArcMarks``).
NOTHING_INSIDE = "nothing in flight inside"
# What an output arc's ``recheck_limits_when_landing`` is called at it.
RECHECKED = "rechecked when landing"

type NamesToTypeRelationships = set[tuple[tuple[str, str], TypeRelationship]]
type TypeNamesToNodeIndices = dict[TypeName, int]
type FunctionNamesToNodeIndices = dict[FunctionFullName, int]


class NodeLabel:

    @staticmethod
    def default_token_summariser(token: any, maximum_length=100) -> str:
        """One line per token in a place's label. A token that holds nets is
        marked as such, with each inner net's name and token count in place of
        the net itself (``NestedNets.summary``); any other token is ``str``, cut."""
        if NestedNets.holds_nets(token):
            return NestedNets.summary(token, maximum_length)
        token_info = str(token)
        if len(token_info) > maximum_length:
            token_info = token_info[:maximum_length] + "..."
        return token_info

    @staticmethod
    def whole(said: str, token: str, place: str) -> str:
        """``said``, the text a drawing writes for ``token`` of ``place``; ``ValueError`` where
        it holds half a character, which Graphviz cannot be given: no landing judges a
        token's text, so a transition function may have made one."""
        try:
            Characters.ensure_whole(said, "its text")
        except HalfCharacterError as error:
            raise ValueError(f"{token} place {place!r} cannot be drawn: {error}") from error.__cause__
        return said

    @staticmethod
    def default_place(
        node: Place, token_summariser: Optional[Callable[[Any], str]] = None,
        filter: Optional[Filter] = None, params: Optional[Mapping[str, Any]] = None,
        held: Optional[Mapping[int, Sequence[int]]] = None,
        held_taken: Sequence[tuple[Any, int, Optional[Mapping[str, Any]]]] = (),
        criteria: Sequence[CompletionCriterion] = (),
    ) -> str:
        """A place's label: its name and type, then one line per token, each
        written by ``token_summariser`` (``default_token_summariser`` if none is
        given). With a ``filter`` (``petritype.core.filters``) only the tokens it
        keeps are listed, the header reads ``matching / count`` and a last line
        says how many the filter hides, so a hidden token is never mistaken for
        an absent one; ``params`` are the net's, for a filter that names one.

        A token a firing holds has its line marked ``(held by firing 3)``, or
        ``(held by firings 3 and 5)`` when several do: one in the place, read by a
        firing reserved or launched or kept by an abandoned function, by its id in
        ``held`` (token id to the holding firings, ``NetOperations.token_held_by``);
        and one a firing reserved took, which stays drawn in its place, listed after
        the place's own as ``held_taken``, each token with its firing and the keys
        it was taken with (``NetOperations.firings_reserved``). The filter reads the
        keys each token is kept with (``Keys.kept_at``), asking no key function.

        A place's limits follow its name and type, each on a line of its own
        (``limit_lines``), and then the completion ``criteria`` that name it (``criterion_line``).
        Escaped for a quoted string (``escape_quoted``);
        ``place_text`` is the text itself."""
        return NodeLabel.escape_quoted(
            NodeLabel.place_text(node, token_summariser, filter, params, held, held_taken, criteria),
        )

    @staticmethod
    def place_text(
        node: Place, token_summariser: Optional[Callable[[Any], str]] = None,
        filter: Optional[Filter] = None, params: Optional[Mapping[str, Any]] = None,
        held: Optional[Mapping[int, Sequence[int]]] = None,
        held_taken: Sequence[tuple[Any, int, Optional[Mapping[str, Any]]]] = (),
        criteria: Sequence[CompletionCriterion] = (),
    ) -> str:
        """The text of ``default_place``, not yet escaped, for a label of another
        form (``with_cells``)."""
        if token_summariser is None:
            token_summariser = NodeLabel.default_token_summariser
        holders = held or {}

        def line(token: Any, firings: Sequence[int], named: str) -> str:
            said = NodeLabel.whole(token_summariser(token), named, node.name)
            if not firings:
                return said
            if len(firings) == 1:
                return f"{said} (held by firing {firings[0]})"
            *first, last = firings
            return f"{said} (held by firings {', '.join(str(each) for each in first)} and {last})"

        ids = list(node.token_ids)
        pairs: list[tuple[Any, Sequence[int], str]] = []
        kept: list[Optional[Mapping[str, Any]]] = []
        for at, token in enumerate(node.tokens):
            known = at < len(ids)
            pairs.append((token, holders.get(ids[at], ()) if known else (), f"token {ids[at]} of" if known else "a token of"))
            kept.append(Keys.kept_at(node, at, token) if filter is not None else None)
        for token, firing, keys in held_taken:
            pairs.append((token, (firing,), f"the token firing {firing} took from"))
            kept.append(keys)
        type_name = TypeNames.of(node.type)
        limits = "".join(
            f"\n{each}" for each in (*NodeLabel.limit_lines(node), *(NodeLabel.criterion_line(each, node) for each in criteria))
        )
        if filter is None:
            label = f"{node.name}\n({type_name}){limits}"
            value_strings = [line(*each) for each in pairs]
        else:
            shown = [
                each for each, keys in zip(pairs, kept)
                if Filtering.keeps(filter, node, each[0], params or {}, keys)
            ]
            label = f"{node.name}\n({type_name}) {len(shown)} / {len(pairs)}{limits}"
            value_strings = [line(*each) for each in shown]
            hidden = len(pairs) - len(shown)
            if hidden:
                value_strings.append(f"({hidden} hidden by filter)")
        tokens_string = "\n".join(value_strings)
        return f"{label}\n{tokens_string}"

    @staticmethod
    def limit_lines(node: Place) -> list[str]:
        """A place's limits as its label writes them, each a line under its name
        (``PlaceLimits``): ``capacity 5`` and ``keeps 2``, each only where declared;
        and, for a place with a capacity where firings hold tokens out or room for
        tokens coming, ``3 here, 1 out, 1 coming``, a part that is 0 left out."""
        lines = []
        if node.capacity is not None:
            lines.append(f"capacity {node.capacity}")
        if node.minimum:
            lines.append(f"keeps {node.minimum}")
        if node.capacity is not None:
            holding = PlaceLimits._holding(node)
            if holding.out or holding.coming:
                parts = [(holding.present, "here"), (holding.out, "out"), (holding.coming, "coming")]
                lines.append(", ".join(f"{number} {word}" for number, word in parts if number))
        return lines

    @staticmethod
    def criterion_line(criterion: CompletionCriterion, node: Union[Place, QuantitativePlace]) -> str:
        """What ``criterion`` declares of ``node``, the place it names, as the label of that place writes
        it: ``completed: at least 4``, with both limits ``completed: at least 2, at most 5``, and with a
        filter ``completed: at most 0 where mark = "lost"`` (``filter_label``)."""
        def text(limit: Any) -> str:
            return QuantityKinds.text(node.kind, QuantityKinds.settled(node.kind, limit)) if isinstance(node, QuantitativePlace) else str(limit)

        limits = [
            f"{words} {text(limit)}" for words, limit in (("at least", criterion.at_least), ("at most", criterion.at_most))
            if limit is not None
        ]
        where = "" if criterion.filter is None else f" where {NodeLabel.filter_label(criterion.filter)}"
        return f"completed: {', '.join(limits)}{where}"

    @staticmethod
    def quantitative_place(
        node: QuantitativePlace, exposed: bool = False, criteria: Sequence[CompletionCriterion] = (),
    ) -> dict[str, str]:
        """The Graphviz attributes of a quantitative place, of a net declared ``exposed`` or
        not: a circle labelled with its lines (``quantity_lines``). Where it declares a
        capacity it fills from the bottom as a level, by the part of the way from its minimum
        to its capacity that is present (``level_fill``), and it stays white where it declares
        none, its number alone telling. A port is dotted and any other place of an exposed
        net dashed, as a token place is."""
        attrs = {
            "label": NodeLabel.escape_quoted("\n".join([node.name, *NodeLabel.quantity_lines(node, criteria=criteria)])),
            "style": "filled",
            "shape": "circle",
            **NodeLabel.level_fill(node),
        }
        if node.port:
            NodeLabel.add_style(attrs, "dotted")
        elif exposed:
            NodeLabel.add_style(attrs, "dashed")
        return attrs

    @staticmethod
    def quantity_lines(
        node: QuantitativePlace, limits: bool = True, criteria: Sequence[CompletionCriterion] = (),
    ) -> list[str]:
        """What a quantitative place's label says under its name, a line each: its kind,
        ``whole`` or ``real``; with ``limits``, ``capacity 2.0`` and ``keeps 0.5``, each only where
        declared, and ``absolute tolerance 0.01`` and ``relative tolerance 1e-06``, each only where it is
        other than its default; each of the completion ``criteria`` that name it (``criterion_line``); and the number present, or, at a place with a capacity where firings
        hold some out or have room coming, ``1.2 here, 0.5 out, 0.3 coming``, a part that is
        0 left out. A real is written as Python's ``repr`` writes it."""
        def text(number: Any) -> str:
            return QuantityKinds.text(node.kind, number)

        level = QuantityLevels.level(_QuantitativePlaces.standing(node))
        lines: list[str] = [node.kind]
        if limits and node.capacity is not None:
            lines.append(f"capacity {text(node.capacity)}")
        if limits and node.minimum:
            lines.append(f"keeps {text(node.minimum)}")
        for name, default in QuantityPlaces.tolerances(node.kind).items() if limits else ():
            tolerance = getattr(node, name)
            if tolerance != default:
                lines.append(f"{name.replace('_', ' ')} {text(tolerance)}")
        lines.extend(NodeLabel.criterion_line(each, node) for each in criteria)
        if node.capacity is not None and (level.out or level.coming):
            parts = [(level.amount, "here"), (level.out, "out"), (level.coming, "coming")]
            lines.append(", ".join(f"{text(number)} {word}" for number, word in parts if number))
        else:
            lines.append(text(level.amount))
        return lines

    @staticmethod
    def level_fill(node: QuantitativePlace) -> dict[str, str]:
        """How full a quantitative place is drawn: what is present less the minimum, over the
        capacity less the minimum, within 0 and 1, and full where the two limits are one.
        Two colours split at that part, the blue below; one colour where it is empty or
        full, and white without a capacity. A part too small to see, or too near full, is
        drawn a thousandth from the end, so that only an empty place is drawn empty."""
        if node.capacity is None:
            return {"fillcolor": "white"}
        present = QuantityLevels.level(_QuantitativePlaces.standing(node)).amount
        if present >= node.capacity or node.capacity == node.minimum:
            return {"fillcolor": "deepskyblue"}
        if present <= node.minimum:
            return {"fillcolor": "white"}
        floor = Fraction(node.minimum)  # exact, since two reals may be further apart than a float holds
        part = min(max(round(float((Fraction(present) - floor) / (Fraction(node.capacity) - floor)), 3), 0.001), 0.999)
        return {"fillcolor": f'"deepskyblue;{part}:white"', "gradientangle": "90"}

    @staticmethod
    def default_transition(node: Transition, failing: Optional[tuple[int, Timing, bool]] = None) -> str:
        """A transition's label: its rows (``transition_rows``)."""
        return NodeLabel.escape_quoted("\n".join(row for row, _what in NodeLabel.transition_rows(node, failing)))

    @staticmethod
    def transition_rows(node: Transition, failing: Optional[tuple[int, Timing, bool]] = None) -> list[tuple[str, str]]:
        """The rows of a transition's box, each with what it is in words: its name;
        its auto-concurrency as ``×3`` when above 1, as an arc's weight is drawn only
        above 1; ``batch``, or ``batch 5..10`` with a bound, where it fires in batches
        (``Transition.batch``); its ``per_thread`` as ``10 per thread`` when not 1; its priority,
        ``priority 5`` for a number other than 0 and ``priority urgency`` for a
        function named ``urgency``; its timing (``Timing.words``), ``every 10s``,
        ``after 30s``, ``daily at 08:00 +01:00`` or a designer's timing by its name;
        its net-time deadline, ``lands by after 5min``, ``lands by daily at 17:00
        +00:00`` or ``lands by`` and a designer's function's name;
        its binding function, ``binding heaviest_two`` for a designer's named
        ``heaviest_two``, ``binding heaviest_two cut to limits`` where its answer is cut to the
        arcs' limits, ``binding declaration order``, ``binding even shares`` or
        ``binding parcels as much as fits``;
        its guard (``guard_label``) as one bracketed line,
        as coloured Petri nets draw a guard; ``placement interleave`` for a placement
        function named ``interleave``; its mark when it reads external state,
        ``reads external state: the clock, rechecked every 1s`` (``ExternalState``);
        ``waits for launch`` when it waits for its launch (``Transition.waits_for_launch``);
        its tries where above 1 with its wait between them (``Timing.wait_words``),
        ``tries 3, waits 1s doubling``, and ``switched off when failed`` where a failure
        switches it off, each as ``failing``, its net's resolution (``Retries``),
        gives them, else as it declares them;
        and its transition function's name in round brackets, no row where it has none: ``Load\n×2\n10 per thread\npriority
        5\n[parcel.zone = van.zone and fits]\n(load)``. A row writes a net parameter in
        angle brackets: ``after <grace>``, ``tries 3, waits <pause>``. A drawing of a net
        adds one row more, the parameters the function is handed (``_name_params``)."""
        rows = [(node.name, "the transition's name")]
        if node.auto_concurrency > 1:
            rows.append((
                f"×{node.auto_concurrency}",
                f"auto-concurrency, up to {node.auto_concurrency} firings reserved, in flight or between tries at once",
            ))
        if node.batch:
            least, most = node.batch_at_least or 1, node.batch_at_most
            rows.append((
                "batch" if least == 1 and most is None else f"batch {least}..{'any' if most is None else most}",
                f"batch firing: one firing does its transition as many times as its "
                f"{'tokens, amounts' if node._amount_inputs or node._amount_outputs else 'tokens'} and limits allow, "
                f"{least} at least and {'any number' if most is None else most} at most",
            ))
        if node.per_thread != 1:
            rows.append((
                f"{node.per_thread} per thread",
                f"{node.per_thread} calls of its transition function count as one thread against the thread "
                f"limit, each running on a thread of its own",
            ))
        priority = node.priority
        if isinstance(priority, Priority) or priority != 0:
            words = priority.function if isinstance(priority, Priority) else Firable.words(priority)
            rows.append((f"priority {words}", "holds back transitions of lower priority in this net"))
        if node.timing is not None:
            rows.append((
                node.timing.words(),
                "its timing: once enabled, it is firable from the instant its timing answers for when it became "
                "enabled or was last chosen",
            ))
        if node.net_time_deadline is not None:
            rows.append((
                f"lands by {node.net_time_deadline.words()}",
                "its net-time deadline: each firing must have landed by the instant this answers for its launch, on "
                "the net's clock, or it fails",
            ))
        binding_function = node.binding_function
        if binding_function is not None:
            designer = binding_function.call is not None and binding_function.cuts is None
            words = binding_function.function if designer else binding_function.function.replace("_", " ")
            of = binding_function.arc if binding_function.cuts is None else binding_function.cuts
            if of is not None:
                words = f"{of} {words}"
            rows.append((
                f"binding {words}", "binding function, which says what a firing takes from each arc marked chosen",
            ))
        if node.guard is not None:
            rows.append((
                f"[{NodeLabel.guard_label(node.guard)}]", "guard, which must pass for the transition to be enabled",
            ))
        if node.placement_function is not None:
            rows.append((
                f"placement {node.placement_function.function}",
                "placement function, which says along which output arc each token goes and in what order they land",
            ))
        if node.reads_external_state is not None:
            rows.append((
                node.reads_external_state.words(),
                "its guard, a filter, its priority or its binding function reads what the net does not hold, so "
                "the net asks again rather than keeping the answer",
            ))
        if node.waits_for_launch:
            rows.append((
                "waits for launch",
                "a firing chosen is reserved, its tokens taken, and its transition function runs once it is launched"
                if node.function is not None else
                "a firing chosen is reserved, its amounts and tokens taken, and lands once it is launched",
            ))
        if failing is None:
            failing = (
                node.tries or 1, node.wait_between_tries or DEFAULT_WAIT_BETWEEN_TRIES,
                bool(node.switched_off_when_failed),
            )
        tries, wait, switched_off = failing
        if tries > 1:
            rows.append((
                f"tries {tries}, {wait.wait_words()}",
                f"a firing whose function fails, or whose real-time limit is reached, is tried again, up to {tries} "
                f"tries, keeping its tokens, after its wait",
            ))
        if switched_off:
            rows.append((
                "switched off when failed",
                "a firing that fails, a cancel excepted, switches the transition off and ends no run",
            ))
        if node.function is not None:
            rows.append((f"({TypeNames.callable_name(node.function)})", "the function the transition runs"))
        return rows

    @staticmethod
    def transition_tooltip(node: Transition, failing: Optional[tuple[int, Timing, bool]] = None) -> str:
        """A transition's ``tooltip``: a line for each of its rows (``transition_rows``),
        in the box's order, starting with what the row shows and saying what it is."""
        return NodeLabel.quoted_text(
            "\n".join(f"{row}: {what}" for row, what in NodeLabel.transition_rows(node, failing)),
        )

    @staticmethod
    def _name_params(attrs: dict, names: Sequence[str]) -> dict:
        """The last row of a transition's box and its line in the tooltip, added to
        ``attrs``: the net parameters its transition function is handed, ``names``, as
        ``<lower, upper>``, in the function's order; nothing where it is handed none.
        Which they are the net says, not the transition alone."""
        if names:
            row = f"<{', '.join(names)}>"
            attrs["label"] += NodeLabel.escape_quoted(f"\n{row}")
            attrs["tooltip"] += NodeLabel.quoted_text(f"\n{row}: parameters the transition function reads")
        return attrs

    @staticmethod
    def guard_label(guard: Guard) -> str:
        """A guard as a reader writes one, never cut short: ``parcel.zone =
        van.zone`` for ``same_key``, a designer's guard by its name, and ``all_of``
        as its guards joined by ``and``, an inner one in brackets, as a filter's
        text is written (``filter_label``)."""
        if guard.function == "all_of":
            return " and ".join(
                f"({NodeLabel.guard_label(each)})" if each.function == "all_of" else NodeLabel.guard_label(each)
                for each in guard.guards or ()
            )
        if guard.function == "same_key":
            return " = ".join(f"{side.arc}.{side.key}" for side in guard.arcs or ())
        return guard.function

    @staticmethod
    def drawable(text: str) -> str:
        """``text`` with the characters Graphviz cannot draw as they are made
        drawable: a tab becomes four spaces, a carriage return a
        line break (a carriage return and line feed one line break), and a NUL is
        left out. Graphviz draws a tab and a carriage return in ways of its own,
        and a NUL ends its input, so ``dot`` failed. Only the drawing changes: names
        stay as they are in the net and on the wire. ``escape_quoted``,
        ``record_text`` and ``quoted_text`` apply it, so every label does."""
        return text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").replace("\0", "")

    @staticmethod
    def escape_quoted(text: str) -> str:
        """Escape the characters a Graphviz quoted string gives a meaning
        (``\\`` and ``"``) with a backslash, preserving line breaks, after making
        the text ``drawable``."""
        drawn = NodeLabel.drawable(text)
        return "".join("\\" + character if character in '\\"' else character for character in drawn)

    @staticmethod
    def record_text(text: str) -> str:
        """Text for one field of a Graphviz record label: the characters a record
        or a quoted string gives a meaning (``\\ { } | < > "``) escaped with a
        backslash, and each line break written as the record's ``\\n``, so a name
        is drawn as it is, whatever characters it holds, once ``drawable``."""
        escaped = "".join(
            "\\" + character if character in '\\{}|<>"' else character for character in NodeLabel.drawable(text)
        )
        return escaped.replace("\n", "\\n")

    @staticmethod
    def quoted_text(text: str) -> str:
        """Text for a Graphviz quoted string, such as a frame's title: the
        characters a quoted string gives a meaning (``\\`` and ``"``) escaped with
        a backslash, and each line break written as ``\\n``, so a name is drawn as
        it is, whatever characters it holds."""
        return NodeLabel.escape_quoted(text).replace("\n", "\\n")

    @staticmethod
    def add_style(attrs: dict, keyword: str) -> dict:
        """``attrs`` with ``keyword`` (``dotted``, ``dashed``, ``bold``, ...) added to its Graphviz
        ``style``, a list of keywords joined by commas and quoted when it holds more
        than one, since rustworkx writes a value as given and ``dot`` reads an unquoted
        comma as the end of the attribute: ``filled`` becomes ``"filled,dashed"``. A
        keyword already there is not added again. Changes ``attrs`` and returns it."""
        keywords = [word.strip() for word in str(attrs.get("style", "")).strip('"').split(",") if word.strip()]
        if keyword not in keywords:
            keywords.append(keyword)
        attrs["style"] = keywords[0] if len(keywords) == 1 else '"' + ",".join(keywords) + '"'
        return attrs

    @staticmethod
    def port_cells(places) -> dict[PlaceKey, str]:
        """For every port of every subnet place among ``places``, the record field
        its cell is drawn as, by position (``port0``, ``port1``, ...), so no
        character of a port's name reaches the drawing's syntax; and for each subnet place, by its name, that of
        the head of its box, ``whole``, where an arc that reads the whole subnet ends."""
        cells: dict[PlaceKey, str] = {}
        for place in places:
            if isinstance(place, SubnetPlace):
                cells[place.name] = "whole"
                cells.update({Port(place.name, port.name): f"port{index}" for index, port in enumerate(place.ports)})
        return cells

    @staticmethod
    def read_whole(nodes) -> frozenset[str]:
        """The names that a read arc of a transition among ``nodes`` gives its place: for a subnet place, one whose
        whole subnet it reads."""
        return frozenset([
            arc.place for node in nodes if isinstance(node, Transition)
            for arc in node.inputs if arc.does == "read" and isinstance(arc.place, str)
        ])

    @staticmethod
    def caption(tie_break: str, selector: Optional[str]) -> Optional[str]:
        """The one caption line a net is drawn with when it settles a conflict other
        than by its first declared transition: ``selector: prefer_reject`` for a net
        with a selector, whose tie-break is then not used, else ``ties: last
        declared`` or ``ties: round robin``; ``None`` for the default."""
        if selector is not None:
            return f"selector: {selector}"
        if tie_break == "first_declared":
            return None
        return "ties: " + tie_break.replace("_", " ")

    @staticmethod
    def net_caption(net: Net) -> Optional[str]:
        """``net``'s caption line (``caption``)."""
        EncapsulatedNets.ensure_may_read(net, "drawing it")
        selector = net.transition_selector
        return NodeLabel.caption(net.tie_break, selector.function if selector is not None else None)

    @staticmethod
    def reached_places(nodes: Iterable[Any]) -> dict[PlaceKey, tuple[str, ...]]:
        """For each place whose tokens carry nets, by the key the arcs name it by (a
        port by its pair), the places of those nets that a reach of an arc at it
        names, in the order first named: the transitions among ``nodes`` in their
        order, each one's arcs in the topology's order (``Arcs.in_order``) and each
        arc's entries as declared. A place no reach names is not listed."""
        found: dict[PlaceKey, list[str]] = {}
        for node in nodes:
            if not isinstance(node, Transition):
                continue
            for arc in Arcs.in_order(node):
                if isinstance(arc, InputArc):
                    for entry in arc.reaches:
                        names = found.setdefault(arc.place, [])
                        if entry.place not in names:
                            names.append(entry.place)
        return {key: tuple(names) for key, names in found.items()}

    @staticmethod
    def reach_cell(
        holder: PlaceKey, place: str, reached: Mapping[PlaceKey, Sequence[str]], cells: Mapping[PlaceKey, str],
    ) -> Optional[str]:
        """The record field the cell of ``place``, a place of the nets the tokens of
        ``holder`` carry, is drawn as (``reached_places``), by position:
        ``reach0``, ``reach1``, ... on a place, and ``port0reach0`` ... on the cell
        of a port (``port_cells``); ``None`` where no reach names it."""
        names = reached.get(holder, ())
        if place not in names:
            return None
        field = f"reach{list(names).index(place)}"
        return f"{cells[holder]}{field}" if isinstance(holder, Port) else field

    @staticmethod
    def with_cells(text: str, fields: Sequence[tuple[str, str]]) -> str:
        """A record label, for ``shape=Mrecord``, of ``text`` above a row of cells,
        each ``(field, name)`` a cell headed by the name, as a subnet place shows a
        cell per port (``subnet_place``): ``{Rank\\n(Taxi)|{<reach0> Driver|<reach1>
        Log}}``. Each part is escaped for a record (``record_text``)."""
        cells = "|".join(f"<{field}> " + NodeLabel.record_text(name) for field, name in fields)
        return "{" + NodeLabel.record_text(text) + "|{" + cells + "}}"

    @staticmethod
    def subnet_place(
        node: SubnetPlace, reached: Optional[Mapping[PlaceKey, Sequence[str]]] = None,
        criteria: Sequence[CompletionCriterion] = (), read_whole: AbstractSet[str] = frozenset(),
    ) -> str:
        """An encapsulated subnet place's record label, for ``shape=Mrecord`` (a box with
        rounded corners): its name as the title, the template that built its
        subnet below it when there is one, as a place shows its type, and the
        subnet's caption line below that when it has one (``net_caption``), then one
        cell per port, in the subnet's order, with the port's name and its count, or, of a
        quantitative place, its kind and its number (``quantity_lines``), and between the two the
        completion ``criteria`` of the net drawn that name the port. An
        arc ends at a port's cell through the cell's field (``port_cells``). A port
        whose tokens carry nets that a reach names (``reached``, as
        ``reached_places`` gives it) holds a cell for each of those places under
        its name, as a place does (``with_cells``). An arc that reads the whole subnet
        (``read_whole``) ends at the head, where the name is."""
        title = node.name if node.subnet.template is None else f"{node.name}\n({node.subnet.template})"
        caption = NodeLabel.net_caption(node.subnet)
        if caption is not None:
            title = f"{title}\n{caption}"
        head = ("<whole> " if node.name in read_whole else "") + NodeLabel.record_text(title)
        each = []
        for index, port in enumerate(node.ports):
            named = [each for each in criteria if each.place == Port(node.name, port.name)]
            held = NodeLabel.quantity_lines(port, limits=False, criteria=named) if isinstance(port, QuantitativePlace) else [
                *(NodeLabel.criterion_line(each, port) for each in named), str(len(port.tokens)),
            ]
            words = NodeLabel.record_text("\n".join([port.name, *held]))
            inner = (reached or {}).get(Port(node.name, port.name), ())
            if inner:
                row = "|".join(
                    f"<port{index}reach{position}> " + NodeLabel.record_text(name) for position, name in enumerate(inner)
                )
                each.append(f"{{<port{index}> {words}|{{{row}}}}}")
            else:
                each.append(f"<port{index}> {words}")
        cells = "|".join(each)
        return "{" + head + "}" if not cells else "{" + head + "|{" + cells + "}}"

    @staticmethod
    def filter_label(filter: Filter) -> str:
        """An arc's filter as a reader writes one, the words petritype-dot and the
        viewer's inspector use: a comparison as ``weight > 20.5`` or, with a net
        parameter, ``weight > $limit``, a value as JSON writes it, so the string
        ``class = "Bird"`` and the value ``flying = true`` cannot be mistaken;
        ``zone in {7, 9}``; ``courier absent`` and ``courier present``; a
        ``nothing in flight inside``; a designer's filter by its name, ``even_zone``,
        and one over all as ``two_heaviest over all``; and ``all_of`` as its
        filters joined by ``and``, an inner one in brackets."""

        def spelt(value: Any) -> str:
            return json.dumps(value, ensure_ascii=False)

        signs = {
            "equal": "=", "not_equal": "!=", "less_than": "<", "at_most": "<=", "greater_than": ">", "at_least": ">=",
        }
        function = filter.function
        if function == "all_of":
            return " and ".join(
                f"({NodeLabel.filter_label(each)})" if each.function == "all_of" else NodeLabel.filter_label(each)
                for each in filter.filters or ()
            )
        if function == "one_of":
            return f"{filter.key} in {{{', '.join(spelt(value) for value in filter.values or ())}}}"
        if function == NOTHING_IN_FLIGHT_INSIDE:
            return NOTHING_INSIDE
        if function in ("absent", "present"):
            return f"{filter.key} {function}"
        if filter.key is not None:
            against = f"${filter.parameter}" if filter.parameter is not None else spelt(filter.value)
            return f"{filter.key} {signs[function]} {against}"
        return f"{function} over all" if filter.over is not None else function

    @staticmethod
    def arc_port(
        arc: Any, cells: Mapping[PlaceKey, str], reached: Optional[Mapping[PlaceKey, Sequence[str]]] = None,
    ) -> dict[str, str]:
        """The attribute that ends an arc on a port at the port's cell, and one that reads a whole subnet at the head of its box: the arc's
        tail for an input arc, a non-consuming one included, its head for an
        output arc; nothing for an arc on a place of the net's own. A reach
        entry's arrow ends at the cell of its place (``reach_cell``, ``reached`` as
        ``reached_places`` gives it): its head for what the transition function
        puts, its tail for what it removes."""
        if isinstance(arc, RustworkxReachArcData):
            cell = NodeLabel.reach_cell(arc.place, arc.entry.place, reached or {}, cells)
            if cell is None:
                return {}
            return {"headport": cell} if arc.puts else {"tailport": cell}
        if isinstance(arc, RustworkxOutputArcData):
            cell = cells.get(arc.place)
            return {"headport": cell} if cell is not None else {}
        cell = cells.get(arc.place) if isinstance(arc, RustworkxInputArcData) else None
        return {"tailport": cell} if cell is not None else {}


class ArcMarks:
    """How an input arc that takes, reads or inhibits is drawn, as the viewer draws
    it: no words on the arc but those below and, where it shares its place
    (below), its name, which the viewer does not write, and one number at most,
    each part of it saying one thing.

    - The head, at the transition, says what the arc does: an arrowhead for an
      arc that takes or reads, a small hollow circle (``odot``) for an inhibitor
      arc.
    - The line says whether tokens stay and whether there is a filter: solid in
      the full colour, black, for an arc that takes; dotted and fainter, dim grey,
      for one that leaves its tokens, a read arc or an inhibitor arc; dashed for a
      filter; a dash and a dot by turns for a filter on an arc whose tokens stay.
      Graphviz has no such style, so that line is a series of coloured and
      transparent segments (``dash_dot``), each a fraction of the arc's length.
    - The tail, at the place, says how many: nothing for one token, handed as
      itself; the number wherever the arc declares ``list_of``, a 1 included, so
      that a number says the transition function is handed a list, and an inhibitor
      arc's count above 1 (``taillabel``); the amount an arc takes from a
      quantitative place, reads there or is inhibited by, where it is not 1, or the name of the
      amount it takes, with the limits it declares, ``extent 0..5`` (``amount_label``); a small square for all (``arrowtail``),
      hollow for a least of 0 and filled for a least of 1 or more. A higher least
      is written beside the filled square, since Graphviz cannot write inside an
      arrow's shape. A survey of an amount has the square too, hollow where it declares no
      least and else filled, its least always beside it. A bare number is exact and a number at a square a least; an
      arc that takes all up to a most writes both there, ``0..5``, a net parameter in angle brackets. An
      arc that cancels what is reserved in the nets its tokens carry writes
      ``cancels reserved`` there too, on a line of its own above the number, as an
      output arc writes ``passes on``; and an arc whose tokens its transition's
      binding function chooses writes ``chosen``, on a line of its own above the
      number and below ``cancels reserved``. An arc whose filter, or one it joins, is
      ``Filters.nothing_in_flight_inside`` writes ``nothing in flight inside`` below those.

    What the filter is, and that the binding function chooses the arc's tokens,
    each a line, is the arc's ``tooltip``. An arc that takes or reads and
    shares its place with another arc of its transition that takes or reads has
    its name written at it (``name_of``), as has an output arc that shares its
    place with another output arc of its transition.

    An output arc is a plain black line whose head, at the place, says what it
    declares (``of_output``): nothing for one new token; how many otherwise
    (``Arcs.count_words``), and above that, on a line of its own, ``passes on``
    and the input arc whose tokens it passes on, where the number is left out
    when it is as many as that arc took; and, into a quantitative place, the amount
    it puts, where that is not 1, or that amount's name, as an input arc writes it, or its least and its most, ``0.0..2.0``, where it leaves
    that to the transition function, with ``rechecked when landing`` on a line above where they
    are checked again as a firing lands.

    An arc's reach is drawn as arrows between its transition and a cell for each
    place reached on the place that holds the nets (``of_reach``,
    ``NodeLabel.reached_places``): one into the cell for what the transition
    function puts there, and one out of it for what it removes, each a plain black
    line that writes its number at the cell as an arc of the same numbers
    would."""

    @staticmethod
    def of(arc: InputArc, fired: bool = False, chosen: bool = False) -> dict[str, str]:
        """The Graphviz attributes of ``arc``, recoloured magenta when its
        transition fired last (``fired``), as every arc that takes or reads is;
        an arc that takes is then drawn thicker. ``chosen`` where its transition's
        binding function chooses its tokens (``BindingFunctions.arcs_of``)."""
        stays = arc.does != "take"
        colour = "magenta" if fired else ("dimgray" if stays else "black")
        attrs: dict[str, str] = {}
        if arc.filter is not None and stays:
            attrs["color"] = ArcMarks.dash_dot(colour)
        else:
            attrs["color"] = colour
            if arc.filter is not None:
                attrs["style"] = "dashed"
            elif stays:
                attrs["style"] = "dotted"
        attrs["penwidth"] = "2" if fired and not stays else "1"
        head = "odot" if arc.does == "inhibit" else ("normal" if stays else None)
        if head is not None:
            attrs["arrowhead"] = head
        if arc.amount == "all":
            attrs["dir"] = "both"
            attrs["arrowtail"] = "obox" if arc.at_least is None else "box"
            if arc.at_least is not None:
                attrs["taillabel"] = f'"{arc.at_least!r}"'
        elif arc.amount is not None:
            if arc.amount != 1:
                attrs["taillabel"] = ArcMarks.amount_label(arc)
        elif arc.list_of == "all":
            attrs["dir"] = "both"
            attrs["arrowtail"] = "obox" if arc.at_least == 0 else "box"
            limits = ArcMarks.limits(arc)
            if limits is not None:
                attrs["taillabel"] = limits
        elif arc.list_of is not None:
            attrs["taillabel"] = str(arc.list_of)
        elif arc.does == "inhibit" and arc.count != 1:
            attrs["taillabel"] = str(arc.count)
        above = [words for words, marked in (
            ("cancels reserved", arc.cancels_reserved), ("chosen", chosen),
            (NOTHING_INSIDE, arc.filter is not None and arc.filter.asks_inside),
        ) if marked]
        if above:
            number = attrs.get("taillabel")
            words = "\n".join([*above, *([] if number is None else [number.strip('"')])])
            attrs["taillabel"] = f'"{NodeLabel.quoted_text(words)}"'
        tooltip = [
            *([] if arc.filter is None else [NodeLabel.filter_label(arc.filter)]),
            *(["chosen: the transition's binding function chooses the tokens it takes"] if chosen else []),
        ]
        if tooltip:
            attrs["tooltip"] = NodeLabel.quoted_text("\n".join(tooltip))
        return attrs

    @staticmethod
    def limits(arc: InputArc) -> Optional[str]:
        """The limits of ``arc``, which takes or reads all tokens, as its tail writes them,
        quoted where a net parameter in angle brackets is among them: a least above 1 alone,
        ``2``, or with a most both, ``0..5``, ``2..<load>``; ``None`` for neither."""
        least, most = [f"<{limit.name}>" if isinstance(limit, Parameter) else limit for limit in (arc.at_least, arc.at_most)]
        if most is None and least in (0, 1):
            return None
        written = f"{least}" if most is None else f"{least}..{most}"
        return f'"{NodeLabel.quoted_text(written)}"' if "<" in written else written

    @staticmethod
    def amount_label(arc: Union[InputArc, OutputArc]) -> str:
        """The amount of ``arc`` as its end at a quantitative place writes it, quoted: a number,
        ``2.0``, or its name, ``extent``, and after that the least and the most it declares, where
        it declares either, ``extent 0..5``, ``extent 2..any``, a net parameter in angle brackets."""
        if not isinstance(arc.amount, str):
            return f'"{arc.amount!r}"'
        least, most = [f"<{limit.name}>" if isinstance(limit, Parameter) else limit for limit in (arc.at_least, arc.at_most)]
        limits = "" if most is None and least in (None, 0) else f" {0 if least is None else least}..{'any' if most is None else most}"
        return f'"{NodeLabel.quoted_text(arc.amount + limits)}"'

    @staticmethod
    def output_label(arc: Union[OutputArc, Reach], passes_on_arc: Optional[InputArc] = None) -> Optional[str]:
        """What an output arc declares, or a reach entry puts, as its head writes
        it: ``passes on parcels`` on a line above the number, the number left out
        where it is the default, as many as that arc took, a count of 1 included
        where that arc takes a fixed 1; the number alone, ``3``, ``as many as
        parcels``, ``0..1``, ``1..any``, for one that passes nothing on, ``0..any``
        for a reach entry that states no number, and ``None`` for one token, a
        count of 1 included. ``passes_on_arc`` is the input arc it passes on, as
        its transition declares it, needed only for a count of 1 on one that passes
        on: ``ValueError`` without it there, and for an input arc of another name."""
        number = Arcs.count_words(arc)
        if arc.passes_on is None:
            return None if number == "1" else number
        said = f"output arc {arc.name!r}" if isinstance(arc, OutputArc) else f"the reach of {arc.place!r}"
        if passes_on_arc is not None and passes_on_arc.name != arc.passes_on:
            raise ValueError(
                f"{said} passes on the tokens of input arc {arc.passes_on!r}, not of "
                f"{passes_on_arc.name!r}: give that arc"
            )
        if arc.count == 1 and passes_on_arc is None:
            raise ValueError(
                f"{said} passes on the tokens of input arc {arc.passes_on!r} with a count of 1, "
                f"which is drawn only where that arc does not take a fixed 1: give passes_on_arc"
            )
        default = number == f"as many as {arc.passes_on}" or (
            arc.count == 1 and passes_on_arc is not None and Arcs.weight(passes_on_arc) == 1
        )
        return f"passes on {arc.passes_on}" if default else f"passes on {arc.passes_on}\n{number}"

    @staticmethod
    def of_output(arc: OutputArc, passes_on_arc: Optional[InputArc] = None) -> dict[str, str]:
        """The Graphviz attributes that say what an output arc declares: its
        ``output_label`` as the ``headlabel``, at the place, where an input arc
        writes its number at its tail; nothing for one new token.
        ``passes_on_arc`` is as for ``output_label``. An amount is written so too, where it
        is not 1."""
        if arc.amount is not None:
            return {} if arc.amount == 1 else {"headlabel": ArcMarks.amount_label(arc)}
        label = ArcMarks.output_label(arc, passes_on_arc)
        if arc.recheck_limits_when_landing:
            label = f"{RECHECKED}\n{label}"
        return {} if label is None else {"headlabel": f'"{NodeLabel.quoted_text(label)}"'}

    @staticmethod
    def of_reach(edge: RustworkxReachArcData, fired: bool = False) -> dict[str, str]:
        """The Graphviz attributes of a reach entry's arrow, a plain line, black, or
        magenta and thicker when its transition fired last (``fired``), whose
        direction shows the movement. It writes its number at the cell, as an arc
        of the same numbers would and with no sign: what the transition function
        puts, at the head of the arrow into the cell, as an output arc writes it
        (``output_label``), ``passes on bus`` included, and ``0..any`` for a put of
        any number; what it removes, at the tail of the arrow out of the cell
        (``Arcs.removal_words``). Exactly one writes nothing."""
        attrs = {"color": "magenta" if fired else "black", "penwidth": "2" if fired else "1"}
        if edge.puts:
            label = ArcMarks.output_label(edge.entry, edge.passes_on_arc)
            if label is not None:
                attrs["headlabel"] = f'"{NodeLabel.quoted_text(label)}"'
            return attrs
        words = Arcs.removal_words(edge.entry)
        if words != "1":
            attrs["taillabel"] = f'"{NodeLabel.quoted_text(words)}"'
        return attrs

    @staticmethod
    def name_of(edge: Union[RustworkxInputArcData, RustworkxOutputArcData]) -> dict[str, str]:
        """The arc's name as its ``label``, written at it, where it shares its place
        with another arc of its transition as ``shares_its_place`` says; nothing
        otherwise. The text is escaped and left without quotes: rustworkx's
        ``to_dot`` quotes a ``label`` itself, and no other attribute."""
        return {"label": NodeLabel.quoted_text(edge.arc.name)} if edge.shares_its_place else {}

    @staticmethod
    def of_edge(edge: Any) -> dict[str, str]:
        """``of`` for an edge of a net's rustworkx graph that is an input arc, in its
        resting colours, ``of_output`` for an output arc and ``of_reach`` for a
        reach entry's arrow, each arc with its name where it shares its place
        (``name_of``)."""
        if isinstance(edge, RustworkxInputArcData):
            return {**ArcMarks.of(edge.arc, chosen=edge.chosen), **ArcMarks.name_of(edge)}
        if isinstance(edge, RustworkxOutputArcData):
            return {**ArcMarks.of_output(edge.arc, edge.passes_on_arc), **ArcMarks.name_of(edge)}
        if isinstance(edge, RustworkxReachArcData):
            return ArcMarks.of_reach(edge)
        return {}

    @staticmethod
    def dash_dot(colour: str, repeats: int = 7) -> str:
        """A Graphviz colour list that draws a line in ``colour`` as a dash and a
        dot by turns: ``repeats`` dashes, dots and gaps, the gaps transparent,
        and a last dash, the fractions adding up to the whole arc. Quoted, since
        rustworkx writes a value as given and ``dot`` reads ``;`` as the end of a
        statement."""
        dash, gap, dot = 0.07, 0.025, 0.012
        last = round(1 - repeats * (dash + gap + dot + gap), 3)
        if last <= 0:
            raise ValueError(f"{repeats} repeats of a dash and a dot do not fit on one arc")
        parts = [f"{colour};{dash}", f"transparent;{gap}", f"{colour};{dot}", f"transparent;{gap}"] * repeats
        return '"' + ":".join([*parts, f"{colour};{last}"]) + '"'


class RustworkxToGraphviz:

    @staticmethod
    def type_relationship_edges(
        function_node_indices: NodeIndex,
        functions: Sequence[FunctionWithAnnotations],
        type_node_indices: NodeIndices,
        types: Sequence[TypeVariableWithAnnotations],
        edges_type_to_type: dict[tuple[tuple[TypeName, TypeName], TypeRelationship]],
        edges_type_to_function: dict[tuple[tuple[TypeName, FunctionFullName], TypeRelationship]],
        edges_function_to_type: dict[tuple[tuple[FunctionFullName, TypeName], TypeRelationship]],
    ) -> tuple[NamesToTypeRelationships, TypeNamesToNodeIndices, FunctionNamesToNodeIndices]:
        function_names_to_node_indices = {
            function.function_full_name: node_index
            for node_index, function in zip(function_node_indices, functions)
        }
        type_names_to_node_indices = {
            type_.name: node_index
            for node_index, type_ in zip(type_node_indices, types)
        }
        names_to_node_indices = SafeMerge.dictionaries(function_names_to_node_indices, type_names_to_node_indices)
        type_to_type_relationship_edges = RustworkxGraph.type_relationship_edges(
            node_names_to_type_relationships=edges_type_to_type,
            node_names_to_node_indices=names_to_node_indices
        )
        type_to_function_relationship_edges = RustworkxGraph.type_relationship_edges(
            node_names_to_type_relationships=edges_type_to_function,
            node_names_to_node_indices=names_to_node_indices
        )
        function_to_type_relationship_edges = RustworkxGraph.type_relationship_edges(
            node_names_to_type_relationships=edges_function_to_type,
            node_names_to_node_indices=names_to_node_indices
        )
        type_relationship_edges = (
            type_to_type_relationship_edges + type_to_function_relationship_edges + function_to_type_relationship_edges
        )
        return type_relationship_edges, type_names_to_node_indices, function_names_to_node_indices

    @staticmethod
    def digraph(
        *,
        types: Sequence[TypeVariableWithAnnotations],
        functions: Sequence[FunctionWithAnnotations],
        edges_type_to_function: TypeToFunctionEdges,
        edges_function_to_type: FunctionToTypeEdges,
        edges_type_to_type: TypeToTypeEdges,
    ) -> tuple[PyDiGraph, TypeNamesToNodeIndices, FunctionNamesToNodeIndices, NamesToTypeRelationships]:
        graph = PyDiGraph()
        function_node_indices: NodeIndices = graph.add_nodes_from(functions)
        type_node_indices: NodeIndices = graph.add_nodes_from(types)
        type_relationship_edges, type_names_to_node_indices, function_names_to_node_indices = \
            RustworkxToGraphviz.type_relationship_edges(
                function_node_indices=function_node_indices,
                functions=functions,
                type_node_indices=type_node_indices,
                types=types,
                edges_type_to_type=edges_type_to_type,
                edges_type_to_function=edges_type_to_function,
                edges_function_to_type=edges_function_to_type,
            )
        graph.add_edges_from(type_relationship_edges)
        return graph, type_names_to_node_indices, function_names_to_node_indices, type_relationship_edges

    @staticmethod
    def node_name(node_data: Union[FunctionWithAnnotations, TypeVariableWithAnnotations]) -> str:
        if isinstance(node_data, FunctionWithAnnotations):
            return node_data.function_full_name
        elif isinstance(node_data, TypeVariableWithAnnotations):
            return node_data.name
        else:
            raise ValueError(f"Unexpected node data type: {type(node_data)}")

    @staticmethod
    def node_attr_fn(node):
        return {
            "label": RustworkxToGraphviz.node_name(node),
            'color': 'lightblue' if isinstance(node, TypeVariableWithAnnotations) else 'lightgreen',
            'style': 'filled'
        }

    @staticmethod
    def edge_value_to_colour(value: str) -> str:
        value_to_colour = {
            TypeRelationship.CONTAINS_AS_SUBTYPE.value: 'deepskyblue',

            TypeRelationship.PARENT_OF.value: 'grey',
            TypeRelationship.CONTAINS_AS_ATTRIBUTE_SUBTYPE.value: 'blue',
            TypeRelationship.CONTAINS_AS_ATTRIBUTE_TYPE.value: 'purple',

            TypeRelationship.RETURN_CONTAINS_THIS_AS_SUBTYPE.value: "orange",
            TypeRelationship.RETURNS_EXACTLY_THIS_TYPE.value: "deeppink",

            TypeRelationship.TAKES_AS_EXACT_TYPE_OF_ARGUMENT.value: "green",
            TypeRelationship.TAKES_AS_SUBTYPE_OF_ARGUMENT.value: "lightgreen",
        }
        return value_to_colour.get(value, 'red')

    @staticmethod
    def edge_attr_fn(edge):
        return {
            'label': edge.value,
            'color': RustworkxToGraphviz.edge_value_to_colour(edge.value)
        }

    @staticmethod
    def activation_coloured_attr_functions(
        net: Net,
        token_summariser=NodeLabel.default_token_summariser,
        filter: Optional[Filter] = None,
    ) -> tuple[
        Callable[[Union[Place, Transition]], dict[str, Union[str, int, float, bool]]],
        Callable[[str], dict[str, Union[str, int, float, bool]]]
    ]:
        """The node and arc attribute functions for the drawing of a net.

        The transition whose firing landed last (``Net.last_landed``) is outlined in magenta,
        and so are the places its arcs touch, with those arcs: the place of every input arc
        but an inhibitor arc, and the place of every output arc, whether or not that firing
        put a token there. A transition with a firing in flight is drawn gold instead, and
        one with a firing reserved and none in flight is filled ``lightgoldenrod1`` and
        keeps its outline. A token a firing holds is marked in its place's list, and a
        token a reservation took stays drawn there, marked (``NodeLabel.default_place``).
        With a ``filter`` every place lists only the tokens it keeps and says how many it hides
        (``NodeLabel.default_place``).

        A quantitative place is a circle that fills as a level where it declares a capacity,
        and shows its number alone where it declares none
        (``NodeLabel.quantitative_place``); a ``filter`` hides no number.

        A place that a completion criterion of the net names says what each declares, under its
        limits (``NodeLabel.criterion_line``), a port of a subnet place in its cell.

        A subnet place is drawn closed, as one box with rounded corners holding a cell per
        port with the port's name and count (``NodeLabel.subnet_place``); an arc on a port
        ends at the port's cell, and the box is outlined when the last firing touched one of
        its ports. Filters apply per net, so the cells count every token: a port is filtered
        in its subnet's own drawing, where it is drawn as the port of any net is.

        A port of the net drawn, a place it marks ``port=True``, has one dotted outline, as
        petritype-dot draws one: ``dotted`` is added to its ``style``
        (``NodeLabel.add_style``), so it is drawn ``"filled,dotted"`` and stays filled. A
        second ring looked like a place inside a place, and nothing is drawn as if nested
        unless it is a nested net. A place of a net declared exposed (``net.exposed``),
        which takes tokens from outside at every place, has a dashed outline, ``dashed``
        added in the same way, so it is drawn ``"filled,dashed"``; a port of an exposed net is dotted and not dashed, never both, its
        mark as a port winning. A subnet place's box is drawn as before, the subnet's own
        drawing showing its ports and whether it is exposed. These marks are kept few and quiet
        so that the activations, the outlines of the last firing, and the tokens moving are
        what catch the eye. An attribute function that wraps this one keeps the dots and the
        dashes when it adds a style keyword of its own with ``NodeLabel.add_style`` and loses
        them when it sets ``style`` outright; its ``fillcolor``, ``color`` and ``penwidth``
        leave them as they are.

        An input arc is drawn by its head, its line and its tail, with no words on it, and
        its filter in its tooltip (``ArcMarks``). It is recoloured magenta
        when its transition fired last, but for an inhibitor arc, which touches nothing, and
        whose place the outline of the last firing leaves out unless another arc of the
        transition is on it.

        A place whose tokens carry nets that an arc's reach names is drawn as a box with
        rounded corners, its label above a cell for each place reached, in the order first
        named (``NodeLabel.reached_places``, ``NodeLabel.with_cells``), as a subnet place
        shows its ports; a port of a subnet place so reached holds those cells under its
        name. Each entry of the reach is an arrow between the transition and its cell, into
        the cell for what the transition function puts and out of it for what it removes
        (``ArcMarks.of_reach``), recoloured magenta with the arc that takes the tokens.
        """
        EncapsulatedNets.ensure_may_read(net, "drawing it")

        # The places by the keys the arcs name them by, a port by its pair.
        magenta_outlined_places: set[PlaceKey] = set()
        magenta_outlined_transition = net.last_landed
        fired = net.transition_named(net.last_landed) if net.last_landed is not None else None
        if fired is not None:
            magenta_outlined_places |= {arc.place for arc in fired.inputs if arc.does != "inhibit"}
            magenta_outlined_places |= {arc.place for arc in fired.outputs}
        cells = NodeLabel.port_cells(net.places)
        reached = NodeLabel.reached_places(net.transitions)
        read_whole = NodeLabel.read_whole(net.transitions)
        criteria: dict[PlaceKey, list[CompletionCriterion]] = {}
        for criterion in net.completion_criteria:
            criteria.setdefault(criterion.place, []).append(criterion)
        # The transitions with a firing reserved, and each token a reservation took, with
        # its place, to be drawn in that place.
        reservations = NetOperations.firings_reserved(net)
        reserved_transitions = {reservation.transition for reservation in reservations}
        reserved_taken: dict[PlaceKey, list[tuple[Any, int, Optional[Mapping[str, Any]]]]] = {}
        for reservation in reservations:
            for position, (token, value) in enumerate(zip(reservation.tokens, reservation.values)):
                if token.does != "read":
                    keys = reservation.keys[position] if position < len(reservation.keys) else None
                    reserved_taken.setdefault(token.place, []).append((value, reservation.firing, keys))

        def held(place: Place) -> dict[int, list[int]]:
            """The firings that hold each token of ``place`` that one holds, by its id."""
            found: dict[int, list[int]] = {}
            for token_id in place.token_ids:
                holders = NetOperations.token_held_by(net, place.name, token_id)
                if holders:
                    found[token_id] = [holder.firing for holder in holders]
            return found

        def node_attr_fn(node):
            if isinstance(node, Place):
                text = NodeLabel.place_text(
                    node, token_summariser, filter, net.params, held(node), reserved_taken.get(node.name, ()),
                    criteria.get(node.name, ()),
                )
                inner = reached.get(node.name, ())
                attrs = {
                    "label": NodeLabel.escape_quoted(text),
                    'fillcolor': 'deepskyblue',
                    'style': 'filled',
                    'shape': 'oval',
                    'color': 'black',  # default outline color
                    'penwidth': '1'
                }
                if inner:
                    # A cell for each place of its tokens' nets a reach names.
                    attrs["label"] = NodeLabel.with_cells(text, [(f"reach{at}", name) for at, name in enumerate(inner)])
                    attrs["shape"] = "Mrecord"
                if node.port:
                    NodeLabel.add_style(attrs, 'dotted')  # a port of this net, dotted in an exposed net too
                elif net.exposed:
                    NodeLabel.add_style(attrs, 'dashed')  # an exposed net: written from outside at any place
                if node.name in magenta_outlined_places:
                    attrs['color'] = 'magenta'
                    attrs['penwidth'] = '2'
                return attrs
            elif isinstance(node, QuantitativePlace):
                return {**NodeLabel.quantitative_place(node, net.exposed, criteria.get(node.name, ())), "color": "black", "penwidth": "1"}
            elif isinstance(node, SubnetPlace):
                attrs = {
                    "label": NodeLabel.subnet_place(node, reached, net.completion_criteria, read_whole),
                    'fillcolor': 'lightskyblue',
                    'style': 'filled',
                    'shape': 'Mrecord',
                    'color': 'black',
                    'penwidth': '1'
                }
                if node.name in magenta_outlined_places or any(Port(node.name, port.name) in magenta_outlined_places for port in node.ports):
                    attrs['color'] = 'magenta'
                    attrs['penwidth'] = '2'
                return attrs
            elif isinstance(node, Transition):
                failing = Retries._resolved(net, node)
                attrs = {
                    "label": NodeLabel.default_transition(node, failing),
                    "tooltip": NodeLabel.transition_tooltip(node, failing),
                    'fillcolor': 'lightgreen',
                    'style': 'filled',
                    'shape': 'box',
                    'color': 'black',  # default outline color
                    'penwidth': '1'
                }
                NodeLabel._name_params(attrs, NetOperations._params_named(net, node))
                if node.name in net.in_flight:
                    # A firing of it is in flight (concurrent mode): drawn as working.
                    attrs['fillcolor'] = 'gold'
                    attrs['color'] = 'darkorange'
                    attrs['penwidth'] = '2'
                else:
                    if node.name in reserved_transitions:
                        # A firing reserved, waiting for its launch; its outline is as ever.
                        attrs['fillcolor'] = 'lightgoldenrod1'
                    if node.name == magenta_outlined_transition:
                        attrs['color'] = 'magenta'
                        attrs['penwidth'] = '3'
                return attrs
            else:
                raise ValueError("Invalid node data type.")

        def edge_attr_fn(arc: str) -> dict[str, Union[str, int, float, bool]]:

            def should_be_magenta(arc_data) -> bool:
                if isinstance(arc_data, (RustworkxInputArcData, RustworkxOutputArcData, RustworkxReachArcData)):
                    return (
                        arc_data.transition == magenta_outlined_transition
                        and arc_data.place in magenta_outlined_places
                    )
                raise ValueError(f"Invalid arc data type: {type(arc_data)}")

            # An arc on a port ends at the port's cell of its subnet place's box, and a
            # reach entry's arrow at the cell of its place.
            port = NodeLabel.arc_port(arc, cells, reached)
            if isinstance(arc, RustworkxReachArcData):
                return {**ArcMarks.of_reach(arc, should_be_magenta(arc)), **port}
            declared = arc.arc if isinstance(arc, RustworkxInputArcData) else None
            if declared is not None:
                # An inhibitor arc touches nothing, so it is never recoloured.
                fired = declared.does != "inhibit" and should_be_magenta(arc)
                return {**ArcMarks.of(declared, fired, arc.chosen), **ArcMarks.name_of(arc), **port}

            if should_be_magenta(arc):
                attrs = {'color': 'magenta', 'penwidth': '2'}
            else:
                attrs = {'color': 'black', 'penwidth': '1'}
            attrs.update(ArcMarks.of_output(arc.arc, arc.passes_on_arc))
            attrs.update(ArcMarks.name_of(arc))
            attrs.update(port)
            return attrs

        return node_attr_fn, edge_attr_fn

    @staticmethod
    def group_frames(pydigraph: PyDiGraph) -> list[tuple[str, list[NodeIndex]]]:
        """The groups of the net a rustworkx graph shows
        (``RustworkxGraph.from_net``), each with the indices of its
        nodes, read off the ``group`` of the place, subnet place or transition a
        node holds. In the net's order (``Net.groups``), since the
        graph holds the places in declaration order and then the transitions.
        Empty for a net with no groups."""
        frames: dict[str, list[NodeIndex]] = {}
        for index in pydigraph.node_indices():
            group = getattr(pydigraph[index], "group", None)
            if group is not None:
                frames.setdefault(group, []).append(index)
        return list(frames.items())

    @staticmethod
    def dot_source(
        pydigraph: PyDiGraph,
        node_attr_fn: Optional[Callable] = None,
        edge_attr_fn: Optional[Callable] = None,
        graph_attr: Optional[dict[str, str]] = None,
    ) -> str:
        """The Graphviz source of a net's rustworkx graph: what ``to_dot`` writes,
        with each group drawn as a cluster, a dotted frame whose title is the
        group's name, holding the group's places, subnet places and transitions,
        the clusters in the groups' order. The frame is dotted, not
        dashed, so that it is not mistaken for the longer dashes of an
        exposed net's places. A frame is named by its position
        (``cluster_0``, ``cluster_1``, ...) and its title is quoted
        (``NodeLabel.quoted_text``), so no character of a group's name reaches
        the drawing's syntax. A net with no groups gets ``to_dot``'s source as it
        is. A net that settles a conflict other than by its first declared transition
        has its caption line under it (``NodeLabel.caption``, from the graph's
        ``attrs``), unless ``graph_attr`` gives a ``label``."""
        attrs = getattr(pydigraph, "attrs", None)
        caption = (
            NodeLabel.caption(attrs.get("tie_break", "first_declared"), attrs.get("selector"))
            if isinstance(attrs, dict) else None
        )
        if caption is not None and "label" not in (graph_attr or {}):
            graph_attr = {**(graph_attr or {}), "label": f'"{NodeLabel.quoted_text(caption)}"', "labelloc": "b"}
        source = pydigraph.to_dot(node_attr_fn, edge_attr_fn, graph_attr)
        frames = RustworkxToGraphviz.group_frames(pydigraph)
        if not frames:
            return source
        body = source.rstrip()
        if not body.endswith("}"):
            raise ValueError("to_dot wrote no closing brace to put the groups' frames before")
        clusters = "".join(
            f'subgraph cluster_{position} {{\nlabel="{NodeLabel.quoted_text(name)}";\nstyle=dotted;\n'
            + "".join(f"{index};\n" for index in members)
            + "}\n"
            for position, (name, members) in enumerate(frames)
        )
        return body[:-1] + clusters + "}\n"

    @staticmethod
    def draw(
        pydigraph: PyDiGraph,
        node_attr_fn: Optional[Callable] = None,
        edge_attr_fn: Optional[Callable] = None,
        graph_attr: Optional[dict[str, str]] = None,
        method: str = "dot",
    ):
        """A net's rustworkx graph drawn as a PIL image from ``dot_source``, so its
        groups are framed; for a net with no groups, the image
        ``rustworkx.visualization.graphviz_draw`` makes. ``method`` is the Graphviz
        layout program: ``dot``, ``neato``, ``fdp``, ``sfdp``, ``twopi`` or
        ``circo``."""
        from PIL import Image  # the viz extra's, needed only to draw

        if method not in LAYOUT_PROGRAMS:
            raise ValueError(f"method is one of {', '.join(LAYOUT_PROGRAMS)}, not {method!r}")
        source = RustworkxToGraphviz.dot_source(pydigraph, node_attr_fn, edge_attr_fn, graph_attr)
        try:
            result = subprocess.run(
                [method, "-T", "png"], input=source.encode("utf-8"), capture_output=True, check=True,
            )
        except FileNotFoundError as error:
            raise RuntimeError(
                f"Graphviz's {method!r} is not on PATH; drawing needs the Graphviz programs installed"
            ) from error
        return Image.open(io.BytesIO(result.stdout))


# The Graphviz layout programs ``RustworkxToGraphviz.draw`` runs, as graphviz_draw takes them.
LAYOUT_PROGRAMS = ("dot", "neato", "fdp", "sfdp", "twopi", "circo")
