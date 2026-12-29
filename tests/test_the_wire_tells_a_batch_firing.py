"""The wire tells a batch firing (PROTOCOL.md §5.1, §5.2, §7.1, §8).

A batch transition, one whose firing does it several times, carries its bounds in
the topology, ``batch_at_least`` and ``batch_at_most``, a number or ``"any"``; any
other transition carries neither. A batch firing carries ``times``, how many times it
does its transition, fixed at its first piece: in its ``reserved`` or ``launched``,
in its entry under ``reserved``, ``in_flight`` or ``between_tries`` and in its log
entry; the ``launched`` of a firing that was reserved carries none, its ``reserved``
told it, and no other firing carries it. A reader reads the bounds and ``times``,
and refuses one bound without the other.

The net ``studio``: ``Throw`` throws one pot for each lump of ``Clay`` it takes
into ``Pots``, which holds ten at most, reading the ``Wheel``, 2 times at least and
4 at most, its transition function on a thread so that a firing of it can be kept in
flight; ``Glaze`` glazes pots in batches of any number and waits for its launch;
``Sweep`` takes one dust from ``Dust`` and fires once. The net ``retry-kiln``:
``Bake``, a batch transition of 2 tries whose first fails, on a clock that stands
still so that its firing waits between tries.
"""

import pytest
from pydantic import ValidationError

from petritype import Arcs, Net, NetOperations, PassOn, Place, Transition, petri_net
from petritype.runner import protocol as wire
from tests.test_runner_owner import Harness, methods, result
from tests.firing_helpers import HeldStarts

pytestmark = pytest.mark.asyncio

NINE = "2026-12-14T09:00:00.000Z"


def throw(lumps: list[str], wheel: str) -> list[str]:
    """One pot for each lump: one lump is taken each time."""
    return [f"pot-{lump}" for lump in lumps]


def glaze(pots: list[str]) -> list[PassOn[str]]:
    return [PassOn(pot) for pot in pots]


def sweep(dust: str) -> PassOn[str]:
    return PassOn(dust)


@petri_net(name="studio")
def studio() -> Net:
    return NetOperations.build([
        Place("Clay", str, ["c1", "c2", "c3"]),
        Place("Wheel", str, ["wheel"]),
        Place("Pots", str, ["p1", "p2"], capacity=10),
        Place("Glazed", str),
        Place("Dust", str, ["d1"]),
        Place("Bin", str),
        Transition(
            "Throw", throw, inputs=[Arcs.take("lumps", "Clay", list_of=1), Arcs.read("wheel", "Wheel")],
            outputs=[Arcs.output("pots", "Pots")], batch_at_least=2, batch_at_most=4,
        ),
        Transition(
            "Glaze", glaze, inputs=[Arcs.take("pots", "Pots", list_of=1)],
            outputs=[Arcs.output("glazed", "Glazed", passes_on="pots")], batch=True, waits_for_launch=True,
            inline=True,
        ),
        Transition("Sweep", sweep, inputs=[Arcs.take("dust", "Dust")], outputs=[Arcs.output("bin", "Bin", passes_on="dust")]),
    ], exposed=True)


def cracks_once():
    """A transition function that fails its first try and passes its pots on at its second."""
    tried: list[bool] = []

    def bake(pots: list[str]) -> list[PassOn[str]]:
        if not tried:
            tried.append(True)
            raise ValueError("cracked")
        return [PassOn(pot) for pot in pots]

    return bake


@petri_net(name="retry-kiln")
def retry_kiln() -> Net:
    return NetOperations.build([
        Place("Raw", str, ["r1", "r2"]),
        Place("Fired", str),
        Transition(
            "Bake", cracks_once(), inputs=[Arcs.take("pots", "Raw", list_of=1)],
            outputs=[Arcs.output("fired", "Fired", passes_on="pots")], batch=True, tries=2, inline=True,
        ),
    ])


async def loaded(net: str = "studio", **settings) -> Harness:
    h = Harness(studio, retry_kiln)
    await h.send("load", {"net": net, "threads": 4, **settings})
    return h


def told(lines, method):
    return [line["params"] for line in lines if line.get("method") == method]


def entries(state: dict, transition: str, kind: str) -> list[dict]:
    return state["transitions"][transition][kind]


# --- the topology --------------------------------------------------------------------------------


async def test_a_batch_transition_carries_its_bounds_and_another_carries_neither():
    h = await loaded()
    transitions = {each["name"]: each for each in result(await h.send("get_state"))["topology"]["transitions"]}
    throw_entry, glaze_entry, sweep_entry = transitions["Throw"], transitions["Glaze"], transitions["Sweep"]
    assert (throw_entry["batch_at_least"], throw_entry["batch_at_most"]) == (2, 4)
    assert (glaze_entry["batch_at_least"], glaze_entry["batch_at_most"]) == (1, "any"), (
        "batch=True alone: a least of 1 and any number at most"
    )
    assert "batch_at_least" not in sweep_entry and "batch_at_most" not in sweep_entry
    assert list(throw_entry)[-2:] == ["batch_at_least", "batch_at_most"]


# --- times, where a firing is told ---------------------------------------------------------------


async def test_a_batch_firing_tells_its_times_at_its_launch_and_in_its_in_flight_entry(monkeypatch):
    h = await loaded()
    starts = HeldStarts(monkeypatch)
    lines = await h.send("fire", {"transition": "Throw"}, land=False)
    [launched] = told(lines, "launched")
    assert launched["times"] == 3, "three lumps, between its least of 2 and its most of 4"
    assert list(launched)[3:6] == ["tokens", "room_reserved", "times"], "after what its limits hold"
    [flying] = entries(result(await h.send("get_state")), "Throw", "in_flight")
    assert flying["times"] == 3
    assert list(flying) == ["firing", "launched_at", "tokens", "room_reserved", "times"]
    starts.open.set()
    landed = await h.land()
    assert "times" not in told(landed, "landed")[0], "told at its first piece alone"


async def test_a_reserved_batch_firing_tells_its_times_in_its_reserved_and_its_entry_and_not_at_its_launch():
    h = await loaded()
    [reserved] = told(await h.send("fire", {"transition": "Glaze"}), "reserved")
    assert reserved["times"] == 2
    assert list(reserved)[:5] == ["firing", "transition", "reserved_at", "tokens", "times"]
    [entry] = entries(result(await h.send("get_state")), "Glaze", "reserved")
    assert entry["times"] == 2 and list(entry) == ["firing", "reserved_at", "tokens", "times"]
    lines = await h.send("launch", {"transition": "Glaze", "wait": True})
    [launched] = told(lines, "launched")
    assert "times" not in launched and "tokens" not in launched, "its reserved told them"
    [log] = result(await h.send("get_log"))["entries"]
    assert (log["transition"], log["times"]) == ("Glaze", 2), "the log keeps what its reserved told"


async def test_a_batch_firing_between_tries_keeps_its_times_in_its_entry():
    h = await loaded("retry-kiln", clock={"kind": "simulated", "start": NINE})
    lines = await h.send("fire", {"transition": "Bake", "wait": True})
    assert methods(lines)[:2] == ["launched", "try_failed"]
    assert told(lines, "launched")[0]["times"] == 2
    [between] = entries(result(await h.send("get_state")), "Bake", "between_tries")
    assert (between["times"], between["try_number"]) == (2, 1)
    assert list(between) == ["firing", "launched_at", "tokens", "times", "try_number", "next_try_at"]


async def test_the_log_entry_of_a_batch_firing_carries_its_times_beside_its_start():
    h = await loaded()
    await h.send("fire", {"transition": "Throw", "wait": True})
    [log] = result(await h.send("get_log"))["entries"]
    assert (log["transition"], log["times"]) == ("Throw", 3)
    assert list(log)[:6] == ["seq", "firing", "transition", "started_at", "times", "duration_ms"]


async def test_times_is_on_a_batch_firing_alone_and_not_on_another_in_flight_beside_it(monkeypatch):
    h = await loaded()
    starts = HeldStarts(monkeypatch)
    lines = await h.send("fire", {"transition": "Sweep"}, land=False)
    lines += await h.send("fire", {"transition": "Throw"}, land=False)
    assert [(each["transition"], each.get("times")) for each in told(lines, "launched")] == [
        ("Sweep", None), ("Throw", 3),
    ]
    state = result(await h.send("get_state"))
    assert [each.get("times") for each in entries(state, "Sweep", "in_flight")] == [None]
    assert [each.get("times") for each in entries(state, "Throw", "in_flight")] == [3]
    starts.open.set()
    await h.land()
    # Both functions were let go at once, on two threads: either may return, and be logged, first.
    log = result(await h.send("get_log"))["entries"]
    assert sorted((each["transition"], each.get("times")) for each in log) == [("Sweep", None), ("Throw", 3)]


# --- the reader ----------------------------------------------------------------------------------


def a_transition(**fields) -> dict:
    return {
        "name": "Throw", "runs": "thread", "waits_for_launch": False, "real_time_limit": 300.0,
        "auto_concurrency": 1, "per_thread": 1, "priority": 0.0, "tries": 1, "switched_off_when_failed": False,
        **fields,
    }


async def test_a_reader_knows_a_batch_transition_s_bounds_and_writes_them_back():
    for most in (3, "any"):
        read = wire.TopologyTransition.model_validate(a_transition(batch_at_least=2, batch_at_most=most))
        assert (read.batch_at_least, read.batch_at_most) == (2, most)
        assert read.model_extra == {}, "fields it knows, not kept as fields it does not know"
        assert read.wire() == a_transition(batch_at_least=2, batch_at_most=most)


@pytest.mark.parametrize("bounds", [
    {"batch_at_least": 2},
    {"batch_at_most": 3},
    {"batch_at_least": 4, "batch_at_most": 3},
    {"batch_at_least": 0, "batch_at_most": 3},
    {"batch_at_least": 2, "batch_at_most": 0},
    {"batch_at_least": 2, "batch_at_most": "all"},
    {"batch_at_least": "2", "batch_at_most": 3},
    {"batch_at_least": 2.0, "batch_at_most": 3},
])
async def test_a_reader_refuses_one_bound_without_the_other_a_least_above_the_most_and_no_whole_number(bounds):
    with pytest.raises(ValidationError):
        wire.TopologyTransition.model_validate(a_transition(**bounds))


@pytest.mark.parametrize("bounds, said", [
    ({"batch_at_least": 2, "batch_at_most": 2**63}, "batch_at_most 9223372036854775808"),
    ({"batch_at_least": 2**63, "batch_at_most": "any"}, "batch_at_least 9223372036854775808"),
])
async def test_a_reader_refuses_a_bound_past_the_most_times_a_firing_may_be(bounds, said):
    with pytest.raises(ValidationError) as refused:
        wire.TopologyTransition.model_validate(a_transition(**bounds))
    [told] = refused.value.errors()
    assert told["msg"] == (
        f"Value error, transition 'Throw' has {said}; it is a whole number, 9223372036854775807 or less"
    )


async def test_a_reader_tells_both_bounds_past_it():
    with pytest.raises(ValidationError) as refused:
        wire.TopologyTransition.model_validate(a_transition(batch_at_least=2**63, batch_at_most=2**63 + 1))
    [told] = refused.value.errors()
    assert told["msg"] == "Value error, " + "; also, ".join(
        f"transition 'Throw' has {said}; it is a whole number, 9223372036854775807 or less"
        for said in ("batch_at_least 9223372036854775808", "batch_at_most 9223372036854775809")
    )


async def test_a_reader_takes_the_most_times_a_firing_may_be_as_either_bound():
    most = 2**63 - 1
    read = wire.TopologyTransition.model_validate(a_transition(batch_at_least=most, batch_at_most=most))
    assert (read.batch_at_least, read.batch_at_most) == (most, most)


async def test_a_reader_reads_times_in_a_first_piece_a_state_entry_and_a_log_entry():
    stamp = {"marking_stamp": 3, "running": False, "running_stamp": 0}
    reserved = {"firing": 1, "transition": "Glaze", "reserved_at": NINE, "times": 2, "tokens": [], **stamp}
    launched = {"firing": 1, "transition": "Throw", "launched_at": NINE, "times": 3, "tokens": [], **stamp}
    entry = {"firing": 1, "launched_at": NINE, "times": 3, "tokens": []}
    log = {"seq": 1, "firing": 1, "transition": "Throw", "started_at": NINE, "times": 3, "duration_ms": 1.0,
           "outcome": "landed", "consumed": [], "produced": []}
    assert wire.Reserved.model_validate(reserved).times == 2
    assert wire.Launched.model_validate(launched).times == 3
    assert wire.FiringReserved.model_validate({"firing": 1, "reserved_at": NINE, "times": 2, "tokens": []}).times == 2
    assert wire.FiringInFlight.model_validate(entry).times == 3
    assert wire.FiringBetweenTries.model_validate({**entry, "try_number": 1, "next_try_at": NINE}).times == 3
    assert wire.LogEntry.model_validate(log).wire() == log
