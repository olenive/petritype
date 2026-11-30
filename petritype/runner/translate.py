"""From a petritype net to the protocol's vocabulary: type names, token labels and
colours, JSON forms, transition detail and topology, and the controls and place
styles a net declares beside it.

Moved from petritype-server's ``worker/net_runner.py`` and ``engine.py`` (the
label rule, ``.color`` resolution, signature introspection, ``inject``
decoding), minus what the protocol dropped: layout, ``id(token)`` ids and
``Type@timestamp_hash`` spellings.
"""

from __future__ import annotations

import inspect
import json
from typing import Any, Callable, Optional, Union, get_origin, get_type_hints

from pydantic import BaseModel

from petritype.core import serialisation as _serialisation
from petritype.core.events import PathStep, PlaceKey, Port
from petritype.core.executable_graph_components import (
    DrainEdge, ExecutableGraph, ListPlaceNode, MapPlaceNames, MutateWhereEdge, NestedNets, ReadAllEdge,
    ReadWhereEdge, SubnetPlaceNode, SurveyEdge, TakeWhereEdge, _Refusals,
)
from petritype.core.keys import Clause, Filter, Keys, is_key_value
from petritype.core.serialisation import JsonForm
from petritype.core.type_comparisons import CompareTypes
from petritype.core.type_names import TypeNames
from petritype.runner import protocol as wire
from petritype.runner.protocol import ErrorCode, ProtocolError


# The wire cap on a label, in Unicode scalar values, *including* the marker
# (PROTOCOL.md §5.3): a cut label is 997 characters of text plus "...".
LABEL_CAP = 1000
CUT_MARKER = "..."

# Friendly colour names a token's ``.color`` may use, resolved here so a viewer
# never needs the table (the server's table, unchanged).
COLOR_NAMES = {
    "red": "#ef4444",
    "blue": "#3b82f6",
    "green": "#22c55e",
    "yellow": "#eab308",
    "purple": "#a855f7",
    "orange": "#f97316",
    "pink": "#ec4899",
    "gray": "#6b7280",
}

# The JSON-form rules live in the core now (``petritype.core.serialisation``), so
# a token saved by the library is a token the runner can inject; these names stay
# for the runner's own modules.
JSON_SCALARS = _serialisation.JSON_SCALARS

# The control kinds whose ``config.value`` is an initial value (§5.1); a button's and a
# text's ``value``, if any, stays off the wire.
KINDS_WITH_INITIAL = frozenset({"toggle", "slider", "select"})


class Labels:
    """Functions that render a token as the protocol's short ``label`` (§5.3)."""

    @staticmethod
    def cut(text: str) -> str:
        """``text`` capped at ``LABEL_CAP`` characters, marker included."""
        if len(text) <= LABEL_CAP:
            return text
        return text[: LABEL_CAP - len(CUT_MARKER)] + CUT_MARKER

    @staticmethod
    def full(token: Any) -> str:
        """The uncut rendering: the pydantic JSON dump if it works, else ``repr``.
        A model that holds a NaN or an infinity gets ``repr`` too (since
        2026-11-27): the dump writes each as ``null``, which reads as a value
        that is missing, and ``repr`` writes ``nan`` and ``inf``."""
        if isinstance(token, BaseModel):
            try:
                text = token.model_dump_json()
                # The dump can only have misstated a float where it wrote a null.
                if "null" not in text or _serialisation._unwritable_float(token.model_dump(mode="json")) is None:
                    return text
            except Exception:
                pass
        try:
            return repr(token)
        except Exception:
            return f"<{type(token).__name__}>"

    @staticmethod
    def of(token: Any) -> str:
        return Labels.cut(Labels.full(token))


class Colors:
    """Functions that resolve a token's ``.color`` to a CSS hex string."""

    @staticmethod
    def of(token: Any) -> Optional[str]:
        """A ``#``-prefixed ``.color`` as given, a known name from ``COLOR_NAMES``,
        else ``None`` (no ``color`` on the wire). The server fell back to grey for
        an unknown or missing colour; the protocol makes ``color`` optional, so
        the runner sends none rather than invent one."""
        try:
            raw = getattr(token, "color", None)
        except Exception:
            return None
        if not raw or not isinstance(raw, str):
            return None
        if raw.startswith("#"):
            return raw
        return COLOR_NAMES.get(raw.lower())


class Places:
    """Functions that name a place on the wire. A net names a place of its own
    by its name, and a port place of one of its subnet places by the pair, which
    the library spells ``Port(subnet place, port)`` and the wire as ``port``
    beside ``place`` (PROTOCOL.md §12.7)."""

    @staticmethod
    def ref(key: PlaceKey) -> Union[str, dict]:
        """A place where the wire names it by position, in a ``consumed`` or
        ``produced`` entry: its name, or ``{"place", "port"}`` for a port."""
        return {"place": key.place, "port": key.port} if isinstance(key, Port) else key

    @staticmethod
    def split(key: PlaceKey) -> tuple[str, Optional[str]]:
        """``(place, port)`` for an object that names a place: the port ``None``
        for a place of the net's own."""
        return (key.place, key.port) if isinstance(key, Port) else (key, None)

    @staticmethod
    def from_wire(raw: Any, what: str) -> PlaceKey:
        """A place a request names in a list (a filter's ``places``, ``distinct``'s
        ``places``): a name, or ``{"place", "port"}`` for a port, other keys of the
        object ignored as everywhere (§2); ``invalid_params`` for anything else."""
        if isinstance(raw, str):
            return raw
        if isinstance(raw, dict) and isinstance(raw.get("place"), str) and isinstance(raw.get("port"), str):
            return Port(raw["place"], raw["port"])
        raise ProtocolError(
            ErrorCode.INVALID_PARAMS, f'{what} is a list of place names and {{"place", "port"}} objects',
        )

    @staticmethod
    def words(key: PlaceKey) -> str:
        """A place for a message: ``'Door'``, or ``port 'Lobby' of 'Level 1'``."""
        return f"port {key.port!r} of {key.place!r}" if isinstance(key, Port) else repr(key)


class Tokens:
    """Functions that put a token on the wire."""

    @staticmethod
    def entry(
        token_id: int, token: Any, place_type_name: str, nets: Optional[list[wire.NestedNet]] = None,
        keys: Optional[dict] = None,
    ) -> wire.Token:
        """``{id, label, color?, type_name?, keys?, nets?}``; ``type_name`` only
        when the token's own type name differs from its place's; ``keys`` (§13.1)
        and ``nets`` (§12.2) as given."""
        own = type(token).__name__
        return wire.Token(
            id=str(token_id),
            label=Labels.of(token),
            color=Colors.of(token),
            type_name=own if own != place_type_name else None,
            keys=keys if keys is not None else None,
            nets=nets or None,
        )

    @staticmethod
    def keys(place: ListPlaceNode, token: Any) -> Optional[dict]:
        """The token's keys when its place declares some, else ``None``; a key
        that will not derive is left out rather than failing the read."""
        if not place.keys:
            return None
        try:
            return Keys.of(place, token)
        except Exception:
            return {}

    @staticmethod
    def nets(token: Any, prefix: tuple[wire.PathStep, ...], place: str, token_id: int) -> list[wire.NestedNet]:
        """The ``nets`` of a nested token: one entry per inner net, its path the
        path of the net the token is in (``prefix``, empty for the loaded net)
        and one step more. ``count`` is the tokens in the net's own places, its
        ports included; a subnet place holds none of its own."""
        entries = []
        for name, inner in NestedNets.of(token).items():
            entries.append(wire.NestedNet(
                name=name,
                nested_id=str(inner.net_id),
                path=[*prefix, Paths.step(place, token_id, name)],
                template=inner.template,
                count=NestedNets.token_count(inner),
            ))
        return entries

    @staticmethod
    def produced(place: PlaceKey, token_id: int, token: Any, keys: Optional[dict] = None) -> list[Any]:
        """A ``fired.produced`` element: ``[place, id, label, color?]``, or with
        ``keys`` ``[place, id, label, color | null, keys]`` (§7.1); a port's
        ``place`` is ``{"place", "port"}`` (§12.7)."""
        element: list[Any] = [Places.ref(place), str(token_id), Labels.of(token)]
        color = Colors.of(token)
        if keys is not None:
            element.extend([color, keys])
        elif color is not None:
            element.append(color)
        return element

    @staticmethod
    def json_value(token: Any) -> Any:
        """The token as plain JSON (for a serializable place). Raises if it has none."""
        return JsonForm.encode(token)


class Paths:
    """Functions over the address of an inner net, a ``path`` (PROTOCOL.md
    §12.1): a tuple of ``wire.PathStep``s, one per level from the loaded net
    down, the empty tuple being the loaded net itself. A step names a net carried
    by a token, ``{place, token, net}``, or a subnet, ``{place}``. No character
    in a name means anything, so a path is never spelt as text."""

    @staticmethod
    def step(place: str, token_id: int, net: str) -> wire.PathStep:
        """The step to the net named ``net`` in the token ``token_id`` of ``place``."""
        return wire.PathStep(place=place, token=str(token_id), net=net)

    @staticmethod
    def subnet_step(place: str) -> wire.PathStep:
        """The step to the subnet of the subnet place ``place``: the place alone."""
        return wire.PathStep(place=place)

    @staticmethod
    def parse(raw: Any) -> tuple[wire.PathStep, ...]:
        """A request's ``path`` as steps, or ``invalid_params`` for a shape that is
        not one: a value that is not a list, a step that is not an object or has
        no ``place``, a step with one of ``token`` and ``net`` without the other,
        and a step value that is not a string. Other keys of a step are ignored
        (§2). Whether the steps name a live net is the resolver's question."""
        if not isinstance(raw, list):
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS,
                f'"path" is a list of steps, one per level from the loaded net down, not {type(raw).__name__}',
            )
        steps = []
        for index, step in enumerate(raw):
            where = f"step {index} of the path"
            if not isinstance(step, dict):
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{where} is an object, not {type(step).__name__}")
            if "place" not in step:
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f'{where} has no "place"')
            for key in ("place", "token", "net"):
                if key in step and not isinstance(step[key], str):
                    raise ProtocolError(ErrorCode.INVALID_PARAMS, f'{where}: "{key}" is a string')
            if ("token" in step) != ("net" in step):
                given, missing = ("token", "net") if "token" in step else ("net", "token")
                raise ProtocolError(
                    ErrorCode.INVALID_PARAMS,
                    f'{where} has "{given}" without "{missing}": a token\'s net is named by both',
                )
            steps.append(wire.PathStep(place=step["place"], token=step.get("token"), net=step.get("net")))
        return tuple(steps)

    @staticmethod
    def of_step(step: PathStep) -> wire.PathStep:
        """A step of the library's own path (``NestedNets.walk``, ``find``, the
        ``Nested`` records and an ``InnerFiring``) as the wire spells it: the same
        place and net names, taken whole, and the token's id as a string; a step
        into a subnet the place alone."""
        if step.is_subnet:
            return Paths.subnet_step(step.place)
        return Paths.step(step.place, step.token, step.net)

    @staticmethod
    def of_steps(steps: tuple[PathStep, ...]) -> tuple[wire.PathStep, ...]:
        """A path of the library's own (``of_step``) as the wire's steps."""
        return tuple(Paths.of_step(step) for step in steps)

    @staticmethod
    def to_wire(steps: tuple[wire.PathStep, ...]) -> list[dict]:
        """The steps as JSON, for a result built as a plain dict."""
        return [step.wire() for step in steps]


class NetNames:
    """How the runner's text names a net (PROTOCOL.md §3), as a request addresses
    it and never by the library's ``#`` and net id. Each gives the net as first named
    and as named again after that (``_Refusals.words``)."""

    @staticmethod
    def loaded(name: str) -> tuple[str, str]:
        """The loaded net, by the name ``load`` gave it."""
        return f"net {name!r}", f"net {name!r}"

    @staticmethod
    def inner(graph: ExecutableGraph) -> tuple[str, str]:
        """A net inside the loaded net: by its template and nested id, or by its
        nested id alone when no template built it."""
        if graph.template is not None:
            named = f"net {graph.template!r} (nested_id {graph.net_id})"
        else:
            named = f"the net with nested_id {graph.net_id}"
        return named, named

    @staticmethod
    def not_loaded(graph: ExecutableGraph, around: bool) -> tuple[str, str]:
        """A net that is not loaded (one a factory built, say): by its template,
        or as a net that is not loaded, ``around`` saying whether it is the net
        around the one refused, which ``that net`` names again."""
        if graph.template is not None:
            named = f"net {graph.template!r} (not loaded)"
            return named, named
        return "a net that is not loaded", "that net" if around else "the net"

    @staticmethod
    def said(error: BaseException, name: Callable[[ExecutableGraph, bool], tuple[str, str]],
             act: Optional[str] = None) -> str:
        """``error``'s message: a refusal of the library's with each net named by
        ``name`` and ``act`` for what was refused when given, any other error as
        it is."""
        said = _Refusals.words(error, name, act)
        return str(error) if said is None else said


class StrictJson:
    """Validate wire input as the JSON it arrived as, in pydantic's strict mode
    (``JsonForm.validate``; the rationale is there)."""

    @staticmethod
    def validate(target: Any, value: Any) -> Any:
        return JsonForm.validate(target, value)

    @staticmethod
    def message(error: ValueError) -> str:
        return JsonForm.message(error)


class Serializable:
    """Functions that decide and use a place's JSON form (``JsonForm``)."""

    @staticmethod
    def place_type(place_type: Any) -> bool:
        return JsonForm.place_type(place_type)

    @staticmethod
    def decode(place_type: Any, payload: Any) -> Any:
        return JsonForm.decode(place_type, payload)


class Filters:
    """Functions that read a filter off the wire and write one (§13.2)."""

    @staticmethod
    def from_wire(raw: Any, place_names: Optional[set[PlaceKey]] = None) -> Filter:
        """A ``Filter`` from ``{clauses?, places?, prefix?}``; ``invalid_params``
        for a shape that is not one, ``unknown_place`` for a place not of the net.
        A ``places`` entry is a place's name or ``{"place", "port"}`` for a port
        place of one of the net's subnet places (§13.2); ``place_names`` holds
        what the net can name, ports by their ``Port`` pairs. A clause with
        ``input`` is ``invalid_params``, and the message says why: it reads the
        token a firing gets from another place, so it means something only in a
        keyed edge's filter (§13.2, since 2026-11-23)."""
        if not isinstance(raw, dict):
            raise ProtocolError(ErrorCode.INVALID_PARAMS, "a filter is an object")
        unknown = set(raw) - {"clauses", "places", "prefix"}
        if unknown:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, f"a filter has no {', '.join(map(repr, sorted(unknown)))}")
        clauses = []
        for clause in raw.get("clauses", []) or []:
            if isinstance(clause, dict) and "input" in clause:
                # A clause of a keyed edge's filter (§13.5), shown in a topology as declared.
                raise ProtocolError(
                    ErrorCode.INVALID_PARAMS,
                    'a clause with "input" compares with the token a firing gets from another place, so it '
                    "belongs only in a keyed edge's filter, not in a query or a connection's filter",
                )
            if not isinstance(clause, dict) or not isinstance(clause.get("key"), str):
                raise ProtocolError(ErrorCode.INVALID_PARAMS, 'a clause is {"key", "values"} or {"key", "param"}')
            if "param" in clause:
                if not isinstance(clause["param"], str) or "values" in clause:
                    raise ProtocolError(ErrorCode.INVALID_PARAMS, 'a clause has "values" or a string "param"')
                clauses.append(Clause(clause["key"], param=clause["param"]))
                continue
            values = clause.get("values")
            if not isinstance(values, list) or not values or not all(is_key_value(v) for v in values):
                raise ProtocolError(
                    ErrorCode.INVALID_PARAMS, 'a clause\'s "values" is a non-empty list of strings, integers or booleans',
                )
            clauses.append(Clause(clause["key"], tuple(values)))
        places = raw.get("places")
        if places is not None:
            places = Filters.places(places, place_names, '"places"')
        prefix = raw.get("prefix")
        if prefix is not None and not isinstance(prefix, str):
            raise ProtocolError(ErrorCode.INVALID_PARAMS, '"prefix" is a string')
        return Filter(tuple(clauses), places, prefix)

    @staticmethod
    def places(raw: Any, place_names: Optional[set[PlaceKey]], what: str) -> tuple[PlaceKey, ...]:
        """A list of places a request names, each a name or ``{"place", "port"}``
        (``Places.from_wire``), checked against ``place_names`` when given:
        ``unknown_place`` names the first the net does not have."""
        if not isinstance(raw, list):
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS, f'{what} is a list of place names and {{"place", "port"}} objects',
            )
        keys = tuple(Places.from_wire(entry, what) for entry in raw)
        if place_names is not None:
            missing = [key for key in keys if key not in place_names]
            if missing:
                raise ProtocolError(ErrorCode.UNKNOWN_PLACE, f"no place named {Places.words(missing[0])}")
        return keys

    @staticmethod
    def to_wire(filter: Filter) -> dict:
        """A filter as declared (§13.2): a parameter clause unevaluated, and an
        input clause as ``{key, input: {place, port?, key}}``, its place named as
        an edge names one (§13.5)."""
        out: dict = {"clauses": [Filters.clause_to_wire(c) for c in filter.clauses]}
        if filter.places is not None:
            out["places"] = [Places.ref(key) for key in filter.places]
        if filter.prefix is not None:
            out["prefix"] = filter.prefix
        return out

    @staticmethod
    def clause_to_wire(clause: Clause) -> dict:
        """``{key, values}``, ``{key, param}`` or ``{key, input: {place, port?, key}}``."""
        if clause.input is not None:
            place, port = Places.split(clause.input)
            source: dict = {"place": place}
            if port is not None:
                source["port"] = port
            source["key"] = clause.input_key
            return {"key": clause.key, "input": source}
        if clause.param is not None:
            return {"key": clause.key, "param": clause.param}
        return {"key": clause.key, "values": list(clause.values)}


class Details:
    """Functions that introspect a transition's function for ``detail``."""

    @staticmethod
    def signature(function: Callable) -> str:
        """``(parcel: Parcel) -> Sorted``: parameters with short type names and
        defaults, and the return type."""
        signature = inspect.signature(function)
        parts = []
        for name, parameter in signature.parameters.items():
            prefix = {inspect.Parameter.VAR_POSITIONAL: "*", inspect.Parameter.VAR_KEYWORD: "**"}.get(
                parameter.kind, ""
            )
            part = f"{prefix}{name}"
            if parameter.annotation is not inspect.Parameter.empty:
                part += f": {TypeNames.of(parameter.annotation)}"
            if parameter.default is not inspect.Parameter.empty:
                part += f" = {parameter.default!r}"
            parts.append(part)
        text = f"({', '.join(parts)})"
        if signature.return_annotation is not inspect.Signature.empty:
            text += f" -> {TypeNames.of(signature.return_annotation)}"
        return text

    @staticmethod
    def of(function: Callable) -> dict:
        """``{function_name, signature?, docstring?}``; a key that cannot be had is
        left out."""
        detail: dict = {"function_name": getattr(function, "__name__", None) or repr(function)}
        try:
            detail["signature"] = Details.signature(function)
        except (TypeError, ValueError):
            pass
        doc = getattr(function, "__doc__", None) if inspect.isroutine(function) else None
        if isinstance(doc, str) and doc.strip():
            detail["docstring"] = inspect.cleandoc(doc)
        return detail


class Controls:
    """Functions that put a net's declared controls on the wire and check the value a
    ``press`` carries (PROTOCOL.md §5.1, §6). A control is a ``ControlSpec`` (read by
    its fields, so this module needs no runtime import)."""

    @staticmethod
    def wire(controls: dict, graph: ExecutableGraph) -> list[wire.Control]:
        """The control-map as ``topology.controls``, in declaration order: ``node``,
        ``action`` and ``config`` left out when absent or empty, and ``config.value``
        when the kind has no initial value (``KINDS_WITH_INITIAL``). ``ValueError`` for a
        control named by the empty string (since 2026-11-28), a ``node`` that is no place
        or transition of the net or a ``config`` that is not plain JSON, and pydantic's (a ``ValueError`` too) for a kind or an action outside
        the vocabulary."""
        nodes = {place.name for place in graph.places} | {transition.name for transition in graph.transitions}
        controls_on_the_wire = []
        for name, spec in controls.items():
            if name == "":
                raise ValueError("a control is named by the empty string; a name holds at least one character")
            config = dict(spec.config or {})
            if spec.kind not in KINDS_WITH_INITIAL:
                config.pop("value", None)
            try:
                config = json.loads(json.dumps(config, allow_nan=False))
            except (TypeError, ValueError) as error:
                raise ValueError(f"control {name!r}: config is not plain JSON: {error}") from error
            if spec.node and spec.node not in nodes:
                raise ValueError(f"control {name!r} names {spec.node!r}, no place or transition of the net")
            controls_on_the_wire.append(wire.Control(
                name=name, label=spec.label, kind=spec.kind, node=spec.node or None,
                action=spec.action, config=config or None,
            ))
        return controls_on_the_wire

    @staticmethod
    def value(spec: Any, params: dict) -> Any:
        """The value a ``press`` of ``spec`` carries, checked by its kind: none for a
        ``button``, which hands ``to_command`` ``True`` (clicked, as a notebook's button
        does); a boolean for a ``toggle``; a number for a ``slider``, within
        ``config.start`` and ``config.stop`` where they are given; one of
        ``config.options`` for a ``select``; a string for a ``text``.
        ``invalid_params`` otherwise. Pydantic is not used: the JSON type is the rule,
        so ``true`` is no number and ``"3"`` no number either."""
        kind, config = spec.kind, spec.config or {}
        given, value = "value" in params, params.get("value")
        if kind == "button":
            if given:
                raise ProtocolError(ErrorCode.INVALID_PARAMS, "a button takes no value")
            return True
        if not given:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, f"a {kind} control needs a value")
        if kind == "toggle":
            if not isinstance(value, bool):
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f"a toggle's value is true or false, not {value!r}")
            return value
        if kind == "slider":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f"a slider's value is a number, not {value!r}")
            start, stop = config.get("start"), config.get("stop")
            if (start is not None and value < start) or (stop is not None and value > stop):
                raise ProtocolError(
                    ErrorCode.INVALID_PARAMS, f"{value!r} is outside the slider's range {start}..{stop}",
                )
            return value
        if kind == "select":
            options = list(config.get("options") or ())
            if not isinstance(value, str) or value not in options:
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{value!r} is not one of the options {options}")
            return value
        if kind == "text":
            if not isinstance(value, str):
                raise ProtocolError(ErrorCode.INVALID_PARAMS, f"a text's value is a string, not {value!r}")
            return value
        raise ProtocolError(ErrorCode.INTERNAL, f"the control has an unknown kind {kind!r}")


class Topologies:
    """Functions that read a net's shape (PROTOCOL.md §5.1)."""

    @staticmethod
    def declare(topology: wire.Topology, controls: list[wire.Control], place_styles: Optional[dict]) -> None:
        """Put on ``topology`` what a net's entry declares beside the net: its
        ``controls`` (left out when there are none) and the ``style`` of each place in
        ``place_styles`` (``{place: PlaceStyle}``). ``ValueError`` for a style on a
        place the net does not have."""
        if place_styles:
            places = {place.name: place for place in topology.places}
            for name, style in place_styles.items():
                if name not in places:
                    raise ValueError(f"a place style names {name!r}, no place of the net")
                if isinstance(places[name], wire.SubnetPlace):
                    raise ValueError(f"a place style names {name!r}, a subnet place, which holds no tokens to fill it")
                places[name].style = wire.PlaceStyle(fill=getattr(style, "fill", None))
        topology.controls = controls or None

    @staticmethod
    def takes_all(function: Callable, argument: str, place: ListPlaceNode) -> bool:
        """Whether an argument edge hands the body every token as a list, by the
        same test stage 1 applies."""
        try:
            argument_type = get_type_hints(function).get(argument)
        except Exception:
            return False
        return get_origin(argument_type) is list and CompareTypes.between_annotations_where_one_maybe_in_list(
            annotation_not_in_list=place.type,
            annotation_maybe_in_list=argument_type,
        )

    @staticmethod
    def place(place: ListPlaceNode, port: bool = False, group: Optional[str] = None) -> wire.Place:
        """One place as the topology lists it; ``port`` for a port place in its
        own net's topology, and ``group`` the group it is in there. A port
        listed in its subnet place's ``ports`` is given neither (§5.1, §12.7)."""
        return wire.Place(
            name=place.name,
            type_name=TypeNames.of(place.type),
            serializable=Serializable.place_type(place.type),
            nested=True if place.nested else None,
            stepping=place.stepping if place.nested else None,
            port=True if port else None,
            key_names=list(place.key_names) if place.keys else None,
            group=group,
        )

    @staticmethod
    def of(graph: ExecutableGraph) -> wire.Topology:
        """The net's shape. A place whose tokens hold nets carries ``nested`` and its
        ``stepping`` rule, the default included (§12.3). A subnet place is listed
        with its template's name as ``type_name`` (``""`` when its subnet was built
        without one), its ``ports`` in the subnet's order, as the subnet's own
        topology lists them without ``port``, and its ``stepping`` (§12.7). Each
        port place of the net carries ``port``, whichever net it is: the loaded
        net, a net a token carries or a subnet (since 2026-11-23; until then only
        a subnet showed its ports). An edge on a port names the subnet place
        as its ``place`` and the port as its ``port``. An input edge's ``kind`` is
        its class's (``take_where``, ``drain``, ``snapshot``, ``survey``, ``mutate``,
        ``mutate_where``, and since 2026-11-23 ``read``, ``read_where`` and
        ``read_all``), or for a plain argument edge ``take_all`` when its argument
        takes every token as a list and ``take`` otherwise; a keyed edge carries
        its ``filter`` as declared; and an input edge that declares the ports it
        reaches in the nets its place's tokens carry carries them as ``reaches``,
        in the order declared, left out when it names none (since 2026-11-23). The
        place of those tokens declares no ports: each token's net shows its own.
        The net's own groups are
        ``groups``, in declared order, and each place, subnet place and transition in
        one carries its ``group``; a port in ``ports`` carries none, its group being
        its subnet's (§5.1). A net whose definition declares it open carries ``open``,
        ``true``, and any other net none (since 2026-11-23)."""
        places = MapPlaceNames.to_list_place_nodes(graph)
        functions = {transition.name: transition.function for transition in graph.transitions}
        edges: list[wire.Edge] = []

        def edge_on(edge, direction: str, **rest) -> wire.Edge:
            place, port = Places.split(edge.place_node_name)
            reaches = list(getattr(edge, "reaches", ())) or None
            return wire.Edge(
                place=place, port=port, transition=edge.transition_node_name, direction=direction, **rest,
                reaches=reaches,
            )

        # A reader may rely on this order (PROTOCOL.md §5.1): the argument edges as
        # declared, which is the order a firing names its tokens in.
        for edge in graph.argument_edges:
            if isinstance(edge, TakeWhereEdge):
                edges.append(edge_on(edge, "in", kind="take_where", filter=Filters.to_wire(edge.where)))
                continue
            if isinstance(edge, DrainEdge):
                edges.append(edge_on(edge, "in", kind="drain"))
                continue
            takes_all = Topologies.takes_all(
                functions[edge.transition_node_name], edge.argument, places[edge.place_node_name]
            )
            edges.append(edge_on(edge, "in", kind="take_all" if takes_all else "take"))
        for edge in graph.snapshot_edges:
            edges.append(edge_on(edge, "in", kind="survey" if isinstance(edge, SurveyEdge) else "snapshot"))
        for edge in graph.mutate_edges:
            if isinstance(edge, MutateWhereEdge):
                edges.append(edge_on(edge, "in", kind="mutate_where", filter=Filters.to_wire(edge.where)))
                continue
            edges.append(edge_on(edge, "in", kind="mutate"))
        for edge in graph.read_edges:
            if isinstance(edge, ReadWhereEdge):
                edges.append(edge_on(edge, "in", kind="read_where", filter=Filters.to_wire(edge.where)))
                continue
            edges.append(edge_on(edge, "in", kind="read_all" if isinstance(edge, ReadAllEdge) else "read"))
        outputs: dict[str, int] = {}
        for edge in graph.return_edges:
            outputs[edge.transition_node_name] = outputs.get(edge.transition_node_name, 0) + 1
        for edge in graph.return_edges:
            several = outputs[edge.transition_node_name] > 1
            edges.append(edge_on(edge, "out", slot=edge.return_index if several else None))
        return wire.Topology(
            places=[
                wire.SubnetPlace(
                    name=place.name,
                    type_name=place.graph.template or "",
                    ports=[Topologies.place(port) for port in place.ports],
                    stepping=place.stepping,
                    group=place.group,
                )
                if isinstance(place, SubnetPlaceNode)
                else Topologies.place(place, port=place.port, group=place.group)
                for place in graph.places
            ],
            transitions=[
                wire.Transition(name=transition.name, detail=Details.of(transition.function), group=transition.group)
                for transition in graph.transitions
            ],
            edges=edges,
            groups=list(graph.groups) or None,
            open=True if graph.open else None,
        )

