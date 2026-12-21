"""Running a small net stays within a budget of Python calls: a guard on what a firing
and a run cost that needs no clock, so a gate can run it on any machine.

The net is the echo net: Inputs, a place of ints, Outputs, and echo, which takes one
int and gives it back as a list along an arc to Outputs. It is run to rest from 1
token and from 101, and the Python calls made from the ``RunContext``'s construction
to the run's end are counted (``sys.setprofile``: a Python function entered or a
generator resumed counts, a builtin does not). The difference between the two,
over 100, is what a firing costs; what the run of 1 token costs less one firing is
what a run costs. The garbage collector is off while it counts, and asyncio's debug
mode too, so that the count is the same at every run.

A count is exact for a version of Python and of pydantic, and moves a little from
one to another: each budget stands a little above the most measured on Python 3.12,
3.13 and 3.14, so that a change that makes the engine do more fails here, and a
change that makes it do less lowers the budget.

A function on a thread is left out: how many turns the event loop takes while it
waits for the thread depends on when the thread ends, so its count changes from run
to run. The check of what a net keeps (``--check-kept-answers``) asks every function
again, so it excuses this test (``counts_calls``)."""

import asyncio
import gc
import sys
from typing import Any, Callable

import pytest

from petritype import Arcs, Counts, Net, NetOperations, Place, RunContext, Runner, RunSummary, Transition

pytestmark = pytest.mark.counts_calls

# The most Python calls a firing and a run of the echo net may make, by how its
# function runs; beside each, the count measured on Python 3.12, 3.13 and 3.14.
BUDGETS = {
    "inline": {"firing": 930, "run": 702},  # a firing 916, 923, 919; a run 695
    "async": {"firing": 1165, "run": 702},  # a firing 1142, 1155, 1148; a run 695
}
FEW, MANY = 1, 101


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
    """The Python calls a run of ``net`` to rest makes, and its summary."""
    calls = 0

    def count(frame: Any, event: str, argument: Any) -> None:
        nonlocal calls
        if event == "call":
            calls += 1

    before: Callable[..., Any] | None = sys.getprofile()
    collecting = gc.isenabled()
    gc.collect()
    gc.disable()
    sys.setprofile(count)
    try:
        summary = await Runner.run(RunContext(net=net))
    finally:
        sys.setprofile(before)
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
    assert firing <= budget["firing"], f"{case}: a firing makes {firing:g} Python calls, above {budget['firing']}"
    assert run <= budget["run"], f"{case}: a run makes {run:g} Python calls, above {budget['run']}"
