"""A run's round first lands what has returned and fails what is out of time in every net of
its tree, as any call that lands does (rules/firing.md 2): so a run on a net inside another
fails a firing between tries in the net around once its deadline has passed
(rules/time.md 17), or its wait has failed (rules/time.md 23). It launches no try there.
Where that firing holds the run's net, which then launches nothing, the run wakes at the
deadline, fails it, and goes on (rules/nets-inside-nets.md 20).

No test waits by time: the clocks stand still or read a source moved by hand."""

import asyncio
from typing import Any

import pytest

from petritype import runtime
from petritype import (
    Arcs, Clock, DeadlinePassedError, ExecutionMode, Failed, Firing, Net, NetOperations, Place, RunContext, Runner, Timings,
    Transition, TransitionFailedError,
)
from petritype.core.net_components import NetParams
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import (
    BEFORE, HOLDS, JOBS, MINUTE, MODES, NINE, City, fired, jobs, looks, running,
)
from tests.test_a_wait_that_failed_at_a_parameter_ends_its_firing_whatever_call_comes_next import declined, till


def tries_made(net: Net) -> list[int]:
    return [each.try_number for each in NetOperations.firings_between_tries(net)]


@MODES
@pytest.mark.parametrize("rate", [0, 1], ids=["advanced", "moving"])
@pytest.mark.parametrize("deep", [False, True], ids=["the net held", "a net inside it"])
@pytest.mark.parametrize("holds", HOLDS)
def test_one_that_holds_the_runs_net_is_failed_at_its_deadline_and_the_run_goes_on(
    holds: str, deep: bool, rate: float, mode: ExecutionMode,
):
    """``Move``'s next try is due an hour on, its deadline a minute on. No other call lands."""
    async def go() -> None:
        city = City(holds, deep=deep, rate=rate, inline=True, declines=True, tries=2,
                    wait_between_tries=Timings.after(60 * MINUTE), net_time_deadline=Timings.after(MINUTE))
        run = running(city.ran, mode)
        [move] = await city.held(run)
        assert move.between_tries and city.done() == BEFORE and not run.done()
        if rate:
            city.source.move_on(MINUTE)
        else:
            NetOperations.advance(city.net, by=MINUTE)
        summary = await asyncio.wait_for(run, 5)
        assert move.outcome is not None and move.outcome.kind == "deadline_passed"
        assert summary.quiesced and city.done() == JOBS
        assert (summary.counts.landed, summary.counts.failed) == (JOBS, 0), "a failure around is none of the run's"

    asyncio.run(go())


def around(inner: Net, **charge: Any) -> Net:
    """The ``till`` of ``Charge``, declined, which waits a minute between its tries, with
    ``inner``, exposed, in its ``Bay``, and ``Lock``, which reads that token and is declined
    likewise, in time a second longer."""
    net = till()
    transitions = [
        Transition("Charge", declined, inputs=[Arcs.take("x", "Orders")], inline=True, tries=3,
                   wait_between_tries=net.transition_named("Charge").wait_between_tries, **charge),
        Transition("Lock", lambda bay, x: declined(x), inputs=[Arcs.read("bay", "Bay"), Arcs.take("x", "Boards")],
                   inline=True, tries=2, wait_between_tries=Timings.after(60 * MINUTE),
                   net_time_deadline=Timings.after(MINUTE)),
    ]
    return NetOperations.build([
        Place("Orders", int, [7]), Place("Boards", int, [1]), *transitions,
        Place("Bay", Net, [inner], nested=True, stepping="passive"),
    ], params={"pause": 60.0}, clock=Clock.simulated(NINE), record_events=True, exposed=True)


async def ran(inner: Net, mode: ExecutionMode) -> None:
    summary = await asyncio.wait_for(Runner.run(RunContext(net=inner, mode=mode)), 5)
    assert summary.quiesced and len(inner.place("Done").tokens) == JOBS


@MODES
@pytest.mark.parametrize("why", ["its deadline has passed", "its wait has failed"])
def test_one_that_holds_nothing_is_failed_by_the_runs_first_round(why: str, mode: ExecutionMode):
    async def go() -> None:
        inner = NetOperations.build(jobs())
        late = why == "its deadline has passed"
        net = around(inner, **({"net_time_deadline": Timings.after(MINUTE / 2)} if late else {}))
        charge = await fired(net, "Charge")
        assert charge.between_tries
        if late:
            NetOperations.advance(net, by=MINUTE / 2)
        else:
            NetParams.set(net, "pause", -1.0)
        net.drain_events()
        await ran(inner, mode)
        assert charge.outcome is not None and charge.outcome.kind == ("deadline_passed" if late else "net_function")
        assert [event.kind for event in net.drain_events() if isinstance(event, Failed)] == [charge.outcome.kind]

    asyncio.run(go())


@MODES
def test_the_run_launches_no_try_around_it(mode: ExecutionMode):
    """One due, in time, waits for a call that launches there."""
    async def go() -> None:
        inner = NetOperations.build(jobs())
        net = around(inner)
        charge = await fired(net, "Charge")
        NetOperations.advance(net, by=MINUTE)
        await ran(inner, mode)
        assert charge.between_tries and tries_made(net) == [1]
        await NetOperations.catch_up(net)
        assert tries_made(net) == [2]

    asyncio.run(go())


@MODES
def test_one_in_the_runs_own_net_ends_the_run_before_it_launches_anything(mode: ExecutionMode):
    """As before: a failure in a net the run lands in ends it (rules/firing.md 4)."""
    async def go() -> None:
        inner = NetOperations.build([
            *jobs(), Place("Orders", int, [7]),
            Transition("Charge", declined, inputs=[Arcs.take("x", "Orders")], inline=True, tries=2,
                       wait_between_tries=Timings.after(60 * MINUTE), net_time_deadline=Timings.after(MINUTE)),
        ], exposed=True)
        net = around(inner)
        await fired(inner, "Charge")
        NetOperations.advance(net, by=MINUTE)
        with pytest.raises(TransitionFailedError) as raised:
            await Runner.run(RunContext(net=inner, mode=mode))
        assert isinstance(raised.value.__cause__, DeadlinePassedError)
        assert len(inner.place("Done").tokens) == 0

    asyncio.run(go())


@MODES
def test_what_waits_in_a_net_that_one_held_ends_in_the_same_round(mode: ExecutionMode):
    """``Lock`` holds the net beside the run's, in which ``Charge`` is out of time too."""
    async def go() -> None:
        beside = around(NetOperations.build(jobs(1)), net_time_deadline=Timings.after(MINUTE))
        inner = NetOperations.build(jobs())
        net = NetOperations.build([
            Place("Bay", Net, [beside], nested=True, stepping="passive"), Place("Boards", int, [1]),
            around(NetOperations.build(jobs(1))).transition_named("Lock"),
            Place("Run", Net, [inner], nested=True, stepping="passive"),
        ], clock=Clock.simulated(NINE), exposed=True)
        charge: Firing = await fired(beside, "Charge")
        lock = await fired(net, "Lock")
        NetOperations.advance(net, by=MINUTE)
        await ran(inner, mode)
        for each in (lock, charge):
            assert each.outcome is not None and each.outcome.kind == "deadline_passed", each.transition

    asyncio.run(go())


@MODES
def test_a_run_in_a_net_held_by_one_in_time_waits_on(mode: ExecutionMode):
    async def go() -> None:
        inner = NetOperations.build(jobs())
        net = around(inner)
        lock_later = asyncio.ensure_future(Runner.run(RunContext(net=inner, mode=mode)))
        await asyncio.sleep(0)
        lock = await fired(net, "Lock")
        await looks()
        assert not lock_later.done()
        NetOperations.advance(net, by=MINUTE / 2)
        await looks()
        assert not lock_later.done() and lock.between_tries
        NetOperations.advance(net, by=MINUTE / 2)
        assert (await asyncio.wait_for(lock_later, 5)).quiesced
        assert lock.outcome is not None and lock.outcome.kind == "deadline_passed"

    asyncio.run(go())


@MODES
def test_one_out_of_time_in_a_net_held_too_fails_once_that_is_let_go(mode: ExecutionMode, monkeypatch):
    """``Lock`` holds the run's net, and ``Move``, reserved, the net ``Lock`` is in: past its
    deadline ``Lock`` stays till ``Move`` ends, and the run looks once and waits on."""
    async def go() -> None:
        inner = NetOperations.build(jobs())
        middle = around(inner)
        net = NetOperations.build([
            Place("Middles", Net, [middle], nested=True, stepping="passive"),
            Transition("Move", lambda middle: None, inputs=[Arcs.read("middle", "Middles")], waits_for_launch=True,
                       inline=True),
        ], clock=Clock.simulated(NINE), exposed=True)
        run = running(inner, mode)
        await asyncio.sleep(0)
        lock = await fired(middle, "Lock")
        await fired(net, "Move")
        await looks()
        rounds: list[RunContext] = []
        fail_around = runtime._fail_around
        monkeypatch.setattr(runtime, "_fail_around", lambda ctx: rounds.append(ctx) or fail_around(ctx))
        NetOperations.advance(net, by=MINUTE)
        await looks()
        assert lock.between_tries and not run.done() and len(rounds) == 1
        await NetOperations.cancel(net, "Move")
        assert (await asyncio.wait_for(run, 5)).quiesced and len(inner.place("Done").tokens) == JOBS
        assert lock.outcome is not None and lock.outcome.kind == "deadline_passed"

    asyncio.run(go())
