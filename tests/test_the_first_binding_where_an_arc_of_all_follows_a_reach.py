"""The first binding where a reach entry's number follows an arc of all: the room in the
net of the token the reaching arc takes bounds that arc of all, so which token it takes
bears on what the guard and the later arcs see. The search goes by the arcs in declaration
order, each arc's tokens oldest first, wherever the reaching arc is declared, and a binding
function that decides the reaching arc is handed every free token whose net has the room.

Two bays, ``one`` with room for 1 and ``two`` with room for 2, stand in ``Carriers``;
``xs`` takes all of ``[11, 12]``, at least 1, and at most as many go into the bay
taken. The guard asks that ``x`` be how many ``xs`` holds."""

import asyncio
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Guards, Net, NetOperations, Place, PlaceLimits, Transition, TransitionStatuses,
)

ORDERS = [("carrier", "x", "xs"), ("x", "carrier", "xs"), ("x", "xs", "carrier")]


def bay(room: int, name: str) -> Net:
    return NetOperations.build([Place("Bays", int, [], port=True, capacity=room)], template=name)


def as_many(x: int, xs: list[int]) -> bool:
    return x == len(xs)


def as_many_and_the_carrier(x: int, carrier: Any, xs: list[int]) -> bool:
    return x == len(xs)


def work(carrier: Net, xs: list[int], x: int = 0) -> None:
    raise AssertionError("never launched")


def yard(
    x: list[int], order: tuple[str, ...], guard: Optional[Callable[..., bool]] = None,
    binding: Optional[Callable[..., Any]] = None, rooms: tuple[int, ...] = (1, 2), auto_concurrency: int = 1,
    xs: tuple[int, ...] = (11, 12),
) -> Net:
    arcs = {
        "x": Arcs.take("x", "X"),
        "carrier": Arcs.take("carrier", "Carriers", reaches=[Arcs.reach("Bays", at_most=Arcs.as_many_as("xs"))]),
        "xs": Arcs.take("xs", "Xs", list_of="all", at_least=1),
    }
    return NetOperations.build([
        Place("X", int, x),
        Place("Carriers", Net, [bay(room, f"bay {at}") for at, room in enumerate(rooms)], nested=True, stepping="passive"),
        Place("Xs", int, list(xs)),
        Transition(
            "T", work, inputs=[arcs[name] for name in order], outputs=[], waits_for_launch=True,
            guard=None if guard is None else Guards.function(guard),
            binding_function=None if binding is None else BindingFunctions.function(binding),
            auto_concurrency=auto_concurrency,
        ),
    ])


def taken(net: Net) -> dict[str, list[int]]:
    """The place in its arrival order of each token the next firing takes, by arc: its
    ids there less the first, so that a net's own numbering has no say."""
    first = {name: place.token_ids[0] for name, place in (("x", net.place("X")), ("carrier", net.place("Carriers")),
                                                          ("xs", net.place("Xs"))) if place.token_ids}
    asyncio.run(NetOperations.fire(net, "T"))
    firing = NetOperations.firings_reserved(net)[-1]
    found: dict[str, list[int]] = {}
    for token in firing.tokens:
        found.setdefault(token.arc, []).append(token.id - first[token.arc])
    return found


@pytest.mark.parametrize("guard", [as_many, as_many_and_the_carrier])
@pytest.mark.parametrize("order", ORDERS, ids=" ".join)
def test_a_guard_that_the_second_carrier_s_room_satisfies_keeps_the_oldest_x(guard, order):
    """``x`` of 2 is the oldest, and only the second bay lets ``xs`` hold two. Where
    ``carrier`` is declared before ``x`` the first bay is the older choice, with ``x`` of 1."""
    expected = {"x": [1], "carrier": [0], "xs": [0]} if order[0] == "carrier" else {"x": [0], "carrier": [1], "xs": [0, 1]}
    assert taken(yard([2, 1], order, guard)) == expected


@pytest.mark.parametrize("guard", [as_many, as_many_and_the_carrier])
@pytest.mark.parametrize("order", ORDERS, ids=" ".join)
def test_the_second_carrier_is_found_where_the_only_x_needs_its_room(guard, order):
    net = yard([2], order, guard)
    enabling = TransitionStatuses.of(net, "T").enabling
    assert (enabling.enabled, enabling.enabling_degree) == (True, 1)
    assert taken(net) == {"x": [0], "carrier": [1], "xs": [0, 1]}


def test_the_enabling_degree_counts_from_the_first_binding():
    """The first firing takes ``x`` of 2 with the second bay and both of ``xs``, which
    leaves none for another; two could start only from an ``x`` of 1 first."""
    net = yard([2, 1, 1], ("x", "carrier", "xs"), as_many, auto_concurrency=3)
    assert TransitionStatuses.of(net, "T").enabling.enabling_degree == 1


def test_what_the_first_binding_leaves_behind_is_told_by_the_carrier_it_took():
    net = yard([2], ("x", "carrier", "xs"), as_many, xs=(11, 12, 13))
    second = net.place("Carriers").token_ids[1]
    asyncio.run(NetOperations.fire(net, "T"))
    (told,) = NetOperations.firings_reserved(net)[0].left_behind
    assert (told.arc, told.left, told.limit) == ("xs", 1, "room")
    assert told.place.path[0].token == second


def test_no_binding_is_told_with_the_oldest_carrier_s_room():
    net = yard([3], ("x", "carrier", "xs"), as_many, xs=(11, 12, 13))
    assert not TransitionStatuses.of(net, "T").enabling.enabled
    transition = net.transition_named("T")
    assert transition is not None
    assert "of net 'bay 0'" in (PlaceLimits.why_held_back(net, transition, NetOperations.maps(net)) or "")


def test_a_binding_function_that_decides_the_carrier_is_handed_every_one_with_room():
    handed = []

    def last(carrier: Candidates[Net]) -> dict[str, list[Net]]:
        handed.append([net.template for net in carrier])
        return {"carrier": [carrier[-1]]}

    net = yard([], ("carrier", "xs"), binding=last)
    handed.clear()
    assert taken(net) == {"carrier": [1], "xs": [0, 1]}
    assert handed == [["bay 0", "bay 1"]]


def test_a_binding_function_that_needs_two_carriers_to_choose_from_enables_its_transition():
    def among_two(carrier: Candidates[Net]) -> Optional[dict[str, list[Net]]]:
        return {"carrier": [carrier[-1]]} if len(carrier) == 2 else None

    net = yard([], ("carrier", "xs"), binding=among_two)
    assert TransitionStatuses.of(net, "T").enabling.enabled
    assert taken(net) == {"carrier": [1], "xs": [0, 1]}


def test_a_carrier_the_function_leaves_to_the_engine_bounds_the_arc_that_follows_it():
    """The binding function decides ``x`` alone; the engine's pick of ``carrier`` goes on
    to the second bay where the function says nothing can move with the first."""
    def two(x: Candidates[int]) -> dict[str, list[int]]:
        return {"x": [x[0]]}

    assert taken(yard([2, 1], ("x", "carrier", "xs"), as_many, two)) == {"x": [0], "carrier": [1], "xs": [0, 1]}
