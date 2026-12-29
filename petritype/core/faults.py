"""Every fault of what is being built, told at once.

A place, an arc, a transition, a net or a topology that is refused as it is built tells
every fault it has in one error: the first is told as it is told alone, and is the error's
kind, and the others follow it, each after ``; also, ``, as the reasons of a refused write
do. The faults come in the order of the declaration (``Fault.at``). A fault that follows
from another is left out, since mending that one mends it (``Fault.of``)."""

from collections.abc import Callable, Collection, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
import functools
from typing import Any, NoReturn, Optional

from pydantic import BaseModel, ValidationError

# Where a fault comes in the declaration: compared as tuples are.
At = tuple[int, ...]


class OfArc(IntEnum):
    """What of one arc is wrong, in the order its faults are told, last in their ``Fault.at``."""

    NAME = 0
    PLACE = 1
    NUMBER = 2  # how many tokens, or how much: its limits, a batch, its place's limits and the arc it follows
    WHICH = 3  # which tokens: its filter
    CANCELS_RESERVED = 4
    REACH = 5
    SHARED = 6  # what it shares with another arc on its place
    FUNCTION = 7  # what a function gives it or asks of it

    @staticmethod
    def of_fields(fields: Iterable[str]) -> "OfArc":
        """What ``fields`` of an arc declare, the first of them in this order: its number, where none is of another."""
        parts = {
            "name": OfArc.NAME, "place": OfArc.PLACE, "passes_on": OfArc.WHICH, "filter": OfArc.WHICH,
            "cancels_reserved": OfArc.CANCELS_RESERVED, "reaches": OfArc.REACH, "chosen_by": OfArc.FUNCTION,
        }
        return min((parts.get(field, OfArc.NUMBER) for field in fields), default=OfArc.NUMBER)


@dataclass(frozen=True)
class Fault:
    """One fault. ``at`` is where it comes in the declaration. ``about`` names what is refused
    for itself, a field or a part of the declaration, and ``of`` what the fault rests on: it
    is left out where one of those is itself at fault. ``refused`` is pydantic's own refusal
    of a field, raised as it is where the fault is alone. Of more than three faults of one
    ``kind``, the tokens a place cannot hold say, the words tell three and how many more.
    ``unnamed``: the words are pydantic's, which name the field and not the part it is of."""

    error: Exception
    at: At = ()
    about: Optional[Hashable] = None
    of: frozenset[Hashable] = frozenset()
    refused: Optional[ValidationError] = None
    kind: Optional[Hashable] = None
    unnamed: bool = False


class FaultsFound(ValueError):
    """Several faults of one field, or one that pydantic would not gather, a ``TypeError`` say,
    on their way through pydantic to the function that tells them (``Faults.building``). It
    reaches no caller."""

    def __init__(self, faults: Sequence[Fault]) -> None:
        super().__init__("; also, ".join(str(fault.error) for fault in faults))
        self.faults = tuple(faults)


@dataclass
class ValidatedAgain:
    """What pydantic is handed as its context where ``part``, made already, has its fields
    validated again (``Faults.of_a_part``): the faults found, each apart, go to ``faults``."""

    part: Any
    faults: list[Fault] = field(default_factory=list)


class Faults:
    """Functions over the faults of what is being built."""

    @staticmethod
    def met(
        check: Callable[..., Any], *args: Any, at: At = (), about: Optional[Hashable] = None, of: Iterable[Hashable] = (),
    ) -> list[Fault]:
        """The fault ``check``, called with ``args``, raises, as a list of one, or none."""
        try:
            check(*args)
        except (TypeError, ValueError) as error:
            return [Fault(error, at, about, frozenset(of))]
        return []

    @staticmethod
    def of_a_field[T](check: Callable[..., T], *args: Any) -> T:
        """What ``check`` makes of a field, called with ``args``, its ``TypeError`` gathered with
        what else is refused, where pydantic would let it end the build alone."""
        try:
            return check(*args)
        except TypeError as error:
            raise FaultsFound([Fault(error)]) from None

    @staticmethod
    def gather(found: list[Fault], faults: Iterable[Fault], at: At) -> None:
        """Add ``faults`` to ``found``. What a function or a type of the designer raises as it is
        looked at is a fault too, ``at`` this place, and ends what is looked for there."""
        try:
            for fault in faults:
                found.append(fault)
        except Exception as error:
            found.append(Fault(error, at))

    @staticmethod
    def told(faults: Iterable[Fault]) -> list[Fault]:
        """``faults`` in the order of the declaration, those at one place in the order found,
        each once, without any that follows from another."""
        found = list(faults)
        wrong = {fault.about for fault in found if fault.about is not None}
        once: dict[Any, Fault] = {}
        for fault in sorted((fault for fault in found if fault.of.isdisjoint(wrong)), key=lambda fault: fault.at):
            once.setdefault((type(fault.error), str(fault.error)) if fault.kind is None else id(fault), fault)
        return list(once.values())

    @staticmethod
    def as_one(faults: Sequence[Fault]) -> Exception:
        """The error that tells ``faults``, at least one, in the order given: the first itself
        where it is alone or keeps other reasons (``PetritypeError.also``), else one of its
        type with the words of all."""
        from petritype.core.net_components import PetritypeError, _Refusals  # the module imports this one
        first = faults[0].error
        if len(faults) == 1:
            return first
        kinds = tuple(position if fault.kind is None else fault.kind for position, fault in enumerate(faults))
        if isinstance(first, PetritypeError):
            # One that tells others already keeps them before these.
            own = first._told_as or (kinds[0], *((0, position) for position in range(len(first.also))))
            first.also, first._told_as = (*first.also, *(fault.error for fault in faults[1:])), (*own, *kinds[1:])
            return first

        def words(name: Optional[Callable[[Any], str]] = None) -> str:
            def of(error: Exception) -> str:
                words_of = None if name is None else getattr(error, "_words_of", None)
                return str(error) if words_of is None else words_of(name)

            return _Refusals.three_of_each_kind([
                (kind, functools.partial(of, fault.error)) for kind, fault in zip(kinds, faults)
            ])

        error = (type(first) if type(first) in (TypeError, NotImplementedError) else ValueError)(words())
        return _Refusals.naming(error, words) if any(hasattr(fault.error, "_words_of") for fault in faults) else error

    @staticmethod
    def raise_one(faults: Sequence[Fault]) -> NoReturn:
        """Raise the error that tells ``faults`` (``as_one``), its cause kept."""
        if len(faults) == 1 and faults[0].refused is not None:
            raise faults[0].refused
        error = Faults.as_one(faults)
        raise error from error.__cause__

    @staticmethod
    def of_fields(
        refused: ValidationError, order: Mapping[str, At], lacks: Optional[Callable[[Sequence[str]], str]] = None,
    ) -> tuple[list[Fault], set[Hashable]]:
        """What pydantic tells in ``refused`` as faults: one
        for each field refused, or each element of a field that is a list, about that field or
        ``(field, index)``, at its place in ``order``. What pydantic says of one, a union's every
        member say, is one fault. With them, what those fields and elements are. ``lacks``, given,
        words the fields that are needed and not there, together one fault, the first."""
        own: list[Fault] = []
        parts: dict[Hashable, list[Any]] = {}
        details = refused.errors(include_url=False)
        missing = [".".join(str(step) for step in each["loc"]) for each in details if lacks and each["type"] == "missing"]
        if lacks is not None and missing:
            own.append(Fault(ValueError(lacks(missing)), (-1,)))
        for detail in details:
            if lacks is not None and detail["type"] == "missing":
                continue
            given, loc = detail.get("ctx", {}).get("error"), detail["loc"]
            if loc:
                parts.setdefault(loc[:2] if len(loc) > 1 and isinstance(loc[1], int) else loc[0], []).append(detail)
            elif isinstance(given, FaultsFound):
                own.extend(given.faults)
            else:
                own.append(
                    Fault(given) if isinstance(given, Exception) else Fault(ValueError(detail["msg"]), unnamed=True)
                )
        for part, told in parts.items():
            field, *index = part if isinstance(part, tuple) else (part,)
            given, at = told[0].get("ctx", {}).get("error"), (*order.get(str(field), ()), *index)
            if len(told) == 1 and isinstance(given, FaultsFound):
                own.extend(Fault(fault.error, at, part) for fault in given.faults)
                continue
            unnamed = len(told) > 1 or not isinstance(given, Exception)
            error = given if not unnamed else ValueError("; ".join(
                f"{'.'.join(str(step) for step in each['loc'])}: {each['msg']}" for each in told
            ))
            own.append(Fault(
                error, at, part, refused=refused if len(parts) == 1 and not missing else None, unnamed=unnamed,
            ))
        return own, {*parts, *missing}

    @staticmethod
    def building(
        handler: Callable[[Any], Any], values: Any, order: Callable[[], Mapping[str, At]],
        check: Optional[Callable[[Any], Iterable[Fault]]] = None, *, before: Sequence[Fault] = (),
        again: Mapping[str, Any] = {}, lacks: Optional[Callable[[Sequence[str]], str]] = None,
        context: Any = None,
    ) -> Any:
        """What pydantic's ``handler`` makes of ``values``, or one error that tells every fault:
        those found ``before``, whose fields are left out of ``values``, those of the fields,
        and those ``check`` finds in the model made. A model is made only where every field is
        sound, so where some are not, the others are handed over again without them, with
        ``again`` in place of theirs; ``check`` is asked of one model alone. What is
        made already, no mapping, is checked and handed on.
        ``lacks`` words the fields that are not there (``of_fields``). ``context`` is pydantic's,
        a ``ValidatedAgain`` where what is made was made before."""
        found = list(before)
        left_out: set[Hashable] = {fault.about for fault in before if fault.about is not None}
        sound = Faults._without(values, left_out)
        for _look in range(2):
            try:
                made = handler(sound)
            except ValidationError as refused:
                met, unsound = Faults.of_fields(refused, order(), lacks if _look == 0 else None)
                # A field left out is no fault of its own where the model needs it.
                found.extend(fault for fault in met if fault.about not in unsound & left_out)
                if unsound <= left_out:
                    break
                left_out |= unsound
                sound = {**Faults._without(values, left_out), **again}
            else:
                found.extend(() if check is None else check(made))
                if not found:
                    return made
                break
        told = Faults.told(found)
        if isinstance(context, ValidatedAgain):
            context.faults.extend(told)
        Faults.raise_one(told)

    @staticmethod
    def of_a_part(part: BaseModel, order: Mapping[str, At], left_out: Collection[Hashable] = ()) -> tuple[list[Fault], Any]:
        """What the validation of the class of ``part``, which its creation ran, finds in the
        fields ``part`` has now, the fields and elements ``left_out`` apart, each fault by itself;
        and the part it makes of them, ``None`` where it refuses them. A field left at its
        default is not given, nor one whose default is none that has none."""
        fields = {
            name: part.__dict__[name] for name, declared in type(part).model_fields.items()
            if name in part.__dict__ and (
                part.__dict__[name] is not declared.default
                or (name in part.model_fields_set and declared.default is not None)
            )
        }
        again, kind = ValidatedAgain(part), type(part)
        try:
            # As ``BaseModel.__init__`` does, which hands on no context.
            return [], kind.__pydantic_validator__.validate_python(
                Faults._without(fields, left_out), self_instance=kind.__new__(kind), context=again,
            )
        except ValidationError as refused:
            return again.faults or Faults.of_fields(refused, order)[0], None
        except (TypeError, ValueError, NotImplementedError) as error:
            return again.faults or [Fault(error)], None

    @staticmethod
    def _without(values: Any, left_out: Collection[Any]) -> Any:
        """``values`` without the fields and the elements ``left_out``."""
        if not left_out or not isinstance(values, Mapping):
            return values
        elements = [about for about in left_out if isinstance(about, tuple) and len(about) == 2]
        kept = {}
        for name, value in values.items():
            if name in left_out:
                continue
            gone = {index for field, index in elements if field == name}
            kept[name] = [each for index, each in enumerate(value) if index not in gone] if gone else value
        return kept
