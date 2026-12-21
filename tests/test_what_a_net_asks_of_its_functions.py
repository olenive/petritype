"""What a net asks of its designer's functions, recorded call by call
(``rules/nets-and-tokens.md`` 14).

Each function of a situation's net only records its call, as its name and what it was
handed, in order. ``ASKED`` holds what each act asks, by situation, under the names
the Rust library's tests use. An act is one or more calls a program makes; ``|``
marks where its next call begins.

A piece of work ends where a firing's transition function runs, which changes the
net, and, for a transition that reads external state, where the program's next call
begins: the same question after either is a new one. No act repeats a call of its
piece of work with the same arguments, but for a transition that reads external
state asked in a new piece of work that the calls recorded cannot tell apart, marked
``+`` (``JUSTIFIED``). ``DIFFERENT_TOKENS`` says why a function asked of several
tokens is rightly asked so. Nothing waits: every transition function is inline and
the clock stands still."""

import functools
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pytest

from petritype import (
    Arcs, Clock, EnablingDegrees, ExecutionMode, ExternalState, Filters, Guards, Key, Net, NetOperations, Place,
    PlaceLimits, Placement, Priorities, RunContext, Runner, Selectors, Timings, TooManyFiringsError, Transition,
    TransitionStatuses, petri_net,
)
from tests.test_runner_owner import Harness

pytestmark = [pytest.mark.asyncio, pytest.mark.counts_calls]

NINE = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
STILL = {"kind": "simulated", "start": "2026-12-12T09:00:00.000Z"}


class Asked:
    """The calls of a net's functions, each as ``name(arguments)``, in order."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def records(self, function: Callable[..., Any]) -> Callable[..., Any]:
        """``function``, recording each call before it answers."""
        @functools.wraps(function)
        def call(*handed: Any, **named: Any) -> Any:
            self.calls.append(f"{function.__name__}({', '.join(_said(each) for each in (*handed, *named.values()))})")
            return function(*handed, **named)
        return call

    def next_call(self) -> None:
        """The program's next call begins."""
        self.calls.append("|")


def _said(handed: Any) -> str:
    if isinstance(handed, datetime):
        return handed.strftime("%H:%M:%S")
    if isinstance(handed, list):
        return f"[{', '.join(_said(each) for each in handed)}]"
    return str(handed)


def net_of(situation: str, asked: Asked, declared: bool, start: datetime = NINE) -> Net:
    """The net of ``situation``: ``T`` takes ``x`` from ``P`` and puts it in ``Q``, with
    a key on ``P``, a filter on the arc, a guard and a priority, and what the situation
    adds; ``declared`` says ``T`` reads external state. Its clock stands still at
    ``start``. A situation ending ``_inside`` is the one before it, ``net`` the first,
    in the net a token carries."""
    inside = situation.endswith("_inside")
    situation = situation.removesuffix("_inside")
    accepted = {"second_token_accepted": {2}, "guard_says_no": set(), "token_in_use": {2}}.get(situation, {1, 2, 3})

    @asked.records
    def key(token: int) -> int:
        return token

    @asked.records
    def filter(token: int) -> bool:
        return True

    @asked.records
    def guard(x: int) -> bool:
        return x in accepted

    @asked.records
    def priority(x: int) -> float:
        return 0.0

    @asked.records
    def function(x: int) -> int:
        if situation == "second_token_accepted":
            raise ValueError("the transition function fails")
        return x

    inputs = [Arcs.take("x", "P", filter=Filters.function(filter))]
    places = [
        Place("P", int, [1, 2, 3] if situation == "auto_concurrency_two" else [1, 2], keys={"size": Key(key, kind=int)}),
        Place("Q", int, [7] if situation == "output_place_full" else [],
              capacity=1 if situation == "output_place_full" else None),
    ]
    others: list[Transition] = []
    more: dict[str, Any] = {}
    net_more: dict[str, Any] = {}
    if situation == "can_launch":
        @asked.records
        def placement(returned: int) -> Placement:
            return Placement([("y", returned)])

        @asked.records
        def deadline(start: datetime) -> datetime:
            return start + timedelta(hours=1)

        @asked.records
        def selector(names: list[str]) -> str:
            return names[0]

        more = dict(placement_function=placement, net_time_deadline=Timings.function(deadline))
        net_more = dict(transition_selector=Selectors.function(selector))
    if situation == "second_token_accepted":
        @asked.records
        def wait(at: datetime, number: int) -> datetime:
            return at + timedelta(seconds=10)

        more = dict(tries=2, wait_between_tries=Timings.wait_function(wait))
    if situation == "token_in_use":
        def reader(seen: int) -> None:
            return None

        others = [Transition("Reader", reader, inputs=[
            Arcs.read("seen", "P", filter=Filters.function(lambda token: token == 2, name="second")),
        ], inline=True, waits_for_launch=True)]
    if situation == "output_place_full":
        @asked.records
        def over_all(tokens: list[int]) -> list[int]:
            return tokens

        @asked.records
        def inhibitor(token: int) -> bool:
            return False

        @asked.records
        def function(x: int, bin: list[int]) -> int:  # noqa: F811
            return x

        places += [Place("Bin", int, [3, 4]), Place("Stop", int, [5])]
        inputs += [
            Arcs.take("bin", "Bin", list_of="all", filter=Filters.over_all(over_all)),
            Arcs.inhibit("stop", "Stop", filter=Filters.function(inhibitor)),
        ]
    if situation == "two_arcs":
        @asked.records
        def guard(x: int, b: int) -> bool:  # noqa: F811
            return (x, b) == (2, 10)

        @asked.records
        def priority(x: int, b: int) -> float:  # noqa: F811
            return 0.0

        @asked.records
        def function(x: int, b: int) -> int:  # noqa: F811
            return x

        places.append(Place("B", int, [10, 20]))
        inputs.append(Arcs.take("b", "B"))
    if situation == "auto_concurrency_two":
        more = dict(auto_concurrency=2)
    if situation == "timed":
        @asked.records
        def timing(start: datetime) -> datetime:
            return start + timedelta(seconds=10)

        more = dict(timing=Timings.function(timing))
    net = NetOperations.build([
        *places, *others,
        Transition("T", function, inputs=inputs, outputs=[Arcs.output("y", "Q")], inline=True,
                   guard=Guards.function(guard), priority=Priorities.function(priority),
                   reads_external_state=ExternalState() if declared else None, **more),
    ], clock=None if inside else Clock.simulated(start), exposed=True, **net_more)
    if not inside:
        return net
    return NetOperations.build([Place("Units", Net, [net], nested=True)], clock=Clock.simulated(start), exposed=True)


SITUATIONS = (
    "can_launch", "can_launch_declared", "second_token_accepted", "guard_says_no", "guard_says_no_declared",
    "token_in_use", "token_in_use_declared", "output_place_full", "two_arcs", "auto_concurrency_two", "timed",
    "net_inside", "guard_says_no_inside", "guard_says_no_inside_declared",
)
# A run to rest with a fuse (``error_after_n_firings``), by act: its mode and the fuse, 0 spent from the start.
FUSED_RUNS = {
    "run_fuse_not_spent": (ExecutionMode.SEQUENTIAL, 10),
    "run_fuse_spent": (ExecutionMode.SEQUENTIAL, 0),
    "concurrent_run_fuse_not_spent": (ExecutionMode.CONCURRENT, 10),
    "concurrent_run_fuse_spent": (ExecutionMode.CONCURRENT, 0),
}
ACTS = (
    "build", "listing", "fire", "step", "run", *FUSED_RUNS, "runner_load", "runner_state", "runner_step",
    "runner_run",
)


async def asked_by(act: str, name: str) -> list[str]:
    """What ``act`` asks in the situation ``name``, on a net of its own: ``build``; the
    ``listing`` a program reads and then the questions about ``T`` alone; an unnamed
    ``fire``; a ``step``; a ``run`` to rest; a run to rest with a fuse, in either mode,
    the fuse spent or not (``FUSED_RUNS``), which a spent fuse may end with
    ``TooManyFiringsError``; and the runner's ``load``, ``get_state``, ``step`` and
    ``start``. All but the two that build begin once the net is built, and in
    ``token_in_use`` once ``Reader`` holds its token, with nothing asked yet."""
    asked = Asked()
    situation, declared = name.removesuffix("_declared"), name.endswith("_declared")
    if act.startswith("runner"):
        @petri_net(name="net")
        def factory() -> Net:
            return net_of(situation, asked, declared, NINE - timedelta(hours=1))

        runner = Harness(factory)
        loaded = await runner.send("load", {"net": "net", "params": {}, "threads": 4, "clock": STILL})
        assert "result" in loaded[-1], loaded
        if act == "runner_load":
            return asked.calls
        if situation == "token_in_use":
            await runner.send("fire", {"transition": "Reader"})
        asked.calls.clear()
        await runner.send({"runner_state": "get_state", "runner_step": "step", "runner_run": "start"}[act])
        return asked.calls
    net = net_of(situation, asked, declared)
    if act == "build":
        return asked.calls
    if situation == "token_in_use":
        await NetOperations.fire(net, "Reader")
    asked.calls.clear()
    if act == "listing":
        inner = net.place("Units").tokens[0] if situation.endswith("_inside") else net
        TransitionStatuses.of_net(inner)
        asked.next_call()
        EnablingDegrees.of(inner, inner.transition_named("T"))
        asked.next_call()
        PlaceLimits.held_back(inner, "T")
        asked.next_call()
        NetOperations.waiting(net)
    elif act == "fire":
        await NetOperations.fire(net)
    elif act == "step":
        await NetOperations.step(net)
    elif act == "run":
        await Runner.run(RunContext(net=net))
    else:
        mode, fuse = FUSED_RUNS[act]
        try:
            await Runner.run(RunContext(net=net, mode=mode, error_after_n_firings=fuse))
        except TooManyFiringsError:
            assert fuse == 0, "only a spent fuse ends a run here"
    return asked.calls


def repeats_marked(calls: list[str], declared: bool) -> str:
    """``calls`` as one line, each call that repeats an earlier one of its piece of
    work marked ``~``."""
    said: list[str] = []
    seen: set[str] = set()
    for call in calls:
        if call.startswith("function(") or (call == "|" and declared):
            seen = set()
        said.append(call + "~" if call in seen else call)
        if call != "|":
            seen.add(call)
    return " ".join(said)


# What each act asks, by situation: ``+`` a justified repeat.
ASKED: dict[str, dict[str, str]] = {
    "can_launch": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) priority(1) | | |",
        "fire": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1)",
        "step": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1)",
        "run": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2) selector([T]) deadline(09:00:00) function(2) placement(2)",
        "run_fuse_not_spent": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2) selector([T]) deadline(09:00:00) function(2) placement(2)",
        "run_fuse_spent": "filter(1) guard(1) priority(1)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2) selector([T]) deadline(09:00:00) function(2) placement(2)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) priority(1) selector([T])",
        "runner_load": "key(1) key(2) filter(1) guard(1) priority(1)",
        "runner_state": "",
        "runner_step": "selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2)",
        "runner_run": "selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2) selector([T]) deadline(09:00:00) function(2) placement(2)",
    },
    "can_launch_declared": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) priority(1) | filter(1) guard(1) priority(1) | | filter(1) guard(1) priority(1)",
        "fire": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1)",
        "step": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1)",
        "run": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2) selector([T]) deadline(09:00:00) function(2) placement(2)",
        "run_fuse_not_spent": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2) selector([T]) deadline(09:00:00) function(2) placement(2)",
        "run_fuse_spent": "filter(1) guard(1) priority(1)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2) selector([T]) deadline(09:00:00) function(2) placement(2)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) priority(1) selector([T])",
        "runner_load": "key(1) key(2) filter(1) guard(1) priority(1)",
        "runner_state": "filter(1) guard(1) priority(1)",
        "runner_step": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2)",
        "runner_run": "filter(1) guard(1) priority(1) selector([T]) deadline(09:00:00) function(1) placement(1) filter(2) guard(2) priority(2) filter(2)+ guard(2)+ priority(2)+ selector([T]) deadline(09:00:00) function(2) placement(2)",
    },
    "second_token_accepted": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) filter(2) guard(2) priority(2) | | |",
        "fire": "filter(1) guard(1) filter(2) guard(2) priority(2) function(2) wait(09:00:00, 1)",
        "step": "filter(1) guard(1) filter(2) guard(2) priority(2) function(2) wait(09:00:00, 1)",
        "run": "filter(1) guard(1) filter(2) guard(2) priority(2) function(2) wait(09:00:00, 1)",
        "run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2) priority(2) function(2) wait(09:00:00, 1)",
        "run_fuse_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2) priority(2) function(2) wait(09:00:00, 1)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "runner_load": "key(1) key(2) filter(1) guard(1) filter(2) guard(2) priority(2)",
        "runner_state": "",
        "runner_step": "function(2) wait(09:00:00, 1)",
        "runner_run": "function(2) wait(09:00:00, 1)",
    },
    "guard_says_no": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) filter(2) guard(2) | | |",
        "fire": "filter(1) guard(1) filter(2) guard(2)",
        "step": "filter(1) guard(1) filter(2) guard(2)",
        "run": "filter(1) guard(1) filter(2) guard(2)",
        "run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2)",
        "run_fuse_spent": "filter(1) guard(1) filter(2) guard(2)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) filter(2) guard(2)",
        "runner_load": "key(1) key(2) filter(1) guard(1) filter(2) guard(2)",
        "runner_state": "",
        "runner_step": "",
        "runner_run": "",
    },
    "guard_says_no_declared": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) filter(2) guard(2) | filter(1) guard(1) filter(2) guard(2) | | filter(1) guard(1) filter(2) guard(2)",
        "fire": "filter(1) guard(1) filter(2) guard(2)",
        "step": "filter(1) guard(1) filter(2) guard(2)",
        "run": "filter(1) guard(1) filter(2) guard(2)",
        "run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2)",
        "run_fuse_spent": "filter(1) guard(1) filter(2) guard(2)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) filter(2) guard(2)",
        "runner_load": "key(1) key(2) filter(1) guard(1) filter(2) guard(2)",
        "runner_state": "filter(1) guard(1) filter(2) guard(2)",
        "runner_step": "filter(1) guard(1) filter(2) guard(2)",
        "runner_run": "filter(1) guard(1) filter(2) guard(2)",
    },
    "token_in_use": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) filter(2) guard(2) priority(2) | | |",
        "fire": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "step": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "run": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "run_fuse_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "runner_load": "key(1) key(2) filter(1) guard(1) filter(2) guard(2) priority(2)",
        "runner_state": "",
        "runner_step": "",
        "runner_run": "",
    },
    "token_in_use_declared": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) filter(2) guard(2) priority(2) | filter(1) guard(1) filter(2) guard(2) priority(2) | | filter(1) guard(1) filter(2) guard(2) priority(2)",
        "fire": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "step": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "run": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "run_fuse_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "runner_load": "key(1) key(2) filter(1) guard(1) filter(2) guard(2) priority(2)",
        "runner_state": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "runner_step": "filter(1) guard(1) filter(2) guard(2) priority(2)",
        "runner_run": "filter(1) guard(1) filter(2) guard(2) priority(2)",
    },
    "output_place_full": {
        "build": "key(1) key(2)",
        "listing": "inhibitor(5) filter(1) guard(1) over_all([3, 4]) | | |",
        "fire": "inhibitor(5) filter(1) guard(1) over_all([3, 4])",
        "step": "inhibitor(5) filter(1) guard(1) over_all([3, 4])",
        "run": "inhibitor(5) filter(1) guard(1) over_all([3, 4])",
        "run_fuse_not_spent": "inhibitor(5) filter(1) guard(1) over_all([3, 4])",
        "run_fuse_spent": "inhibitor(5) filter(1) guard(1) over_all([3, 4])",
        "concurrent_run_fuse_not_spent": "inhibitor(5) filter(1) guard(1) over_all([3, 4])",
        "concurrent_run_fuse_spent": "inhibitor(5) filter(1) guard(1) over_all([3, 4])",
        "runner_load": "key(1) key(2) inhibitor(5) filter(1) guard(1) over_all([3, 4])",
        "runner_state": "",
        "runner_step": "",
        "runner_run": "",
    },
    "two_arcs": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1, 10) guard(1, 20) filter(2) guard(2, 10) priority(2, 10) | | |",
        "fire": "filter(1) guard(1, 10) guard(1, 20) filter(2) guard(2, 10) priority(2, 10) function(2, 10)",
        "step": "filter(1) guard(1, 10) guard(1, 20) filter(2) guard(2, 10) priority(2, 10) function(2, 10)",
        "run": "filter(1) guard(1, 10) guard(1, 20) filter(2) guard(2, 10) priority(2, 10) function(2, 10) filter(1) guard(1, 20)",
        "run_fuse_not_spent": "filter(1) guard(1, 10) guard(1, 20) filter(2) guard(2, 10) priority(2, 10) function(2, 10) filter(1) guard(1, 20)",
        "run_fuse_spent": "filter(1) guard(1, 10) guard(1, 20) filter(2) guard(2, 10) priority(2, 10)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1, 10) guard(1, 20) filter(2) guard(2, 10) priority(2, 10) function(2, 10) filter(1) guard(1, 20)",
        "concurrent_run_fuse_spent": "filter(1) guard(1, 10) guard(1, 20) filter(2) guard(2, 10) priority(2, 10)",
        "runner_load": "key(1) key(2) filter(1) guard(1, 10) guard(1, 20) filter(2) guard(2, 10) priority(2, 10)",
        "runner_state": "",
        "runner_step": "function(2, 10) filter(1) guard(1, 20)",
        "runner_run": "function(2, 10) filter(1) guard(1, 20)",
    },
    "auto_concurrency_two": {
        "build": "key(1) key(2) key(3)",
        "listing": "filter(1) guard(1) priority(1) filter(2) guard(2) | | |",
        "fire": "filter(1) guard(1) priority(1) function(1)",
        "step": "filter(1) guard(1) priority(1) function(1) filter(2) guard(2) priority(2) function(2)",
        "run": "filter(1) guard(1) priority(1) function(1) filter(2) guard(2) priority(2) function(2) filter(3) guard(3) priority(3) function(3)",
        "run_fuse_not_spent": "filter(1) guard(1) priority(1) function(1) filter(2) guard(2) priority(2) function(2) filter(3) guard(3) priority(3) function(3)",
        "run_fuse_spent": "filter(1) guard(1) priority(1)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) priority(1) function(1) filter(2) guard(2) priority(2) function(2) filter(3) guard(3) priority(3) function(3)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) priority(1)",
        "runner_load": "key(1) key(2) key(3) filter(1) guard(1) priority(1) filter(2) guard(2)",
        "runner_state": "",
        "runner_step": "function(1) filter(2) guard(2) priority(2) function(2) filter(3) guard(3) priority(3)",
        "runner_run": "function(1) filter(2) guard(2) priority(2) filter(3) guard(3) function(2) filter(3) guard(3) priority(3) function(3)",
    },
    "timed": {
        "build": "key(1) key(2) filter(1) guard(1) priority(1) timing(09:00:00)",
        "listing": "| | |",
        "fire": "",
        "step": "",
        "run": "",
        "run_fuse_not_spent": "",
        "run_fuse_spent": "",
        "concurrent_run_fuse_not_spent": "",
        "concurrent_run_fuse_spent": "",
        "runner_load": "key(1) key(2) filter(1) guard(1) priority(1) timing(08:00:00) timing(09:00:00)",
        "runner_state": "",
        "runner_step": "",
        "runner_run": "",
    },
    "net_inside": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) priority(1) | | |",
        "fire": "filter(1) guard(1) priority(1) function(1)",
        "step": "",
        "run": "filter(1) guard(1) priority(1) function(1) filter(2) guard(2) priority(2) function(2)",
        "run_fuse_not_spent": "filter(1) guard(1) priority(1) function(1) filter(2) guard(2) priority(2) function(2)",
        "run_fuse_spent": "filter(1) guard(1) priority(1)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) priority(1) function(1) filter(2) guard(2) priority(2) function(2)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) priority(1)",
        "runner_load": "key(1) key(2) filter(1) guard(1) priority(1)",
        "runner_state": "",
        "runner_step": "",
        "runner_run": "function(1) filter(2) guard(2) priority(2) function(2)",
    },
    "guard_says_no_inside": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) filter(2) guard(2) | | |",
        "fire": "filter(1) guard(1) filter(2) guard(2)",
        "step": "",
        "run": "filter(1) guard(1) filter(2) guard(2)",
        "run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2)",
        "run_fuse_spent": "filter(1) guard(1) filter(2) guard(2)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) filter(2) guard(2)",
        "runner_load": "key(1) key(2) filter(1) guard(1) filter(2) guard(2)",
        "runner_state": "",
        "runner_step": "",
        "runner_run": "",
    },
    "guard_says_no_inside_declared": {
        "build": "key(1) key(2)",
        "listing": "filter(1) guard(1) filter(2) guard(2) | filter(1) guard(1) filter(2) guard(2) | | filter(1) guard(1) filter(2) guard(2)",
        "fire": "filter(1) guard(1) filter(2) guard(2)",
        "step": "",
        "run": "filter(1) guard(1) filter(2) guard(2)",
        "run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2)",
        "run_fuse_spent": "filter(1) guard(1) filter(2) guard(2)",
        "concurrent_run_fuse_not_spent": "filter(1) guard(1) filter(2) guard(2)",
        "concurrent_run_fuse_spent": "filter(1) guard(1) filter(2) guard(2)",
        "runner_load": "key(1) key(2) filter(1) guard(1) filter(2) guard(2)",
        "runner_state": "filter(1) guard(1) filter(2) guard(2)",
        "runner_step": "",
        "runner_run": "filter(1) guard(1) filter(2) guard(2)",
    },
}

# Why each situation marked ``+`` asks twice: only a transition that reads external state does.
JUSTIFIED = {
    "can_launch_declared": "the runner tells the state after a landing, and the run's next round is a new choice",
}

# Where one function is asked more than once of different tokens, and why that is right.
DIFFERENT_TOKENS = {
    "can_launch": "a run asks of the next token once the firing before has landed",
    "second_token_accepted": "the guard refused the first token, so the search asks of the second",
    "guard_says_no": "each token is asked of in turn until none is left",
    "token_in_use": "the token in use is asked of only once no free token does",
    "two_arcs": "the guard is asked of each pair in turn until one passes, and of the pair left once the firing changed both places",
    "auto_concurrency_two": "the second firing is asked of the tokens the first leaves",
    "timed": "the load sets the clock, so the runner notes the start again, at another instant",
    "net_inside": "as can_launch, in the net the token carries",
    "guard_says_no_inside": "as guard_says_no, in the net the token carries",
}


@pytest.mark.parametrize("act", ACTS)
@pytest.mark.parametrize("name", SITUATIONS)
async def test_an_act_asks_what_is_recorded(name: str, act: str):
    declared = name.endswith("_declared")
    assert repeats_marked(await asked_by(act, name), declared) == ASKED[name][act].replace("+", "~")


@pytest.mark.parametrize("act", ACTS)
@pytest.mark.parametrize("name", SITUATIONS)
async def test_no_act_repeats_a_call_with_the_same_arguments_in_one_piece_of_work(name: str, act: str):
    """The general check, on what the act asks now and not on what is recorded: no
    function is called twice with the same arguments in one piece of work. The one
    exception, of a transition that reads external state alone, is a new piece of
    work that the calls recorded cannot tell apart (``JUSTIFIED``), named with its
    reason. A run's last round, its check before it ends and what it says it waits for
    are one piece of work, and so are a round's check of a spent fuse and its choice, in
    the net run and in a net inside, in either mode."""
    declared = name.endswith("_declared")
    repeated = [call for call in repeats_marked(await asked_by(act, name), declared).split() if call.endswith("~")]
    assert not repeated or (declared and name in JUSTIFIED and "+" in ASKED[name][act]), repeated


async def test_every_repeat_recorded_has_its_reason():
    marked = {name for name, acts in ASKED.items() if any("+" in line for line in acts.values())}
    assert marked == set(JUSTIFIED)
    assert all(name.endswith("_declared") for name in JUSTIFIED), "only external state is asked again"
    assert all("*" not in line and "~" not in line for acts in ASKED.values() for line in acts.values())
    assert set(ASKED) == set(SITUATIONS) and all(set(acts) == set(ACTS) for acts in ASKED.values())


async def test_a_key_is_asked_once_of_each_token_as_it_lands_and_by_no_act():
    for name, acts in ASKED.items():
        tokens = "key(1) key(2) key(3)" if name == "auto_concurrency_two" else "key(1) key(2)"
        assert acts["build"].startswith(tokens) and acts["runner_load"].startswith(tokens)
        assert all("key(" not in line for act, line in acts.items() if act not in ("build", "runner_load"))
