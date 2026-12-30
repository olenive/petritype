"""The wire tells what the engine knows of timed transitions and a firing's deadline
(PROTOCOL.md §5.1, §5.2, §6.3, §7, §8): each timing and net-time deadline as declared, a
parameter that holds a length in seconds, since when a transition has been enabled and when
it is due, the next instant anything is due, a firing's due instant and deadline, a firing
past its deadline as ``deadline_passed``, a firing refused ``not_due``, and runs that go
``until`` an instant, stop or idle to wait for the clock, or wake at the next due instant.
No test here sleeps or reads the machine's time: a clock that stands still, or a source moved
by hand (``ManualTime``), stands for it, and a gate holds a transition function open."""

import asyncio
import threading
from datetime import datetime, timedelta
from typing import Optional

import pytest

from petritype import (
    Arcs, Clock, ControlSpec, ExternalState, Guards, LaunchWaiting, ManualTime, Net, NetOperations, Parameter, Place,
    RunContext, Runner, SubnetPlace, Timings, Transition, petri_net,
)
from petritype.runner.protocol import Topology, TopologyTransition
from tests.test_runner_owner import AT_REST, Harness, methods, result
from tests.test_the_wire_tells_the_clock import AT_NINE, NINE, STILL, at, code, error, loaded

pytestmark = pytest.mark.asyncio

MOVING = {"kind": "simulated", "start": AT_NINE, "rate": 1}
MINUTE = timedelta(minutes=1)


def same(x: int) -> int:
    return x


def ten_past(start: datetime) -> datetime:
    """A designer's timing: ten minutes after the start."""
    return start + 10 * MINUTE


def fails(start: datetime) -> datetime:
    raise RuntimeError("no oven")


def timed(timing=None, *, name="timed", tokens=(1,), mode=None, deadline=None, function=same, **transition):
    """``In -(Tick)-> Out``, ``Tick`` timed by ``timing`` (after 10 seconds unless given),
    and an untimed ``Plain`` of its own place, ``Idle -(Plain)-> Done``, empty."""

    @petri_net(name=name, **({"mode": mode} if mode else {}))
    def factory(delay: timedelta = timedelta(seconds=10)) -> Net:
        return NetOperations.build([
            Place("In", int, list(tokens)), Place("Out", int), Place("Idle", int), Place("Done", int),
            Transition("Tick", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=True,
                       timing=timing if timing is not None else Timings.after(Parameter("delay")),
                       net_time_deadline=deadline, **transition),
            Transition("Plain", same, inputs=[Arcs.take("x", "Idle")], outputs=[Arcs.output("y", "Done")],
                       inline=True),
        ], params={"delay": delay}, exposed=True)

    return factory


def cadence(mode=None):
    """``Tick``, every 10 seconds, takes ``In``'s token and gives it back."""

    @petri_net(name="cadence", **({"mode": mode} if mode else {}))
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, [1]),
            Transition("Tick", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "In")], inline=True,
                       timing=Timings.every(timedelta(seconds=10))),
        ])

    return factory


async def turns(h: Harness) -> list[dict]:
    """Follow a run's turns handed out (``_turn``), leaving its timer held."""
    lines: list[dict] = []
    while True:
        turn = next((launch for launch in h.pending if launch.coroutine.cr_code.co_name == "_turn"), None)
        if turn is None:
            return lines
        h.pending.remove(turn)
        h.pending.insert(0, turn)
        lines += await h.land(again=False)


FIVE_MINUTES = Timings.after(5 * MINUTE)


def held(gate: threading.Event, *, deadline=FIVE_MINUTES, name="held", begun: Optional[threading.Event] = None):
    """``Work`` takes ``In``'s token, its transition function on a thread held open
    by ``gate``, and must land within five minutes of its launch on the net's clock.
    ``begun``, if given, is set as the transition function begins."""

    def work(x: int) -> int:
        if begun is not None:
            begun.set()
        assert gate.wait(5), "the test never opened the gate"
        return x

    @petri_net(name=name)
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Work", work, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       net_time_deadline=deadline, real_time_limit=600),
        ])

    return factory


def state_of(lines) -> dict:
    return result(lines)


def notes(lines, method: str) -> list[dict]:
    return [line["params"] for line in lines if line.get("method") == method]


# --- A: the topology tells what is declared --------------------------------------------------


@pytest.mark.parametrize("timing, told", [
    (Timings.after(timedelta(minutes=5)), {"function": "after", "length": 300.0}),
    (Timings.every(timedelta(minutes=5)), {"function": "every", "length": 300.0}),
    (Timings.every(timedelta(seconds=1.5), anchor=NINE + timedelta(seconds=7)),
     {"function": "every", "length": 1.5, "anchor": at(7)}),
    (Timings.daily_at("08:00", "+01:00"), {"function": "daily_at", "time": "08:00", "utc_offset": "+01:00"}),
    (Timings.function(ten_past), {"function": "ten_past"}),
    (Timings.after(Parameter("delay")), {"function": "after", "length": {"parameter": "delay"}}),
    (Timings.every(Parameter("delay"), anchor=Parameter("since")),
     {"function": "every", "length": {"parameter": "delay"}, "anchor": {"parameter": "since"}}),
    (Timings.daily_at(Parameter("time"), Parameter("offset")),
     {"function": "daily_at", "time": {"parameter": "time"}, "utc_offset": {"parameter": "offset"}}),
], ids=["after", "every", "every from an anchor", "daily_at", "a designer's", "after a parameter",
        "every by parameters", "daily_at by parameters"])
async def test_a_timed_transition_carries_its_timing_in_a_filters_shape_and_an_untimed_one_none(timing, told):
    @petri_net(name="shapes")
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int), Place("Out", int),
            Transition("Tick", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], timing=timing),
            Transition("Tock", same, inputs=[Arcs.take("x", "Out")], outputs=[Arcs.output("y", "In")]),
        ], params={"delay": timedelta(seconds=1), "since": NINE, "time": "08:00", "offset": "+00:00"})

    h = await loaded(factory, clock=STILL, net="shapes")
    tick, tock = state_of(await h.send("get_state"))["topology"]["transitions"]
    assert tick["timing"] == told and list(tick["timing"]) == list(told), "the function first, then its arguments"
    assert "timing" not in tock and "net_time_deadline" not in tock and "net_time_deadline" not in tick


async def test_a_net_time_deadline_is_carried_in_the_same_shape_present_only_where_declared():
    h = await loaded(held(threading.Event(), deadline=Timings.daily_at("17:00", "+00:00")), clock=STILL, net="held")
    [work] = state_of(await h.send("get_state"))["topology"]["transitions"]
    assert work["net_time_deadline"] == {"function": "daily_at", "time": "17:00", "utc_offset": "+00:00"}
    assert "timing" not in work


@pytest.mark.parametrize("timing", [
    {"length": 1}, {"function": 3}, {"function": "after"}, {"function": "after", "length": -1},
    {"function": "after", "length": True}, {"function": "after", "length": "1"},
    {"function": "every", "length": 1, "anchor": 7}, {"function": "every", "length": 1, "time": "08:00"},
    {"function": "daily_at", "time": "08:00"}, {"function": "after", "length": {"parameter": 1}},
], ids=str)
async def test_a_reader_refuses_a_timing_that_does_not_fit_its_function(timing):
    for key in ("timing", "net_time_deadline"):
        with pytest.raises(ValueError):
            TopologyTransition.model_validate(_transition(**{key: timing}))


async def test_a_reader_keeps_a_designers_timing_by_its_name_and_a_standard_one_as_it_came():
    for timing in ({"function": "opening_hours", "zone": "Europe/London"},
                   {"function": "every", "length": {"parameter": "delay"}, "anchor": AT_NINE}):
        read = TopologyTransition.model_validate(_transition(timing=timing, net_time_deadline=timing))
        assert read.timing == timing and read.net_time_deadline == timing
    assert Topology.model_validate({"places": [], "transitions": [_transition()], "arcs": [], "tie_break": "first_declared"})


def _transition(**more) -> dict:
    return {"name": "Tick", "runs": "thread", "waits_for_launch": False, "real_time_limit": 300.0,
            "auto_concurrency": 1, "per_thread": 1, "priority": 0.0, "tries": 1,
            "switched_off_when_failed": False, **more}


async def test_a_parameter_that_holds_a_length_is_a_number_of_seconds_in_describe_load_and_set_param():
    h = Harness(timed())
    [described] = result(await h.send("describe"))["nets"]
    assert described["params"] == [{"name": "delay", "type_name": "timedelta", "required": False, "default": 10.0}]
    assert "result" in (await h.send("load", {"net": "timed", "threads": 4, "params": {"delay": 30}, "clock": STILL}))[-1]
    tick = state_of(await h.send("get_state"))["transitions"]["Tick"]
    assert (tick["enabled_since"], tick["due"]) == (AT_NINE, at(30)), "30 seconds from the load"
    lines = await h.send("set_param", {"param": "delay", "value": 2.5})
    [enabled] = notes(lines, "enabled")
    assert enabled["transitions"]["Tick"]["due"] == at(2.5), "worked out again from the same start"
    assert enabled["transitions"]["Tick"]["enabled_since"] == AT_NINE


@pytest.mark.parametrize("value", ["30", "PT30S", -1, True, None, float("inf")], ids=repr)
@pytest.mark.parametrize("method", ["load", "set_param"])
async def test_a_length_that_is_no_number_of_seconds_zero_or_more_is_refused_invalid_params(method, value):
    h = Harness(timed())
    params = {"net": "timed", "threads": 4, "clock": STILL}
    if method == "load":
        lines = await h.send("load", {**params, "params": {"delay": value}})
    else:
        await h.send("load", params)
        lines = await h.send("set_param", {"param": "delay", "value": value})
    assert code(lines) == "invalid_params", lines
    assert "a length, a number of seconds, 0 or more" in error(lines)["message"]


async def test_a_parameter_the_factory_does_not_annotate_that_holds_a_length_or_an_instant_is_read_by_its_value():
    @petri_net(name="bare")
    def factory(**_ignored) -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int), Place("Q", int, [1]), Place("R", int),
            Transition("Tick", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       timing=Timings.after(Parameter("delay"))),
            Transition("Tock", same, inputs=[Arcs.take("x", "Q")], outputs=[Arcs.output("y", "R")],
                       timing=Timings.every(timedelta(minutes=1), anchor=Parameter("since"))),
        ], params={"delay": timedelta(seconds=10), "since": NINE})

    h = await loaded(factory, clock=STILL, net="bare")
    lines = await h.send("set_param", {"param": "delay", "value": 20})
    assert notes(lines, "enabled")[0]["transitions"]["Tick"]["due"] == at(20)
    assert code(await h.send("set_param", {"param": "delay", "value": "20"})) == "invalid_params"
    lines = await h.send("set_param", {"param": "since", "value": "2026-12-12T09:00:30Z"})
    assert notes(lines, "enabled")[0]["transitions"]["Tock"]["due"] == at(30)
    assert code(await h.send("set_param", {"param": "since", "value": "2026-12-12T10:00:00+01:00"})) == "invalid_params"


@pytest.mark.parametrize("value", ["2026-12-12T10:00:00+01:00", "2026-12-12T09:00:00", "2026-12-12"], ids=repr)
@pytest.mark.parametrize("method", ["load", "set_param"])
async def test_a_parameter_that_holds_an_instant_is_an_instant_as_the_wire_writes_it(method, value):
    @petri_net(name="anchored")
    def factory(since: datetime = NINE) -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Tick", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       timing=Timings.every(timedelta(minutes=1), anchor=Parameter("since"))),
        ], params={"since": since})

    h = Harness(factory)
    [described] = result(await h.send("describe"))["nets"]
    assert described["params"][0]["default"] == AT_NINE
    params = {"net": "anchored", "threads": 4, "clock": STILL}
    if method == "load":
        lines = await h.send("load", {**params, "params": {"since": value}})
    else:
        await h.send("load", {**params, "params": {"since": "2026-12-12T09:00:30Z"}})
        assert state_of(await h.send("get_state"))["transitions"]["Tick"]["due"] == at(30)
        lines = await h.send("set_param", {"param": "since", "value": value})
    assert code(lines) == "invalid_params" and "must be an instant" in error(lines)["message"], lines


# --- B: the state tells what is kept ---------------------------------------------------------


async def test_a_state_tells_since_when_a_timed_transition_has_been_enabled_and_when_it_is_due():
    h = await loaded(timed(), clock=STILL, net="timed")
    state = state_of(await h.send("get_state"))
    tick, plain = state["transitions"]["Tick"], state["transitions"]["Plain"]
    assert (tick["enabled"], tick["firable"], tick["enabled_since"], tick["due"]) == (True, False, AT_NINE, at(10))
    assert "timing_failed" not in tick
    assert not {"enabled_since", "due", "timing_failed"} & set(plain), "untimed"
    assert state["clock"]["next_due"] == at(10)


async def test_a_timed_transition_not_enabled_tells_neither_and_the_clock_no_next_due():
    h = await loaded(timed(tokens=()), clock=STILL, net="timed")
    state = state_of(await h.send("get_state"))
    assert not {"enabled_since", "due"} & set(state["transitions"]["Tick"])
    assert "next_due" not in state["clock"]


async def test_a_timing_that_fails_is_told_as_a_failing_priority_function_is():
    h = await loaded(timed(Timings.function(fails)), clock=STILL, net="timed")
    tick = state_of(await h.send("get_state"))["transitions"]["Tick"]
    assert (tick["enabled"], tick["firable"], tick["timing_failed"]) == (True, False, True)
    assert "due" not in tick and tick["enabled_since"] == AT_NINE
    lines = await h.send("fire", {"transition": "Tick"})
    assert code(lines) == "net_function_failed" and "no oven" in error(lines)["message"]


async def test_enabled_tells_since_when_and_when_due_and_follows_the_clock_that_makes_a_transition_firable():
    h = await loaded(timed(tokens=()), clock=STILL, net="timed")
    lines = await h.send("inject", {"place": "In", "token": 1})
    [entry] = notes(lines, "enabled")[0]["transitions"].values()
    assert (entry["firable"], entry["enabled_since"], entry["due"]) == (False, AT_NINE, at(10))
    lines = await h.send("advance")
    assert methods(lines) == ["clock", "enabled", "result"], "its enabled after its clock, before the answer"
    assert notes(lines, "clock")[0]["next_due"] == at(10)
    assert notes(lines, "enabled")[0]["transitions"] == {"Tick": {
        "enabling_degree": 1, "waiting_for_free_token": False, "firable": True, "waiting_for_thread": False,
        "enabled_since": AT_NINE, "due": at(10),
    }}
    lines = await h.send("fire")
    assert notes(lines, "enabled")[-1]["transitions"]["Tick"] == {
        "enabling_degree": 0, "waiting_for_free_token": False, "firable": False, "waiting_for_thread": False,
    }, "no longer enabled: neither since when nor when due"


async def test_an_advance_that_changes_no_transition_tells_no_enabled():
    h = await loaded(timed(), clock=STILL, net="timed")
    assert methods(await h.send("advance", {"by": 5})) == ["clock", "result"]


def sky_and_tick(sky: list, timed_too: bool):
    """``Look`` takes ``Sky``'s token once the sky is clear, asked again every ten seconds;
    with ``timed_too``, ``Tick`` too, timed, due an hour after the load."""

    def clear(x: int) -> bool:
        return bool(sky)

    @petri_net(name="sky")
    def factory() -> Net:
        tick = Transition("Tick", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                          timing=Timings.after(timedelta(hours=1)))
        return NetOperations.build([
            Place("Sky", int, [1]), Place("Seen", int), Place("In", int, [1]), Place("Out", int),
            Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                       outputs=[Arcs.output("y", "Seen")],
                       reads_external_state=ExternalState(what="the sky", recheck_every=timedelta(seconds=10))),
            *([tick] if timed_too else []),
        ])

    return factory


@pytest.mark.parametrize("timed_too", [False, True], ids=["a recheck alone", "a recheck and a timed transition"])
async def test_an_advance_looks_at_the_net_in_every_tree_which_asks_the_sky_again_before_the_clock_is_told(timed_too):
    """Whether or not a transition in the tree is timed, an advance looks at the net as
    a reading does, which asks the sky again; then it tells ``clock`` with ``next_due``
    as it stands after that look, then the ``enabled`` of what changed, then the answer."""
    sky: list[str] = []
    h = await loaded(sky_and_tick(sky, timed_too), clock=STILL, net="sky")
    sky.append("clear")  # outside the net: no event tells it
    lines = await h.send("advance", {"to": at(10)})
    assert methods(lines) == ["clock", "enabled", "result"]
    assert notes(lines, "clock")[0]["next_due"] == at(20), "asked again at ten, so next asked at twenty"
    assert notes(lines, "enabled")[0]["transitions"]["Look"]["firable"] is True, "asked again, and clear"
    assert result(await h.send("advance", {"by": 1})) == {"now": at(11), **AT_REST}, "nothing due holds it back"


async def test_a_clock_rate_set_looks_at_the_net_which_asks_the_sky_again_before_the_clock_is_told():
    source = ManualTime(NINE)
    sky: list[str] = []
    h = await loaded(sky_and_tick(sky, False), clock=MOVING, real_time=source, net="sky")
    sky.append("clear")
    source.move_on(timedelta(seconds=10))
    lines = await h.send("set_clock_rate", {"rate": 0})
    assert methods(lines) == ["clock", "enabled", "result"]
    assert notes(lines, "clock")[0]["next_due"] == at(20), "asked again at ten, so next asked at twenty"
    assert notes(lines, "enabled")[0]["transitions"]["Look"]["firable"] is True


def dawn():
    """``Look`` takes ``Sky``'s token once it is light, which it is from ten seconds past
    nine on the net's clock, asked again every ten seconds; nothing is timed."""
    built: list[Net] = []

    def light(x: int) -> bool:
        return NetOperations.now(built[0]) >= NINE + timedelta(seconds=10)

    @petri_net(name="dawn")
    def factory() -> Net:
        built[:] = [NetOperations.build([
            Place("Sky", int, [1]), Place("Seen", int),
            Transition("Look", same, guard=Guards.function(light), inputs=[Arcs.take("x", "Sky")],
                       outputs=[Arcs.output("y", "Seen")],
                       reads_external_state=ExternalState(what="the light", recheck_every=timedelta(seconds=10))),
        ])]
        return built[0]

    return factory


async def test_a_runs_own_advance_looks_at_the_net_which_asks_again_before_the_clock_is_told_and_the_turn_taken():
    h = await loaded(dawn(), clock=STILL, net="dawn")
    lines = await h.send("start", {"until": at(15)})
    told = [line["method"] for line in lines if line.get("method") in ("clock", "enabled", "launched")]
    assert told[:3] == ["clock", "enabled", "launched"], told
    assert notes(lines, "clock")[0] == {
        "now": at(10), "rate": 0, "next_due": at(20), "marking_stamp": 0, "running": True, "running_stamp": 1,
    }, "asked again at ten, so next asked at twenty"
    assert notes(lines, "enabled")[0]["transitions"]["Look"]["firable"] is True, "asked again, and light"
    assert notes(lines, "launched")[0]["transition"] == "Look"


def skies(sky: list):
    """``Look`` in the loaded net, in its subnet ``Level`` and in ``Level``'s subnet
    ``Deeper``, none timed: each takes its ``Sky``'s token once the sky is clear, asked
    again every ten seconds."""

    def clear(x: int) -> bool:
        return bool(sky)

    def looking(*inside) -> Net:
        return NetOperations.build([
            Place("Sky", int, [1]), Place("Seen", int), *inside,
            Transition("Look", same, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                       outputs=[Arcs.output("y", "Seen")],
                       reads_external_state=ExternalState(what="the sky", recheck_every=timedelta(seconds=10))),
        ])

    @petri_net(name="skies")
    def factory() -> Net:
        return looking(SubnetPlace("Level", looking(SubnetPlace("Deeper", looking()))))

    return factory


async def test_an_advance_looks_at_every_net_of_the_tree_and_tells_enabled_the_loaded_nets_first_then_the_shallower():
    sky: list[str] = []
    h = await loaded(skies(sky), clock=STILL, net="skies")
    sky.append("clear")
    lines = await h.send("advance", {"to": at(10)})
    assert methods(lines) == ["clock", "enabled", "nested", "nested", "result"]
    assert notes(lines, "clock")[0]["next_due"] == at(20), "every net asked again at ten"
    assert notes(lines, "enabled")[0]["transitions"]["Look"]["firable"] is True
    inside = notes(lines, "nested")
    assert [(note["path"], note["event"]["method"]) for note in inside] == [
        ([{"place": "Level"}], "enabled"), ([{"place": "Level"}, {"place": "Deeper"}], "enabled"),
    ]
    assert all(note["event"]["params"]["transitions"]["Look"]["firable"] is True for note in inside)
    assert result(await h.send("advance", {"by": 1})) == {"now": at(11), **AT_REST}, "nothing due holds it back"


async def test_enabled_tells_a_timing_that_failed_once_and_its_cause_mended_by_set_param():
    h = await loaded(timed(), clock=STILL, net="timed")
    lines = await h.send("set_param", {"param": "delay", "value": 9.0e12})
    assert notes(lines, "enabled")[0]["transitions"]["Tick"]["timing_failed"] is True, "due past the last instant"
    lines = await h.send("set_param", {"param": "delay", "value": 1})
    entry = notes(lines, "enabled")[0]["transitions"]["Tick"]
    assert "timing_failed" not in entry and entry["due"] == at(1)


async def test_a_firing_tells_its_due_instant_wherever_it_tells_its_reservation_or_launch():
    h = await loaded(timed(waits_for_launch=True), clock=STILL, net="timed")
    await h.send("advance")
    lines = await h.send("fire")
    [reserved] = notes(lines, "reserved")
    assert reserved["due_at"] == at(10) and reserved["reserved_at"] == at(10)
    [entry] = state_of(await h.send("get_state"))["transitions"]["Tick"]["reserved"]
    assert entry["due_at"] == at(10) and list(entry)[:3] == ["firing", "reserved_at", "due_at"]
    lines = await h.send("launch", {"transition": "Tick"})
    [launched] = notes(lines, "launched")
    assert launched["due_at"] == at(10) and "deadline_at" not in launched
    [log] = result(await h.send("get_log"))["entries"]
    assert log["due_at"] == at(10) and "deadline_at" not in log


async def test_a_firing_of_an_untimed_transition_tells_no_due_instant():
    h = await loaded(timed(tokens=()), clock=STILL, net="timed")
    await h.send("inject", {"place": "Idle", "token": 1})
    lines = await h.send("fire", {"transition": "Plain"})
    assert "due_at" not in notes(lines, "launched")[0]
    assert "due_at" not in result(await h.send("get_log"))["entries"][0]


async def test_a_firing_tells_its_deadline_wherever_it_tells_its_launch_and_passed_as_deadline_passed():
    gate, begun = threading.Event(), threading.Event()
    h = await loaded(held(gate, begun=begun), clock=STILL, net="held")
    lines = await h.send("fire", {"transition": "Work", "wait": True}, land=False)
    [launched] = notes(lines, "launched")
    assert (launched["launched_at"], launched["deadline_at"]) == (AT_NINE, at(300)) and "due_at" not in launched
    assert await asyncio.to_thread(begun.wait, 5), "the transition function began"
    [flying] = state_of(await h.send("get_state"))["transitions"]["Work"]["in_flight"]
    assert flying["deadline_at"] == at(300) and list(flying)[:3] == ["firing", "launched_at", "deadline_at"]
    assert owner_beat(h)["longest"] == {"firing": 1, "transition": "Work", "launched_at": AT_NINE}
    lines = await h.send("advance", {"by": 301})
    assert code(lines) == "due_first" and at(300) in error(lines)["message"], "a deadline holds the clock"
    lines = await h.send("advance")
    assert result(lines) == {"now": at(300), **AT_REST} and notes(lines, "clock")[0]["next_due"] == at(300)
    lines = await h.land()
    [failed] = notes(lines, "failed")
    assert (failed["kind"], failed["abandoned"]) == ("deadline_passed", True)
    [answer] = [line for line in lines if "result" in line]
    assert answer["result"]["firings"][0]["kind"] == "deadline_passed", "the firing's end in the answer"
    [abandoned] = state_of(await h.send("get_state"))["abandoned"]
    assert abandoned == {"firing": 1, "transition": "Work", "kind": "deadline_passed", "launched_at": AT_NINE}
    [log] = result(await h.send("get_log"))["entries"]
    assert (log["outcome"], log["deadline_at"]) == ("failed", at(300)) and "kind" not in log
    gate.set()
    assert methods(await h.returned())[0] == "function_returned"


def at_the_launch(waits: bool):
    """``Work`` takes ``In``'s token, its net-time deadline its launch, and waits for
    its launch where ``waits``."""

    @petri_net(name="at-the-launch")
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Work", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       net_time_deadline=Timings.after(timedelta(0)), waits_for_launch=waits),
        ])

    return factory


@pytest.mark.parametrize("method", ["fire", "step", "launch", "start"])
async def test_a_deadline_at_the_launch_is_told_in_one_sentence_whatever_launched_it(method):
    """The library's words, on ``failed``, and as the run a ``start`` began stops on
    it."""
    said = (
        "firing 1 of transition 'Work' had not landed by its net-time deadline, 2026-12-12T09:00:00.000Z: its "
        "deadline was its launch, so its transition function never started"
    )
    h = await loaded(at_the_launch(waits=method == "launch"), clock=STILL, net="at-the-launch")
    if method == "launch":
        assert notes(await h.send("fire"), "reserved"), "reserved, not launched"
        lines = await h.send("launch", {"transition": "Work"})
    else:
        lines = await h.send(method)
    [failed] = notes(lines, "failed")
    assert (failed["kind"], failed.get("abandoned", False), failed["error"]) == (
        "deadline_passed", False, f"DeadlinePassedError: {said}",
    )
    if method == "start":
        [stopped] = notes(lines, "execution_stopped")
        assert (stopped["reason"], stopped["error_type"], stopped["message"]) == (
            "transition_failed", "DeadlinePassedError", said,
        )


def owner_beat(h: Harness) -> dict:
    beat = h.owner.beat
    assert beat is not None and beat.longest is not None
    return {"longest": beat.longest.wire()}


# --- C: requests -----------------------------------------------------------------------------


async def test_a_named_fire_and_a_press_of_a_timed_transition_not_yet_due_are_refused_not_due():
    h = Harness(_with_controls(timed()))
    await h.send("load", {"net": "timed", "threads": 4, "clock": STILL})
    for lines in (await h.send("fire", {"transition": "Tick"}), await h.send("press", {"control": "tick"})):
        assert code(lines) == "not_due", lines
        message = error(lines)["message"]
        assert message.endswith(
            f"transition 'Tick' of net 'timed' is not due until {at(10)}, and the clock reads {at(0)}"
        ), message
    await h.send("switch_off", {"transition": "Tick"})
    assert code(await h.send("fire", {"transition": "Tick"})) == "not_enabled", "not enabled is told first"


def _with_controls(factory):
    @petri_net(name="timed", controls={"tick": ControlSpec.fire("Tick", "Tick")})
    def with_controls() -> Net:
        return factory()

    return with_controls


async def test_not_due_comes_before_outranked():
    @petri_net(name="ranked")
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int), Place("Hi", int, [1]),
            Transition("Tick", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       timing=Timings.after(timedelta(seconds=10))),
            Transition("High", same, inputs=[Arcs.take("x", "Hi")], outputs=[Arcs.output("y", "Out")], priority=1.0),
        ])

    h = await loaded(factory, clock=STILL, net="ranked")
    assert code(await h.send("fire", {"transition": "Tick"})) == "not_due"


@pytest.mark.parametrize("params", [{"by": 1.0e15}, {"by": 3.0e11}], ids=["far", "past the last instant"])
async def test_an_advance_past_the_last_instant_a_clock_keeps_is_refused_invalid_params(params):
    h = await loaded(timed(tokens=()), clock=STILL, net="timed")
    assert code(await h.send("advance", params)) == "invalid_params"


async def test_the_last_instant_a_clock_keeps_is_an_instant_the_wire_takes_and_none_after_it_can_be_written():
    h = await loaded(timed(tokens=()), clock={"kind": "simulated", "start": "9999-12-31T23:59:59.999Z"}, net="timed")
    assert state_of(await h.send("get_state"))["clock"]["now"] == "9999-12-31T23:59:59.999Z"
    assert code(await h.send("advance", {"by": 0.001})) == "invalid_params"
    assert code(await h.send("start", {"until": "10000-01-01T00:00:00Z"})) == "invalid_params"


# --- D: a run --------------------------------------------------------------------------------


@pytest.mark.parametrize("until", ["nine", "2026-12-12T09:04:59.999Z", "10000-01-01T00:00:00Z"],
                         ids=["no instant", "before the reading", "past the last instant"])
async def test_start_refuses_an_until_invalid_params_before_function_still_running_and_takes_the_reading(until):
    gate, begun = threading.Event(), threading.Event()
    h = await loaded(held(gate, begun=begun), clock=STILL, net="held")
    await h.send("fire", {"transition": "Work", "wait": True}, land=False)
    assert await asyncio.to_thread(begun.wait, 5), "the transition function began"
    assert result(await h.send("advance")) == {"now": at(300), **AT_REST}, "to the firing's deadline"
    assert notes(await h.land(), "failed")[0]["abandoned"] is True, "its function runs on"
    assert code(await h.send("start", {"until": until})) == "invalid_params", "the until first"
    lines = await h.send("start", {"until": at(300)})
    assert code(lines) == "function_still_running", "an until at the reading is taken, then the function refuses"
    assert code(await h.send("start", {"until": at(301)})) == "function_still_running"
    gate.set()
    assert methods(await h.returned())[0] == "function_returned"


async def test_a_start_after_a_stop_has_no_until_unless_given_one():
    gate = threading.Event()
    h = await loaded(held(gate), clock=STILL, net="held")
    await h.send("start", {"until": at(60)}, land=False)
    assert result(await h.send("stop", land=False))["status"] == "stopped"
    gate.set()
    await h.land()
    lines = await h.send("start")
    assert notes(lines, "execution_stopped")[0]["reason"] == "no_enabled_transitions", "the stop cleared the until"
    assert not notes(lines, "clock") and state_of(await h.send("get_state"))["clock"]["now"] == AT_NINE
    lines = await h.send("start", {"until": at(60)})
    assert notes(lines, "execution_stopped")[0]["reason"] == "until_reached"
    assert notes(lines, "clock")[0]["now"] == at(60)


@pytest.mark.parametrize("until", ["nine", "2026-12-12T08:59:59.999Z", 9, "2026-12-12T09:00:00"], ids=repr)
async def test_start_refuses_an_until_that_is_no_instant_or_before_the_clocks_reading(until):
    h = await loaded(timed(), clock=STILL, net="timed")
    lines = await h.send("start", {"until": until})
    assert code(lines) == "invalid_params" and not h.owner.running


async def test_a_run_until_an_instant_on_a_clock_that_stands_still_advances_to_each_due_instant_then_to_until():
    h = await loaded(cadence(), clock=STILL, net="cadence")
    lines = await h.send("start", {"until": at(25)})
    told = [line["method"] for line in lines if "method" in line and line["method"] in (
        "clock", "launched", "execution_stopped")]
    assert told == ["clock", "launched", "clock", "launched", "clock", "execution_stopped"], told
    assert [note["now"] for note in notes(lines, "clock")] == [at(10), at(20), at(25)]
    assert [note["due_at"] for note in notes(lines, "launched")] == [at(10), at(20)]
    first_launch = methods(lines).index("launched")
    assert methods(lines)[first_launch - 2:first_launch] == ["clock", "enabled"], "each advance told before what follows"
    assert [(note["reason"], note["running"]) for note in notes(lines, "execution_stopped")] == [("until_reached", False)]
    assert state_of(await h.send("get_state"))["clock"]["now"] == at(25)


async def test_a_run_until_the_clocks_reading_stops_at_rest_until_reached():
    h = await loaded(timed(tokens=()), clock=STILL, net="timed")
    lines = await h.send("start", {"until": AT_NINE})
    assert methods(lines) == ["result", "execution_stopped"]
    assert notes(lines, "execution_stopped")[0]["reason"] == "until_reached"


async def test_a_24_7_net_run_until_an_instant_stops_there_too():
    h = await loaded(timed(mode="24/7"), clock=STILL, net="timed")
    lines = await h.send("start", {"until": at(15)})
    assert notes(lines, "execution_stopped")[0]["reason"] == "until_reached" and not notes(lines, "idle")


async def test_a_run_until_an_instant_on_a_clock_that_moves_stops_once_the_clock_reads_it():
    source = ManualTime(NINE)
    h = await loaded(cadence(), clock=MOVING, real_time=source, net="cadence")
    lines = await h.send("start", {"until": at(15)}, land=False)
    assert methods(lines) == ["result"] and len(h.pending) == 1, "one timer, for the first due instant"
    source.move_on(timedelta(seconds=10))
    lines = await h.land(again=False)
    lines += await turns(h)
    assert [note["due_at"] for note in notes(lines, "launched")] == [at(10)]
    assert len(h.pending) == 1, "one timer, for until, which comes before the next due instant"
    source.move_on(timedelta(seconds=5))
    lines = await h.land(again=False)
    assert methods(lines) == ["execution_stopped"] and notes(lines, "execution_stopped")[0]["reason"] == "until_reached"
    assert not h.pending


async def test_a_run_on_a_clock_that_stands_still_that_waits_for_the_clock_stops_waiting_for_it():
    h = await loaded(timed(), clock=STILL, net="timed")
    lines = await h.send("start")
    assert methods(lines) == ["result", "execution_stopped"] and not h.pending, "no timer"
    assert notes(lines, "execution_stopped")[0] == {
        "reason": "waiting", "next_due": at(10), "marking_stamp": 0, "running": False, "running_stamp": 2, "waiting": {
            "kind": "clock", "at": at(10), "what": "fire", "transition": "Tick", "switched_off": False,
            "words": f"waits for the clock: transition 'Tick' is due to fire at {at(10)}",
        },
        "ended_because": "waiting", "reasons": ["waiting"], "waits_for": [{
            "kind": "clock", "at": at(10), "what": "fire", "transition": "Tick",
            "words": f"waits for the clock: transition 'Tick' is due to fire at {at(10)}",
        }],
    }


async def test_a_run_waiting_for_a_launch_says_so_before_the_clock_and_one_with_nothing_enabled_says_so():
    @petri_net(name="both")
    def factory() -> Net:
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int), Place("Door", int, [1]),
            Transition("Tick", same, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       timing=Timings.after(timedelta(seconds=10))),
            Transition("Hold", same, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", "Out")],
                       waits_for_launch=True, inline=True),
        ])

    h = await loaded(factory, clock=STILL, net="both")
    lines = await h.send("start")
    stop = notes(lines, "execution_stopped")[0]
    assert (stop["reason"], stop["waiting"]["kind"], stop["waiting"]["transition"]) == ("waiting", "launch", "Hold")
    h = await loaded(timed(tokens=()), clock=STILL, net="timed")
    assert notes(await h.send("start"), "execution_stopped")[0] == {
        "reason": "no_enabled_transitions", "marking_stamp": 0, "running": False, "running_stamp": 2,
        "ended_because": "at_rest", "reasons": ["at_rest"],
    }


def beside(mode=None):
    """``Hold``, which waits for its launch, and ``Ring``, due 10 seconds on, of places
    of their own: a reservation beside something due later."""

    @petri_net(name="beside", **({"mode": mode} if mode else {}))
    def factory() -> Net:
        return NetOperations.build([
            Place("Door", int, [1]), Place("Held", int), Place("Bell", int, [1]), Place("Rung", int),
            Transition("Hold", same, inputs=[Arcs.take("x", "Door")], outputs=[Arcs.output("y", "Held")],
                       waits_for_launch=True, inline=True),
            Transition("Ring", same, inputs=[Arcs.take("x", "Bell")], outputs=[Arcs.output("y", "Rung")], inline=True,
                       timing=Timings.after(timedelta(seconds=10))),
        ])

    return factory


async def started_beside(h: Harness, reserved_by: str, params: Optional[dict] = None) -> list[dict]:
    """``Hold`` reserved by a ``fire`` before the run starts, or by the run's own first
    turn, and the run started, its turns followed and its timer held."""
    lines: list[dict] = []
    if reserved_by == "a fire":
        lines += await h.send("fire", {"transition": "Hold"})
        assert [line["result"]["reserved"] for line in lines if "result" in line][0]
    lines += await h.send("start", params, land=False)
    lines += await turns(h)
    assert [note["transition"] for note in notes(lines, "reserved")] == ["Hold"]
    return lines


def runs(lines: list[dict]) -> list[str]:
    """What a run's lines tell of firings and of its stopping or idling."""
    told = []
    for line in lines:
        method = line.get("method")
        if method in ("launched", "landed"):
            told.append(f"{method} {line['params']['transition']}")
        elif method == "execution_stopped":
            reason = line["params"]["reason"]
            told.append(f"stopped {reason}" + (f" for a {line['params']['waiting']['kind']}" if reason == "waiting" else ""))
        elif method == "idle":
            told.append("idle")
    return told


RESERVED_BY = ["a fire", "the run's own turn"]


@pytest.mark.parametrize("mode", [None, "24/7"])
@pytest.mark.parametrize("reserved_by", RESERVED_BY)
async def test_a_started_net_beside_a_reservation_on_a_clock_that_moves_runs_on_for_what_is_due_later(
    reserved_by, mode,
):
    """It neither stops nor idles while ``Ring`` is due later, whatever is reserved: it
    sleeps, fires ``Ring`` at its instant, then stops waiting for the launch, or idles,
    as the library's run sleeps and fires it, then ends waiting for the launch."""
    source = ManualTime(NINE)
    h = await loaded(beside(mode), clock=MOVING, real_time=source, net="beside")
    lines = await started_beside(h, reserved_by)
    assert runs(lines) == [] and len(h.pending) == 1, "one timer: it sleeps for Ring"
    source.move_on(timedelta(seconds=10))
    lines = await h.land(again=False)
    lines += await turns(h)
    ended = "idle" if mode else "stopped waiting for a launch"
    assert runs(lines) == ["launched Ring", "landed Ring", ended]
    assert notes(lines, "launched")[0]["due_at"] == at(10)


@pytest.mark.parametrize("reserved_by", RESERVED_BY)
async def test_a_started_net_beside_a_reservation_on_a_clock_that_stands_still_stops_waiting_for_a_launch(reserved_by):
    """It stops waiting for the launch at once, ``Ring`` unfired, as the library's run
    ends at once waiting for the launch; given ``until``, it moves the clock to ``Ring``,
    fires it, and stops there; a ``"24/7"`` net idles."""
    h = await loaded(beside(), clock=STILL, net="beside")
    assert runs(await started_beside(h, reserved_by)) == ["stopped waiting for a launch"]
    h = await loaded(beside(), clock=STILL, net="beside")
    lines = await started_beside(h, reserved_by, {"until": at(20)})
    assert runs(lines) == ["launched Ring", "landed Ring", "stopped until_reached"]
    h = await loaded(beside("24/7"), clock=STILL, net="beside")
    lines = await started_beside(h, reserved_by)
    assert runs(lines) == ["idle"] and notes(lines, "idle")[0]["next_due"] == at(10)


@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
async def test_the_librarys_run_beside_a_reservation_does_what_is_due_later_then_ends_waiting_for_the_launch(moving):
    """The run the runner follows: it reserves ``Hold``, and on a clock that stands still
    ends at once; on one that moves it sleeps, fires ``Ring`` at its instant, and ends."""
    source = ManualTime(NINE)
    net = beside()()
    NetOperations.set_clock(net, Clock.simulated(NINE, rate=1 if moving else 0, source=source))
    run = asyncio.ensure_future(Runner.run(RunContext(net)))
    for _ in range(100):
        await asyncio.sleep(0)
    if moving:
        assert not run.done(), "the run sleeps for Ring"
        source.move_on(timedelta(seconds=10))
    summary = await asyncio.wait_for(run, 5)
    assert not summary.quiesced and isinstance(summary.waiting, LaunchWaiting)
    assert summary.waiting.words == "firing 1 of transition 'Hold' waits for a launch"
    hold = summary.transition_counts["Hold"]
    assert (hold.reserved, hold.launched) == (1, 0) and summary.counts.launched == (1 if moving else 0)
    assert list(net.place("Rung").tokens) == ([1] if moving else [])


async def test_the_librarys_run_beside_a_reservation_given_until_on_a_clock_that_stands_still_fires_what_is_due_by_then():
    """As at rest with nothing reserved: it moves the clock to ``Ring``'s instant, fires
    it, and ends at ``until``, waiting for the launch."""
    net = beside()()
    NetOperations.set_clock(net, Clock.simulated(NINE))
    summary = await Runner.run(RunContext(net), until=NINE + timedelta(seconds=20))
    assert not summary.quiesced and isinstance(summary.waiting, LaunchWaiting)
    assert summary.waiting.words == "firing 1 of transition 'Hold' waits for a launch"
    assert summary.counts.launched == 1 and list(net.place("Rung").tokens) == [1]
    assert NetOperations.now(net) == NINE + timedelta(seconds=20)


async def test_a_24_7_net_that_waits_for_the_clock_that_stands_still_idles_with_next_due_and_an_advance_wakes_it():
    h = await loaded(timed(mode="24/7"), clock=STILL, net="timed")
    lines = await h.send("start")
    assert methods(lines) == ["result", "idle"] and not h.pending, "no timer"
    assert notes(lines, "idle")[0] == {
        "idle_since": AT_NINE, "next_due": at(10), "marking_stamp": 0, "running": True, "running_stamp": 1, "waiting": {
            "kind": "clock", "at": at(10), "what": "fire", "transition": "Tick", "switched_off": False,
            "words": f"waits for the clock: transition 'Tick' is due to fire at {at(10)}",
        },
    }
    lines = await h.send("advance")
    assert notes(lines, "launched")[0]["due_at"] == at(10), "the advance's turn launches it"
    idles = notes(lines, "idle")
    assert idles and "next_due" not in idles[-1] and "waiting" not in idles[-1], "idle again, nothing more due"


async def test_a_run_on_a_clock_that_moves_wakes_at_the_next_due_instant_with_one_timer_and_goes_on():
    source = ManualTime(NINE)
    h = await loaded(cadence(), clock=MOVING, real_time=source, net="cadence")
    lines = await h.send("start", land=False)
    assert methods(lines) == ["result"] and len(h.pending) == 1, "neither stopped nor idle: one timer"
    for second in (10, 20):
        source.move_on(timedelta(seconds=10))
        lines = await h.land(again=False)
        lines += await turns(h)
        assert [note["due_at"] for note in notes(lines, "launched")] == [at(second)]
        assert len(h.pending) == 1 and h.owner.running
    await h.send("stop", land=False)
    for launch in h.pending:
        launch.coroutine.close()


async def test_a_net_on_a_clock_that_moves_and_not_running_sets_no_timer():
    source = ManualTime(NINE)
    h = await loaded(timed(), clock=MOVING, real_time=source, net="timed")
    await h.send("get_state", land=False)
    await h.send("advance", {"by": 1}, land=False)
    assert not h.pending
