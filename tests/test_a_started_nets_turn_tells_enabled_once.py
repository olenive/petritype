"""A started net's turn, and a request's own call, tell ``enabled`` once, after the last change
each makes, with what changed since the last one told: never one after each change within it
(PROTOCOL.md §7.2).

No test waits by time: the clocks read a source moved by hand, and a function on a thread
waits at a gate the test opens."""

import datetime
import threading

import pytest

from petritype import (
    Arcs, ExternalState, Guards, ManualTime, Net, NetOperations, Place, Timings, Transition, petri_net,
)
from tests.test_a_wait_that_failed_at_a_parameter_ends_its_firing_whatever_call_comes_next import close
from tests.test_runner_owner import Harness, methods, result

pytestmark = pytest.mark.asyncio

NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
MOVING = {"kind": "simulated", "start": "2026-12-24T09:00:00.000Z", "rate": 1}


class Shop:
    """``Open``, whose first try is declined, the next due a minute after, waits at a gate on its
    second, or is declined again where ``fails``, inline, or opens at once where ``inline``; ``Mix``, on a thread too, waits at the gate.
    ``Look`` has a guard that reads external state, and raises once ``broken``."""

    def __init__(self, *, fails: bool = False, inline: bool = False) -> None:
        self.gate, self.source, self.tries, self.broken = threading.Event(), ManualTime(NINE), 0, False

        self.inline = inline

        def opens(door: int) -> None:
            self.tries += 1
            if self.tries == 1 or fails:
                raise ValueError("declined")
            assert inline or self.gate.wait(5)

        def mixes(bowl: int) -> None:
            assert self.gate.wait(5)

        def allows(glass: int) -> bool:
            if self.broken:
                raise RuntimeError("the guard broke")
            return False

        @petri_net(name="shop")
        def shop() -> Net:
            return NetOperations.build([
                Place("Doors", int, [1]), Place("Bowls", int, [1, 2]), Place("Glasses", int, [1]),
                Transition("Open", opens, inputs=[Arcs.take("door", "Doors")], tries=2, wait_between_tries=Timings.after(MINUTE),
                           inline=fails or inline),
                Transition("Mix", mixes, inputs=[Arcs.take("bowl", "Bowls")], auto_concurrency=2),
                Transition("Look", lambda glass: None, inputs=[Arcs.take("glass", "Glasses")], guard=Guards.function(allows),
                           reads_external_state=ExternalState(what="the shelf")),
            ], exposed=True)

        self.h = Harness(shop, real_time=self.source)

    async def due(self) -> None:
        """Loaded, with ``Open``'s second try due and nothing that has looked at it."""
        assert "result" in (await self.h.send("load", {"net": "shop", "threads": 8, "clock": MOVING}))[-1]
        lines = await self.h.send("fire", {"transition": "Open", "wait": not self.inline}, land=False)
        while "try_failed" not in methods(lines):
            lines = await self.h.land(again=False)
        assert self.tries == 1
        self.source.move_on(MINUTE)

    async def end(self) -> None:
        self.gate.set()
        net = self.h.owner._loaded.outer.net
        await NetOperations.cancel_in_flight(net)
        close(self.h)


def in_use(line: dict) -> int:
    return sum(count for _per_thread, count in line["params"]["threads"]["in_use"])


async def test_a_turn_that_launches_a_due_try_and_then_fires_tells_one():
    shop = Shop(inline=True)
    await shop.due()
    lines = await shop.h.send("start", land=False)
    assert methods(lines) == ["result", "try_launched", "landed", "launched", "enabled"]
    launched, enabled = lines[-2:]
    assert launched["params"]["transition"] == "Mix"
    assert enabled["params"]["marking_stamp"] == launched["params"]["marking_stamp"]
    assert in_use(enabled) == 1 and list(enabled["params"]["transitions"]) == ["Mix"], "all that changed since the last"
    await shop.end()


async def test_a_turn_that_launches_a_due_try_on_a_thread_fires_nothing_beside_it_and_tells_one():
    shop = Shop()
    await shop.due()
    lines = await shop.h.send("start", land=False)
    assert methods(lines) == ["result", "try_launched", "enabled"]
    assert in_use(lines[2]) == 1 and lines[2]["params"]["transitions"] == {}
    await shop.end()


async def test_a_turn_that_changes_the_net_and_whose_choice_then_fails_tells_one_before_the_stop():
    shop = Shop(inline=True)
    await shop.due()
    shop.broken = True
    lines = await shop.h.send("start", land=False)
    assert methods(lines) == ["result", "try_launched", "landed", "enabled", "execution_stopped"]
    assert lines[-2]["params"]["transitions"]["Look"]["enabling_failed"] and "the guard broke" in lines[-1]["params"]["message"]
    await shop.end()


async def test_a_turn_whose_due_try_fails_for_good_tells_one_before_the_stop_and_fires_nothing():
    shop = Shop(fails=True)
    assert "result" in (await shop.h.send("load", {"net": "shop", "threads": 8, "clock": MOVING}))[-1]
    await shop.h.send("fire", {"transition": "Open"}, land=False)
    shop.source.move_on(MINUTE)
    lines = await shop.h.send("start", land=False)
    assert methods(lines) == ["result", "try_launched", "failed", "enabled", "execution_stopped"]
    assert lines[3]["params"]["transitions"]["Open"]["enabling_degree"] == 1, "its token is back"
    await shop.end()


@pytest.mark.parametrize("request_", ["fire", "step"])
async def test_a_request_s_own_call_tells_one(request_: str):
    """It launches the due try, and then ``Mix``, twice for a step."""
    shop = Shop()
    await shop.due()
    lines = await shop.h.send(request_, {"transition": "Mix"} if request_ == "fire" else {}, land=False)
    launches = ["launched"] if request_ == "fire" else ["launched", "launched"]
    assert methods(lines) == ["try_launched", *launches, "enabled", "result"]
    assert in_use(lines[-2]) == 1 + len(launches)
    assert len(result(lines)["firings"]) == len(launches)
    await shop.end()
