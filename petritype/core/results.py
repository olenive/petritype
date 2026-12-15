"""``Results``: how a body gives its result by output arc name."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, NoReturn, final


@final
class Results:
    """A body's result by output arc name, one value for each arc it names::

        def price(order: Order, promotions: list[Promotion]) -> Results:
            return Results(priced=receipt, savings=[...])

    Each name is an output arc of the transition, and a name that is not one fails
    the firing as it lands. An arc left out gets no token, which fails the firing
    unless its arc allows none (``OutputArc``), and so does an arc given ``None``,
    but one that must carry a token into a place whose type admits ``None``: there
    ``None`` is the token. A value is what the arc's place takes from a result: one
    token, or a list, which lands element by element, but as one token where the
    place's type is a list and the arc carries exactly 1 or 0 to 1; it may be or
    hold ``PassOn``. A name that is not a Python identifier is given as
    ``Results(**{"odd name": value})``.

    Tokens land along the transition's output arcs in the order it declares them.
    One object named for two arcs lands as itself along the first and as a copy
    along each other, unless it is frozen (``Copies``), when it lands as itself
    along each; what a ``Shared`` field holds is shared by the copies. A ``PassOn``,
    and a token that carries a net, go along one arc only: naming one for two fails
    the firing.

    A body that returns anything else gives its result by type, to the one output
    place it fits, or through its transition's output distribution function, which
    answers with a ``Results``.

    A ``Results`` cannot be changed or subclassed, and it is never a token: no
    place takes one.
    """

    __slots__ = ("_by_arc",)

    def __init__(self, **by_arc: Any) -> None:
        object.__setattr__(self, "_by_arc", MappingProxyType(dict(by_arc)))

    @property
    def by_arc(self) -> Mapping[str, Any]:
        """Each value by the name of the output arc it goes along, as given."""
        return self._by_arc  # pyright: ignore[reportAttributeAccessIssue]

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        raise AttributeError(f"a Results cannot be changed, so {name!r} cannot be set")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(f"a Results cannot be changed, so {name!r} cannot be deleted")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        raise TypeError("Results cannot be subclassed")

    def __repr__(self) -> str:
        named = [f"{name}={value!r}" for name, value in self.by_arc.items() if name.isidentifier()]
        odd = {name: value for name, value in self.by_arc.items() if not name.isidentifier()}
        return f"Results({', '.join(named + ([f'**{odd!r}'] if odd else []))})"
