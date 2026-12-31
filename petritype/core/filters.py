"""Filters: which tokens an input arc accepts, a query keeps and a connection is shown.

A filter is a function, and every filter is a ``Filter``, a frozen value whose
``function`` names it as the wire does (PROTOCOL.md §13.2). ``Filters`` makes them:

- The standard filters compare a key of the token, which its place declares
  (``petritype.core.keys``), with a fixed value or a net parameter named by
  ``Parameter``: ``equal``, ``not_equal``, ``less_than``, ``at_most``,
  ``greater_than`` and ``at_least``; ``one_of`` a list of fixed values; ``all_of``
  joins several filters, all of which must accept; ``absent`` and ``present`` ask
  whether the token has the key at all. One asks of no key: ``nothing_in_flight_inside``
  accepts a token none of whose nets has a firing in flight, for an arc that waits for
  the work inside to end.
- A designer's filter is a named function handed one token and nothing else,
  answering yes or no (``Filters.function``).
- A filter over all the tokens (``Filters.over_all``), allowed only on an arc
  of ``list_of="all"``, is handed every token free to the arc, oldest first, and
  returns the ones to use.

A key that may be absent (``Key.optional``) is equal to nothing and has no order
when it is missing: ``equal`` and ``one_of`` reject the token, ``not_equal``
accepts it, the four order comparisons reject it, ``absent`` accepts it and
``present`` rejects it. A value compared with one of another kind is treated the
same way, a whole number standing for a number with a fraction. Strings compare
by code point.

What a net may declare is checked when it is built (``NetCheck.filters_are_sound``);
how a filter is asked is ``petritype.core.keys.Filtering``.
"""

from __future__ import annotations

import inspect
import math
from typing import Any, Callable, Iterable, Iterator, Literal, NamedTuple, Optional, Union

from pydantic import BaseModel, ConfigDict, PrivateAttr, model_validator

from petritype.core.async_functions import AsyncFunctions
from petritype.core.characters import Characters, JsonWords


__all__ = ["ArcKey", "Filter", "FilterJson", "Filters", "Guard", "GuardJson", "Guards", "KeyValue", "Parameter"]

KeyValue = Union[str, int, bool, float]

# The standard filters that compare a key with one value, fixed or a parameter's.
COMPARISONS = frozenset({"equal", "not_equal", "less_than", "at_most", "greater_than", "at_least"})
# Those that ask for equality, refused on a key that is a number with a fraction.
EQUALITIES = frozenset({"equal", "not_equal", "one_of"})
# Those that ask for an order, refused on a key that is true or false.
ORDERS = frozenset({"less_than", "at_most", "greater_than", "at_least"})
# The one that asks of the nets a token carries, and of no key: only an arc's, at a place that holds nets.
NOTHING_IN_FLIGHT_INSIDE = "nothing_in_flight_inside"
# The keys that every place that holds nets gives its tokens, whose names the library keeps there.
QUIESCENT = "quiescent"
COMPLETED = "completed"
NET_KEYS = (QUIESCENT, COMPLETED)
# Every standard filter.
STANDARD = COMPARISONS | {"one_of", "all_of", "absent", "present", NOTHING_IN_FLIGHT_INSIDE}
# The standard guards.
GUARDS = frozenset({"same_key", "all_of"})
# The standard timings (``petritype.core.timings``).
TIMINGS = frozenset({"after", "every", "daily_at", "doubling"})
# The standard binding functions (``petritype.core.binding_functions``).
BINDING_FUNCTIONS = frozenset({"as_much_as_fits", "declaration_order", "even_shares", "cut_to_limits"})

# The members a filter may have beside its function, in the order the wire writes them.
MEMBERS = ("key", "value", "parameter", "values", "filters", "over", "call")
# What each standard filter takes beside its function. A comparison takes a key and
# exactly one of a value and a parameter.
_TAKES: dict[str, frozenset[str]] = {
    **{name: frozenset({"key"}) for name in COMPARISONS},
    "one_of": frozenset({"key", "values"}),
    "all_of": frozenset({"filters"}),
    "absent": frozenset({"key"}),
    "present": frozenset({"key"}),
    NOTHING_IN_FLIGHT_INSIDE: frozenset(),
}


class Parameter(NamedTuple):
    """A net parameter by its name, which a standard filter compares a key with in
    place of a fixed value, as the parameter stands when the filter is asked:
    ``Filters.greater_than("weight", Parameter("limit"))``. The net must have it,
    refused when the net is built otherwise."""

    name: str


def _is_value(value: Any) -> bool:
    """A value a key can have: a string, a whole number, true or false, or a
    finite number with a fraction (no subclass of those counts)."""
    return type(value) in (str, int, bool) or (type(value) is float and math.isfinite(value))


def unfit_members(function: str, given: dict[str, Any]) -> Optional[str]:
    """Why a filter of ``function`` with the members ``given`` (by name, those
    that are not ``None``) does not fit its function, or ``None`` when it does."""
    unfit = Characters.unfit_name(function, "a filter's function")
    if unfit is not None:
        return unfit
    if function not in STANDARD:
        if "call" not in given:
            return f"{function!r} is no standard filter, and a designer's filter is given its function"
        others = set(given) - {"call", "over"}
        if others:
            return f"a designer's filter {function!r} is its function alone, with no {_listed(others)}"
        return unfit_name(function, "filter")
    takes = _TAKES[function]
    extra = set(given) - takes - ({"value", "parameter"} if function in COMPARISONS else set())
    if extra:
        return f"filter {function!r} has no {_listed(extra)}"
    missing = takes - set(given)
    if missing:
        return f"filter {function!r} needs its {_listed(missing)}"
    if function in COMPARISONS and ("value" in given) == ("parameter" in given):
        return f"filter {function!r} compares its key with a value or a parameter, exactly one of them"
    for name in ("key", "parameter"):
        if name in given and (not isinstance(given[name], str) or not given[name]):
            return f"the {name} of filter {function!r} is a name, a string of one character or more"
    if "value" in given and not _is_value(given["value"]):
        return (
            f"the value of filter {function!r} is a string, a whole number, true or false, or a finite number "
            f"with a fraction, not {JsonWords.of(given['value'])}"
        )
    unfit = Characters.unfit_text(given.get("value"), f"the value of filter {function!r}")
    if unfit is not None:
        return unfit
    if "values" in given:
        values = given["values"]
        if not values:
            return "filter 'one_of' has no values, so it would accept nothing: give it one value or more"
        if not all(_is_value(value) for value in values):
            return (
                "the values of filter 'one_of' are strings, whole numbers, true or false, or finite numbers with a "
                "fraction"
            )
        for value in values:
            unfit = Characters.unfit_text(value, "a value of filter 'one_of'")
            if unfit is not None:
                return unfit
    if "filters" in given:
        filters = given["filters"]
        if not filters:
            return "filter 'all_of' joins no filters: give it one filter or more"
        if not all(isinstance(each, Filter) for each in filters):
            return "filter 'all_of' joins filters, each made by Filters"
        if any(each.over is not None for each in filters):
            return "filter 'all_of' joins filters of one token; a filter over all goes alone on its arc"
    return None


def _listed(names: Iterable[str]) -> str:
    return ", ".join(sorted(names))


class Filter(BaseModel):
    """One filter, made by ``Filters``: ``function`` names it, and the other
    members are what that function takes, each ``None`` where it takes none, as the
    wire writes it (PROTOCOL.md §13.2). ``call`` is a designer's function, which
    the wire does not carry; ``over`` is ``"all"`` for a filter over all the
    tokens. A filter that does not fit its function is refused as it is made."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, arbitrary_types_allowed=True)

    function: str
    key: Optional[str] = None
    value: Optional[KeyValue] = None
    parameter: Optional[str] = None
    values: Optional[tuple[KeyValue, ...]] = None
    filters: Optional[tuple[Filter, ...]] = None
    over: Optional[Literal["all"]] = None
    call: Optional[Callable[..., Any]] = None

    # The keys the filter's standard parts name, and those of them in ``NET_KEYS``, worked out once.
    _keys: frozenset[str] = PrivateAttr(default=frozenset())
    _net_keys: frozenset[str] = PrivateAttr(default=frozenset())
    # Whether a part asks for nothing in flight inside, and the other parts, worked out once.
    _asks_inside: bool = PrivateAttr(default=False)
    _others: tuple["Filter", ...] = PrivateAttr(default=())

    @model_validator(mode="after")
    def _fits(self) -> Filter:
        why = unfit_members(self.function, self.members())
        if why is not None:
            raise ValueError(why)
        return self

    def model_post_init(self, context: Any) -> None:
        named = {self.key} if self.key is not None else set()
        for each in self.filters or ():
            named |= each._keys
        self._keys = frozenset(named)
        self._net_keys = self._keys.intersection(NET_KEYS)
        if self.function == NOTHING_IN_FLIGHT_INSIDE:
            self._asks_inside = True
        elif any(each._asks_inside for each in self.filters or ()):
            self._asks_inside = True
            self._others = tuple(
                part for each in self.filters or () for part in (each._others if each._asks_inside else (each,))
            )

    def members(self) -> dict[str, Any]:
        """The members the filter has beside its function, by name, in the wire's order."""
        return {name: getattr(self, name) for name in MEMBERS if getattr(self, name) is not None}

    @property
    def keys_named(self) -> frozenset[str]:
        """The keys the filter's standard parts compare or ask for, ``all_of``'s
        parts included."""
        return self._keys

    @property
    def asks_inside(self) -> bool:
        """Whether the filter, or one it joins, accepts only a token none of whose nets has
        a firing in flight (``Filters.nothing_in_flight_inside``)."""
        return self._asks_inside

    @property
    def net_keys(self) -> frozenset[str]:
        """Those of the keys ``quiescent`` and ``completed`` that a standard part of the filter
        names: the library gives them at a place that holds nets, and any other place may declare
        them as its own."""
        return self._net_keys

    @property
    def is_standard(self) -> bool:
        """Whether this is a standard filter, which is data and every runner has,
        with every filter it joins standard too."""
        return self.function in STANDARD and all(each.is_standard for each in self.filters or ())

    def _compared_as(self) -> tuple:
        """What two filters are equal by: each value with its type, so that a
        filter of ``1`` is not one of ``True`` or of ``1.0``."""
        return (
            self.function, self.key, _typed(self.value), self.parameter,
            None if self.values is None else tuple(_typed(value) for value in self.values),
            self.filters, self.over, self.call,
        )

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Filter) and self._compared_as() == other._compared_as()

    def __hash__(self) -> int:
        return hash(self._compared_as())

    def __repr_args__(self):
        return [(name, value) for name, value in super().__repr_args__() if value is not None]


def _typed(value: Any) -> tuple[type, Any]:
    return type(value), value


def _made(function: str, **given: Any) -> Filter:
    """A filter of ``function`` with the members ``given``, refused with a plain
    ``ValueError`` saying why when they do not fit it."""
    given = {name: value for name, value in given.items() if value is not None}
    why = unfit_members(function, given)
    if why is not None:
        raise ValueError(why)
    return Filter(function=function, **given)


def unfit_name(function: str, what: str, timing: bool = False, binding: bool = False) -> Optional[str]:
    """Why ``function`` cannot name a designer's ``what`` (``"priority"``), or
    ``None``: one no name may be (``Characters.unfit_name``); a standard filter's or guard's, for a ``timing``, a
    standard timing's, and for a ``binding`` function, a standard binding
    function's, since the wire names a standard function by its name alone. Asked
    however the object is built; its maker asks first (``_named``)."""
    unfit = Characters.unfit_name(function, f"a {what}'s function")
    if unfit is not None:
        return unfit
    if function in STANDARD | GUARDS:
        return f"{function!r} is a standard filter's or guard's name; a designer's {what} is named otherwise"
    if timing and function in TIMINGS:
        return f"{function!r} is a standard timing's name; a designer's {what} is named otherwise"
    if binding and function in BINDING_FUNCTIONS:
        return f"{function!r} is a standard binding function's name; a designer's {what} is named otherwise"
    return None


def _named(
    call: Any, name: Optional[str], made_by: str, timing: bool = False, async_refused: bool = True,
    binding: bool = False,
) -> str:
    """The name a designer's function goes by: ``name`` when given, else its own.
    ``ValueError`` for a lambda, a partial or a callable object given without
    one, and for a standard filter's or guard's name, for a ``timing``, a
    standard timing's, and for a ``binding`` function, a standard binding
    function's. ``TypeError`` for an async function, unless not
    ``async_refused``, for a function whose transition refuses it when the net is
    built (a placement function, ``NetCheck.ensure_placement_asks_for_the_result_alone``)."""
    if not callable(call):
        raise TypeError(f"{made_by} takes a function, not {type(call).__name__}")
    if async_refused and (AsyncFunctions.is_async(call) or AsyncFunctions.is_async_generator(call)):
        raise TypeError(f"{made_by} takes a function that answers at once; an async function cannot answer it")
    if name is None:
        own = getattr(call, "__name__", None)
        if not isinstance(own, str) or own == "<lambda>":
            raise ValueError(
                f"{made_by} needs a name for a function without one of its own, a lambda, a partial or a callable "
                f"object: give it name=\"...\", or define the function with def"
            )
        name = own
    if not isinstance(name, str) or not name:
        raise ValueError(f"{made_by} is given a name of one character or more")
    if name in STANDARD | GUARDS:
        raise ValueError(f"{name!r} is a standard filter's or guard's name; a designer's function is named otherwise")
    if timing and name in TIMINGS:
        raise ValueError(f"{name!r} is a standard timing's name; a designer's timing is named otherwise")
    if binding and name in BINDING_FUNCTIONS:
        raise ValueError(
            f"{name!r} is a standard binding function's name; a designer's binding function is named otherwise"
        )
    return name


def _compared(function: str, key: str, against: Union[KeyValue, Parameter]) -> Filter:
    if isinstance(against, Parameter):
        return _made(function, key=key, parameter=against.name)
    return _made(function, key=key, value=against)


class Filters:
    """The constructors of a filter (``Filter``), each made where the arc, the
    query or the view that uses it is written::

        Arcs.take("order", "Orders", filter=Filters.equal("table", 3))
        Arcs.take("parcel", "Dock", filter=Filters.greater_than("weight", Parameter("limit")))
        Arcs.inhibit("rush", "Dock", filter=Filters.one_of("zone", [7, 9]))
        Arcs.take("parcel", "Held", filter=Filters.function(even_zone))
        Arcs.take("parcels", "Heavy", list_of="all", at_least=1, filter=Filters.over_all(two_heaviest))

    A standard filter names a key its arc's place declares, compares it with a
    value of the key's kind (a whole number may stand for a number with a
    fraction; true and false are never numbers), and asks for equality only of a
    key without a fraction and for an order only of a key that is not true or
    false: checked when the net is built."""

    @staticmethod
    def equal(key: str, value: Union[KeyValue, Parameter]) -> Filter:
        """The token's ``key`` equals ``value``, or the parameter it names."""
        return _compared("equal", key, value)

    @staticmethod
    def not_equal(key: str, value: Union[KeyValue, Parameter]) -> Filter:
        """The token's ``key`` does not equal ``value``: a token without the key
        is accepted."""
        return _compared("not_equal", key, value)

    @staticmethod
    def less_than(key: str, value: Union[KeyValue, Parameter]) -> Filter:
        return _compared("less_than", key, value)

    @staticmethod
    def at_most(key: str, value: Union[KeyValue, Parameter]) -> Filter:
        return _compared("at_most", key, value)

    @staticmethod
    def greater_than(key: str, value: Union[KeyValue, Parameter]) -> Filter:
        return _compared("greater_than", key, value)

    @staticmethod
    def at_least(key: str, value: Union[KeyValue, Parameter]) -> Filter:
        return _compared("at_least", key, value)

    @staticmethod
    def one_of(key: str, values: Iterable[KeyValue]) -> Filter:
        """The token's ``key`` equals one of ``values``, a list of one value or
        more, in the order the wire and the drawing show them."""
        if isinstance(values, (str, bytes, set, frozenset, dict)) or not isinstance(values, Iterable):
            raise TypeError(
                f"Filters.one_of takes a list of values, in the order to show them, not {type(values).__name__}"
            )
        return _made("one_of", key=key, values=tuple(values))

    @staticmethod
    def all_of(*filters: Filter) -> Filter:
        """Every one of ``filters`` accepts the token: one filter or more, each of
        one token."""
        return _made("all_of", filters=tuple(filters))

    @staticmethod
    def absent(key: str) -> Filter:
        """The token has no value for ``key``, which only a key that may be absent
        lacks (``Key.optional``)."""
        return _made("absent", key=key)

    @staticmethod
    def present(key: str) -> Filter:
        """The token has a value for ``key``."""
        return _made("present", key=key)

    @staticmethod
    def nothing_in_flight_inside() -> Filter:
        """No net the token carries has a firing in flight, at any depth: for an arc whose
        transition waits for the work inside to end, as one that only passes its tokens on
        otherwise does not (``rules/enabling.md`` 8). A firing reserved or between tries is
        not counted. A token refused is passed over, and one accepted behind it is taken.
        While it has accepted none and its transition has no binding,
        ``TransitionStatus.waiting_for_work_inside`` names the firing in flight in the first
        token refused. It holds no net still, so a net in which a function always runs can
        keep the transition waiting. On an arc at a place that holds nets alone: refused
        when the net is built at any other, and in a query."""
        return _made(NOTHING_IN_FLIGHT_INSIDE)

    @staticmethod
    def function(call: Callable[[Any], bool], *, name: Optional[str] = None) -> Filter:
        """A designer's filter: ``call`` is handed one token and nothing else and
        answers yes or no. It goes by its own name, or by ``name`` for a lambda,
        a partial or a callable object, which have none: the wire and the drawing
        show it by name. It is asked as a question, which changes no net
        (``Questions``), and should give the same answer for the same token. It is
        handed the token itself, never a copy: changing it there is bad practice and
        at the designer's own risk, which a frozen token type rules out."""
        return _made(_named(call, name, "Filters.function"), call=call)

    @staticmethod
    def over_all(call: Callable[[list[Any]], Iterable[Any]], *, name: Optional[str] = None) -> Filter:
        """A filter over all the tokens, for an arc of ``list_of="all"`` and on no
        other: ``call`` is handed, as a list, every token of the place free to the
        arc, oldest first, and returns the ones to use, each once. The arc's least
        counts what it returns, and the transition function is handed them oldest
        first, in whatever order they were returned. A return that holds a token it
        was not handed, or one token twice, fails whatever asked, as a guard that
        raises does. Named as ``function`` is, and handed the tokens themselves as it
        is."""
        return _made(_named(call, name, "Filters.over_all"), call=call, over="all")


def _not_here(*arguments: Any, **keywords: Any) -> bool:
    """A designer's filter or guard that a reader of a definition or a topology
    knows by name alone: asking it is an error."""
    raise LookupError("this function is known by its name alone; the function it names is not here")


class FilterJson:
    """Functions that read a filter from its JSON form and write it there, the
    form a definition and the wire share: ``{"function", ...}`` with the members
    its function takes (PROTOCOL.md §13.2)."""

    @staticmethod
    def read(raw: Any, *, by_name: bool) -> Filter:
        """A filter from ``raw``, ``all_of``'s filters read the same way; a member
        given as ``null`` is absent. ``ValueError`` saying why for a filter with no
        ``function`` and for members that do not fit their function. With
        ``by_name`` a function that is no standard filter's is a designer's,
        known by its name alone, which a reader keeps; without, it is refused
        with ``LookupError``."""
        if not isinstance(raw, dict):
            raise ValueError('a filter is an object, {"function", ...}')
        function = raw.get("function")
        if function is None:
            raise ValueError('a filter has no "function"')
        if not isinstance(function, str):
            raise ValueError('a filter\'s "function" is its name, a string')
        members = {name: value for name, value in raw.items() if name != "function" and value is not None}
        if function not in STANDARD:
            if not by_name:
                raise LookupError(f"no standard filter is named {function!r}")
            if "call" in members:
                raise ValueError(f"filter {function!r} has no call")
            members["call"] = _not_here
        if "values" in members:
            if not isinstance(members["values"], list):
                raise ValueError("the values of filter 'one_of' are a list")
            members["values"] = tuple(members["values"])
        if "filters" in members:
            if not isinstance(members["filters"], list):
                raise ValueError("the filters of filter 'all_of' are a list")
            members["filters"] = tuple(FilterJson.read(each, by_name=by_name) for each in members["filters"])
        if "over" in members and members["over"] != "all":
            raise ValueError(f"filter {function!r} has \"over\" {members['over']!r}; a filter over all says \"all\"")
        why = unfit_members(function, members)
        if why is not None:
            raise ValueError(why)
        return Filter(function=function, **members)

    @staticmethod
    def write(filter: Filter) -> dict:
        """``filter`` as JSON: ``{"function", ...}`` with its members in the
        wire's order, a parameter named and not evaluated, and a designer's filter
        by its name alone, with
        ``"over": "all"`` for one over all."""
        out: dict = {"function": filter.function}
        for name, value in filter.members().items():
            if name == "call":
                continue
            if name == "values":
                value = list(value)
            elif name == "filters":
                value = [FilterJson.write(each) for each in value]
            out[name] = value
        return out


# --- guards ----------------------------------------------------------------------------------


class ArcKey(NamedTuple):
    """An input arc of a transition by its name, and a key its place declares:
    one side of ``Guards.same_key``."""

    arc: str
    key: str


def _asked(call: Callable[..., Any], function: str, what: str = "guard") -> tuple[str, ...]:
    """The arguments a designer's guard, or ``what`` asks as a guard does (a
    priority), asks for, by name: each an input arc of its transition or a parameter
    of the net, handed to it by keyword. ``TypeError`` for one whose arguments cannot
    be read, one that asks for nothing, and one with an argument that cannot be given
    by name (``*args``, ``**kwargs``, or one before ``/``)."""
    try:
        parameters = inspect.signature(call).parameters
    except (TypeError, ValueError):
        raise TypeError(f"the {what} {function!r} has arguments that cannot be read") from None
    names = []
    for name, parameter in parameters.items():
        if parameter.kind not in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY):
            raise TypeError(
                f"the {what} {function!r} has the argument {name!r}, which cannot be given by name; a {what} names "
                f"each input arc and parameter it asks for as an argument of its own"
            )
        names.append(name)
    if not names:
        instead = {
            "guard": "To hold a transition back, switch it off",
            "binding function": "It names each arc of all it decides, and what it reads",
        }.get(what, "Declare the number instead")
        raise TypeError(
            f"the {what} {function!r} asks for nothing, so it gives one answer always; it names the input arcs and "
            f"parameters it asks for as its arguments. {instead}"
        )
    return tuple(names)


def unfit_guard(function: str, given: dict[str, Any]) -> Optional[str]:
    """Why a guard of ``function`` with the members ``given`` (by name, those that
    are not ``None``) does not fit its function, or ``None`` when it does."""
    unfit = Characters.unfit_name(function, "a guard's function")
    if unfit is not None:
        return unfit
    if function == "same_key":
        if set(given) != {"arcs"}:
            return "guard 'same_key' is its two arcs, each an arc's name and a key's, and nothing else"
        arcs = given["arcs"]
        if len(arcs) != 2 or not all(isinstance(each, ArcKey) for each in arcs):
            return "guard 'same_key' pairs two arcs, each given as an arc's name and a key's"
        for each in arcs:
            if not (isinstance(each.arc, str) and each.arc and isinstance(each.key, str) and each.key):
                return "guard 'same_key' names each arc and each key by a string of one character or more"
        if arcs[0].arc == arcs[1].arc:
            return (
                f"guard 'same_key' pairs arc {arcs[0].arc!r} with itself; it pairs the tokens of two arcs: name "
                f"another arc, or compare the token's keys in a filter"
            )
        return None
    if function == "all_of":
        if set(given) != {"guards"}:
            return "guard 'all_of' is the guards it joins, and nothing else"
        if not given["guards"]:
            return "guard 'all_of' joins no guards: give it one guard or more"
        if not all(isinstance(each, Guard) for each in given["guards"]):
            return "guard 'all_of' joins guards, each made by Guards"
        return None
    if set(given) != {"call"}:
        return f"a designer's guard {function!r} is its function alone"
    return unfit_name(function, "guard")


class Guard(BaseModel):
    """A transition's guard, made by ``Guards``: ``function`` names it, as the wire
    does. ``arcs`` are the two sides of ``same_key``, ``guards`` what ``all_of``
    joins, and ``call`` a designer's function, which the wire does not carry; each
    ``None`` where the function takes none. A guard that does not fit its function
    is refused as it is made."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, arbitrary_types_allowed=True)

    function: str
    arcs: Optional[tuple[ArcKey, ...]] = None
    guards: Optional[tuple[Guard, ...]] = None
    call: Optional[Callable[..., Any]] = None

    # The arguments a designer's guard asks for, read once.
    _asks: tuple[str, ...] = PrivateAttr(default=())

    @model_validator(mode="after")
    def _fits(self) -> Guard:
        why = unfit_guard(self.function, self.members())
        if why is not None:
            raise ValueError(why)
        return self

    def model_post_init(self, context: Any) -> None:
        if self.call is not None and self.call is not _not_here:
            self._asks = _asked(self.call, self.function)

    def members(self) -> dict[str, Any]:
        """The members the guard has beside its function, by name."""
        return {name: getattr(self, name) for name in ("arcs", "guards", "call") if getattr(self, name) is not None}

    @property
    def asks(self) -> tuple[str, ...]:
        """The input arcs and parameters a designer's guard asks for, by name, in
        the order of its arguments; empty for a standard guard."""
        return self._asks

    def _compared_as(self) -> tuple:
        return self.function, self.arcs, self.guards, self.call

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Guard) and self._compared_as() == other._compared_as()

    def __hash__(self) -> int:
        return hash(self._compared_as())

    def __repr_args__(self):
        return [(name, value) for name, value in super().__repr_args__() if value is not None]


def _guard_made(function: str, **given: Any) -> Guard:
    given = {name: value for name, value in given.items() if value is not None}
    why = unfit_guard(function, given)
    if why is not None:
        raise ValueError(why)
    return Guard(function=function, **given)


class Guards:
    """The constructors of a transition's guard (``Guard``), which says whether a
    choice of tokens for its input arcs may fire it::

        Transition("Load", load, guard=Guards.function(fits), inputs=[...])
        Transition("Load", load, guard=Guards.same_key(("parcel", "zone"), ("van", "zone")), inputs=[...])
        Transition("Load", load, guard=Guards.all_of(Guards.same_key(...), Guards.function(fits)), inputs=[...])

    A guard is asked of each candidate binding (``Bindings``), and its transition
    is enabled when one passes. It is handed the tokens of the input arcs it
    names, never the net, so a condition on one arc's tokens belongs in that arc's
    filter, and a count of a place's tokens in an arc: an inhibitor arc, a weight
    or a least. It gives the same answer for the same inputs: no clock, no state
    of its own or outside the net. How often it is asked is not promised."""

    @staticmethod
    def function(call: Callable[..., Any], *, name: Optional[str] = None) -> Guard:
        """A designer's guard: ``call`` names, as its arguments, the input arcs of
        its transition and the parameters of the net it asks for, some or all, and
        answers yes or no. An arc hands the guard what it hands the transition function: one
        token, or, where it declares ``list_of``, a 1 included, a list, oldest
        first; a parameter its value as it stands. Every argument names an input
        arc that is no inhibitor arc, or a parameter, checked when the net is built.
        It goes by its own name, or by ``name`` for a lambda, a partial or a
        callable object, which have none: the wire and the drawing show it by name. It is asked as a
        question, which changes no net (``Questions``). It is handed the tokens
        themselves, never copies: changing one there is bad practice and at the
        designer's own risk, which a frozen token type rules out."""
        return _guard_made(_named(call, name, "Guards.function"), call=call)

    @staticmethod
    def same_key(first: tuple[str, str], second: tuple[str, str]) -> Guard:
        """The token of one input arc and the token of another have equal keys:
        each side is an arc's name and a key its place declares,
        ``Guards.same_key(("parcel", "zone"), ("van", "zone"))``. The arc declared
        later is looked up by the key of the earlier arc's token, so pairing costs
        no search. Both arcs give one token, declaring no ``list_of``; a missing
        key never pairs."""
        sides = []
        for side in (first, second):
            if isinstance(side, (str, bytes)) or not isinstance(side, tuple) or len(side) != 2:
                raise TypeError(
                    f"Guards.same_key takes two pairs, each an input arc's name and a key's, such as "
                    f"(\"parcel\", \"zone\"), not {side!r}"
                )
            sides.append(ArcKey(*side))
        return _guard_made("same_key", arcs=tuple(sides))

    @staticmethod
    def all_of(*guards: Guard) -> Guard:
        """Every one of ``guards`` passes: one guard or more. A ``same_key`` among
        them still pairs by looking up, and a designer's guard is then asked only
        of the pairs it gives."""
        return _guard_made("all_of", guards=tuple(guards))


class GuardJson:
    """Functions that read a guard from its JSON form and write it there, as a
    topology's transition carries it: ``{"function": "same_key", "arcs": [{"arc",
    "key"}, {"arc", "key"}]}``, ``{"function": "all_of", "guards": [...]}``, and a
    designer's by its name alone, ``{"function": "fits"}`` (PROTOCOL.md §13.2)."""

    @staticmethod
    def read(raw: Any, *, by_name: bool) -> Guard:
        """A guard from ``raw``, ``all_of``'s guards read the same way. ``ValueError``
        saying why for a guard with no ``function`` and for members that do not fit
        it. With ``by_name`` a function that is no standard guard's is a designer's,
        known by its name alone, which a reader keeps; without, it is refused with
        ``LookupError``."""
        if not isinstance(raw, dict):
            raise ValueError('a guard is an object, {"function", ...}')
        function = raw.get("function")
        if function is None:
            raise ValueError('a guard has no "function"')
        if not isinstance(function, str):
            raise ValueError('a guard\'s "function" is its name, a string')
        members = {name: value for name, value in raw.items() if name != "function" and value is not None}
        if function not in GUARDS:
            if not by_name:
                raise LookupError(f"no standard guard is named {function!r}")
            if members:
                raise ValueError(f"a designer's guard {function!r} is its name alone, with no {_listed(members)}")
            return Guard(function=function, call=_not_here)
        if "arcs" in members:
            sides = members["arcs"]
            if not isinstance(sides, list) or not all(
                isinstance(side, dict) and set(side) == {"arc", "key"} for side in sides
            ):
                raise ValueError('the arcs of guard \'same_key\' are a list of two {"arc", "key"} objects')
            members["arcs"] = tuple(ArcKey(side["arc"], side["key"]) for side in sides)
        if "guards" in members:
            if not isinstance(members["guards"], list):
                raise ValueError("the guards of guard 'all_of' are a list")
            members["guards"] = tuple(GuardJson.read(each, by_name=by_name) for each in members["guards"])
        why = unfit_guard(function, members)
        if why is not None:
            raise ValueError(why)
        return Guard(function=function, **members)

    @staticmethod
    def write(guard: Guard) -> dict:
        """``guard`` as JSON, a designer's by its name alone."""
        if guard.function == "same_key":
            return {"function": "same_key", "arcs": [{"arc": side.arc, "key": side.key} for side in guard.arcs or ()]}
        if guard.function == "all_of":
            return {"function": "all_of", "guards": [GuardJson.write(each) for each in guard.guards or ()]}
        return {"function": guard.function}


class GuardParts:
    """Functions over the parts of a guard."""

    @staticmethod
    def of(guard: Guard) -> Iterator[Guard]:
        """The guards ``guard`` is made of, ``all_of`` taken apart at any depth: its
        designer's guards and its ``same_key`` guards, in the order written."""
        if guard.function == "all_of":
            for each in guard.guards or ():
                yield from GuardParts.of(each)
        else:
            yield guard
