#!/usr/bin/env python3
"""The holds benchmark: what one step costs, and how much of it goes on finding which nets
a net holds still (``rules/nets-inside-nets.md`` 21).

A net with no place that holds nets should pay nothing for holds, and one with such a
place little until a transition waits for a busy net. Five nets, each stepped by the
program, one inline firing a step, which puts back what it took:

- ``small``: three transitions, no place of nets;
- ``large``: 3 000 transitions, one enabled, no place of nets;
- ``at-rest``: 100 carried nets, nothing in flight in them, no hold;
- ``held``: the same, a function running in one of them, which a transition waits for;
- ``deep``: as ``held``, with one carried net, which carries another, four deep, the
  function running in the innermost.

    just bench-holds [--case NAME] [--steps N] [--repeats R]

prints, for each net, microseconds a step, the best and the median of R samples of N steps
(9 of 300 unless given), and then, timed apart so that it does not weigh on the first
figure, the best of R samples of what the functions that find the holds take a step, and
how often they are called. Every sample checks that each step fired once and that what
should be held still is. No gate runs it: its figures depend on the machine and its load."""

from __future__ import annotations

import argparse
import asyncio
import gc
import statistics
import sys
import time
from typing import Any, Callable, Optional

from petritype import Arcs, Firable, Net, NetOperations, Place, Transition

CARS = 100
TRANSITIONS = 3_000
DEPTH = 4
STEPS = 300
REPEATS = 9
WARM_UP = 2
CASES = ("small", "large", "at-rest", "held", "deep")
# The functions that find the holds, as this library and an earlier one name them.
FINDERS = ("_hold", "_hold_after")


class BenchmarkError(Exception):
    """A net did something other than what is timed."""


def same(x: int) -> int:
    return x


class Nets:
    """Functions that build the nets, each with ``Turn``, which takes a token and puts it back."""

    @staticmethod
    def turning(number: int, tokens: list[int]) -> list[Any]:
        place, name = f"Wheel {number}", f"Turn {number}"
        return [Place(place, int, tokens), Transition(
            name, same, inline=True, inputs=[Arcs.take("x", place)], outputs=[Arcs.output("y", place)],
        )]

    @staticmethod
    def ordinary(transitions: int) -> Net:
        """``transitions`` of them, the first enabled."""
        return NetOperations.build([
            node for number in range(transitions) for node in Nets.turning(number, [1] if number == 0 else [])
        ])

    @staticmethod
    def car(gate: Optional[asyncio.Event] = None) -> Net:
        async def works(job: int) -> int:
            if gate is not None:
                await gate.wait()
            return job

        return NetOperations.build([
            Place("Jobs", int, [1, 2]), Place("Done", int),
            Transition("Work", works, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")]),
        ], exposed=True)

    @staticmethod
    def yard(bay: Net, lot: int, operators: list[int]) -> Net:
        """``Crush`` takes the net at ``Bay`` and an operator; ``lot`` more nets stand by."""
        return NetOperations.build([
            Place("Lot", Net, [Nets.car() for _ in range(lot)], nested=True, stepping="passive"),
            Place("Bay", Net, [bay], nested=True, stepping="passive"),
            Place("Operators", int, operators), Place("Scrap", int),
            Transition("Crush", lambda car, operator: 1, inline=True,
                       inputs=[Arcs.take("car", "Bay"), Arcs.take("operator", "Operators")],
                       outputs=[Arcs.output("scrap", "Scrap")]),
            *Nets.turning(0, [1]),
        ], exposed=True)

    @staticmethod
    async def ready(case: str) -> tuple[Net, Optional[Net], Callable[[], Any]]:
        """The net of ``case``, the net it is to hold still, and how to end what runs in it."""
        def nothing() -> None:
            return None

        if case in ("small", "large"):
            return Nets.ordinary(3 if case == "small" else TRANSITIONS), None, nothing
        if case == "at-rest":
            return Nets.yard(Nets.car(), CARS - 1, []), None, nothing
        gate = asyncio.Event()
        worker = carried = Nets.car(gate)
        for _ in range(DEPTH - 1 if case == "deep" else 0):
            carried = NetOperations.build([Place("Hold", Net, [carried], nested=True, stepping="passive")], exposed=True)
        net = Nets.yard(carried, 0 if case == "deep" else CARS - 1, [1])
        await NetOperations.fire(worker, "Work")
        return net, worker, gate.set


class Measure:
    """Functions that time the steps."""

    @staticmethod
    async def sample(case: str, steps: int, apart: bool) -> tuple[float, float]:
        """Microseconds a step over ``steps`` steps of a fresh net and calls a step of the
        functions that find the holds; with ``apart``, the microseconds are theirs alone."""
        net, held, end = await Nets.ready(case)
        await NetOperations.step(net)  # what is worked out once is worked out here
        spent = calls = inside = 0
        kept = {name: Firable.__dict__[name] for name in FINDERS if name in Firable.__dict__}

        def timed(function: Callable[..., Any]) -> Callable[..., Any]:
            def call(*args: Any, **options: Any) -> Any:
                nonlocal spent, calls, inside
                if inside:  # one of them called by another, whose time counts it
                    return function(*args, **options)
                inside += 1
                began = time.perf_counter_ns()
                try:
                    return function(*args, **options)
                finally:
                    spent += time.perf_counter_ns() - began
                    calls += 1
                    inside -= 1
            return call

        if apart:
            for name, finder in kept.items():
                setattr(Firable, name, staticmethod(timed(finder.__func__)))
        gc.collect()
        gc.disable()
        fired = 0
        try:
            began = time.perf_counter_ns()
            for _ in range(steps):
                fired += len(await NetOperations.step(net))
            elapsed = time.perf_counter_ns() - began
        finally:
            gc.enable()
            for name, finder in kept.items():
                setattr(Firable, name, finder)
        if fired != steps:
            raise BenchmarkError(f"{case}: {steps} steps fired {fired} times")
        if held is not None and Firable.holder(held) is None:
            raise BenchmarkError(f"{case}: the net in which a function runs is not held still")
        end()
        while held is not None and NetOperations.firings_in_flight(held):
            await NetOperations.catch_up(held)
            await asyncio.sleep(0)
        return (spent if apart else elapsed) / steps / 1000, calls / steps

    @staticmethod
    async def row(case: str, steps: int, repeats: int) -> str:
        for _ in range(WARM_UP):
            await Measure.sample(case, steps, False)
        whole = [(await Measure.sample(case, steps, False))[0] for _ in range(repeats)]
        holds = [await Measure.sample(case, steps, True) for _ in range(repeats)]
        return (
            f"{case:<10}{min(whole):>12.1f}{statistics.median(whole):>12.1f}"
            f"{min(each for each, _calls in holds):>14.2f}{holds[0][1]:>10.1f}"
        )


class Benchmark:
    """The benchmark as a whole."""

    @staticmethod
    async def run(cases: tuple[str, ...], steps: int, repeats: int) -> None:
        print(f"{'net':<10}{'step, best':>12}{'median':>12}{'holds, best':>14}{'calls':>10}   (microseconds a step)")
        for case in cases:
            print(await Measure.row(case, steps, repeats), flush=True)

    @staticmethod
    def main(argv: Optional[list[str]] = None) -> int:
        parser = argparse.ArgumentParser(prog="holds_benchmark", description="What holding nets still costs a step.")
        parser.add_argument("--case", choices=CASES, help="run this net alone")
        parser.add_argument("--steps", type=int, default=STEPS, help=f"steps in a sample (default {STEPS})")
        parser.add_argument("--repeats", type=int, default=REPEATS, help=f"samples (default {REPEATS})")
        asked = parser.parse_args(sys.argv[1:] if argv is None else argv)
        if asked.steps < 1 or asked.repeats < 1:
            parser.error("--steps and --repeats are whole numbers, 1 or more")
        try:
            asyncio.run(Benchmark.run((asked.case,) if asked.case else CASES, asked.steps, asked.repeats))
        except BenchmarkError as error:
            print(f"the benchmark stops: {error}", file=sys.stderr)
            return 1
        return 0


if __name__ == "__main__":
    sys.exit(Benchmark.main())
