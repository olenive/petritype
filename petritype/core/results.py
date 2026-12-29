"""How a firing's result is given along its output arcs: ``Results``, by output arc
name, and ``Placement``, the ordered answer of a placement function
(``Placements``)."""

from collections.abc import Iterable, Mapping
from types import MappingProxyType
from typing import Any, Callable, NoReturn, Optional, final

from pydantic import BaseModel, ConfigDict

from petritype.core.filters import _named, unfit_name


@final
class Results:
    """A transition function's result by output arc name, one value for each arc it names::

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

    Along an output arc into a quantitative place that leaves its amount to the transition
    function the value is that amount, a number within the arc's limits, and an arc left
    out puts nothing: ``Results(dissolved=0.4, receipt=receipt)``.

    Tokens land along the transition's output arcs in the order it declares them.
    One object named for two arcs, or given twice in one list, lands as itself the
    first time and as a copy each other, unless it is frozen (``Copies``), when it
    lands as itself each time; what a ``Shared`` field holds is shared by the copies. A ``PassOn``,
    and a token that carries a net, go along one arc only: naming one for two fails
    the firing.

    A transition function that returns anything else gives its result by type, to
    the one output place it fits. A transition with a placement function lands
    what that function answers, a ``Placement``.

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


@final
class Placement:
    """What a placement function answers: an ordered list of pairs, each an output
    arc's name and one token, in the order the tokens enter their places::

        def interleave(result: tuple[list[str], list[str]]) -> Placement:
            starters, mains = result
            return Placement([("starter", starters[0]), ("main", mains[0]), ("starter", starters[1])])

    Two output arcs into one place may so be interleaved. Each token is one token,
    a list at a place of lists included, and may be ``PassOn``; a token passed back
    to the place it was taken from keeps its old position there whatever the order.
    As the firing lands, each pair names an output arc of the transition, its
    token fits the arc's place and is passed on, or new, as the arc declares, and
    each arc gets a number of tokens it allows; otherwise the firing fails, its
    tokens back in their places. One object in two pairs lands as itself in the
    first and as a copy in each other, unless it is frozen (``Copies``).

    Only a placement function gives one (``Transition.placement_function``): a
    transition function that returns one fails its firing. A ``Placement`` cannot
    be changed or subclassed, and it is never a token: no place takes one.
    """

    __slots__ = ("_pairs",)

    def __init__(self, pairs: Iterable[tuple[str, Any]]) -> None:
        if isinstance(pairs, (str, bytes, set, frozenset, Mapping)) or not isinstance(pairs, Iterable):
            raise TypeError(
                f"a Placement is an ordered list of (output arc name, token) pairs, not {type(pairs).__name__}"
            )
        listed = []
        for position, pair in enumerate(pairs):
            if not isinstance(pair, tuple) or len(pair) != 2:
                raise TypeError(
                    f"pair {position} of a Placement is {pair!r}; each pair is a tuple of an output arc's name and "
                    f"one token, (\"arc\", token)"
                )
            if not isinstance(pair[0], str):
                raise TypeError(
                    f"pair {position} of a Placement names its output arc by {pair[0]!r}; an arc is named by a string"
                )
            listed.append(pair)
        object.__setattr__(self, "_pairs", tuple(listed))

    @property
    def pairs(self) -> tuple[tuple[str, Any], ...]:
        """Each output arc's name and its token, in the order the tokens land."""
        return self._pairs

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        raise AttributeError(f"a Placement cannot be changed, so {name!r} cannot be set")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(f"a Placement cannot be changed, so {name!r} cannot be deleted")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        raise TypeError("Placement cannot be subclassed")

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Placement) and self.pairs == other.pairs

    def __hash__(self) -> int:
        return hash(self.pairs)

    def __repr__(self) -> str:
        return f"Placement({list(self.pairs)!r})"


class PlacementFunction(BaseModel):
    """A transition's placement function (``Transition.placement_function``):
    ``function`` names it, as the topology and the drawing do, and ``call`` is the
    function, which the topology does not carry. Made by ``Placements.function``, or
    by the transition from a function given alone, named by its own name. Frozen."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, arbitrary_types_allowed=True)

    function: str
    call: Callable[..., Any]

    def model_post_init(self, context: Any) -> None:
        why = unfit_name(self.function, "placement function")
        if why is not None:
            raise ValueError(why)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, PlacementFunction) and (self.function, self.call) == (other.function, other.call)

    def __hash__(self) -> int:
        return hash((self.function, self.call))


class Placements:
    """The constructor of a named placement function (``PlacementFunction``), for a
    function with no name of its own::

        Transition("Fill Tray", fill, placement_function=interleave, inputs=[...], outputs=[...])
        Transition("Fill Tray", fill, placement_function=Placements.function(alternate, name="interleave"), ...)
    """

    @staticmethod
    def function(call: Callable[[Any], Placement], *, name: Optional[str] = None) -> PlacementFunction:
        """A placement function: ``call`` is handed what the transition function returned,
        as its one argument and nothing else, and answers a ``Placement``. It goes by its
        own name, or by ``name`` for a lambda, a partial or a callable object, which
        have none: the wire and the drawing show it by name, and the name names one
        function in its net. Its arguments, and whether it is async, are checked
        when the net is built (``NetCheck.ensure_placement_asks_for_the_result_alone``)."""
        return PlacementFunction(function=_named(call, name, "Placements.function", async_refused=False), call=call)
