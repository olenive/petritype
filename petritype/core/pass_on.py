"""``PassOn``: how a transition function says that a token it took goes on, the
same token, along an output arc, keeping its id."""

from typing import Any, NoReturn, final


@final
class PassOn[T]:
    """The very object a transition function was handed for a token it took,
    read as ``token``, passed on to an output arc that declares the input arc
    that took it::

        def sort(parcel: Parcel) -> PassOn[Parcel]:
            return PassOn(parcel)

        Transition("Sort", sort, inputs=[Arcs.take("parcel", "Receiving")],
                   outputs=[Arcs.output("parcel", "Sorted", passes_on="parcel")])

    It stands wherever a result holds a token: alone, as a value of ``Results``,
    as an element of a list for an output that takes a list, and in what a
    placement function gives. Every token along an arc that passes on is one its
    input arc took, passed on, and a token is passed on along no other arc: a
    firing that does otherwise fails (``OutputArc``).
    The engine moves the token it kept, not the function's object, to the output's
    place, where it lands as the newest token with the id it had, or, passed on to
    the place it was taken from, keeps the position it had there; through a
    port into another net it takes an id of that net, since ids are per net. A
    token the firing took is moved into a place of a net it took with its token
    the same way, ``NestedNets.put(garage, "Bays", [PassOn(bus)])``, the arc that
    took the garage reaching it with ``Arcs.reach("Bays", passes_on="bus")``.

    The function was handed a copy unless the token is frozen (``Copies``), a copy
    that shares the nets the token carries, which must be the very same nets when
    it is passed on. Where the copy's class defines its own ``==``, the engine
    compares it with the token it kept and fails the firing if they differ, or if
    the comparison raises or has no truth value, so a change is never lost
    silently: a changed token is a new one. A copied token whose class has only
    ``object``'s ``==`` cannot be compared, so it cannot be passed on: the firing
    fails, and a return annotation that says ``PassOn[T]`` of such a class is
    refused at build. ``PassOn`` of anything the firing did not take, a token it
    only read included, or of one token twice, fails the firing, and so does a
    token that carries a net sent along two arcs.

    A ``PassOn`` cannot be changed or subclassed; it is not itself a token.
    """

    __slots__ = ("_token",)

    def __init__(self, token: T) -> None:
        object.__setattr__(self, "_token", token)

    @property
    def token(self) -> T:
        """The object the transition function was handed for the token it passes on."""
        return self._token  # pyright: ignore[reportAttributeAccessIssue]

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        raise AttributeError(f"a PassOn cannot be changed, so {name!r} cannot be set")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError(f"a PassOn cannot be changed, so {name!r} cannot be deleted")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        raise TypeError("PassOn cannot be subclassed")

    def __repr__(self) -> str:
        return f"PassOn({self.token!r})"
