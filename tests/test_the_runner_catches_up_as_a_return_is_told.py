"""The runner told of an abandoned function's return catches up as its wake does: each
net with a firing in flight or between tries, so that a try due in a net inside, held
while the function ran (``rules/firing.md`` 19), launches as the return is told. No
timer is set for a try already due, so nothing else would wake the runner for it.

Transition functions wait at gates the test opens; a return is awaited by the
runner's own ``returning``; real time, which the loaded net's clock reads, moves only
by hand. No test waits by time."""

import asyncio
import datetime
import threading

import pytest

from petritype import Arcs, ManualTime, Net, NetOperations, Place, Transition, petri_net
from tests.test_a_firing_s_thread_is_held_until_its_result_has_landed import Gates
from tests.test_runner_owner import Harness, result
from firing_helpers import after_its_turn

NINE = datetime.datetime(2026, 12, 20, 9, 0, tzinfo=datetime.timezone.utc)


class Slow:
    """``Slow``'s transition function: it says it has begun, then waits at ``gate``."""

    def __init__(self) -> None:
        self.begun, self.gate = threading.Event(), threading.Event()

    def function(self, x: int) -> int:
        self.begun.set()
        assert self.gate.wait(5), "the test never opened the gate"
        return x


def kiln_and_tills(gates: Gates, slow: Slow):
    """The loaded net: in a token at ``Tills`` a net whose ``Charge``, on a thread, of
    two tries a second apart, raises on its first call; and ``Slow``, on a thread, whose
    real-time limit is five seconds."""

    @petri_net(name="kiln-and-tills")
    def kiln() -> Net:
        inner = NetOperations.build([
            Place("Orders", int, [1]), Place("Paid", int),
            Transition("Charge", gates.function, inputs=[Arcs.take("x", "Orders")],
                       outputs=[Arcs.output("y", "Paid")], tries=2),
        ])
        return after_its_turn(NetOperations.build([
            Place("Tills", Net, [inner], nested=True), Place("Jobs", int, [5]), Place("Done", int),
            Transition("Slow", slow.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")],
                       real_time_limit=5),
        ]))

    return kiln


def nested_methods(lines: list[dict]) -> list[str]:
    return [line["params"]["event"]["method"] for line in lines if line.get("method") == "nested"]


@pytest.mark.asyncio
async def test_a_try_due_inside_launches_as_the_return_that_held_it_is_told():
    """``Charge``'s first call raises, inside, and ``Slow`` launches. Real time moves
    five seconds on: the wake fails ``Slow``, abandoning its function, and finds the
    next try of ``Charge`` due, held while the function runs. Once ``Slow`` returns, the
    runner told of it tells ``function_returned`` and launches the try, which lands."""
    source = ManualTime(NINE)
    gates, slow = Gates(1, fails=(1,)), Slow()
    gates.open[1].set()
    h = Harness(kiln_and_tills(gates, slow), real_time=source)
    await h.loaded("kiln-and-tills", threads=2)
    told = await h.send("fire", {}, land=False)
    assert nested_methods(told)[0] == "launched", "Charge launched inside"
    lines = await h._follow(await h.owner.completed(await h.pending.pop(0).coroutine), False)
    assert "try_failed" in nested_methods(lines), "its first call raised"
    timer = h.pending.pop(0)  # woken as its next try comes due
    lines = await h.send("fire", {"transition": "Slow"}, land=False)
    assert [line.get("method") for line in lines].count("launched") == 1
    assert not h.pending, "one wake does for every firing"
    assert await asyncio.to_thread(slow.begun.wait, 5), "Slow never began"

    source.move_on(datetime.timedelta(seconds=5))
    lines = await h._follow(await h.owner.completed(await timer.coroutine), False)
    [failed] = [line for line in lines if line.get("method") == "failed"]
    assert (failed["params"]["kind"], failed["params"]["abandoned"]) == ("timed_out", True)
    assert "try_launched" not in nested_methods(lines), "the try waits while Slow's function runs"
    assert not h.pending, "no wake for a try already due"
    assert len(h.returning) == 1

    slow.gate.set()
    lines = await h.returned()
    assert "function_returned" in [line.get("method") for line in lines]
    assert "try_launched" in nested_methods(lines), "the try launches as the return is told"
    assert "landed" in nested_methods(lines), "its second call charged"
    state = result(await h.send("get_state", {}, land=False))
    assert (state["threads"]["in_use"], state["abandoned"]) == ([], [])
