"""``launched.tokens`` lists the tokens each arc took or read, each arc's oldest first
(PROTOCOL.md §13.5), whatever order a filter over all or a binding function returned
them in; in a batch firing each time's so, in the order of the times. The transition
function is handed them in the same order."""

from typing import Any

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, Filters, Guards, Net, NetOperations, Place, Transition, petri_net,
)
from test_runner_owner import Harness

pytestmark = pytest.mark.asyncio


async def listed(net: Net) -> tuple[list[str], str]:
    """The ids ``launched.tokens`` lists as ``T`` of ``net`` fires, and what its
    transition function was handed, which it gives to ``Out``."""
    @petri_net(name="listing")
    def factory() -> Net:
        return net

    h = Harness(factory)
    await h.loaded("listing")
    lines = await h.send("fire", {"transition": "T", "wait": True})
    [launched] = [line for line in lines if line.get("method") == "launched"]
    return [token["id"] for token in launched["params"]["tokens"]], net.place_named("Out").tokens[0]


def hand_on(xs: list[int]) -> str:
    return "".join(map(str, xs))


def net_of(tokens: list[int], arc: Any, **more: Any) -> Net:
    return NetOperations.build([
        Place("In", int, tokens), Place("Out", str),
        Transition("T", hand_on, inputs=[arc], outputs=[Arcs.output("out", "Out")], inline=True, **more),
    ])


@pytest.mark.parametrize("does", ["take", "read"])
async def test_a_filter_over_all_that_returns_the_newest_first(does):
    def newest_first(tokens: list[int]) -> list[int]:
        return tokens[::-1]

    arc = getattr(Arcs, does)("xs", "In", list_of="all", filter=Filters.over_all(newest_first))
    assert await listed(net_of([1, 2, 3], arc)) == (["1", "2", "3"], "123")


@pytest.mark.parametrize("number", ["all", 3])
async def test_a_binding_function_that_returns_them_in_another_order(number):
    def mixed(xs: Candidates[int]) -> dict[str, list[int]]:
        return {"xs": [xs[2], xs[0], xs[1]]}

    net = net_of([1, 2, 3], Arcs.take("xs", "In", list_of=number), binding_function=BindingFunctions.function(mixed))
    assert await listed(net) == (["1", "2", "3"], "123")


async def test_a_batch_firing_whose_guard_pairs_the_first_with_the_third():
    def two_apart(xs: list[int]) -> bool:
        return xs[1] - xs[0] == 2

    def hand_both_on(xs: list[int]) -> list[str]:
        return [hand_on(xs)] * 2

    net = NetOperations.build([
        Place("In", int, [1, 2, 3, 4]), Place("Out", str),
        Transition("T", hand_both_on, inputs=[Arcs.take("xs", "In", list_of=2)], outputs=[Arcs.output("out", "Out")],
                   inline=True, batch=True, guard=Guards.function(two_apart)),
    ])
    assert await listed(net) == (["1", "3", "2", "4"], "1324")
