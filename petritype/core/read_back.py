"""Whether a save keeps a token: it is written as JSON and read back as itself (``rules/from-outside.md`` 10).
What is read back must be of the same class, at every depth, and be written again as the same JSON. What a
class leaves out of its own JSON, an excluded field or a private one say, is not seen to be lost."""

from __future__ import annotations

import collections
import dataclasses
import json
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple, Optional

from pydantic import BaseModel

from petritype.core.net_components import Net
from petritype.core.type_names import TypeNames

ANOTHER = "it is written as JSON and reads back as another value"
# Two values of one of these types differ in their JSON if at all.
_PLAIN = (bool, int, str, float, type(None))
_MISSING = object()


class NotKept(NamedTuple):
    """Why a save does not keep a token, in words, and the error met, if any."""

    why: str
    cause: Optional[Exception] = None


class _Lost(NamedTuple):
    """Where what was read back is of another class than the token: the way there, by name and by position,
    and the two classes."""

    at: tuple
    held: type
    read: type


class ReadBack:
    """Functions that compare a token with what its JSON is read back as."""

    @staticmethod
    def not_kept(
        token: Any, written: Any, kind: Any, read: Callable[[], Any], without_nets: Callable[[Any], Any],
    ) -> Optional[NotKept]:
        """Why a save does not keep ``token`` of a place of the type ``kind``, ``written`` as it is, or ``None``
        where it does. ``read`` gives what ``written`` is read back as, with no net's nodes, and
        ``without_nets`` the JSON of a token of ``kind`` but for the nets in it, whose own saves read back theirs."""
        try:
            back = read()
        except Exception as error:
            from petritype.core.serialisation import JsonForm  # the module imports this one
            said = JsonForm.message(error) if isinstance(error, ValueError) else str(error)
            return NotKept(f"it is written as JSON, {ReadBack._kind(written)}, which does not read back as its type: {said}", error)
        lost = ReadBack._lost(token, back)
        if lost is not None:
            return NotKept(ReadBack._of_another_class(lost, kind))
        other = without_nets(back)
        if written == other:  # as it is where no net is in the token
            return None
        one = without_nets(token)
        if one == other or ReadBack._in_no_order(one) == ReadBack._in_no_order(other):  # as a set is written
            return None
        return NotKept(f"{ANOTHER}{ReadBack._at(ReadBack._differs(one, other))}")

    @staticmethod
    def _of_another_class(lost: _Lost, kind: Any) -> str:
        """What is told of ``lost``, in a token of a place of ``kind``: where the class is a subclass of the
        one read back, with the way out."""
        held, read = TypeNames.of(lost.held), TypeNames.of(lost.read)
        said = f"{ANOTHER}{ReadBack._at(lost.at)}, of type {read} and not {held}"
        if not (issubclass(lost.held, lost.read) and issubclass(lost.read, BaseModel)):
            return said
        what, joined = ("the type there", read) if lost.at else ("the place", TypeNames.of(kind))
        return f"{said}. Declare {what} as one of both classes, for example {joined} | {held}"

    @staticmethod
    def _at(path: tuple) -> str:
        from petritype.core.serialisation import RealTexts  # the module imports this one
        return f" at {RealTexts.words(path)}" if path else ""

    @staticmethod
    def _kind(written: Any) -> str:
        """What ``written`` is, in words."""
        if written is None:
            return "null"
        kinds = ((bool, "true or false"), ((int, float), "a number"), (str, "a string"), (list, "an array"))
        return next((words for kind, words in kinds if isinstance(written, kind)), "an object")

    @staticmethod
    def _in_no_order(written: Any) -> Any:
        """``written``, plain JSON, with each list in the order of its elements' texts."""
        if isinstance(written, dict):
            return {key: ReadBack._in_no_order(item) for key, item in written.items()}
        if isinstance(written, list):
            return sorted(map(ReadBack._in_no_order, written), key=lambda each: json.dumps(each, sort_keys=True))
        return written

    @staticmethod
    def _lost(held: Any, read: Any, at: tuple = ()) -> Optional[_Lost]:
        """The first place, ``at`` the way there, where ``read`` is of another class than ``held``. A whole
        number in a field of a real serves for it. A net in a token is not looked into: its own save reads back its tokens."""
        kind = type(held)
        if kind is not type(read):
            return None if at and kind is int and type(read) is float else _Lost(at, kind, type(read))
        if kind in _PLAIN or isinstance(held, Net):
            return None
        for step, one, other in ReadBack._parts(held, read):
            if other is _MISSING or (type(one) in _PLAIN and type(one) is type(other)):
                continue
            lost = ReadBack._lost(one, other, at if step is None else (*at, step))
            if lost is not None:
                return lost
        return None

    @staticmethod
    def _parts(held: Any, read: Any) -> Iterator[tuple[Any, Any, Any]]:
        """What ``held`` holds and what ``read``, of the same class, has in its place, each by the step
        there, ``None`` for the root of a ``RootModel``."""
        if isinstance(held, BaseModel):
            mine, theirs, fields = held.__dict__, read.__dict__, type(held).model_fields
            for name, field in fields.items():
                if not field.exclude and name in mine:
                    yield None if name == "root" else name, mine[name], theirs.get(name, _MISSING)
            for name, item in (held.__pydantic_extra__ or {}).items():
                yield name, item, (read.__pydantic_extra__ or {}).get(name, _MISSING)
        elif isinstance(held, dict):
            for key, item in held.items():
                yield key, item, read.get(key, _MISSING)
        elif isinstance(held, (list, tuple, collections.deque)):
            for index, (item, other) in enumerate(zip(held, read)):
                yield index, item, other
        elif dataclasses.is_dataclass(held):
            for field in dataclasses.fields(held):
                yield field.name, getattr(held, field.name, None), getattr(read, field.name, _MISSING)

    @staticmethod
    def _differs(one: Any, other: Any, at: tuple = ()) -> tuple:
        """The way to the first place where ``one`` and ``other``, plain JSON, differ."""
        if isinstance(one, dict) and isinstance(other, dict) and one.keys() == other.keys():
            pairs = [(key, item, other[key]) for key, item in one.items()]
        elif isinstance(one, list) and isinstance(other, list) and len(one) == len(other):
            pairs = [(index, *both) for index, both in enumerate(zip(one, other))]
        else:
            return at
        return next((ReadBack._differs(mine, theirs, (*at, step)) for step, mine, theirs in pairs if mine != theirs), at)
