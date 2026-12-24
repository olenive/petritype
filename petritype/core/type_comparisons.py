from collections.abc import ItemsView, Iterable, Iterator, Mapping
from types import UnionType
from typing import (
    Annotated,
    Any,
    Literal,
    Optional,
    Tuple,
    Type,
    TypeAliasType,
    TypeVar,
    Union,
    get_args,
    get_origin,
)

from petritype.core.pass_on import PassOn
from petritype.core.results import Placement, Results
from petritype.core.shared import Shared


class CompareTypes:

    @staticmethod
    def between_value_and_type(value: Any, type_: Type) -> bool:
        """
        Strict type checking that treats int, float, and bool as distinct types.
        Unlike typeguard's check_type, this does NOT accept int as float,
        and unlike plain isinstance(), this does NOT accept bool as int. A
        ``Results`` or a ``Placement`` fits no type, ``Any`` included: it is never
        a token.
        """
        if isinstance(value, (Results, Placement)):
            return False
        if type_ is Any:
            return True

        # Handle None and type(None)
        if type_ is None or type_ is type(None):
            return value is None

        # Handle TypeAliasType (PEP 695 `type X = ...`)
        if isinstance(type_, TypeAliasType):
            return CompareTypes.between_value_and_type(value, type_.__value__)

        origin = get_origin(type_)

        # Handle Annotated[T, ...]
        if origin is Annotated:
            args = get_args(type_)
            if args:
                return CompareTypes.between_value_and_type(value, args[0])
            return False

        # Handle Literal[...] with strict type equality (bool != int, int != float)
        if origin is Literal:
            return any(
                type(value) is type(arg) and value == arg
                for arg in get_args(type_)
            )

        # Handle Union types (Union[A, B], Optional[A], A | B)
        if origin in (Union, UnionType):
            return any(
                CompareTypes.between_value_and_type(value, arg)
                for arg in get_args(type_)
            )

        # Handle parameterized generics (tuple, list, dict, set, frozenset,
        # Sequence, Mapping, Collection, Iterable, Callable, etc.)
        if origin is not None:
            if not isinstance(origin, type):
                return False

            if not isinstance(value, origin):
                return False

            args = get_args(type_)

            # What a Shared holds is judged by its outermost class alone, so the
            # check costs the same however large it is.
            if origin is Shared:
                return CompareTypes.outermost(value.value, args[0])

            # Check tuple types before `if not args` because tuple[()] has args == ()
            if origin is tuple:
                if type_ is Tuple:
                    return True
                if not args or args == ((),):
                    return len(value) == 0
                if len(args) == 2 and args[1] is Ellipsis:
                    inner_type = args[0]
                    return all(
                        CompareTypes.between_value_and_type(item, inner_type)
                        for item in value
                    )
                if len(args) != len(value):
                    return False
                return all(
                    CompareTypes.between_value_and_type(v, t)
                    for v, t in zip(value, args)
                )

            if not args:
                return True

            # Check type[T]
            if origin is type and len(args) == 1:
                target = args[0]
                if target is Any:
                    return True
                if isinstance(target, type):
                    if target is int and value is bool:
                        return False
                    return issubclass(value, target)
                if get_origin(target) in (Union, UnionType):
                    return any(
                        CompareTypes.between_value_and_type(value, type[a])
                        for a in get_args(target)
                    )
                return True

            # Check mapping types (dict, Mapping, MutableMapping, defaultdict, etc.)
            if issubclass(origin, Mapping):
                if len(args) == 2:
                    key_type, val_type = args
                    return all(
                        CompareTypes.between_value_and_type(k, key_type)
                        and CompareTypes.between_value_and_type(v, val_type)
                        for k, v in value.items()
                    )
                if len(args) == 1:
                    key_type = args[0]
                    return all(
                        CompareTypes.between_value_and_type(k, key_type)
                        for k in value
                    )
                return True

            # Check ItemsView[K, V]
            if issubclass(origin, ItemsView) and len(args) == 2:
                key_type, val_type = args
                return all(
                    CompareTypes.between_value_and_type(k, key_type)
                    and CompareTypes.between_value_and_type(v, val_type)
                    for k, v in value
                )

            # Check single-parameter iterables (list, set, frozenset, Sequence,
            # Collection, Iterable, deque, KeysView, ValuesView, etc.)
            if issubclass(origin, Iterable) and not issubclass(origin, Iterator) and len(args) == 1:
                # Do not consume one-shot iterators/generators
                if isinstance(value, Iterator):
                    return True
                inner_type = args[0]
                return all(
                    CompareTypes.between_value_and_type(item, inner_type)
                    for item in value
                )

            # Other parameterized generics (e.g. Callable[[int], str], Iterator[int],
            # Container[int], custom Generic[T]): origin check already passed.
            return True

        # Strict check: reject bool when int is expected (bool subclasses int in Python).
        if type_ is int and isinstance(value, bool):
            return False

        return isinstance(value, type_)

    @staticmethod
    def outermost(value: Any, type_: Any) -> bool:
        """Whether ``value`` fits ``type_`` judged by its outermost class alone, as
        ``between_value_and_type`` judges it but without looking at the members of a
        parameterised generic (``list[int]`` takes any list), so that the check costs
        the same however large ``value`` is. A type variable is judged by its bound,
        and an annotation that names no class, a forward reference say, takes any
        value."""
        if isinstance(type_, TypeAliasType):
            return CompareTypes.outermost(value, type_.__value__)
        if isinstance(type_, TypeVar):
            return type_.__bound__ is None or CompareTypes.outermost(value, type_.__bound__)
        supertype = getattr(type_, "__supertype__", None)  # a NewType
        if supertype is not None:
            return CompareTypes.outermost(value, supertype)
        origin = get_origin(type_)
        if origin is Annotated:
            return CompareTypes.outermost(value, get_args(type_)[0])
        if origin in (Union, UnionType):
            return any(CompareTypes.outermost(value, member) for member in get_args(type_))
        if origin is not None and origin is not Literal:
            return isinstance(origin, type) and isinstance(value, origin)
        if type_ is Any or type_ is None or origin is Literal or isinstance(type_, type):
            return CompareTypes.between_value_and_type(value, type_)
        return True

    @staticmethod
    def uncheckable_kind(type_: Any) -> Optional[str]:
        """``"NewType"``, ``"TypedDict"`` or ``"Protocol"`` where ``type_``, or the
        generic it subscripts (``P[int]``), is one Python refuses an instance check
        against: a ``NewType``, a ``TypedDict``, of typing or typing_extensions, or
        a ``Protocol`` not marked ``@runtime_checkable``; ``"type alias with type
        parameters"`` where it is a type alias given its arguments (``Box[int]`` of
        ``type Box[T] = list[T]``), of typing or typing_extensions, which the check
        cannot read through, or such an alias bare (``Box``), which leaves its
        parameters free; ``None`` otherwise."""
        if getattr(type_, "__supertype__", None) is not None:
            return "NewType"
        if CompareTypes._alias_given_arguments(type_) or (
            isinstance(type_, TypeAliasType) and type_.__type_params__
        ):
            return "type alias with type parameters"
        kind = get_origin(type_) or type_
        if not isinstance(kind, type):
            return None
        if issubclass(kind, dict) and hasattr(kind, "__required_keys__"):
            return "TypedDict"
        if getattr(kind, "_is_protocol", False) and not getattr(kind, "_is_runtime_protocol", False):
            return "Protocol"
        return None

    @staticmethod
    def uncheckable_part(type_: Any) -> Optional[Any]:
        """The first part of ``type_`` that ``between_value_and_type`` checks a
        value against and Python refuses to (``uncheckable_kind``), or ``None``.
        It looks where that check looks: through a type alias, ``Annotated`` and
        each arm of a union; at a subscripted generic's own class; at the members
        of a tuple, the keys and values of a mapping, the element of any other
        iterable that is not an iterator, ``T`` in ``type[T]``, and what a
        ``Shared`` holds as ``outermost`` judges it. The arguments of any other
        generic, ``Callable[...]``, an iterator or a class of one's own, are not
        checked, so not looked at."""
        if CompareTypes.uncheckable_kind(type_) is not None:
            return type_
        if isinstance(type_, TypeAliasType):
            return CompareTypes.uncheckable_part(type_.__value__)
        origin, args = get_origin(type_), get_args(type_)
        if origin is Annotated or origin in (Union, UnionType):
            parts: tuple[Any, ...] = args[:1] if origin is Annotated else args
        elif origin is None or origin is Literal or not isinstance(origin, type) or not args:
            return None
        elif origin is Shared:
            return CompareTypes._uncheckable_outermost(args[0])
        elif origin is tuple:
            parts = tuple(arg for arg in args if arg is not Ellipsis and arg != ())
        elif origin is type:
            targets = get_args(args[0]) if get_origin(args[0]) in (Union, UnionType) else args[:1]
            return next((target for target in targets if isinstance(target, type)
                         and CompareTypes.uncheckable_kind(target) is not None), None)
        elif issubclass(origin, Mapping) or (issubclass(origin, ItemsView) and len(args) == 2):
            parts = args
        elif issubclass(origin, Iterable) and not issubclass(origin, Iterator) and len(args) == 1:
            parts = args
        else:
            return None
        return next((found for part in parts if (found := CompareTypes.uncheckable_part(part)) is not None), None)

    @staticmethod
    def _alias_given_arguments(type_: Any) -> bool:
        """Whether ``type_`` is a type alias given its arguments, ``Box[int]`` of
        ``type Box[T] = list[T]``: the alias is its origin, which is no class and
        has type parameters, of typing or typing_extensions."""
        origin = get_origin(type_)
        return origin is not None and not isinstance(origin, type) and bool(getattr(origin, "__type_params__", ()))

    @staticmethod
    def _uncheckable_outermost(type_: Any) -> Optional[Any]:
        """``uncheckable_part`` for the check ``outermost`` makes: a ``NewType`` by
        the type it wraps, a parameterised generic by its own class alone, a type
        alias given its arguments refused, since its class cannot be read, and a bare
        one looked through, since its class can."""
        if isinstance(type_, TypeAliasType):
            return CompareTypes._uncheckable_outermost(type_.__value__)
        if isinstance(type_, TypeVar):
            return None if type_.__bound__ is None else CompareTypes._uncheckable_outermost(type_.__bound__)
        supertype = getattr(type_, "__supertype__", None)
        if supertype is not None:
            return CompareTypes._uncheckable_outermost(supertype)
        origin = get_origin(type_)
        if origin is Annotated:
            return CompareTypes._uncheckable_outermost(get_args(type_)[0])
        if origin in (Union, UnionType):
            return next((found for member in get_args(type_)
                         if (found := CompareTypes._uncheckable_outermost(member)) is not None), None)
        return type_ if CompareTypes.uncheckable_kind(type_) is not None else None

    @staticmethod
    def passed_on_types(annotation: Any) -> list[Any]:
        """Every ``T`` a transition function's return annotation passes on as
        ``PassOn[T]``, alone or inside lists, unions, ``Annotated`` and type
        aliases, ``Any`` for a bare ``PassOn``. A tuple is a token, so what it
        holds is never passed on."""
        if annotation is PassOn:
            return [Any]
        if isinstance(annotation, TypeAliasType):
            return CompareTypes.passed_on_types(annotation.__value__)
        origin, arguments = get_origin(annotation), get_args(annotation)
        if origin is Annotated:
            return CompareTypes.passed_on_types(arguments[0]) if arguments else []
        if origin is PassOn:
            return [arguments[0] if arguments else Any]
        if origin not in (list, Union, UnionType):
            return []
        return [kind for argument in arguments for kind in CompareTypes.passed_on_types(argument)]

    @staticmethod
    def passed_on_as_tokens(annotation: Any) -> Any:
        """A transition function's return annotation with ``PassOn[T]`` read as
        ``T``, a bare ``PassOn`` as ``Any``, inside lists, unions, ``Annotated`` and
        type aliases too, so that what the function passes on is checked against its
        places as a token of its type is. A tuple is a token, so a ``PassOn`` inside
        one is read as it is, and fits no place that takes ``T``."""
        if annotation is PassOn:
            return Any
        if isinstance(annotation, TypeAliasType):
            read = CompareTypes.passed_on_as_tokens(annotation.__value__)
            return annotation if read == annotation.__value__ else read
        origin, arguments = get_origin(annotation), get_args(annotation)
        if origin is Annotated and arguments:
            read = CompareTypes.passed_on_as_tokens(arguments[0])
            return annotation if read == arguments[0] else read
        if origin is PassOn:
            return arguments[0] if arguments else Any
        if not arguments or origin not in (list, Union, UnionType):
            return annotation
        read = tuple(CompareTypes.passed_on_as_tokens(argument) for argument in arguments)
        if read == arguments:
            return annotation
        if origin is list:
            return list[read[0]]
        return Union[read]

    @staticmethod
    def between_annotations(annotation1: Type, annotation2: Type) -> bool:
        """Whether two annotations name the same type: equal, either ``Any``, or so
        once a type alias or ``Annotated[...]`` on either side is looked through,
        an ``Annotated`` type by the type it wraps, since a transition function's
        annotations are read with ``Annotated`` stripped."""
        if annotation1 == annotation2:
            return True

        # Handle Any.
        if annotation1 is Any or annotation2 is Any:
            return True

        # Handle TypeAliasType.
        if isinstance(annotation1, TypeAliasType):
            return CompareTypes.between_annotations(annotation1.__value__, annotation2)
        if isinstance(annotation2, TypeAliasType):
            return CompareTypes.between_annotations(annotation1, annotation2.__value__)

        if get_origin(annotation1) is Annotated:
            return CompareTypes.between_annotations(get_args(annotation1)[0], annotation2)
        if get_origin(annotation2) is Annotated:
            return CompareTypes.between_annotations(annotation1, get_args(annotation2)[0])

        return False

    @staticmethod
    def between_annotations_where_one_maybe_in_list(
        *,
        annotation_not_in_list: Type,
        annotation_maybe_in_list: Type
    ) -> bool:
        """Compare a type annotation that is not in a list with one that may be in a list.

        For example, compare `int` with `list[int]` or `str` with `list[str]`.
        If both annotations are the same (e.g., `int` and `int`), return True.
        """
        origin = get_origin(annotation_maybe_in_list)
        args = get_args(annotation_maybe_in_list)

        if origin is list and len(args) == 1:
            inner_type = args[0]
            return CompareTypes.between_annotations(annotation_not_in_list, inner_type)

        return CompareTypes.between_annotations(annotation_not_in_list, annotation_maybe_in_list)
