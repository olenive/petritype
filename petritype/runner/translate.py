"""From a petritype net to the protocol's vocabulary: type names, token labels and
colours, JSON forms, transition detail and topology, and the controls and place
styles a net declares beside it.

Moved from petritype-server's ``worker/net_runner.py`` and ``engine.py`` (the
label rule, ``.fill`` resolution, signature introspection, ``inject``
decoding), minus what the protocol dropped: layout, ``id(token)`` ids and
``Type@timestamp_hash`` spellings.
"""

from __future__ import annotations

import functools
import inspect
import json
import re
import types
import typing
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Literal, Mapping, Optional, Sequence, Union

from pydantic import BaseModel

from petritype.core import serialisation as _serialisation
from petritype.core import events as core_events
from petritype.core.events import LaunchValue, PathStep, PlaceKey, Port
from petritype.core.async_functions import AsyncFunctions
from petritype.core.binding_functions import BindingFunctions, Level
from petritype.core.characters import Characters
from petritype.core.net_components import (
    Arcs, AsManyAs, CompletionCriterion, ExternalState, InputArc, Net, NestedNets, OutputArc, Place, RealTimeLimits, Reach, Retries,
    QuantitativePlace, SubnetPlace, Transition, _QuantitativePlaces, _Refusals,
)
from petritype.core.filters import COMPLETED, NOTHING_IN_FLIGHT_INSIDE, STANDARD, Filter, FilterJson, GuardJson, Parameter
from petritype.core.priorities import Priority
from petritype.core.quantities import Quantity, QuantityKind, WrittenAmounts
from petritype.core.timings import Timing
from petritype.core.keys import Filtering, Keys, Query
from petritype.core.net_keys import NetKeys
from petritype.core.serialisation import JsonForm
from petritype.core.type_names import TypeNames
from petritype.runner import protocol as wire
from petritype.runner.protocol import ErrorCode, ProtocolError
from petritype.runtime import ControlSpec


# The wire cap on a label, in Unicode scalar values, *including* the marker
# (PROTOCOL.md §5.3): a cut label is 997 characters of text plus "...".
LABEL_CAP = 1000
CUT_MARKER = "..."

# Friendly colour names a token's ``.fill`` may use, resolved here so a viewer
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

# A key's kind as the wire words it (§13.1), by the Python type of its values.
KEY_KIND_WORDS: dict[type, wire.KeyKindWord] = {str: "string", int: "whole", bool: "boolean", float: "real"}


class WireTimes:
    """Instants and lengths as the wire writes and reads them (§2): an instant is ISO
    8601 in UTC with three digits of milliseconds and ``Z``; a length is a number of
    seconds, as ``real_time_limit`` and ``recheck_every`` are. A net parameter that
    holds a length or an instant is written and read so in ``describe``, ``load`` and
    ``set_param`` (§6.1, §6.4)."""

    @staticmethod
    def iso(moment: datetime) -> str:
        """ISO 8601 in UTC with milliseconds and ``Z``; a naive time is taken as UTC."""
        return _serialisation.WrittenTimes.iso(moment)

    @staticmethod
    def instant(value: Any, key: str) -> datetime:
        """An instant a request gives, ISO 8601 in UTC with ``Z``, with or without three
        digits of milliseconds, no earlier than 1970-01-01T00:00:00Z, and nothing else;
        anything else is ``invalid_params``, naming ``key``."""
        try:
            return _serialisation.WrittenTimes.instant(value)
        except ValueError as error:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{key} {error}") from error

    @staticmethod
    def length(value: Any, key: str) -> timedelta:
        """A length a request gives: a number of seconds, finite, 0 or more; anything
        else, a boolean and a text among them, is ``invalid_params``, naming ``key``."""
        try:
            return _serialisation.WrittenTimes.length(value)
        except ValueError as error:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, f"{key} {error}") from error

    @staticmethod
    def to_wire(value: Any) -> Any:
        """``value`` as the wire writes it: a length as its seconds, an instant as its
        text, anything else as it is."""
        return _serialisation.WrittenTimes.written(value)

    @staticmethod
    def decoder(annotation: Any) -> Optional[Callable[[Any, str], Any]]:
        """How a parameter declared ``annotation`` is read from the wire when it holds a
        length, a ``timedelta``, or an instant, a ``datetime``, each perhaps
        ``Optional``, ``null`` then counting as ``None``: a number of seconds
        (``length``), or an instant's text as the wire writes it (``instant``).
        ``None`` for any other annotation."""
        optional = False
        if typing.get_origin(annotation) in (Union, types.UnionType):
            members = [member for member in typing.get_args(annotation) if member is not type(None)]
            optional = len(members) < len(typing.get_args(annotation))
            if len(members) != 1:
                return None
            annotation = members[0]
        read = {timedelta: WireTimes.length, datetime: WireTimes.instant}.get(annotation)
        if read is None or not optional:
            return read
        return lambda value, key: None if value is None else read(value, key)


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
        A model that holds a NaN or an infinity gets ``repr`` too:
        the dump writes each as ``null``, which reads as a value
        that is missing, and ``repr`` writes ``nan`` and ``inf``. So does one with half a
        character in the key of a dict, for which the dump writes others."""
        if isinstance(token, BaseModel):
            try:
                text = token.model_dump_json()
                # The dump can only have misstated a float where it wrote a null, and half a
                # character in the key of a dict where it wrote what it puts there.
                if (
                    "null" not in text or not _serialisation.RealTexts.needed(token.model_dump(mode="json"))
                ) and (
                    _serialisation.REPLACED not in text or Characters.half_at(token, JsonForm.members) is None
                ):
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


class Fills:
    """Functions that resolve a token's ``.fill`` to a CSS hex string."""

    @staticmethod
    def of(token: Any) -> Optional[str]:
        """A ``#``-prefixed ``.fill`` as given, a known name from ``COLOR_NAMES``,
        else ``None`` (no ``fill`` on the wire). The server fell back to grey for
        an unknown or missing colour; the protocol makes ``fill`` optional, so
        the runner sends none rather than invent one."""
        try:
            raw = getattr(token, "fill", None)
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
        """A place where the wire names it by position, in a log entry's
        ``consumed`` or ``produced`` (§8): its name, or ``{"place", "port"}`` for a
        port."""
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
        keys: Optional[dict] = None, held_by: Optional[list[wire.HeldBy]] = None,
    ) -> wire.Token:
        """``{id, label, fill?, type_name?, keys?, nets?, held_by?}``; ``type_name``
        only when the token's own type name differs from its place's; ``keys``
        (§13.1), ``nets`` (§12.2) and the firings that hold it (§5.3) as given."""
        own = type(token).__name__
        return wire.Token(
            id=str(token_id),
            label=Labels.of(token),
            fill=Fills.of(token),
            type_name=own if own != place_type_name else None,
            keys=keys if keys is not None else None,
            nets=nets or None,
            held_by=held_by or None,
        )

    @staticmethod
    def keys(net: Net, place: Place, token: Any, kept: Optional[Mapping[str, Any]] = None, piece: Optional[int] = None) -> Optional[dict]:
        """The token's keys when its place declares some or the state of ``net`` shows one of the library's
        there, else ``None``: ``kept``, those its place keeps for it, when given (``Keys.of``); keys that cannot be
        worked out are sent as none rather than failing the read. ``piece`` is the piece of
        work that reads them, the last of ``net`` where it is left out."""
        shown = NetKeys.shown(net, place)
        piece = net._piece if piece is None else piece
        if not place.keys and not shown:
            return None
        try:
            return Keys.of(place, token, kept, piece, net)
        except Exception:
            return dict(NetKeys.values(shown, place, token, piece))

    @staticmethod
    def nets(
        token: Any, prefix: tuple[wire.PathStep, ...], place: str, token_id: int, stamp_of: Callable[[int], int],
    ) -> list[wire.NestedNet]:
        """The ``nets`` of a nested token: one entry per inner net, its path the
        path of the net the token is in (``prefix``, empty for the loaded net)
        and one step more. ``stamp_of`` gives the ``marking_stamp`` of the net with an
        id, which the owner keeps. ``count`` is the tokens in the net's own places, its
        ports included; a subnet place holds none of its own."""
        entries = []
        for name, inner in NestedNets.of(token).items():
            entries.append(wire.NestedNet(
                name=name,
                nested_id=str(inner.net_id),
                path=[*prefix, Paths.step(place, token_id, name)],
                template=inner.template,
                marking_stamp=stamp_of(inner.net_id),
                count=NestedNets.token_count(inner),
            ))
        return entries

    @staticmethod
    def produced(arc: str, place: PlaceKey, token_id: int, token: Any, keys: Optional[dict] = None) -> wire.ProducedToken:
        """A ``landed.produced`` entry (§7.1): the arc, the place with ``port``
        beside it for a port (§12.7), the id and label, and ``fill`` and ``keys``
        when the token has them."""
        name, port = Places.split(place)
        return wire.ProducedToken(
            arc=arc, place=name, port=port, id=str(token_id), label=Labels.of(token), fill=Fills.of(token), keys=keys,
        )

    @staticmethod
    def json_value(token: Any, place_type: Any = None) -> Any:
        """The token as plain JSON (for a serializable place, of ``place_type``). Raises if it has none."""
        return JsonForm.whole(token, place_type)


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


# A net as the library's words name one that no template built (``EncapsulatedNets.label``), its quote
# marks as they are or as a ``repr`` escapes them: ``net '#7'``, or ``'#7'`` where it is named again.
_LIBRARY_ID = re.compile(r"(?P<net>\b(?:the )?net )?(?P<quote>\\*')#(?P<id>[0-9]+)(?P=quote)")


class NetNames:
    """How the runner's text names a net (PROTOCOL.md §3), as a request addresses
    it and never by the library's ``#`` and net id. Each gives the net as first named
    and as named again after that (``_Refusals.words``)."""

    @staticmethod
    def loaded(name: str) -> tuple[str, str]:
        """The loaded net, by the name ``load`` gave it."""
        return f"net {name!r}", f"net {name!r}"

    @staticmethod
    def inner(net: Net) -> tuple[str, str]:
        """A net inside the loaded net: by its template and nested id, or by its
        nested id alone when no template built it."""
        if net.template is not None:
            named = f"net {net.template!r} (nested_id {net.net_id})"
        else:
            named = f"the net with nested_id {net.net_id}"
        return named, named

    @staticmethod
    def not_loaded(net: Net, around: bool) -> tuple[str, str]:
        """A net that is not loaded (one a factory built, say): by its template,
        or as a net that is not loaded, ``around`` saying whether it is the net
        around the one refused, which ``that net`` names again."""
        if net.template is not None:
            named = f"net {net.template!r} (not loaded)"
            return named, named
        return NetNames.unknown(net.net_id)[0], "that net" if around else "the net"

    @staticmethod
    def said(error: BaseException, name: Callable[[Net, bool], tuple[str, str]],
             act: Optional[str] = None) -> str:
        """``error``'s message: a refusal of the library's with each net named by
        ``name`` and ``act`` for what was refused when given, any other error as
        it is."""
        said = _Refusals.words(error, name, act)
        return str(error) if said is None else said

    @staticmethod
    def reason(error: Exception, name: Callable[[Net, bool], tuple[str, str]]) -> str:
        """Why ``error``, one reason a write is refused for beside another, refuses, with
        each net named by ``name`` (``_Refusals.reason``)."""
        return _Refusals.reason(error, name)

    @staticmethod
    def unknown(_net_id: int) -> tuple[str, str]:
        """A net known by its id alone, which is not loaded and which no template built."""
        return "a net that is not loaded", "the net"

    @staticmethod
    def read_out(text: str, name: Callable[[int], tuple[str, str]]) -> str:
        """``text``, words of the program's that may quote the library's with nothing that
        links the two, with each net they name by the library's ``#`` and net id named by
        ``name``, handed the id: ``net '#7'`` and ``the net '#7'``, and ``'#7'`` alone
        where ``text`` names that net so too, as the library's words name it again. The
        name's quote marks are spelt as those it stands for, a ``repr``'s escaped ones
        too. Any other word is the program's own and stays, a ``'#7'`` nothing calls a net
        and a net by its template, which does not say which net it is, among them."""
        nets = {found["id"] for found in _LIBRARY_ID.finditer(text) if found["net"]}

        def named(found: re.Match[str]) -> str:
            if found["id"] not in nets:
                return found[0]
            try:
                net_id = int(found["id"])
            except ValueError:  # longer than Python turns into a number, so no net has it
                net_id = 0
            first, again = name(net_id) if net_id else NetNames.unknown(net_id)
            return (first if found["net"] else again).replace("'", found["quote"])

        return _LIBRARY_ID.sub(named, text) if nets else text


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


@dataclass(frozen=True)
class ConnectionFilter:
    """What a ``query`` keeps or a connection is shown (§13.3, §13.4): the tokens
    ``filter`` keeps (every token without one), within ``places`` and the places
    whose name begins with ``prefix`` when given. A place that does not declare a
    key the filter names keeps none, and nor does one whose key a parameter has since
    taken a value that cannot be compared with, until its value serves
    (``Filtering.parameters_serve``)."""

    filter: Optional[Filter] = None
    places: Optional[tuple[PlaceKey, ...]] = None
    prefix: Optional[str] = None

    def covers(self, key: PlaceKey) -> bool:
        return Query.covers(key, self.places, self.prefix)

    def keeps(
        self, place: Place, token: Any, params: Mapping[str, Any], key: Optional[PlaceKey] = None,
        kept: Optional[Mapping[str, Any]] = None, piece: Optional[int] = None,
    ) -> bool:
        """Whether ``token``, resting in ``place``, is kept, its keys ``kept`` when
        given (``Filtering.keeps``), and the library's read in the piece of work ``piece``; ``key``
        is how the net names the place when that is not its own name: a port, by its pair."""
        if not self.covers(place.name if key is None else key):
            return False
        if self.filter is None:
            return True
        return Filtering.parameters_serve(self.filter, Filtering.kinds(place), params) and Filtering.keeps(
            self.filter, place, token, params, kept,
            net_key=None if piece is None else functools.partial(NetKeys.passes, place, token, piece),
        )


class WireFilters:
    """Functions that read a filter off the wire and write one (§13.2)."""

    @staticmethod
    def from_wire(raw: Any) -> Filter:
        """A standard filter from ``{"function", ...}`` (``FilterJson.read``);
        ``invalid_params`` for a filter with no ``function``, a function that is
        no standard filter's, and members that do not fit their function (a
        standard one missing its key, both ``value`` and ``parameter``, and so
        on), and for ``nothing_in_flight_inside``, which only an arc has."""
        try:
            chosen = FilterJson.read(raw, by_name=False)
        except LookupError as error:
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS,
                f"{error}; a query and a connection's filter take the standard filters only: "
                f"{', '.join(sorted(STANDARD - {NOTHING_IN_FLIGHT_INSIDE}))}",
            ) from None
        except ValueError as error:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, str(error)) from None
        if chosen.asks_inside:
            raise ProtocolError(
                ErrorCode.INVALID_PARAMS,
                f"{NOTHING_IN_FLIGHT_INSIDE!r} is an arc's filter; a query and a connection's filter do not take it",
            )
        return chosen

    @staticmethod
    def connection_filter(params: dict, place_names: Optional[set[PlaceKey]] = None) -> Optional[ConnectionFilter]:
        """A request's ``filter``, ``places`` and ``prefix`` (§13.3, §13.4) as one
        ``ConnectionFilter``, or ``None`` when it gives none of them. ``places`` is
        read by ``places``; ``prefix`` is a string."""
        raw_filter, raw_places, prefix = params.get("filter"), params.get("places"), params.get("prefix")
        if raw_filter is None and raw_places is None and prefix is None:
            return None
        if prefix is not None and not isinstance(prefix, str):
            raise ProtocolError(ErrorCode.INVALID_PARAMS, '"prefix" is a string')
        return ConnectionFilter(
            filter=WireFilters.from_wire(raw_filter) if raw_filter is not None else None,
            places=WireFilters.places(raw_places, place_names, '"places"') if raw_places is not None else None,
            prefix=prefix,
        )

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
        """A filter as declared (§13.2, ``FilterJson.write``): a parameter named
        and not evaluated, and a designer's filter by its name alone."""
        return FilterJson.write(filter)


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


class LaunchValues:
    """A launch's value as the wire writes it (PROTOCOL.md §7.1)."""

    @staticmethod
    def to_wire(value: LaunchValue) -> LaunchValue:
        """``value`` as a ``launched`` carries it: a whole number without a fraction,
        ``3`` for ``3.0``, and any other value as it is, for JSON to write as it
        writes it."""
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value


class Controls:
    """Functions that put a net's declared controls on the wire and check the value a
    ``press`` carries (PROTOCOL.md §5.1, §6). A control is a ``ControlSpec``."""

    @staticmethod
    def wire(controls: dict, net: Net) -> list[wire.Control]:
        """The control-map as ``topology.controls``, in declaration order: ``node``,
        ``action`` and ``config`` left out when absent or empty, and ``config.value``
        when the kind has no initial value (``KINDS_WITH_INITIAL``). ``ValueError`` for a
        control whose name is unfit (``Characters.unfit_name``), a ``node`` that is no place
        or transition of the net, a ``launch`` or ``cancel`` control whose ``node`` is no
        transition that waits for its launch, or a ``config`` that is not plain JSON, every such
        fault of every control told at once, in the order given. Each control is validated first as
        it was when it was created (``ControlSpec.validate``), and one refused there, or that is no
        ``ControlSpec``, is told for that alone."""
        nodes = {place.name for place in net.places} | {transition.name for transition in net.transitions}
        waiting = {transition.name for transition in net.transitions if transition.waits_for_launch}
        controls_on_the_wire: list[wire.Control] = []
        found: list[str] = []
        cause: Optional[Exception] = None  # of the first fault, where that is what JSON said
        for name, spec in controls.items():
            told = len(found)
            why = Characters.unfit_name(name, "a control")
            if why is not None:
                found.append(why)
            if not isinstance(spec, ControlSpec):
                found.append(f"control {name!r} is a ControlSpec, not {type(spec).__name__}")
                continue
            try:
                ControlSpec.validate(spec)
            except ValueError as error:
                found.append(str(error))
                continue
            config = dict(spec.config or {})
            if spec.kind not in KINDS_WITH_INITIAL:
                config.pop("value", None)
            try:
                config = json.loads(json.dumps(config, allow_nan=False))
            except (TypeError, ValueError) as error:
                cause = cause if found else error
                found.append(f"control {name!r}: config is not plain JSON: {error}")
            if spec.node and spec.node not in nodes:
                found.append(f"control {name!r} names {spec.node!r}, no place or transition of the net")
            elif spec.action in ("launch", "cancel") and spec.node not in waiting:
                does = "launches" if spec.action == "launch" else "cancels"
                found.append(
                    f"control {name!r} {does} {spec.node!r}, which is no transition of the net that waits for its "
                    f"launch; a {spec.action} control's node is a transition declared waits_for_launch"
                )
            if len(found) == told:
                controls_on_the_wire.append(wire.Control(
                    name=name, label=spec.label, kind=spec.kind, node=spec.node or None,
                    action=spec.action, config=config or None,
                ))
        if found:
            raise ValueError("; also, ".join(found)) from cause
        return controls_on_the_wire

    @staticmethod
    def value(spec: Any, params: dict) -> Any:
        """The value a ``press`` of ``spec`` carries, ``None`` for none, judged by the control's
        kind as the library's own press is (``ControlSpec._unfit``); ``invalid_params`` for
        one it cannot have."""
        value = params.get("value")
        why = ControlSpec._unfit(spec, value)
        if why is not None:
            raise ProtocolError(ErrorCode.INVALID_PARAMS, why)
        return value


class Amounts:
    """Functions that put the numbers of a quantitative place on the wire (PROTOCOL.md §5.3)."""

    @staticmethod
    def level(level: Union[Level[int], Level[float]]) -> wire.Level:
        """A quantitative place's level as a marking and an event carry it: ``coming`` where the
        place declares a capacity, and ``reading`` where something is read there. What is available
        and what room there is follow from these and the place's limits (§5.1)."""
        def number(figure: Optional[Quantity]) -> Any:
            return None if figure is None else WrittenAmounts.written(level._kind, figure)

        return wire.Level(
            amount=number(level.amount), out=number(level.out),
            coming=None if level.capacity is None else number(level.coming), reading=number(level.reading),
        )

    @staticmethod
    def moved(amounts: Sequence[core_events.FiringAmount]) -> Optional[list[wire.FiringAmount]]:
        """What a firing moves and reads, as its entry in a state and in the log lists it (§5.2,
        §8), without the levels, which the marking tells; ``None`` for nothing."""
        return [wire.FiringAmount(**Amounts._along(each)) for each in amounts] or None

    @staticmethod
    def now(amounts: Sequence[core_events.FiringAmount]) -> Optional[list[wire.FiringAmountNow]]:
        """What a firing moves and reads, as an event of it tells it (§7.1): each with its place's
        level as the event leaves it; ``None`` for nothing."""
        return [wire.FiringAmountNow(**Amounts._along(each), level=Amounts.level(each.level)) for each in amounts] or None

    @staticmethod
    def written(
        event: Union[core_events.AmountAdded, core_events.AmountRemoved], stamp: dict[str, Any],
    ) -> Union[wire.AmountAdded, wire.AmountRemoved]:
        """An amount added or removed from outside a firing, as its notification (§7.1)."""
        place, port = Places.split(event.place)
        kind = wire.AmountAdded if isinstance(event, core_events.AmountAdded) else wire.AmountRemoved
        return kind(
            place=place, port=port, amount=WrittenAmounts.written(event.level._kind, event.amount),
            level=Amounts.level(event.level), **stamp,
        )

    @staticmethod
    def _along(told: core_events.FiringAmount) -> dict[str, Any]:
        """The arc, its place, what it does and how much, of one amount a firing moves or reads."""
        place, port = Places.split(told.place)
        return {
            "arc": told.arc, "place": place, "port": port, "does": told.does,
            "amount": WrittenAmounts.written(told.level._kind, told.amount),
        }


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
                styled = places[name]
                if not isinstance(styled, wire.TopologyPlace):
                    kind = "subnet" if isinstance(styled, wire.TopologySubnetPlace) else "quantitative"
                    raise ValueError(f"a place style names {name!r}, a {kind} place, which holds no tokens to fill it")
                styled.style = wire.PlaceStyle(fill=getattr(style, "fill", None))
        topology.controls = controls or None

    @staticmethod
    def runs(transition: Transition) -> Literal["thread", "inline", "async", "none"]:
        """How ``transition``'s transition function runs, as the topology says: ``"inline"``
        on the engine's own thread, ``"async"`` as a task of the event loop
        (``AsyncFunctions``), ``"thread"`` on a thread of its own, and ``"none"`` where it has
        none."""
        if transition.function is None:
            return "none"
        if transition.inline:
            return "inline"
        return "async" if AsyncFunctions.is_async(transition.function) else "thread"

    @staticmethod
    def place(net: Net, place: Place, port: bool = False, group: Optional[str] = None) -> wire.TopologyPlace:
        """One place as the topology of ``net`` lists it, with its keys and their kinds in
        declared order, last those of the library's that net shows there (``NetKeys.shown``),
        ``optional`` on a key that may be absent; ``capacity`` where it
        declares one and ``minimum`` where it declares one above 0, a port listed in
        its subnet place's ``ports`` too; ``port`` for a port place in its own net's topology, and
        ``group`` the group it is in there. A port listed in its subnet place's
        ``ports`` is given neither (§5.1, §12.7, §13.1)."""
        return wire.TopologyPlace(
            name=place.name,
            type_name=TypeNames.of(place.type),
            serializable=Serializable.place_type(place.type),
            nested=True if place.nested else None,
            autonomous=place.autonomous if place.nested else None,
            port=True if port else None,
            capacity=place.capacity,
            minimum=place.minimum or None,
            keys=[
                wire.TopologyKey(name=name, kind=KEY_KIND_WORDS[key.kind], optional=True if key.optional else None)
                for name, key in (place.keys or {}).items()
            ] + [
                wire.TopologyKey(name=name, kind=KEY_KIND_WORDS[bool], optional=True if name == COMPLETED else None)
                for name in NetKeys.shown(net, place)
            ] or None,
            group=group,
        )

    @staticmethod
    def quantitative_place(
        place: QuantitativePlace, port: bool = False, group: Optional[str] = None,
    ) -> wire.TopologyQuantitativePlace:
        """A quantitative place as the topology lists it (§5.1): the kind of its number, and each
        limit it declares, the minimum where it is other than 0, and a real one's two tolerances, in
        numbers of that kind;
        ``port`` and ``group`` as for ``place``."""
        def number(declared: Optional[Quantity]) -> Optional[Quantity]:
            return None if declared is None else WrittenAmounts.written(place.kind, declared)

        return wire.TopologyQuantitativePlace(
            name=place.name, quantity=place.kind, port=True if port else None, capacity=number(place.capacity),
            minimum=number(place.minimum or None), absolute_tolerance=number(place.absolute_tolerance),
            relative_tolerance=number(place.relative_tolerance), group=group,
        )

    @staticmethod
    def criterion(net: Net, criterion: CompletionCriterion) -> wire.TopologyCriterion:
        """A completion criterion of ``net`` as the topology lists it (§5.1), its limits at a quantitative
        place in numbers of its kind."""
        node, (place, port) = net.place_named(criterion.place), Places.split(criterion.place)

        def number(limit: Optional[Quantity]) -> Optional[Quantity]:
            return limit if limit is None or not isinstance(node, QuantitativePlace) else WrittenAmounts.written(node.kind, limit)

        return wire.TopologyCriterion(
            place=place, port=port, at_least=number(criterion.at_least), at_most=number(criterion.at_most),
            filter=None if criterion.filter is None else WireFilters.to_wire(criterion.filter),
        )

    @staticmethod
    def amount(arc: Union[InputArc, OutputArc], kind: QuantityKind) -> dict[str, Any]:
        """What ``arc``, on a quantitative place of ``kind``, carries (§5.1): its ``amount``, a
        number, the name of one its transition's binding function gives, or ``"all"`` for a survey,
        1 for an inhibitor arc that declares none; ``at_least`` and ``at_most`` where it declares
        them beside a name, a least of 0 on an arc that takes being none, or the least beside
        ``"all"``, a net parameter as ``{"parameter": name}``; and, on an output arc that leaves
        its amount to the transition function, both of those, the least 0 where it declares none,
        no ``amount``, and ``recheck_limits_when_landing``, ``true``, where it declares it."""
        def limit(declared: Any) -> Any:
            if isinstance(declared, Parameter):
                return {"parameter": declared.name}
            return declared if isinstance(declared, str) else WrittenAmounts.written(kind, declared)

        # An arc that takes has the least 0 where it declares none (``Arcs.take``).
        none_declared = isinstance(arc, InputArc) and arc.does == "take" and arc.at_least == 0
        limits = {
            name: limit(declared)
            for name, declared in (("at_least", None if none_declared else arc.at_least), ("at_most", arc.at_most))
            if declared is not None
        }
        if isinstance(arc.amount, str):
            return {"amount": arc.amount, **limits}
        if arc.amount is None and isinstance(arc, OutputArc):
            rechecks = {"recheck_limits_when_landing": True} if arc.recheck_limits_when_landing else {}
            return {"at_least": WrittenAmounts.written(kind, 0), **limits, **rechecks}
        return {"amount": WrittenAmounts.written(kind, 1 if arc.amount is None else arc.amount)}

    @staticmethod
    def external(state: Optional[ExternalState]) -> Optional[dict[str, Any]]:
        """A transition's ``reads_external_state`` as the topology carries it (§5.1):
        absent when it is unmarked, ``{}`` for the mark alone, and ``recheck_every``,
        in seconds, and ``what`` when stated."""
        if state is None:
            return None
        found: dict[str, Any] = {}
        if state.recheck_every is not None:
            found["recheck_every"] = state.seconds
        if state.what is not None:
            found["what"] = state.what
        return found

    @staticmethod
    def timing(timing: Optional[Timing]) -> Optional[dict[str, Any]]:
        """A transition's ``timing`` or ``net_time_deadline`` as the topology carries it
        (§5.1), in a filter's shape: ``function``, then a standard timing's arguments
        in the order it takes them, a length in seconds and an instant as every
        instant is written, a parameter as ``{"parameter": name}``; a designer's
        timing by its name alone. ``None`` for none."""
        if timing is None:
            return None
        found: dict[str, Any] = {"function": timing.function}
        if timing.call is not None:
            return found
        for member in ("length", "anchor", "time", "utc_offset"):
            argument = getattr(timing, member)
            if argument is None:
                continue
            found[member] = {"parameter": argument.name} if isinstance(argument, Parameter) else WireTimes.to_wire(argument)
        return found

    @staticmethod
    def binding_function(transition: Transition) -> Optional[dict[str, Any]]:
        """A transition's ``binding_function`` as the topology carries it (§5.1), in a
        filter's shape: ``function``, then a standard one's members as declared,
        ``arcs`` for ``declaration_order`` and ``even_shares``, ``[]`` where it names
        none, ``arc`` for ``as_much_as_fits``, or ``amount`` where it names an amount and no
        input arc, and for ``cut_to_limits`` the designer's ``binding_function`` whose answer is
        cut; a designer's by its name alone. ``None`` for none."""
        binding_function = transition.binding_function
        if binding_function is None:
            return None
        found: dict[str, Any] = {"function": binding_function.function}
        if binding_function.cuts is not None:
            return {**found, "binding_function": {"function": binding_function.cuts}}
        if binding_function.call is not None:
            return found
        if binding_function.arc is None:
            found["arcs"] = list(binding_function.arcs)
            return found
        decides = any(arc.name == binding_function.arc and arc.amount is None for arc in transition.inputs)
        found["arc" if decides else "amount"] = binding_function.arc
        return found

    @staticmethod
    def limits(arc: InputArc) -> dict[str, Any]:
        """The ``at_least`` of an input arc of all and the ``at_most`` it declares, as the
        topology carries them (§5.1), a net parameter as ``{"parameter": name}``; none of
        them on any other arc."""
        if arc.list_of != "all":
            return {}
        return {
            what: {"parameter": limit.name} if isinstance(limit, Parameter) else limit
            for what, limit in (("at_least", arc.at_least), ("at_most", arc.at_most)) if limit is not None
        }

    @staticmethod
    def batch(transition: Transition) -> dict[str, Any]:
        """A batch transition's bounds as the topology carries them (§5.1):
        ``batch_at_least``, a number, and ``batch_at_most``, a number or ``"any"``;
        nothing for a transition that does not fire in batches."""
        if not transition.batch:
            return {}
        most = transition.batch_at_most
        return {"batch_at_least": transition.batch_at_least, "batch_at_most": "any" if most is None else most}

    @staticmethod
    def numbers(arc: Union[OutputArc, Reach]) -> dict[str, Any]:
        """How many tokens an output arc or a reach entry carries, as the topology
        writes it (§5.1): ``count``, a number or ``{"as_many_as": arc}``, or
        ``at_least`` and ``at_most``, the most a number, ``"any"`` or
        ``{"as_many_as": arc}``, and ``passes_on`` where it passes tokens on. An output
        arc that declares nothing carries ``count`` 1, and one that only passes on as
        many as that arc took; a reach entry that declares no number carries none, and
        one with a least alone ``"any"`` for its most (``Arcs.count_words``). A reach
        entry carries what it removes, where it states it: ``removes``, or
        ``removes_at_least`` and ``removes_at_most``, a least alone with ``"any"`` for
        its most (``Arcs.removals``); one that removes and states no put carries no
        number for what it puts."""

        def number(value: Union[int, str, AsManyAs]) -> Union[int, str, wire.AsManyAs]:
            return wire.AsManyAs(as_many_as=value.arc) if isinstance(value, AsManyAs) else value

        found: dict[str, Any] = {}
        if isinstance(arc, Reach) and arc.states_a_removal():
            least, most = Arcs.removals(arc)
            if isinstance(arc.removes, int):
                found["removes"] = least
            else:
                found["removes_at_least"], found["removes_at_most"] = least, "any" if most is None else most
        if arc.count is not None:
            found["count"] = number(arc.count)
        elif arc.at_most is not None:
            found["at_least"], found["at_most"] = arc.at_least or 0, number(arc.at_most)
        elif arc.passes_on is not None:
            took = wire.AsManyAs(as_many_as=arc.passes_on)
            if arc.at_least is None:
                found["count"] = took
            else:
                found["at_least"], found["at_most"] = arc.at_least, took
        elif isinstance(arc, Reach):
            if arc.at_least is not None:
                found["at_least"], found["at_most"] = arc.at_least, "any"
        else:
            found["count"] = 1
        if arc.passes_on is not None:
            found["passes_on"] = arc.passes_on
        return found

    @staticmethod
    def of(net: Net) -> wire.Topology:
        """The net's shape. A place whose tokens hold nets carries ``nested`` and its
        ``autonomous``, true or false (§12.3). A subnet place is listed
        with its template's name as ``type_name`` (``""`` when its subnet was built
        without one), its ``ports`` in the subnet's order, as the subnet's own
        topology lists them without ``port``, and its ``autonomous`` (§12.7). Each
        port place of the net carries ``port``, whichever net it is: the loaded
        net, a net a token carries or a subnet. An arc on a port names the subnet
        place as its ``place`` and the port as its ``port``. Each arc carries its
        declared ``name``. An input arc carries what it ``does``: one that takes or
        reads its ``list_of`` where it declares one, with its limits for
        ``"all"`` (``limits``), and an inhibitor arc its ``count``; its ``filter`` as declared when
        it has one, and the places it reaches in the nets its place's tokens carry as
        ``reaches``, each with what it declares there (``numbers``), in the order
        declared, left out when it names none; an arc that takes carries
        ``cancels_reserved``, ``true``, where it declares it, and ``chosen_by``,
        ``"binding_function"``, where its transition's binding function decides it
        (``BindingFunctions.arcs_of``), and nothing otherwise.
        The place of those tokens declares no ports: each token's net shows its own. An output arc carries how many tokens it
        carries and what it passes on (``numbers``). The net's
        own groups are ``groups``, in declared order, and each place, subnet place
        and transition in one carries its ``group``; a port in ``ports`` carries
        none, its group being its subnet's (§5.1). A transition with a binding function
        carries it as ``binding_function`` (``binding_function``), and one with a guard
        carries it as ``guard`` (``GuardJson.write``), each a designer's by its name alone; one with a
        placement function its name as ``placement_function``, ``{"function": name}``, and every
        transition its ``per_thread`` and its ``priority``, a number or its function's
        name; a timed transition its ``timing`` and one with a net-time deadline its
        ``net_time_deadline`` (``timing``); every transition its resolved ``tries`` and
        ``switched_off_when_failed``, and one with more than 1 try its
        ``wait_between_tries`` (``Retries``); a batch transition its bounds (``batch``). A net whose definition declares it exposed carries ``exposed``, ``true``,
        and any other net none. Every net carries its ``tie_break``, and its
        ``selector``'s name when it has one. A quantitative place is listed by its kind and its
        limits (``quantitative_place``), a port of a subnet place too, and an arc on one carries
        its amount in place of what goes with tokens (``amount``)."""
        arcs: list[wire.Arc] = []
        quantitative = _QuantitativePlaces.named(net)

        def arc_on(arc, transition: str, direction: str, **rest) -> wire.Arc:
            place, port = Places.split(arc.place)
            reaches = [
                wire.ReachEntry(place=reach.place, **Topologies.numbers(reach)) for reach in getattr(arc, "reaches", ())
            ] or None
            return wire.Arc(
                name=arc.name, place=place, port=port, transition=transition, direction=direction, **rest,
                reaches=reaches,
            )

        # The order of PROTOCOL.md §5.1, transition by transition (``Arcs.in_order``).
        for transition in net.transitions:
            decided = BindingFunctions.arcs_of(transition)
            for arc in Arcs.in_order(transition):
                of_an_amount = quantitative.get(arc.place)
                if of_an_amount is not None:
                    direction, does = ("out", {}) if isinstance(arc, OutputArc) else ("in", {"does": arc.does})
                    arcs.append(arc_on(
                        arc, transition.name, direction, **does, **Topologies.amount(arc, of_an_amount.kind),
                    ))
                    continue
                if isinstance(arc, OutputArc):
                    arcs.append(arc_on(arc, transition.name, "out", **Topologies.numbers(arc)))
                    continue
                arcs.append(arc_on(
                    arc, transition.name, "in", does=arc.does, list_of=arc.list_of, count=arc.count,
                    **Topologies.limits(arc),
                    filter=WireFilters.to_wire(arc.filter) if arc.filter is not None else None,
                    cancels_reserved=True if arc.cancels_reserved else None,
                    chosen_by="binding_function" if arc.name in decided else None,
                ))
        return wire.Topology(
            places=[
                wire.TopologySubnetPlace(
                    name=place.name,
                    type_name=place.subnet.template or "",
                    subnet=True,
                    ports=[
                        Topologies.quantitative_place(port) if isinstance(port, QuantitativePlace) else Topologies.place(net, port)
                        for port in place.ports
                    ],
                    autonomous=place.autonomous,
                    group=place.group,
                )
                if isinstance(place, SubnetPlace)
                else Topologies.quantitative_place(place, port=place.port, group=place.group)
                if isinstance(place, QuantitativePlace)
                else Topologies.place(net, place, port=place.port, group=place.group)
                for place in net.places
            ],
            transitions=[
                wire.TopologyTransition(
                    name=transition.name, group=transition.group,
                    detail=None if transition.function is None else Details.of(transition.function),
                    binding_function=Topologies.binding_function(transition),
                    guard=GuardJson.write(transition.guard) if transition.guard is not None else None,
                    placement_function={"function": transition.placement_function.function}
                    if transition.placement_function is not None else None,
                    runs=Topologies.runs(transition), waits_for_launch=transition.waits_for_launch,
                    real_time_limit=None if transition.function is None else RealTimeLimits.of(net, transition),
                    auto_concurrency=transition.auto_concurrency, per_thread=transition.per_thread,
                    priority=transition.priority.function if isinstance(transition.priority, Priority)
                    else transition.priority,
                    reads_external_state=Topologies.external(transition.reads_external_state),
                    timing=Topologies.timing(transition.timing),
                    net_time_deadline=Topologies.timing(transition.net_time_deadline),
                    tries=Retries.tries_of(net, transition),
                    switched_off_when_failed=Retries.switched_off_when_failed(net, transition),
                    wait_between_tries=Topologies.timing(Retries.wait_of(net, transition))
                    if Retries.tries_of(net, transition) > 1 else None,
                    **Topologies.batch(transition),
                )
                for transition in net.transitions
            ],
            arcs=arcs,
            groups=list(net.groups) or None,
            exposed=True if net.exposed else None,
            tie_break=net.tie_break,
            selector=net.transition_selector.function if net.transition_selector is not None else None,
            completion_criteria=[Topologies.criterion(net, criterion) for criterion in net.completion_criteria] or None,
        )

