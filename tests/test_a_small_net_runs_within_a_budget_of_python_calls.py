"""Running a small net stays within a budget of Python calls: a guard on what a firing
and a run cost that needs no clock, so a gate can run it on any machine.

The net is the echo net: Inputs, a place of ints, Outputs, and echo, which takes one
int and gives it back as a list along an arc to Outputs. It is run to rest from 1
token and from 101, and the calls made in the library's own code on the run's thread,
from the ``RunContext``'s construction to the run's end, are counted: each function
or generator of the ``petritype`` package that starts (``sys.monitoring``'s
``PY_START``; a generator resumed is not a call). Calls in the standard library,
pydantic or this test are not counted, so the count is the same on every platform and
does not move with their versions. The difference between the two runs, over 100, is
what a firing costs; the run of 1 token less one firing is what a run costs. The
garbage collector and asyncio's debug mode are off while it counts.

Each budget is the count, the same on Python 3.12, 3.13 and 3.14, so that a change
that makes the engine do more fails here, and one that makes it do less lowers the
budget.

A function on a thread is left out: whether the thread has ended when the engine
looks depends on the machine, so its count can change from run to run. The check of
what a net keeps (``--check-kept-answers``) asks every function again, so it excuses
this test (``counts_calls``)."""

import asyncio
import gc
import os
import sys
import threading
from types import CodeType

import pytest

import petritype
from petritype import Arcs, Counts, Net, NetOperations, Place, RunContext, Runner, RunSummary, Transition

pytestmark = pytest.mark.counts_calls

# The most calls in the library's code a firing and a run of the echo net may make,
# by how its function runs.
BUDGETS = {
    "inline": {"firing": 538, "run": 522},
    "async": {"firing": 633, "run": 522},
}
FEW, MANY = 1, 101
LIBRARY = os.path.dirname(os.path.abspath(petritype.__file__)) + os.sep


def echo(value: int) -> list[int]:
    return [value]


async def async_echo(value: int) -> list[int]:
    return [value]


def echo_net(case: str, tokens: int) -> Net:
    return NetOperations.build([
        Place("Inputs", int, list(range(tokens))),
        Place("Outputs", int),
        Transition(
            "echo", async_echo if case == "async" else echo, inline=case == "inline",
            inputs=[Arcs.take("value", "Inputs")],
            outputs=[Arcs.output("result", "Outputs", at_most="any")],
        ),
    ], expect_acyclic=True)


async def counted_run(net: Net) -> tuple[int, RunSummary]:
    """The calls in the library's code a run of ``net`` to rest makes on this thread,
    and its summary."""
    monitoring = sys.monitoring
    tool = next(each for each in range(6) if monitoring.get_tool(each) is None)
    thread = threading.get_ident()
    calls = 0

    def started(code: CodeType, offset: int) -> None:
        nonlocal calls
        if code.co_filename.startswith(LIBRARY) and threading.get_ident() == thread:
            calls += 1

    collecting = gc.isenabled()
    gc.collect()
    gc.disable()
    monitoring.use_tool_id(tool, "call budget")
    monitoring.register_callback(tool, monitoring.events.PY_START, started)
    monitoring.set_events(tool, monitoring.events.PY_START)
    try:
        summary = await Runner.run(RunContext(net=net))
    finally:
        monitoring.set_events(tool, monitoring.events.NO_EVENTS)
        monitoring.register_callback(tool, monitoring.events.PY_START, None)
        monitoring.free_tool_id(tool)
        if collecting:
            gc.enable()
    return calls, summary


def calls_of_a_run(case: str, tokens: int) -> int:
    """The calls of a run of the echo net from ``tokens`` tokens, which fires once for
    each and ends with them all in Outputs, in order."""
    net = echo_net(case, tokens)
    calls, summary = asyncio.run(counted_run(net), debug=False)
    assert summary.quiesced
    assert summary.counts == Counts(reserved=tokens, launched=tokens, landed=tokens, failed=0)
    assert list(net.place("Outputs").tokens) == list(range(tokens))
    assert list(net.place("Inputs").tokens) == []
    return calls


@pytest.mark.parametrize("case", ["inline", "async"])
def test_a_firing_and_a_run_of_the_echo_net_make_no_more_python_calls_than_their_budget(case):
    calls_of_a_run(case, FEW)  # what a first run works out and keeps is not counted
    few, many = calls_of_a_run(case, FEW), calls_of_a_run(case, MANY)
    firing = (many - few) / (MANY - FEW)
    run = few - FEW * firing
    budget = BUDGETS[case]
    assert firing <= budget["firing"], f"{case}: a firing makes {firing:g} calls in the library, above {budget['firing']}"
    assert run <= budget["run"], f"{case}: a run makes {run:g} calls in the library, above {budget['run']}"
