"""A step launches ``A`` and then ``B``, both inline; ``A``'s function returns and
``B``'s raises what no firing catches, which ends ``B``'s firing and leaves the call.
``A``, whose function has returned, lands before the error leaves, whatever the call:
a step, a sequential run or a concurrent run, so what has returned loses nothing.
Before, a step left ``A`` in flight for the next call, a sequential run, which launches
one firing a round, landed it, and a concurrent run cancelled it, dropping its result.
What an observer raises as ``A`` lands is noted on the error."""

import asyncio
import threading
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, ExecutionMode, FiringCounts, Landed, Net, NetOperations, Place, RunContext, Runner, SubnetPlace, Transition,
)


class Halt(BaseException):
    """A designer's own error that no firing catches."""


UNCAUGHT: dict[str, Callable[[], BaseException]] = {
    "exits": lambda: SystemExit("B was switched off"),
    "is_interrupted": lambda: KeyboardInterrupt("the potter pressed ctrl-c"),
    "halts": lambda: Halt("the potter halted the kiln"),
}


def kiln(ends: str) -> Net:
    def b(x: int) -> int:
        raise UNCAUGHT[ends]()

    return NetOperations.build([
        Place("InA", int, [1]), Place("OutA", int), Place("InB", int, [2]), Place("OutB", int),
        Transition("A", lambda x: x, inline=True, inputs=[Arcs.take("x", "InA")], outputs=[Arcs.output("y", "OutA")]),
        Transition("B", b, inline=True, inputs=[Arcs.take("x", "InB")], outputs=[Arcs.output("y", "OutB")]),
    ], exposed=True)


CALLS: dict[str, Callable[[Net], Any]] = {
    "step": lambda net: NetOperations.step(net),
    "sequential run": lambda net: Runner.run(RunContext(net, mode=ExecutionMode.SEQUENTIAL)),
    "concurrent run": lambda net: Runner.run(RunContext(net, mode=ExecutionMode.CONCURRENT)),
}


async def raised_by(call: Any) -> BaseException:
    try:
        await call
    except BaseException as error:  # what the function raised, caught so that the test run goes on
        return error
    raise AssertionError("the call raised nothing")


@pytest.mark.parametrize("ends", list(UNCAUGHT))
@pytest.mark.parametrize("call", list(CALLS))
def test_an_inline_firing_that_has_returned_lands_before_what_no_firing_catches_leaves(call: str, ends: str):
    net = kiln(ends)
    raised = asyncio.run(raised_by(CALLS[call](net)))
    assert type(raised) is type(UNCAUGHT[ends]())
    assert list(net.place("OutA").tokens) == [1], "A landed"
    a, b = FiringCounts.of_transition(net, "A"), FiringCounts.of_transition(net, "B")
    assert (a.landed, a.failed, b.failed) == (1, 0, 1)
    assert NetOperations.firings_in_flight(net) == ()
    assert list(net.place("InB").tokens) == [2], "B's token is back"


@pytest.mark.parametrize("call", ["step", "concurrent run"])
def test_what_an_observer_raises_as_it_lands_is_noted_on_the_error(call: str):
    """A sequential run lands ``A`` in a round of its own, where the observer's error
    ends the run before ``B`` launches."""
    net = kiln("exits")

    def at_the_landing(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, Landed):
            raise KeyError("seen Landed")

    NetOperations.observe(net, at_the_landing, stop_on_failure=True)
    raised = asyncio.run(raised_by(CALLS[call](net)))
    assert isinstance(raised, SystemExit) and list(net.place("OutA").tokens) == [1]
    if call == "step":
        assert raised.__notes__ == ["petritype: an observer raised too: KeyError: 'seen Landed'"]
    else:
        assert raised.__notes__ == [
            "petritype: an observer raised at the landing of 'A' as the run ended: KeyError: 'seen Landed'"
        ]


@pytest.mark.parametrize("call", list(CALLS))
def test_an_inline_functions_own_cancellation_leaves_a_step_after_what_has_returned_lands_and_a_run_cancels_it(
    call: str,
):
    """``B`` raises ``CancelledError``: a step lands ``A`` before it leaves, as for any
    error no firing catches; a concurrent run cannot tell it from its own cancellation,
    and cancels ``A``, its token back; a sequential run landed ``A`` in a round of its
    own before ``B`` launched."""
    def b(x: int) -> int:
        raise asyncio.CancelledError("B's own")

    net = NetOperations.build([
        Place("InA", int, [1]), Place("OutA", int), Place("InB", int, [2]), Place("OutB", int),
        Transition("A", lambda x: x, inline=True, inputs=[Arcs.take("x", "InA")], outputs=[Arcs.output("y", "OutA")]),
        Transition("B", b, inline=True, inputs=[Arcs.take("x", "InB")], outputs=[Arcs.output("y", "OutB")]),
    ], exposed=True)
    raised = asyncio.run(raised_by(CALLS[call](net)))
    assert isinstance(raised, asyncio.CancelledError)
    a = FiringCounts.of_transition(net, "A")
    if call == "concurrent run":
        assert (a.landed, a.failed) == (0, 1) and list(net.place("InA").tokens) == [1], "A cancelled, its token back"
    else:
        assert (a.landed, a.failed) == (1, 0) and list(net.place("OutA").tokens) == [1], "A landed"
    assert NetOperations.firings_in_flight(net) == ()


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_run_lands_a_firing_in_a_net_inside_whose_function_has_returned_before_what_no_firing_catches_leaves(
    mode: ExecutionMode,
):
    """``A``, on a thread in a subnet, fired by the program, has returned and not landed
    as the run starts; the run's first choice launches ``B``, whose function exits. ``A``
    lands before the error leaves: the run lands what has returned in its whole tree."""
    gate = threading.Event()

    def a(x: int) -> int:
        assert gate.wait(5), "the test never opened the gate"
        return x

    def b(x: int) -> int:
        raise SystemExit("B was switched off")

    inner = NetOperations.build([
        Place("InA", int, [1]), Place("OutA", int),
        Transition("A", a, inputs=[Arcs.take("x", "InA")], outputs=[Arcs.output("y", "OutA")]),
    ], exposed=True)
    net = NetOperations.build([
        SubnetPlace("Desk", inner), Place("InB", int, [2]), Place("OutB", int),
        Transition("B", b, inline=True, inputs=[Arcs.take("x", "InB")], outputs=[Arcs.output("y", "OutB")]),
    ], exposed=True)

    async def go() -> BaseException:
        assert await NetOperations.fire(inner, "A") is not None
        gate.set()
        await NetOperations.until_returned(inner)
        assert NetOperations.firings_in_flight(inner), "returned, not landed"
        return await raised_by(Runner.run(RunContext(net, mode=mode)))

    raised = asyncio.run(go())
    assert isinstance(raised, SystemExit)
    assert list(inner.place("OutA").tokens) == [1] and FiringCounts.of_transition(inner, "A").landed == 1
    assert NetOperations.firings_in_flight(inner) == ()
