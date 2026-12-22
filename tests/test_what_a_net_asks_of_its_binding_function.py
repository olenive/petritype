"""What a net asks of a transition's binding function, recorded call by call beside
its other functions (``rules/nets-and-tokens.md`` 13, 14), as
``tests/test_what_a_net_asks_of_its_functions.py`` records them.

``T`` takes ``x`` from ``P``, which the engine picks, through a filter and a guard,
and every token of ``B``, which its binding function ``bind`` decides; it puts one
token into ``Q``, whose capacity is 3, and ``bind`` reads that place's level along
the output arc ``y``. ``bind`` is recorded with what it is handed: ``x``, the
candidates of ``b``, and the room in ``Q``. It answers the oldest candidate, or that
nothing can move, as each situation says. ``|`` marks where a program's next call
begins; a firing's transition function, which changes the net, ends a piece of work.
Nothing waits: every transition function is inline, and nothing reads a clock."""

import functools
from typing import Any, Callable, Optional

import pytest

from petritype import (
    Arcs, BindingFunctions, Candidates, ExternalState, Filters, Guards, Level, Net, NetOperations, Place,
    Priorities, RunContext, Runner, Transition, TransitionStatuses, petri_net,
)
from tests.test_runner_owner import Harness
from tests.test_what_a_net_asks_of_its_functions import repeats_marked

pytestmark = [pytest.mark.asyncio, pytest.mark.counts_calls]


class Asked:
    """The calls of a net's functions, each as ``name(arguments)``, in order: a
    ``Candidates`` as its tokens, a ``Level`` as its room."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def records(self, function: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(function)
        def call(*handed: Any, **named: Any) -> Any:
            self.calls.append(f"{function.__name__}({', '.join(_said(each) for each in (*handed, *named.values()))})")
            return function(*handed, **named)
        return call


def _said(handed: Any) -> str:
    if isinstance(handed, Candidates):
        return str(list(handed))
    if isinstance(handed, Level):
        return f"room={handed.room}"
    return str(handed)


def net_of(situation: str, asked: Asked) -> Net:
    """The net of ``situation``: ``can_launch``, ``bind`` answering for any ``x``;
    ``goes_back``, ``bind`` saying nothing can move with ``x`` 1, so the search goes
    back to the engine's next choice; ``same_inputs``, ``bind`` naming no arc the
    engine picks, and a guard part after it refusing ``x`` 1, so the next choice hands
    it what it was handed; ``fails``, ``bind`` raising; ``declared``, as
    ``can_launch``, its transition reading external state."""

    @asked.records
    def filter(token: int) -> bool:
        return True

    @asked.records
    def guard(x: int) -> bool:
        return True

    @asked.records
    def priority(x: int, b: list[int]) -> float:
        return 0.0

    @asked.records
    def function(x: int, b: list[int]) -> int:
        return x

    @asked.records
    def bind(x: int, b: Candidates[int], y: Level) -> Optional[dict[str, list[int]]]:
        if situation == "fails":
            raise RuntimeError("bind fails")
        if situation == "goes_back" and x == 1:
            return None
        return {"b": list(b)[:1]}

    @asked.records
    def bind_on_b(b: Candidates[int], y: Level) -> Optional[dict[str, list[int]]]:
        return {"b": list(b)[:1]}

    @asked.records
    def after(x: int, b: list[int]) -> bool:
        return x != 1

    if situation == "same_inputs":
        binding, guard_of = bind_on_b, Guards.all_of(Guards.function(guard), Guards.function(after))
    else:
        binding, guard_of = bind, Guards.function(guard)
    return NetOperations.build([
        Place("P", int, [1, 2]), Place("B", int, [10, 20]), Place("Q", int, capacity=3),
        Transition(
            "T", function, inline=True, guard=guard_of, priority=Priorities.function(priority),
            binding_function=BindingFunctions.function(binding),
            reads_external_state=ExternalState() if situation == "declared" else None,
            inputs=[Arcs.take("x", "P", filter=Filters.function(filter)), Arcs.take("b", "B", list_of="all")],
            outputs=[Arcs.output("y", "Q")],
        ),
    ], exposed=True)


SITUATIONS = ("can_launch", "goes_back", "same_inputs", "fails", "declared")
ACTS = ("listing", "fire", "step", "run", "runner_load", "runner_state", "runner_step", "runner_run")

ASKED: dict[str, dict[str, str]] = {
    "can_launch": {
        "listing": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) | |",
        "fire": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) function(1, [10])",
        "step": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) function(1, [10])",
        "run": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) function(1, [10]) "
               "filter(2) guard(2) bind(2, [20], room=1) priority(2, [20]) function(2, [20])",
        "runner_load": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10])",
        "runner_state": "",
        "runner_step": "function(1, [10]) filter(2) guard(2) bind(2, [20], room=1) priority(2, [20])",
        "runner_run": "function(1, [10]) filter(2) guard(2) bind(2, [20], room=1) priority(2, [20]) "
                      "function(2, [20])",
    },
    "goes_back": {
        "listing": "filter(1) guard(1) bind(1, [10, 20], room=2) filter(2) guard(2) bind(2, [10, 20], room=2) "
                   "priority(2, [10]) | |",
        "fire": "filter(1) guard(1) bind(1, [10, 20], room=2) filter(2) guard(2) bind(2, [10, 20], room=2) "
                "priority(2, [10]) function(2, [10])",
        "step": "filter(1) guard(1) bind(1, [10, 20], room=2) filter(2) guard(2) bind(2, [10, 20], room=2) "
                "priority(2, [10]) function(2, [10])",
        "run": "filter(1) guard(1) bind(1, [10, 20], room=2) filter(2) guard(2) bind(2, [10, 20], room=2) "
               "priority(2, [10]) function(2, [10]) filter(1) guard(1) bind(1, [20], room=1)",
        "runner_load": "filter(1) guard(1) bind(1, [10, 20], room=2) filter(2) guard(2) bind(2, [10, 20], room=2) "
                       "priority(2, [10])",
        "runner_state": "",
        "runner_step": "function(2, [10]) filter(1) guard(1) bind(1, [20], room=1)",
        "runner_run": "function(2, [10]) filter(1) guard(1) bind(1, [20], room=1)",
    },
    "same_inputs": {
        "listing": "filter(1) guard(1) bind_on_b([10, 20], room=2) after(1, [10]) filter(2) guard(2) after(2, [10]) "
                   "priority(2, [10]) | |",
        "fire": "filter(1) guard(1) bind_on_b([10, 20], room=2) after(1, [10]) filter(2) guard(2) after(2, [10]) "
                "priority(2, [10]) function(2, [10])",
        "step": "filter(1) guard(1) bind_on_b([10, 20], room=2) after(1, [10]) filter(2) guard(2) after(2, [10]) "
                "priority(2, [10]) function(2, [10])",
        "run": "filter(1) guard(1) bind_on_b([10, 20], room=2) after(1, [10]) filter(2) guard(2) after(2, [10]) "
               "priority(2, [10]) function(2, [10]) filter(1) guard(1) bind_on_b([20], room=1) after(1, [20])",
        "runner_load": "filter(1) guard(1) bind_on_b([10, 20], room=2) after(1, [10]) filter(2) guard(2) "
                       "after(2, [10]) priority(2, [10])",
        "runner_state": "",
        "runner_step": "function(2, [10]) filter(1) guard(1) bind_on_b([20], room=1) after(1, [20])",
        "runner_run": "function(2, [10]) filter(1) guard(1) bind_on_b([20], room=1) after(1, [20])",
    },
    "fails": {
        "listing": "filter(1) guard(1) bind(1, [10, 20], room=2) | filter(1) guard(1) bind(1, [10, 20], room=2) | "
                   "filter(1) guard(1) bind(1, [10, 20], room=2)",
        "fire": "filter(1) guard(1) bind(1, [10, 20], room=2)",
        "step": "filter(1) guard(1) bind(1, [10, 20], room=2)",
        "run": "filter(1) guard(1) bind(1, [10, 20], room=2)",
        "runner_load": "filter(1) guard(1) bind(1, [10, 20], room=2)",
        "runner_state": "filter(1) guard(1) bind(1, [10, 20], room=2)",
        "runner_step": "filter(1) guard(1) bind(1, [10, 20], room=2)",
        "runner_run": "filter(1) guard(1) bind(1, [10, 20], room=2)",
    },
    "declared": {
        "listing": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) | "
                   "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) | "
                   "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10])",
        "fire": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) function(1, [10])",
        "step": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) function(1, [10])",
        "run": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) function(1, [10]) "
               "filter(2) guard(2) bind(2, [20], room=1) priority(2, [20]) function(2, [20])",
        "runner_load": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10])",
        "runner_state": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10])",
        "runner_step": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) function(1, [10]) "
                       "filter(2) guard(2) bind(2, [20], room=1) priority(2, [20])",
        "runner_run": "filter(1) guard(1) bind(1, [10, 20], room=2) priority(1, [10]) function(1, [10]) "
                      "filter(2) guard(2) bind(2, [20], room=1) priority(2, [20]) "
                      "filter(2)+ guard(2)+ bind(2, [20], room=1)+ priority(2, [20])+ function(2, [20])",
    },
}

# Why a situation's functions are asked of several inputs, and why that is right.
DIFFERENT_INPUTS = {
    "can_launch": "a run asks of the next token once the firing before has landed",
    "goes_back": "bind says nothing can move with x 1, so the search asks of x 2; after the landing, of x 1 and the "
                 "token left in B",
    "fails": "what a function raised is kept for its piece of work alone, so each new one asks afresh",
    "same_inputs": "the guard part after bind refuses x 1, so the search asks of x 2; bind is handed the same and is "
                   "not asked again",
    "declared": "the transition reads external state, so each piece of work asks afresh",
}


async def asked_by(act: str, situation: str) -> list[str]:
    """What ``act`` asks in ``situation``, on a net of its own: the ``listing`` a
    program reads, then the status of ``T`` alone and what the net waits for; an
    unnamed ``fire``; a ``step``; a ``run`` to rest; and the runner's ``load``,
    ``get_state``, ``step`` and ``start``. A failure the act raises is the binding
    function's."""
    asked = Asked()
    if act.startswith("runner"):
        @petri_net(name="net")
        def factory() -> Net:
            return net_of(situation, asked)

        runner = Harness(factory)
        loaded = await runner.send("load", {"net": "net", "params": {}, "threads": 4})
        assert "result" in loaded[-1], loaded
        if act == "runner_load":
            return asked.calls
        asked.calls.clear()
        out = await runner.send({"runner_state": "get_state", "runner_step": "step", "runner_run": "start"}[act])
        if situation == "fails" and act == "runner_step":
            assert out[-1]["error"] == {
                "message": "a step met an error before any launch: RuntimeError: bind fails", "code": "net_function_failed",
            }, "as a guard's failure is told"
        if situation == "fails" and act == "runner_run":
            assert out[-1]["params"]["reason"] == "transition_failed" and out[-1]["params"]["message"] == "bind fails"
        return asked.calls
    net = net_of(situation, asked)
    try:
        if act == "listing":
            TransitionStatuses.of_net(net)
            asked.calls.append("|")
            TransitionStatuses.of(net, "T")
            asked.calls.append("|")
            NetOperations.waiting(net)
        elif act == "fire":
            await NetOperations.fire(net)
        elif act == "step":
            await NetOperations.step(net)
        else:
            await Runner.run(RunContext(net=net))
    except RuntimeError as error:
        assert situation == "fails" and str(error) == "bind fails", error
    return asked.calls


# Where ``|`` begins a new piece of work that asks afresh: a transition that reads
# external state, and a function that failed, kept for its piece of work alone.
AFRESH = ("declared", "fails")


@pytest.mark.parametrize("act", ACTS)
@pytest.mark.parametrize("situation", SITUATIONS)
async def test_an_act_asks_what_is_recorded(situation: str, act: str):
    afresh = situation in AFRESH
    assert repeats_marked(await asked_by(act, situation), afresh) == ASKED[situation][act].replace("+", "~")


@pytest.mark.parametrize("act", ACTS)
@pytest.mark.parametrize("situation", SITUATIONS)
async def test_no_act_asks_a_function_twice_with_the_same_inputs_in_one_piece_of_work(situation: str, act: str):
    """But for a transition that reads external state asked in a new piece of work
    the calls recorded cannot tell apart, the runner's next round, marked ``+``."""
    afresh = situation in AFRESH
    repeated = [call for call in repeats_marked(await asked_by(act, situation), afresh).split() if call.endswith("~")]
    assert not repeated or (situation == "declared" and "+" in ASKED[situation][act]), repeated


async def test_every_situation_that_asks_of_several_inputs_says_why():
    several = {
        situation for situation, acts in ASKED.items()
        if any(len({call for call in line.split() if call.startswith(("bind", "filter"))}) > 1 for line in acts.values())
    }
    assert several <= set(DIFFERENT_INPUTS) | {"fails"}


async def test_a_status_tells_a_binding_function_that_fails_and_never_raises_it():
    asked = Asked()
    net = net_of("fails", asked)
    told = TransitionStatuses.of_net(net)["T"]
    assert (told.binding_failed, told.enabling_failed, told.enabling.enabled) == (True, False, False)
    assert asked.calls == ["filter(1)", "guard(1)", "bind(1, [10, 20], room=2)"], "asked once in the listing"
    with pytest.raises(RuntimeError, match="bind fails"):
        await NetOperations.step(net)
    assert TransitionStatuses.of(net, "T").binding_failed


async def test_the_runner_loads_and_runs_a_net_with_a_binding_function():
    asked = Asked()

    @petri_net(name="net")
    def factory() -> Net:
        return net_of("can_launch", asked)

    runner = Harness(factory)
    await runner.send("load", {"net": "net", "params": {}, "threads": 4})
    out = await runner.send("start")
    assert not any("error" in line for line in out), out
    assert [line["method"] for line in out[1:]] == [
        "launched", "landed", "launched", "landed", "enabled", "execution_stopped",
    ]
    assert out[1]["params"]["tokens"] == [
        {"arc": "x", "place": "P", "id": "1", "does": "take"}, {"arc": "b", "place": "B", "id": "3", "does": "take"},
    ], "the binding function's answer is the binding the firing takes"
    state = (await runner.send("get_state"))[-1]["result"]
    assert [token["label"] for token in state["marking"]["places"]["Q"]["tokens"]] == ["1", "2"]
    assert state["topology"]["transitions"][0]["binding_function"] == {"function": "bind"}
    assert [arc["name"] for arc in state["topology"]["arcs"] if arc.get("chosen_by") == "binding_function"] == ["b"]
