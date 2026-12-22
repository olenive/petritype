"""A transition function's writes and a place's minimum (rules/places.md, rule 19).

A transition function's write into a net its token carries is refused as it is made
where it would take a place over its capacity, counting the transition function's
earlier writes, and no longer for the place's minimum. As the firing lands, before
anything lands, each place the transition function wrote to is judged on the whole of
its writes there: where they would leave fewer tokens present than before and fewer than
the minimum, the firing fails, of kind ``result`` as one whose transition function put
fewer than a reach entry's least, nothing lands and its tokens go back. So a removal may
be made good by a later put.

``Shift`` takes the truck at ``Dock`` and passes it on; its transition function writes
into the truck's ``Driver``, which keeps 1 (and into ``Mate`` likewise, where two places
are written). Each way a transition function removes is tried: ``NestedNets.take`` and
``remove``, and the ``Remove`` and ``SetTokens`` commands.
"""

import asyncio
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BelowMinimumError, Enabling, NestedNets, Net, NetOperations, NotEnabledError, PassOn, Place, Remove,
    RunContext, Runner, Transition, TransitionStatuses,
)
from petritype.core.firings import FiringOutcome
from petritype.runtime import SetTokens

SAID = (
    "landing the transition function's writes into net 'Truck' is refused: place '{place}' keeps 1, and it would be "
    "left with {left} of the {present} present. A transition function's removal is checked against the minimum as its "
    "firing lands, so a function that removes puts others there before it returns"
)


def truck(capacity: Optional[int] = 2, drivers: tuple = ("old",), mates: Optional[tuple] = None) -> Net:
    """A truck whose ``Driver`` keeps 1, with the capacity given, and, with ``mates``,
    a ``Mate`` alike."""
    places = [Place("Driver", str, list(drivers), port=True, capacity=capacity, minimum=1)]
    if mates is not None:
        places.append(Place("Mate", str, list(mates), port=True, capacity=capacity, minimum=1))
    return NetOperations.build(places, template="Truck")


def strictly(net: Net, command: Any) -> int:
    """``command`` applied by the runtime under ``strict``, as a transition function drains its input."""
    inbox: asyncio.Queue = asyncio.Queue()
    inbox.put_nowait(command)
    return Runner.drain_inbox(RunContext(net=net, inbox=inbox, strict=True))


def oldest(net: Net, place: str) -> int:
    return net.place(place).token_ids[0]


# Each way a transition function removes the oldest token of a place, or, for SetTokens,
# every token.
REMOVALS: dict[str, Callable[[Net, str], Any]] = {
    "a take": lambda net, place: NestedNets.take(net, place),
    "a removal": lambda net, place: NestedNets.remove(net, place, oldest(net, place)),
    "a Remove": lambda net, place: strictly(net, Remove(place, oldest(net, place))),
    "a SetTokens": lambda net, place: strictly(net, SetTokens(place, [])),
}


def depot(carried: Net, function: Callable[[Net], None], places: tuple = ("Driver",), **arc: Any) -> Net:
    """``Shift`` takes the truck at ``Dock``, its reach naming ``places`` with a most of
    1 put and any number removed, runs ``function`` on it and passes it on."""

    def shift(truck: Net) -> PassOn:
        function(truck)
        return PassOn(truck)

    reaches = tuple(Arcs.reach(place, at_most=1, removes_at_most="any") for place in places)
    return NetOperations.build([
        Place("Dock", Net, [carried], nested=True, stepping="passive"),
        Transition("Shift", shift, inline=True, inputs=[Arcs.take("truck", "Dock", reaches=reaches, **arc)],
                   outputs=[Arcs.output("truck", "Dock", passes_on="truck")]),
    ])


def shift(net: Net) -> FiringOutcome:
    async def go() -> FiringOutcome:
        firing = await NetOperations.fire(net, "Shift", wait=True)
        assert firing.outcome is not None
        return firing.outcome

    return asyncio.run(go())


def failed_short(net: Net, carried: Net, place: str, present: int = 1, left: int = 0) -> None:
    """``Shift`` fails as it lands, for the minimum of ``place``; nothing lands, and
    the truck is back at ``Dock``."""
    marking = {name: (carried.place(name).tokens, carried.place(name).token_ids) for name in ("Driver", "Mate")
               if carried.place_named(name) is not None}
    outcome = shift(net)
    assert not outcome.landed and outcome.kind == "result", outcome
    cause = outcome.error.__cause__ if outcome.error is not None else None
    assert isinstance(cause, BelowMinimumError), cause
    assert str(cause) == SAID.format(place=place, left=left, present=present)
    assert (cause.place, cause.minimum, cause.present, cause.left) == (place, 1, present, left)
    assert {name: (carried.place(name).tokens, carried.place(name).token_ids) for name in marking} == marking
    assert net.place("Dock").tokens == [carried]


# --- the three rows -----------------------------------------------------------------------------------


@pytest.mark.parametrize("how", REMOVALS)
def test_a_removal_made_good_by_a_later_put_lands(how):
    """The swap: the old driver out, then the new one in. Refused at the removal until
    now."""
    caught: list[Exception] = []

    def function(carried: Net) -> None:
        try:
            REMOVALS[how](carried, "Driver")
        except BelowMinimumError as error:
            caught.append(error)
        NestedNets.put(carried, "Driver", ["new"])

    carried = truck()
    outcome = shift(depot(carried, function))
    assert caught == [] and outcome.landed, outcome
    assert carried.place("Driver").tokens == ["new"]


@pytest.mark.parametrize("how", REMOVALS)
def test_a_put_then_a_removal_lands_where_the_place_has_room(how):
    def function(carried: Net) -> None:
        NestedNets.put(carried, "Driver", ["new"])
        REMOVALS[how](carried, "Driver")

    carried = truck()
    assert shift(depot(carried, function)).landed
    assert carried.place("Driver").tokens == ["new"]


@pytest.mark.parametrize("how", REMOVALS)
def test_a_removal_alone_below_the_minimum_fails_the_firing_as_it_lands(how):
    """The transition function's removal is not refused, so a transition function that
    would have caught the refusal gets none; the firing fails as it lands."""
    caught: list[Exception] = []

    def function(carried: Net) -> None:
        try:
            REMOVALS[how](carried, "Driver")
        except BelowMinimumError as error:
            caught.append(error)

    carried = truck()
    failed_short(depot(carried, function), carried, "Driver")
    assert caught == [], "nothing refused at the removal"


def test_a_set_tokens_that_keeps_as_many_lands_and_one_that_clears_fails_as_it_lands():
    replaced = truck()
    assert shift(depot(replaced, lambda carried: strictly(carried, SetTokens("Driver", ["new"])))).landed
    assert replaced.place("Driver").tokens == ["new"]
    cleared = truck()
    failed_short(depot(cleared, lambda carried: strictly(carried, SetTokens("Driver", []))), cleared, "Driver")


def test_a_removal_of_two_made_good_by_one_put_lands_at_the_minimum():
    def function(carried: Net) -> None:
        NestedNets.take(carried, "Driver", 2)
        NestedNets.put(carried, "Driver", ["new"])

    carried = truck(capacity=3, drivers=("a", "b"))
    assert shift(depot(carried, function)).landed
    assert carried.place("Driver").tokens == ["new"]


# --- several places in one firing -------------------------------------------------------------------


def test_each_place_is_judged_on_its_own_writes_and_the_first_short_is_named():
    def both_made_good(carried: Net) -> None:
        NestedNets.take(carried, "Driver")
        NestedNets.take(carried, "Mate")
        NestedNets.put(carried, "Mate", ["new mate"])
        NestedNets.put(carried, "Driver", ["new driver"])

    carried = truck(mates=("mate",))
    assert shift(depot(carried, both_made_good, places=("Driver", "Mate"))).landed
    assert (carried.place("Driver").tokens, carried.place("Mate").tokens) == (["new driver"], ["new mate"])

    def mate_left_short(carried: Net) -> None:
        NestedNets.take(carried, "Driver")
        NestedNets.take(carried, "Mate")
        NestedNets.put(carried, "Driver", ["new driver"])

    carried = truck(mates=("mate",))
    failed_short(depot(carried, mate_left_short, places=("Driver", "Mate")), carried, "Mate")

    def both_short(carried: Net) -> None:
        NestedNets.take(carried, "Mate")
        NestedNets.take(carried, "Driver")

    carried = truck(mates=("mate",))
    failed_short(depot(carried, both_short, places=("Driver", "Mate")), carried, "Mate")  # the first written


# --- what is unchanged ------------------------------------------------------------------------------


def test_a_swap_at_a_place_of_exactly_one_waits_for_the_room_its_reach_needs():
    """A place of capacity 1 holding its one token has no room for the put the reach
    declares, so ``Shift`` is not enabled: the transition function never runs
    (places.md 4 and 14)."""
    carried = truck(capacity=1)
    net = depot(carried, lambda truck: (NestedNets.take(truck, "Driver"), NestedNets.put(truck, "Driver", ["new"])))
    transition = net.transition_named("Shift")
    assert transition is not None and TransitionStatuses.of(net, transition.name).enabling == Enabling()
    with pytest.raises(NotEnabledError, match="no room in place 'Driver' of net 'Truck', which token 1 of place 'Dock' "
                                              "carries: it has room for 0 and the firing needs 1"):
        shift(net)
    assert carried.place("Driver").tokens == ["old"]


@pytest.mark.parametrize("how", REMOVALS)
def test_a_transition_function_s_removal_in_a_net_inside_the_carried_net_is_refused_as_before(how):
    """One level deeper: a transition function writes only in the net its own token
    carries, so the removal is refused as it is made, whatever the minimum."""
    carried = truck()
    hall = NetOperations.build([Place("Bay", Net, [carried], nested=True, port=True)], template="Hall")

    def function(hall_net: Net) -> None:
        [inside] = hall_net.place("Bay").tokens
        REMOVALS[how](inside, "Driver")

    net = depot(hall, function, places=("Bay",))
    outcome = shift(net)
    assert not outcome.landed and outcome.kind == "transition_function"
    assert "a transition function writes only in the net its own token carries" in str(outcome.error.__cause__)
    assert carried.place("Driver").tokens == ["old"]


# --- a reservation's tokens, and the arc that cancels what is reserved --------------------------------


def reserving(function: Callable[[Net], None], **arc: Any) -> tuple[Net, Net]:
    """The depot around a truck whose ``Drive`` has reserved one of its two drivers,
    ``a``, out of the place, ``b`` present; ``Shift`` runs ``function``."""
    carried = NetOperations.build([
        Place("Driver", str, ["a", "b"], port=True, capacity=3, minimum=1), Place("Road", str),
        Transition("Drive", lambda driver: driver, inputs=[Arcs.take("driver", "Driver")],
                   outputs=[Arcs.output("out", "Road")], waits_for_launch=True),
    ], template="Truck")
    net = depot(carried, function, **arc)
    asyncio.run(NetOperations.fire(carried, "Drive"))
    assert carried.place("Driver").tokens == ["b"] and len(NetOperations.firings_reserved(carried)) == 1
    return net, carried


@pytest.mark.parametrize("arc", [{}, {"cancels_reserved": True}], ids=["passed on", "cancelling what is reserved"])
def test_a_token_out_with_a_reservation_counts_for_nothing_as_the_writes_are_judged(arc):
    """Against its minimum a place counts the tokens present (places.md 7), judged
    before anything lands: a token a reservation took is not counted, even where the
    arc's cancel would put it back as the firing lands."""
    net, carried = reserving(lambda truck: NestedNets.take(truck, "Driver"), **arc)
    failed_short(net, carried, "Driver")
    assert len(NetOperations.firings_reserved(carried)) == 1, "a firing that fails cancels nothing"


def test_a_removal_made_good_lands_before_the_cancel_puts_the_reserved_token_back():
    def function(truck: Net) -> None:
        NestedNets.take(truck, "Driver")
        NestedNets.put(truck, "Driver", ["c"])

    net, carried = reserving(function, cancels_reserved=True)
    assert shift(net).landed
    assert NetOperations.firings_reserved(carried) == ()
    assert carried.place("Driver").tokens == ["a", "c"]
