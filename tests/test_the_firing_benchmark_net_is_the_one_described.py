"""The firing benchmark (``scripts/firing_benchmark.py``) runs the net that the Rust
library's ``dev-docs/BENCHMARK.md`` describes for both libraries, so that their
figures can be set side by side. Run from a few tokens, the net has the places,
arcs and guard described, fires 4N times in the order whose cost the figures
measure (the default choice, the first declared), and ends in the marking
described; and every case of the benchmark drives it to that end and checks it.

The small-net cases run the echo net many times: it fires once for each token and
ends with them all in Outputs, in order, whichever way its function runs; each case
times its runs at two sizes, checks every run, and works out what a run and a firing
cost.

The many-nets cases time one call on an outer net that holds few or many nets in one
place; each checks what its call did, and leaves the net as it was.

The under-way cases time one firing at a place where few or many others are reserved, of
tokens and of an amount; each checks that the firings are reserved and what the place holds.

The script is not part of the package; it is loaded from its file.
"""

import functools
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from petritype import Counts, Landed, Launched, NetOperations, Runner, RunContext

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


@pytest.mark.parametrize("how", ["inline", "thread", "async"])
async def test_the_echo_net_fires_once_for_each_token_and_ends_with_them_in_order(how):
    tokens = 3
    net = firing_benchmark.EchoNet.build(tokens, how)

    assert [(place.name, place.type, list(place.tokens)) for place in net.places] == [
        ("Inputs", int, [0, 1, 2]), ("Outputs", int, []),
    ]
    [echo] = net.transitions
    assert (
        echo.name,
        [(arc.name, arc.place, arc.does, arc.list_of) for arc in echo.inputs],
        [(arc.name, arc.place, arc.at_least, arc.at_most) for arc in echo.outputs],
        echo.function,
        echo.inline,
    ) == (
        "Echo", [("value", "Inputs", "take", None)], [("echoed", "Outputs", None, "any")],
        firing_benchmark.echo_async if how == "async" else firing_benchmark.echo, how == "inline",
    )
    unrun = firing_benchmark.EchoNet.build(tokens, how)
    events: list = []
    NetOperations.observe(net, functools.partial(firing_benchmark.SmallNets.keep, events))

    summary = await Runner.run(RunContext(net=net))

    assert summary.quiesced
    assert summary.counts == Counts(reserved=3, launched=3, landed=3, failed=0)
    assert [type(event) for event in events if isinstance(event, (Launched, Landed))] == [Launched, Landed] * 3
    assert {place.name: list(place.tokens) for place in net.places} == {"Inputs": [], "Outputs": [0, 1, 2]}
    firing_benchmark.EchoNet.check("small", net, summary, tokens, events)
    with pytest.raises(firing_benchmark.BenchmarkError, match="the marking are"):
        firing_benchmark.EchoNet.check("small", unrun, summary, tokens, None)
    with pytest.raises(firing_benchmark.BenchmarkError, match="the launches and landings observed are"):
        firing_benchmark.EchoNet.check("small", net, summary, tokens, events[:-1])


async def test_every_small_net_case_times_its_runs_and_works_out_what_a_run_and_a_firing_cost(tmp_path):
    small = tuple(firing_benchmark.SMALL_CASES)
    assert small == ("small-inline", "small-thread", "small-async", "small-observed")
    assert set(small) <= {case for case, _how in firing_benchmark.CASES}
    asked = firing_benchmark.Asked(cases=small, tokens=(2,), runs=2, repeats=1, json_path=tmp_path / "figures.json")

    rows = await firing_benchmark.Benchmark.run(asked)

    assert [(row.case, row.tokens, row.firings, row.runs, len(row.samples)) for row in rows] == [
        (case, tokens, tokens, 2, 1) for case in small for tokens in firing_benchmark.SMALL_TOKENS
    ]
    assert all(sample > 0 for row in rows for sample in row.samples)
    costs = firing_benchmark.Figures.small_net_costs(rows)
    assert [(cost.case, cost.runs, cost.tokens) for cost in costs] == [(case, 2, (1, 5)) for case in small]
    for cost in costs:
        fewer, more = (row for row in rows if row.case == cost.case)
        assert cost.per_run + cost.per_firing == pytest.approx(fewer.samples[0] / 1000), "a run of one firing"
        assert cost.per_run + 5 * cost.per_firing == pytest.approx(more.samples[0] * 5 / 1000), "a run of five"
    written = json.loads(asked.json_path.read_text())
    assert [(result["case"], result["tokens"], result["runs"]) for result in written["results"]] == [
        (row.case, row.tokens, row.runs) for row in rows
    ]
    assert [(each["case"], each["runs"], each["tokens"]) for each in written["small_nets"]] == [
        (case, 2, [1, 5]) for case in small
    ]


async def test_every_many_nets_case_times_its_call_and_leaves_the_net_as_it_was(tmp_path, monkeypatch):
    monkeypatch.setattr(firing_benchmark, "NETS", (2, 4))
    many = tuple(case for case, _how in firing_benchmark.MANY_CASES)
    owner, net, _elapsed = await firing_benchmark.ManyNets.loaded(4)
    for case in many:
        if case == "many-load":
            continue
        assert await firing_benchmark.ManyNets.call(case, net, owner, 3) > 0, case
        assert sorted(vehicle.name for vehicle in net.place("Depot").tokens) == [0, 1, 2, 3], case
        assert not net.place("Yard").tokens, case
        assert not any(place.tokens for vehicle in net.place("Depot").tokens for place in vehicle.cabin.places), case
    asked = firing_benchmark.Asked(cases=many, tokens=(2,), runs=1, repeats=1, json_path=tmp_path / "figures.json")

    rows = await firing_benchmark.Benchmark.run(asked)

    assert [(row.case, row.tokens) for row in rows] == [(case, nets) for case in many for nets in (2, 4)]
    assert all(sample > 0 for row in rows for sample in row.samples)
    written = json.loads(asked.json_path.read_text())
    assert [(each["case"], each["nets"]) for each in written["many_nets"]] == [(row.case, row.tokens) for row in rows]
    assert written["results"] == written["small_nets"] == []


async def test_every_under_way_case_times_a_firing_beside_the_firings_reserved(tmp_path, monkeypatch):
    monkeypatch.setattr(firing_benchmark, "UNDER_WAY", (2, 4))
    cases = tuple(case for case, _how in firing_benchmark.UNDER_WAY_CASES)
    assert cases == ("under-way-tokens", "under-way-amount", "under-way-no-function", "under-way-reads", "under-way-named")
    asked = firing_benchmark.Asked(cases=cases, tokens=(2,), runs=1, repeats=1, json_path=tmp_path / "figures.json")

    rows = await firing_benchmark.Benchmark.run(asked)

    assert [(row.case, row.tokens) for row in rows] == [(case, reserved) for case in cases for reserved in (2, 4)]
    assert all(sample > 0 for row in rows for sample in row.samples)
    written = json.loads(asked.json_path.read_text())
    assert [(each["case"], each["reserved"]) for each in written["under_way"]] == [(row.case, row.tokens) for row in rows]
    assert written["results"] == written["small_nets"] == written["many_nets"] == []


async def test_the_batch_case_times_a_firing_of_an_amount_alone_few_times_and_many(tmp_path, monkeypatch):
    monkeypatch.setattr(firing_benchmark, "TIMES", (2, 5_000))
    cases = tuple(case for case, _how in firing_benchmark.BATCH_CASES)
    assert cases == ("batch-amount",)
    asked = firing_benchmark.Asked(cases=cases, tokens=(2,), runs=1, repeats=1, json_path=tmp_path / "figures.json")

    rows = await firing_benchmark.Benchmark.run(asked)

    assert [(row.case, row.tokens) for row in rows] == [("batch-amount", 2), ("batch-amount", 5_000)]
    assert all(sample > 0 for row in rows for sample in row.samples)
    written = json.loads(asked.json_path.read_text())
    assert [(each["case"], each["times"]) for each in written["batches"]] == [("batch-amount", 2), ("batch-amount", 5_000)]
    assert written["results"] == written["small_nets"] == written["many_nets"] == written["under_way"] == []
