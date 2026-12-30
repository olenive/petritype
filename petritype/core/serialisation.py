"""The JSON form of tokens and nets: saving and loading markings, templates, and
the saved form of a net that a nested token carries (nets as tokens, R5).

- ``JsonForm``: which place types have a JSON form (a pydantic model, a JSON
  scalar or a subclass of one, ``Net`` itself, or a list or a union of these), how a token is
  encoded and how one is decoded back, strictly, from the JSON it arrived as.
  The protocol runner's ``inject`` and ``get_token`` use these rules
  (``petritype.runner.translate`` re-exports them), so a token saved here is a
  token the runner can inject.
- ``Templates``: a process-wide registry of named factories that build nets,
  ``Templates.register("Cabin", build_cabin)`` or ``@Templates.template("Cabin")``.
  A net records the template that built it (``Net.template``), which
  is what its saved form names so the net can be rebuilt.
- ``NetJson``: the saved form of a net, PROTOCOL.md §12.5::

      {"template": "Cabin",
       "marking": {"Door": [], "Seats": ["Ada", "Bram"], "Standing": ["Cato"], "Announcements": []},
       "params": {"seats": 2, "capacity": 6},
       "switched_on": {"Sit": true, "Stand": true, ...},
       "autonomous": {},
       "counts": {"Sit": {"landed": 2, "failed": 0}, "Stand": {"landed": 1, "failed": 1}, ...},
       "highest_firing": 5}

  Where a parameter has been set since the net was built, ``built_with`` follows ``params``:
  every parameter with the value the net was built with (``Net.built_with``), which its
  template is handed to build it again, with the shape it had, before ``params`` are set.
  Left out, the net was built with its ``params``. The net a form ends in, built for it or
  one that lives, must have been built with exactly what the form says.
  A saved form never takes a value from the template, which may have changed since: it
  gives its marking, every parameter, every switch, whether each place's nets are autonomous and an entry for every
  subnet place and every quantitative place, or is refused (``IncompleteSaveError``).
  ``autonomous`` says of each place that holds nets and each subnet place, in the order
  declared, whether its nets are autonomous, ``{}`` where there is none.
  ``counts`` holds the landed and failed firings of each
  transition that has any (``FiringCounts``), a transition left out having none; a
  net loaded from it has launched as their sum, since a save holds no firing in
  flight, and a form without it loads with every count zero.
  ``highest_firing`` is the highest number the net has given a firing, whatever became of that
  firing: a net goes on from there, so that no number names two firings (``FiringIds``). A form
  without it, from an older version or written by hand, goes on from the sum of its counts.

  ``export_marking`` and ``import_marking`` are the marking part on their own,
  for any net whose places all have a JSON form: by place name, oldest token
  first; a place missing from the JSON loads empty; an unknown place is an
  error. Token ids are not preserved: a loaded marking numbers its tokens afresh
  (an id-preserving variant can follow). ``save`` and ``restore`` are the whole
  form; ``Net`` dumps and validates as it (a ``Vehicle`` model with a
  ``cabin: Net`` field therefore has the JSON form of §12.5 without
  further work), and restoring needs the template registered.

  A quantitative place's entry in a marking is its number, ``"Water": 1.5``, a whole number
  or a real as its place's kind is, and a marking given alone gives it too, since a number
  has no empty.

  A subnet place's entry in a marking is a list of one: its subnet in this same
  saved form, ``"Level 1": [{"template": "Level", "marking": {...}, "params":
  {...}, "switched_on": {...}, "autonomous": {...}}]``, at any depth. A port's tokens are written once,
  in its subnet's marking. A subnet built without a template has no saved form,
  so a net that holds one cannot be saved, and the error names the subnet place; nor
  can a net one of whose tokens carries such a net, and the error names the token.
  Loading fills the subnet the outer net already holds, which its own template
  built; a subnet place missing from a marking given alone (``import_marking``)
  loads its subnet's marking empty and leaves its parameters, switches and
  autonomous places as they are.
"""

from __future__ import annotations

import bisect
import collections
import copy
import dataclasses
import datetime
import enum
import functools
import inspect
import itertools
import json
import math
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType, UnionType
from typing import Any, Callable, ClassVar, Literal, Optional, TypeAliasType, Union, get_args, get_origin

from pydantic import BaseModel, PydanticUserError, RootModel, TypeAdapter, ValidationError

from petritype.core.characters import Characters, HalfCharacterError, JsonWords
from petritype.core.clock import EPOCH
from petritype.core.finite_numbers import FiniteNumbers
from petritype.core.net_components import (
    BuiltOtherwiseError,
    Containment,
    EncapsulatedNets,
    FiringCounts,
    FiringIds,
    IncompleteSaveError,
    MalformedSaveError,
    NoTemplateNamedError,
    NotSerializableError,
    Net,
    NestedNets,
    NetCheck,
    NetEvents,
    NetOperations,
    NetParams,
    ParamTypeMismatchError,
    Place,
    PetritypeError,
    PlaceLimits,
    QuantitativePlace,
    SubnetNotSavedError,
    SubnetPlace,
    TimedTransitions,
    TokenIds,
    TypeMismatchError,
    KeptAnswers,
    _KeptKeys,
    _Refusals,
    _Writers,
    _declared_kind,
    _of_param_kind,
    _AmountRefusals,
    _QuantitativePlaces,
)
from petritype.core.outside_writes import OutsideWrites
from petritype.core.quantities import QuantityKinds, WrittenAmounts
from petritype.core.read_back import NotKept, ReadBack
from petritype.core.type_comparisons import CompareTypes
from petritype.core.type_names import TypeNames
from petritype.core.union_schemas import ClassNames, UnionSchemas

JSON_SCALARS = (bool, int, float, str)
# What pydantic writes in place of half a character in the key of a dict.
REPLACED = "\ufffd"

# What ``Net`` reads, as it is written within a token, as pydantic's context: the token is saved, so
# the net must be one a restore can build.
IN_A_SAVE = {"petritype_save": True}
# The same as a token is read back only to ask what became of it: a net is then an empty one, and written as none.
READ_BACK = {"petritype_read_back": True}

SAVED_KEYS = ("template", "marking", "params", "built_with", "switched_on", "autonomous", "counts", "highest_firing")
# The keys a form must give: a saved one, and one in a subnet place's entry. A marking alone is neither.
NEEDED_KEYS = ("marking", "params", "switched_on", "autonomous")
ENTRY_KEYS = ("template", *NEEDED_KEYS)
# What begins a refusal of a part of ``built_with``, which is worded as of the same in ``params``.
_IN_BUILT_WITH = "in 'built_with': "


@functools.lru_cache(maxsize=None)
def _model_has_json_schema(cls: type[BaseModel]) -> bool:
    try:
        cls.model_json_schema()
    except Exception:
        return False
    return True


class RealTexts:
    """The texts by which JSON holds a real of a token that is no number: JSON has no number for a
    NaN or an infinity."""

    NUMBERS: ClassVar[Mapping[str, float]] = MappingProxyType({"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf})

    @staticmethod
    def of(number: float) -> str:
        """The text of ``number``, a NaN or an infinity."""
        return "NaN" if math.isnan(number) else "Infinity" if number > 0 else "-Infinity"

    @staticmethod
    def needed(dumped: Any) -> bool:
        """Whether ``dumped`` holds a real that is no number (``among``)."""
        if isinstance(dumped, float):
            return not math.isfinite(dumped)
        if isinstance(dumped, dict):
            return any([RealTexts.needed(item) for item in dumped.values()])
        return isinstance(dumped, list) and any([RealTexts.needed(item) for item in dumped])

    @staticmethod
    def among(dumped: Any, path: tuple = ()) -> Iterator[tuple[tuple, float]]:
        """Where ``dumped``, dicts and lists as a model is dumped, holds a real that is no number,
        each path by key and by position, and that number."""
        if isinstance(dumped, float):
            if not math.isfinite(dumped):
                yield path, dumped
        elif isinstance(dumped, dict):
            for key, item in dumped.items():
                yield from RealTexts.among(item, (*path, key))
        elif isinstance(dumped, list):
            for index, item in enumerate(dumped):
                yield from RealTexts.among(item, (*path, index))

    @staticmethod
    def at(held: Any, path: Sequence[Any]) -> Any:
        """What ``held``, dicts and lists, has at ``path``, ``None`` where it has nothing there."""
        for step in path:
            try:
                held = held[step]
            except (KeyError, IndexError, TypeError):
                return None
        return held

    @staticmethod
    def put(held: Any, path: Sequence[Any], value: Any) -> Any:
        """``held``, dicts and lists, with ``value`` at ``path``, all else as it is: a copy where
        it changes."""
        if not path:
            return value
        first, *rest = path
        changed = dict(held) if isinstance(held, dict) else list(held)
        changed[first] = RealTexts.put(held[first], rest, value)
        return changed

    @staticmethod
    def given(dumped: Any) -> Any:
        """``dumped`` with the text of each real in it that is no number."""
        if RealTexts.needed(dumped):
            for path, number in list(RealTexts.among(dumped)):
                dumped = RealTexts.put(dumped, path, RealTexts.of(number))
        return dumped

    @staticmethod
    def words(path: Sequence[Any]) -> str:
        """``path`` spelt by key and by position: ``probes[0].reading``."""
        said = "".join(f"[{step}]" if isinstance(step, int) else f".{step}" for step in path)
        return said.removeprefix(".")


# A whole number that may be past the largest a ``float`` holds, which has 309 digits: ``json`` writes no
# number with a fraction so long.
_TOO_LONG_FOR_A_FLOAT = re.compile(r"[0-9]{309,}")

# An instant as it is written (PROTOCOL.md §2): in UTC, with or without three digits of milliseconds.
_INSTANT = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{3}))?Z")


class WrittenTimes:
    """Instants and lengths as JSON holds them, in a save and on the wire alike
    (PROTOCOL.md §2): an instant is ISO 8601 in UTC with three digits of milliseconds and
    ``Z``; a length is a number of seconds, 0 or more. What is read is refused with a
    ``ValueError`` whose words follow the name of what was given."""

    @staticmethod
    def iso(moment: datetime.datetime) -> str:
        """ISO 8601 in UTC with milliseconds and ``Z``; a naive time is taken as UTC."""
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=datetime.timezone.utc)
        return moment.astimezone(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    @staticmethod
    def written(value: Any) -> Any:
        """``value`` as JSON holds it: a length as its seconds, an instant as its text,
        anything else as it is."""
        if isinstance(value, datetime.timedelta):
            return value.total_seconds()
        if isinstance(value, datetime.datetime):
            return WrittenTimes.iso(value)
        return value

    @staticmethod
    def instant(value: Any) -> datetime.datetime:
        """An instant from its text, with or without three digits of milliseconds, no
        earlier than 1970-01-01T00:00:00Z."""
        found = _INSTANT.fullmatch(value) if isinstance(value, str) else None
        if found is None:
            raise ValueError(
                f"must be an instant, ISO 8601 in UTC such as \"2026-12-12T09:00:00.000Z\", not {JsonWords.of(value)}"
            )
        year, month, day, hour, minute, second, millisecond = found.groups()
        try:
            instant = datetime.datetime(
                int(year), int(month), int(day), int(hour), int(minute), int(second),
                int(millisecond or 0) * 1000, tzinfo=datetime.timezone.utc,
            )
        except ValueError as error:
            raise ValueError(f"is no instant: {error}") from error
        if instant < EPOCH:
            raise ValueError(f"is no earlier than 1970-01-01T00:00:00Z, not {JsonWords.of(value)}")
        return instant

    @staticmethod
    def length(value: Any, *, negative: bool = False) -> datetime.timedelta:
        """A length from its seconds: a number, finite, 0 or more, never a boolean.
        ``negative``: one below 0 is read too, as a save may hold it, which only what uses
        the parameter judges."""
        fits = isinstance(value, (int, float)) and not isinstance(value, bool) and FiniteNumbers.fits(value)
        if not fits or (value < 0 and not negative):
            raise ValueError(f"is a length, a number of seconds, 0 or more, not {JsonWords.of(value)}")
        try:
            return datetime.timedelta(seconds=value)
        except OverflowError as error:
            raise ValueError(f"is too long: {value!r} seconds") from error


# What a JSON value may be.
_JSON_KINDS = frozenset(("null", "boolean", "number", "text", "array", "object"))


class JsonTypes:
    """Functions of the types whose tokens have a JSON form: a JSON scalar or a subclass of one, a
    pydantic model, a literal of texts, a list of such a type, a dict of such a type by text, and a
    union of such types, ``None`` among them, that JSON tells apart, so that a token is read back as
    the type it was. Where two or more models are among the types of a union, JSON tells them apart by
    name: a token that is one of them is written under its class's name, ``{"Refund": {"amount": 5}}``,
    whatever their fields. A named alias, ``type Count = int``, is the type it names."""

    @staticmethod
    def named(kind: Any) -> Any:
        """The type that ``kind``, an alias, names, or ``kind`` itself where it is none, or an alias
        of itself."""
        seen: list[Any] = []
        while isinstance(kind, TypeAliasType) and kind not in seen:
            seen.append(kind)
            kind = kind.__value__
        return kind

    @staticmethod
    def members(kind: Any) -> Optional[tuple[Any, ...]]:
        """The types ``kind`` joins, a union or an optional, each alias as the type it names, or ``None``
        for any other type."""
        if get_origin(kind) not in (Union, UnionType):
            return None
        joined = Union[tuple(map(JsonTypes.named, get_args(kind)))]
        return get_args(joined) or (joined,)

    @staticmethod
    def told_by_name(members: Sequence[Any]) -> tuple[type[BaseModel], ...]:
        """The models among ``members``, the types of a union, where there are two or more: a token that
        is one of them is written under its class's name. None where there is one, or none. ``Net``,
        whose saved form names what built it, is not one."""
        models = tuple(
            member for member in members
            if isinstance(member, type) and issubclass(member, BaseModel) and not issubclass(member, Net)
        )
        return models if len(models) > 1 else ()

    @staticmethod
    def joins_models(kind: Any) -> bool:
        """Whether ``kind`` is a union of two or more models, or an alias of one (``told_by_name``)."""
        return bool(JsonTypes.told_by_name(JsonTypes.members(JsonTypes.named(kind)) or ()))

    @staticmethod
    def two_of_one_name(kind: Any) -> Optional[str]:
        """The name that two models of ``kind``, a union, have, if two have one."""
        names = [model.__name__ for model in JsonTypes.told_by_name(JsonTypes.members(JsonTypes.named(kind)) or ())]
        return next((name for at, name in enumerate(names) if name in names[:at]), None)

    @staticmethod
    def member_of(kind: Any, token: Any) -> tuple[Any, Optional[str]]:
        """The type that ``token``, of the type ``kind``, is written as, and the name it is written
        under, ``None`` for none: of a union the member it is, of a class and its own subclass the nearer,
        and ``kind`` itself where it is no union."""
        kind = JsonTypes.named(kind)
        members = JsonTypes.members(kind)
        if members is None:
            return kind, None
        by_name = JsonTypes.told_by_name(members)
        for model in type(token).__mro__:
            if model in by_name:
                return model, model.__name__
        # JSON tells a list and a dict from everything else, and two lists by their elements.
        fits = [
            member for member in members
            if (isinstance(token, list) and JsonTypes.element(member) is not None)
            or (isinstance(token, dict) and JsonTypes.by_text(member) is not None)
        ]
        if len(fits) > 1:
            fits = [member for member in fits if CompareTypes.between_value_and_type(token, member)]
        return (fits[0] if fits else type(token)), None

    @staticmethod
    def element(kind: Any) -> Any:
        """The type of the elements of ``kind``, a list that says it, or ``None`` for any other type."""
        arguments = get_args(kind)
        return arguments[0] if get_origin(kind) is list and len(arguments) == 1 else None

    @staticmethod
    def by_text(kind: Any) -> Any:
        """The type of the values of ``kind``, a dict by text, ``dict[str, T]``, or ``None`` for any
        other type."""
        arguments = get_args(kind)
        return arguments[1] if get_origin(kind) is dict and arguments[0] is str else None

    @staticmethod
    def texts(kind: Any) -> Optional[tuple[str, ...]]:
        """The values of ``kind``, a literal of texts alone, or ``None`` for any other type."""
        values = get_args(kind) if get_origin(kind) is Literal else ()
        return values if values and all(type(value) is str for value in values) else None

    @staticmethod
    def lacking(kind: Any, within: tuple[Any, ...] = ()) -> Optional[str]:
        """Why no token of the type ``kind`` has a JSON form, in words that follow ``has no JSON
        form``, none where one of its types alone has none; ``None`` where it has one. ``within`` are
        the aliases it is met in: one that names itself has none."""
        if isinstance(kind, TypeAliasType):
            return "" if kind in within else JsonTypes.lacking(kind.__value__, (*within, kind))
        members = JsonTypes.members(kind)
        if members is not None:
            each = [member for member in members if member is not type(None)]
            why = next((why for why in (JsonTypes.lacking(member, within) for member in each) if why is not None), None)
            if why is not None:
                return why
            by_name = JsonTypes.told_by_name(members)
            for at, other in enumerate(members):
                for one in members[:at]:
                    if one in by_name and other in by_name:
                        if one.__name__ == other.__name__:
                            return f", since two of its classes are named {one.__name__}, the name by which JSON tells them apart"
                    elif not JsonTypes._told_apart(one, other, by_name):
                        return f", since JSON cannot tell a value of {TypeNames.of(one)} from one of {TypeNames.of(other)}"
            return None
        for inner in (JsonTypes.element(kind), JsonTypes.by_text(kind)):
            if inner is not None:
                return JsonTypes.lacking(inner, within)
        if JsonTypes.texts(kind) is not None:
            return None
        if not isinstance(kind, type) or get_origin(kind) is not None:
            return ""
        if JsonForm.scalar(kind) is not None:
            return None
        if not issubclass(kind, BaseModel) or not _model_has_json_schema(kind):
            return ""
        why = None if issubclass(kind, Net) else UnionSchemas.lacking(kind)
        return None if why is None else f", since {why}"

    @staticmethod
    def written_as(kind: Any, by_name: Sequence[Any] = ()) -> frozenset[str]:
        """What JSON writes a value of the type ``kind`` as, of ``_JSON_KINDS``: every one of them
        for a type that is not known to write some alone, and an object for one of ``by_name``, the
        members of its union written under their names (``told_by_name``)."""
        kind = JsonTypes.named(kind)
        if kind in by_name:
            return frozenset(("object",))
        members = JsonTypes.members(kind)
        if members is not None:
            by_name = JsonTypes.told_by_name(members)
            return frozenset().union(*(JsonTypes.written_as(member, by_name) for member in members))
        if kind is None or kind is type(None):
            return frozenset(("null",))
        origin = get_origin(kind) or kind
        if origin is Literal:
            return frozenset().union(*(JsonTypes.written_as(type(value)) for value in get_args(kind)))
        if not isinstance(origin, type):
            return _JSON_KINDS
        scalar = JsonForm.scalar(origin)
        if scalar is not None and not issubclass(origin, enum.Enum):
            return frozenset(({bool: "boolean", str: "text"}.get(scalar, "number"),))
        if issubclass(origin, (list, tuple, set, frozenset)):
            return frozenset(("array",))
        if origin is Net or issubclass(origin, dict) or JsonTypes._writes_its_fields(origin):
            return frozenset(("object",))
        return _JSON_KINDS

    @staticmethod
    def _writes_its_fields(kind: type) -> bool:
        """Whether ``kind`` is a model that JSON writes as its fields: no ``RootModel``, and none
        with a serializer of its own."""
        return issubclass(kind, BaseModel) and not issubclass(kind, RootModel) and (
            not kind.__pydantic_decorators__.model_serializers
        )

    @staticmethod
    def _told_apart(one: Any, other: Any, by_name: Sequence[Any]) -> bool:
        """Whether no JSON of a value of one of two types of a union reads as a value of the other: it
        writes them as different things, or as lists of different things, or they are literals with no
        value in common. ``by_name`` are the union's members written under their names, of which the
        two are not both."""
        one, other = JsonTypes.named(one), JsonTypes.named(other)
        if JsonTypes._hold_nothing_alike(one, other, by_name):
            return True
        elements = JsonTypes.element(one), JsonTypes.element(other)
        return None not in elements and JsonTypes._hold_nothing_alike(*elements)

    @staticmethod
    def _hold_nothing_alike(one: Any, other: Any, by_name: Sequence[Any] = ()) -> bool:
        """Whether JSON writes the values of two types, or the elements of two lists, as different things,
        or they are literals with no value in common."""
        one, other = JsonTypes.named(one), JsonTypes.named(other)
        if get_origin(one) is Literal and get_origin(other) is Literal:
            return not set(get_args(one)) & set(get_args(other))
        return not JsonTypes.written_as(one, by_name) & JsonTypes.written_as(other, by_name)


class JsonForm:
    """Functions that decide and use the JSON form of a place's tokens and of a net's
    parameters."""

    @staticmethod
    def scalar(place_type: Any) -> Optional[type]:
        """The JSON scalar type ``place_type`` is or derives from (``str`` for a
        ``class Colour(str)``), else ``None``."""
        if not isinstance(place_type, type):
            return None
        return next((scalar for scalar in JSON_SCALARS if issubclass(place_type, scalar)), None)

    @staticmethod
    def place_type(place_type: Any) -> bool:
        """Whether the tokens of a place of ``place_type`` have a JSON form (``JsonTypes``): a pydantic
        model (whose JSON schema builds, so it has one; ``Net`` and models holding one included), a JSON
        scalar type (``bool``, ``int``, ``float``, ``str``) or a subclass of one,
        whose JSON form is its scalar's (``scalar``), a literal of texts, a list of such a type, a dict
        of such a type by text, an optional or a union of such types that JSON tells apart, and a named
        alias of any of these. Whether a nested
        token's inner nets have a JSON form is known only per net (it depends on
        their places), so a nested place of a model type counts as serializable
        and a token whose inner net will not save shows as text."""
        return JsonTypes.lacking(place_type) is None

    @staticmethod
    def encode(token: Any, place_type: Any = None, *, saving: bool = False, finite: bool = False) -> Any:
        """The token as plain JSON (for a serializable place). Raises if it has
        none. A pydantic model dumps by alias, so a field spelt differently in
        Python (``class_`` for ``class``) carries its JSON name, the one
        ``decode`` accepts, a list as each of its elements, and a dict as each of its values by its key; where
        ``place_type`` holds a union of two or more models, one of those under its class's name
        (``JsonTypes.told_by_name``). A real that is no number, a NaN or
        an infinity, the token
        itself or within a model or a list, is written as its text (``RealTexts``), and with ``finite``, for
        a parameter, refused; so is one where the text would be read as something
        else, in a field of ``float | str`` say, or at such a ``place_type``, the token's own type unless
        given. ``saving``, for a save, a token that carries a
        net no template built has none either, since no restore could build that net
        (``Net._as_saved_form``)."""
        if type(token) in (bool, int, str):
            return token
        dumped = JsonForm._dumped(token, IN_A_SAVE if saving else None, place_type)
        if not RealTexts.needed(dumped):
            return dumped
        return JsonForm._with_texts(type(token) if place_type is None else place_type, dumped, finite)

    @staticmethod
    def _dumped(token: Any, context: Any = None, kind: Any = None) -> Any:
        """``token``, of the type ``kind`` where it is known, as ``encode`` writes it, but for a real that is
        no number, which stays as it is. ``context`` is pydantic's."""
        name = None
        if kind is not None and not isinstance(kind, type):
            kind, name = JsonTypes.member_of(kind, token)
        if isinstance(token, BaseModel):
            if UnionSchemas.has_unions(type(token)):
                written = UnionSchemas.serializer(type(token)).to_python(token, mode="json", by_alias=True, context=context)
            else:
                written = token.model_dump(mode="json", by_alias=True, context=context)
            return written if name is None else {name: written}
        token_type = type(token)
        if token_type in (bool, int, str, float):
            return token
        if isinstance(token, float):
            return float(token)
        if token_type is list:
            return [JsonForm._dumped(each, context, JsonTypes.element(kind)) for each in token]
        if token_type is dict and all(isinstance(key, str) for key in token):
            return {key: JsonForm._dumped(each, context, JsonTypes.by_text(kind)) for key, each in token.items()}
        return json.loads(json.dumps(token, allow_nan=False))

    @staticmethod
    def _with_texts(place_type: Any, dumped: Any, finite: bool) -> Any:
        """``dumped``, what a token of ``place_type`` is written as, with the text of each real in it that
        is no number, each of which reads back as that number: ``ValueError`` naming the first
        that does not, or, with ``finite``, the first."""
        found = list(RealTexts.among(dumped))
        if finite:
            path, number = found[0]
            raise ValueError(
                f"Out of range float values are not JSON compliant: {number!r}{f' at {RealTexts.words(path)!r}' if path else ''}"
            )
        written = RealTexts.given(dumped)
        back = JsonForm._dumped(JsonForm._read_back(place_type, written), kind=place_type)
        for path, number in found:
            if isinstance(RealTexts.at(back, path), str):
                raise ValueError(
                    f"its {number!r}{f' at {RealTexts.words(path)!r}' if path else ''} would be written "
                    f"{RealTexts.of(number)!r}, which is read back as a text there"
                )
        return written

    @staticmethod
    def _read_back(place_type: Any, written: Any) -> Any:
        """What ``written`` gives, read as a token of ``place_type``. A net in it is
        read as an empty one, since nothing in it is asked; where a model's own validators fail at
        that, as itself."""
        try:
            return JsonForm.decode(place_type, written, context=READ_BACK)
        except Exception:
            return JsonForm.decode(place_type, written)

    @staticmethod
    def not_kept(token: Any, place: Place, written: Any) -> Optional[NotKept]:
        """Why a save does not keep ``token`` of ``place``, ``written`` as it is (``ReadBack``), or ``None``
        where it does. The nets it carries are left out: the save of each reads back its own."""
        kind = place.type
        if type(token) is kind and (kind in (bool, int, str) or (kind is float and math.isfinite(token))):
            return None

        return ReadBack.not_kept(
            token, written, kind, lambda: JsonForm._read_back(kind, written),
            lambda each: RealTexts.given(JsonForm._dumped(each, READ_BACK, kind)),
        )

    @staticmethod
    def whole(token: Any, place_type: Any = None, *, saving: bool = False) -> Any:
        """``encode``, for what is written out: ``HalfCharacterError`` where the form holds
        half a character, which no landing judges and UTF-8 cannot write, or where a dict's key
        in a model does, for which pydantic writes other characters, or raises."""
        try:
            written = JsonForm.encode(token, place_type, saving=saving)
        except UnicodeEncodeError as error:
            Characters.ensure_whole(token, "it", JsonForm.members)
            raise HalfCharacterError("it holds half a character") from error
        Characters.ensure_whole(written, "it")
        if isinstance(token, (BaseModel, list, dict)) and REPLACED in json.dumps(written, ensure_ascii=False):
            Characters.ensure_whole(token, "it", JsonForm.members)
        return written

    @staticmethod
    def members(item: Any) -> Sequence[tuple[Any, Any]]:
        """What ``item``, met in a token, holds, by position or by name, for
        ``Characters.half_at``: not what a net does, which is written token by token."""
        if isinstance(item, (tuple, set, frozenset, collections.deque)):
            return list(enumerate(item))
        if isinstance(item, Net) or not (isinstance(item, BaseModel) or dataclasses.is_dataclass(item)):
            return ()
        return [*getattr(item, "__dict__", {}).items(), *(getattr(item, "__pydantic_extra__", None) or {}).items()]

    @staticmethod
    def validate(target: Any, value: Any, context: Any = None) -> Any:
        """Validate wire input as the JSON it arrived as, in pydantic's strict
        mode. ``target`` is a model class or a ``TypeAdapter``. Raises
        ``ValueError`` (pydantic's ``ValidationError`` is one) on a mismatch.

        Pydantic's default lax mode coerces ``"9"`` to ``9``, ``1`` to ``True``
        and ``true`` to ``1``; a wire value must already be the type it claims.
        Strict *JSON* mode rather than strict Python mode, because the value is
        JSON: strict Python mode refuses the only spellings JSON has for some
        types (an ISO 8601 string for a ``datetime``, an array for a ``tuple``
        or a ``set``), strict JSON mode takes them. It accepts a JSON integer
        for a ``float`` and makes it a ``float``. The value is re-serialised
        with ``json.dumps`` (never ``NaN``), so a value that is not plain JSON
        raises ``ValueError`` too, as does one that holds half a character, and one that
        gives a whole number too large for a ``float`` where ``target`` has one, at any
        depth, which pydantic makes an infinity (``_ensure_finite``). ``context`` is pydantic's."""
        try:
            text = json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as error:
            raise ValueError(f"not plain JSON: {error}") from error
        if "\\ud" in text:  # half of a character, or both, as ``json`` writes them in ASCII
            Characters.ensure_whole(value, "it")
        return JsonForm._validated_as_finite(target, text, context)

    @staticmethod
    def _validated_as_finite(target: Any, text: str, context: Any = None) -> Any:
        """``_validated``, but refused where a whole number too large for a ``float`` was made one."""
        decoded = JsonForm._validated(target, text, context)
        if _TOO_LONG_FOR_A_FLOAT.search(text):
            JsonForm._ensure_finite(target, text, decoded)
        return decoded

    @staticmethod
    def _validated(target: Any, text: str, context: Any = None) -> Any:
        if isinstance(target, TypeAdapter):
            return (UnionSchemas.of_schema(target.core_schema) or target).validate_json(text, strict=True, context=context)
        by_name = UnionSchemas.validator(target)
        if by_name is not None:
            return by_name.validate_json(text, strict=True, context=context)
        return target.model_validate_json(text, strict=True, context=context)

    @staticmethod
    def _read_model(model: Any, payload: Any, context: Any = None) -> Any:
        """``validate`` for a token, in which the text of a real that is no number stands for it
        wherever a real is asked for and nothing takes the text (``RealTexts``): each such text pydantic
        refuses is given again as the number, until none is left."""
        try:
            return JsonForm.validate(model, payload, context)
        except ValidationError as error:
            refused = error
        while True:
            given = payload
            for each in refused.errors(include_url=False):
                if each["type"] == "float_type" and isinstance(each["input"], str) and each["input"] in RealTexts.NUMBERS:
                    path = JsonForm._path_of(payload, each["loc"])
                    if path is not None:
                        payload = RealTexts.put(payload, path, RealTexts.NUMBERS[each["input"]])
            if payload is given:
                raise refused
            try:
                return JsonForm._validated_as_finite(model, json.dumps(payload), context)
            except ValidationError as error:
                refused = error

    @staticmethod
    def _path_of(payload: Any, loc: Sequence[Any]) -> Optional[tuple]:
        """The path in ``payload`` to the text that pydantic names by ``loc``, which has a step for
        each member of a union it tried too; ``None`` where it leads to none."""
        path: tuple = ()
        for step in loc:
            if isinstance(payload, dict) and str(step) in payload:
                step = str(step)
            elif not (isinstance(payload, list) and isinstance(step, int) and step < len(payload)):
                continue
            path, payload = (*path, step), payload[step]
        return path if isinstance(payload, str) else None

    @staticmethod
    def _ensure_finite(target: Any, text: str, decoded: Any) -> None:
        """Refuse with ``ValueError`` ``decoded``, read from ``text``, for the first infinity or
        NaN that a whole number given made there, naming where. One that is there as well with
        the largest number a ``float`` holds given in its place, a default say, is the type's own."""
        found = list(JsonForm._not_finite(decoded))
        if not found:
            return
        try:
            within = JsonForm._validated(target, _TOO_LONG_FOR_A_FLOAT.sub(str(int(sys.float_info.max)), text))
            own = set(JsonForm._not_finite(within))
        except ValueError:
            own = set()
        for at in found:
            if at not in own:
                raise ValueError(
                    f"expected a finite number{f' at {at}' if at else ''}, got a whole number too large for a number with "
                    f"a fraction"
                )

    @staticmethod
    def _not_finite(value: Any, at: str = "") -> Iterator[str]:
        """The path to each infinity and NaN in ``value``, decoded from JSON, a dict's key
        included: a field by the name JSON gives it. Not what a net in it holds, each of
        whose tokens and parameters is decoded on its own."""
        if isinstance(value, float):
            if not math.isfinite(value):
                yield at
        elif isinstance(value, dict):
            for key, item in value.items():
                yield from JsonForm._not_finite(key, f"{at}[{key!r}]")
                yield from JsonForm._not_finite(item, f"{at}[{key!r}]")
        elif isinstance(value, (list, tuple, set, frozenset, collections.deque)):
            for index, item in enumerate(value):
                yield from JsonForm._not_finite(item, f"{at}[{index}]")
        elif isinstance(value, RootModel):  # its JSON is its root's
            yield from JsonForm._not_finite(value.root, at)
        else:
            if isinstance(value, BaseModel):  # a net holds nothing here (``members``)
                alias = {name: each.validation_alias for name, each in type(value).model_fields.items()}
                held = [
                    (given if isinstance(given := alias.get(name), str) else name, item)
                    for name, item in JsonForm.members(value)
                ]
            elif dataclasses.is_dataclass(value):
                held = [(each.name, getattr(value, each.name, None)) for each in dataclasses.fields(value)]
            else:
                held = []
            for name, item in held:
                yield from JsonForm._not_finite(item, f"{at}.{name}" if at else name)

    @staticmethod
    def message(error: ValueError) -> str:
        """Pydantic's first message for a ``ValidationError``, else the text."""
        errors = getattr(error, "errors", None)
        if callable(errors):
            first = errors()
            if first:
                return first[0].get("msg", str(error))
        return str(error)

    @staticmethod
    def _as_param(kind: type, nothing: bool, value: Any, declared: Any = None) -> Any:
        """``value``, plain JSON, decoded to a parameter's kind (``NetParams._kept_kind``),
        ``kind`` and whether ``None`` serves: a model or a subclass of a scalar as a token
        of that type decodes (``decode``), a length and an instant as they are written
        (``WrittenTimes``), anything else strictly as pydantic reads JSON,
        so a tuple from an array and an enumeration's member from its value. As given
        where it does not decode, for the kind's check to refuse, and where the kind
        takes any value. ``declared`` is the union of two or more models that its factory declares, if it
        does (``_of_declared``)."""
        return JsonForm._read_param(kind, nothing, value, declared)[0]

    @staticmethod
    def _read_param(kind: type, nothing: bool, value: Any, declared: Any = None) -> tuple[Any, Optional[Exception]]:
        """``_as_param``, with pydantic's refusal to read any value of ``kind``, where it
        refuses the type itself."""
        if declared is not None and isinstance(value, dict):
            try:
                found = JsonForm._of_declared(declared, value)
            except ValueError:
                return value, None
            if found is not None:
                return found, None
        if kind is type(None) or (value is None and nothing):
            return value, None
        try:
            if kind is datetime.timedelta:
                return WrittenTimes.length(value, negative=True), None
            if kind is datetime.datetime:
                return WrittenTimes.instant(value), None
            if JsonForm.scalar(kind) is not None or issubclass(kind, BaseModel):
                return JsonForm.decode(kind, value, finite=True), None
            return JsonForm.validate(TypeAdapter(kind), value), None
        except PydanticUserError as refusal:  # a TypeError or a RuntimeError, by pydantic's version
            return value, refusal
        except (TypeError, ValueError):  # no JSON form, or not one of the kind
            return value, None

    @staticmethod
    def _of_declared(declared: Any, given: dict) -> Optional[BaseModel]:
        """The value of a parameter declared as ``declared``, a union of two or more models, that ``given``
        gives under its class's name; ``None`` for an object that is a value of another of its types. ``ValueError``
        where it is neither, giving the names, or is not of the class it names."""
        members = JsonTypes.members(JsonTypes.named(declared)) or ()
        by_name = JsonTypes.told_by_name(members)
        for model in by_name:
            if [*given] == [model.__name__]:
                return JsonForm.decode(model, given[model.__name__], finite=True)
        if any("object" in JsonTypes.written_as(member) for member in members if member not in by_name):
            return None
        raise ValueError(f"expected {JsonForm._under_a_name(members, by_name)}, got {JsonWords.of(given)}")

    @staticmethod
    def param(value: Any, declared: Any = None) -> Any:
        """A parameter's value as a save writes it, plain JSON: a model as a token
        (``encode``), under its class's name where ``declared``, the type its factory declares, is a union of
        two or more models, a length as its seconds and an instant as its text (``WrittenTimes``),
        anything else as ``json`` writes it. Raises where it has no such form."""
        if isinstance(value, BaseModel):
            return JsonForm.encode(value, declared, finite=True)
        return json.loads(json.dumps(WrittenTimes.written(value), allow_nan=False))

    @staticmethod
    def as_argument(parameter: inspect.Parameter, written: Any) -> tuple[Any, bool]:
        """``written``, a parameter's value as a save holds it, as the argument ``parameter``
        of a net's factory, and whether it is one: of the class it is annotated with, that
        or ``None``; of the class it names, of a union of two or more models; else of its default's type; else as
        pydantic reads its annotation, or, where it has neither, as it is written."""
        annotation, default = parameter.annotation, parameter.default
        told = not (annotation is parameter.empty or annotation is Any or isinstance(annotation, str))
        declared = _declared_kind(annotation) if told else None
        if declared is not None:
            value = JsonForm._as_param(*declared, written)
            return value, _of_param_kind(value, *declared)
        if isinstance(written, dict) and JsonTypes.joins_models(annotation):
            try:
                value = JsonForm._of_declared(annotation, written)
            except ValueError:
                return None, False
            if value is not None:
                return value, True
        by_default = not (default is parameter.empty or default is None)
        if by_default:
            value = JsonForm._as_param(type(default), False, written)
            if _of_param_kind(value, type(default), False):
                return value, True
        if not told:
            return written, not by_default
        try:
            return JsonForm.validate(TypeAdapter(annotation), written), True
        except (PydanticUserError, TypeError, ValueError):  # no JSON form, or not one of the annotation
            return None, False

    @staticmethod
    def unsaved_type(kind: Any) -> bool:
        """Whether no value of the type ``kind``, a class or another annotation, has a form
        a save writes a parameter in (``param``): a function's, and a class that is none of
        JSON's types, a subclass of one or a class one is of, a model, a length or an
        instant. An annotation it cannot tell of, ``Any`` say, is not one."""
        origin = get_origin(kind)
        if origin is not None:
            kind = origin
        if not isinstance(kind, type) or kind in (type(None), Any):
            return False
        if kind in (datetime.timedelta, datetime.datetime):
            return False
        if issubclass(kind, BaseModel):
            return not _model_has_json_schema(kind)
        written = (*JSON_SCALARS, list, tuple, dict)
        try:
            return not issubclass(kind, written) and not any(issubclass(each, kind) for each in written)
        except TypeError:  # a protocol that tells no instance
            return True

    @staticmethod
    def param_problem(kind: type, nothing: bool, value: Any, declared: Any = None) -> Optional[tuple[str, Optional[Exception]]]:
        """Why ``value`` cannot be a parameter's of ``kind`` (and ``nothing``, whether
        ``None`` serves), ``declared`` as a union of two or more models or not: it is written into no save (``param``), holds half a character
        (``Characters``), or is not read back as itself (``_as_param``), in words that do
        not tell the value, with the error met, if any. ``None`` where a save keeps it."""
        named = f"a value of type {type(value).__name__}"
        if isinstance(value, Net) or (isinstance(value, BaseModel) and Containment.carried(value)):
            return f"{named} holds a net, which a token or a subnet place carries", None
        try:
            written = JsonForm.param(value, declared)
        except Exception as error:
            return f"{named} has no saved form: {type(error).__name__}: {error}", error
        half = Characters.half_in_json(written)
        if half is not None:
            return f"{named} holds half a character" + (f" at {half}" if half else ""), None
        if type(value) is int and kind is float:
            if not FiniteNumbers.fits(value):
                return "a whole number too large for a number with a fraction has no saved form as one", None
            value = float(value)  # a whole number serves for a number with a fraction, and is read as one
        back, refusal = JsonForm._read_param(kind, nothing, written, declared)
        lost = JsonForm._lost(value, back)
        return None if lost is None else (f"{named} is written as JSON and {lost}", refusal)

    @staticmethod
    def _lost(value: Any, back: Any, at: str = "") -> Optional[str]:
        """What ``back``, read from what ``value`` was written as, has lost of it, in words,
        or ``None``: a type, at any depth, an attribute, or the value. ``at`` is the path to
        the two."""
        where = f" at {at}" if at else ""
        if value is back:
            return None
        if type(value) is not type(back):
            return f"reads back{where} as a value of type {type(back).__name__}" + (
                f", not {type(value).__name__}" if at else ""
            )
        if isinstance(value, dict):
            if list(value) != list(back):
                return f"reads back{where} with other keys"
            pairs = [(f"{at}[{key!r}]", item, back[key]) for key, item in value.items()]
        elif isinstance(value, (list, tuple)):
            if len(value) != len(back):
                return f"reads back{where} with another length"
            pairs = [(f"{at}[{index}]", *both) for index, both in enumerate(zip(value, back))]
        elif isinstance(value, datetime.datetime):
            same = value == back and value.utcoffset() == back.utcoffset() and value.tzname() == back.tzname()
            return None if same else f"reads back{where} as another instant or in another time zone: a save keeps whole milliseconds, in UTC"
        elif isinstance(value, BaseModel):
            pairs = []
        elif value != back:
            return f"reads back{where} as another value"
        else:
            pairs = []
        held, read = getattr(value, "__dict__", {}), getattr(back, "__dict__", {})
        if held.keys() != read.keys():
            return f"reads back{where} with other attributes"
        pairs += [(f"{at}.{name}" if at else name, item, read[name]) for name, item in held.items()]
        for path, item, other in pairs:
            found = JsonForm._lost(item, other, path)
            if found is not None:
                return found
        return None if value == back else f"reads back{where} as another value"

    @staticmethod
    def decode(place_type: Any, payload: Any, *, finite: bool = False, context: Any = None) -> Any:
        """Build a token of ``place_type`` from plain JSON: ``validate`` for a
        pydantic model (strict all the way down), the constructor for a scalar.
        Raises ``ValueError`` (or pydantic's ``ValidationError``, a subclass)
        when it does not decode.

        Scalars are as strict as the models: the JSON type must be the place's.
        An ``int`` place takes only an integer (never ``"9"``, never ``2.0``), a
        ``str`` place only a string (never ``9``), a ``bool`` place only
        ``true``/``false`` (``bool("false")`` is ``True``), and a ``float``
        place a number, an integer included, as strict JSON mode does for a
        model's float field. JSON's ``true`` is never ``1``. A ``float``, the token or one
        within a model, is read from the text of a NaN or an infinity too (``RealTexts``), but not with
        ``finite``, for a parameter. One given as a number, which
        Python's ``json`` reads from ``NaN`` or ``1e999``, is refused, and
        so is a whole number too large for a ``float`` place.

        A subclass of a scalar (``class Colour(str)``) takes its scalar's JSON
        type and is built by its own constructor, ``Colour("red")``, so a
        token's JSON form can stay ``"red"`` while its type adds behaviour (a
        ``fill``); a constructor that refuses the value raises ``ValueError``
        as a mismatch does. Text that holds half a character, at any depth, is refused:
        no landing judges it later.

        A list is read element by element, a dict value by value, and a token of a union as the type in it that JSON
        shows, a text as a text where a real may be one too, and one of two or more models by the name of
        its class, under which it is given, and never without (``JsonTypes.told_by_name``). ``context`` is pydantic's."""
        if not isinstance(place_type, type) or get_origin(place_type) is not None:
            why = JsonTypes.lacking(place_type)
            if why is not None:
                raise ValueError(f"{TypeNames.of(place_type)} has no JSON form{why}")
            place_type = JsonTypes.named(place_type)
            members, texts = JsonTypes.members(place_type), JsonTypes.texts(place_type)
            if members is not None:
                return JsonForm._decode_as_one_of(place_type, members, payload, finite, context)
            if texts is not None:
                if not isinstance(payload, str) or payload not in texts:
                    raise ValueError(f"expected {TypeNames.of(place_type)}, got {JsonWords.of(payload)}")
                return payload
            if JsonTypes.element(place_type) is not None:
                return JsonForm._decode_each(JsonTypes.element(place_type), payload, finite, context)
            if JsonTypes.by_text(place_type) is not None:
                return JsonForm._decode_by_text(JsonTypes.by_text(place_type), payload, finite, context)
        if isinstance(place_type, type) and issubclass(place_type, BaseModel):
            return JsonForm.validate(place_type, payload, context) if finite else JsonForm._read_model(place_type, payload, context)
        scalar = JsonForm.scalar(place_type)
        if scalar is None:
            raise ValueError(f"{getattr(place_type, '__name__', place_type)} has no JSON form")
        if isinstance(payload, str):
            Characters.ensure_whole(payload, "it")
        if payload is None or not isinstance(payload, JSON_SCALARS):
            raise ValueError(f"expected a JSON scalar for {place_type.__name__}, got {type(payload).__name__}")
        if scalar is bool:
            if not isinstance(payload, bool):
                raise ValueError(f"expected true or false, got {JsonWords.of(payload)}")
            return payload
        if isinstance(payload, bool):
            raise ValueError(f"expected {place_type.__name__}, got a boolean")
        if scalar is int and not isinstance(payload, int):
            raise ValueError(f"expected an integer, got {JsonWords.of(payload)}")
        if scalar is float and not finite and isinstance(payload, str) and payload in RealTexts.NUMBERS:
            payload = RealTexts.NUMBERS[payload]
        elif scalar is float and not isinstance(payload, (int, float)):
            raise ValueError(f"expected a number, got {JsonWords.of(payload)}")
        elif scalar is float and not FiniteNumbers.fits(payload):
            raise ValueError(f"expected a finite number, got {JsonWords.of(payload)}")
        if scalar is str and not isinstance(payload, str):
            raise ValueError(f"expected a string, got {payload!r}")
        try:
            return place_type(payload)
        except (TypeError, ValueError) as error:
            raise ValueError(str(error)) from error

    @staticmethod
    def _decode_each(element: Any, payload: Any, finite: bool, context: Any) -> list:
        """The list ``payload`` gives, each element of the type ``element`` (``decode``);
        ``ValueError`` naming the position of the first that is none."""
        if not isinstance(payload, list):
            raise ValueError(f"expected a list, got {JsonWords.of(payload)}")
        return [JsonForm._decode_at(index, element, each, finite, context) for index, each in enumerate(payload)]

    @staticmethod
    def _decode_by_text(kind: Any, payload: Any, finite: bool, context: Any) -> dict:
        """The dict by text ``payload`` gives, each value of the type ``kind`` (``decode``);
        ``ValueError`` naming the key of the first that is none."""
        if not isinstance(payload, dict):
            raise ValueError(f"expected an object, got {JsonWords.of(payload)}")
        for name in payload:
            if not isinstance(name, str):
                raise ValueError(f"expected a text for a key, got {JsonWords.of(name)}")
            Characters.ensure_whole(name, "it")
        return {name: JsonForm._decode_at(JsonWords.of(name), kind, each, finite, context) for name, each in payload.items()}

    @staticmethod
    def _decode_at(where: Any, kind: Any, payload: Any, finite: bool, context: Any) -> Any:
        """The token of ``kind`` that ``payload``, which stands at ``where`` in another, gives;
        ``ValueError`` that begins with ``where``."""
        try:
            return JsonForm.decode(kind, payload, finite=finite, context=context)
        except ValueError as error:
            why = JsonForm.message(error)
            raise ValueError(f"[{where}]{'' if why.startswith('[') else ': '}{why}") from error

    @staticmethod
    def _decode_as_one_of(place_type: Any, members: tuple[Any, ...], payload: Any, finite: bool, context: Any) -> Any:
        """The token ``payload`` gives of ``place_type``, a union of ``members`` that JSON tells apart."""
        shown = (
            "null" if payload is None else "boolean" if isinstance(payload, bool) else "text" if isinstance(payload, str)
            else "array" if isinstance(payload, list) else "object" if isinstance(payload, dict) else "number"
        )
        by_name = JsonTypes.told_by_name(members)
        if by_name and shown == "object":  # which nothing else in the union is written as
            for model in by_name:
                if [*payload] == [model.__name__]:
                    return JsonForm.decode(model, payload[model.__name__], finite=finite, context=context)
        some = [member for member in members if member is not type(None) and member not in by_name]
        fits = [member for member in some if shown in JsonTypes.written_as(member)]
        if payload is None and type(None) in members:
            return None
        if not fits and isinstance(payload, str) and payload in RealTexts.NUMBERS:
            fits = [member for member in some if JsonForm.scalar(member) is float]
        told = fits if by_name else fits or some
        if len(told) == 1:
            return JsonForm.decode(told[0], payload, finite=finite, context=context)
        for as_texts in (True, finite):  # a text is one where a list of texts is among them
            for member in fits:
                try:
                    return JsonForm.decode(member, payload, finite=as_texts, context=context)
                except ValueError:
                    continue
        expected = JsonForm._under_a_name(members, by_name) if by_name else TypeNames.of(place_type)
        raise ValueError(f"expected {expected}, got {JsonWords.of(payload)}")

    @staticmethod
    def _under_a_name(members: Sequence[Any], by_name: Sequence[type[BaseModel]]) -> str:
        """What a token of a union of ``members`` is given as, in words: ``an object with one key, "Sale" or
        "Refund"``, each of ``by_name`` by its name in the order declared, then the other members."""
        others = [TypeNames.of(member) for member in members if member not in by_name and member is not type(None)]
        if type(None) in members:
            others.append("null")
        return ClassNames.expected([model.__name__ for model in by_name], others)


class Templates:
    """A process-wide registry of named net factories: what rebuilds an inner
    net from its saved form. A factory must return a ``Net``. Its arguments, if any, need
    defaults, and one named as a parameter of its net is handed the value the saved net was
    built with (``build``); the saved parameters, marking and switches are then loaded into
    the net. ``register`` or the ``template`` decorator stamp the name on the
    nets the factory builds (``Net.template``) when the factory
    did not set one itself."""

    _factories: dict[str, Callable[..., Net]] = {}

    @staticmethod
    def register(name: str, factory: Callable[..., Net]) -> Callable[..., Net]:
        """Register ``factory`` under ``name`` (replacing a previous one of that
        name) and return a factory that stamps the name on what it builds."""
        if not isinstance(name, str) or not name:
            raise ValueError("a template needs a non-empty name")
        unfit = Characters.unfit_name(name, "a template")
        if unfit is not None:
            raise ValueError(unfit)

        def stamped(*args, **kwargs) -> Net:
            net = factory(*args, **kwargs)
            if not isinstance(net, Net):
                raise TypeError(f"template {name!r} built {type(net).__name__}, not a Net")
            if net.template is None:
                _Writers.field(net, "template", name)
            TokenIds._built(net)
            NetParams._declare(net, factory)
            return net

        stamped.__name__ = getattr(factory, "__name__", name)
        stamped.__doc__ = getattr(factory, "__doc__", None)
        stamped.__wrapped__ = factory
        Templates._factories[name] = stamped
        return stamped

    @staticmethod
    def template(name: str):
        """``@Templates.template("Cabin")`` on a factory function."""
        def decorator(factory):
            return Templates.register(name, factory)
        return decorator

    @staticmethod
    def get(name: str) -> Optional[Callable[..., Net]]:
        return Templates._factories.get(name)

    @staticmethod
    def names() -> tuple[str, ...]:
        return tuple(Templates._factories)

    @staticmethod
    def build(name: str, params: Optional[Mapping[str, Any]] = None) -> Net:
        """A fresh net from the template ``name``; ``LookupError`` if none is registered. Its
        factory is handed each of ``params``, by name and as a saved form writes them, that it
        takes by that name, decoded (``JsonForm.as_argument``); any it does not take, or whose
        value is not of the argument, is left to its default."""
        factory = Templates._factories.get(name)
        if factory is None:
            raise LookupError(f"no template named {name!r} is registered (known: {sorted(Templates._factories)})")
        return factory(**Templates._arguments(factory, params)) if params else factory()

    @staticmethod
    def _arguments(factory: Callable[..., Net], params: Mapping[str, Any]) -> dict[str, Any]:
        """``params`` as ``build`` hands them to ``factory``."""
        try:
            signature = inspect.signature(factory)
        except (TypeError, ValueError):  # it tells none
            return {}
        try:
            signature = inspect.signature(factory, eval_str=True)
        except Exception:  # an annotation names what the module does not define: as if not annotated
            pass
        arguments: dict[str, Any] = {}
        for name, parameter in signature.parameters.items():
            if name in params and parameter.kind in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY):
                value, fits = JsonForm.as_argument(parameter, copy.deepcopy(params[name]))
                if fits:
                    arguments[name] = value
        return arguments

    @staticmethod
    def forget(name: str) -> None:
        Templates._factories.pop(name, None)


@dataclass(eq=False)
class _Found:
    """What refuses a load, as it is found at every depth, by the kinds that ``NetJson._judged``
    tells in their order; ``entering`` are the nets its tokens bring, by ``id``."""

    tokens: list[PetritypeError] = field(default_factory=list)
    keys: list[PetritypeError] = field(default_factory=list)
    nets: list[PetritypeError] = field(default_factory=list)
    params: list[PetritypeError] = field(default_factory=list)
    counts: list[PetritypeError] = field(default_factory=list)
    definition: list[PetritypeError] = field(default_factory=list)
    limits: list[PetritypeError] = field(default_factory=list)
    entering: set[int] = field(default_factory=set)

    @staticmethod
    def add(among: list[PetritypeError], within: tuple[str, ...], *reasons: PetritypeError) -> None:
        """Add ``reasons``, met in the subnet of the subnet places ``within``, to ``among``."""
        among += [_Refusals.inside(reason, within) for reason in reasons]


@dataclass(frozen=True)
class _SaveRefusal:
    """One reason a save is refused for: its kind, the subnet places whose subnet it is met
    in, the outermost first, and the error that tells it there."""

    kind: str
    within: tuple[str, ...]
    error: Exception

    def words(self) -> str:
        return f"{NetJson._within(self.within)}{self.error}"


@dataclass(eq=False)
class _NotThere:
    """What ``NetJson._ensure_named`` refuses, at every depth: in words, each form saved from
    ``others``, a template that did not build its net or a net built otherwise, and the names
    each form gives that are ``unknown``; and what each leaves out, ``missing`` as ``IncompleteSaveError`` tells it.
    ``otherwise`` are those of ``others`` built otherwise.
    ``unfit`` are the words of each place whose entry is no list of tokens, or no number, as
    the place is, a malformed part, told here only beside a number left out."""

    others: list[str] = field(default_factory=list)
    otherwise: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)
    unfit: list[str] = field(default_factory=list)
    missing: dict[tuple[str, ...], dict[str, tuple[str, ...]]] = field(default_factory=dict)


class NetJson:
    """Functions that save a net as JSON and load one back (the module docstring)."""

    @staticmethod
    def export_marking(net: Net) -> dict[str, Any]:
        """``{place: [tokens as JSON]}`` for every place, oldest token first, for a
        quantitative place its number, and
        for a subnet place ``[its subnet's saved form]``. Raises ``TypeError``
        naming the place if one has no JSON form or a subnet place holds a net
        built without a template, and ``ValueError`` naming the token if one will not
        encode, one that holds half a character or carries a net built without a template
        included, or if what it is written as would be read back as another token (``ReadBack``). The error is the first, in the order of the places and their tokens, and its
        message tells the others, three of each kind (``_ensure_saved``).

        A marking holds only landed work. A token a firing reserved or in flight took
        stays the engine's, so it is written in its place, where it was among the
        others by order of arrival, as if the firing had not been made: a take at a
        port of a subnet in the subnet's marking, and a token that carries a net with
        that net as it was, since what a transition function writes into it lands
        with the firing. A token being read is in its place and is written there
        once. The firing is not saved: after a restore its tokens are free and its
        transition may fire again."""
        EncapsulatedNets.ensure_may_read(net, "reading the marking")
        refusals: list[_SaveRefusal] = []
        marking = NetJson._marking(net, (), refusals)
        NetJson._ensure_saved(refusals)
        return marking

    @staticmethod
    def _marking(net: Net, within: tuple[str, ...], refusals: list["_SaveRefusal"]) -> dict[str, Any]:
        """``export_marking`` of ``net``, the subnet of the places ``within``, with why it
        cannot be saved, if it cannot, added to ``refusals``."""
        taken: dict[int, list[tuple[int, Optional[int], Any]]] = {}
        for place, token_id, stamp, token, _keys in NetOperations._out_with_firings(net):
            taken.setdefault(id(place), []).append((stamp, token_id, token))
        marking: dict[str, Any] = {}
        for place in net.places:
            if isinstance(place, SubnetPlace):
                if place.subnet.template is None:
                    error = TypeError(NetJson._unstamped(place, "the net cannot be saved"))
                    refusals.append(_SaveRefusal("subnet", within, error))
                    continue
                marking[place.name] = [NetJson._saved(place.subnet, (*within, place.name), refusals)]
                continue
            if isinstance(place, QuantitativePlace):
                marking[place.name] = WrittenAmounts.written(place.kind, _QuantitativePlaces.saved(place))
                continue
            why = JsonTypes.lacking(place.type)
            if why is not None:
                error = NotSerializableError(place.name, place.type, why)
                refusals.append(_SaveRefusal("place", within, error))
                continue
            landed = NetJson._landed(place, taken.get(id(place), []))
            marking[place.name] = NetJson._written(place, landed, within, refusals)
        return marking

    @staticmethod
    def _ensure_saved(refusals: list["_SaveRefusal"]) -> None:
        """Raise the first of ``refusals``, what refuses a save, if any, its message telling
        the others as a refused load's does: three of each kind, at whatever depth, and how
        many more, each in a subnet naming its subnet place."""
        if refusals:
            first = refusals[0].error
            first.args = (_Refusals.three_of_each_kind([(each.kind, each.words) for each in refusals]),)
            raise first

    @staticmethod
    def _written(
        place: Place, landed: list[tuple[Optional[int], Any]], within: tuple[str, ...], refusals: list["_SaveRefusal"],
    ) -> list:
        """The tokens of ``place``, each with its id, as JSON, looked through for half a
        character all at once, and one by one (``JsonForm.whole``) where one holds it or
        will not encode, to name each such token in ``refusals``. Each is read back, and one that
        would come back as another is named there too (``JsonForm.not_kept``)."""
        written: Optional[list]
        try:
            written = [JsonForm.encode(token, place.type, saving=True) for _token_id, token in landed]
            text = json.dumps(written, ensure_ascii=False)
            if Characters.holds_half_a_character(text) or REPLACED in text:
                written = None
        except Exception:
            written = None
        found: list = []
        for at, (token_id, token) in enumerate(landed):
            try:
                found.append(JsonForm.whole(token, place.type, saving=True) if written is None else written[at])
                not_kept = JsonForm.not_kept(token, place, found[-1])
            except Exception as error:
                not_kept = NotKept(str(error), error)
                why = f"will not encode as JSON: {error}"
            else:
                why = "" if not_kept is None else f"cannot be saved: {not_kept.why}"
            if not_kept is not None:
                refusal = ValueError(f"{'a token' if token_id is None else f'token {token_id}'} of {place.name!r} {why}")
                refusal.__cause__ = not_kept.cause
                refusals.append(_SaveRefusal("token", within, refusal))
        return found

    @staticmethod
    def _landed(place: Place, taken: list[tuple[int, Optional[int], Any]]) -> list[tuple[Optional[int], Any]]:
        """``place``'s tokens as a save writes them, each with its id: those it holds, and
        ``taken``, each token a firing took from it with its arrival stamp, where the stamp
        puts it among the others, as a failed firing puts it back (``put_back_taken``)."""
        ids: list[Optional[int]] = [*place._token_ids]
        tokens, stamps = list(itertools.zip_longest(ids, place.tokens)), list(place._arrivals)
        for stamp, token_id, token in taken:
            at = bisect.bisect_left(stamps, stamp)
            stamps.insert(at, stamp)
            tokens.insert(at, (token_id, token))
        return tokens

    @staticmethod
    def import_marking(net: Net, marking: dict[str, Any]) -> None:
        """Replace the whole marking with ``marking``: every place listed gets
        the tokens given, decoded strictly to its type; a place not listed is
        emptied. A quantitative place gets the number given, below its minimum or not and
        never over its capacity; one not listed, in the net or in a subnet at any depth, is
        an ``IncompleteSaveError``, since a number has no empty. A refused load changes nothing and tells every reason it is refused for,
        the first leading (``PetritypeError.also``, ``_judged``): a token that does not decode
        is a ``TypeMismatchError``, a place given more tokens than its capacity a
        ``PlaceFullError``, a firing under way a ``HeldByFiringError``. Names that are no
        place of the net are told alone, in one ``KeyError``. A
        place given fewer than its minimum takes them (``PlaceLimits``). Tokens get
        fresh ids; each place tells ``Resynced`` once the whole marking is set
        (``_carry_out``), since the events cannot describe a marking replaced wholesale. A subnet place's
        entry, a list of one saved form, complete as ``load_into`` asks and with its
        template, is loaded into the subnet the place holds, by the subnet,
        and checked with the rest before anything changes; a subnet place not listed
        has its subnet's marking emptied. A whole-state act, the program's: a running
        transition function is refused it on a net it holds, and everyone on a net inside
        an encapsulated net, which is loaded with the net around it
        (``EncapsulatedNets.ensure_whole_state``)."""
        plan = NetJson._judged(net, {"marking": marking}, "loading a marking", needed=())[0]
        NetJson._carry_out(net, (plan, None, None, None, None, None))

    @staticmethod
    def _unstamped(place: SubnetPlace, consequence: str) -> str:
        """Why a net with ``place``, whose subnet was built without a template and so has no
        saved form, is not saved or loaded into."""
        return f"subnet place {place.name!r} holds a net built without a template, so {consequence}"

    @staticmethod
    def _judged(net: Net, saved: Any, act: str, *, needed: tuple[str, ...]) -> tuple:
        """The plan of a load of ``saved`` into ``net``, checked and decoded at every depth
        with nothing changed (``_load_plan``), or every reason it is refused for, in the order
        of a write's (``OutsideWrites``, ``rules/from-outside.md`` 2):

        1. who may load nothing there (``EncapsulatedNets.ensure_whole_state``), then what
           the form names that the net or a subnet lacks and what it leaves out
           (``_ensure_named``): told alone;
        2. what is given cannot stand, at every depth: each token that does not decode, each
           key, the nets carried, each parameter's value, then the switches, which places
           are autonomous and the counts;
        3. the net's definition does not let it in: a subnet that has no saved form, then each
           encapsulated net around;
        4. the place as it would stand: over its capacity, never below its minimum;
        5. what a firing holds (``EncapsulatedNets.whole_state_held``).

        Within a step the net's places go in the order declared, a subnet's in its place's
        turn. ``act`` names the load of the net as a whole, and ``needed`` are the keys its
        form must give, none for a marking alone."""
        EncapsulatedNets.ensure_whole_state(net, act)
        NetJson._ensure_named(net, saved, needed)
        found = _Found()
        plan = NetJson._load_plan(net, saved, (), found)
        reasons = [
            *found.tokens, *found.keys, *found.nets, *found.params, *found.counts,
            *found.definition, *EncapsulatedNets.whole_state_encapsulated(net, act),
            *found.limits,
            *EncapsulatedNets.whole_state_held(net, act),
        ]
        if reasons:
            raise OutsideWrites.refusal(net, reasons)
        return plan

    @staticmethod
    def _ensure_named(net: Net, saved: Any, needed: tuple[str, ...]) -> None:
        """Refuse a saved form that names what is not there or leaves out what it must give,
        every name at every depth in one refusal: an ``IncompleteSaveError`` where anything is
        left out, else a ``KeyError``, or, where all that is wrong is that a form was saved
        from another template than built its net, or from a net built otherwise, a ``ValueError``, a
        ``BuiltOtherwiseError`` where the first told was built otherwise."""
        found = _NotThere()
        NetJson._not_there(net, saved, (), needed, found)
        told = [*found.others, *found.unknown]
        if found.missing:
            if any("numbers" in left_out for left_out in found.missing.values()):
                told += found.unfit
            told += [words for within, left_out in found.missing.items() for words in NetJson._left_out(within, left_out)]
            raise IncompleteSaveError(found.missing, "; ".join(told), NetJson._act(()))
        if found.unknown:
            raise KeyError("; ".join(told))
        if found.others:
            raise (BuiltOtherwiseError if found.others[0] in found.otherwise else ValueError)("; ".join(told))

    @staticmethod
    def _within(places: tuple[str, ...]) -> str:
        """The words that begin what is told of the subnet of ``places``, the outermost first."""
        return "".join(f"in subnet place {place!r}: " for place in places)

    @staticmethod
    def _left_out(within: tuple[str, ...], left_out: dict[str, tuple[str, ...]]) -> list[str]:
        """``left_out``, what one form of ``_NotThere.missing`` leaves out, in words: every key,
        and of the parameters, the transitions, the places that hold nets, the subnet
        places and the quantitative places the first three and how many more."""
        verbs = {
            "keys": "leaves out", "params": "gives no parameter", "built_with": "gives no parameter",
            "switched_on": "gives no switch for transition", "autonomous": "does not say whether nets are autonomous in place",
            "marking": "gives no entry for subnet place", "numbers": "gives no number for quantitative place",
        }
        said = []
        for part, names in left_out.items():
            listed = ", ".join(map(repr, names)) if part == "keys" else NetJson._first_three(names)
            where = NetJson._within(within) + (_IN_BUILT_WITH if part == "built_with" else "")
            said.append(f"{where}the saved net {verbs[part]} {listed}")
        return said

    @staticmethod
    def _first_three(names: Sequence[str]) -> str:
        more = f", and {len(names) - 3} more" if len(names) > 3 else ""
        return ", ".join(map(repr, names[:3])) + more

    @staticmethod
    def _not_there(net: Net, saved: Any, within: tuple[str, ...], needed: tuple[str, ...], found: "_NotThere") -> None:
        """Add to ``found`` what ``_ensure_named`` refuses of ``saved``, a form of ``net`` in the
        subnet places ``within``: a form saved from another template than built its net, or
        from a net built otherwise (``_built_otherwise``), of which only the keys and the names
        in ``built_with`` are then looked at, the names it gives of what the net lacks,
        and what it leaves out: of ``needed``, the keys it must give, and of the net's
        parameters, transitions and places that hold nets where those are among them, and of its subnet
        places, but of a marking alone, and of its quantitative places. A part of a form that is malformed names nothing and
        leaves nothing out, and a subnet with no saved form is refused as that (``_load_plan``)."""
        if not isinstance(saved, dict):
            return

        def names(of: Any) -> list[Any]:
            return list(of) if isinstance(of, dict) else []

        def lacking(given: list[Any], there: Any, what: str) -> list[str]:
            missing = sorted(set(given) - set(there), key=str)
            return [f"{NetJson._within(within)}{what} {', '.join(map(repr, missing))}"] if missing else []

        def leaves_out(**parts: tuple[str, ...]) -> None:
            for part, left_out in parts.items():
                if left_out:
                    found.missing.setdefault(within, {})[part] = left_out

        template, marking = saved.get("template"), saved.get("marking", {})
        found.unknown += lacking(names(saved), SAVED_KEYS, "a saved net has no key")
        leaves_out(keys=tuple(key for key in needed if key not in saved or (key == "template" and template is None)))
        # One that is no text is malformed (``_load_plan``), and may be of any template.
        if isinstance(template, str) and net.template is not None and template != net.template:
            found.others.append(f"{NetJson._within(within)}the saved net is a {template!r}, this net a {net.template!r}")
            return
        built_with = saved.get("built_with")
        unknown = lacking(names(built_with), net.params, f"{_IN_BUILT_WITH}the net declares no parameter")
        unbuilt = tuple(name for name in net.params if name not in built_with) if isinstance(built_with, dict) else ()
        # A net with no template saves no ``built_with``, so a form without one tells nothing of it.
        said = built_with if net.template is None else NetJson._said_built_with(saved)
        otherwise = [name for name in net.params if name in names(said)
                     and NetJson._built_otherwise(net, name, said[name], NetJson._act(within))[0]]
        if otherwise:
            named = NetJson._first_three(otherwise)
            found.otherwise.append(NetJson._within(within) + (
                # Such a form does not say what its net was built with, which may be what this one was.
                f"the saved net gives parameter {named} another value than this net was built with, and does not say what "
                f"its own was built with" if template is None and "built_with" not in saved else
                f"the saved net was built with another value of parameter {named} than this net"
            ))
            found.others.append(found.otherwise[-1])
            found.unknown += unknown
            leaves_out(built_with=unbuilt)
            return
        found.unknown += lacking(names(saved.get("params")), net.params, "the net declares no parameter")
        found.unknown += unknown
        transitions = [each.name for each in net.transitions]
        switched = names(saved.get("switched_on")) + names(saved.get("counts"))
        found.unknown += lacking(switched, transitions, "the net has no transition")
        holding = [place.name for place in net.places if NestedNets.holds_nets_in(place)]
        found.unknown += lacking(names(saved.get("autonomous")), holding, "the net holds no nets in place")
        found.unknown += lacking(names(marking), [place.name for place in net.places], "the net has no place")
        for part, there in (("params", net.params), ("switched_on", transitions), ("autonomous", holding)):
            given = saved.get(part, {})
            if part in needed and isinstance(given, dict):
                leaves_out(**{part: tuple(name for name in there if name not in given)})
            if part == "params":
                leaves_out(built_with=unbuilt)
        subnets = [each for each in net.places if isinstance(each, SubnetPlace) and each.subnet.template is not None]
        if needed and isinstance(marking, dict):
            leaves_out(marking=tuple(place.name for place in subnets if place.name not in marking))
        if isinstance(marking, dict):
            quantitative = [place.name for place in net.places if isinstance(place, QuantitativePlace)]
            leaves_out(numbers=tuple(name for name in quantitative if name not in marking))
            for place in net.places:
                if not isinstance(place, SubnetPlace) and place.name in marking:
                    unfit = NetJson._unfit_entry(place, marking[place.name])
                    if unfit is not None:
                        found.unfit.append(f"{NetJson._within(within)}{unfit}")
        for place in subnets:
            if not needed and isinstance(marking, dict) and place.name not in marking:
                NetJson._not_there(place.subnet, {}, (*within, place.name), (), found)  # its places are emptied
            if place.name in names(marking):
                entry = NetJson._subnet_form(marking[place.name])
                NetJson._not_there(place.subnet, entry, (*within, place.name), ENTRY_KEYS, found)

    @staticmethod
    def _unfit_entry(place: Union[Place, QuantitativePlace], entry: Any) -> Optional[str]:
        """Why ``entry`` is none a marking gives ``place``, in words, or ``None`` where it is one:
        a list of tokens, or at a quantitative place a number of its kind."""
        if isinstance(place, QuantitativePlace):
            read = WrittenAmounts.read(place.kind, entry)
            return QuantityKinds.contradiction(place.kind, read, f"the number of {place.name!r}")
        return None if isinstance(entry, list) else (
            f"the tokens of {place.name!r} must be a list, not {type(entry).__name__}"
        )

    @staticmethod
    def _said_built_with(saved: dict) -> Any:
        """What ``saved`` says its net was built with, as it is given: its ``built_with``, or,
        where it gives none, its ``params``."""
        return saved["built_with"] if "built_with" in saved else saved.get("params")

    @staticmethod
    def _built_otherwise(net: Net, name: str, given: Any, act: str) -> tuple[bool, Optional[PetritypeError]]:
        """Whether ``given``, what a form says parameter ``name`` was built with
        (``_said_built_with``), is another value than ``net`` was built with, both as a save
        writes them, and what refuses it where it is no value of that parameter (``NetParams.taken``)."""
        built = NetJson._text(net, name, net._built_with[name])
        if NetJson._text(net, name, given) == built:
            return False, None
        value, unfit = NetJson._param(net, name, given, act)
        return (unfit is None and NetJson._text(net, name, value) != built), unfit

    @staticmethod
    def _param(net: Net, name: str, given: Any, act: str) -> tuple[Any, Optional[PetritypeError]]:
        """The value that ``given``, plain JSON, gives parameter ``name`` of ``net``, and what refuses it, if
        anything (``NetParams.taken``): one that names no class of a union of them is told which names it could."""
        declared = net._param_unions.get(name)
        if declared is not None and isinstance(given, dict):
            try:
                JsonForm._of_declared(declared, given)
            except ValueError as error:
                refusal = ParamTypeMismatchError(
                    name, net._param_kinds[name][0], type(given),
                    f"parameter {name!r} is a {TypeNames.of(declared)}: {JsonForm.message(error)}", act,
                )
                refusal.__cause__ = error
                return given, refusal
        return NetParams.taken(net, name, JsonForm._as_param(*net._param_kinds[name], given, declared), act)

    @staticmethod
    def _text(net: Net, name: str, value: Any) -> Optional[str]:
        """``value`` of parameter ``name`` as the text a save writes, by which two are the
        same, a whole number as the number with a fraction it serves for; ``None`` where it
        has none."""
        if type(value) is int and net._param_kinds[name][0] is float:
            value = float(value)
        try:
            return json.dumps(JsonForm.param(value, net._param_unions.get(name)), sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _subnet_form(entry: Any) -> Optional[dict]:
        """The saved form that ``entry``, a subnet place's in a marking, is a list of, or
        ``None`` where it is no list of one."""
        return entry[0] if isinstance(entry, list) and len(entry) == 1 and isinstance(entry[0], dict) else None

    @staticmethod
    def _marking_plan(net: Net, marking: Any, within: tuple[str, ...], found: "_Found") -> dict[str, Any]:
        """``marking``, whose names ``net`` has, decoded at every depth with nothing changed:
        for each place its decoded tokens with their keys, worked out as they land, for each
        quantitative place its number, and for each subnet place the plan of its subnet's load (``_load_plan``). What refuses it is
        added to ``found``."""
        act = NetJson._act(within)
        if not isinstance(marking, dict):
            found.add(found.tokens, within, MalformedSaveError(
                "marking", f"a marking is an object of place name to list of tokens, not {type(marking).__name__}", act,
            ))
            marking = {}
        plan: dict[str, Any] = {}
        for place in net.places:
            name = place.name
            if isinstance(place, SubnetPlace):
                plan[name] = NetJson._subnet_plan(place, marking, within, found)
                continue
            if name in marking:
                unfit = NetJson._unfit_entry(place, marking[name])
                if unfit is not None:
                    found.add(found.tokens, within, MalformedSaveError(name, unfit, act))
                    continue
            if isinstance(place, QuantitativePlace):
                if name in marking:  # else the marking is malformed, a reason of its own
                    plan[name] = QuantityKinds.settled(place.kind, WrittenAmounts.read(place.kind, marking[name]))
                    past = _AmountRefusals.of_a_load(place, plan[name], act)
                    if past is not None:
                        found.add(found.limits, within, past)
                continue
            tokens = marking.get(name, [])
            decoded = []
            for token in tokens:
                made, misfit = NetJson._token(place, token, act)
                if misfit is None:
                    decoded.append(made)
                else:
                    found.add(found.tokens, within, misfit)
            keys, unread = _KeptKeys.answered(place, decoded, act)
            found.add(found.keys, within, *unread)
            if place.nested and decoded:
                for token in decoded:
                    # A net arriving where an arc reaches it with room it cannot reserve is refused.
                    found.add(found.nets, within, *NetCheck.reaches_refused(token, place, act=act))
                found.add(found.nets, within, *Containment.in_two_places(decoded, act, place, found.entering))
            plan[name] = (decoded, keys)
            # Restored below a minimum or not, never over a capacity (``PlaceLimits``). The marking is
            # replaced whole, so what firings hold there counts for nothing: each is a reason itself.
            over = PlaceLimits.write_refused(
                place, name, len(tokens), len(place.tokens), act, keeps=False, own=place._out + place._coming,
            )
            if over is not None:
                found.add(found.limits, within, over)
        return plan

    @staticmethod
    def _token(place: Place, given: Any, act: str) -> tuple[Any, Optional[TypeMismatchError]]:
        """The token of ``place`` that ``given`` decodes to, or what refuses it, the error met
        its cause."""
        try:
            token = JsonForm.decode(place.type, given)
        except ValueError as error:
            refusal = TypeMismatchError(
                place.name, place.type, type(given),
                f"a token of {place.name!r} does not decode as {place.type}: {JsonForm.message(error)}", act,
            )
            refusal.__cause__ = error
            return None, refusal
        return token, NetCheck.misfit(token, place, act=act) if place.nested else None

    @staticmethod
    def _act(within: tuple[str, ...]) -> str:
        """A load of the net, or of the subnet of the subnet places ``within``, the outermost
        first, as a refusal says what was refused."""
        return "a load" + "".join(f" of subnet place {place!r}" for place in reversed(within))

    @staticmethod
    def _subnet_plan(place: SubnetPlace, marking: dict, within: tuple[str, ...], found: "_Found") -> tuple:
        """The plan of a subnet place's entry: its one saved form loaded into the
        subnet, or, when the marking leaves the place out, the subnet's marking
        loaded empty with its parameters, switches and autonomous places left as they are. What
        refuses it is added to ``found``, told as met in that subnet place."""
        act = NetJson._act(within)
        if place.subnet.template is None:
            found.add(found.definition, within, SubnetNotSavedError(
                place.name, NetJson._unstamped(place, "it has no saved form to load"), act,
            ))
            return {}, None, None, None, None, None
        inside = (*within, place.name)
        if place.name not in marking:
            return NetJson._marking_plan(place.subnet, {}, inside, found), None, None, None, None, None
        entry = NetJson._subnet_form(marking[place.name])
        if entry is None:
            found.add(found.tokens, within, MalformedSaveError(
                place.name, f"the entry of subnet place {place.name!r} is a list of one, its subnet in its saved form", act,
            ))
            return {}, None, None, None, None, None
        return NetJson._load_plan(place.subnet, entry, inside, found)

    @staticmethod
    def _carry_out(net: Net, plan: tuple, restored: bool = False) -> None:
        """Carry out a checked load (``_load_plan``): everything it sets, in ``net`` and in
        every net inside it (``_set``), and only then anyone is told. What of a designer's
        runs comes once the load is whole, in this order:

        1. what timed transitions ask to be noted, their guards and timings, as one event
           (``TimedTransitions.event``);
        2. the observers, each told ``Resynced`` for each place (``NetEvents.resynced``), as
           one change: what one attached with ``stop_on_failure`` raises goes on out of the
           call once every observer is told (``NetEvents.one_change``);
        3. the keys of a token that carries ``net`` (``_KeptKeys.change``), unless read before;
        4. the finalizers of the tokens replaced, held until then (``replaced``).

        ``restored``: ``net`` was built for this load, and starts as a new net does
        (``_forget_setup``)."""
        replaced: list[Any] = []
        with _KeptKeys.change():
            with TimedTransitions.event():
                NetJson._set(net, plan, replaced, restored)
                if restored:
                    NetJson._forget_setup(net)
            with NetEvents.one_change():
                NetEvents.resynced(net)

    @staticmethod
    def _set(net: Net, plan: tuple, replaced: list[Any], restored: bool) -> None:
        """Set all that ``plan`` gives, telling nobody: every place its tokens with fresh ids, or its number,
        a subnet's whole load in its place's turn, then the parameters, switches, which
        places are autonomous and counts, and the round robin and the turns start afresh. Where the parameters are ``None``, of
        a marking alone or a subnet place missing from one, all but the marking is left as it
        is. The tokens that were there are added to ``replaced``. ``restored``: ``net`` and its
        subnets were built for this load, and number their firings on from the save's highest
        number alone."""
        marking, params, switched_on, autonomous, counts, highest = plan
        NetEvents.changed(net)
        KeptAnswers.everything(net)
        for place in net.places:
            if isinstance(place, SubnetPlace):
                NetJson._set(place.subnet, marking[place.name], replaced, restored)
                continue
            if isinstance(place, QuantitativePlace):
                _Writers.number(place, marking[place.name])
                continue
            tokens, keys = marking[place.name]
            left = _Writers.clear(place)
            replaced += left
            Containment._left(place, left)
            TokenIds._append(net, place, tokens, keys=keys)
        if params is None:
            return
        for name, value in params.items():
            _Writers.set_param(net, name, value)
        _Writers.set_switched_off(net, (name for name, on in switched_on.items() if not on))
        _Writers.set_autonomous(net, autonomous)
        NetEvents.changed(net)
        FiringCounts._load(net, counts)
        (FiringIds.go_on if restored else FiringIds.loaded)(net, highest)
        # A save does not keep which transition landed last, nor whose turn it is in
        # its round robin and its round: a loaded net starts afresh.
        _Writers.field(net, "last_landed", None)
        net.forget_cursors()

    @staticmethod
    def save(net: Net) -> dict:
        """The saved form: ``{template?, marking, params, built_with?, switched_on,
        autonomous, counts, highest_firing}``. ``built_with`` gives every parameter of a net built from a template
        with the value it was built with, where any now has another. ``template`` is left
        out when the net records none (a top-level net built by a factory); ``restore``
        then cannot rebuild it, but ``load_into`` can load it into a net built the same way.
        Each subnet is saved inside its subnet place's entry of the marking, and each net a
        token carries inside the token, so these must have been built through a template
        (``export_marking``). A save at any moment holds only landed work: a firing reserved or in flight has its tokens written where they were, and its
        counts are not yet landed or failed (``export_marking``); ``highest_firing`` counts its
        number among those given."""
        EncapsulatedNets.ensure_may_read(net, "saving it")
        refusals: list[_SaveRefusal] = []
        saved = NetJson._saved(net, (), refusals)
        NetJson._ensure_saved(refusals)
        return saved

    @staticmethod
    def _saved(net: Net, within: tuple[str, ...], refusals: list["_SaveRefusal"]) -> dict:
        """``save`` of ``net``, the subnet of the places ``within``, with why it cannot be
        saved, if it cannot, added to ``refusals``."""
        try:
            params = {name: JsonForm.param(value, net._param_unions.get(name)) for name, value in net.params.items()}
        except (TypeError, ValueError) as error:
            refusal = ValueError(f"a net parameter will not encode as JSON: {error}")
            refusal.__cause__ = error
            refusals.append(_SaveRefusal("params", within, refusal))
            return {}
        saved: dict = {}
        if net.template is not None:
            saved["template"] = net.template
        saved["marking"] = NetJson._marking(net, within, refusals)
        saved["params"] = params
        if net.template is not None:
            built_with = {name: JsonForm.param(value, net._param_unions.get(name)) for name, value in net._built_with.items()}
            if any(NetJson._text(net, name, params[name]) != NetJson._text(net, name, built_with[name]) for name in params):
                saved["built_with"] = built_with
        saved["switched_on"] = {t.name: t.name not in net.switched_off for t in net.transitions}
        saved["autonomous"] = {place.name: place.autonomous for place in net.places if NestedNets.holds_nets_in(place)}
        saved["counts"] = {
            name: {"landed": counts.landed, "failed": counts.failed}
            for name, counts in FiringCounts.by_transition(net).items() if counts.landed or counts.failed
        }
        saved["highest_firing"] = FiringIds.highest(net)
        return saved

    @staticmethod
    def load_into(net: Net, saved: dict) -> Net:
        """Load a saved form into ``net``: its marking (``import_marking``),
        parameters (every one the net declares and no other, decoded to its kind and
        refused when not of it, ``JsonForm._as_param``), the switch of every transition,
        whether the nets of each place that holds nets are autonomous and its counts (each must name a
        transition), its subnets' saved forms included. One that leaves out its marking, a
        parameter, a switch, a place that holds nets, a subnet place or a quantitative place's number is an ``IncompleteSaveError``,
        and so is a ``built_with`` that leaves out a parameter. One whose ``built_with``,
        or, where it gives none, ``params``, is not what ``net`` was built with is refused as a form saved from another template is, with a ``ValueError``. Checked at every
        depth before anything is changed, and refused with every reason, as ``import_marking``
        is; a part of the form that is malformed is a
        ``MalformedSaveError``. The net's next firing is numbered the larger of its own next number and
        one more than the form's ``highest_firing``, and so is each subnet's
        (``FiringIds.loaded``). Everything is set, at every depth, before anyone is told
        (``_carry_out``). Returns the net. A whole-state act,
        the program's, refused to a running transition function on a net it holds, and to
        everyone on a net inside an encapsulated net (``EncapsulatedNets.ensure_whole_state``)."""
        NetJson._load(net, saved)
        return net

    @staticmethod
    def _load(net: Net, saved: dict, restored: bool = False) -> None:
        """``load_into``, and with ``restored`` a restore's into the net built for it."""
        plan = NetJson._judged(net, saved, "loading a saved form", needed=NEEDED_KEYS)
        NetJson._carry_out(net, plan, restored)

    @staticmethod
    def _load_plan(net: Net, saved: Any, within: tuple[str, ...], found: "_Found") -> tuple:
        """A saved form, whose names ``net`` has, checked and decoded with nothing
        changed: ``(marking plan, params, switched_on, autonomous, counts, highest firing)``, the
        counts as each transition's landed and failed. What refuses it is added to ``found``."""
        act = NetJson._act(within)
        if not isinstance(saved, dict):
            found.add(found.tokens, within, MalformedSaveError(
                "a saved form", f"a saved net is an object with marking, params, switched_on, autonomous and counts, "
                f"not {type(saved).__name__}", act,
            ))
            return {}, {}, {}, {}, {}, 0
        template = saved.get("template")
        if template is not None and not isinstance(template, str):
            found.add(found.tokens, within, MalformedSaveError("template", "a saved net names the template that rebuilds it", act))
        given = saved.get("params", {})
        params: dict[str, Any] = {}
        if not isinstance(given, dict):
            found.add(found.params, within, MalformedSaveError("params", "params must be an object", act))
            given = {}
        fitting = True
        for name, value in given.items():
            params[name], unfit = NetJson._param(net, name, value, act)
            if unfit is not None:
                fitting = False
                found.add(found.params, within, unfit)
        if fitting:  # else what refuses one would be told of an arc that reads it too
            found.add(found.params, within, *NetParams.unfit_for_arcs(net, params, act))
        built_with = saved.get("built_with", {})
        if not isinstance(built_with, dict):
            found.add(found.params, within, MalformedSaveError("built_with", "built_with must be an object", act))
        else:
            for name, value in built_with.items():
                unfit = NetJson._built_otherwise(net, name, value, act)[1]
                if unfit is not None:
                    unfit._reason = f"{_IN_BUILT_WITH}{unfit._reason}"
                    unfit.args = (_Refusals.refused_words(act, unfit._reason),)
                    found.add(found.params, within, unfit)
        switched_on, counts = saved.get("switched_on", {}), saved.get("counts", {})
        said = "switched_on must be an object of transition name to boolean"
        if not isinstance(switched_on, dict):
            found.add(found.counts, within, MalformedSaveError("switched_on", said, act))
        else:
            for name, on in switched_on.items():
                if not isinstance(on, bool):
                    found.add(found.counts, within, MalformedSaveError("switched_on", f"{said}, not {JsonWords.of(on)} for {name!r}", act))
        autonomous = NetJson._autonomous_plan(saved.get("autonomous", {}), within, found)
        ended = NetJson._counts_plan(counts, within, found)
        highest = NetJson._highest_plan(saved, sum(map(sum, ended.values())), within, found)
        return NetJson._marking_plan(net, saved["marking"], within, found), params, switched_on, autonomous, ended, highest

    @staticmethod
    def _autonomous_plan(autonomous: Any, within: tuple[str, ...], found: "_Found") -> dict[str, bool]:
        """A saved form's ``autonomous``, whether each place's nets are. Each entry that is
        neither true nor false is added to ``found``."""
        said, act = "autonomous must be an object of place name to boolean", NetJson._act(within)
        if not isinstance(autonomous, dict):
            found.add(found.counts, within, MalformedSaveError("autonomous", said, act))
            return {}
        for name, given in autonomous.items():
            if not isinstance(given, bool):
                found.add(found.counts, within, MalformedSaveError("autonomous", f"{said}, not {JsonWords.of(given)} for {name!r}", act))
        return autonomous

    @staticmethod
    def _counts_plan(counts: Any, within: tuple[str, ...], found: "_Found") -> dict[str, tuple[int, int]]:
        """A saved form's ``counts``, each transition's landed and failed, whole numbers from
        0. Each entry that is not so is added to ``found``."""
        said, act = 'counts must be an object of transition name to {"landed": n, "failed": n}', NetJson._act(within)
        if not isinstance(counts, dict):
            found.add(found.counts, within, MalformedSaveError("counts", said, act))
            return {}
        plan: dict[str, tuple[int, int]] = {}
        for name, entry in counts.items():
            if not isinstance(entry, dict) or set(entry) != {"landed", "failed"} or not all(
                type(value) is int and value >= 0 for value in entry.values()
            ):
                found.add(found.counts, within, MalformedSaveError("counts", f"{said}, not {JsonWords.of(entry)} for {name!r}", act))
                continue
            plan[name] = (entry["landed"], entry["failed"])
        return plan

    @staticmethod
    def _highest_plan(saved: dict, ended: int, within: tuple[str, ...], found: "_Found") -> int:
        """The highest number the net of ``saved`` has given a firing: ``highest_firing``, a whole
        number no less than ``ended``, the firings its counts say landed or failed, each of which
        had one; or, where the form does not give it, ``ended``. One that is not so is added to ``found``."""
        act = NetJson._act(within)
        if "highest_firing" not in saved:
            return ended
        highest = saved["highest_firing"]
        if type(highest) is not int or highest < 0:
            found.add(found.counts, within, MalformedSaveError(
                "highest_firing", "highest_firing must be a whole number from 0, the highest number the saved net has given a "
                f"firing, not {JsonWords.of(highest)}", act,
            ))
            return ended
        if highest < ended:
            firings, each = ("firing", "which") if ended == 1 else ("firings", "each of which")
            found.add(found.counts, within, MalformedSaveError(
                "highest_firing", f"highest_firing is {highest}, less than the {ended} {firings} that counts says landed or "
                f"failed, {each} had a number of its own", act,
            ))
        return highest

    @staticmethod
    def restore(saved: dict) -> Net:
        """A net rebuilt from its saved form: by its template, handed what the saved net was
        built with, ``built_with``, or else its ``params`` (``Templates.build``), then
        loaded as ``load_into`` does, a new net with nothing to tell, refused as that is, and so where the
        template built it with other values than those. ``LookupError`` when the template is
        unknown or the form names none, told alone."""
        if not isinstance(saved, dict) or not isinstance(saved.get("template"), str):
            raise NoTemplateNamedError()
        built_with = NetJson._said_built_with(saved)
        net = Templates.build(saved["template"], built_with if isinstance(built_with, dict) else None)
        NetJson._load(net, saved, restored=True)
        return net

    @staticmethod
    def _forget_setup(net: Net) -> None:
        """A net just restored starts, as a freshly built net does, with nothing to
        tell: its version starts at zero and the nets around were told nothing of it, and
        so for every subnet (``NetEvents.tell_as_it_is``). The numbers of
        its firings are set with the rest (``_set``)."""
        net._version = 0
        net._told = {}
        for place in net.places:
            if isinstance(place, SubnetPlace):
                NetJson._forget_setup(place.subnet)

    @staticmethod
    def looks_saved(value: Any) -> bool:
        """Whether ``value`` is a saved form rather than a net's own fields
        (what ``Net`` validation uses to tell the two apart)."""
        return isinstance(value, dict) and "marking" in value and "places" not in value
