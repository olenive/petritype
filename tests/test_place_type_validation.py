"""Unit tests pinning which values Place accepts as a place *type*.

``Place.validate_type_field`` decides what may serve as a place's type.
It must accept anything usable as a type annotation — plain classes,
parameterised generics and unions in both spellings, and type aliases without
type parameters — and reject non-type values (strings, ints, instances), a class
Python refuses an instance check against (a TypedDict, a Protocol not runtime
checkable) and a type alias with type parameters, which the check cannot read.

The check was rewritten from ``isinstance`` tests against
typing's private ``_GenericAlias`` / ``_UnionGenericAlias`` (deprecated, removed
in Python 3.17) to the public ``typing.get_origin``: every subscripted generic
or union has a non-None origin, a plain class has origin None but is a ``type``,
and a bare PEP 695 alias has origin None so keeps its own ``isinstance`` branch.

That rewrite is a deliberate, documented *broadening*, pinned by
``TestBareUnsubscriptedAliasesNowAccepted``: bare unsubscripted ``typing.List`` /
``Dict`` / ``Callable`` were rejected by the old chain (they are
``_SpecialGenericAlias``, a sibling of ``_GenericAlias``, not a subclass) but
have a non-None origin, so they are now accepted. These aliases are deprecated
since Python 3.9 in favour of ``list`` / ``dict``; accepting an unparameterised
one as a place type is harmless. Nothing that was accepted before is now
rejected — the only behaviour change is this broadening.
"""

from typing import (
    Any,
    Annotated,
    Callable,
    Dict,
    Generic,
    List,
    Literal,
    NewType,
    Optional,
    Protocol,
    Tuple,
    TypedDict,
    TypeAliasType,
    TypeVar,
    Union,
    runtime_checkable,
)
import collections.abc as abc

from pydantic import BaseModel
import pytest
import typing_extensions

from petritype import Shared
from petritype.core.net_components import Place


# PEP 695 aliases (module scope: the `type` statement is not valid inside a call).
type IntAlias = int
type IntsAlias = list[int]
type ListAlias[T] = list[T]
type OptionalAlias[T] = T | None
type SwapAlias[A, B] = dict[B, A]


def _place_with_type(place_type):
    return Place(name="P", type=place_type)


class TestAcceptedPlaceTypes:
    """Every form usable as a type annotation must be a valid place type."""

    @pytest.mark.parametrize("place_type", [
        int, str, object, bytes,  # plain classes
        list[int], dict[str, int], tuple[int, ...],  # builtin subscripted generics
        List[int], Dict[str, int], Tuple[int],  # typing subscripted generics
        Callable[[int], str],  # parametrised callable
        abc.Sequence[int],  # subscripted ABC
        Literal[1, 2],  # special form with an origin
        Annotated[int, "meta"],  # annotated
    ])
    def test_accepted(self, place_type):
        assert _place_with_type(place_type).type is place_type

    def test_any_is_accepted(self):
        # Any is a class on modern Python, so it lands on the isinstance(type) branch.
        assert _place_with_type(Any).type is Any


class TestUnionSpellingsBothAccepted:
    """Both union spellings validate as place types.

    On Python 3.14 the two union object types were unified, so a single old
    isinstance(_UnionGenericAlias) check happened to catch both — but nothing
    pinned it. get_origin(...) is non-None for either spelling; these tests keep
    both wired so a future divergence is caught.
    """

    def test_typing_union(self):
        assert _place_with_type(Union[int, str]).type == Union[int, str]

    def test_pep604_union(self):
        assert _place_with_type(int | str).type == (int | str)

    def test_optional(self):
        assert _place_with_type(Optional[int]).type == Optional[int]


class TestPep695AliasesAccepted:
    """PEP 695 `type X = ...` aliases have no origin, so keep a dedicated branch."""

    def test_plain_alias(self):
        assert _place_with_type(IntAlias).type is IntAlias

    @pytest.mark.parametrize("alias", [
        IntsAlias, TypeAliasType("FunctionalInts", list[int]), TypeAliasType("Again", IntsAlias),
    ], ids=["type statement", "TypeAliasType", "an alias of an alias"])
    def test_an_alias_without_type_parameters_is_read_through(self, alias):
        place = Place(name="P", type=alias, tokens=[[1, 2]])
        assert place.type is alias and place.tokens == [[1, 2]]
        with pytest.raises(TypeError, match="Expected token to be of type"):
            Place(name="P", type=alias, tokens=[["a"]])


class TestBareUnsubscriptedAliasesNowAccepted:
    """The deliberate broadening: bare typing.List / Dict / Callable.

    The old private-class chain rejected these (they are _SpecialGenericAlias,
    a sibling of _GenericAlias, not a subclass); get_origin gives them a
    non-None origin, so the new check accepts them. Pinned so the broadening is
    intentional and visible, not an accident to be silently undone.
    """

    @pytest.mark.parametrize("place_type", [List, Dict, Callable])
    def test_bare_alias_accepted(self, place_type):
        assert _place_with_type(place_type).type is place_type


class TestRejectedPlaceTypes:
    """Non-type values must still be rejected at construction."""

    @pytest.mark.parametrize("bad", [
        "int",  # a string, not a type
        42,  # an int instance
        3.14,  # a float instance
        [int, str],  # a list of types is not itself a type
        (int,),  # a tuple is not a type
        {"a": int},  # a dict is not a type
        object(),  # an instance
    ])
    def test_rejected(self, bad):
        with pytest.raises(ValueError):
            _place_with_type(bad)

    def test_lambda_rejected(self):
        with pytest.raises(ValueError):
            _place_with_type(lambda x: x)

    def test_none_rejected(self):
        # type=None takes the explicit NotImplementedError branch, not the ValueError one.
        with pytest.raises((ValueError, NotImplementedError)):
            _place_with_type(None)


T = TypeVar("T")
Small = NewType("Small", int)


class Point(TypedDict):
    x: int


class ExtendedPoint(typing_extensions.TypedDict):
    x: int


class GenericPoint(TypedDict, Generic[T]):
    x: T


class Measured(Protocol):
    def size(self) -> int: ...


class ExtendedMeasured(typing_extensions.Protocol):
    def size(self) -> int: ...


class GenericMeasured(Protocol[T]):
    def get(self) -> T: ...


@runtime_checkable
class CheckedMeasured(Protocol):
    def size(self) -> int: ...


@runtime_checkable
class CheckedGeneric(Protocol[T]):
    def get(self) -> T: ...


class Box(Measured):
    def size(self) -> int:
        return 1


class Holder(Generic[T]):
    pass


class Getter:
    def get(self) -> int:
        return 1


class Model(BaseModel):
    x: int


type SmallAlias = Small
type PointAlias = Point
type MeasuredAlias = Measured
ALIASES: dict[Any, Any] = {Small: SmallAlias, Point: PointAlias, Measured: MeasuredAlias}

CHECKED = "every token is checked against its place's type, and Python refuses an instance check"
# Each kind: the part, how the message names its kind, and what it says to do.
KINDS = [
    pytest.param(Small, "a NewType", "against a NewType. Use its supertype, int", id="NewType"),
    pytest.param(Point, "a TypedDict", "against a TypedDict. Use a pydantic model or a dataclass", id="TypedDict"),
    pytest.param(Measured, "a Protocol not marked @runtime_checkable",
                 "against such a Protocol. Mark Measured @runtime_checkable", id="Protocol"),
]
# Every wrapper the token check looks through, and so the refusal too.
WRAPPERS = [
    pytest.param(lambda x: x, id="alone"),
    pytest.param(lambda x: ALIASES[x], id="a type alias"),
    pytest.param(lambda x: Annotated[x, "m"], id="Annotated"),
    pytest.param(lambda x: Optional[x], id="Optional"),
    pytest.param(lambda x: Union[int, x], id="a union"),
    pytest.param(lambda x: list[x], id="a list"),
    pytest.param(lambda x: dict[str, x], id="a dict's values"),
    pytest.param(lambda x: Dict[x, int], id="a dict's keys"),
    pytest.param(lambda x: tuple[x, ...], id="a tuple of any length"),
    pytest.param(lambda x: tuple[int, x], id="a tuple"),
    pytest.param(lambda x: abc.Sequence[x], id="a Sequence"),
    pytest.param(lambda x: dict[str, list[Optional[x]]], id="deeper"),
]


def _spelt(type_: Any) -> str:
    return type_.__name__ if isinstance(type_, type) else str(type_)


def _refusal(place_type: Any) -> str:
    with pytest.raises(ValueError) as refusal:
        _place_with_type(place_type)
    return str(refusal.value)


class TestTypesWhoseValuesCannotBeChecked:
    """Every token is checked against its place's type, and Python refuses an
    instance check against a NewType, a TypedDict or a Protocol not marked
    ``@runtime_checkable``, so a place whose type holds one where the check looks
    is refused as it is built (``CompareTypes.uncheckable_part``)."""

    @pytest.mark.parametrize("wrap", WRAPPERS)
    @pytest.mark.parametrize("part, kind, remedy", KINDS)
    def test_a_place_whose_type_holds_one_is_refused(self, part, kind, remedy, wrap):
        place_type = wrap(part)
        held = "" if place_type is part else f", which holds {_spelt(part)}"
        assert (
            f"Place 'P' has type {_spelt(place_type)}{held}, {kind}: {CHECKED} {remedy}"
        ) in _refusal(place_type)

    @pytest.mark.parametrize("wrap", [
        pytest.param(lambda x: Shared[x], id="what a Shared holds"), pytest.param(lambda x: type[x], id="type[T]"),
    ])
    @pytest.mark.parametrize("part, kind", [(Point, "a TypedDict"), (Measured, "a Protocol not marked")])
    def test_a_class_is_checked_inside_a_shared_and_type_too(self, part, kind, wrap):
        assert f"which holds {part.__name__}, {kind}" in _refusal(wrap(part))

    @pytest.mark.parametrize("place_type, part, kind, remedy", [
        (GenericPoint[int], GenericPoint[int], "a TypedDict", "against a TypedDict. Use a pydantic model or a dataclass"),
        (GenericMeasured[int], GenericMeasured[int], "a Protocol not marked @runtime_checkable",
         "against such a Protocol. Mark GenericMeasured @runtime_checkable"),
        (list[GenericMeasured[int]], GenericMeasured[int], "a Protocol not marked @runtime_checkable",
         "against such a Protocol. Mark GenericMeasured @runtime_checkable"),
    ], ids=["a generic TypedDict", "a generic Protocol", "a generic Protocol in a list"])
    def test_a_subscripted_generic_typed_dict_or_protocol_is_refused(self, place_type, part, kind, remedy):
        held = "" if place_type is part else f", which holds {_spelt(part)}"
        assert (
            f"Place 'P' has type {_spelt(place_type)}{held}, {kind}: {CHECKED} {remedy}"
        ) in _refusal(place_type)

    @pytest.mark.parametrize("place_type", [ExtendedPoint, ExtendedMeasured], ids=["TypedDict", "Protocol"])
    def test_one_of_typing_extensions_is_refused_too(self, place_type):
        assert f"Place 'P' has type {place_type.__name__}, a " in _refusal(place_type)

    @pytest.mark.parametrize("place_type, token", [
        (CheckedMeasured, Box()), (Optional[CheckedMeasured], Box()), (CheckedGeneric[int], Getter()),
        (Box, Box()), (dict, {"x": 1}), (Model, Model(x=1)), (list[Model], [Model(x=1)]),
        (Holder[Point], Holder()), (Holder[Small], Holder()), (Callable[[Point], Small], len),
        (Callable[[Measured], int], len), (abc.Iterator[Point], iter([])), (Shared[Small], Shared(1)),
        (type[Small], int), (Shared[list[Point]], Shared([])),
    ], ids=[
        "a runtime checkable Protocol", "an optional one", "a runtime checkable generic Protocol",
        "a class that implements a Protocol", "a dict", "a pydantic model", "a list of them",
        "a generic class of ones own of a TypedDict", "of a NewType", "Callable of a TypedDict and a NewType",
        "Callable of a Protocol", "an iterator of a TypedDict", "a Shared of a NewType", "type of a NewType",
        "a Shared of a list of a TypedDict",
    ])
    def test_a_type_whose_values_are_checked_is_accepted(self, place_type, token):
        """Where the token check does not look at a part, or looks through it, as
        it does through a NewType for what a ``Shared`` holds, the place stands."""
        place = Place(name="P", type=place_type, tokens=[token])
        assert place.type is place_type and len(place.tokens) == 1


FunctionalList = TypeAliasType("FunctionalList", list[T], type_params=(T,))
ExtensionsList = typing_extensions.TypeAliasType("ExtensionsList", list[T], type_params=(T,))
ALIAS_REFUSED = (
    "a type alias with type parameters: every token is checked against its place's type, and the check reads "
    "through a type alias only when it has no type parameters. Write out the type it stands for, its parameters given"
)


class TestAnAliasWithTypeParametersIsRefused:
    """Subscripting a type alias puts nothing in place of its parameters, so the
    token check cannot read ``ListAlias[int]`` and no token fitted such a place; a
    bare ``ListAlias`` leaves its parameter free, so every check raised. Either is
    refused as the place is built, wherever the check looks, on every Python
    version, of typing and of typing_extensions alike."""

    @pytest.mark.parametrize("place_type, said", [
        (ListAlias, "ListAlias"), (ListAlias[int], "ListAlias[int]"), (OptionalAlias[int], "OptionalAlias[int]"),
        (SwapAlias[int, str], "SwapAlias[int, str]"), (FunctionalList[int], "FunctionalList[int]"),
        (ExtensionsList[int], "ExtensionsList[int]"),
    ], ids=["bare", "given its argument", "a union", "two parameters", "TypeAliasType", "typing_extensions"])
    def test_an_alias_with_type_parameters_is_refused(self, place_type, said):
        assert f"Place 'P' has type {said}, {ALIAS_REFUSED}" in _refusal(place_type)

    @pytest.mark.parametrize("place_type", [
        list[ListAlias[int]], Optional[ListAlias[int]], dict[str, ListAlias[int]], tuple[int, ListAlias[int]],
        Shared[ListAlias[int]], list[ListAlias],
    ], ids=["a list", "Optional", "a dict's values", "a tuple", "what a Shared holds", "bare in a list"])
    def test_one_where_the_check_looks_is_refused_too(self, place_type):
        assert f", which holds ListAlias{'' if place_type == list[ListAlias] else '[int]'}, {ALIAS_REFUSED}" in (
            _refusal(place_type)
        )

    def test_a_bare_one_in_a_shared_is_read_through_since_only_its_class_is_checked(self):
        place = Place(name="P", type=Shared[ListAlias], tokens=[Shared([1])])
        assert len(place.tokens) == 1
