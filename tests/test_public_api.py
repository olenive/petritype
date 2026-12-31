"""What ``import petritype`` gives: every name ``petritype.__all__`` lists, every
library name the README uses, and the library's errors, each a ``PetritypeError``
that keeps its standard-library base."""

import ast
import importlib
import re
import typing
from pathlib import Path

import petritype
from petritype import (
    AmountBeingReadError,
    BeingReadError,
    BelowMinimumError,
    BeyondReachError,
    CarrierBusyError,
    ClockNotSimulatedError,
    ControlValueError,
    DueFirstError,
    EncapsulatedNetError,
    FunctionStillRunningError,
    HeldByFiringError,
    InFlightError,
    IncompleteSaveError,
    KeptAnswerError,
    KeyFailedError,
    MalformedSaveError,
    NetHeldError,
    NetInTwoPlacesError,
    NoSuchTokenError,
    NotCarriedError,
    NotDueError,
    NotEnabledError,
    NotReservedError,
    OutrankedError,
    ParamNotSerializableError,
    ParamTypeMismatchError,
    PetritypeError,
    PlaceFullError,
    QuantitativePlaceError,
    ReachWithoutMostError,
    ReadOnlyError,
    RemovalBeyondReachError,
    RemovedAlreadyError,
    SubnetHeldError,
    SubnetInUseError,
    SubnetNotSavedError,
    ThreadUnavailableError,
    TimedOutError,
    DeadlinePassedError,
    TokensBeingReadError,
    TooFewTokensError,
    TooManyFiringsError,
    TypeMismatchError,
    TransitionFailedError,
    UndeclaredReachError,
    UnfitAmountError,
    UnknownTransitionError,
    WaitingForThreadError,
    WithinToleranceError,
    BeforeNowError,
    BuiltOtherwiseError,
    NoTemplateNamedError,
    NotSerializableError,
    NothingDueError,
    ParamBreaksLimitsError,
    UnknownPlaceError,
)
from petritype import decorator, runtime
from petritype.core import net_components


def test_top_level_public_api_exports():
    for name in petritype.__all__:
        assert hasattr(petritype, name), f"petritype.__all__ lists missing symbol {name!r}"
    assert petritype.Net is net_components.Net
    assert petritype.Runner is runtime.Runner
    assert petritype.petri_net is decorator.petri_net


# Each of the library's errors, with the standard-library base it keeps.
ERROR_BASES: dict[type[Exception], type[Exception]] = {
    ClockNotSimulatedError: RuntimeError,
    ControlValueError: ValueError,
    DueFirstError: RuntimeError,
    EncapsulatedNetError: ValueError,
    UndeclaredReachError: ValueError,
    BeyondReachError: ValueError,
    RemovalBeyondReachError: ValueError,
    RemovedAlreadyError: ValueError,
    FunctionStillRunningError: RuntimeError,
    IncompleteSaveError: KeyError,
    KeptAnswerError: AssertionError,
    KeyFailedError: ValueError,
    MalformedSaveError: TypeError,
    ThreadUnavailableError: RuntimeError,
    HeldByFiringError: ValueError,
    BeingReadError: HeldByFiringError,
    InFlightError: HeldByFiringError,
    NetInTwoPlacesError: ValueError,
    NoSuchTokenError: KeyError,
    ParamNotSerializableError: ValueError,
    ParamTypeMismatchError: TypeError,
    ReachWithoutMostError: ValueError,
    TooFewTokensError: ValueError,
    TypeMismatchError: TypeError,
    OutrankedError: ValueError,
    UnknownTransitionError: LookupError,
    NetHeldError: RuntimeError,
    NotCarriedError: RuntimeError,
    NotDueError: ValueError,
    NotEnabledError: ValueError,
    PlaceFullError: ValueError,
    BelowMinimumError: ValueError,
    QuantitativePlaceError: ValueError,
    AmountBeingReadError: ValueError,
    UnfitAmountError: ValueError,
    WithinToleranceError: ValueError,
    NotReservedError: LookupError,
    TokensBeingReadError: ValueError,
    SubnetInUseError: ValueError,
    CarrierBusyError: ValueError,
    WaitingForThreadError: RuntimeError,
    ReadOnlyError: RuntimeError,
    SubnetHeldError: RuntimeError,
    SubnetNotSavedError: TypeError,
    TimedOutError: TimeoutError,
    DeadlinePassedError: TimeoutError,
    TooManyFiringsError: RuntimeError,
    TransitionFailedError: RuntimeError,
    BeforeNowError: ValueError,
    BuiltOtherwiseError: ValueError,
    NoTemplateNamedError: LookupError,
    NotSerializableError: TypeError,
    NothingDueError: ValueError,
    ParamBreaksLimitsError: ValueError,
    UnknownPlaceError: KeyError,
}


def test_petritype_error_hierarchy_preserves_stdlib_bases():
    for error, base in ERROR_BASES.items():
        assert issubclass(error, PetritypeError), f"{error.__name__} is not a PetritypeError"
        assert issubclass(error, base), f"{error.__name__} has lost its {base.__name__} base"
    for error in (TypeMismatchError, ParamTypeMismatchError, MalformedSaveError):
        assert issubclass(error, ValueError), f"{error.__name__} is a ValueError too"


def test_every_error_the_library_defines_is_in_the_table_and_exported():
    """A new error joins ``ERROR_BASES``, so its bases are checked, and ``petritype.__all__``."""
    defined = {value for value in library_names().values() if isinstance(value, type) and issubclass(value, Exception)}
    unlisted = sorted(error.__name__ for error in defined - {PetritypeError} - set(ERROR_BASES))
    assert not unlisted, f"add these errors to ERROR_BASES with their standard-library base: {unlisted}"
    gone = sorted(error.__name__ for error in set(ERROR_BASES) - defined)
    assert not gone, f"ERROR_BASES lists errors the library's modules no longer define: {gone}"
    hidden = sorted(error.__name__ for error in defined if error.__name__ not in petritype.__all__)
    assert not hidden, f"`from petritype import ...` does not give these errors: {hidden}"


# The modules a base install can import, whose public names the README may use. The
# plotting modules and the marimo controls need an extra, and the protocol runner is
# a process, not an API: their names stay where they are.
LIBRARY_MODULES = (
    "petritype.runtime",
    "petritype.decorator",
    "petritype.core.net_components",
    "petritype.core.firings",
    "petritype.core.keys",
    "petritype.core.events",
    "petritype.core.timings",
    "petritype.core.pass_on",
    "petritype.core.serialisation",
    "petritype.core.shared",
    "petritype.core.type_comparisons",
)
README = Path(__file__).resolve().parent.parent / "README.md"
USER_CODE = Path(__file__).resolve().parent / "typecheck" / "user_code.py"


def library_names() -> dict[str, object]:
    """Every public name one of the library's modules defines, with its object."""
    names: dict[str, object] = {}
    for module_name in LIBRARY_MODULES:
        module = importlib.import_module(module_name)
        for name, value in vars(module).items():
            if not name.startswith("_") and getattr(value, "__module__", None) == module_name:
                names.setdefault(name, value)
    return names


def names_the_readme_uses() -> set[str]:
    """The identifiers in the README's Python blocks and in its backticks (the
    first part of a dotted one, ``NestedNets.put`` giving ``NestedNets``)."""
    text = README.read_text()
    in_code = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", "\n".join(re.findall(r"```python[^\n]*\n(.*?)```", text, flags=re.S)))
    in_ticks = [ticked.split(".")[0] for ticked in re.findall(r"`([A-Za-z_][A-Za-z0-9_.]*)", text)]
    return set(in_code) | set(in_ticks)


def test_every_library_name_the_readme_uses_comes_from_the_top_level():
    library = library_names()
    used = sorted(name for name in names_the_readme_uses() if name in library)
    assert len(used) > 40, "the README's names were not found: has its layout changed?"
    missing = [name for name in used if name not in petritype.__all__]
    assert not missing, f"the README uses these, which `from petritype import ...` does not give: {missing}"
    for name in used:
        assert getattr(petritype, name) is library[name], f"petritype.{name} is not the library's own {name}"


def test_every_public_name_the_readme_uses_is_in_the_type_checked_user_code():
    """A type checker is shown a use of each public name the README uses, and of each
    member it names of one, ``NestedNets.put`` say."""
    tree = ast.parse(USER_CODE.read_text())
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    members = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    text = README.read_text()
    missing = sorted(name for name in names_the_readme_uses() if name in petritype.__all__ and name not in names)
    assert not missing, f"tests/typecheck/user_code.py uses none of these, which the README does: {missing}"
    dotted = {(name, member) for name, member in re.findall(r"\b([A-Z]\w*)\.([a-z]\w*)", text) if name in petritype.__all__}
    assert len(dotted) > 40, "the README's members were not found: has its layout changed?"
    missing = sorted(f"{name}.{member}" for name, member in dotted if member not in members)
    assert not missing, f"tests/typecheck/user_code.py uses none of these, which the README does: {missing}"


def test_the_readme_imports_library_names_from_the_top_level():
    """A README example imports from ``petritype`` itself; only the plotting modules,
    which need the ``viz`` extra, are imported by their own path."""
    deep = [
        line for line in re.findall(r"^from (petritype\.[\w.]+) import", README.read_text(), flags=re.M)
        if not line.startswith("petritype.plotting")
    ]
    assert not deep, f"README examples import from {sorted(set(deep))}; import those names from `petritype`"


def test_the_firings_a_net_lists_are_of_types_the_top_level_gives():
    """What ``NetOperations`` answers of a net's firings, reserved, in flight and
    between tries, is a tuple of a type ``petritype.__all__`` lists."""
    for listed in ("firings_reserved", "firings_in_flight", "firings_between_tries"):
        hints = typing.get_type_hints(getattr(petritype.NetOperations, listed), vars(net_components))
        of, _ = typing.get_args(hints["return"])
        assert of.__name__ in petritype.__all__, f"NetOperations.{listed} answers {of.__name__}, which is not exported"
        assert getattr(petritype, of.__name__) is of


def test_the_data_structures_hold_no_unused_alias():
    """``data_structures`` holds no ``KwArgs``, an alias nothing uses."""
    from petritype.core import data_structures

    assert not hasattr(data_structures, "KwArgs")
