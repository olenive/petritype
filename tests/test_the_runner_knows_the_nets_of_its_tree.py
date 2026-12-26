"""The protocol runner keeps a record of each net of the loaded net's tree, at any depth
(``_Loaded.inner``): from the batch of events that brought it in, taken in walk order,
until the batch after which it rests nowhere and no firing holds it. It looks only at the
nets that moved since the batch before (``Owner._know_moved``)."""

import datetime
from typing import Any

import pytest

from petritype import Arcs, ManualTime, NestedNets, Net, NetOperations, Place, Transition, petri_net
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry

pytestmark = pytest.mark.asyncio


def small() -> Net:
    return NetOperations.build([Place("In", int, port=True)], exposed=True)


def crate(*nets: Net) -> Net:
    return NetOperations.build([
        Place("Shelf", Net, list(nets), nested=True, stepping="passive", port=True),
    ], exposed=True)


@petri_net(name="hall")
def hall() -> Net:
    return NetOperations.build([
        Place("Floor", Net, [crate(small())], nested=True, stepping="passive", port=True),
        Place("Yard", Net, nested=True, stepping="passive", port=True),
        Place("Ready", int, [0]),
        Transition("Beat", lambda x: x + 1, inline=True,
                   inputs=[Arcs.take("x", "Ready")], outputs=[Arcs.output("y", "Ready")]),
        Transition("Hold", lambda net: net, inline=True, waits_for_launch=True,
                   inputs=[Arcs.take("net", "Floor")], outputs=[Arcs.output("same", "Yard")]),
        Transition("Eat", lambda net: None, inline=True, inputs=[Arcs.take("net", "Yard")]),
    ], exposed=True)


class Hall:
    def __init__(self) -> None:
        self.owner = Owner(
            Registry.from_factories([hall]),
            real_time=ManualTime(datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)),
        )

    async def ask(self, method: str, **params: Any) -> None:
        out = await self.owner.handle({"id": "1", "method": method, "params": params})
        for launch in out.launches:
            launch.coroutine.close()
        assert "result" in out.lines[-1], out.lines[-1]

    @property
    def net(self) -> Net:
        assert self.owner._loaded is not None
        return self.owner._loaded.outer.net

    @property
    def known(self) -> list[int]:
        assert self.owner._loaded is not None
        return list(self.owner._loaded.inner)


async def test_nets_that_come_in_together_are_known_in_walk_order_with_those_inside_them():
    one = Hall()
    await one.ask("load", net="hall")
    [first] = one.net.place("Floor").tokens
    [inside] = first.place("Shelf").tokens
    assert one.known == [first.net_id, inside.net_id]
    late, later, within, deep = small(), small(), small(), small()
    second = crate(within)
    NestedNets.put(one.net, "Yard", [late, later])
    NestedNets.put(first, "Shelf", [deep])
    NestedNets.put(one.net, "Floor", [second])
    await one.ask("fire", transition="Beat")
    assert one.known[2:] == [each.net_id for each in (deep, second, within, late, later)]


async def test_a_net_a_firing_holds_is_known_until_the_firing_lets_go_of_it_and_so_are_those_inside():
    one = Hall()
    await one.ask("load", net="hall")
    [first] = one.net.place("Floor").tokens
    [inside] = first.place("Shelf").tokens
    both = [first.net_id, inside.net_id]
    await one.ask("fire", transition="Hold")
    assert not one.net.place("Floor").tokens and one.known == both, "reserved with its token"
    await one.ask("fire", transition="Beat")
    assert one.known == both, "and still, as other firings land"
    await one.ask("launch", transition="Hold")
    assert list(one.net.place("Yard").tokens) == [first] and one.known == both, "at rest again"
    await one.ask("fire", transition="Eat")
    assert one.known == [], "gone with its token"


async def test_a_net_taken_out_deep_down_is_forgotten_and_one_that_only_moved_is_not():
    one = Hall()
    await one.ask("load", net="hall")
    [first] = one.net.place("Floor").tokens
    [inside] = first.place("Shelf").tokens
    NestedNets.put(one.net, "Yard", NestedNets.take(first, "Shelf"))
    await one.ask("fire", transition="Beat")
    assert sorted(one.known) == sorted([first.net_id, inside.net_id])
    NestedNets.take(one.net, "Yard")
    await one.ask("fire", transition="Beat")
    assert one.known == [first.net_id]
