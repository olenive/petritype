"""A port of a subnet is one place of two nets. Where a net carried by a token resting in
it changes, at any depth, what either net worked out about that port is worked out
again: the transitions of the subnet, and those of the net around it
(``rules/nets-and-tokens.md`` 14)."""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, Filters, Guards, NestedNets, Net, NetOperations, Place, Port, Priorities, SubnetPlace, Timings,
    Transition, TransitionStatuses,
)


def look(net: Net) -> None:
    return None


def bay(*inside: Net) -> Net:
    return NetOperations.build([
        Place("Bays", int, port=True), Place("Deeper", Net, list(inside), nested=True, stepping="passive", port=True),
    ], exposed=True)


def is_empty(net: Net) -> bool:
    deeper = net.place("Deeper").tokens
    return not net.place("Bays").tokens and all(is_empty(inner) for inner in deeper)


def around(reads: Any, *held: Net, **more: Any) -> Net:
    """``outer``, whose ``O`` reads through ``S`` the port ``Nets``, which ``I`` of the
    subnet reads too."""
    subnet = NetOperations.build([
        Place("Nets", Net, list(held), nested=True, stepping="passive", port=True),
        Transition("I", look, inputs=[Arcs.read("net", "Nets", filter=Filters.function(is_empty))], inline=True),
    ], exposed=True)
    return NetOperations.build([
        SubnetPlace("S", subnet, stepping="passive"), Transition("O", look, inputs=[reads], inline=True, **more),
    ], exposed=True, clock=Clock.simulated(datetime(2026, 12, 12, 9, tzinfo=timezone.utc)))


def filtered() -> Any:
    return Arcs.read("net", Port("S", "Nets"), filter=Filters.function(is_empty))


def enabled(net: Net) -> bool:
    (status,) = TransitionStatuses.of_net(net).values()
    return status.enabling.enabled


@pytest.mark.parametrize("deep", [False, True], ids=["in the net the token carries", "in a net inside that one"])
def test_a_filter_of_the_net_around_is_asked_again(deep):
    innermost = bay()
    held = bay(innermost) if deep else innermost
    outer = around(filtered(), held)
    assert enabled(outer) and enabled(outer.place_named("S").subnet)
    NestedNets.put(innermost, "Bays", [1])
    assert not enabled(outer.place_named("S").subnet)
    assert not enabled(outer)
    NestedNets.take(innermost, "Bays")
    assert enabled(outer) and enabled(outer.place_named("S").subnet)


def test_a_guard_and_a_priority_of_the_net_around_are_asked_again():
    held = bay()
    outer = around(
        Arcs.read("net", Port("S", "Nets")), held, guard=Guards.function(is_empty),
    )
    assert enabled(outer)
    NestedNets.put(held, "Bays", [1])
    assert not enabled(outer)

    held = bay()
    outer = around(
        Arcs.read("net", Port("S", "Nets")), held,
        priority=Priorities.function(lambda net: len(net.place("Bays").tokens), name="load"),
    )
    assert TransitionStatuses.of_net(outer)["O"].priority == 0
    NestedNets.put(held, "Bays", [1, 2])
    assert TransitionStatuses.of_net(outer)["O"].priority == 2


def test_a_timed_transition_of_the_net_around_is_noted_again():
    held = bay()
    outer = around(filtered(), held, timing=Timings.after(timedelta(seconds=5)))
    assert TransitionStatuses.of_net(outer)["O"].due is not None
    NestedNets.put(held, "Bays", [1])
    assert TransitionStatuses.of_net(outer)["O"].due is None
