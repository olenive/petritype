"""The wire tells the clock of the loaded net (PROTOCOL.md §5, §6.2, §6.3, §7.2):
``load`` chooses it (``clock``: real when left out, or simulated with a start and a
rate), ``reset`` makes it again as loaded, every state tells it directly after
``running``, ``advance`` and ``set_clock_rate`` move it and set its rate, and a
``clock`` notification follows each that was done. Every instant the runner tells
of a net is read from that clock: ``launched_at``, ``idle_since``,
``last_progress_at``, a log entry's ``started_at``; a failed firing's
``duration_ms`` is real time, read from the clock's source. No test here sleeps or
reads the machine's time: a clock that stands still, or a source moved by hand
(``ManualTime``), stands for it."""

import asyncio
import json
import math
import threading
from datetime import datetime, timedelta, timezone

import pytest

from petritype import (
    Arcs, ExternalState, Guards, ManualTime, Net, NetOperations, Place, SubnetPlace, Timings, Transition, petri_net,
)
from tests.test_runner_owner import AT_REST, ISO, Harness, chain, methods, note, result, watcher

pytestmark = pytest.mark.asyncio

NINE = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
AT_NINE = "2026-12-12T09:00:00.000Z"
STILL = {"kind": "simulated", "start": AT_NINE}


def error(lines) -> dict:
    assert lines and "error" in lines[-1], lines
    return lines[-1]["error"]


def code(lines) -> str:
    return error(lines)["code"]


def at(seconds: float) -> str:
    """The instant ``seconds`` after nine, as the wire writes it."""
    moment = NINE + timedelta(seconds=seconds)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


async def loaded(*factories, clock=None, real_time=None, net="chain", params=None) -> Harness:
    h = Harness(*factories, real_time=real_time)
    load = {"net": net, "params": params or {}, "threads": 4}
    if clock is not None:
        load["clock"] = clock
    assert "result" in (await h.send("load", load))[-1]
    return h


async def clock_of(h: Harness, **address) -> dict:
    return result(await h.send("get_state", address or None))["clock"]


def looker(sky: list):
    """``Look`` reads the sky, which the net does not hold, asked again every ten
    seconds of the net's clock: its answer is kept until then, which is due."""

    def clear(x: int) -> bool:
        return bool(sky)

    @petri_net(name="looker")
    def factory():
        return NetOperations.build([
            Place("Sky", int, [1]), Place("Seen", int),
            Transition("Look", lambda x: x, guard=Guards.function(clear), inputs=[Arcs.take("x", "Sky")],
                       outputs=[Arcs.output("y", "Seen")],
                       reads_external_state=ExternalState(what="the sky", recheck_every=timedelta(seconds=10))),
        ])

    return factory


@petri_net(name="levels")
def levels():
    """A net with a subnet, ``Level``, built with a clock of its own."""
    from petritype import Clock

    level = NetOperations.build([Place("Bay", int, [1], port=True)], clock=Clock.simulated(NINE - timedelta(days=1)))
    return NetOperations.build([SubnetPlace("Level", level), Place("Out", int)])


# --- E1: load chooses the clock, reset makes it again -------------------------------------------


async def test_a_net_loaded_with_no_clock_goes_by_the_real_clock_of_the_runners_source():
    h = await loaded(chain, real_time=ManualTime(NINE))
    assert await clock_of(h) == {"kind": "real", "now": AT_NINE}
    h = await loaded(chain, clock={"kind": "real"}, real_time=ManualTime(NINE))
    assert await clock_of(h) == {"kind": "real", "now": AT_NINE}


@pytest.mark.parametrize("clock, told", [
    (STILL, {"kind": "simulated", "now": AT_NINE, "rate": 0}),
    ({"kind": "simulated", "start": "2026-12-12T09:00:00Z", "rate": 60}, {"kind": "simulated", "now": AT_NINE, "rate": 60}),
    ({"kind": "simulated", "start": "2026-12-12T09:00:00.250Z", "rate": 0.5},
     {"kind": "simulated", "now": "2026-12-12T09:00:00.250Z", "rate": 0.5}),
], ids=["still", "sixty", "a half"])
async def test_a_net_loaded_with_a_simulated_clock_tells_it(clock, told):
    h = await loaded(chain, clock=clock, real_time=ManualTime(NINE))
    assert await clock_of(h) == told


@pytest.mark.parametrize("clock", [
    "real", [], {"kind": "solar"}, {}, {"kind": "simulated"}, {"kind": "simulated", "start": "09:00"},
    {"kind": "simulated", "start": AT_NINE, "rate": -1}, {"kind": "simulated", "start": AT_NINE, "rate": True},
    {"kind": "simulated", "start": AT_NINE, "rate": "1"}, {"kind": "simulated", "start": AT_NINE, "rate": math.inf},
    {"kind": "simulated", "start": None}, {"kind": None}, {"kind": "real", "start": AT_NINE},
    {"kind": "real", "rate": 0}, {"kind": "simulated", "start": "1969-12-31T23:59:59.999Z"},
])
async def test_a_clock_that_is_neither_form_is_refused(clock):
    h = Harness(chain)
    lines = await h.send("load", {"net": "chain", "clock": clock})
    assert code(lines) == "invalid_params"
    assert not h.owner.loaded


@pytest.mark.parametrize("clock, told", [
    ({"kind": "simulated", "start": AT_NINE, "rate": None}, {"kind": "simulated", "now": AT_NINE, "rate": 0}),
    ({"kind": "real", "colour": "red"}, {"kind": "real", "now": AT_NINE}),
    ({"kind": "real", "start": None, "rate": None}, {"kind": "real", "now": AT_NINE}),
    ({"kind": "simulated", "start": AT_NINE, "colour": "red"}, {"kind": "simulated", "now": AT_NINE, "rate": 0}),
    ({"kind": "simulated", "start": "1970-01-01T00:00:00Z"},
     {"kind": "simulated", "now": "1970-01-01T00:00:00.000Z", "rate": 0}),
], ids=["a null rate", "an unknown key", "null start and rate", "an unknown key, simulated", "the epoch"])
async def test_a_key_the_clock_does_not_know_is_ignored_and_a_null_is_absent(clock, told):
    h = await loaded(chain, clock=clock, real_time=ManualTime(NINE))
    assert await clock_of(h) == told


async def test_a_loaded_net_keeps_the_source_its_factory_gave_its_clock():
    source = ManualTime(NINE)

    @petri_net(name="timed")
    def timed():
        from petritype import Clock

        return NetOperations.build([Place("P", int)], clock=Clock.real(source))

    h = await loaded(timed, clock={"kind": "simulated", "start": AT_NINE, "rate": 1}, net="timed")
    source.move_on(timedelta(seconds=5))
    assert await clock_of(h) == {"kind": "simulated", "now": at(5), "rate": 1}, "the factory's source, moved by hand"
    await h.send("reset")
    source.move_on(timedelta(seconds=2))
    assert await clock_of(h) == {"kind": "simulated", "now": at(2), "rate": 1}


@pytest.mark.parametrize("clock", [STILL, {"kind": "real"}, None], ids=["simulated", "real", "none sent"])
@pytest.mark.parametrize("firing_is", ["reserved", "in flight", "between tries"])
async def test_a_load_whose_factory_hands_back_a_net_with_a_firing_not_ended_is_refused_invalid_params(clock, firing_is):
    gate = threading.Event()

    def held(x: int) -> int:
        if firing_is == "between tries":
            raise RuntimeError("the press is jammed")
        gate.wait(5)
        return x

    @petri_net(name="busy")
    def busy():
        net = NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Work", held, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       waits_for_launch=firing_is == "reserved", inline=firing_is == "between tries",
                       **({"tries": 2, "wait_between_tries": Timings.after(timedelta(minutes=1))}
                          if firing_is == "between tries" else {})),
        ])
        firing = threading.Thread(target=lambda: asyncio.run(NetOperations.fire(net, "Work")))
        firing.start()
        firing.join()
        return net

    h = Harness(chain, busy)
    assert "result" in (await h.send("load", {"net": "chain", "clock": STILL}))[-1]
    try:
        lines = await h.send("load", {"net": "busy", **({"clock": clock} if clock is not None else {})})
    finally:
        gate.set()
    assert code(lines) == "invalid_params"
    assert error(lines)["message"] == (
        "the clock cannot be given to the net factory 'busy' built: a firing of the net is reserved, in flight or "
        f"between tries (transition 'Work' is {firing_is}), and a clock is given only to a net at rest"
    )
    assert await clock_of(h) == {"kind": "simulated", "now": AT_NINE, "rate": 0}, "the net loaded before stays"
    assert result(await h.send("get_state"))["net"] == "chain", "the net loaded before stays"


@pytest.mark.parametrize("template, ship", [(None, "a net that is not loaded"), ("Ship", "net 'Ship' (not loaded)")])
@pytest.mark.parametrize("deep", ["carried", "a subnet", "two deep"])
async def test_the_refusal_names_the_firing_in_a_net_inside_and_the_way_to_it(deep, template, ship):
    """Each net as one that is not loaded, as the Rust runner says it."""
    @petri_net(name="yard")
    def yard():
        ship = NetOperations.build([
            Place("Crates", int, [1]),
            Transition("Inspect", lambda x: None, inputs=[Arcs.take("x", "Crates")], waits_for_launch=True, inline=True),
        ], template=template)
        holds = {
            "carried": lambda: Place("Yard", Net, [ship], nested=True),
            "a subnet": lambda: SubnetPlace("Yard", ship),
            "two deep": lambda: SubnetPlace("Yard", NetOperations.build([Place("Berths", Net, [ship], nested=True)])),
        }[deep]()
        net = NetOperations.build([holds])
        firing = threading.Thread(target=lambda: asyncio.run(NetOperations.fire(ship, "Inspect")))
        firing.start()
        firing.join()
        return net

    lines = await Harness(yard).send("load", {"net": "yard", "clock": STILL})
    way = {
        "carried": f"in {ship}, which token 1 at place 'Yard' carries",
        "a subnet": f"in {ship}, the subnet of place 'Yard'",
        "two deep": f"in {ship}, a net inside a net that is not loaded, the subnet of place 'Yard'",
    }[deep]
    assert error(lines)["message"] == (
        "the clock cannot be given to the net factory 'yard' built: a firing of the net is reserved, in flight or "
        f"between tries (transition 'Inspect' is reserved {way}), and a clock is given only to a net at rest"
    )


async def test_a_reset_makes_the_clock_again_as_it_was_loaded():
    source = ManualTime(NINE)
    h = await loaded(chain, clock={"kind": "simulated", "start": AT_NINE, "rate": 60}, real_time=source)
    source.move_on(timedelta(seconds=1))
    await h.send("set_clock_rate", {"rate": 0})
    await h.send("advance", {"by": 30})
    assert await clock_of(h) == {"kind": "simulated", "now": at(90), "rate": 0}
    assert result(await h.send("reset"))["status"] == "reset"
    assert await clock_of(h) == {"kind": "simulated", "now": AT_NINE, "rate": 60}, "at its start, at its loaded rate"


# --- E2: every state tells the clock -----------------------------------------------------------------


async def test_the_clock_comes_directly_after_running_and_its_stamp_in_every_state():
    h = await loaded(levels, clock=STILL, net="levels")
    for address in ({}, {"path": [{"place": "Level"}]}):
        keys = list(result(await h.send("get_state", address or None)))
        assert keys[keys.index("running"):][:3] == ["running", "running_stamp", "clock"], address


async def test_a_net_inside_tells_the_clock_of_the_loaded_net():
    h = await loaded(levels, clock=STILL, net="levels")
    inner = {"path": [{"place": "Level"}]}
    assert await clock_of(h, **inner) == await clock_of(h) == {"kind": "simulated", "now": AT_NINE, "rate": 0}
    await h.send("advance", {"by": 60})
    assert await clock_of(h, **inner) == {"kind": "simulated", "now": at(60), "rate": 0}


async def test_a_whole_rate_is_written_without_a_fraction():
    h = await loaded(chain, clock={"kind": "simulated", "start": AT_NINE, "rate": 60.0}, real_time=ManualTime(NINE))
    lines = await h.send("get_state")
    assert '"clock": {"kind": "simulated", "now": "2026-12-12T09:00:00.000Z", "rate": 60}' in json.dumps(lines[-1])
    lines = await h.send("set_clock_rate", {"rate": 0.0})
    assert json.dumps(result(lines)) == '{"now": "2026-12-12T09:00:00.000Z", "rate": 0, "running": false, "running_stamp": 0}'


# --- E3: advance -------------------------------------------------------------------------------------


async def test_advance_goes_to_an_instant_or_by_seconds_and_answers_the_reading_after_telling_it():
    h = await loaded(chain, clock=STILL)
    lines = await h.send("advance", {"to": "2026-12-12T09:01:00.000Z"})
    assert lines == [
        note("clock", 0, now=at(60), rate=0),
        {"id": "2", "result": {"now": at(60), **AT_REST}},
    ]
    assert result(await h.send("advance", {"to": "2026-12-12T09:02:00Z"})) == {"now": at(120), **AT_REST}, "with no fraction"
    assert result(await h.send("advance", {"by": 1.5})) == {"now": at(121.5), **AT_REST}
    assert result(await h.send("advance", {"by": 0})) == {"now": at(121.5), **AT_REST}
    assert result(await h.send("advance", {"to": at(121.5)})) == {"now": at(121.5), **AT_REST}, "to the reading"
    assert await clock_of(h) == {"kind": "simulated", "now": at(121.5), "rate": 0}


@pytest.mark.parametrize("params", [
    {"to": AT_NINE, "by": 1},
    {"to": "2026-12-12T09:00:00.0Z"}, {"to": "2026-12-12T09:00:00.000000Z"}, {"to": "2026-12-12T09:00:00+00:00"},
    {"to": "2026-12-12T09:00:00.000"}, {"to": "2026-12-12 09:00:00Z"}, {"to": "2026-13-12T09:00:00Z"},
    {"to": "2026-12-12T24:00:00Z"}, {"to": "noon"}, {"to": 5},
    {"by": -1}, {"by": "1"}, {"by": True}, {"by": math.inf}, {"by": math.nan},
    {"to": "2026-12-12T08:59:59.999Z"}, {"to": "1969-12-31T23:59:59.999Z"},
    {},
], ids=[
    "both", "one digit", "six digits", "an offset", "no zone", "a space", "month 13", "hour 24", "a word",
    "a number", "negative", "a text", "a boolean", "infinite", "not a number", "before the reading", "before 1970",
    "nothing due",
])
async def test_advance_refuses_a_target_that_is_not_one_with_invalid_params_and_tells_no_clock(params):
    h = await loaded(chain, clock=STILL)
    lines = await h.send("advance", params)
    assert methods(lines) == ["error"] and code(lines) == "invalid_params"
    assert await clock_of(h) == {"kind": "simulated", "now": AT_NINE, "rate": 0}


async def test_advance_to_the_next_time_anything_is_due_given_neither():
    h = await loaded(looker([]), clock=STILL, net="looker")
    assert result(await h.send("advance")) == {"now": at(10), **AT_REST}, "the sky is asked again ten seconds on"


async def test_advance_on_a_clock_that_stands_still_is_refused_due_first_naming_what_is_due():
    h = await loaded(looker([]), clock=STILL, net="looker")
    lines = await h.send("advance", {"by": 20})
    assert methods(lines) == ["error"] and code(lines) == "due_first"
    message = error(lines)["message"]
    assert "'Look'" in message and "'looker'" in message and at(10) in message, message
    lines = await h.send("advance", {"to": at(10)})
    assert result(lines) == {"now": at(10), **AT_REST}, "to the due time exactly"
    assert lines[0]["params"]["next_due"] == at(20), "the look after the advance asked it again"
    lines = await h.send("advance", {"by": 11})
    assert code(lines) == "due_first", "past the time it is next asked"
    assert at(20) in error(lines)["message"]
    assert result(await h.send("advance", {"by": 1})) == {"now": at(11), **AT_REST}
    assert result(await h.send("advance")) == {"now": at(21), **AT_REST}, "asked again at every look"


async def test_advance_passes_the_recheck_of_a_transition_switched_off():
    h = await loaded(looker([]), clock=STILL, net="looker")
    await h.send("switch_off", {"transition": "Look"}, land=False)
    lines = await h.send("advance", {"by": 60})
    assert result(lines) == {"now": at(60), **AT_REST}
    assert lines[0]["params"].get("next_due") is None, "one switched off is not asked again"
    await h.send("switch_on", {"transition": "Look"}, land=False)
    assert code(await h.send("advance", {"by": 60})) == "due_first", "asked as it is switched on, due ten seconds on"


async def test_advance_on_a_clock_that_moves_passes_what_is_due():
    h = await loaded(looker([]), clock={"kind": "simulated", "start": AT_NINE, "rate": 1}, real_time=ManualTime(NINE),
                     net="looker")
    assert result(await h.send("advance", {"by": 60})) == {"now": at(60), **AT_REST}


# --- E4: set_clock_rate --------------------------------------------------------------------------


async def test_set_clock_rate_answers_the_reading_and_the_rate_after_telling_them():
    source = ManualTime(NINE)
    h = await loaded(chain, clock={"kind": "simulated", "start": AT_NINE, "rate": 1}, real_time=source)
    source.move_on(timedelta(seconds=10))
    lines = await h.send("set_clock_rate", {"rate": 60})
    assert lines == [
        note("clock", 0, now=at(10), rate=60),
        {"id": "2", "result": {"now": at(10), "rate": 60, **AT_REST}},
    ]
    source.move_on(timedelta(seconds=1))
    assert await clock_of(h) == {"kind": "simulated", "now": at(70), "rate": 60}


@pytest.mark.parametrize("params", [{}, {"rate": -1}, {"rate": True}, {"rate": "1"}, {"rate": math.inf}])
async def test_set_clock_rate_refuses_a_rate_that_is_no_finite_number_zero_or_more(params):
    h = await loaded(chain, clock=STILL)
    lines = await h.send("set_clock_rate", params)
    assert methods(lines) == ["error"] and code(lines) == "invalid_params"
    assert await clock_of(h) == {"kind": "simulated", "now": AT_NINE, "rate": 0}


# --- E3, E4: a real clock is moved by nobody ---------------------------------------------------------


@pytest.mark.parametrize("method, params", [
    ("advance", {"by": 1}), ("advance", {"to": "2026-12-12T09:01:00Z"}), ("advance", {}),
    ("advance", {"by": -1}), ("advance", {"to": "2026-12-12T08:00:00Z"}), ("set_clock_rate", {"rate": 1}),
    ("set_clock_rate", {"rate": -1}), ("set_clock_rate", {"rate": math.inf}),
], ids=["by", "to", "neither", "a negative length", "before the reading", "a rate", "a negative rate",
        "an infinite rate"])
async def test_a_real_clock_is_refused_clock_not_simulated(method, params):
    h = await loaded(chain, real_time=ManualTime(NINE))
    lines = await h.send(method, params)
    assert methods(lines) == ["error"] and code(lines) == "clock_not_simulated"


async def test_an_instant_before_1970_is_no_instant_the_wire_takes():
    h = await loaded(chain, real_time=ManualTime(NINE))
    lines = await h.send("advance", {"to": "1969-12-31T23:59:59.999Z"})
    assert code(lines) == "invalid_params", "refused as it is read, before the clock is looked at"
    assert "1970" in error(lines)["message"]


# --- E5: the clock notification ----------------------------------------------------------------------


async def test_the_clock_notification_tells_running_and_the_stamp_as_every_notification_does():
    h = await loaded(watcher, clock=STILL, net="watcher")
    await h.send("start")
    lines = await h.send("advance", {"by": 5})
    assert lines[0] == note("clock", h.owner.marking_stamp, True, now=at(5), rate=0)
    assert lines[1] == {"id": "3", "result": {"now": at(5), "running": True, "running_stamp": 1}}


# --- E6: the loaded net's clock, no address ----------------------------------------------------------


@pytest.mark.parametrize("method, params", [("advance", {"by": 1}), ("set_clock_rate", {"rate": 1})])
@pytest.mark.parametrize("address", [{"path": [{"place": "Level"}]}, {"nested_id": "1"}])
async def test_the_clock_is_moved_through_the_loaded_net_with_no_address(method, params, address):
    h = await loaded(levels, clock=STILL, net="levels")
    lines = await h.send(method, {**params, **address})
    assert code(lines) == "invalid_params"
    assert "no path or nested_id" in error(lines)["message"]


# --- the instants a runner tells of a net are on its clock ---------------------------------------


async def test_the_instants_told_of_a_net_are_read_from_its_clock():
    h = await loaded(watcher, clock=STILL, net="watcher")
    lines = await h.send("start")
    [launched] = [line for line in lines if line.get("method") == "launched"]
    [idle] = [line for line in lines if line.get("method") == "idle"]
    assert launched["params"]["launched_at"] == idle["params"]["idle_since"] == AT_NINE
    assert result(await h.send("get_state"))["progress"]["last_progress_at"] == AT_NINE
    [entry] = result(await h.send("get_log"))["entries"]
    assert entry["started_at"] == AT_NINE
    await h.send("advance", {"by": 3})
    lines = await h.send("inject", {"place": "Input", "token": 5})
    [launched] = [line for line in lines if line.get("method") == "launched"]
    [idle] = [line for line in lines if line.get("method") == "idle"]
    assert launched["params"]["launched_at"] == idle["params"]["idle_since"] == at(3)
    assert result(await h.send("get_state"))["progress"]["last_progress_at"] == at(3)


async def test_an_instant_is_read_when_it_is_told_so_a_landing_after_an_advance_is_at_the_new_reading():
    gate = asyncio.Event()

    async def slow(x: int) -> int:
        await gate.wait()
        return x

    @petri_net(name="slow", mode="24/7")
    def factory():
        return NetOperations.build([
            Place("Input", int, [1], port=True), Place("Output", int),
            Transition("Slow", slow, inputs=[Arcs.take("x", "Input")], outputs=[Arcs.output("y", "Output")]),
        ])

    h = await loaded(factory, clock=STILL, net="slow")
    lines = await h.send("start", land=False)
    assert [line["params"]["launched_at"] for line in lines if line.get("method") == "launched"] == [AT_NINE]
    gate.set()  # the transition function returns; its landing is the next input the owner handles
    assert methods(await h.send("advance", {"by": 3}, land=False)) == ["clock", "result"]
    lines = await h.land()
    assert methods(lines)[0] == "landed"
    [idle] = [line for line in lines if line.get("method") == "idle"]
    assert idle["params"]["idle_since"] == at(3)
    assert result(await h.send("get_state"))["progress"]["last_progress_at"] == at(3)
    [entry] = result(await h.send("get_log"))["entries"]
    assert entry["started_at"] == AT_NINE, "the launch's own instant"


async def test_an_instant_is_written_with_three_digits_of_milliseconds_and_z():
    h = await loaded(chain, clock={"kind": "simulated", "start": "2026-12-12T09:00:00Z"})
    assert ISO.fullmatch((await clock_of(h))["now"])
    assert result(await h.send("advance", {"by": 0.0004})) == {"now": AT_NINE, **AT_REST}, "a reading is taken down"
    assert result(await h.send("advance", {"by": 0.0006})) == {"now": at(0.001), **AT_REST}


async def test_a_failed_firings_duration_is_real_time_read_from_the_clocks_source():
    """The clock stands still; real time, on the source, passes while the transition function runs."""
    source = ManualTime(NINE)
    entered, release = threading.Event(), threading.Event()

    def explode(x: int) -> int:
        entered.set()
        assert release.wait(5)
        raise ValueError("cracked")

    @petri_net(name="cracks")
    def cracks():
        return NetOperations.build([
            Place("In", int, [1]), Place("Out", int),
            Transition("Explode", explode, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        ])

    h = await loaded(cracks, clock=STILL, real_time=source, net="cracks")
    await h.send("fire", land=False)
    assert await asyncio.to_thread(entered.wait, 5)
    source.move_on(timedelta(milliseconds=1500))
    release.set()
    lines = await h.land()
    assert "failed" in methods(lines)
    [entry] = result(await h.send("get_log"))["entries"]
    assert (entry["outcome"], entry["started_at"], entry["duration_ms"]) == ("failed", AT_NINE, 1500.0)
