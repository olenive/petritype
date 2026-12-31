"""The wire shapes of the petritype net protocol, version 4 (PROTOCOL.md).

Pydantic models for every object the protocol defines, serialised to plain
dicts ready for ``json.dumps``. Nothing here knows about ``Net``:
``petritype.runner.owner`` builds these from a net, and anything else (a test,
a host written in Python) can read them.

Optional fields are omitted, never ``null`` (PROTOCOL.md §2). ``Wire`` does it
once for every model: a ``None`` value is dropped unless the field is one the
protocol sends as ``null`` (``nullable_fields``) *and* it was given explicitly.
The second condition is what lets ``ParamDescription.default`` be the JSON
value ``null`` when a factory's default is ``None``, and be absent when it has
no default at all.

A field the protocol always sends is required, ``null`` where it may be that: a
message read without it is refused, naming the field. A field the protocol marks
optional is read as absent.

Token ids are strings on the wire; the runner converts at the boundary. The
address of an inner net, its ``path``, is a list of ``PathStep``s, one per
level from the loaded net down (§12.1), never text. A port place of one of a
net's subnet places is named by the net around it with ``port`` beside
``place``, a log entry's ``consumed`` and ``produced`` included (§12.7).
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Annotated, Any, ClassVar, Literal, Optional, Union

from pydantic import (
    BaseModel, ConfigDict, Discriminator, Field, StrictBool, StrictFloat, StrictInt, Tag, ValidationError, field_validator,
    model_serializer, model_validator,
)

from petritype.core.characters import Characters, JsonWords
from petritype.core.faults import At, Fault, Faults, OfArc
from petritype.core.filters import FilterJson, GuardJson
from petritype.core.quantities import QuantityKind, QuantityKinds, QuantityPlaces, WrittenAmounts
from petritype.core.timings import TAKES
from petritype.core.waiting import EndReason


PROTOCOL_VERSION = 4
RUNTIME = "python"


class ErrorCode(StrEnum):
    """The closed set of ``error.code`` values (PROTOCOL.md §3)."""

    UNKNOWN_METHOD = "unknown_method"
    INVALID_PARAMS = "invalid_params"
    NOT_LOADED = "not_loaded"
    UNKNOWN_NET = "unknown_net"
    LOAD_FAILED = "load_failed"
    UNKNOWN_PLACE = "unknown_place"
    UNKNOWN_TRANSITION = "unknown_transition"
    UNKNOWN_TOKEN = "unknown_token"
    UNKNOWN_CONTROL = "unknown_control"
    NOT_SERIALIZABLE = "not_serializable"
    INVALID_TOKEN = "invalid_token"
    # An act on tokens at a quantitative place, which holds a number (§3, §6.4, §13.3).
    QUANTITATIVE_PLACE = "quantitative_place"
    # An ``inject`` from outside an encapsulated net at a place that is not one of its ports
    # (§3, §6.4, §12.7).
    ENCAPSULATED_NET = "encapsulated_net"
    # A change addressed into a net a firing holds (§3, §12.3).
    HELD_BY_FIRING = "held_by_firing"
    # A request's write that would take a place over its capacity, or leave fewer tokens
    # present than before and fewer than the place's minimum (§3, §6.4, §6.6).
    PLACE_FULL = "place_full"
    BELOW_MINIMUM = "below_minimum"
    # An amount added or removed that is no more than its place's absolute tolerance, or too small to
    # change its number, and so nothing there.
    WITHIN_TOLERANCE = "within_tolerance"
    # The refusals of a launch (``fire``, ``step``, ``start``, a ``press`` that fires), in
    # the library's order (§3, §6.3).
    FUNCTION_STILL_RUNNING = "function_still_running"
    NET_HELD = "net_held"
    NOT_ENABLED = "not_enabled"
    OUTRANKED = "outranked"
    TOKENS_BEING_READ = "tokens_being_read"
    # The same of an amount: a take that waits for a read to end, and a removal or a set that
    # would leave less than is read (§3, §5.2, §6.4).
    AMOUNT_BEING_READ = "amount_being_read"
    CARRIER_BUSY = "carrier_busy"
    WAITING_FOR_THREAD = "waiting_for_thread"
    THREAD_UNAVAILABLE = "thread_unavailable"
    NO_SPAWNER = "no_spawner"
    WAIT_WOULD_BLOCK = "wait_would_block"
    # A driving request from a viewer that has had one of the same or a higher number
    # applied (§3, §6.7).
    OVERTAKEN = "overtaken"
    # A ``launch`` or a ``cancel`` naming nothing reserved, a firing not reserved, or a
    # transition that does not wait for its launch (§3, §6.3).
    NOT_RESERVED = "not_reserved"
    # ``advance`` and ``set_clock_rate`` on a real clock; ``advance`` on a clock that
    # stands still past what is due, or while something due has not happened (§6.3).
    CLOCK_NOT_SIMULATED = "clock_not_simulated"
    DUE_FIRST = "due_first"
    # A ``fire`` or a press that fires of a timed transition enabled and not yet due
    # (§3, §6.3), refused after ``not_enabled`` and before ``outranked``.
    NOT_DUE = "not_due"
    NET_FUNCTION_FAILED = "net_function_failed"
    # A request whose change, or the end of a firing its answer waits for, stood, though a
    # key of a token whose net it changed could not be worked out again (§13.1): the one
    # error code whose request changed the net.
    KEY_FAILED = "key_failed"
    UNSUPPORTED = "unsupported"
    INTERNAL = "internal"


class ProtocolError(Exception):
    """A request that must be answered with an error response. Raised by the
    runner's handlers and turned into ``{"id", "error": {"message", "code", "data"?}}``.
    ``applied`` says that the request left something standing though it is answered with
    an error, a launch say, so that it takes its number (PROTOCOL.md §6.7)."""

    def __init__(self, code: ErrorCode, message: str, data: Optional[dict] = None, *, applied: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data
        self.applied = applied


# --- the omit-None base -------------------------------------------------------------------


class Wire(BaseModel):
    """Base of every wire model: drops ``None`` fields when serialised, except a
    field listed in ``nullable_fields`` that was set explicitly. A field without a
    default is one the protocol always sends, and a message read without it is
    refused with words that name it (``_always_sent``). A field the model does not
    know is read as if it were absent (§2)."""

    model_config = ConfigDict(extra="ignore")
    nullable_fields: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="wrap")
    @classmethod
    def _always_sent(cls, data: Any, handler):
        """Refuse a message that lacks a field the protocol always sends, saying which,
        and what else is wrong with it. A message with no field
        missing is refused as pydantic words it."""
        try:
            return handler(data)
        except ValidationError as error:
            found = error.errors()
            missing = [".".join(str(step) for step in each["loc"]) for each in found if each["type"] == "missing"]
            if not missing:
                raise
            said = cls._lacks(missing)
            others = [
                f"{'.'.join(str(step) for step in each['loc'])}: {each['msg']}" for each in found
                if each["type"] != "missing"
            ]
            raise ValueError(said + "".join(f"; and {other}" for other in others)) from None

    @classmethod
    def _lacks(cls, missing: Sequence[str]) -> str:
        """That a message lacks the fields ``missing``, in words."""
        return (
            f"{cls.__name__} lacks {', '.join(repr(name) for name in missing)}, which version {PROTOCOL_VERSION} "
            f"of the protocol always sends"
        )

    @model_serializer(mode="wrap")
    def _omit_absent(self, handler):
        data = handler(self)
        return {
            key: value
            for key, value in data.items()
            if value is not None
            or (key in self.nullable_fields and key in self.model_fields_set)
        }

    def wire(self) -> dict:
        """The model as a JSON-ready dict."""
        return self.model_dump(mode="json")


class Tolerant(Wire):
    """Base of the models a topology is read into (§5.1): ``Topology``, ``TopologyPlace``,
    ``TopologyKey``, ``TopologySubnetPlace``, ``PlaceStyle``, ``TopologyTransition``, ``Arc``
    and ``Control``. A field this version does not know is kept as it came when a
    topology is read, written back with the rest by ``wire``, and the rest of the
    topology is read. The runner itself writes only the fields these models declare.
    Every other model leaves a field it does not know out (``Wire``)."""

    model_config = ConfigDict(extra="allow")

    @model_validator(mode="wrap")
    @classmethod
    def _always_sent(cls, data: Any, handler):
        """Refuse a part of a topology with every fault it has at once, in the order its fields
        are declared, first each field it lacks that the protocol always sends (``Faults``)."""
        return Faults.building(
            handler, data, cls._told_at, lambda made: made._faults_of(data), lacks=cls._lacks,
        )

    @classmethod
    def _told_at(cls) -> dict[str, At]:
        """Where a fault of each field comes among those of the model."""
        return {name: (position,) for position, name in enumerate(cls.model_fields)}

    def _faults_of(self, given: Any) -> Iterator[Fault]:
        """``_faults``, for a model that needs what it was ``given`` too: a field that could not be
        read is not among its own."""
        return self._faults()

    def _faults(self) -> Iterator[Fault]:
        """What the model may not say, its fields together."""
        yield from ()


# --- framing --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Request:
    """One request: ``params`` is kept raw (``{}`` when absent or ``null``) so a
    method can reject a non-object with ``invalid_params`` under the request's id."""

    id: str
    method: str
    params: Any


@dataclass(frozen=True)
class Malformed:
    """A line that is not a request: its ``id`` if one could be read (else ``""``)
    and what was wrong, for an ``invalid_params`` response."""

    id: str
    message: str


# The request fields whose ``null`` is a value, not an absence: the token an
# ``inject`` carries and the value a ``set_param`` sets (a parameter may be cleared).
NULL_IS_A_VALUE: dict[str, frozenset[str]] = {
    "inject": frozenset({"token"}),
    "set_param": frozenset({"value"}),
}


class Requests:
    """Functions that read requests."""

    @staticmethod
    def id_of(raw: Any) -> str:
        """The ``id`` a refusal of ``raw``, a decoded JSON value, carries: its own where it gives
        one that a line can carry back, else ``""``."""
        request_id = raw.get("id") if isinstance(raw, dict) else None
        return request_id if isinstance(request_id, str) and not Characters.holds_half_a_character(request_id) else ""

    @staticmethod
    def parse(raw: Any) -> Union[Request, Malformed]:
        """A decoded JSON value as a request, or why it is not one. A ``null``
        field of its params counts as absent (``null_as_absent``)."""
        if not isinstance(raw, dict):
            return Malformed("", "a request must be a JSON object")
        request_id = raw.get("id")
        if not isinstance(request_id, str):
            return Malformed("", 'a request needs a string "id"')
        if Characters.holds_half_a_character(request_id):  # from an escape: no line can carry it back
            return Malformed("", 'the "id" of a request holds half a character')
        method = raw.get("method")
        if not isinstance(method, str):
            return Malformed(request_id, 'a request needs a string "method"')
        params = raw.get("params")
        return Request(request_id, method, Requests.null_as_absent(method, {} if params is None else params))

    @staticmethod
    def null_as_absent(method: str, params: Any) -> Any:
        """``params`` without its ``null`` fields: ``null`` for an optional field of
        a request counts as the field's absence (PROTOCOL.md §2),
        so ``query {filter: null}`` is ``query {}`` and ``get_state {token_limit:
        null}`` is ``get_state {}``. A required field given ``null`` is then
        missing, which is ``invalid_params`` as a ``null`` of the wrong type was.
        The fields whose ``null`` is a value (``NULL_IS_A_VALUE``) are kept. Only
        the top level: a ``null`` inside a filter or a token is the value's own."""
        if not isinstance(params, dict):
            return params
        kept = NULL_IS_A_VALUE.get(method, frozenset())
        return {key: value for key, value in params.items() if value is not None or key in kept}


class OtherReason(Wire):
    """One reason more that a write or an ``advance`` was refused for (§3): the ``code`` it would be
    answered with alone, and its ``message``, for people. A code this version does not
    know is kept as written."""

    code: str
    message: str


class RefusedWrite(Wire):
    """The ``data`` of the error that answers a write refused for several reasons, an
    ``inject`` or a press (§3), or an ``advance`` that would pass several things due
    (§6.3): ``also``, every reason but the one that leads, whose code
    and message are the error's own, in their order. Absent where there is one."""

    also: list[OtherReason]


class Lines:
    """Functions that build the three kinds of line (PROTOCOL.md §3) as dicts."""

    @staticmethod
    def result(request_id: str, result: Union[Wire, dict]) -> dict:
        body = result.wire() if isinstance(result, Wire) else result
        return {"id": request_id, "result": body}

    @staticmethod
    def error(request_id: str, code: ErrorCode, message: str, data: Optional[dict] = None) -> dict:
        body: dict = {"message": message, "code": str(code)}
        if data is not None:
            body["data"] = data
        return {"id": request_id, "error": body}

    @staticmethod
    def notification(notification: "Notification") -> dict:
        params = notification.wire()
        # The stamp every notification carries goes last, as the protocol writes it,
        # after the stamps of the nets across a port (§12.7) when it has them.
        for key in ("subnet_marking_stamps", "outer_marking_stamp", "marking_stamp", "running", "running_stamp"):
            if key in params:
                params[key] = params.pop(key)
        return {"method": notification.method, "params": params}


# --- describe (§6.1) ------------------------------------------------------------------------


class ParamDescription(Wire):
    nullable_fields: ClassVar[frozenset[str]] = frozenset({"default"})

    name: str
    type_name: str
    required: bool
    default: Any = None


class NetDescription(Wire):
    name: str
    description: Optional[str] = None
    mode: Optional[str] = None
    schedule: Optional[str] = None
    params: list[ParamDescription]


class Describe(Wire):
    protocol_version: int
    runtime: str
    runtime_version: str
    nets: list[NetDescription]


# --- state (§5) -----------------------------------------------------------------------------


class PlaceStyle(Tolerant):
    """How a viewer draws a place (§5.1): ``fill: "token"`` fills it with the colour
    of its one token while it holds exactly one that has a colour."""

    fill: Literal["token"]


# The kind of a key (§13.1): a string, a whole number, true or false, a number with a fraction.
KeyKindWord = Literal["string", "whole", "boolean", "real"]


class TopologyKey(Tolerant):
    """A key a place declares (§13.1): its name and its kind, and ``optional``,
    written only when true, for a key that may be absent."""

    name: str
    kind: KeyKindWord
    optional: Optional[Literal[True]] = None


class TopologyPlace(Tolerant):
    """``autonomous`` is present exactly on a place that holds nets, whether they
    are autonomous (§5.1, §12.3); ``port`` on a port place in its own net's topology,
    whichever net that is (§12.7); ``capacity`` on a place that declares one, the
    most tokens it may hold, and ``minimum`` on one that declares a minimum above
    0, how many a token leaving it must leave behind, a port listed in its subnet
    place's ``ports`` included (§5.1); ``keys`` on a place that declares keys, in
    declared order (§13.1); ``group`` on a place in a group, in its own net's
    topology, never on a port listed in its subnet place's ``ports`` (§5.1)."""

    name: str
    type_name: str
    serializable: bool
    nested: Optional[bool] = None
    autonomous: Optional[StrictBool] = None
    port: Optional[bool] = None
    capacity: Optional[Annotated[StrictInt, Field(ge=1)]] = None
    minimum: Optional[Annotated[StrictInt, Field(ge=0)]] = None
    keys: Optional[list[TopologyKey]] = None
    style: Optional[PlaceStyle] = None
    group: Optional[str] = None


# A number of a quantitative place (§5.1): whole, or real.
_Amount = Union[StrictInt, StrictFloat]


class TopologyQuantitativePlace(Tolerant):
    """A quantitative place (§5.1), which holds one number in place of tokens: ``quantity``, the
    kind of its number, ``"whole"`` or ``"real"``; ``capacity`` where it declares one, ``minimum``
    where that is other than 0, and ``absolute_tolerance`` and ``relative_tolerance``, both of
    every real one and neither of a whole one, each a number of that kind; ``port`` and ``group``
    as on a ``TopologyPlace``. It carries nothing that goes with tokens. One whose limits
    contradict each other, or a real one that leaves out a tolerance, is refused."""

    name: str
    quantity: QuantityKind
    port: Optional[bool] = None
    capacity: Optional[_Amount] = None
    minimum: Optional[_Amount] = None
    absolute_tolerance: Optional[_Amount] = None
    relative_tolerance: Optional[_Amount] = None
    group: Optional[str] = None

    def _faults_of(self, given: Any) -> Iterator[Fault]:
        kept = [name for name in _PLACE_OF_TOKENS if name in (self.model_extra or {})]
        if kept:
            yield Fault(ValueError(f"{self.name!r}: a quantitative place carries no {' and no '.join(kept)}"))
        numbers = ("minimum", "capacity", "absolute_tolerance", "relative_tolerance")
        unread = [
            name for name in numbers
            if getattr(self, name) is None and isinstance(given, dict) and given.get(name) is not None
        ]
        for name in numbers:
            setattr(self, name, WrittenAmounts.read(self.quantity, getattr(self, name)))
        unfit = QuantityPlaces.limits_contradictions(
            self.quantity, 0 if self.minimum is None else self.minimum, self.capacity, self.absolute_tolerance,
            self.relative_tolerance, unread=unread,
        )
        yield from (Fault(ValueError(f"quantitative place {self.name!r}: {why}")) for why in unfit)
        missing = [
            name for name in ("absolute_tolerance", "relative_tolerance") if getattr(self, name) is None and name not in unread
        ]
        if self.quantity == "real" and missing:
            yield Fault(ValueError(f"quantitative place {self.name!r}: a real place carries its {' and its '.join(missing)}"))


# What only a place of tokens carries.
_PLACE_OF_TOKENS = ("type_name", "serializable", "nested", "autonomous", "keys", "style")


def _place_form(place: Any) -> str:
    """Which form a place of a topology is read in: one with a ``quantity`` holds an amount."""
    of_an_amount = "quantity" in place if isinstance(place, dict) else isinstance(place, TopologyQuantitativePlace)
    return "amount" if of_an_amount else "tokens"


class TopologySubnetPlace(Tolerant):
    """A subnet place in the topology of the net around it (§5.1, §12.7):
    ``type_name`` the template that built its subnet (``""`` for none), ``ports``
    its port places in the subnet's declaration order, each as a ``TopologyPlace`` of the
    subnet's own topology without ``port`` and ``group``, whether it is autonomous, and
    the outer net's group it is in, when it is in one (§5.1)."""

    name: str
    type_name: str
    subnet: Literal[True]
    ports: list[Annotated[
        Union[Annotated[TopologyPlace, Tag("tokens")], Annotated[TopologyQuantitativePlace, Tag("amount")]],
        Discriminator(_place_form),
    ]]
    autonomous: StrictBool
    group: Optional[str] = None


class TopologyTransition(Tolerant):
    """``group`` on a transition in a group, ``binding_function`` on one with a binding
    function, and ``guard`` on one with a guard (§5.1). ``binding_function`` is kept as
    the JSON it came as, in a filter's shape: a standard one with its members, ``arcs``
    for ``declaration_order`` and ``even_shares``, ``arc`` for ``as_much_as_fits``, and
    ``binding_function``, a designer's, for ``cut_to_limits``; a designer's by its name alone. One with no
    ``function``, or whose members do not fit it, refuses the transition.
    ``guard`` is kept as the JSON it came as: a guard with no ``function``, or whose
    members do not fit its function, refuses the transition, and a designer's guard is
    kept by its name (§13.2). ``placement_function`` on one with a placement function,
    its name alone, ``{"function": name}``: one with no name, or with anything beside
    it, refuses the transition. ``runs``, how its transition function runs, on a thread
    of its own (``"thread"``), on the engine's own thread (``"inline"``) or as a task of
    the event loop (``"async"``), ``real_time_limit``, the seconds of real time a firing
    may take, ``waits_for_launch``, whether a firing chosen is reserved until a launch,
    ``auto_concurrency``, the most of its firings reserved, in flight or between tries
    at once, ``per_thread``, how
    many calls of its transition function count as one thread against the thread
    limit, each running on a thread of its own, and ``priority``, a number or the
    name of its priority function, are on every transition, and a topology read without
    one is refused. ``reads_external_state`` is on a transition so marked: ``{}``, with
    ``recheck_every`` in seconds and ``what`` when stated.
    ``timing`` is on a timed transition and ``net_time_deadline`` on one that declares
    a deadline, each in a filter's shape (``TimingJson``). ``tries``, how many times
    a firing's function may start, and ``switched_off_when_failed`` are on every
    transition; ``wait_between_tries``, in a timing's shape, on one whose ``tries``
    is above 1. ``batch_at_least``, a number from 1 to 2^63 - 1, and ``batch_at_most``, such
    a number or ``"any"``, are on a batch transition, together, and on no
    other: a topology that gives one without the other, or a least above a numeric
    most, is refused."""

    name: str
    detail: Optional[dict[str, Any]] = None
    group: Optional[str] = None
    binding_function: Optional[dict[str, Any]] = None
    guard: Optional[dict[str, Any]] = None
    placement_function: Optional[dict[str, Any]] = None
    runs: Literal["thread", "inline", "async", "none"]
    waits_for_launch: bool
    real_time_limit: Optional[float] = None
    auto_concurrency: int
    per_thread: int
    priority: Union[float, str]
    reads_external_state: Optional[dict[str, Any]] = None
    timing: Optional[dict[str, Any]] = None
    net_time_deadline: Optional[dict[str, Any]] = None
    tries: int
    switched_off_when_failed: bool
    wait_between_tries: Optional[dict[str, Any]] = None
    batch_at_least: Optional[Annotated[StrictInt, Field(ge=1)]] = None
    batch_at_most: Optional[Union[Annotated[StrictInt, Field(ge=1)], Literal["any"]]] = None

    def _faults(self) -> Iterator[Fault]:
        yield from self._running_faults()
        yield from self._batch_faults()

    def _running_faults(self) -> Iterator[Fault]:
        """A transition carries a ``real_time_limit``, unless it has no transition function
        (``"runs": "none"``), whose firing takes no time and cannot fail: it has one try, and
        nothing switches it off."""
        if self.runs != "none":
            if self.real_time_limit is None:
                yield Fault(ValueError(
                    f"TopologyTransition lacks 'real_time_limit', which version {PROTOCOL_VERSION} of the protocol always sends "
                    f"of a transition with a transition function, and {self.name!r} has one"
                ), of=frozenset(("real_time_limit",)))
            return
        told = [
            name for name, given in (
                ("detail", self.detail is not None), ("real_time_limit", self.real_time_limit is not None),
                ("tries above 1", self.tries > 1), ("switched_off_when_failed", self.switched_off_when_failed),
            ) if given
        ]
        if told:
            yield Fault(ValueError(f"transition {self.name!r} has no transition function and carries {', '.join(told)}"))

    def _batch_faults(self) -> Iterator[Fault]:
        """Both bounds of a batch or neither, neither past what a whole number may be, and the
        least no more than the most."""
        least, most, bounds = self.batch_at_least, self.batch_at_most, frozenset(("batch_at_least", "batch_at_most"))
        if (least is None) != (most is None):
            yield Fault(ValueError(
                f"transition {self.name!r} carries {'batch_at_least' if most is None else 'batch_at_most'} alone; a "
                f"batch transition carries both batch_at_least and batch_at_most"
            ), of=bounds)
        largest = int(QuantityKinds.highest("whole"))
        past = [(name, bound) for name, bound in (("batch_at_least", least), ("batch_at_most", most))
                if isinstance(bound, int) and bound > largest]
        for name, bound in past:
            yield Fault(ValueError(
                f"transition {self.name!r} has {name} {QuantityKinds._shown(bound)}; it is a whole number, "
                f"{largest} or less"
            ))
        if not past and isinstance(most, int) and least is not None and least > most:
            yield Fault(ValueError(f"transition {self.name!r} has batch_at_least {least} above batch_at_most {most}"))

    @field_validator("tries")
    @classmethod
    def _tries(cls, value: int) -> int:
        if value < 1:
            raise ValueError(f"a transition's tries is a whole number, 1 or more, not {value!r}")
        return value

    @field_validator("guard")
    @classmethod
    def _a_guard(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if value is not None:
            GuardJson.read(value, by_name=True)
        return value

    @field_validator("binding_function")
    @classmethod
    def _a_binding_function(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if value is not None:
            _BindingFunctionJson.read(value)
        return value

    @field_validator("placement_function")
    @classmethod
    def _a_placement_function(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if value is None:
            return None
        function = value.get("function")
        if not isinstance(function, str) or not function:
            raise ValueError(f"a placement function is an object with its name as 'function', not {JsonWords.of(value)}")
        others = sorted(set(value) - {"function"})
        if others:
            raise ValueError(f"placement function {function!r} is its name alone, with no {', '.join(others)}")
        return value

    @field_validator("timing", "net_time_deadline", "wait_between_tries")
    @classmethod
    def _a_timing(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if value is not None:
            TimingJson.read(value)
        return value


class _BindingFunctionJson:
    """A binding function as the topology carries it (§5.1), in a filter's shape:
    ``{"function": "declaration_order", "arcs": [...]}`` or ``even_shares`` alike, the
    arcs as named, none meaning every arc of all; ``{"function": "as_much_as_fits",
    "arc"}``, or ``"amount"`` in its place, the amount it gives; ``{"function": "cut_to_limits", "binding_function": {"function": name}}``, a
    designer's whose answer is cut; or a designer's by its name alone."""

    # What each standard binding function takes, one member each.
    MEMBERS: ClassVar[dict[str, str]] = {
        "as_much_as_fits": "arc", "declaration_order": "arcs", "even_shares": "arcs", "cut_to_limits": "binding_function",
    }

    @staticmethod
    def read(value: Any) -> None:
        """Refuse, with ``ValueError``, a binding function with no name as its
        ``function``, a designer's with anything beside it, and a standard one whose
        members do not fit it: one missing, one it does not take, or one of the wrong
        kind."""
        function = value.get("function") if isinstance(value, dict) else None
        if not isinstance(function, str) or not function:
            raise ValueError(f"a binding function is an object with its name as 'function', not {JsonWords.of(value)}")
        given = set(value) - {"function"}
        if function not in _BindingFunctionJson.MEMBERS:
            if given:
                raise ValueError(
                    f"binding function {function!r} is a designer's, its name alone, with no {', '.join(sorted(given))}"
                )
            return
        old = sorted(given & {"least", "most"})
        if function == "as_much_as_fits" and old:
            raise ValueError(
                f"the binding function 'as_much_as_fits' has no {' and no '.join(old)} of its own: the arc it decides carries "
                f"its limits, at_least and at_most"
            )
        member = _BindingFunctionJson.MEMBERS[function]
        if member == "arc" and "amount" in given:
            member = "amount"
        if given != {member}:
            raise ValueError(f"the binding function {function!r} takes {member}, not {sorted(given)}")
        argument = value[member]
        if member in ("arc", "amount"):
            fits = isinstance(argument, str) and bool(argument)
        elif member == "arcs":
            fits = isinstance(argument, list) and all(isinstance(arc, str) and arc for arc in argument)
        else:
            _BindingFunctionJson.read(argument)
            fits = argument["function"] not in _BindingFunctionJson.MEMBERS
        if not fits:
            raise ValueError(
                f"the {member} of the binding function {function!r} is {JsonWords.of(argument)}, which does not fit it"
            )


class TimingJson:
    """A timing as the topology carries it (§5.1), in a filter's shape:
    ``{"function": "after", "length"}``, ``{"function": "every", "length", "anchor"?}``,
    ``{"function": "daily_at", "time", "utc_offset"}``, ``{"function": "doubling",
    "length"}`` for a wait between tries, or a designer's by its name
    alone, ``{"function": name}``. A length is a number of seconds, 0 or more; an
    anchor an instant's text; a time and an offset text as the drawing writes them;
    any of them ``{"parameter": name}`` for a net parameter."""

    # What each standard timing needs and may be given, as a ``Timing`` takes it.
    MEMBERS: ClassVar[dict[str, tuple[frozenset[str], frozenset[str]]]] = TAKES

    @staticmethod
    def read(value: Any) -> None:
        """Refuse, with ``ValueError``, a timing with no ``function``, and a standard
        one whose members do not fit it: one missing, one it does not take, or one of
        the wrong kind. A function that is no standard one's is a designer's, known by
        its name alone, and kept with whatever it carries."""
        if not isinstance(value, dict) or not isinstance(value.get("function"), str):
            raise ValueError(f"a timing is an object with a 'function', not {JsonWords.of(value)}")
        function = value["function"]
        if function not in TimingJson.MEMBERS:
            return
        required, optional = TimingJson.MEMBERS[function]
        given = set(value) - {"function"}
        if not required <= given or not given <= required | optional:
            raise ValueError(
                f"the timing {function!r} takes {', '.join(sorted(required))}"
                + (f" and perhaps {', '.join(sorted(optional))}" if optional else "") + f", not {sorted(given)}"
            )
        for member in sorted(given):
            argument = value[member]
            if isinstance(argument, dict) and set(argument) == {"parameter"} and isinstance(argument["parameter"], str):
                continue
            if member == "length":
                fits = isinstance(argument, (int, float)) and not isinstance(argument, bool) and argument >= 0
            else:
                fits = isinstance(argument, str)
            if not fits:
                raise ValueError(f"the {member} of the timing {function!r} is {JsonWords.of(argument)}, which does not fit it")


# A number of tokens on the wire: a whole number, never below zero.
_Counted = Annotated[StrictInt, Field(ge=0)]


class AsManyAs(Wire):
    """``{"as_many_as": arc}``: as many tokens as the input arc named ``arc``, of the
    same transition, took in the firing, an output arc's or a reach entry's ``count``
    or ``at_most`` (§5.1). Any other object is refused."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    as_many_as: str


class _ParameterNamed(Wire):
    """``{"parameter": name}``: the net parameter an arc that takes all reads a limit from,
    its ``at_least`` or ``at_most`` (§5.1). Any other object is refused."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    parameter: str


# What an output arc or a reach entry may carry as its count, and as its most (§5.1).
_OutputCount = Union[_Counted, AsManyAs]
# How many tokens an arc that takes or reads hands its transition function as a list (§5.1).
_ListOf = Union[Annotated[StrictInt, Field(ge=1)], Literal["all"]]
_OutputMost = Union[_Counted, Literal["any"], AsManyAs]


class ArcNumbers:
    """How many tokens an output arc or a reach entry carries, as the topology reads
    it (§5.1)."""

    @staticmethod
    def faults(said: str, count: Any, at_least: Optional[int], at_most: Any, *, required: bool) -> Iterator[Fault]:
        """What an output arc (``required``) or a reach
        entry says of what it puts in any but its forms: ``count`` alone, a number of
        1 or more or as many as an input arc took, or ``at_least`` and ``at_most``
        together, the most a number of 1 or more, ``"any"`` or as many as an input arc
        took. ``said`` names it."""
        has_count, has_range = count is not None, at_least is not None or at_most is not None
        if isinstance(count, int) and count < 1:
            yield Fault(ValueError(f"{said} has count {count}; an exact count is 1 or more"))
        if has_count and has_range:
            yield Fault(ValueError(f"{said} carries both a count and a range; it carries one or the other"))
        elif required and not has_count and not has_range:
            yield Fault(
                ValueError(f"{said} carries neither a count nor a range; it carries one or the other"),
                of=frozenset(("count", "at_least", "at_most")),
            )
        elif has_range and (at_least is None or at_most is None):
            yield Fault(
                ValueError(f"{said} carries a range without both at_least and at_most"), of=frozenset(("at_least", "at_most")),
            )
        if isinstance(at_most, int) and at_most < 1:
            yield Fault(ValueError(f"{said} has at_most {at_most}; a most is 1 or more"))
        elif isinstance(at_most, int) and at_least is not None and at_least > at_most:
            yield Fault(ValueError(f"{said} has at_least {at_least} above at_most {at_most}"))


class ReachEntry(Tolerant):
    """One place an input arc reaches in the nets its tokens carry (§5.1): the
    place's name there, and, where the entry declares them, how many tokens its
    transition function puts there for each net taken, ``count`` or ``at_least`` and
    ``at_most`` as an output arc carries them, and ``passes_on``, the input arc
    whose tokens it moves there; and how many it removes there, ``removes``, a
    number of 1 or more, or ``removes_at_least`` and ``removes_at_most``, a number
    of 1 or more or ``"any"``. An entry that declares no number carries ``place``
    alone, and one that removes and puts nothing its removal alone. A bare name, the
    form before 2026-12-12, and a most of 0 for what is put, the form before
    2026-12-14, are refused."""

    place: str
    count: Optional[_OutputCount] = None
    at_least: Optional[_Counted] = None
    at_most: Optional[_OutputMost] = None
    passes_on: Optional[str] = None
    removes: Optional[Annotated[StrictInt, Field(ge=1)]] = None
    removes_at_least: Optional[_Counted] = None
    removes_at_most: Optional[Union[Annotated[StrictInt, Field(ge=1)], Literal["any"]]] = None

    def _faults(self) -> Iterator[Fault]:
        said = f"the reach of {self.place!r}"
        yield from ArcNumbers.faults(said, self.count, self.at_least, self.at_most, required=False)
        least, most = self.removes_at_least, self.removes_at_most
        has_range = least is not None or most is not None
        if self.removes is not None and has_range:
            yield Fault(ValueError(f"{said} carries both removes and a range of removals; it carries one or the other"))
        elif has_range and (least is None or most is None):
            yield Fault(
                ValueError(f"{said} carries a range of removals without both removes_at_least and removes_at_most"),
                of=frozenset(("removes_at_least", "removes_at_most")),
            )
        if isinstance(most, int) and (least or 0) > most:
            yield Fault(ValueError(f"{said} has removes_at_least {least} above removes_at_most {most}"))


class Arc(Tolerant):
    """An arc as the topology lists it (§5.1): its declared ``name``; ``port``, one
    of the ports of ``place`` when ``place`` is a subnet place (§12.7).

    An input arc carries ``does``. One that takes or reads carries ``list_of``, a
    number of 1 or more or ``"all"``, where it declares one, and ``at_least``
    exactly when that is ``"all"``; with neither it hands one token. One that takes
    ``"all"`` carries ``at_most``, a number of 1 or more, where it declares one, and either
    may be ``{"parameter": name}``, a net parameter. An inhibitor
    arc carries ``count``, a number. Each carries ``filter`` and ``reaches`` when
    it declares them. This runner writes ``does`` as ``"take"``, ``"read"`` or
    ``"inhibit"``; when a topology is read it is any string, and one this version
    does not know is kept as it came. ``filter`` is kept as the JSON it came as: a
    filter with no ``function``, or whose members do not fit its function, refuses
    the arc, and a designer's filter is kept by its name (§13.2). ``reaches``, on an
    arc that takes from a place whose tokens carry nets, lists every place its
    transition function changes in those nets (``ReachEntry``), in the order
    declared. ``cancels_reserved``, ``true`` and only where declared, on an arc that
    takes from such a place, says it cancels the firings reserved in the nets of the
    tokens it takes; a topology that gives it to an arc that reads or inhibits, or to
    an output arc, is refused. ``chosen_by``, ``"binding_function"`` and only there, on
    an arc that takes, says its transition's binding function decides its tokens; on
    any other arc it is refused too.

    An output arc carries how many tokens a firing produces along it: ``count``, a
    number of 1 or more or as many as an input arc took (``AsManyAs``), ``1`` for an
    arc that declares nothing; or ``at_least`` and ``at_most``, the most a number of
    1 or more, ``"any"`` or as many as an input arc took. It carries ``passes_on``,
    the input arc whose tokens it passes on, where it passes tokens on. A topology
    whose output arc carries neither form, or both, or a value of another shape, is
    refused, as one whose input arc carries what it cannot: a ``count`` that is no
    number of tokens, a ``count`` on an arc that takes or reads, a ``list_of``
    on any other arc, or a limit that is none of an arc that takes all.

    ``recheck_limits_when_landing``, ``true`` and only where declared, on an output arc that
    leaves its amount to the transition function and reads a limit from a net parameter, says
    that its limits are checked again as a firing lands; on any other arc it is refused."""

    name: str
    place: str
    port: Optional[str] = None
    transition: str
    direction: Literal["in", "out"]
    does: Optional[str] = None
    list_of: Optional[_ListOf] = None
    count: Optional[Union[_Counted, Literal["all"], AsManyAs]] = None
    amount: Optional[Union[_Amount, str]] = None
    at_least: Optional[Union[_Amount, _ParameterNamed]] = None
    at_most: Optional[Union[_OutputMost, StrictFloat, _ParameterNamed]] = None
    passes_on: Optional[str] = None
    filter: Optional[dict[str, Any]] = None
    reaches: Optional[list[ReachEntry]] = None
    cancels_reserved: Optional[Literal[True]] = None
    chosen_by: Optional[Literal["binding_function"]] = None
    recheck_limits_when_landing: Optional[Literal[True]] = None

    @field_validator("filter")
    @classmethod
    def _a_filter(cls, value: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if value is not None:
            FilterJson.read(value, by_name=True)
        return value

    @classmethod
    def _told_at(cls) -> dict[str, At]:
        """In the order an arc's faults are told (``OfArc``)."""
        return {name: (OfArc.of_fields((name,)), position) for position, name in enumerate(cls.model_fields)}

    def _faults(self) -> Iterator[Fault]:
        """What the arc carries that no arc does, each told as what of it is wrong (``_ArcAmount.placed``)."""
        yield from _ArcAmount.placed(self._faults_of_tokens() if self.amount is None else _ArcAmount.faults(self))
        if self.recheck_limits_when_landing:
            yield from _ArcAmount.placed(_ArcAmount.rechecks(self))

    def _faults_of_tokens(self) -> Iterator[Fault]:
        """An input arc that takes or reads carries ``list_of`` or nothing, never
        ``count``; an inhibitor arc carries a ``count``, a number of tokens, never
        ``"all"`` or ``list_of``, and a ``count`` on an arc whose ``does`` this
        version does not know is a number too; an output arc carries its number
        in one of its forms, never ``"all"`` or ``list_of``. ``cancels_reserved`` and
        ``chosen_by`` are on no output arc and no arc that reads or inhibits."""
        said = _arc_words(self)
        if isinstance(self.at_least, (int, float)) and self.at_least < 0:
            yield Fault(ValueError(f"{said} has at_least {self.at_least}; a least is 0 or more"))
        if self.direction == "in" and (isinstance(self.at_least, float) or isinstance(self.at_most, float)):
            yield Fault(ValueError(f"{said} has a limit that is no whole number; tokens are counted"))
        other = self.direction == "out" or self.does in ("read", "inhibit")
        has = f"{said} {'' if self.direction == 'out' else f'{self.does}s and '}has"
        if self.cancels_reserved and other:
            yield Fault(ValueError(
                f"{has} cancels_reserved; only an arc that takes cancels what is reserved in the nets of the tokens it "
                f"takes"
            ), (OfArc.CANCELS_RESERVED,))
        if self.chosen_by is not None and other:
            yield Fault(ValueError(f"{has} chosen_by; a binding function decides only arcs that take"), (OfArc.FUNCTION,))
        if self.direction == "in":
            if self.does in ("take", "read") and self.count is not None:
                yield Fault(ValueError(
                    f"{said} {self.does}s and has count {JsonWords.of(self.count.wire() if isinstance(self.count, AsManyAs) else self.count)}; "
                    f"an arc that takes or reads carries "
                    f"list_of where it declares one, and an inhibitor arc alone a count"
                ))
            elif self.count == "all" or isinstance(self.count, AsManyAs):
                shown = JsonWords.of(self.count.wire() if isinstance(self.count, AsManyAs) else self.count)
                yield Fault(ValueError(
                    f"{said} inhibits and has count {shown}; an inhibitor arc's count is a number" if self.does == "inhibit"
                    else f"{said} has count {shown}; an input arc's count is a number"
                ))
            if self.does == "inhibit" and self.list_of is not None:
                yield Fault(ValueError(
                    f"{said} inhibits and has list_of {JsonWords.of(self.list_of)}; an inhibitor arc carries a count"
                ))
            yield from self._limit_faults(said)
            return
        if self.list_of is not None:
            yield Fault(ValueError(f"{said} has list_of {JsonWords.of(self.list_of)}; an output arc carries a count or a range"))
        if self.count == "all":
            yield Fault(ValueError(f"{said} has count \"all\"; an output arc's count is a number or as many as an input arc"))
        # A real limit, or one that is a net parameter, is of an amount left to the transition
        # function: judged with the arc's place (``Topology``).
        yield from ArcNumbers.faults(said, self.count, self.at_least, self.at_most, required=self.list_of is None)

    def _limit_faults(self, said: str) -> Iterator[Fault]:
        """An input arc's ``at_least`` and ``at_most``: a most, or a net parameter, on one that
        takes all alone, a most a number of 1 or more, and no least above a most. An arc whose
        ``does`` this version does not know is not judged."""
        least, most = self.at_least, self.at_most
        if self.does not in ("take", "read", "inhibit"):
            return
        if (self.does != "take" or self.list_of != "all") and (most is not None or isinstance(least, _ParameterNamed)):
            what = "at_least" if most is None else "at_most"
            shown = JsonWords.of(limit.wire() if isinstance(limit := getattr(self, what), Wire) else limit)
            yield Fault(ValueError(
                f"{said} has {what} {shown}; only an arc that takes all carries an at_most, or a limit that is a net "
                f"parameter"
            ), of=frozenset(("list_of",)))
        elif isinstance(most, AsManyAs) or most in ("any", 0):
            shown = JsonWords.of(most.wire() if isinstance(most, AsManyAs) else most)
            yield Fault(ValueError(f"{said} has at_most {shown}; an input arc's most is a number of 1 or more, or a net parameter"))
        elif isinstance(least, int) and isinstance(most, int) and least > most:
            yield Fault(ValueError(f"{said} has at_least {least} above at_most {most}"))


def _arc_words(arc: Arc) -> str:
    """An arc as a refusal to read it names it."""
    return f"{'output' if arc.direction == 'out' else 'input'} arc {arc.name!r}"


class _ArcAmount:
    """What an arc on a quantitative place carries, as the topology reads it (§5.1)."""

    # What goes with tokens, on no arc of an amount.
    OF_TOKENS: ClassVar[tuple[str, ...]] = (
        "list_of", "count", "passes_on", "filter", "reaches", "cancels_reserved", "chosen_by",
    )

    @staticmethod
    def placed(faults: Iterator[Fault], *before: int) -> Iterator[Fault]:
        """``faults`` of one arc, each told as what of it is wrong (``OfArc``), its number where it
        does not say, after the position ``before``."""
        yield from (replace(fault, at=(*before, *(fault.at or (OfArc.NUMBER,)))) for fault in faults)

    @staticmethod
    def faults(arc: Arc) -> Iterator[Fault]:
        """What is wrong with an arc with an ``amount`` that no arc declares: one with
        what goes with tokens; an amount that is no number above 0, no name on an arc that takes or
        puts, and no ``"all"`` on one that reads; and a limit beside a fixed amount, a most of a
        survey, one of another shape, or a least above its most."""
        said, amount = _arc_words(arc), arc.amount
        beside = [name for name in _ArcAmount.OF_TOKENS if getattr(arc, name) is not None]
        if beside:
            yield Fault(ValueError(f"{said} carries an amount and {', '.join(beside)}, which goes with tokens"), (OfArc.of_fields(beside),))
        shown, moves = JsonWords.of(amount), arc.direction == "out" or arc.does == "take"
        does = "" if arc.direction == "out" else f"{arc.does}s and "
        if isinstance(amount, str):
            surveys = arc.direction == "in" and arc.does == "read" and amount == "all"
            if not surveys and (not moves or amount in ("", "all")):
                yield Fault(ValueError(f"{said} {does}has amount {shown}, which is none it carries"))
        elif amount is not None and amount <= 0:
            yield Fault(ValueError(f"{said} has amount {shown}; an arc's amount is above 0"))
        least, most = arc.at_least, arc.at_most
        given = [name for name, limit in (("at_least", least), ("at_most", most)) if limit is not None]
        if given and not isinstance(amount, str):
            yield Fault(ValueError(f"{said} has a fixed amount and {', '.join(given)}"))
        if amount == "all" and (most is not None or isinstance(least, _ParameterNamed)):
            yield Fault(ValueError(f"{said} surveys and has {'at_most' if most is not None else 'a net parameter as its at_least'}"))
        if isinstance(most, AsManyAs) or most == "any":
            yield Fault(ValueError(f"{said} has at_most {JsonWords.of(most.wire() if isinstance(most, AsManyAs) else most)}"))
        if amount != "all" and isinstance(least, (int, float)) and least < 0:
            yield Fault(ValueError(f"{said} has at_least {least}; a least is 0 or more"))
        yield from _ArcAmount._limits_agree(said, least, most)

    @staticmethod
    def rechecks(arc: Arc) -> Iterator[Fault]:
        """Why ``arc``, which has ``recheck_limits_when_landing``, is none that declares it: it
        leaves no amount to the transition function, or neither of its limits is a net parameter."""
        has = f"{_arc_words(arc)} has recheck_limits_when_landing"
        if arc.direction == "in" or arc.amount is not None or arc.count is not None:
            yield Fault(ValueError(f"{has}; only an output arc that leaves its amount to the transition function carries it"))
        elif not (isinstance(arc.at_least, _ParameterNamed) or isinstance(arc.at_most, _ParameterNamed)):
            yield Fault(ValueError(f"{has}; neither at_least nor at_most is a net parameter"))

    @staticmethod
    def _limits_agree(said: str, least: Any, most: Any) -> Iterator[Fault]:
        """A most of 0 or less, or a least above its most."""
        if isinstance(most, (int, float)) and most <= 0:
            yield Fault(ValueError(f"{said} has at_most {most}; a most is above 0"))
        elif isinstance(least, (int, float)) and isinstance(most, (int, float)) and least > most:
            yield Fault(ValueError(f"{said} has at_least {least} above at_most {most}"))

    @staticmethod
    def faults_at(arc: Arc, place: Union[TopologyPlace, TopologyQuantitativePlace]) -> Iterator[Fault]:
        """Why an arc does not fit its place; read each number it
        carries as one of the place's kind."""
        said = _arc_words(arc)
        if isinstance(place, TopologyPlace):
            if arc.amount is not None:
                yield Fault(ValueError(f"{said} carries an amount, and place {place.name!r} holds tokens"))
            if arc.direction == "out" and (isinstance(arc.at_least, _ParameterNamed) or isinstance(arc.at_most, _ParameterNamed)):
                yield Fault(ValueError(f"{said} reads its range from a net parameter; an output arc's is of numbers"))
            if isinstance(arc.at_least, float) or isinstance(arc.at_most, float):
                yield Fault(ValueError(f"{said} has a limit that is no whole number; tokens are counted"))
            return
        on = f"{said} is on quantitative place {place.name!r} and carries"
        beside = [name for name in _ArcAmount.OF_TOKENS if getattr(arc, name) is not None]
        if beside or isinstance(arc.at_most, AsManyAs):
            yield Fault(
                ValueError(f"{on} {', '.join(beside) or 'as many as an input arc took'}, which goes with tokens"),
                (OfArc.of_fields(beside),),
            )
        if arc.amount is None and arc.direction == "in":
            yield Fault(ValueError(f"{on} no amount"))
        for name in ("amount", "at_least", "at_most"):
            given = getattr(arc, name)
            if isinstance(given, (int, float)):
                read = WrittenAmounts.read(place.quantity, given)
                unfit = QuantityKinds.contradiction(place.quantity, read, f"the {name}")
                if unfit is not None:
                    yield Fault(ValueError(f"{said}: {unfit}"))
                setattr(arc, name, read)
        yield from _ArcAmount._limits_agree(said, arc.at_least, arc.at_most)


class Control(Tolerant):
    """A control the net declares (§5.1), which ``press`` runs (§6): a ``ControlSpec``
    without its ``to_command``. ``node``, ``action`` and ``config`` are left out when
    absent or empty; ``config.value`` is the initial value of a kind that has one."""

    name: str
    label: str
    kind: Literal["button", "toggle", "slider", "select", "text"]
    node: Optional[str] = None
    action: Optional[Literal["inject", "fire", "switch", "launch", "cancel"]] = None
    config: Optional[dict[str, Any]] = None


class TopologyCriterion(Tolerant):
    """A completion criterion of a net (§5.1): the ``place`` it names, ``port`` beside it for a port of
    one of its subnet places; ``at_least`` and ``at_most``, those it declares; and ``filter``, written as
    an arc's is."""

    place: str
    port: Optional[str] = None
    at_least: Optional[_Amount] = None
    at_most: Optional[_Amount] = None
    filter: Optional[dict[str, Any]] = None


class Topology(Tolerant):
    """``completion_criteria``: the net's completion criteria in the order declared, absent when it
    declares none. ``groups``: the net's groups in declared order, absent when it has none,
    each net's own (§5.1). ``exposed``: ``true`` on a net whose definition declares it
    exposed, absent otherwise, so a net that shows no ``exposed`` is encapsulated (§5.1, §12.7).
    ``tie_break``: how the net chooses among the transitions it offers when it has no
    selector, ``"first_declared"``, ``"last_declared"`` or ``"round_robin"``, on every
    topology; ``selector``: the name of the net's selector, present only when it has
    one (§5.1). Read tolerantly, with its places, transitions, arcs and controls
    (``Tolerant``)."""

    places: list[Annotated[
        Union[
            Annotated[Union[TopologyPlace, TopologySubnetPlace], Tag("tokens")],
            Annotated[TopologyQuantitativePlace, Tag("amount")],
        ],
        Discriminator(_place_form),
    ]]
    transitions: list[TopologyTransition]
    arcs: list[Arc]
    groups: Optional[list[str]] = None
    exposed: Optional[bool] = None
    tie_break: str
    selector: Optional[str] = None
    completion_criteria: Optional[list[TopologyCriterion]] = None
    hints: Optional[dict[str, Any]] = None
    controls: Optional[list[Control]] = None

    def _faults(self) -> Iterator[Fault]:
        """An arc on a quantitative place carries an amount, or, an output arc, the range the
        transition function gives one in, in numbers of the place's kind, and nothing that goes
        with tokens; an arc on a place of tokens carries none of that. An arc whose ``does`` this
        version does not know, or whose place the topology does not list, is not judged."""
        holding: dict[tuple[str, Optional[str]], Union[TopologyPlace, TopologyQuantitativePlace]] = {}
        for place in self.places:
            if isinstance(place, TopologySubnetPlace):
                holding.update({(place.name, port.name): port for port in place.ports})
            else:
                holding[(place.name, None)] = place
        at = list(type(self).model_fields).index("arcs")
        for position, arc in enumerate(self.arcs):
            place = holding.get((arc.place, arc.port))
            if place is not None and (arc.direction == "out" or arc.does in ("take", "read", "inhibit")):
                yield from _ArcAmount.placed(_ArcAmount.faults_at(arc, place), at, position)


class Counts(Wire):
    """The four counts of a transition's firings, or of a net's (§5.2, §5.4)."""

    reserved: int
    launched: int
    landed: int
    failed: int


class OutrankedBy(Wire):
    """What holds an enabled transition back by priority (§5.2, §7.2): the
    transition the ``outranked`` refusal names and its priority, with ``firing`` when
    a firing of it in flight holds it back rather than its being firable."""

    transition: str
    priority: float
    firing: Optional[int] = None


class HeldBy(Wire):
    """A firing that holds a token (§5.3) or a net (§12.3): its id and transition,
    ``nested_id`` of the net it is a firing of when that is not the loaded net,
    ``reserved``, present only as true, while the firing is reserved (§6.3),
    ``between_tries``, present only as true, while it is between tries, and
    ``cancel_asked``, present only as true, once its cancel was asked."""

    firing: int
    transition: str
    nested_id: Optional[str] = None
    reserved: Optional[bool] = None
    between_tries: Optional[bool] = None
    cancel_asked: Optional[bool] = None


class FiringToken(Wire):
    """A token a firing in flight took or reads (§5.2): ``arc``, ``place`` (``port``
    beside it for a port) and ``does`` as in ``launched``, with the token's whole
    entry as the state lists one (``Token``)."""

    arc: str
    place: str
    port: Optional[str] = None
    does: Literal["take", "read"]
    id: str
    label: str
    fill: Optional[str] = None
    type_name: Optional[str] = None
    keys: Optional[dict[str, Union[str, int, bool, float]]] = None
    nets: Optional[list["NestedNet"]] = None
    held_by: Optional[list[HeldBy]] = None


class RoomReserved(Wire):
    """The room a firing reserved in one place for tokens coming (§5.2, §7.1): a
    place of the firing's own net named as an arc names its place, ``port`` beside
    it for a port of a subnet place, or a place of a net a taken token carries,
    named by that net's ``nested_id`` and the place's name there; and ``room``."""

    place: str
    port: Optional[str] = None
    nested_id: Optional[str] = None
    room: int


class LeftBehind(Wire):
    """Tokens an arc that takes all left in its place because a place's limit held
    its take back (§5.2, §7.1): the input arc, how many of the tokens its filter
    accepted it left, the place whose limit it was, named as in ``RoomReserved``,
    and which limit: ``"minimum"``, the arc's own place keeping its minimum, or
    ``"room"``, a place with no room for more. This runner writes only those two;
    a ``limit`` read that this version does not know is kept as it came, as an
    arc's ``does`` is (``Arc``)."""

    arc: str
    left: int
    place: str
    port: Optional[str] = None
    nested_id: Optional[str] = None
    limit: str


class FiringAmount(Wire):
    """An amount a firing moves along one arc, or reads and holds until it ends (§5.2, §8): the
    arc, its place, ``port`` beside it for a port, ``does``, ``"take"``, ``"read"`` or ``"put"``, and
    the ``amount``, a number of the place's kind."""

    arc: str
    place: str
    port: Optional[str] = None
    does: Literal["take", "read", "put"]
    amount: _Amount


class HeldBack(Wire):
    """Why a limit alone holds a transition back, which has the tokens for a
    firing (§5.2, §7.2): which limit, as in ``LeftBehind``, or ``"at_most"``, an arc's own,
    which its binding function's answer is above; the transition's arc
    whose limit it is, the input arc for a minimum or an arc's own, the output arc for room, the
    reaching input arc for room in a carried net; and the place, named as in
    ``RoomReserved``, a carried net's the net of the oldest token that arc would
    take. No numbers of a place of tokens: the marking and the topology hold them.

    At a quantitative place, ``asked``, the amount asked, a put less the transition's own take there,
    and ``had``, the figure it was compared with, for an amount too small to change the place's number
    that number; and ``also``, every further reason that the same take does not fit, in the same form, absent
    where there is none. There ``limit`` may be ``"read"``, what other firings read, and in
    ``also`` ``"own_read"`` too, what the transition itself reads."""

    limit: str
    arc: str
    place: str
    port: Optional[str] = None
    nested_id: Optional[str] = None
    asked: Optional[_Amount] = None
    had: Optional[_Amount] = None
    also: Optional[list["HeldBack"]] = None


class WorkInside(Wire):
    """What a transition with no binding waits for along an arc whose filter accepts only a
    token with nothing in flight inside, and has accepted none (§5.2): the arc; the first
    token the filter refused for the work inside it alone; and the firing in flight there,
    as a ``waiting`` names a holder, its ``state`` ``"in_flight"``."""

    arc: str
    token: "WaitingToken"
    holder: "WaitingHolder"


class FailureInside(Wire):
    """The function that failed in a net inside, on account of which the key ``key`` of a
    token is false, and a filter of a transition with no binding refused the token (§5.2): the
    token's place and id, absent for a subnet that the arc reads whole; the way to the failed function's net, as a ``path`` from the loaded net,
    and that net's nested id; its transition, or the place that its completion criterion names,
    one of the two; and the type and the message of its error."""

    key: str
    place: str
    port: Optional[str] = None
    token: Optional[str] = None
    path: Optional[list["PathStep"]] = None
    nested_id: Optional[str] = None
    transition: Optional[str] = None
    criterion: Optional["CriterionPlace"] = None
    error_type: str
    message: str


class CriterionPlace(Wire):
    """The place that a completion criterion names (§5.1), ``port`` beside it for a port of one of
    the net's subnet places."""

    place: str
    port: Optional[str] = None


class FiringReserved(Wire):
    """``due_at``, for a firing of a timed transition, the due instant it was chosen
    for, and ``times``, for a batch firing, how many times it does its transition
    (§5.2). One firing of a transition reserved and not launched (§5.2): its id, when it
    was reserved, every token it took or reads, and, each when not empty, the room it
    reserved (``room_reserved``), what its arcs that take all left behind
    (``left_behind``) and what it moves and reads at quantitative places (``amounts``); and ``cancel_asked``, present only as true, once its cancel was asked."""

    firing: int
    reserved_at: str
    due_at: Optional[str] = None
    tokens: list[FiringToken]
    room_reserved: Optional[list[RoomReserved]] = None
    left_behind: Optional[list[LeftBehind]] = None
    times: Optional[int] = None
    amounts: Optional[list[FiringAmount]] = None
    cancel_asked: Optional[bool] = None


class FiringInFlight(Wire):
    """``due_at`` and ``times`` as in ``FiringReserved``, and ``deadline_at``, its net-time deadline,
    where its transition declares one (§5.2). One firing of a transition in flight (§5.2): its id, when it launched,
    every token it took or reads, and ``room_reserved``, ``left_behind``, ``amounts`` and ``cancel_asked`` as in
    ``FiringReserved``;
    ``try_number``, the number of its try in flight, where it is above 1."""

    firing: int
    launched_at: str
    due_at: Optional[str] = None
    deadline_at: Optional[str] = None
    tokens: list[FiringToken]
    room_reserved: Optional[list[RoomReserved]] = None
    left_behind: Optional[list[LeftBehind]] = None
    times: Optional[int] = None
    amounts: Optional[list[FiringAmount]] = None
    try_number: Optional[int] = None
    cancel_asked: Optional[bool] = None


class FiringBetweenTries(Wire):
    """One firing of a transition between tries (§5.2), shaped as a ``FiringInFlight``,
    with ``try_number``, the tries made so far, and ``next_try_at``, when the next is
    due."""

    firing: int
    launched_at: str
    due_at: Optional[str] = None
    deadline_at: Optional[str] = None
    tokens: list[FiringToken]
    room_reserved: Optional[list[RoomReserved]] = None
    left_behind: Optional[list[LeftBehind]] = None
    times: Optional[int] = None
    amounts: Optional[list[FiringAmount]] = None
    cancel_asked: Optional[bool] = None
    try_number: int
    next_try_at: str


class TransitionState(Wire):
    """A transition's state (§5.2): ``enabling_degree``, ``waiting_for_free_token``,
    ``firable``, ``waiting_for_thread``, ``outranked_by``, ``held_back``,
    ``waiting_for_work_inside``, ``failure_inside``, ``no_completion_criteria``, ``enabling_failed``,
    ``binding_failed`` and ``priority_failed`` as in ``EnablingEntry``; ``reserved``, its firings reserved, in the order reserved;
    ``in_flight``, its firings in flight, oldest first; ``between_tries``, its firings
    between tries, in the order first launched; ``priority``
    worked out from its oldest binding, absent when it has none; ``enabled_since``,
    ``due`` and ``timing_failed`` as in ``EnablingEntry``."""

    switched_on: bool
    enabled: bool
    enabling_degree: int
    waiting_for_free_token: bool
    firable: bool
    waiting_for_thread: bool
    reserved: list[FiringReserved]
    in_flight: list[FiringInFlight]
    between_tries: list[FiringBetweenTries]
    counts: Counts
    priority: Optional[float] = None
    outranked_by: Optional[OutrankedBy] = None
    held_back: Optional[HeldBack] = None
    waiting_for_work_inside: Optional[WorkInside] = None
    failure_inside: Optional[FailureInside] = None
    no_completion_criteria: Optional["WaitingToken"] = None
    enabling_failed: Optional[bool] = None
    binding_failed: Optional[bool] = None
    priority_failed: Optional[bool] = None
    enabled_since: Optional[str] = None
    due: Optional[str] = None
    timing_failed: Optional[bool] = None


class PathStep(Wire):
    """One step of a ``path`` (§12.1), one level of nesting. A net carried by a
    token is ``{place, token, net}``: the place that holds the token, the token's
    id and the net's name within the token (``""`` for a token that is itself a
    net). A subnet is ``{place}`` alone, the subnet place. Names are compared
    exactly as given, whatever characters they hold. Frozen, so a path is a
    value that can be kept and compared."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    place: str
    token: Optional[str] = None
    net: Optional[str] = None


class NestedNet(Wire):
    """One inner net a token holds (§12.2): its name within the token, its stable
    id, its path as of now, the template that built it, its ``marking_stamp`` as it
    stands, and how many tokens it holds in all its places."""

    name: str
    nested_id: str
    path: list[PathStep]
    template: Optional[str] = None
    marking_stamp: int
    count: int


class Token(Wire):
    """A token's entry (§5.3): ``held_by``, the firings that hold it, of either net
    at a port, in the order of holders (§12.3), absent when it is free."""

    id: str
    label: str
    fill: Optional[str] = None
    type_name: Optional[str] = None
    keys: Optional[dict[str, Union[str, int, bool, float]]] = None
    nets: Optional[list[NestedNet]] = None
    held_by: Optional[list[HeldBy]] = None


class Level(Wire):
    """What a quantitative place holds (§5.3), its entry in a marking and in each event that
    changes it: ``amount``, what is present; ``out``, what firings took from it; ``coming``, the
    room they reserved in it beyond that, on a place that declares a capacity and on no other; and
    ``reading``, the most that one of them reads there, absent where none does. Each is a number
    of the place's kind, a port's counting the firings of both nets."""

    amount: _Amount
    out: _Amount
    coming: Optional[_Amount] = None
    reading: Optional[_Amount] = None


class FiringAmountNow(FiringAmount):
    """A ``FiringAmount`` as an event of its firing tells it (§7.1), with ``level``, what its place
    holds once the event is done, so that no reader adds or subtracts."""

    level: Level


class PlaceMarking(Wire):
    """``count`` is every token present; ``matching`` how many the connection's filter
    keeps (§13.4), present only while a filter is set; ``out`` and ``coming``, on a
    place that declares a capacity and on no other, the tokens firings reserved or in
    flight took from it and the room they reserved in it beyond those, a port's
    counting the firings of both nets (§5.3)."""

    count: int
    matching: Optional[int] = None
    out: Optional[int] = None
    coming: Optional[int] = None
    tokens: list[Token]


class SubnetEntry(Wire):
    """The subnet a subnet place holds, as the net around it sees it (§12.7): the
    fields of a token's ``nets[]`` entry without ``name``. ``count`` is the
    number of tokens in the subnet's own places, its ports included."""

    nested_id: str
    path: list[PathStep]
    template: Optional[str] = None
    marking_stamp: int
    count: int


class SubnetMarking(Wire):
    """A subnet place's entry in ``marking.places`` (§5.3, §12.7): its subnet,
    and each port's ``count``, ``matching`` and ``tokens`` as a place has them, or its
    ``Level``."""

    subnet: SubnetEntry
    ports: dict[str, Union[PlaceMarking, Level]]


class Marking(Wire):
    """Each place's entry by its name (§5.3): a place's tokens, a subnet place's subnet and
    ports, or a quantitative place's ``Level``."""

    places: dict[str, Union[PlaceMarking, SubnetMarking, Level]]


class Progress(Wire):
    """``last_landed`` and ``last_progress_at`` are always sent, ``null`` before any
    landing (§5.4)."""

    nullable_fields: ClassVar[frozenset[str]] = frozenset({"last_landed", "last_progress_at"})

    counts: Counts
    last_landed: Optional[str]
    last_progress_at: Optional[str]


class AbandonedFiring(Wire):
    """A firing whose function the engine abandoned and which has not returned (§5,
    §6.3): ``kind``, why its firing failed, and ``launched_at``, when it launched;
    ``generation`` for a firing of an earlier generation (§6.3)."""

    firing: int
    transition: str
    kind: Literal["timed_out", "deadline_passed", "cancelled"]
    launched_at: str
    generation: Optional[int] = None


class ThreadLimit(Wire):
    """The loaded net's ``threads`` (§5): ``limit``, the thread limit ``load`` set;
    ``in_use``, the threads in use, ``[per_thread, count]`` pairs in ascending
    ``per_thread``, ``count`` the calls on threads of transition functions whose
    transitions declare that ``per_thread``, above 0, counted over the loaded net and
    every net inside it; and ``refused``, true while the system refuses a thread in
    the tree, sent only then."""

    limit: int
    in_use: list[tuple[int, int]]
    refused: Optional[Literal[True]] = None


class ClockReading(Wire):
    """The clock a net goes by, in its state (§5): ``kind``, ``"real"`` or
    ``"simulated"``; ``now``, its reading; and ``rate`` for a simulated clock, a whole
    number written without a fraction. A net inside another tells the clock of the
    outermost net."""

    kind: Literal["real", "simulated"]
    now: str
    rate: Optional[Union[StrictInt, float]] = None
    next_due: Optional[str] = None


class WaitingToken(Wire):
    """A token a ``waiting`` names (§5): its ``place``, ``port`` beside it for a port
    of one of the net's subnet places, and its ``id``, a string (§2). Without ``id``, the subnet of
    the subnet place ``place``, which an arc reads whole (§5.1)."""

    place: str
    port: Optional[str] = None
    id: Optional[str] = None


class WaitingAmount(Wire):
    """The amount a ``waiting`` names in place of a token (§5): its ``place``, ``port`` beside
    it for a port of one of the net's subnet places, and the ``amount`` the transition would
    take."""

    place: str
    port: Optional[str] = None
    amount: _Amount


class WaitingHolder(Wire):
    """The firing that holds a token a ``waiting`` names, has the thread one of kind
    ``thread`` waits for, or holds the net what one of kind ``clock`` names is due in
    (§5): its id where one is listed, its transition, ``path`` and ``nested_id`` of its
    net when that is not the loaded net, and ``state``: ``"reads"``, ``"keeps"`` (its function abandoned),
    ``"in_flight"``, ``"reserved"`` or ``"between_tries"`` (in a net the token carries, or holding the net),
    ``"in_flight"`` for a thread; and ``cancel_asked``, present only as true, once its
    cancel was asked."""

    firing: Optional[int] = None
    transition: str
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None
    state: Literal["reads", "keeps", "in_flight", "reserved", "between_tries"]
    cancel_asked: Optional[bool] = None


class Waiting(Wire):
    """What a net waits for (§5): the library's answer, one of six ``kind``s, with
    ``words`` for people and the fields its kind carries; one of kind ``held`` with no
    ``token`` speaks of the net asked itself, and one of kind ``free_token`` names an ``amount``
    in place of a ``token`` where what other firings read leaves too little to take. ``path`` and ``nested_id``,
    of the net it is about when that is not the loaded net, are from the loaded net
    down, whichever net was asked; an instant is written as the wire writes one."""

    kind: Literal["launch", "thread", "clock", "switch", "free_token", "held"]
    words: str
    firing: Optional[int] = None
    transition: Optional[str] = None
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None
    at: Optional[str] = None
    what: Optional[Literal["fire", "recheck", "try", "deadline"]] = None
    switched_off: Optional[bool] = None
    clock: Optional["Waiting"] = None
    token: Optional[WaitingToken] = None
    amount: Optional[WaitingAmount] = None
    use: Optional[Literal["take", "read", "handed", "at_place", "change"]] = None
    holder: Optional[WaitingHolder] = None


class HeldBackBy(Wire):
    """One thing that holds back what a run that stopped waits for (§6.3), told apart by
    ``kind``: ``"held_net"``, the firing ``holder`` holds its net; ``"token"``, ``holder`` uses
    the ``token``, or reads of the ``amount``, that the transition would ``use`` so;
    ``"thread"``, ``holder`` has the thread; ``"not_fired_here"``, the run launches nothing new
    in its net, and ``why``; ``"outranked"``, ``outranked_by``; ``"abandoned_function"``, that
    of ``holder`` has not returned; ``"switched_off"``, its transition is. ``next_try_at`` is
    when a ``holder`` between tries is tried again."""

    kind: Literal["held_net", "token", "thread", "not_fired_here", "outranked", "abandoned_function", "switched_off"]
    holder: Optional[WaitingHolder] = None
    next_try_at: Optional[str] = None
    why: Optional[Literal["around", "driven", "held_still"]] = None
    outranked_by: Optional[OutrankedBy] = None
    token: Optional[WaitingToken] = None
    amount: Optional[WaitingAmount] = None
    use: Optional[Literal["take", "read", "handed", "at_place", "change"]] = None


class WaitedFor(Wire):
    """One thing that a run that stopped waits for (§6.3): ``kind``, as a ``waiting``'s, or
    ``"abandoned_function"`` or ``"in_flight"``; ``words`` for people; ``path`` and
    ``nested_id`` of the net it is in when that is not the loaded net; its ``transition`` and
    ``firing``, its instant ``at`` and ``what`` is due then, where it has them; and
    ``held_back_by``, all that is known to hold it back, absent where nothing is."""

    kind: Literal["clock", "launch", "thread", "switch", "free_token", "held", "abandoned_function", "in_flight"]
    words: str
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None
    transition: Optional[str] = None
    firing: Optional[int] = None
    at: Optional[str] = None
    what: Optional[Literal["fire", "recheck", "try", "deadline"]] = None
    held_back_by: Optional[list[HeldBackBy]] = None


class State(Wire):
    """``get_state``; ``path``, ``nested_id`` and ``template`` for an inner net (§12.3),
    and ``held_by`` for one a firing holds. ``abandoned`` lists the net's own firings
    whose abandoned functions have not been told returned; ``threads`` is the loaded
    net's; ``waiting``, a reading, what the net waits for, absent where nothing does."""

    protocol_version: int
    runtime: str
    net: str
    generation: int
    marking_stamp: int
    running: bool
    running_stamp: int
    clock: ClockReading
    topology: Topology
    transitions: dict[str, TransitionState]
    marking: Marking
    progress: Progress
    abandoned: list[AbandonedFiring]
    threads: ThreadLimit
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None
    template: Optional[str] = None
    held_by: Optional[list[HeldBy]] = None
    waiting: Optional[Waiting] = None


# --- other results (§6) ---------------------------------------------------------------------
#
# Every result but those of ``describe`` and ``shutdown`` carries ``running`` and
# ``running_stamp`` (§4), those built as plain dicts too.


class PlaceTokens(Wire):
    place: str
    port: Optional[str] = None
    marking_stamp: int
    running: bool
    running_stamp: int
    count: int
    matching: Optional[int] = None
    offset: int
    limit: int
    tokens: list[Token]
    has_more: bool
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None


class TokenValue(Wire):
    """``get_token``: ``value`` for ``kind: "json"`` (which may be JSON ``null``),
    ``text`` for ``kind: "text"``; ``marking_stamp`` of the net the token is in."""

    nullable_fields: ClassVar[frozenset[str]] = frozenset({"value"})

    id: str
    place: str
    type_name: str
    kind: Literal["json", "text"]
    value: Any = None
    text: Optional[str] = None
    marking_stamp: int
    running: bool
    running_stamp: int
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None
    nets: Optional[list[NestedNet]] = None
    held_by: Optional[list[HeldBy]] = None


class QueryResult(Wire):
    """``query`` (§13.3): ``matches`` are ``{place, port?, token, json?}``
    objects, ``port`` for a match in a port place (§12.7), the token a full
    entry and ``json`` its JSON value where its place has one (built as plain
    dicts, since ``json`` is a name pydantic reserves)."""

    marking_stamp: int
    running: bool
    running_stamp: int
    count: int
    matches: list[dict[str, Any]]


class DistinctResult(Wire):
    marking_stamp: int
    running: bool
    running_stamp: int
    key: str
    values: list[Union[str, int, bool, float]]


class FiringEntry(Wire):
    """One firing in the answer to ``fire``, ``step`` or a ``press`` (§6.3): its id and
    transition, ``path`` and ``nested_id`` for a firing in a net inside, and, once it
    has ended as the answer is written, ``status`` with ``produced``, ``amounts`` and ``note`` as its
    ``landed`` told them, or with ``kind`` and ``error`` as its ``failed`` did; and
    ``cancel_asked``, present only as true, for one under way whose cancel was asked."""

    firing: int
    transition: str
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None
    status: Optional[Literal["landed", "failed"]] = None
    produced: Optional[list["ProducedToken"]] = None
    amounts: Optional[list[FiringAmountNow]] = None
    note: Optional[str] = None
    kind: Optional[Literal[
        "transition_function", "placement_function", "net_function", "token_copy", "parameter_copy", "result",
        "timed_out", "deadline_passed", "cancelled",
    ]] = None
    error: Optional[str] = None
    cancel_asked: Optional[bool] = None


class PressResult(Wire):
    """``press`` (§6.6): ``"pressed"`` when the control applied something, with
    ``firings`` for one that fires, launches or cancels, and ``reserved`` for a fire that
    only reserved; ``"nothing"`` with a ``reason`` when it chose not to."""

    status: Literal["pressed", "nothing"]
    reason: Optional[str] = None
    firings: Optional[list[FiringEntry]] = None
    reserved: Optional[list[FiringEntry]] = None
    marking_stamp: int
    running: bool
    running_stamp: int


class LaunchResult(Wire):
    """``fire``, ``step``, ``launch`` and ``cancel`` (§6.3): the firings launched, or
    the one cancelled, empty when nothing could be, and ``reserved``, the firings
    reserved, absent when none was; ``path`` and ``nested_id`` for a ``launch`` or a
    ``cancel`` addressed to a net inside, whose stamp ``marking_stamp`` then is
    (§12.3)."""

    firings: list[FiringEntry]
    reserved: Optional[list[FiringEntry]] = None
    marking_stamp: int
    running: bool
    running_stamp: int
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None


class LogToken(Wire):
    """A token a firing took or placed, in a ``get_log`` entry (§8): the arc, the
    place (``port`` beside it for a port, §12.7) and the token's id."""

    arc: str
    place: str
    port: Optional[str] = None
    id: str


class LogEntry(Wire):
    """One ``get_log`` entry (§8): ``outcome`` ``"landed"`` or ``"failed"``, the
    tokens the firing took (``consumed``) and placed (``produced``), and the ``note``
    of a firing that landed with one; ``amounts``, what it moved and read at quantitative places;
    ``due_at``, ``deadline_at`` and ``times`` as its
    ``reserved`` or ``launched`` told them."""

    seq: int
    firing: int
    transition: str
    started_at: str
    due_at: Optional[str] = None
    deadline_at: Optional[str] = None
    times: Optional[int] = None
    duration_ms: float
    outcome: Literal["landed", "failed"]
    consumed: list[LogToken]
    produced: list[LogToken]
    amounts: Optional[list[FiringAmount]] = None
    note: Optional[str] = None
    error: Optional[str] = None
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None


# --- notifications (§7) ---------------------------------------------------------------------


class Notification(Wire):
    """Every notification carries ``marking_stamp``, ``running`` and
    ``running_stamp``, how often ``running`` has changed (§4). ``method`` is the
    notification's name; ``moves_stamp`` says whether it is a state notification
    (§7.1), which raises ``marking_stamp`` by exactly one."""

    method: ClassVar[str]
    moves_stamp: ClassVar[bool] = False

    marking_stamp: int
    running: bool
    running_stamp: int

    def line(self) -> dict:
        return Lines.notification(self)


class PortChange(Notification):
    """A state notification that may change a port place, which is in the
    markings of two nets (§12.7). Told by the net around the port's subnet, it
    carries ``subnet_marking_stamps``, each subnet place whose ports it
    changed mapped to its subnet's new stamp; told by the subnet,
    ``outer_marking_stamp``, the new stamp of the net around it. Each is
    present only when the change touched a port it covers."""

    subnet_marking_stamps: Optional[dict[str, int]] = None
    outer_marking_stamp: Optional[int] = None


class LaunchedToken(Wire):
    """A token a firing took or read, in ``launched`` (§7.1): the arc that did it,
    the place, with ``port`` beside it for a port (§12.7), the token's id, and
    ``does``, ``"take"`` or ``"read"``."""

    arc: str
    place: str
    port: Optional[str] = None
    id: str
    does: Literal["take", "read"]


class ProducedToken(Wire):
    """A token a firing placed, in ``landed`` (§7.1): the output arc it went along,
    the place (``port`` beside it for a port), its id and label, and ``fill`` and
    ``keys`` when it has them."""

    arc: str
    place: str
    port: Optional[str] = None
    id: str
    label: str
    fill: Optional[str] = None
    keys: Optional[dict[str, Union[str, int, bool, float]]] = None


class PutBackToken(Wire):
    """A token a failed firing took and put back, in ``failed`` (§7.1): the arc
    that took it, the place (``port`` beside it for a port) and its id."""

    arc: str
    place: str
    port: Optional[str] = None
    id: str


class Reserved(PortChange):
    """A firing reserved (§7.1): its tokens taken, its transition function waiting
    for a launch. Shaped as ``launched``, ``reserved_at`` the time of its
    reservation, the one its ``reserved`` entry gives (§5.2), with its ``times``,
    ``room_reserved`` and ``left_behind`` as that entry has them, and ``amounts``, each with the
    level it leaves."""

    method: ClassVar[str] = "reserved"
    moves_stamp: ClassVar[bool] = True

    firing: int
    transition: str
    reserved_at: str
    due_at: Optional[str] = None
    tokens: list[LaunchedToken]
    room_reserved: Optional[list[RoomReserved]] = None
    left_behind: Optional[list[LeftBehind]] = None
    amounts: Optional[list[FiringAmountNow]] = None
    times: Optional[int] = None


class Launched(PortChange):
    """A firing launched (§7.1): its transition function started. ``firing`` is
    its id, a whole number counted per net from 1; ``launched_at`` the time of its
    launch, the one its ``in_flight`` entry gives (§5.2); ``tokens`` the tokens it
    took, absent for a firing that was reserved, whose ``reserved`` told them;
    ``times``, ``room_reserved`` and ``left_behind`` as its ``in_flight`` entry has
    them, and ``amounts``, each with the level it leaves, absent likewise for a firing that was reserved; and ``launch_value``, the
    value its launch handed it, present when there was one."""

    method: ClassVar[str] = "launched"
    moves_stamp: ClassVar[bool] = True

    firing: int
    transition: str
    launched_at: str
    due_at: Optional[str] = None
    deadline_at: Optional[str] = None
    tokens: Optional[list[LaunchedToken]] = None
    room_reserved: Optional[list[RoomReserved]] = None
    left_behind: Optional[list[LeftBehind]] = None
    amounts: Optional[list[FiringAmountNow]] = None
    times: Optional[int] = None
    launch_value: Optional[Union[bool, int, float, str]] = None


class Landed(PortChange):
    """A firing landed: its transition function returned and its outputs are placed.
    ``note`` is the note it handed back, absent when it set none (§7.1), and ``amounts`` what it
    moved and read, each with the level its landing leaves."""

    method: ClassVar[str] = "landed"
    moves_stamp: ClassVar[bool] = True

    firing: int
    transition: str
    produced: list[ProducedToken]
    amounts: Optional[list[FiringAmountNow]] = None
    duration_ms: float
    note: Optional[str] = None


class Failed(PortChange):
    """A firing failed: ``kind`` ``"transition_function"``, ``"placement_function"``
    or ``"net_function"`` (that function failed, §6.3), ``"token_copy"`` (a copy of
    its token failed as a later try launched), ``"parameter_copy"`` (a copy of a net
    parameter did, which a Rust net alone tells), ``"result"`` (its result could
    not be placed), ``"timed_out"`` (its real-time limit was reached),
    ``"deadline_passed"`` (past its deadline) or ``"cancelled"`` (its transition
    function was cancelled, or let go of); the tokens it took are back, in
    ``put_back``, and what it took of an amount is back too, ``amounts`` telling each with the
    level that leaves. ``abandoned``, present only as true, says its function, abandoned,
    has not returned."""

    method: ClassVar[str] = "failed"
    moves_stamp: ClassVar[bool] = True

    firing: int
    transition: str
    kind: Literal[
        "transition_function", "placement_function", "net_function", "token_copy", "parameter_copy", "result",
        "timed_out", "deadline_passed", "cancelled",
    ]
    error: str
    put_back: list[PutBackToken]
    amounts: Optional[list[FiringAmountNow]] = None
    abandoned: Optional[bool] = None


class TryFailed(Notification):
    """A try of a firing failed and another follows (§7.1): ``try_number``, the try
    that failed; ``kind``, ``"transition_function"``, ``"placement_function"`` or
    ``"timed_out"``, and ``error`` as ``failed``
    gives them; ``next_try_at``, when the next is due; ``abandoned``, present only as
    true, while its function runs on. The tokens stay with the firing."""

    method: ClassVar[str] = "try_failed"
    moves_stamp: ClassVar[bool] = True

    firing: int
    transition: str
    try_number: int
    kind: Literal["transition_function", "placement_function", "timed_out"]
    error: str
    next_try_at: str
    abandoned: Optional[bool] = None


class TryLaunched(Notification):
    """A try of a firing after its first was launched (§7.1): ``try_number``, 2 or
    more, and ``launched_at``, when this try launched."""

    method: ClassVar[str] = "try_launched"
    moves_stamp: ClassVar[bool] = True

    firing: int
    transition: str
    try_number: int
    launched_at: str


class FunctionReturned(PortChange):
    """The function of a failed firing, which the engine abandoned, returned (§7.1):
    the net launches again once every abandoned function has returned. It moves the stamp, the net's
    ``abandoned`` having changed, and that of the net across each port where the
    firing still held a token (§12.7). ``generation`` for a firing of an earlier
    generation; ``error``, worded as ``failed`` words one, where the function raised
    after it was abandoned."""

    method: ClassVar[str] = "function_returned"
    moves_stamp: ClassVar[bool] = True

    firing: int
    transition: str
    generation: Optional[int] = None
    error: Optional[str] = None


class Added(PortChange):
    """A token arrived from outside a firing (§7.1); ``firing``, in a net a token
    carries, the id of the firing of the net around whose transition function wrote
    it, which lands next."""

    method: ClassVar[str] = "added"
    moves_stamp: ClassVar[bool] = True

    place: str
    port: Optional[str] = None
    id: str
    label: str
    fill: Optional[str] = None
    keys: Optional[dict[str, Union[str, int, bool, float]]] = None
    firing: Optional[int] = None


class Removed(PortChange):
    """A token removed from outside a firing (§7.1); ``firing`` as in ``Added``."""

    method: ClassVar[str] = "removed"
    moves_stamp: ClassVar[bool] = True

    place: str
    port: Optional[str] = None
    id: str
    firing: Optional[int] = None


class AmountAdded(PortChange):
    """An amount arrived at a quantitative place from outside a firing (§7.1): the place, the
    ``amount``, and ``level``, what the place holds once the write is done. A set of the number is
    told as what was present ``amount_removed`` and the number set ``amount_added``, each with the
    level the set leaves; either amount may then be 0 or below."""

    method: ClassVar[str] = "amount_added"
    moves_stamp: ClassVar[bool] = True

    place: str
    port: Optional[str] = None
    amount: _Amount
    level: Level


class AmountRemoved(PortChange):
    """An amount was removed from a quantitative place from outside a firing (§7.1), its fields
    as in ``AmountAdded``."""

    method: ClassVar[str] = "amount_removed"
    moves_stamp: ClassVar[bool] = True

    place: str
    port: Optional[str] = None
    amount: _Amount
    level: Level


class Mutated(PortChange):
    """A token replaced in place by a caller (§7.1): a program's
    ``NestedNets.replace`` on a net this runner hosts. No firing sends it."""

    method: ClassVar[str] = "mutated"
    moves_stamp: ClassVar[bool] = True

    place: str
    port: Optional[str] = None
    id: str
    label: Optional[str] = None
    keys: Optional[dict[str, Union[str, int, bool, float]]] = None
    firing: Optional[int] = None


class Hidden(PortChange):
    """Stands in for an ``added``, ``removed`` or ``mutated`` about a token the
    connection's filter hides (§13.4): the stamp moves, the place is named,
    nothing of the token is told."""

    method: ClassVar[str] = "hidden"
    moves_stamp: ClassVar[bool] = True

    kind: Literal["added", "removed", "mutated"]
    place: str
    port: Optional[str] = None


class Switched(Notification):
    method: ClassVar[str] = "switched"
    moves_stamp: ClassVar[bool] = True

    transition: str
    switched_on: bool


class ParamChanged(Notification):
    method: ClassVar[str] = "param_changed"
    moves_stamp: ClassVar[bool] = True

    param: str


class HeldPlace(Wire):
    """A place of a held net whose ``coming`` changed with the firing that holds the
    net, in ``held`` (§7.1): its name and its ``coming`` now."""

    place: str
    coming: int


class Held(Notification):
    """Who holds a net that a token carries directly, or a subnet that an abandoned function
    keeps, told on that net's own stream
    (§7.1, §12.3): ``held_by`` as its state now gives it, ``[]`` once nothing holds
    it, and ``places``, each place whose ``coming`` changed with it, absent when
    none did."""

    method: ClassVar[str] = "held"
    moves_stamp: ClassVar[bool] = True

    held_by: list[HeldBy]
    places: Optional[list[HeldPlace]] = None


class Reloaded(Notification):
    method: ClassVar[str] = "reloaded"

    generation: int
    reason: Literal["load", "reset", "resync"]


class EnablingEntry(Wire):
    """What ``enabled`` tells of one transition (§7.2): how many more firings it
    could start now, whether it is enabled with only tokens in use to fire with,
    whether it is firable, whether it waits for a thread, what outranks it when it
    is enabled and outranked, why a place's limit holds it back when that alone keeps
    it from being enabled (``HeldBack``), the work inside a token it waits for
    (``WorkInside``), the function that failed in a net inside for which its filter refused a
    token (``FailureInside``), the token that lacks the key ``completed`` for which it did, and
    ``enabling_failed``, its guard or a filter
    raised, ``binding_failed``, its binding function failed, and ``priority_failed``,
    each present only as true; for a
    timed transition enabled, ``enabled_since`` and ``due``, and ``timing_failed``,
    present only as true (§5.2)."""

    enabling_degree: int
    waiting_for_free_token: bool
    firable: bool
    waiting_for_thread: bool
    outranked_by: Optional[OutrankedBy] = None
    held_back: Optional[HeldBack] = None
    waiting_for_work_inside: Optional[WorkInside] = None
    failure_inside: Optional[FailureInside] = None
    no_completion_criteria: Optional["WaitingToken"] = None
    enabling_failed: Optional[bool] = None
    binding_failed: Optional[bool] = None
    priority_failed: Optional[bool] = None
    enabled_since: Optional[str] = None
    due: Optional[str] = None
    timing_failed: Optional[bool] = None


class Enabled(Notification):
    """The transitions whose entry changed since the last one told, in declaration
    order, and the loaded net's ``threads`` when the threads in use, or whether the
    system refuses a thread, changed (§7.2)."""

    method: ClassVar[str] = "enabled"

    transitions: dict[str, EnablingEntry]
    threads: Optional[ThreadLimit] = None


class ClockChanged(Notification):
    """``clock`` (§7.2): the loaded net's clock after an ``advance`` or a
    ``set_clock_rate`` that was done, so that every viewer follows: its reading and
    its rate."""

    method: ClassVar[str] = "clock"

    now: str
    rate: Union[StrictInt, float]
    next_due: Optional[str] = None


class Idle(Notification):
    """``idle`` (§7.2): a ``"24/7"`` net at rest, since when, and what it waits for."""

    method: ClassVar[str] = "idle"

    idle_since: str
    next_due: Optional[str] = None
    waiting: Optional[Waiting] = None


class ExecutionStopped(Notification):
    """``execution_stopped`` (§7.2): ``waiting`` with the reason ``"waiting"``, and with
    ``"until_reached"`` where something due was left; ``data``
    with the reason ``"key_failed"``, the key, its place and the token as the error
    ``key_failed`` names them (§13.1). A run that did not fail tells why it ended (§6.3):
    ``ended_because``, the primary reason, ``reasons``, all that hold, the primary first, and
    ``waits_for``, everything it waits for, absent where that is nothing."""

    method: ClassVar[str] = "execution_stopped"

    reason: str
    error_type: Optional[str] = None
    message: Optional[str] = None
    next_due: Optional[str] = None
    waiting: Optional[Waiting] = None
    ended_because: Optional[EndReason] = None
    reasons: Optional[list[EndReason]] = None
    waits_for: Optional[list[WaitedFor]] = None
    data: Optional[dict] = None


class KeyFailed(Notification):
    """``key_failed`` (§7.2, §13.1): a key that could not be worked out again as a net
    its token carries changed, where no answer tells it, nor the stop of a running
    net: ``data`` as the error ``key_failed`` names it, ``error_type`` and ``message``
    as such a stop gives them."""

    method: ClassVar[str] = "key_failed"

    data: dict
    error_type: str
    message: str


class ThreadUnavailable(Notification):
    """``thread_unavailable`` (§6.3, §7.2): a due try of a firing that the system gave
    no thread for, the firing staying between tries, where no answer tells it, nor the
    stop of a running net: ``error_type`` and ``message`` as such a stop gives them,
    the firing and its transition, and ``path`` and ``nested_id`` of its net when that
    is not the loaded net."""

    method: ClassVar[str] = "thread_unavailable"

    error_type: str
    message: str
    firing: int
    transition: str
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None


class Longest(Wire):
    """The firing in flight launched earliest, in a ``heartbeat`` (§7.2): its id,
    transition and launch time, and ``path`` and ``nested_id`` of its net when that
    is not the loaded net, as a firing in the answer to ``fire`` names it, and
    ``cancel_asked``, present only as true, once its cancel was asked."""

    firing: int
    transition: str
    launched_at: str
    path: Optional[list[PathStep]] = None
    nested_id: Optional[str] = None
    cancel_asked: Optional[bool] = None


class Heartbeat(Notification):
    """What is in flight in the loaded net's tree (§7.2): ``reserved``, its firings
    reserved; ``in_flight``, its firings
    in flight; ``between_tries``, its firings between tries; ``abandoned``, the
    abandoned functions that make it refuse launches;
    ``longest``, the firing in flight launched earliest, absent when none flies."""

    method: ClassVar[str] = "heartbeat"

    reserved: int
    in_flight: int
    between_tries: int
    abandoned: int
    longest: Optional[Longest] = None


class LoadProgress(Notification):
    method: ClassVar[str] = "load_progress"

    step: str
    message: str


class NestedEvent(Notification):
    """An event in an inner net (§12.4): ``event`` is the line that net would
    have written on its own, ``{method, params}``, with the inner net's own
    ``marking_stamp`` inside; the wrapper carries the loaded net's, and the inner
    net's full ``path`` from the loaded net."""

    method: ClassVar[str] = "nested"

    path: list[PathStep]
    nested_id: str
    event: dict[str, Any]


# ``FiringEntry`` names ``ProducedToken``, and ``FiringToken`` ``NestedNet``, each declared after it.
FiringToken.model_rebuild()
FiringEntry.model_rebuild()
PressResult.model_rebuild()
LaunchResult.model_rebuild()
