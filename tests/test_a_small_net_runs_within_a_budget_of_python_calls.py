"""Running a small net stays within a budget of Python calls: a guard on what a firing
and a run cost that needs no clock, so a gate can run it on any machine.

The net is the echo net: Inputs, a place of ints, Outputs, and echo, which takes one
int and gives it back as a list along an arc to Outputs. It is run to rest from 1
token and from 101, and the calls made in the library's own code on the run's thread,
from the ``RunContext``'s construction to the run's end, are counted
(``counting_calls``). The difference between the two runs, over 100, is
what a firing costs; the run of 1 token less one firing is what a run costs. The
garbage collector and asyncio's debug mode are off while it counts.

Each budget is the count, the same on Python 3.12, 3.13 and 3.14, so that a change
that makes the engine do more fails here, and one that makes it do less lowers the
budget.

A third case gives echo a binding function that picks the oldest token: it is asked at
each firing and handed the level of Inputs each time, which the two other cases never
make. It is handed every free token too, so its firing costs more the more tokens wait:
its budget for a firing is the mean over the 100 firings, and so its run's is less than
the others'.

A last case runs a timed transition until an instant on a clock that stands still. The net
is inside none and holds none, so the run looks in no net around and reads no horizon
(``rules/time.md`` 25, 26).

A function on a thread is left out: whether the thread has ended when the engine
looks depends on the machine, so its count can change from run to run. The check of
what a net keeps (``--check-kept-answers``) asks every function again, so it excuses
this test (``counts_calls``)."""

import asyncio
import datetime
from typing import Optional

import pytest

from counting_calls import library_calls
from petritype import (
    Arcs, BindingFunctions, Candidates, Clock, Counts, Net, NetOperations, Place, RunContext, Runner, RunSummary, Timings,
    Transition,
)

pytestmark = pytest.mark.counts_calls

# The most calls in the library's code a firing and a run of the echo net may make,
# by how its function runs.
BUDGETS = {
    "inline": {"firing": 459, "run": 410},
    "async": {"firing": 543, "run": 410},
    "binding": {"firing": 826, "run": 120},
    "until": {"firing": 823, "run": 452},
}
FEW, MANY = 1, 101
# The most calls a run of the echo net from two tokens may make that ends at its limit of one
# launch, in all, by whether it was given an instant: it asks nothing to say why it ended
# (``rules/firing.md`` 36).
AT_THE_LIMIT = {"no instant": 612, "an instant": 633}
NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)


def echo(value: int) -> list[int]:
    return [value]


async def async_echo(value: int) -> list[int]:
    return [value]


def oldest(value: Candidates[int]) -> Optional[dict[str, list[int]]]:
    return {"value": [value[0]]} if value else None


def echo_net(case: str, tokens: int, still: bool = False) -> Net:
    return NetOperations.build([
        Place("Inputs", int, list(range(tokens))),
        Place("Outputs", int),
        Transition(
            "echo", async_echo if case == "async" else echo, inline=case != "async",
            inputs=[Arcs.take("value", "Inputs")],
            outputs=[Arcs.output("result", "Outputs", at_most="any")],
            binding_function=BindingFunctions.function(oldest) if case == "binding" else None,
            timing=Timings.after(MINUTE) if case == "until" else None,
        ),
    ], expect_acyclic=True, clock=Clock.simulated(NINE) if still or case == "until" else None)


async def counted_run(
    net: Net, until: Optional[datetime.datetime], limit: Optional[int] = None,
) -> tuple[int, RunSummary]:
    """The calls in the library's code a run of ``net`` to rest makes on this thread,
    and its summary."""
    with library_calls() as count:
        summary = await Runner.run(RunContext(net=net), until=until, stop_after_n_firings=limit)
    return count.calls, summary


def calls_of_a_run(case: str, tokens: int) -> int:
    """The calls of a run of the echo net from ``tokens`` tokens, which fires once for
    each and ends with them all in Outputs, in order."""
    net = echo_net(case, tokens)
    calls, summary = asyncio.run(counted_run(net, NINE + (tokens + 1) * MINUTE if case == "until" else None), debug=False)
    assert summary.quiesced
    assert summary.counts == Counts(reserved=tokens, launched=tokens, landed=tokens, failed=0)
    assert list(net.place("Outputs").tokens) == list(range(tokens))
    assert list(net.place("Inputs").tokens) == []
    return calls


@pytest.mark.parametrize("case", ["inline", "async", "binding", "until"])
def test_a_firing_and_a_run_of_the_echo_net_make_no_more_python_calls_than_their_budget(case):
    calls_of_a_run(case, FEW)  # what a first run works out and keeps is not counted
    few, many = calls_of_a_run(case, FEW), calls_of_a_run(case, MANY)
    firing = (many - few) / (MANY - FEW)
    run = few - FEW * firing
    budget = BUDGETS[case]
    assert firing <= budget["firing"], f"{case}: a firing makes {firing:g} calls in the library, above {budget['firing']}"
    assert run <= budget["run"], f"{case}: a run makes {run:g} calls in the library, above {budget['run']}"


@pytest.mark.parametrize("given", list(AT_THE_LIMIT))
def test_a_run_that_ends_at_its_limit_makes_no_more_python_calls_than_its_budget(given):
    def calls() -> int:
        until = NINE + MINUTE if given == "an instant" else None
        calls, summary = asyncio.run(counted_run(echo_net("inline", 2, still=until is not None), until, 1), debug=False)
        assert not summary.quiesced and summary.counts.launched == 1
        return calls

    calls()  # what a first run works out and keeps is not counted
    assert calls() <= AT_THE_LIMIT[given], calls()
