"""The binding function: a designer's function on a transition that says what a
firing takes, before it starts (``Transition.binding_function``).

A transition's arcs declare the limits, and its binding function chooses within
them. It decides each input arc that takes it asks for as ``Candidates``: it is
handed every free token the arc's filter accepts that no arc the engine picks chose,
oldest first, with the level of the arc's place (``Level``), and answers the tokens
the arc takes, all it chooses for an arc of all and exactly the arc's number for an
arc of a number. The engine still picks the tokens of every other arc by its
search, and hands the function those it names, as a guard is handed them; an output
arc it names hands the level of its place, and a parameter its value. It answers a
dict of the tokens each arc it decides takes, by arc name, or ``None`` where nothing
can move. The engine judges that answer against every limit and never cuts it.

What a net may declare is checked when it is built
(``NetCheck.ensure_binding_functions_are_sound``); how the function is asked is
``petritype.core.net_components.Bindings``.
"""

import inspect
import typing
from collections.abc import Iterable, Iterator, Sequence
from typing import Any, Callable, Optional, overload

from pydantic import BaseModel, ConfigDict, NonNegativeInt, PrivateAttr

from petritype.core.filters import _asked, _named, unfit_name


__all__ = ["BindingFunction", "BindingFunctions", "Candidates", "Level"]


class Level(BaseModel):
    """The level of a place, as a binding function is handed it, in whole numbers of
    tokens: ``amount``, the tokens present; ``out``, those firings reserved, in
    flight or between tries took from it; ``coming``, the room firings reserved there
    beyond their own tokens out of it; its ``minimum`` and its ``capacity``, ``None``
    for none; ``available``, what is present above the minimum; and ``room``, the
    capacity less what is present, out and coming, ``None`` without a capacity.

    It is handed as the arcs the engine picks leave the place: what they take gone
    from ``amount``, the room it held given back, and the room the transition's
    output arcs of a fixed number reserve there counted as ``coming``. So
    ``available`` is the most the function may take there and ``room`` the most it
    may send there, as far as the engine's own picks go. Neither is below 0. A
    frozen value."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    amount: NonNegativeInt
    out: NonNegativeInt
    coming: NonNegativeInt
    minimum: NonNegativeInt
    capacity: Optional[NonNegativeInt]
    available: NonNegativeInt
    room: Optional[NonNegativeInt]


class Candidates[T](Sequence[T]):
    """What a binding function is handed for an arc it decides: every free token the
    arc's filter accepts, which no arc the engine picks chose, oldest first, and, as
    ``level``, the level of the arc's place (``Level``). A sequence that cannot be
    changed; the tokens are the tokens themselves, as a guard is handed them, so
    changing one is bad practice and at the designer's own risk, which a frozen token
    type rules out.

    An argument annotated ``Candidates[T]``, for the place's ``T``, is how a binding
    function asks to decide an arc that takes, of all or of a number::

        def fill(boxes: Candidates[Box], shelf: Level) -> Optional[dict[str, list[Box]]]:
            return {"boxes": list(boxes)[:shelf.room]} if shelf.room else None
    """

    __slots__ = ("_tokens", "_level")

    def __init__(self, tokens: Iterable[T], level: Level) -> None:
        self._tokens: tuple[T, ...] = tuple(tokens)
        self._level = level

    @property
    def level(self) -> Level:
        """The level of the arc's place, as the arcs the engine picks leave it."""
        return self._level

    @overload
    def __getitem__(self, index: int) -> T: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[T]: ...

    def __getitem__(self, index: Any) -> Any:
        return self._tokens[index]

    def __len__(self) -> int:
        return len(self._tokens)

    def __iter__(self) -> Iterator[T]:
        return iter(self._tokens)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Candidates) and (self._tokens, self._level) == (other._tokens, other._level)

    def __hash__(self) -> int:
        return hash((self._tokens, self._level))

    def __repr__(self) -> str:
        return f"Candidates({list(self._tokens)!r}, level={self._level!r})"


class BindingFunction(BaseModel):
    """A transition's binding function, made by ``BindingFunctions.function``:
    ``function`` names it, as the drawing and the wire will, and ``call`` is the
    function. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, arbitrary_types_allowed=True)

    function: str
    call: Callable[..., Any]

    # The arguments it asks for, read once; and those it asks for as candidates, read
    # from its type hints when a net is first built with it (``BindingFunctions._decides``).
    _asks: tuple[str, ...] = PrivateAttr(default=())
    _decides: Optional[frozenset[str]] = PrivateAttr(default=None)

    def model_post_init(self, context: Any) -> None:
        why = unfit_name(self.function, "binding function", binding=True)
        if why is not None:
            raise ValueError(why)
        self._asks = _asked(self.call, self.function, "binding function")

    @property
    def asks(self) -> tuple[str, ...]:
        """The input arcs, output arcs and parameters it asks for, by name, in the
        order of its arguments."""
        return self._asks

    def __eq__(self, other: object) -> bool:
        return isinstance(other, BindingFunction) and (self.function, self.call) == (other.function, other.call)

    def __hash__(self) -> int:
        return hash((self.function, self.call))


class BindingFunctions:
    """The constructor of a transition's binding function (``BindingFunction``),
    given by keyword alone::

        Transition("Merge", merge, binding_function=BindingFunctions.function(share_room), inputs=[...])

    and the reading of what it asks for, when a net is built with it."""

    @staticmethod
    def function(call: Callable[..., Any], *, name: Optional[str] = None) -> BindingFunction:
        """A designer's binding function: ``call`` names, as its arguments, the input
        arcs of its transition, its output arcs and the parameters of the net it asks
        for, and each argument carries a type hint, read when the net is built. An
        input arc that takes whose argument is annotated ``Candidates[T]`` is one it
        decides: it is handed that arc's ``Candidates`` and answers the tokens the arc
        takes, exactly its number on an arc of a number; with fewer candidates than
        that number it is not asked. An input arc the engine picks hands what it hands
        a guard, one token or a list, oldest first; an output arc hands the ``Level``
        of its place; a parameter its value. It answers a dict, by the name of each arc
        it decides, of the tokens that arc takes, some of those it was handed, each
        once, or ``None`` where nothing can move. It goes by its own name, or by
        ``name`` for one without a name of its own, which names one function in its
        net, among its filters, guards, priorities, selector, timings, deadlines,
        placement functions and binding functions; a lambda, a partial or a callable
        object carries no type hint the library reads, so it is wrapped in a function
        defined with ``def``. It is asked as a question, which changes no net, answers
        at once, and gives the same answer for the same inputs."""
        return BindingFunction(function=_named(call, name, "BindingFunctions.function", binding=True), call=call)

    @staticmethod
    def _hints(binding_function: BindingFunction, said: str) -> dict[str, Any]:
        """The type hint of each argument of ``binding_function``, by its name, ``said``
        naming the function in a refusal. ``ValueError`` for a ``functools.partial`` or
        a callable object, whose hints the library does not read; for hints that
        cannot be read; and for an argument that carries none."""
        call = binding_function.call
        if not (inspect.isfunction(call) or inspect.ismethod(call)):
            raise ValueError(
                f"{said} is a functools.partial or a callable object, whose arguments carry no type hint the library "
                f"reads; each argument of a binding function carries a type hint, which says whether the function "
                f"decides that arc. Wrap it in a function defined with def, each argument with its hint"
            )
        try:
            hints = typing.get_type_hints(call, include_extras=True)
        except Exception as error:
            raise ValueError(
                f"the type hints of {said} cannot be read: {type(error).__name__}: {error}. Each argument of a binding "
                f"function carries a type hint the library reads, which says whether the function decides that arc"
            ) from None
        for name in binding_function.asks:
            if name not in hints:
                raise ValueError(
                    f"argument {name!r} of {said} carries no type hint; each argument of a binding function carries "
                    f"one, read when the net is built: Candidates[T] for an arc the function decides, the "
                    f"arc's own type for an arc the engine picks, Level for an output arc, the parameter's type for a "
                    f"parameter"
                )
        return {name: hints[name] for name in binding_function.asks}

    @staticmethod
    def _asks_for_candidates(hint: Any) -> bool:
        """Whether ``hint``, an argument's type hint, is ``Candidates``, given its
        type or not, ``Annotated`` and a type alias looked through."""
        while True:
            if isinstance(hint, typing.TypeAliasType):
                hint = hint.__value__
                continue
            origin = typing.get_origin(hint)
            if origin is typing.Annotated:
                hint = typing.get_args(hint)[0]
                continue
            return hint is Candidates or origin is Candidates

    @staticmethod
    def _chosen(transition: Any) -> tuple[str, ...]:
        """The input arcs of ``transition`` whose tokens its binding function chooses,
        by name, in declaration order; none without one. What the wire and the drawing
        mark on each such arc (``binding_function_rules`` 6), read once its net is
        built."""
        binding_function = transition.binding_function
        if binding_function is None:
            return ()
        decides = BindingFunctions._decides(
            binding_function, f"the binding function {binding_function.function!r} of transition {transition.name!r}",
        )
        return tuple(arc.name for arc in transition.inputs if arc.name in decides)

    @staticmethod
    def _decides(binding_function: BindingFunction, said: str) -> frozenset[str]:
        """The arguments of ``binding_function`` annotated ``Candidates``: the arcs it
        decides, by name. Read from its type hints once (``_hints``), when a net is
        first built with it, and kept with it; ``said`` names it in a refusal."""
        found = binding_function._decides
        if found is None:
            hints = BindingFunctions._hints(binding_function, said)
            found = frozenset(name for name, hint in hints.items() if BindingFunctions._asks_for_candidates(hint))
            binding_function._decides = found
        return found
