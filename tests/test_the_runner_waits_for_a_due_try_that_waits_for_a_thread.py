"""A ``fire`` that waits for its firing's end, on a clock that stands still, answers
with the firing between tries, unless its try is due and waits for a thread
(``rules/firing.md`` 27, PROTOCOL.md §6.3 Tries): then the answer waits until a
thread is given back and the try launches, and carries the try's end. The clock
stands still and transition functions wait at gates the test opens."""

import threading
from datetime import timedelta

import pytest

from petritype import Arcs, Net, NetOperations, Place, Timings, Transition, petri_net
from tests.test_runner_owner import Harness, methods
from tests.test_the_wire_tells_the_clock import STILL, at

pytestmark = pytest.mark.asyncio


class Declined(Exception):
    """The card was declined."""


def declined_first(gate: threading.Event | None = None):
    """A function on a thread that, the first time, waits for ``gate`` where given
    and is declined; then charges."""
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            if gate is not None:
                assert gate.wait(5), "the test never opened the gate"
            raise Declined("declined")
        return order

    return charge


def pair(gate: threading.Event, late_wait: int = 0):
    """``Early`` tries again 10 seconds after its first try fails; ``Late``, held at
    ``gate`` on its first try, ``late_wait`` seconds after, at once unless given."""

    @petri_net(name="pair")
    def build() -> Net:
        return NetOperations.build([
            Place("A", int, [1]), Place("B", int, [2]), Place("Done", int),
            Transition("Early", declined_first(), inputs=[Arcs.take("order", "A")], outputs=[Arcs.output("y", "Done")],
                       tries=2, wait_between_tries=Timings.after(timedelta(seconds=10))),
            Transition("Late", declined_first(gate), inputs=[Arcs.take("order", "B")], outputs=[Arcs.output("y", "Done")],
                       tries=2, wait_between_tries=Timings.after(timedelta(seconds=late_wait))),
        ], exposed=True)

    return build


def told(lines: list[dict]) -> list[str]:
    """Each line as what it tells of which firing, or the answer."""
    found = []
    for line in lines:
        if "method" in line:
            params = line["params"]
            found.append(f"{line['method']} {params.get('firing', '')}".strip())
        elif "result" in line:
            found.append(f"answer {line['id']}")
    return [each for each in found if not each.startswith("enabled")]


async def test_a_wait_on_a_clock_that_stands_still_waits_for_a_try_due_that_waits_for_a_thread():
    """With one thread, ``Early`` (firing 1) is between tries; ``Late`` (firing 2),
    fired with ``wait``, holds the thread while the clock is moved to ``Early``'s try.
    ``Late``'s first try fails, its next due at once, with ``Early``'s: the lower id
    takes the thread, and ``Late``'s try waits for it. The answer waits for ``Late``'s
    try, launched once ``Early`` has landed, and carries its landing."""
    gate = threading.Event()
    h = Harness(pair(gate))
    assert "result" in (await h.send("load", {"net": "pair", "threads": 1, "clock": STILL}))[-1]
    lines = await h.send("fire", {"transition": "Early"})
    assert told(lines) == ["launched 1", "answer 2", "try_failed 1"], "answered at its launch"
    lines = await h.send("fire", {"transition": "Late", "wait": True}, land=False)
    assert told(lines) == ["launched 2"], "it waits"
    assert "result" in (await h.send("advance", {"by": 10}))[-1]
    gate.set()
    lines = await h.land()
    assert told(lines) == [
        "try_failed 2", "try_launched 1", "landed 1", "try_launched 2", "landed 2", "answer 3",
    ]
    [answer] = [line["result"] for line in lines if "result" in line]
    assert answer["firings"] == [
        {"firing": 2, "transition": "Late", "status": "landed",
         "produced": [{"arc": "y", "place": "Done", "id": answer["firings"][0]["produced"][0]["id"], "label": "2"}]},
    ]
    assert "try_failed" in methods(lines) and lines[0]["params"]["next_try_at"] == at(10)


async def test_a_wait_on_a_clock_that_stands_still_answers_with_a_try_not_yet_due_between_tries():
    """As above, but ``Late``'s next try is due 5 seconds after its first fails: not
    due, it is answered between tries as its first try fails, though the thread is
    taken."""
    gate = threading.Event()
    h = Harness(pair(gate, late_wait=5))
    assert "result" in (await h.send("load", {"net": "pair", "threads": 1, "clock": STILL}))[-1]
    await h.send("fire", {"transition": "Early"})
    await h.send("fire", {"transition": "Late", "wait": True}, land=False)
    assert "result" in (await h.send("advance", {"by": 10}))[-1]
    gate.set()
    lines = await h.land()
    assert told(lines) == ["try_failed 2", "try_launched 1", "answer 3", "landed 1"]
    [answer] = [line["result"] for line in lines if "result" in line]
    assert answer["firings"] == [{"firing": 2, "transition": "Late"}], "between tries: no status"
