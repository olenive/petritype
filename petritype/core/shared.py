"""``Shared``: a value a token holds that a transition function is handed as
itself, never copied, for data too large to copy at every firing, such as a data
frame or a trained model, and for a value that cannot be copied, such as a lock or
a client. ``Copies`` judges it frozen, as an object and as a field's annotation."""

from typing import Any, NoReturn, final, get_args

from pydantic import GetCoreSchemaHandler
from pydantic.errors import PydanticSchemaGenerationError
from pydantic_core import core_schema

from petritype.core.type_names import TypeNames


@final
class Shared[T]:
    """One value, read as ``value``, that a token holds and that is never copied: a
    transition function is handed it as itself, and a copy of a ``Shared``, shallow
    or deep, is the ``Shared`` itself::

        class Batch(BaseModel, frozen=True):
            name: str
            frame: Shared[pd.DataFrame]

    A ``Shared`` counts as frozen (``Copies``), and so does a field annotated
    ``Shared[...]``, so a frozen ``Batch`` is handed over as itself; a token that is
    not frozen is copied, and the copy shares its shared fields with the original.
    The ``Shared`` itself cannot be changed: ``value`` is never rebound, it takes no
    other attribute, and it cannot be subclassed.

    What it holds can be changed, and the library cannot stop a transition function
    doing so: that a function leaves it unchanged is the designer's word, and
    changing it is bad practice and at the designer's own risk. A failed firing
    puts the token back with its shared value as the function left it.

    Two are equal when they hold the very same object, and hash by it, so comparing
    two tokens never compares what they share. The ``repr`` names the class of what
    it holds and where it is, and never shows the value.

    A place of ``Shared[T]`` takes a ``Shared`` whose value is of ``T``'s class,
    judged by the outermost class alone (``CompareTypes.outermost``), so the check
    costs the same however large the value.

    As a field of a pydantic model it needs no ``arbitrary_types_allowed``. A
    ``Shared`` is taken as it is when what it holds is of the parameter's class,
    judged the same way; it is never copied or converted. Any
    other value is validated as the parameter, where pydantic can, else checked as a
    ``Shared``'s value is, and wrapped, so a token can be built from JSON. It dumps
    as what it holds. A value pydantic has no schema for has no JSON form, so a
    model with such a field has none either, and the protocol runner refuses an
    ``inject`` at its place with ``not_serializable``.
    """

    __slots__ = ("_value",)

    def __init__(self, value: T) -> None:
        object.__setattr__(self, "_value", value)

    @property
    def value(self) -> T:
        """What the ``Shared`` holds."""
        return self._value  # pyright: ignore[reportAttributeAccessIssue]

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        raise AttributeError(f"a Shared cannot be changed, so {name!r} cannot be set: make a new Shared instead")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(f"a Shared cannot be changed, so {name!r} cannot be deleted")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        raise TypeError("Shared cannot be subclassed: a subclass could hold more than its one value")

    def __copy__(self) -> "Shared[T]":
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> "Shared[T]":
        return self

    def __reduce__(self) -> tuple[Any, ...]:
        return (Shared, (self.value,))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Shared):
            return NotImplemented
        return self.value is other.value

    def __hash__(self) -> int:
        return hash(id(self.value))

    def __repr__(self) -> str:
        return f"Shared(<{type(self.value).__qualname__} at {id(self.value):#x}>)"

    @classmethod
    def __get_pydantic_core_schema__(cls, source: Any, handler: GetCoreSchemaHandler) -> core_schema.CoreSchema:
        """The schema of ``Shared[parameter]``, or of a bare ``Shared``, whose
        parameter is ``Any`` (see the class)."""
        from petritype.core.type_comparisons import CompareTypes  # the module imports this one

        arguments = get_args(source)
        parameter = arguments[0] if arguments else Any

        def check(value: Any) -> Any:
            """``value`` when it is of the parameter's outermost class."""
            if not CompareTypes.outermost(value, parameter):
                name = TypeNames.of(parameter)
                raise ValueError(f"Shared[{name}] holds {name}, not {TypeNames.of(type(value))}")
            return value

        try:
            inner = handler.generate_schema(parameter)
        except PydanticSchemaGenerationError:
            inner = core_schema.no_info_plain_validator_function(check)

        def validate(value: Any, inner_validate: core_schema.ValidatorFunctionWrapHandler) -> Shared[Any]:
            if isinstance(value, Shared):
                check(value.value)
                return value
            return Shared(inner_validate(value))

        return core_schema.no_info_wrap_validator_function(
            validate, inner,
            serialization=core_schema.plain_serializer_function_ser_schema(Shared._held, return_schema=inner),
        )

    @staticmethod
    def _held(shared: "Shared[Any]") -> Any:
        """What ``shared`` holds, for pydantic to dump."""
        return shared.value
