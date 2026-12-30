"""A run given an instant to run until does what is due by then before it ends, on a
clock that stands still and on one that moves alike (rules/time.md 20, 21). On a
clock that stands still it moves the clock to each due instant up to ``until``; on one
that moves, the round in which the clock reads ``until`` goes as a round at any wake
does, landing, launching the tries due, failing what is out of time and firing what
can, and the run then ends. So a firing between tries whose net-time deadline ``until``
reaches fails, a try due by ``until`` launches, a timed transition due at ``until``
fires, and a transition function past its real-time limit fails, whichever clock, in
the net run, in a subnet and in a net held in a passive place. The protocol runner's
``start`` with ``until`` does the same (PROTOCOL.md §6.3). No test sleeps or polls:
clocks stand still or read a source moved by hand, moved once a run waits on it, and
transition functions wait on gates."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest
from pydantic import PrivateAttr

from petritype import (
    Arcs, Clock, Counts, DeadlinePassedError, ExecutionMode, Guards, Landed, ManualTime, Net, NetOperations, Place,
    RunContext, Runner, SubnetPlace, TimedOutError, Timings, Transition, TransitionFailedError, petri_net,
)
from petritype.core.net_components import NestedNets
from tests.test_runner_owner import Harness, result
from tests.test_the_wire_tells_the_clock import AT_NINE, STILL, at
from tests.test_the_wire_tells_what_a_net_waits_for import without_why

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]
WHERE = ["its own net", "a subnet", "a passive place"]
# ``until`` at the instant due, and past it, the source of a clock that moves jumping over both.
UNTIL = {"at it": 10, "past it": 15}


class Declined(Exception):
    """The card was declined."""


def declined_once():
    """``Charge``'s function: declines the first order it is handed, then charges."""
    calls: list[int] = []

    def charge(order: int) -> int:
        calls.append(order)
        if len(calls) == 1:
            raise Declined("declined")
        return order

    return charge


def till(wait: datetime.timedelta, **charge: Any) -> Net:
    """``Till``: ``Charge`` takes the order from ``Orders`` and puts it in ``Paid``,
    inline, two tries ``wait`` apart, declaring ``charge`` besides; its first try fails."""
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Charge", declined_once(), inputs=[Arcs.take("order", "Orders")],
                   outputs=[Arcs.output("paid", "Paid")], inline=True, tries=2,
                   wait_between_tries=Timings.after(wait), **charge),
    ], exposed=True)


def placed(inner: Net, where: str, clock: Clock) -> Net:
    """The net a run goes through: ``inner`` itself on ``clock``, or a net on ``clock``
    holding it in a subnet place its step enters or in a passive place of nets."""
    if where == "its own net":
        NetOperations.set_clock(inner, clock)
        return inner
    if where == "a subnet":
        return NetOperations.build([SubnetPlace("Till", inner)], clock=clock, exposed=True)
    return NetOperations.build([Place("Tills", Net, [inner], nested=True, stepping="passive")], clock=clock,
                               exposed=True)


class Listened(ManualTime):
    """A source of real time moved by hand that says when a wait first listens on it:
    a run beside the test that sleeps until the clock, or its source, reads an instant."""

    _heard: threading.Event = PrivateAttr(default_factory=threading.Event)

    def _listen(self, wake: Any) -> None:
        super()._listen(wake)
        self._heard.set()

    async def until_heard(self) -> None:
        """Wait until a wait listens on the source."""
        assert await asyncio.to_thread(self._heard.wait, 5), "nothing waited on the source"


def clock_of(moving: bool, source: ManualTime) -> Clock:
    return Clock.simulated(NINE, rate=1 if moving else 0, source=source)


async def run_until(outer: Net, mode: ExecutionMode, source: Listened, moving: bool, seconds: int) -> Any:
    """A run until ``seconds`` past nine: on a clock that stands still it moves the clock
    itself; on one that moves it sleeps, and once it does the source jumps to ``until``."""
    until = NINE + seconds * SECOND
    if not moving:
        return await Runner.run(RunContext(outer, mode=mode), until=until)
    run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode), until=until))
    await source.until_heard()
    assert not run.done(), "the run sleeps for what is due"
    source.move_on(seconds * SECOND)
    return await asyncio.wait_for(run, 5)


def tokens(net: Net, place: str) -> list:
    return list(net.place(place).tokens)


# --- the library's run ------------------------------------------------------------------------------------


@pytest.mark.parametrize("until", list(UNTIL))
@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_until_the_deadline_of_a_firing_between_tries_fails_the_firing_on_either_clock(
    mode: ExecutionMode, moving: bool, where: str, until: str,
):
    """Its deadline 10 seconds on, its next try 20: a run until the deadline, or past it,
    fails the firing as past its deadline and ends with that failure, where a run on a
    clock that moves ended at ``until`` saying it waits for the clock, or that the net
    quiesced, the firing left between tries."""
    source = Listened(NINE)
    inner = till(20 * SECOND, net_time_deadline=Timings.after(10 * SECOND))
    outer = placed(inner, where, clock_of(moving, source))

    async def go() -> None:
        firing = await NetOperations.fire(inner, "Charge")
        assert firing is not None and firing.between_tries
        with pytest.raises(TransitionFailedError) as failed:
            await run_until(outer, mode, source, moving, UNTIL[until])
        assert firing.outcome is not None and firing.outcome.kind == "deadline_passed"
        assert isinstance(failed.value.__cause__, DeadlinePassedError)
        assert tokens(inner, "Orders") == [7] and tokens(inner, "Paid") == [], "what it took is back"

    asyncio.run(go())


@pytest.mark.parametrize("until", list(UNTIL))
@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_until_a_try_is_due_launches_and_lands_the_try_on_either_clock(
    mode: ExecutionMode, moving: bool, where: str, until: str,
):
    """Its next try 10 seconds on: a run until then, or past it, launches it, and it
    lands, where a run on a clock that moves ended saying the net quiesced, the firing
    left between tries with its try due."""
    source = Listened(NINE)
    inner = till(10 * SECOND)
    outer = placed(inner, where, clock_of(moving, source))

    async def go() -> None:
        firing = await NetOperations.fire(inner, "Charge")
        assert firing is not None and firing.between_tries
        summary = await run_until(outer, mode, source, moving, UNTIL[until])
        assert firing.outcome is not None and firing.outcome.landed and firing.try_number == 2
        assert tokens(inner, "Paid") == [7] and tokens(inner, "Orders") == []
        assert (summary.quiesced, summary.waiting) == (True, None)
        assert (summary.counts.launched, summary.counts.landed) == (0, 1), "a try is no new launch"
        assert NetOperations.now(outer) == NINE + UNTIL[until] * SECOND

    asyncio.run(go())


def pinging(clock: Optional[Clock] = None) -> Net:
    """``Ping``, every 10 seconds, takes its one token and puts it back, inline."""
    return NetOperations.build([
        Place("P", int, [1]),
        Transition("Ping", lambda x: x, inputs=[Arcs.take("x", "P")], outputs=[Arcs.output("y", "P")], inline=True,
                   timing=Timings.every(10 * SECOND)),
    ], exposed=True, **({} if clock is None else {"clock": clock}))


@pytest.mark.parametrize("until", list(UNTIL))
@pytest.mark.parametrize("where", ["its own net", "a subnet"])
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_a_run_until_a_timed_transition_is_due_fires_it_on_either_clock(
    mode: ExecutionMode, moving: bool, where: str, until: str,
):
    """``Ping`` due 10 seconds on: a run until then, or past it, fires it once, where a
    run on a clock that moves ended without firing it."""
    source = Listened(NINE)
    clock = clock_of(moving, source)
    inner = pinging()
    outer = placed(inner, where, clock)

    async def go() -> None:
        summary = await run_until(outer, mode, source, moving, UNTIL[until])
        assert summary.counts.launched == 1 and summary.counts.landed == 1
        assert NetOperations.next_due(outer) == NINE + 20 * SECOND, "fired at 10 seconds, due again at 20"

    asyncio.run(go())


@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_a_transition_function_past_its_real_time_limit_when_until_is_reached_fails_on_either_clock(
    mode: ExecutionMode, moving: bool, where: str,
):
    """``Slow`` runs on a thread past its real-time limit of 5 seconds, real time moved
    20 seconds and past ``until``, 10 seconds on: the run fails it as timed out on
    either clock (it did so before as well)."""
    source = Listened(NINE)
    gate, entered = threading.Event(), threading.Event()

    def slow(x: int) -> int:
        entered.set()
        assert gate.wait(5), "the test never opened the gate"
        return x

    inner = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Slow", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], real_time_limit=5.0),
    ], exposed=True)
    outer = placed(inner, where, clock_of(moving, source))

    async def go() -> None:
        if where == "a passive place":
            assert await NetOperations.fire(inner, "Slow") is not None
        run = asyncio.ensure_future(Runner.run(RunContext(outer, mode=mode), until=NINE + 10 * SECOND))
        assert await asyncio.to_thread(entered.wait, 5)
        await source.until_heard()  # the run waits for ``Slow``, by its real-time limit at the latest
        assert not run.done()
        source.move_on(20 * SECOND)
        try:
            with pytest.raises(TransitionFailedError) as failed:
                await asyncio.wait_for(run, 5)
        finally:
            gate.set()
        assert isinstance(failed.value.__cause__, TimedOutError)
        assert tokens(inner, "In") == [1] and tokens(inner, "Out") == []

    asyncio.run(go())


# --- the protocol runner's start, through the owner ------------------------------------------------------


MOVING = {"kind": "simulated", "start": AT_NINE, "rate": 1}


def runner_nets():
    """``cadence``: ``Tick`` every 10 seconds; ``retry``: ``Charge`` whose first try fails,
    its next 10 seconds on; ``late``: the same, its next try 20 seconds on and its
    deadline 10 seconds on."""

    @petri_net(name="cadence")
    def cadence() -> Net:
        return NetOperations.build([
            Place("In", int, [1]),
            Transition("Tick", lambda x: x, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "In")],
                       inline=True, timing=Timings.every(10 * SECOND)),
        ])

    @petri_net(name="retry")
    def retry() -> Net:
        return till(10 * SECOND)

    @petri_net(name="late")
    def late() -> Net:
        return till(20 * SECOND, net_time_deadline=Timings.after(10 * SECOND))

    return cadence, retry, late


def told(lines: list[dict]) -> list[str]:
    return [line["method"] for line in lines if line.get("method") in (
        "launched", "try_launched", "landed", "failed", "execution_stopped")]


async def started_until(net: str, moving: bool, seconds: int, fire: bool) -> tuple[list[str], list[dict]]:
    """``net`` loaded, ``Charge`` fired by name first where ``fire``, and started until
    ``seconds`` past nine: on a clock that stands still the run moves it; on one that
    moves the source jumps to ``until`` and the runner's wake is followed. What was
    told, and the ``execution_stopped`` notes."""
    source = ManualTime(NINE)
    h = Harness(*runner_nets(), real_time=source)
    load = {"net": net, "params": {}, "threads": 4, "clock": MOVING if moving else STILL}
    assert "result" in (await h.send("load", load))[-1]
    lines: list[dict] = []
    if fire:
        lines += await h.send("fire", {"transition": "Charge"}, land=not moving)
    lines += await h.send("start", {"until": at(seconds)}, land=not moving)
    if moving:
        assert "execution_stopped" not in told(lines) and len(h.pending) == 1, "one timer: the run waits for the clock"
        source.move_on(seconds * SECOND)
        lines += await h.land()
        assert not h.pending, "a run stopped sets no timer"
    stopped = [line["params"] for line in lines if line.get("method") == "execution_stopped"]
    return told(lines), stopped


@pytest.mark.asyncio
@pytest.mark.parametrize("until", list(UNTIL))
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
async def test_a_started_net_fires_a_timed_transition_due_by_until_then_stops_on_either_clock(moving: bool, until: str):
    """``Tick`` due 10 seconds on: a run started until then, or past it, fires it, then
    stops ``until_reached``, where one on a clock that moves stopped without firing."""
    lines, stopped = await started_until("cadence", moving, UNTIL[until], fire=False)
    assert lines == ["launched", "landed", "execution_stopped"]
    assert [note["reason"] for note in stopped] == ["until_reached"]


@pytest.mark.asyncio
@pytest.mark.parametrize("until", list(UNTIL))
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
async def test_a_started_net_launches_a_try_due_by_until_then_stops_on_either_clock(moving: bool, until: str):
    lines, stopped = await started_until("retry", moving, UNTIL[until], fire=True)
    assert lines == ["launched", "try_launched", "landed", "execution_stopped"]
    assert [note["reason"] for note in stopped] == ["until_reached"]


@pytest.mark.asyncio
@pytest.mark.parametrize("until", list(UNTIL))
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
async def test_a_started_net_fails_a_firing_between_tries_whose_deadline_until_reaches_on_either_clock(
    moving: bool, until: str,
):
    lines, stopped = await started_until("late", moving, UNTIL[until], fire=True)
    assert lines == ["launched", "failed", "execution_stopped"]
    assert [(note["reason"], note["error_type"]) for note in stopped] == [("transition_failed", "DeadlinePassedError")]



@pytest.mark.asyncio
async def test_a_started_net_whose_turn_crosses_until_launches_nothing_more_and_stops():
    """The run's own ``Work``, on a thread, is still running when the clock passes
    ``until``: it lands, and the run launches nothing more and stops,
    ``until_reached``, naming nothing, since no ``Work`` is timed."""
    source = ManualTime(NINE)
    gate, begun = threading.Event(), threading.Event()

    def work(x: int) -> int:
        begun.set()
        assert gate.wait(5), "the test never opened the gate"
        return x

    @petri_net(name="works")
    def works() -> Net:
        return NetOperations.build([
            Place("In", int, [1, 2, 3]), Place("Out", int),
            Transition("Work", work, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                       real_time_limit=600),
        ])

    h = Harness(works, real_time=source)
    assert "result" in (await h.send("load", {"net": "works", "params": {}, "threads": 4, "clock": MOVING}))[-1]
    lines = await h.send("start", {"until": at(5)}, land=False)
    assert told(lines) == ["launched"]
    assert await asyncio.to_thread(begun.wait, 5)
    source.move_on(10 * SECOND)
    gate.set()
    lines = await h.land()
    assert told(lines) == ["landed", "execution_stopped"]
    assert without_why(lines[-1]["params"]) == {"reason": "until_reached", "marking_stamp": 2, "running": False, "running_stamp": 2}
    assert not h.pending
    places = result(await h.send("get_state"))["marking"]["places"]
    assert (places["In"]["count"], places["Out"]["count"]) == (2, 1)


# --- the round that begins at until is the last, whenever the clock came to it ----------------------------


def nudged(what: str, moving: bool, source: ManualTime, how: str = "as it fires", nudges: Any = (1,)) -> Net:
    """What moves the clock's source on to ``until``, 10 seconds on, once, for a token
    of ``Nudges``, which holds ``nudges``: ``Nudge``, inline and untimed, as it fires, or
    ``Glance``'s guard as a choice asks it, which never lets ``Glance`` fire; beside it
    what is due at ``until``: ``Ring``, timed after 10 seconds, or ``Charge``, whose
    first try fails, with its next try due then, or its deadline then and its next try
    20 seconds on."""
    moved: list[int] = []

    def nudge(x: int) -> int:
        if not moved:
            moved.append(1)
            source.move_on(10 * SECOND)
        return x

    def glance(x: int) -> bool:
        nudge(x)
        return False

    nodes: list[Any] = []
    if what == "a timed transition":
        nodes += [
            Place("Bells", int, [1]), Place("Rung", int),
            Transition("Ring", lambda x: x, inline=True, inputs=[Arcs.take("x", "Bells")],
                       outputs=[Arcs.output("y", "Rung")], timing=Timings.after(10 * SECOND)),
        ]
    nodes += [Place("Nudges", int, list(nudges)), Place("Nudged", int), Transition(
        "Nudge" if how == "as it fires" else "Glance", nudge, inline=True, inputs=[Arcs.take("x", "Nudges")],
        outputs=[Arcs.output("y", "Nudged")], **({} if how == "as it fires" else {"guard": Guards.function(glance)}),
    )]
    if what == "a timed transition":
        pass
    else:
        wait, deadline = (10, {}) if what == "a try" else (20, {"net_time_deadline": Timings.after(10 * SECOND)})
        nodes += [
            Place("Orders", int, [7]), Place("Paid", int),
            Transition("Charge", declined_once(), inputs=[Arcs.take("order", "Orders")],
                       outputs=[Arcs.output("paid", "Paid")], inline=True, tries=2,
                       wait_between_tries=Timings.after(wait * SECOND), **deadline),
        ]
    return NetOperations.build(nodes, exposed=True, clock=clock_of(moving, source))


@pytest.mark.parametrize("how", ["as it fires", "as a guard is asked"])
@pytest.mark.parametrize("what", ["a timed transition", "a try", "a deadline"])
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
@pytest.mark.parametrize("mode", MODES)
def test_what_is_due_at_until_is_done_when_the_clock_passes_until_during_a_round(
    mode: ExecutionMode, moving: bool, what: str, how: str,
):
    """On a clock that moves, ``Nudge`` as it fires, or ``Glance``'s guard as it is
    asked, moves the clock to ``until`` during the run's first round, which looked at
    nine: the round that begins then is the run's last, and does what is due at
    ``until``, as a run on a clock that stands still does, the source moving nothing
    there. Asked at the end of each round, the run ended with it undone where nothing
    landed after the clock moved."""
    source = ManualTime(NINE)
    net = nudged(what, moving, source, how, nudges=())
    fires = how == "as it fires"

    async def go() -> None:
        firing = None
        if what != "a timed transition":
            firing = await NetOperations.fire(net, "Charge")
            assert firing is not None and firing.between_tries
        NestedNets.put(net, "Nudges", [1])  # what moves the clock, in the run's first round
        run = Runner.run(RunContext(net, mode=mode), until=NINE + 10 * SECOND)
        if what == "a deadline":
            with pytest.raises(TransitionFailedError) as failed:
                await asyncio.wait_for(run, 5)
            assert isinstance(failed.value.__cause__, DeadlinePassedError)
            assert firing is not None and firing.outcome is not None and firing.outcome.kind == "deadline_passed"
            return
        summary = await asyncio.wait_for(run, 5)
        assert (summary.quiesced, summary.waiting) == (True, None)
        assert tokens(net, "Nudged") == ([1] if fires else [])
        if what == "a timed transition":
            assert tokens(net, "Rung") == [1] and summary.counts.launched == (2 if fires else 1)
        else:
            assert firing is not None and firing.outcome is not None and firing.outcome.landed
            assert tokens(net, "Paid") == [7] and firing.try_number == 2

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_that_finds_the_clock_already_past_until_makes_that_round(mode: ExecutionMode):
    """The clock reads 15 seconds past nine as the run starts until then: its first
    round is its last, and fires ``Ring``, due at 10 seconds."""
    source = ManualTime(NINE)
    net = nudged("a timed transition", True, source, nudges=())
    source.move_on(15 * SECOND)
    summary = asyncio.run(Runner.run(RunContext(net, mode=mode), until=NINE + 15 * SECOND))
    assert tokens(net, "Rung") == [1] and summary.counts.launched == 1
    assert (summary.quiesced, summary.waiting) == (True, None)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("case", ["two due at until", "one enables another"])
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
def test_the_run_makes_one_round_at_until_not_rounds_until_it_comes_to_rest(
    moving: bool, case: str, mode: ExecutionMode,
):
    """``Ring`` and ``Ding``, both due at ``until``, or ``Ring`` whose landing enables
    ``Bell``, untimed. On a clock that stands still the run goes on at ``until`` until
    at rest and fires both. On one that moves it makes the one round at ``until``, as
    the Rust library does, since rounds until rest would never end a net that can
    always fire: a sequential round fires one of two due, and what its landing enables
    waits for the next call; the run then names ``Ding``, due by its instant, and ends as
    a limit ends it where only ``Bell`` is left."""
    source = Listened(NINE)
    second = Transition(
        "Ding", lambda x: x, inline=True, inputs=[Arcs.take("x", "Dings")], outputs=[Arcs.output("y", "Rung")],
        timing=Timings.after(10 * SECOND),
    ) if case == "two due at until" else Transition(
        "Bell", lambda x: x, inline=True, inputs=[Arcs.take("x", "Rung")], outputs=[Arcs.output("y", "Bellowed")],
    )
    net = NetOperations.build([
        Place("Bells", int, [1]), Place("Dings", int, [2]), Place("Rung", int), Place("Bellowed", int),
        Transition("Ring", lambda x: x, inline=True, inputs=[Arcs.take("x", "Bells")],
                   outputs=[Arcs.output("y", "Rung")], timing=Timings.after(10 * SECOND)),
        second,
    ], exposed=True, clock=clock_of(moving, source))
    summary = asyncio.run(run_until(net, mode, source, moving, 10))
    both = not moving or (case == "two due at until" and mode is ExecutionMode.CONCURRENT)
    assert summary.counts.launched == (2 if both else 1)
    waiting = summary.waiting
    named = None if waiting is None else (waiting.kind, waiting.transition, waiting.at)
    assert (summary.quiesced, named) == (
        (True, None) if both else (False, ("clock", "Ding", NINE + 10 * SECOND) if case == "two due at until" else None)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
async def test_a_started_net_whose_turn_moves_the_clock_past_until_does_what_is_due_then_in_its_last_turn(
    moving: bool,
):
    """``Nudge``'s turn moves the clock to ``until``: the turn that begins then is the
    run's last, and fires ``Ring``, due at ``until``, as a run on a clock that stands
    still does. Stopped as the turn that crossed ``until`` ended, the run left it
    unfired."""
    source = ManualTime(NINE)

    @petri_net(name="nudged")
    def factory() -> Net:
        return nudged("a timed transition", moving, source)

    h = Harness(factory, real_time=source)
    clock = MOVING if moving else STILL
    assert "result" in (await h.send("load", {"net": "nudged", "params": {}, "threads": 4, "clock": clock}))[-1]
    lines = await h.send("start", {"until": at(10)})
    assert told(lines) == ["launched", "landed", "launched", "landed", "execution_stopped"]
    assert [line["params"]["reason"] for line in lines if line.get("method") == "execution_stopped"] == ["until_reached"]
    places = result(await h.send("get_state"))["marking"]["places"]
    assert (places["Nudged"]["count"], places["Rung"]["count"]) == (1, 1)


def test_a_concurrent_run_lands_what_is_in_flight_after_its_round_at_until_then_ends_at_rest():
    """``WorkA`` and ``WorkB``, on threads, fire in the run's first round, each held by a gate;
    the clock passes ``until`` meanwhile. The first returns and wakes the run: the round
    that begins then is its last, and lands it; the second, let go as the first lands,
    is waited for and lands before the run ends, which is then at rest, as on a clock
    that stands still. Before, the run ended as a limit ends it, the second still in
    flight, landed only as the run let go."""
    source = Listened(NINE)
    gates = {7: threading.Event(), 8: threading.Event()}
    begun = threading.Semaphore(0)

    def work(x: int) -> int:
        begun.release()
        assert gates[x].wait(5), "the test never opened the gate"
        return x

    net = NetOperations.build([
        Place("InA", int, [7]), Place("InB", int, [8]), Place("Out", int),
        Transition("WorkA", work, inputs=[Arcs.take("x", "InA")], outputs=[Arcs.output("y", "Out")],
                   real_time_limit=600),
        Transition("WorkB", work, inputs=[Arcs.take("x", "InB")], outputs=[Arcs.output("y", "Out")],
                   real_time_limit=600),
    ], clock=clock_of(True, source))

    def let_the_second_go(event: Any, _path: Any, _net: Any) -> None:
        if isinstance(event, Landed):
            gates[8].set()

    NetOperations.observe(net, let_the_second_go)

    async def go() -> Any:
        run = asyncio.ensure_future(
            Runner.run(RunContext(net, mode=ExecutionMode.CONCURRENT), until=NINE + 5 * SECOND),
        )
        for _ in range(2):
            assert await asyncio.to_thread(begun.acquire, True, 5)
        await source.until_heard()  # the run waits for the two, by their real-time limits at the latest
        source.move_on(10 * SECOND)
        gates[7].set()
        return await asyncio.wait_for(run, 5)

    summary = asyncio.run(go())
    assert tokens(net, "Out") == [7, 8] and summary.counts.landed == 2
    assert (summary.quiesced, summary.waiting) == (True, None)


def checked_order() -> Net:
    """``Till``: ``Check``, which waits for its launch, reads the order in ``Orders``,
    and ``Charge`` takes it into ``Paid``. Once ``Check`` is reserved, ``Charge`` is
    enabled and waits for a free token, and nothing more can launch until ``Check`` is
    launched from outside."""

    def check(order: int) -> None:
        return None

    def charge(order: int) -> int:
        return order

    return NetOperations.build([
        Place("Orders", int, [7]), Place("Paid", int),
        Transition("Check", check, inputs=[Arcs.read("order", "Orders")], inline=True, waits_for_launch=True),
        Transition("Charge", charge, inputs=[Arcs.take("order", "Orders")], outputs=[Arcs.output("paid", "Paid")],
                   inline=True),
    ], exposed=True)


@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("mode", MODES)
def test_a_run_until_an_instant_ends_at_rest_where_a_transition_waits_only_for_a_free_token(
    mode: ExecutionMode, where: str,
):
    """``Check`` is reserved and reads the order, so ``Charge`` waits for a free token
    and nothing more can launch: a run until the clock's reading ends at rest on either
    clock, waiting for ``Check``'s launch, the order where it was (``rules/time.md`` 20,
    21; ``rules/firing.md`` 4, 9; ``rules/enabling.md`` 8, 15). On a clock that moves the
    run counted ``Charge`` as able to launch and ended as a limit ends it."""

    async def go(moving: bool) -> Any:
        inner = checked_order()
        outer = placed(inner, where, clock_of(moving, ManualTime(NINE)))
        reserved = await NetOperations.fire(inner, "Check")
        assert reserved is not None and reserved.reserved
        summary = await Runner.run(RunContext(outer, mode=mode), until=NINE)
        assert tokens(inner, "Orders") == [7] and tokens(inner, "Paid") == [], "nothing launched"
        assert summary.counts == Counts()
        return summary

    still, moves = asyncio.run(go(False)), asyncio.run(go(True))
    assert still.quiesced is False and still.waiting is not None
    assert (still.waiting.kind, still.waiting.transition, still.waiting.firing) == ("launch", "Check", 1)
    assert (moves.quiesced, moves.waiting) == (still.quiesced, still.waiting)
