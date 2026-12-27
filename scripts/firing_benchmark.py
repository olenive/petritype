#!/usr/bin/env python3
"""The firing benchmark: what one firing of a small, ordinary net costs.

The net and the cases are those of ``dev-docs/BENCHMARK.md`` in the Rust
library, ``../petritype-rs``, so that the two libraries' figures can be set side
by side; Python adds the case ``runner``, the net served by the protocol runner
in this process, and the small-net cases. Every case takes the net from N tokens
to quiescence and, before its time counts, checks that it fired 4N times and
ended in the marking the document states, so a figure never comes from a net
that did something else.

The small-net cases (``small-...``) time what a program that runs many small nets
pays: R runs of the echo net (``EchoNet``), each from as many tokens as it fires,
1 and 5, and each checked as it ends: its firings counted, its tokens all in
Outputs in their order and, where it is observed, one launch and one landing seen
for each firing. From the two sizes the report works out what a run costs and
what a firing costs, in microseconds.

The many-nets cases (``many-...``) time one call that reaches one of many nets, or none
of them: an outer net holds N vehicles in one place, each carrying a small net, N 3 and
3 000, and each call is a put, a firing or a request to the runner's owner, in this
process with no stream, on a vehicle chosen evenly over the place, checked as it returns.
The report gives microseconds a call, and for the load, which is made once, for each net.

The under-way cases (``under-way-...``) time one firing that takes from a place and puts
back what it took, while N other firings, N 10 and 1 000, are reserved there: at a place of
tokens with a capacity, and at a quantitative place, where what each firing holds is added
up afresh; there the others take, or, in ``under-way-reads``, read. In
``under-way-no-function`` the firing timed has no transition function, where in the others it is
an inline one, and in ``under-way-named`` its binding function gives its amounts besides. The report gives microseconds a call.

The batch case (``batch-amount``) times one batch firing of an amount alone, which does its
transition 10 times or 1 000 000 times and should cost the same.

    just bench [--case NAME] [--tokens N] [--runs R] [--repeats R] [--json PATH]

prints nanoseconds per firing, the median, least and most of R timed samples (9
unless given) after 3 not timed, each one run, or 200 runs of a small net unless
``--runs`` says otherwise, for N = 1 000 and 10 000 tokens unless given, and
with ``--json`` writes the same as JSON, a relative path read from where
``just`` was started. No gate runs it: its figures depend on the machine and its
load. It needs the base install alone, and times with ``time.perf_counter_ns``.

Each run is on a fresh net; building it, attaching an observer, collecting the
garbage the sample before left and checking the end are not timed.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import functools
import gc
import importlib.metadata
import json
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from pydantic import BaseModel

from petritype import (
    AmountArc,
    Arcs,
    BindingFunctions,
    ExecutionMode,
    FiringCounts,
    Guards,
    Landed,
    Launched,
    Net,
    NestedNets,
    NetOperations,
    PathStep,
    Place,
    QuantitativePlace,
    Results,
    RunContext,
    Runner,
    RunSummary,
    Transition,
    TransitionStatuses,
    petri_net,
)
from petritype.runner.owner import Owner
from petritype.runner.process import Process, ProtocolStream
from petritype.runner.registry import Registry

# The one token of Settings, which Scale reads.
FACTOR = 3
# Firings per token of Source: Shift, Scale and Sort once each, Pair and Halve once for every two.
FIRINGS_PER_TOKEN = 4
# The numbers of tokens measured unless --tokens names one.
TOKENS = (1_000, 10_000)
# Samples made and not timed before the timed ones, for each case and number.
WARM_UP = 3
# Samples timed for each case and number unless --repeats says otherwise.
REPEATS = 9
# The tokens, and so the firings, of each run of a small-net case: two sizes, from which
# what a run costs and what a firing costs are worked out.
SMALL_TOKENS = (1, 5)
# The runs of a small-net case in each sample unless --runs says otherwise.
RUNS = 200
# Each case's name and how it drives the net, in the order they run.
CASES = (
    ("run", "sequential run, inline, unobserved"),
    ("step", "step in a loop, inline"),
    ("fire", "fire naming each transition, inline"),
    ("concurrent", "concurrent run, inline"),
    ("observed", "sequential run, inline, observer doing nothing"),
    ("recorded", "sequential run, inline, events recorded"),
    ("threads", "sequential run, each function on a thread"),
    ("runner", "the protocol runner in process, start to its stop, inline"),
    ("plain", "the same arithmetic in a plain loop, no net"),
    ("small-inline", "runs of the echo net, inline"),
    ("small-thread", "runs of the echo net, the function on a thread"),
    ("small-async", "runs of the echo net, an async function"),
    ("small-observed", "runs of the echo net, inline, an observer keeping events"),
)
# How each small-net case runs its transition function.
SMALL_CASES = {"small-inline": "inline", "small-thread": "thread", "small-async": "async", "small-observed": "inline"}
# The many-nets cases, in the order they run.
MANY_CASES = (
    ("many-nothing", "a put of no tokens into a carried net"),
    ("many-put", "a put and a take in a carried net"),
    ("many-inside", "fire naming a transition of a carried net, inline"),
    ("many-outside", "fire in the outer net, touching no carried net"),
    ("many-move", "fire in the outer net, moving a vehicle, inline"),
    ("many-inject", "the runner's inject into a carried net, by path"),
    ("many-request", "the runner's fire in the outer net"),
    ("many-load", "the runner's load, for each net loaded"),
)
# The under-way cases, in the order they run.
UNDER_WAY_CASES = (
    ("under-way-tokens", "fire at a place of tokens where firings are reserved"),
    ("under-way-amount", "fire at a quantitative place where firings are reserved"),
    ("under-way-no-function", "the same, of a transition with no transition function"),
    ("under-way-reads", "the same, where each firing reserved reads there"),
    ("under-way-named", "the same, of amounts a binding function gives and no transition function"),
)
# The firings reserved in the under-way cases.
UNDER_WAY = (10, 1_000)
# The batch cases, in the order they run, and the times each firing of theirs does its transition.
BATCH_CASES = (("batch-amount", "a batch firing of an amount alone, inline"),)
TIMES = (10, 1_000_000)
# The nets of the many-nets cases, and the calls of each sample but the load's, one.
NETS = (3, 3_000)
CALLS = 30
# The places, and the transitions, in the order they are declared.
PLACES = ("Source", "Settings", "Shifted", "Scaled", "Even", "Odd", "Pairs", "Done")
TRANSITIONS = ("Shift", "Scale", "Sort", "Pair", "Halve")
# The name the runner serves the net by.
NET_NAME = "firing-benchmark"
# How long the runner case waits for an answer or for the run's stop, in seconds.
RUNNER_PATIENCE = 600.0


# The transition functions, which the net and the plain loop share.


def shift(number: int) -> int:
    return number + 1


def scale(number: int, factor: int) -> int:
    return number * factor


def sort(number: int) -> Results:
    """Even numbers along ``even``, odd ones along ``odd``."""
    return Results(even=number) if number % 2 == 0 else Results(odd=number)


def pair(even: int, odd: int) -> int:
    return even + odd


def odd_total(total: int) -> bool:
    """Halve's guard: the sum of an even and an odd number is odd, so it holds for
    every token this net makes, and is asked at every firing."""
    return total % 2 == 1


def halve(total: int) -> int:
    return (total - 1) // 2


def echo(value: int) -> list[int]:
    """The echo net's transition function: the int it takes, given back as a list."""
    return [value]


async def echo_async(value: int) -> list[int]:
    return [value]


class BenchmarkError(Exception):
    """A run did not end as the description says: the benchmark stops."""


class BenchmarkNet:
    """Functions that build the benchmark net and check how a run of it ended."""

    @staticmethod
    def build(tokens: int, *, inline: bool = True, record_events: bool = False) -> Net:
        """The net of ``BENCHMARK.md``, ``tokens`` tokens in Source, its transition
        functions inline or each on a thread of its own."""
        return NetOperations.build([
            Place("Source", int, list(range(tokens))),
            Place("Settings", int, [FACTOR]),
            Place("Shifted", int),
            Place("Scaled", int),
            Place("Even", int),
            Place("Odd", int),
            Place("Pairs", int),
            Place("Done", int),
            Transition(
                "Shift", shift, inline=inline,
                inputs=[Arcs.take("number", "Source")],
                outputs=[Arcs.output("shifted", "Shifted")],
            ),
            Transition(
                "Scale", scale, inline=inline,
                inputs=[Arcs.take("number", "Shifted"), Arcs.read("factor", "Settings")],
                outputs=[Arcs.output("scaled", "Scaled")],
            ),
            Transition(
                "Sort", sort, inline=inline,
                inputs=[Arcs.take("number", "Scaled")],
                outputs=[
                    Arcs.output("even", "Even", at_least=0, at_most=1),
                    Arcs.output("odd", "Odd", at_least=0, at_most=1),
                ],
            ),
            Transition(
                "Pair", pair, inline=inline,
                inputs=[Arcs.take("even", "Even"), Arcs.take("odd", "Odd")],
                outputs=[Arcs.output("total", "Pairs")],
            ),
            Transition(
                "Halve", halve, inline=inline, guard=Guards.function(odd_total),
                inputs=[Arcs.take("total", "Pairs")],
                outputs=[Arcs.output("half", "Done")],
            ),
        ], record_events=record_events)

    @staticmethod
    def expected_done(tokens: int) -> list[int]:
        """What Done holds at the end: 6i - 2 for i from 1 to ``tokens / 2``, oldest first."""
        return [6 * i - 2 for i in range(1, tokens // 2 + 1)]

    @staticmethod
    def expected_marking(tokens: int) -> dict[str, list[int]]:
        """Every place's tokens at the end, oldest first: Settings holds the factor,
        Done ``expected_done``, every other place nothing."""
        marking: dict[str, list[int]] = {name: [] for name in PLACES}
        marking["Settings"] = [FACTOR]
        marking["Done"] = BenchmarkNet.expected_done(tokens)
        return marking

    @staticmethod
    def check(case: str, net: Net, tokens: int) -> None:
        """Raise ``BenchmarkError`` unless the net ended as the description says: 4N
        firings reserved, launched and landed and none failed, nothing reserved,
        in flight, between tries or abandoned, nothing enabled, and every place
        holding what ``expected_marking`` says."""
        firings = tokens * FIRINGS_PER_TOKEN
        counts = FiringCounts.of_net(net)
        Checks.equal(case, "firings reserved, launched, landed and failed",
                     (counts.reserved, counts.launched, counts.landed, counts.failed), (firings, firings, firings, 0))
        held = NetOperations.in_flight_summary(net)
        Checks.equal(case, "firings reserved, in flight, between tries and abandoned",
                     (held.reserved, held.in_flight, held.between_tries, held.abandoned), (0, 0, 0, 0))
        enabled = [name for name, status in TransitionStatuses.of_net(net).items() if status.enabling.enabled]
        Checks.equal(case, "the transitions enabled", enabled, [])
        marking = {place.name: list(place.tokens) for place in net.places}
        Checks.equal(case, "the marking", marking, BenchmarkNet.expected_marking(tokens))


class EchoNet:
    """Functions that build the echo net, the small net of the small-net cases, and
    check how a run of it ended."""

    @staticmethod
    def build(tokens: int, how: str) -> Net:
        """Inputs, a place of ``tokens`` ints, 0 first; Outputs; and Echo, which takes
        one int from Inputs and gives it back as a list along its arc to Outputs, its
        function inline, on a thread or async (``how``)."""
        return NetOperations.build([
            Place("Inputs", int, list(range(tokens))),
            Place("Outputs", int),
            Transition(
                "Echo", echo_async if how == "async" else echo, inline=how == "inline",
                inputs=[Arcs.take("value", "Inputs")],
                outputs=[Arcs.output("echoed", "Outputs", at_most="any")],
            ),
        ], expect_acyclic=True)

    @staticmethod
    def check(case: str, net: Net, summary: RunSummary, tokens: int, events: Optional[list[Any]]) -> None:
        """Raise ``BenchmarkError`` unless the run came to rest having reserved,
        launched and landed ``tokens`` firings and failed none, with nothing left
        reserved, in flight, between tries or abandoned, Inputs empty and Outputs
        holding 0, 1, ... in that order; and, for ``events`` observed, unless they
        hold one launch and one landing for each firing."""
        said = "the echo net's description says"
        Checks.equal(case, "whether the run quiesced", summary.quiesced, True, said)
        counts = summary.counts
        Checks.equal(case, "firings reserved, launched, landed and failed",
                     (counts.reserved, counts.launched, counts.landed, counts.failed), (tokens, tokens, tokens, 0), said)
        held = NetOperations.in_flight_summary(net)
        Checks.equal(case, "firings reserved, in flight, between tries and abandoned",
                     (held.reserved, held.in_flight, held.between_tries, held.abandoned), (0, 0, 0, 0), said)
        marking = {place.name: list(place.tokens) for place in net.places}
        Checks.equal(case, "the marking", marking, {"Inputs": [], "Outputs": list(range(tokens))}, said)
        if events is not None:
            launched = sum(1 for event in events if isinstance(event, Launched))
            landed = sum(1 for event in events if isinstance(event, Landed))
            Checks.equal(case, "the launches and landings observed", (launched, landed), (tokens, tokens), said)


class Checks:
    """Functions that stop the benchmark when a run ended otherwise than it should."""

    @staticmethod
    def equal(case: str, what: str, found: Any, expected: Any, said: str = "BENCHMARK.md says") -> None:
        if found != expected:
            shown = repr(found)
            if len(shown) > 300:
                shown = shown[:300] + "..."
            raise BenchmarkError(f"{case}: {what} are {shown}, not as {said}")


class Plain:
    """The net's arithmetic as plain calls, for scale."""

    @staticmethod
    def run(source: list[int], factor: int) -> tuple[list[int], int]:
        """The transition functions called directly, a list for each place, in the
        order the sequential run fires: what ends in Done, and how many calls of a
        transition function were made."""
        calls = 0
        shifted = []
        for number in source:
            shifted.append(shift(number))
            calls += 1
        scaled = []
        for number in shifted:
            scaled.append(scale(number, factor))
            calls += 1
        even: list[int] = []
        odd: list[int] = []
        for number in scaled:
            placed = sort(number).by_arc
            if "even" in placed:
                even.append(placed["even"])
            else:
                odd.append(placed["odd"])
            calls += 1
        pairs = []
        for one, other in zip(even, odd):
            pairs.append(pair(one, other))
            calls += 1
        done = []
        for total in pairs:
            if odd_total(total):
                done.append(halve(total))
                calls += 1
        return done, calls


class Drives:
    """Functions that drive a net to quiescence as each case does."""

    @staticmethod
    async def run(net: Net, mode: ExecutionMode) -> bool:
        """A run in ``mode``; whether it quiesced."""
        summary = await Runner.run(RunContext(net=net, mode=mode))
        return summary.quiesced

    @staticmethod
    async def steps(net: Net) -> None:
        while await NetOperations.step(net):
            pass

    @staticmethod
    async def fires(net: Net, tokens: int) -> None:
        """Each transition named, in the order the sequential run fires them, so that
        the two differ only in who chooses."""
        for transition, times in (
            ("Shift", tokens), ("Scale", tokens), ("Sort", tokens), ("Pair", tokens // 2), ("Halve", tokens // 2),
        ):
            for _ in range(times):
                await NetOperations.fire(net, transition)


class Host:
    """The far end of the runner's protocol stream, in this process: the file the
    runner's writer writes to (``write`` and ``flush`` are all it asks of one). It
    counts what is written, hands over the answers awaited by request id, and notes
    the moment the run's ``execution_stopped`` is written, scanning for it without
    reading the lines, so that what it adds to a firing is small."""

    def __init__(self) -> None:
        self.lines = 0
        self.written = 0
        self.awaited: dict[str, asyncio.Future] = {}
        self.stopped: asyncio.Future = asyncio.get_running_loop().create_future()
        self.stopped_at: Optional[int] = None

    def write(self, data: bytes) -> int:
        self.written += len(data)
        self.lines += data.count(b"\n")
        stopped = b'"execution_stopped"' in data
        if stopped and self.stopped_at is None:
            self.stopped_at = time.perf_counter_ns()
        if self.awaited or stopped:
            for raw in data.splitlines():
                line = json.loads(raw)
                answered = self.awaited.pop(str(line.get("id")), None)
                if answered is not None and not answered.done():
                    answered.set_result(line)
                if line.get("method") == "execution_stopped" and not self.stopped.done():
                    self.stopped.set_result(line["params"])
        return len(data)

    def flush(self) -> None:
        pass


class RunnerCase:
    """Functions for the ``runner`` case: the net loaded in the protocol runner,
    served in this process as ``python -m petritype.runner`` serves it, stdin a
    pipe and stdout a ``Host``, and run from ``start`` to its stop."""

    @staticmethod
    def registry() -> Registry:
        @petri_net(name=NET_NAME, mode="batch", description="The firing benchmark's net, every function inline")
        def firing_benchmark(tokens: int) -> Net:
            return BenchmarkNet.build(tokens)

        return Registry.from_factories([firing_benchmark])

    @staticmethod
    async def ask(host: Host, stdin: int, request_id: str, method: str, params: dict) -> dict:
        """Send one request and wait for its answer; ``BenchmarkError`` for an error."""
        answer = asyncio.get_running_loop().create_future()
        host.awaited[request_id] = answer
        os.write(stdin, (json.dumps({"id": request_id, "method": method, "params": params}) + "\n").encode())
        line = await asyncio.wait_for(answer, RUNNER_PATIENCE)
        if "error" in line:
            raise BenchmarkError(f"runner: {method} answered {line['error']}")
        return line["result"]

    @staticmethod
    async def time_once(registry: Registry, tokens: int) -> int:
        """Load the net, time it from ``start`` until the runner writes its
        ``execution_stopped``, check it through the protocol and shut the runner
        down: the nanoseconds the run took."""
        host = Host()
        stdin_read, stdin = os.pipe()
        serving = asyncio.get_running_loop().create_task(
            Process.serve(registry, ProtocolStream(host), stdin_read, period=RUNNER_PATIENCE * 10),  # type: ignore[arg-type]  # a Host is the file the writer needs
        )
        try:
            loaded = await RunnerCase.ask(host, stdin, "load", "load", {"net": NET_NAME, "params": {"tokens": tokens}})
            Checks.equal("runner", "the load", loaded.get("status"), "loaded")
            gc.collect()
            started = time.perf_counter_ns()
            answer = await RunnerCase.ask(host, stdin, "start", "start", {})
            stop = await asyncio.wait_for(host.stopped, RUNNER_PATIENCE)
            if host.stopped_at is None:
                raise BenchmarkError("runner: the stop was read but not timed")
            elapsed = host.stopped_at - started
            Checks.equal("runner", "the start", answer.get("status"), "started")
            Checks.equal("runner", "the reason it stopped", stop.get("reason"), "no_enabled_transitions")
            await RunnerCase.check(host, stdin, tokens)
            await RunnerCase.ask(host, stdin, "shutdown", "shutdown", {})
            airborne = await asyncio.wait_for(serving, RUNNER_PATIENCE)
            Checks.equal("runner", "whether a firing was in flight at the end", airborne, False)
        finally:
            if not serving.done():
                serving.cancel()
            os.close(stdin)  # the reader thread reads its end of file and ends
            for thread in threading.enumerate():
                if thread.name in ("petritype-runner-reader", "petritype-runner-heartbeat"):
                    thread.join(RUNNER_PATIENCE)
            os.close(stdin_read)
        return elapsed

    @staticmethod
    async def check(host: Host, stdin: int, tokens: int) -> None:
        """The checks ``BenchmarkNet.check`` makes, read through the protocol."""
        firings = tokens * FIRINGS_PER_TOKEN
        state = await RunnerCase.ask(host, stdin, "state", "get_state", {"token_limit": 1})
        Checks.equal("runner", "whether the net runs", state["running"], False)
        Checks.equal("runner", "the counts", state["progress"]["counts"],
                     {"reserved": firings, "launched": firings, "landed": firings, "failed": 0})
        for name, transition in state["transitions"].items():
            Checks.equal("runner", f"{name}'s enabling and firings", (
                transition["enabled"], transition["reserved"], transition["in_flight"],
            ), (False, [], []))
        expected = BenchmarkNet.expected_marking(tokens)
        counts = {name: place["count"] for name, place in state["marking"]["places"].items()}
        Checks.equal("runner", "the tokens in each place", counts, {name: len(held) for name, held in expected.items()})
        for name in ("Settings", "Done"):
            labels: list[str] = []
            while len(labels) < counts[name]:
                page = await RunnerCase.ask(host, stdin, f"{name}-{len(labels)}", "get_place_tokens", {
                    "place": name, "offset": len(labels), "limit": 1000,
                })
                labels.extend(token["label"] for token in page["tokens"])
                if not page["has_more"]:
                    break
            Checks.equal("runner", f"the tokens of {name}", labels, [repr(token) for token in expected[name]])


class SmallNets:
    """Functions that time the small-net cases."""

    @staticmethod
    async def time_once(case: str, tokens: int, runs: int) -> int:
        """``runs`` runs of the echo net, each a fresh net from ``tokens`` tokens,
        checked as it ends: how long they took together, in nanoseconds, each from
        its ``RunContext``'s construction to the end of its run."""
        nets = [EchoNet.build(tokens, SMALL_CASES[case]) for _ in range(runs)]
        gc.collect()
        elapsed = 0
        for net in nets:
            events: Optional[list[Any]] = None
            if case == "small-observed":
                events = []
                NetOperations.observe(net, functools.partial(SmallNets.keep, events))
            started = time.perf_counter_ns()
            summary = await Runner.run(RunContext(net=net))
            elapsed += time.perf_counter_ns() - started
            EchoNet.check(case, net, summary, tokens, events)
        return elapsed

    @staticmethod
    def keep(events: list[Any], event: Any, path: Any, net: Any) -> None:
        """The observer of the ``small-observed`` case, given its list: it keeps each event."""
        events.append(event)


class Vehicle(BaseModel):
    """A token of the many-nets cases, which carries a small net."""

    name: int
    cabin: Net

    def __petritype_nets__(self) -> dict[str, Net]:
        return {"cabin": self.cabin}


class ManyNets:
    """Functions that build the net of the many-nets cases and time one call on it."""

    @staticmethod
    def small() -> Net:
        """The net a vehicle carries: Up takes an int from Low and lands one more in High."""
        return NetOperations.build([
            Place("Low", int, port=True),
            Transition(
                "Up", shift, inline=True,
                inputs=[Arcs.take("number", "Low")], outputs=[Arcs.output("shifted", "High")],
            ),
            Place("High", int, port=True),
        ])

    @staticmethod
    def build(nets: int) -> Net:
        """The outer net: ``nets`` vehicles in Depot; Beat, which counts in Ready and
        touches no vehicle; and Drive, which moves the oldest vehicle of Depot to Yard."""
        return NetOperations.build([
            Place(
                "Depot", Vehicle, [Vehicle(name=name, cabin=ManyNets.small()) for name in range(nets)],
                nested=True, stepping="passive", port=True,
            ),
            Place("Yard", Vehicle, nested=True, stepping="passive", port=True),
            Place("Ready", int, [0]),
            Transition(
                "Beat", shift, inline=True,
                inputs=[Arcs.take("number", "Ready")], outputs=[Arcs.output("shifted", "Ready")],
            ),
            Transition(
                "Drive", ManyNets.same, inline=True,
                inputs=[Arcs.take("vehicle", "Depot")], outputs=[Arcs.output("same", "Yard")],
            ),
        ], exposed=True)

    @staticmethod
    def same(vehicle: Vehicle) -> Vehicle:
        return vehicle

    @staticmethod
    def registry() -> Registry:
        @petri_net(name=NET_NAME, mode="batch", description="The net of the many-nets cases")
        def many_nets(nets: int) -> Net:
            return ManyNets.build(nets)

        return Registry.from_factories([many_nets])

    @staticmethod
    async def ask(owner: Owner, method: str, params: dict) -> int:
        """One request to ``owner``, checked: how long it took, in nanoseconds."""
        started = time.perf_counter_ns()
        out = await owner.handle({"id": "1", "method": method, "params": params})
        elapsed = time.perf_counter_ns() - started
        for launch in out.launches:
            launch.coroutine.close()  # the wake it hands out, which nobody waits for here
        if "error" in out.lines[-1]:
            raise BenchmarkError(f"many nets: {method} answered {out.lines[-1]['error']}")
        return elapsed

    @staticmethod
    async def loaded(nets: int) -> tuple[Owner, Net, int]:
        """The outer net loaded in the runner's owner, and how long the load took."""
        owner = Owner(ManyNets.registry())
        elapsed = await ManyNets.ask(owner, "load", {"net": NET_NAME, "params": {"nets": nets}})
        assert owner._loaded is not None
        net = owner._loaded.outer.net
        Checks.equal("many-load", "the vehicles loaded", len(net.place("Depot").tokens), nets, "asked")
        return owner, net, elapsed

    @staticmethod
    async def call(case: str, net: Net, owner: Optional[Owner], at: int) -> int:
        """One call of ``case`` on the vehicle at position ``at`` of Depot, checked: how
        long it took, in nanoseconds. What puts the net back is not timed."""
        depot = net.place("Depot")
        inner, token = depot.tokens[at].cabin, depot.token_ids[at]
        if case == "many-nothing":
            started = time.perf_counter_ns()
            NestedNets.put(inner, "Low", [])
            return time.perf_counter_ns() - started
        if case == "many-put":
            started = time.perf_counter_ns()
            NestedNets.put(inner, "Low", [at])
            taken = NestedNets.take(inner, "Low")
            elapsed = time.perf_counter_ns() - started
            Checks.equal(case, "the tokens taken", taken, [at], "put")
            return elapsed
        if case == "many-inside":
            NestedNets.put(inner, "Low", [at])
            started = time.perf_counter_ns()
            await NetOperations.fire(inner, "Up")
            elapsed = time.perf_counter_ns() - started
            Checks.equal(case, "the tokens landed", NestedNets.take(inner, "High"), [at + 1], "the transition says")
            return elapsed
        if case == "many-move":
            started = time.perf_counter_ns()
            await NetOperations.fire(net, "Drive")
            elapsed = time.perf_counter_ns() - started
            NestedNets.put(net, "Depot", NestedNets.take(net, "Yard"))
            return elapsed
        if case == "many-inject":
            assert owner is not None
            path = [{**PathStep("Depot", token, "cabin")._asdict(), "token": str(token)}]
            elapsed = await ManyNets.ask(owner, "inject", {"place": "Low", "token": at, "path": path})
            Checks.equal(case, "the tokens injected", NestedNets.take(inner, "Low"), [at], "asked")
            return elapsed
        before = net.place("Ready").tokens[0]
        started = time.perf_counter_ns()
        if case == "many-request":
            assert owner is not None
            elapsed = await ManyNets.ask(owner, "fire", {"transition": "Beat"})
        else:
            await NetOperations.fire(net, "Beat")
            elapsed = time.perf_counter_ns() - started
        Checks.equal(case, "the count in Ready", net.place("Ready").tokens[0], before + 1, "the transition says")
        return elapsed

    @staticmethod
    async def row(case: str, how: str, nets: int, repeats: int) -> Row:
        """Time ``repeats`` samples of ``case`` among ``nets`` nets after ``WARM_UP`` not
        timed: nanoseconds a call, or for the load, made once, nanoseconds a net."""
        if case == "many-load":
            gc.collect()
            samples = [(await ManyNets.loaded(nets))[2] / nets]
            return Row(case=case, how=how, tokens=nets, firings=1, runs=1, samples=samples)
        owner, net, _elapsed = await ManyNets.loaded(nets) if case in ("many-inject", "many-request") \
            else (None, ManyNets.build(nets), 0)
        samples = []
        for sample in range(WARM_UP + repeats):
            gc.collect()
            gc.disable()
            try:
                # Spread evenly over the place, since a search of it costs by where the vehicle is.
                taken = [
                    await ManyNets.call(case, net, owner, (2 * each + 1) * nets // (2 * CALLS)) for each in range(CALLS)
                ]
            finally:
                gc.enable()
            if sample >= WARM_UP:
                samples.append(sum(taken) / CALLS)
        return Row(case=case, how=how, tokens=nets, firings=CALLS, runs=1, samples=samples)


class UnderWay:
    """Functions that build the net of the under-way cases and time one firing of it."""

    @staticmethod
    def same(taken: int) -> int:
        return taken

    @staticmethod
    def nothing() -> None:
        return None

    @staticmethod
    def one(taken: AmountArc[float]) -> dict[str, float]:
        """The binding function of ``under-way-named``: what the others take is fixed."""
        return {"x": min(taken.level.available, 1.0)}

    @staticmethod
    def build(case: str, reserved: int) -> Net:
        """Tank, a place with a capacity it is one short of reaching; Hold, whose firings take
        one from it, or read one there, and wait for their launch; and Turn, which takes one and
        puts one back."""
        if case == "under-way-tokens":
            tank: Any = Place("Tank", int, list(range(reserved + 1)), capacity=reserved + 2)
            taking, back = Arcs.take("taken", "Tank"), Arcs.output("back", "Tank")
            hold, turn = UnderWay.same, UnderWay.same
            held = [Arcs.output("held", "Held")]
        else:
            tank = QuantitativePlace("Tank", "real", reserved + 1, capacity=reserved + 2)
            taking, back = Arcs.take("taken", "Tank", amount=1.0), Arcs.output("back", "Tank", amount=1.0)
            hold, turn = UnderWay.nothing, UnderWay.nothing
            held = [Arcs.output("held", "Held", at_least=0, at_most=1)]
        turning: Any = Transition("Turn", turn, inline=True, inputs=[taking], outputs=[back])
        if case == "under-way-no-function":
            turning = Transition("Turn", None, inputs=[taking], outputs=[back])
        elif case == "under-way-named":
            turning = Transition(
                "Turn", None, binding_function=BindingFunctions.function(UnderWay.one),
                inputs=[Arcs.take("taken", "Tank", amount="x", at_most=1.0)], outputs=[Arcs.output("back", "Tank", amount="x")],
            )
        holding = Arcs.read("read", "Tank", amount=1.0) if case == "under-way-reads" else taking
        return NetOperations.build([
            tank,
            Place("Held", int),
            Transition("Hold", hold, inline=True, waits_for_launch=True, auto_concurrency=reserved,
                       inputs=[holding], outputs=held),
            turning,
        ])

    @staticmethod
    def present(case: str, net: Net) -> float:
        """How much Tank has now."""
        return len(net.place("Tank").tokens) if case == "under-way-tokens" else NestedNets.level(net, "Tank").amount

    @staticmethod
    async def row(case: str, how: str, reserved: int, repeats: int) -> Row:
        """Time ``repeats`` samples of ``CALLS`` firings of Turn each, after ``WARM_UP`` not
        timed, while ``reserved`` firings of Hold wait for their launch."""
        net = UnderWay.build(case, reserved)
        for _ in range(reserved):
            await NetOperations.fire(net, "Hold")
        Checks.equal(case, "the firings reserved", len(NetOperations.firings_reserved(net)), reserved, "asked")
        samples = []
        for sample in range(WARM_UP + repeats):
            gc.collect()
            started = time.perf_counter_ns()
            for _ in range(CALLS):
                await NetOperations.fire(net, "Turn")
            elapsed = time.perf_counter_ns() - started
            if sample >= WARM_UP:
                samples.append(elapsed / CALLS)
        present = reserved + 1 if case == "under-way-reads" else 1
        Checks.equal(case, "what is present in Tank", UnderWay.present(case, net), present, "the net says")
        landed = FiringCounts.of_transition(net, "Turn").landed
        Checks.equal(case, "the firings of Turn", landed, (WARM_UP + repeats) * CALLS, "asked")
        return Row(case=case, how=how, tokens=reserved, firings=CALLS, runs=1, samples=samples)


class BatchFiring:
    """Functions that build the net of the batch case and time its firings."""

    @staticmethod
    def build(times: int) -> Net:
        """Syrup, which holds ``times``, and Bottled, with room for as much; Bottle, a batch
        transition whose every time moves one from Syrup into Bottled; and Empty, which moves it
        back."""
        moving = (("Bottle", "Syrup", "Bottled"), ("Empty", "Bottled", "Syrup"))
        return NetOperations.build([
            QuantitativePlace("Syrup", "whole", times, capacity=times), QuantitativePlace("Bottled", "whole", capacity=times),
            *(Transition(name, UnderWay.nothing, inline=True, batch=True, inputs=[Arcs.take("taken", source, amount=1)],
                         outputs=[Arcs.output("put", target, amount=1)]) for name, source, target in moving),
        ])

    @staticmethod
    async def row(case: str, how: str, times: int, repeats: int) -> Row:
        """Time ``repeats`` samples of ``CALLS`` firings each, after ``WARM_UP`` not timed, each
        firing of Bottle or Empty moving all there is, in turn."""
        net, samples = BatchFiring.build(times), []
        for sample in range(WARM_UP + repeats):
            gc.collect()
            started = time.perf_counter_ns()
            for each in range(CALLS):
                await NetOperations.fire(net, "Empty" if each % 2 else "Bottle")
            elapsed = time.perf_counter_ns() - started
            if sample >= WARM_UP:
                samples.append(elapsed / CALLS)
        Checks.equal(case, "what Syrup holds", NestedNets.level(net, "Syrup").amount, times, "the net says")
        landed = FiringCounts.of_transition(net, "Bottle").landed
        Checks.equal(case, "the firings of Bottle", landed, (WARM_UP + repeats) * CALLS // 2, "each moves all there is, so")
        return Row(case=case, how=how, tokens=times, firings=CALLS, runs=1, samples=samples)


class Row(BaseModel):
    """The figures of one case at one number of tokens, in nanoseconds per firing:
    ``firings`` in each run, ``runs`` runs in each sample. For a many-nets case, of
    ``tokens`` nets, in nanoseconds a call, ``firings`` calls in each sample; for an under-way
    case likewise, ``tokens`` the firings reserved; for a batch case, the times of each firing."""

    case: str
    how: str
    tokens: int
    firings: int
    runs: int
    samples: list[float]


class SmallNetCost(BaseModel):
    """What a run and a firing of a small-net case cost, in microseconds, worked out
    from the medians of its rows at two sizes: the time of a run at each, and the
    straight line through the two."""

    case: str
    how: str
    runs: int
    tokens: tuple[int, int]
    per_run: float
    per_firing: float


class Figures:
    """Functions over the rows' samples."""

    @staticmethod
    def median(row: Row) -> float:
        return statistics.median(row.samples)

    @staticmethod
    def least(row: Row) -> float:
        return min(row.samples)

    @staticmethod
    def most(row: Row) -> float:
        return max(row.samples)

    @staticmethod
    def small_net_costs(rows: list[Row]) -> list[SmallNetCost]:
        """For each small-net case with rows at two sizes, what a run and a firing cost."""
        costs = []
        for case in SMALL_CASES:
            sized = {row.tokens: row for row in rows if row.case == case}
            if len(sized) != 2:
                continue
            fewer, more = sorted(sized)
            run_of_fewer = Figures.median(sized[fewer]) * sized[fewer].firings
            run_of_more = Figures.median(sized[more]) * sized[more].firings
            per_firing = (run_of_more - run_of_fewer) / (sized[more].firings - sized[fewer].firings)
            costs.append(SmallNetCost(
                case=case, how=sized[fewer].how, runs=sized[fewer].runs, tokens=(fewer, more),
                per_run=(run_of_fewer - per_firing * sized[fewer].firings) / 1000, per_firing=per_firing / 1000,
            ))
        return costs


class Measure:
    """Functions that time the cases."""

    @staticmethod
    async def time_once(case: str, tokens: int, registry: Registry, runs: int = 1) -> int:
        """One sample of ``case`` from ``tokens`` tokens, checked: how long the drive
        took, in nanoseconds. A sample is one run, or ``runs`` runs of a small-net case."""
        if case in SMALL_CASES:
            return await SmallNets.time_once(case, tokens, runs)
        if case == "plain":
            source = list(range(tokens))
            gc.collect()
            started = time.perf_counter_ns()
            done, calls = Plain.run(source, FACTOR)
            elapsed = time.perf_counter_ns() - started
            Checks.equal(case, "the calls", calls, tokens * FIRINGS_PER_TOKEN)
            Checks.equal(case, "the tokens of Done", done, BenchmarkNet.expected_done(tokens))
            return elapsed
        if case == "runner":
            return await RunnerCase.time_once(registry, tokens)
        net = BenchmarkNet.build(tokens, inline=case != "threads", record_events=case == "recorded")
        if case == "observed":
            NetOperations.observe(net, Measure.nothing)
        quiesced = True
        gc.collect()
        started = time.perf_counter_ns()
        if case == "step":
            await Drives.steps(net)
        elif case == "fire":
            await Drives.fires(net, tokens)
        else:
            quiesced = await Drives.run(net, ExecutionMode.CONCURRENT if case == "concurrent" else ExecutionMode.SEQUENTIAL)
        elapsed = time.perf_counter_ns() - started
        Checks.equal(case, "whether the run quiesced", quiesced, True)
        BenchmarkNet.check(case, net, tokens)
        if case == "recorded":
            events = net.drain_events()
            launched = sum(1 for event in events if isinstance(event, Launched))
            landed = sum(1 for event in events if isinstance(event, Landed))
            firings = tokens * FIRINGS_PER_TOKEN
            Checks.equal(case, "the launches and landings recorded", (launched, landed), (firings, firings))
        return elapsed

    @staticmethod
    def nothing(event: Any, path: Any, net: Any) -> None:
        """The observer of the ``observed`` case, which does nothing."""

    @staticmethod
    async def row(case: str, how: str, tokens: int, repeats: int, registry: Registry, runs: int = 1) -> Row:
        """Warm up, then time ``repeats`` samples of ``case`` from ``tokens`` tokens,
        each one run, or ``runs`` runs of a small-net case."""
        runs = runs if case in SMALL_CASES else 1
        firings = tokens if case in SMALL_CASES else tokens * FIRINGS_PER_TOKEN
        for _ in range(WARM_UP):
            await Measure.time_once(case, tokens, registry, runs)
        samples = [await Measure.time_once(case, tokens, registry, runs) / (firings * runs) for _ in range(repeats)]
        return Row(case=case, how=how, tokens=tokens, firings=firings, runs=runs, samples=samples)


class Setting(BaseModel):
    """Where and with what the figures were made."""

    cpu: str
    os: str
    arch: str
    logical_cpus: int
    toolchain: str
    version: str
    commit: str
    uncommitted_changes: bool
    date: str


class Here:
    """Functions that find the setting."""

    @staticmethod
    def setting() -> Setting:
        try:
            version = importlib.metadata.version("petritype")
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        return Setting(
            cpu=Here.cpu(),
            os=sys.platform,
            arch=platform.machine(),
            logical_cpus=os.cpu_count() or 0,
            toolchain=f"{platform.python_implementation()} {platform.python_version()}",
            version=version,
            commit=Here.output(["git", "rev-parse", "--short", "HEAD"]) or "unknown",
            uncommitted_changes=Here.output(["git", "status", "--porcelain", "--untracked-files=no"]) is not None,
            date=datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    @staticmethod
    def output(command: list[str]) -> Optional[str]:
        """What a program printed, trimmed, if it ran, succeeded and printed anything."""
        try:
            ran = subprocess.run(command, capture_output=True, text=True, check=False)
        except OSError:
            return None
        text = ran.stdout.strip()
        return text if ran.returncode == 0 and text else None

    @staticmethod
    def cpu() -> str:
        """The processor's name, where the system says it."""
        named = Here.output(["sysctl", "-n", "machdep.cpu.brand_string"])
        if named is not None:
            return named
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
        return platform.processor() or "unknown"


class Report:
    """Functions that write the figures."""

    @staticmethod
    def header(setting: Setting, repeats: int, runs: int) -> str:
        changes = " with uncommitted changes" if setting.uncommitted_changes else ""
        return "\n".join([
            f"petritype firing benchmark: nanoseconds per firing (microseconds in brackets), the median of "
            f"{repeats} samples after {WARM_UP} not timed, each one run, or {runs} runs of a small net",
            f"{setting.cpu} ({setting.os} {setting.arch}, {setting.logical_cpus} logical CPUs); {setting.toolchain}; "
            f"petritype {setting.version}; commit {setting.commit}{changes}; {setting.date}",
            "",
            f"{'case':<14} {'how':<58} {'tokens':>7} {'firings':>8} {'runs':>5} {'median':>10} {'(µs)':>8} "
            f"{'min':>10} {'max':>10}",
        ])

    @staticmethod
    def line(row: Row) -> str:
        median = Figures.median(row)
        return (
            f"{row.case:<14} {row.how:<58} {row.tokens:>7} {row.firings:>8} {row.runs:>5} {median:>10.1f} "
            f"{f'({median / 1000:.2f})':>8} {Figures.least(row):>10.1f} {Figures.most(row):>10.1f}"
        )

    @staticmethod
    def small_net_costs(costs: list[SmallNetCost]) -> str:
        """What a run and a firing of each small-net case cost; empty for none."""
        if not costs:
            return ""
        sizes = " and ".join(str(tokens) for tokens in costs[0].tokens)
        return "\n".join([
            "",
            f"small nets: what a run and a firing cost, in microseconds, from the medians at {sizes} firings a run",
            f"{'case':<14} {'how':<58} {'runs':>5} {'per run':>10} {'per firing':>11}",
            *(
                f"{cost.case:<14} {cost.how:<58} {cost.runs:>5} {cost.per_run:>10.1f} {cost.per_firing:>11.1f}"
                for cost in costs
            ),
        ])

    @staticmethod
    def many_nets(rows: list[Row]) -> str:
        """What one call costs among few nets and among many; empty for none."""
        found = [
            (case, how, {row.tokens: Figures.median(row) / 1000 for row in rows if row.case == case})
            for case, how in MANY_CASES
        ]
        if not any(sized for _case, _how, sized in found):
            return ""
        return "\n".join([
            "",
            "many nets: what one call costs among the nets of one place, in microseconds, the median",
            f"{'case':<14} {'how':<58} " + " ".join(f"{f'{nets} nets':>12}" for nets in NETS),
            *(
                f"{case:<14} {how:<58} " + " ".join(f"{sized[nets]:>12.1f}" for nets in NETS)
                for case, how, sized in found if sized
            ),
        ])

    @staticmethod
    def under_way(rows: list[Row]) -> str:
        """What one firing costs beside few firings reserved and beside many; empty for none."""
        found = [
            (case, how, {row.tokens: Figures.median(row) / 1000 for row in rows if row.case == case})
            for case, how in UNDER_WAY_CASES
        ]
        if not any(sized for _case, _how, sized in found):
            return ""
        return "\n".join([
            "",
            "under way: what one firing costs where others are reserved at its place, in microseconds, the median",
            f"{'case':<16} {'how':<56} " + " ".join(f"{f'{reserved} reserved':>14}" for reserved in UNDER_WAY),
            *(
                f"{case:<16} {how:<56} " + " ".join(f"{sized[reserved]:>14.1f}" for reserved in UNDER_WAY)
                for case, how, sized in found if sized
            ),
        ])

    @staticmethod
    def batches(rows: list[Row]) -> str:
        """What one batch firing costs that does its transition few times and many; empty for none."""
        found = [
            (case, how, {row.tokens: Figures.median(row) / 1000 for row in rows if row.case == case})
            for case, how in BATCH_CASES
        ]
        if not any(sized for _case, _how, sized in found):
            return ""
        return "\n".join([
            "",
            "batches: what one firing costs by how many times it does its transition, in microseconds, the median",
            f"{'case':<14} {'how':<58} " + " ".join(f"{f'{times} times':>14}" for times in TIMES),
            *(
                f"{case:<14} {how:<58} " + " ".join(f"{sized[times]:>14.1f}" for times in TIMES)
                for case, how, sized in found if sized
            ),
        ])

    @staticmethod
    def as_json(setting: Setting, repeats: int, rows: list[Row]) -> str:
        many = {case for case, _how in MANY_CASES}
        under_way, batches = {case for case, _how in UNDER_WAY_CASES}, {case for case, _how in BATCH_CASES}
        return json.dumps({
            "benchmark": "firing",
            "library": "petritype",
            "language": "Python",
            "version": setting.version,
            "machine": {"cpu": setting.cpu, "os": setting.os, "arch": setting.arch, "logical_cpus": setting.logical_cpus},
            "toolchain": setting.toolchain,
            "commit": setting.commit,
            "uncommitted_changes": setting.uncommitted_changes,
            "date": setting.date,
            "warm_up": WARM_UP,
            "repeats": repeats,
            "unit": "nanoseconds per firing",
            "results": [
                {
                    "case": row.case, "how": row.how, "tokens": row.tokens, "firings": row.firings, "runs": row.runs,
                    "median": round(Figures.median(row), 1), "min": round(Figures.least(row), 1),
                    "max": round(Figures.most(row), 1), "samples": [round(sample, 1) for sample in row.samples],
                }
                for row in rows if row.case not in many | under_way | batches
            ],
            "many_nets": [
                {
                    "case": row.case, "how": row.how, "nets": row.tokens, "calls": row.firings,
                    "us_per_call": round(Figures.median(row) / 1000, 2),
                }
                for row in rows if row.case in many
            ],
            "under_way": [
                {
                    "case": row.case, "how": row.how, "reserved": row.tokens, "calls": row.firings,
                    "us_per_call": round(Figures.median(row) / 1000, 2),
                }
                for row in rows if row.case in under_way
            ],
            "batches": [
                {
                    "case": row.case, "how": row.how, "times": row.tokens, "calls": row.firings,
                    "us_per_call": round(Figures.median(row) / 1000, 2),
                }
                for row in rows if row.case in batches
            ],
            "small_nets": [
                {
                    "case": cost.case, "how": cost.how, "runs": cost.runs, "tokens": list(cost.tokens),
                    "us_per_run": round(cost.per_run, 2), "us_per_firing": round(cost.per_firing, 2),
                }
                for cost in Figures.small_net_costs(rows)
            ],
        }, indent=2) + "\n"


class Asked(BaseModel):
    """What the command line asked for."""

    cases: tuple[str, ...]
    tokens: tuple[int, ...]
    runs: int
    repeats: int
    json_path: Optional[Path]


class CommandLine:
    """Functions that read the command line."""

    @staticmethod
    def parse(argv: list[str], invocation: Optional[str]) -> Asked:
        """``invocation``, the folder ``just`` was started in, is what a relative
        ``--json`` path is read from; without one, the current folder."""
        names = [name for name, _ in (*CASES, *MANY_CASES, *UNDER_WAY_CASES, *BATCH_CASES)]
        parser = argparse.ArgumentParser(prog="firing_benchmark", description="What one firing of a small net costs.")
        parser.add_argument("--case", choices=names, help="run this case alone")
        parser.add_argument(
            "--tokens", type=CommandLine.tokens,
            help="run the benchmark net with this many tokens alone, even and 2 or more",
        )
        parser.add_argument(
            "--runs", type=CommandLine.repeats, default=RUNS,
            help=f"runs of a small net in each sample (default {RUNS})",
        )
        parser.add_argument("--repeats", type=CommandLine.repeats, default=REPEATS, help=f"samples timed (default {REPEATS})")
        parser.add_argument("--json", metavar="PATH", help="also write the figures as JSON to PATH")
        arguments = parser.parse_args(argv)
        json_path = None
        if arguments.json is not None:
            json_path = Path(arguments.json)
            if not json_path.is_absolute() and invocation:
                json_path = Path(invocation) / json_path
        return Asked(
            cases=(arguments.case,) if arguments.case else tuple(names),
            tokens=(arguments.tokens,) if arguments.tokens else TOKENS,
            runs=arguments.runs,
            repeats=arguments.repeats,
            json_path=json_path,
        )

    @staticmethod
    def tokens(text: str) -> int:
        return CommandLine.whole(text, lambda number: number >= 2 and number % 2 == 0, "an even number, 2 or more")

    @staticmethod
    def repeats(text: str) -> int:
        return CommandLine.whole(text, lambda number: number >= 1, "a whole number, 1 or more")

    @staticmethod
    def whole(text: str, fits: Callable[[int], bool], words: str) -> int:
        try:
            number = int(text)
        except ValueError:
            number = None
        if number is None or not fits(number):
            raise argparse.ArgumentTypeError(f"{text!r} is not {words}")
        return number


class Benchmark:
    """The benchmark as a whole."""

    @staticmethod
    async def run(asked: Asked) -> list[Row]:
        setting = Here.setting()
        print(Report.header(setting, asked.repeats, asked.runs), flush=True)
        registry = RunnerCase.registry()
        hows = dict((*CASES, *MANY_CASES, *UNDER_WAY_CASES, *BATCH_CASES))
        many, under_way, batches = dict(MANY_CASES), dict(UNDER_WAY_CASES), dict(BATCH_CASES)
        rows = []
        for case in asked.cases:
            if case in many:
                rows.extend([await ManyNets.row(case, hows[case], nets, asked.repeats) for nets in NETS])
                continue
            if case in under_way:
                rows.extend([await UnderWay.row(case, hows[case], each, asked.repeats) for each in UNDER_WAY])
                continue
            if case in batches:
                rows.extend([await BatchFiring.row(case, hows[case], times, asked.repeats) for times in TIMES])
                continue
            for tokens in SMALL_TOKENS if case in SMALL_CASES else asked.tokens:
                row = await Measure.row(case, hows[case], tokens, asked.repeats, registry, asked.runs)
                print(Report.line(row), flush=True)
                rows.append(row)
        costs = Report.small_net_costs(Figures.small_net_costs(rows))
        if costs:
            print(costs, flush=True)
        among_many = Report.many_nets(rows)
        if among_many:
            print(among_many, flush=True)
        beside_others = Report.under_way(rows)
        if beside_others:
            print(beside_others, flush=True)
        by_times = Report.batches(rows)
        if by_times:
            print(by_times, flush=True)
        if asked.json_path is not None:
            asked.json_path.write_text(Report.as_json(setting, asked.repeats, rows))
            print(f"\nwritten to {asked.json_path}")
        return rows

    @staticmethod
    def main(argv: Optional[list[str]] = None) -> int:
        asked = CommandLine.parse(sys.argv[1:] if argv is None else argv, os.environ.get("INVOCATION_DIRECTORY"))
        try:
            asyncio.run(Benchmark.run(asked))
        except BenchmarkError as error:
            print(f"the benchmark stops: {error}", file=sys.stderr)
            return 1
        return 0


if __name__ == "__main__":
    sys.exit(Benchmark.main())
