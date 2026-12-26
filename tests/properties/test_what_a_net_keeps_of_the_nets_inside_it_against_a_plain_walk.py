"""Whatever is done to a tree of nets, in whatever order, what each net keeps of the nets
one level inside it (``Within``) is what a plain walk over its places finds
(``agrees``), and the protocol runner knows the nets that walk finds and those a firing
holds, and no other."""

from __future__ import annotations

import asyncio
import datetime
from typing import Any

import pytest
from hypothesis import given, strategies as st

from petritype import (
    Arcs, Clock, ManualTime, NestedNets, Net, NetOperations, PetritypeError, Place, SubnetPlace, Timings, Transition, petri_net,
)
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from tests.test_what_a_net_keeps_of_the_nets_inside_it import MINUTE, NINE, agrees, everything, fails, same

pytestmark = pytest.mark.property

MOVES = (
    "put", "take", "remove", "replace", "duplicate", "move", "back", "break", "hold", "launch_hold", "cancel_hold",
    "reserve", "launch", "cancel", "again", "cancel_all", "advance", "deep_in", "deep_out",
)
STEPS = st.lists(st.tuples(st.sampled_from(MOVES), st.integers(0, 7)), max_size=14)


def small() -> Net:
    """``Wait`` waits for its launch and ``Again`` for its next try."""
    return NetOperations.build([
        Place("In", int, [1, 2, 3, 4], port=True), Place("Out", int, port=True),
        Transition("Wait", same, inputs=[Arcs.take("token", "In")], outputs=[Arcs.output("same", "Out")],
                   waits_for_launch=True, inline=True, auto_concurrency=2),
        Transition("Again", fails, inputs=[Arcs.take("token", "In")], outputs=[Arcs.output("same", "Out")],
                   inline=True, tries=3, wait_between_tries=Timings.after(MINUTE)),
    ], exposed=True)


def middle(nets: int) -> Net:
    return NetOperations.build([
        Place("Shelf", Net, [small() for _ in range(nets)], nested=True, stepping="passive", port=True),
        SubnetPlace("Desk", small(), stepping="passive"),
    ], exposed=True)


def outer() -> Net:
    moving: dict[str, Any] = {
        "inputs": [Arcs.take("token", "Floor")], "outputs": [Arcs.output("same", "Yard")], "inline": True,
    }
    return NetOperations.build([
        Place("Floor", Net, [middle(2), middle(0), middle(1)], nested=True, stepping="passive", port=True),
        SubnetPlace("Desk", middle(1), stepping="passive"),
        Place("Yard", Net, nested=True, stepping="passive", port=True),
        Transition("Move", same, **moving),
        Transition("Break", fails, **moving),
        Transition("Hold", same, waits_for_launch=True, **moving),
    ], exposed=True, clock=Clock.simulated(NINE))


async def apply(net: Net, move: str, at: int) -> None:
    """One step, on the net or the token ``at`` picks; one the library refuses, as it
    may as things stand, changes nothing."""
    inside = [inner for _path, inner, _around in everything(net)]
    small_ones = [inner for inner in inside if inner.transitions]
    inner = small_ones[at % len(small_ones)] if small_ones else None
    middles = [each for each in inside if not each.transitions]
    ids = net.place("Floor").token_ids
    token = ids[at % len(ids)] if ids else -1
    try:
        match move:
            case "put":
                NestedNets.put(net, "Floor", [middle(at % 3)])
            case "take":
                NestedNets.take(net, "Floor", at % 3)
            case "remove":
                NestedNets.remove(net, "Floor", token)
            case "replace":
                NestedNets.replace(net, "Floor", token, middle(at % 2))
            case "duplicate" if ids:
                NestedNets.put(net, "Floor", [NestedNets.duplicate(net.place("Floor").tokens[ids.index(token)])])
            case "move":
                await NetOperations.fire(net, "Move")
            case "back":
                NestedNets.put(net, "Floor", NestedNets.take(net, "Yard"))
            case "break":
                await NetOperations.fire(net, "Break")
            case "hold":
                await NetOperations.fire(net, "Hold")
            case "launch_hold":
                await NetOperations.launch(net, "Hold")
            case "cancel_hold":
                await NetOperations.cancel(net, "Hold")
            case "cancel_all":
                await NetOperations.cancel_in_flight(net)
            case "advance":
                NetOperations.advance(net, by=MINUTE)
                await NetOperations.catch_up(net)
            case "deep_in" if middles:
                NestedNets.put(middles[at % len(middles)], "Shelf", [small()])
            case "deep_out" if middles:
                NestedNets.take(middles[at % len(middles)], "Shelf")
            case "reserve" if inner is not None:
                await NetOperations.fire(inner, "Wait")
            case "launch" if inner is not None:
                await NetOperations.launch(inner, "Wait")
            case "cancel" if inner is not None:
                await NetOperations.cancel(inner, "Wait")
            case "again" if inner is not None:
                await NetOperations.fire(inner, "Again")
    except (PetritypeError, ValueError, LookupError):
        pass


@given(steps=STEPS)
def test_what_each_net_keeps_is_what_a_plain_walk_finds(steps: list[tuple[str, int]]):
    async def go() -> None:
        net = outer()
        seen = {inner.net_id: inner for _path, inner, _around in everything(net)}
        for move, at in steps:
            await apply(net, move, at)
            seen.update((inner.net_id, inner) for _path, inner, _around in everything(net))
            agrees(net, list(seen.values()))

    asyncio.run(go())


@given(steps=STEPS)
def test_the_runner_knows_the_nets_a_plain_walk_finds_and_those_a_firing_holds(steps: list[tuple[str, int]]):
    @petri_net(name="hall")
    def factory() -> Net:
        return outer()

    async def go() -> None:
        owner = Owner(
            Registry.from_factories([factory]), real_time=ManualTime(datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)),
        )

        async def ask(number: int, method: str, params: dict) -> dict:
            out = await owner.handle({"id": str(number), "method": method, "params": params})
            for launch in out.launches:
                launch.coroutine.close()
            return out.lines[-1]

        await ask(0, "load", {"net": "hall"})
        loaded = owner._loaded
        assert loaded is not None
        net = loaded.outer.net
        for number, (move, at) in enumerate(steps, start=1):
            await apply(net, move, at)
            await ask(number, "fire", {"transition": "Move"})  # what the step told is told with it
            resting = {inner.net_id for _path, inner, _around in everything(net)}
            held = {
                inner.net_id
                for flight in net._live.values() for tokens in flight.firing_ids.taken.values() for token in tokens
                for inner in (token, *[inner for _path, inner, _around in everything(token)])
            }
            held |= {
                token.net_id for each in (net, *[inner for _path, inner, _around in everything(net)])
                for flight in each._live.values() for tokens in flight.firing_ids.taken.values()
                for token in tokens if isinstance(token, Net)
            }
            assert resting <= set(loaded.inner) <= resting | held

    asyncio.run(go())
