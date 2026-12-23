"""Priorities and the selector: how a net settles which transition fires.

A transition's **priority** is a finite number, 0 unless it declares one, or a
designer's function made by ``Priorities.function``, declared and named as a guard
function is (``Guards.function``). A transition is firable when it is enabled and no
transition of higher priority in its net is firable or has a firing in flight: a
priority holds lower transitions back, in every way of running
(``petritype.core.net_components.Firable``).

A net's **selector**, made by ``Selectors.function`` and given when the net is built,
chooses one of the transitions that are firable and can launch now, which share one
priority. Without one, the net's tie-break chooses (``Net.tie_break``).

A function of either kind is pure: it gives the same answer for the same inputs, and
the engine may ask it any number of times. Its name names one function in its net,
among its filters, guards, priorities, selector, timings, deadlines, waits between
tries, placement functions and binding functions.
"""

from __future__ import annotations

import inspect
from typing import Any, Callable, Optional

from pydantic import BaseModel, ConfigDict, PrivateAttr

from petritype.core.filters import _asked, _named, unfit_name


__all__ = ["Priorities", "Priority", "Selector", "Selectors"]


class Priority(BaseModel):
    """A transition's priority function, made by ``Priorities.function``: ``function``
    names it, as the topology and the drawing do, and ``call`` is the function, which
    the topology does not carry. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, arbitrary_types_allowed=True)

    function: str
    call: Callable[..., Any]

    # The arguments it asks for, read once.
    _asks: tuple[str, ...] = PrivateAttr(default=())

    def model_post_init(self, context: Any) -> None:
        why = unfit_name(self.function, "priority")
        if why is not None:
            raise ValueError(why)
        self._asks = _asked(self.call, self.function, "priority")

    @property
    def asks(self) -> tuple[str, ...]:
        """The input arcs and parameters it asks for, by name, in the order of its
        arguments."""
        return self._asks

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Priority) and (self.function, self.call) == (other.function, other.call)

    def __hash__(self) -> int:
        return hash((self.function, self.call))


class Priorities:
    """The constructor of a transition's priority function (``Priority``)::

        Transition("Restock", restock, priority=5, inputs=[...])
        Transition("Spread", spread, priority=Priorities.function(crowding), inputs=[...])

    A transition with no binding has no priority and holds nothing back. One with a
    binding is asked of its oldest: the binding a launch would take, or, for a
    transition that waits for a free token, the oldest counting tokens in use. A
    firing keeps the priority worked out at its launch, which holds lower transitions
    back while it is in flight."""

    @staticmethod
    def function(call: Callable[..., Any], *, name: Optional[str] = None) -> Priority:
        """A designer's priority: ``call`` names, as its arguments, the input arcs of
        its transition and the parameters of the net it asks for, some or all, and is
        handed them as a guard is (``Guards.function``): an arc what it hands the
        transition function, one token, or a list, oldest first, where it declares
        ``list_of``; a parameter its value as it stands. Never the net. Every argument
        names an input arc that is no inhibitor arc, or a parameter, checked when the
        net is built. It answers a finite number; a boolean, a string, an infinity and
        NaN are errors before launch, as is a function that raises. It goes by its own
        name, or by ``name`` for a lambda, a partial or a callable object. It is asked
        as a question, which changes no net (``Questions``), and handed the tokens
        themselves, never copies."""
        return Priority(function=_named(call, name, "Priorities.function"), call=call)


def _selector_asks(call: Callable[..., Any], function: str) -> tuple[str, ...]:
    """The net parameters a selector asks for: the names of its arguments after the
    first, which is handed the transitions offered. ``TypeError`` for a selector whose
    arguments cannot be read, one with no argument, a first argument that cannot be
    given in place, and another that cannot be given by name."""
    try:
        parameters = list(inspect.signature(call).parameters.values())
    except (TypeError, ValueError):
        raise TypeError(f"the selector {function!r} has arguments that cannot be read") from None
    if not parameters or parameters[0].kind not in (
        inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD,
    ):
        raise TypeError(
            f"the selector {function!r} takes, as its first argument, the names of the transitions it chooses "
            f"among"
        )
    names = []
    for parameter in parameters[1:]:
        if parameter.kind not in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY):
            raise TypeError(
                f"the selector {function!r} has the argument {parameter.name!r}, which cannot be given by name; "
                f"each argument after the first names a parameter of the net it asks for"
            )
        names.append(parameter.name)
    return tuple(names)


class Selector(BaseModel):
    """A net's selector, made by ``Selectors.function``: ``function`` names it and
    ``call`` is the function. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, arbitrary_types_allowed=True)

    function: str
    call: Callable[..., Any]

    # The parameters it asks for, read once.
    _asks: tuple[str, ...] = PrivateAttr(default=())

    def model_post_init(self, context: Any) -> None:
        why = unfit_name(self.function, "selector")
        if why is not None:
            raise ValueError(why)
        self._asks = _selector_asks(self.call, self.function)

    @property
    def asks(self) -> tuple[str, ...]:
        """The parameters of the net it asks for, by name, in the order of its
        arguments after the first."""
        return self._asks

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Selector) and (self.function, self.call) == (other.function, other.call)

    def __hash__(self) -> int:
        return hash((self.function, self.call))


class Selectors:
    """The constructor of a net's selector (``Selector``), given when the net is built::

        NetOperations.build([...], transition_selector=Selectors.function(cheapest))"""

    @staticmethod
    def function(call: Callable[..., Any], *, name: Optional[str] = None) -> Selector:
        """A designer's selector: ``call`` is handed, as its first argument, the names
        of the transitions it chooses among, a list in declared order: those that are
        firable and can launch now, which share one priority. Each further argument
        names a parameter of the net, handed by keyword as it stands, checked when the
        net is built. No net, place, token or priority. It answers one of the names;
        declining (``None``), answering one it was not handed, and raising are errors
        before launch. It goes by its own name, or by ``name`` for a lambda, a partial
        or a callable object, and is asked as a question (``Questions``)."""
        return Selector(function=_named(call, name, "Selectors.function"), call=call)
