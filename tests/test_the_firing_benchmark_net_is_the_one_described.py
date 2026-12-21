"""The firing benchmark (``scripts/firing_benchmark.py``) runs the net that the Rust
library's ``dev-docs/BENCHMARK.md`` describes for both libraries, so that their
figures can be set side by side. Run from a few tokens, the net has the places,
arcs and guard described, fires 4N times in the order whose cost the figures
measure (the default choice, the first declared), and ends in the marking
described; and every case of the benchmark drives it to that end and checks it.

The script is not part of the package; it is loaded from its file.
"""

import importlib.util
import sys
from pathlib import Path

import pytest

from petritype import Counts, Launched, Runner, RunContext

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "firing_benchmark.py"
_spec = importlib.util.spec_from_file_location("firing_benchmark", SCRIPT)
firing_benchmark = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = firing_benchmark
_spec.loader.exec_module(firing_benchmark)

pytestmark = pytest.mark.asyncio


async def test_the_benchmark_net_fires_and_ends_as_described_whichever_case_drives_it():
    tokens = 6
    net = firing_benchmark.BenchmarkNet.build(tokens, record_events=True)

    assert [(place.name, place.type, list(place.tokens)) for place in net.places] == [
        ("Source", int, [0, 1, 2, 3, 4, 5]), ("Settings", int, [3]), ("Shifted", int, []), ("Scaled", int, []),
        ("Even", int, []), ("Odd", int, []), ("Pairs", int, []), ("Done", int, []),
    ]
    assert [
        (
            transition.name,
            [(arc.name, arc.place, arc.does, arc.list_of, arc.filter) for arc in transition.inputs],
            [(arc.name, arc.place, arc.count, arc.at_least, arc.at_most, arc.passes_on) for arc in transition.outputs],
            transition.guard.function if transition.guard is not None else None,
            (transition.inline, transition.auto_concurrency, transition.priority, transition.timing),
        )
        for transition in net.transitions
    ] == [
        ("Shift", [("number", "Source", "take", None, None)], [("shifted", "Shifted", None, None, None, None)],
         None, (True, 1, 0, None)),
        ("Scale", [("number", "Shifted", "take", None, None), ("factor", "Settings", "read", None, None)],
         [("scaled", "Scaled", None, None, None, None)], None, (True, 1, 0, None)),
        ("Sort", [("number", "Scaled", "take", None, None)],
         [("even", "Even", None, 0, 1, None), ("odd", "Odd", None, 0, 1, None)], None, (True, 1, 0, None)),
        ("Pair", [("even", "Even", "take", None, None), ("odd", "Odd", "take", None, None)],
         [("total", "Pairs", None, None, None, None)], None, (True, 1, 0, None)),
        ("Halve", [("total", "Pairs", "take", None, None)], [("half", "Done", None, None, None, None)],
         "odd_total", (True, 1, 0, None)),
    ]

    summary = await Runner.run(RunContext(net=net))

    assert summary.quiesced
    assert summary.counts == Counts(reserved=24, launched=24, landed=24, failed=0), "4N firings"
    assert [event.transition for event in net.drain_events() if isinstance(event, Launched)] == [
        *["Shift"] * 6, *["Scale"] * 6, *["Sort"] * 6, *["Pair"] * 3, *["Halve"] * 3,
    ], "each transition until it can fire no more, in the order declared"
    assert {place.name: list(place.tokens) for place in net.places} == {
        "Source": [], "Settings": [3], "Shifted": [], "Scaled": [], "Even": [], "Odd": [], "Pairs": [],
        "Done": [4, 10, 16],
    }, "Done holds 6i - 2 for i from 1 to N / 2, which sum to N(3N + 2) / 4"
    firing_benchmark.BenchmarkNet.check("run", net, tokens)

    registry = firing_benchmark.RunnerCase.registry()
    for case, _how in firing_benchmark.CASES:
        elapsed = await firing_benchmark.Measure.time_once(case, tokens, registry)
        assert elapsed > 0, case
