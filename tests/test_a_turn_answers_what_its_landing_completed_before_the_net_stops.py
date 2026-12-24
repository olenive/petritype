"""Where a turn of the protocol runner's run ends a firing a request waits for, and the
turn then stops the net, the answer comes before the ``execution_stopped``, with
``running: true``, whatever stops it: a choice that fails, nothing left to fire, something
it waits for, or its ``until`` (PROTOCOL.md §6.3).

The firing is out of time, which a turn is the first to find: what has returned lands
before the turn. Its function never ends of itself; the clock reads a source moved by hand."""

import asyncio
from typing import Any

import pytest

from petritype import Arcs, Guards, ManualTime, Net, NetOperations, Place, Timings, Transition, petri_net
from tests.test_a_run_until_an_instant_ends_alike_on_either_clock import MOVING, NINE, SECOND, STILL
from tests.test_runner_owner import Harness, methods

pytestmark = pytest.mark.asyncio


class Shop:
    """``Orders -(Pack)-> Packed``, async, which runs on for good, switched off as it fails so
    that its failure stops no run; and ``Packed
    -(Ship)-> Shipped``, inline, whose guard raises, where it ``ships`` the parcel there."""

    def __init__(self, clock: dict, *more: Any, ships: bool = False) -> None:
        async def pack(order: int) -> int:
            await asyncio.Event().wait()
            return order

        def ship(parcel: int) -> int:
            return parcel

        def fits(parcel: int) -> bool:
            raise LookupError("the scale broke")

        @petri_net(name="shop")
        def build() -> Net:
            shipping = [
                Place("Shipped", int),
                Transition("Ship", ship, guard=Guards.function(fits), inputs=[Arcs.take("parcel", "Packed")],
                           outputs=[Arcs.output("parcel", "Shipped")], inline=True),
            ] if ships else []
            return NetOperations.build([
                Place("Orders", int, [7]), Place("Packed", int, [8] if ships else []),
                Transition("Pack", pack, inputs=[Arcs.take("order", "Orders")],
                           outputs=[Arcs.output("order", "Packed")], real_time_limit=5,
                           switched_off_when_failed=True),
                *shipping, *more,
            ], exposed=True)

        self.clock = clock
        self.time = ManualTime(NINE)
        self.h = Harness(build, real_time=self.time)

    async def asked_and_out_of_time(self) -> None:
        """A request waits for ``Pack``, whose limit has passed, no call having looked."""
        loaded = await self.h.send("load", {"net": "shop", "params": {}, "threads": 4, "clock": self.clock}, land=False)
        assert "result" in loaded[-1], loaded
        assert "result" not in methods(await self.h.send("fire", {"transition": "Pack", "wait": True}, land=False))
        await asyncio.sleep(0)  # it begins
        self.time.move_on(5 * SECOND)

    def stop_after_answer(self, lines: list[dict]) -> dict:
        """The stop's params, the last line, the answer to the ``fire`` just before."""
        for launch in self.h.pending:
            launch.coroutine.close()  # the wake, which nothing here awaits
        assert methods(lines)[-2:] == ["result", "execution_stopped"], methods(lines)
        answer = lines[-2]
        assert answer["id"] == "2" and answer["result"]["running"] is True
        assert [each["status"] for each in answer["result"]["firings"]] == ["failed"]
        return lines[-1]["params"]


@pytest.mark.parametrize("until", [None, "2026-12-12T09:00:05.000Z"], ids=["no until", "at until"])
async def test_a_turn_whose_choice_fails_answers_what_it_ended_first(until):
    shop = Shop(MOVING, ships=True)
    await shop.asked_and_out_of_time()
    lines = await shop.h.send("start", {} if until is None else {"until": until}, land=False)
    found = shop.stop_after_answer(lines)
    assert (found["reason"], found["error_type"], found["message"]) == (
        "transition_failed", "LookupError", "the scale broke",
    )


async def test_a_turn_that_leaves_nothing_to_fire_answers_what_it_ended_first():
    shop = Shop(STILL)
    await shop.asked_and_out_of_time()
    assert shop.stop_after_answer(await shop.h.send("start", land=False))["reason"] == "no_enabled_transitions"


async def test_a_turn_at_until_answers_what_it_ended_first():
    shop = Shop(MOVING)
    await shop.asked_and_out_of_time()
    lines = await shop.h.send("start", {"until": "2026-12-12T09:00:05.000Z"}, land=False)
    assert shop.stop_after_answer(lines)["reason"] == "until_reached"


async def test_a_turn_that_leaves_the_net_waiting_answers_what_it_ended_first():
    def ping(cup: int) -> int:
        return cup

    shop = Shop(
        STILL, Place("Cups", int, [1]),
        Transition("Ping", ping, inputs=[Arcs.take("cup", "Cups")], outputs=[Arcs.output("cup", "Cups")],
                   timing=Timings.after(5 * SECOND), inline=True),
    )
    await shop.asked_and_out_of_time()
    found = shop.stop_after_answer(await shop.h.send("start", land=False))
    assert (found["reason"], found["waiting"]["transition"]) == ("waiting", "Ping")
