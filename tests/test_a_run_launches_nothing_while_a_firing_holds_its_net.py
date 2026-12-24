"""A run of a net inside another launches nothing while a firing around it holds that net,
with its token or at one of its ports, and goes on once it is let go
(rules/nets-inside-nets.md 5, 20). It wakes as the firing's function returns, which its own
round lands, or as another call ends the firing.

No test waits by time: a function waits at a gate, and the clocks read a source moved by
hand. A bound of 5 seconds is reached only by a run that never goes on."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ClockWaiting, ExecutionMode, Extend, Fire, Firing, FunctionStillRunningError,
    HeldWaiting, Landed, ManualTime, Net, NetOperations, PassOn, Place, Port, RunContext, Runner, RunSummary, SubnetPlace,
    Timings, Transition, WaitingHolder,
)
from petritype.runtime import _wait_for_a_change

NINE = datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
JOBS, BEFORE = 6, 3
BY_ITS_TOKEN = ["reads its token", "takes its token"]
HOLDS = [*BY_ITS_TOKEN, "holds its port"]
MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])


def jobs(count: int = JOBS) -> list[Any]:
    return [
        Place("Jobs", int, list(range(count))), Place("Done", int),
        Transition("Work", lambda job: job, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                   inline=True),
    ]


class City:
    """``City`` around ``depot``, whose ``Work`` does one job a firing. ``Move`` holds
    ``depot`` as ``holds`` says, its function at a gate, or ``inline``, or raising where it
    ``declines``, ``reserved`` till launched. ``inner``, where given, is a subnet of ``depot``, in which the run goes."""

    def __init__(
        self, holds: str, *nodes: Any, reserved: bool = False, inline: bool = False, uses_up: bool = False,
        deep: bool = False, moves: int = 1, rate: float = 0, declines: bool = False, **declared: Any,
    ) -> None:
        self.gate, self.source, self.ran = threading.Event(), ManualTime(NINE), NetOperations.build(
            [*(nodes or jobs()), Place("Door", int, [1], port=True)], exposed=True,
        )
        self.depot = NetOperations.build(
            [SubnetPlace("Yard", self.ran), Place("Door", int, [1], port=True)], exposed=True,
        ) if deep else self.ran
        self.begun, self.on_a_thread = threading.Semaphore(0), not (inline or reserved)
        takes = holds == "takes its token"
        passes = takes and not uses_up

        def move(depot: Any, move: int) -> Any:
            self.begun.release()
            if declines:
                raise ValueError("declined")
            assert inline or self.gate.wait(5), "the test never opened the gate"
            return PassOn(depot) if passes else None

        arc = Arcs.take("depot", "Depots") if takes else \
            Arcs.read("depot", Port("Depots", "Door") if holds == "holds its port" else "Depots")
        self.net = NetOperations.build([
            SubnetPlace("Depots", self.depot, stepping="passive") if holds == "holds its port"
            else Place("Depots", Net, [self.depot], nested=True, stepping="passive"),
            Place("Moves", int, [1] * moves),
            Transition("Move", move, inputs=[arc, Arcs.take("move", "Moves")], waits_for_launch=reserved, inline=inline,
                       outputs=[Arcs.output("out", "Depots", passes_on="depot")] if passes else [], **declared),
        ], exposed=True, clock=Clock.simulated(NINE, rate=rate, source=self.source))
        self.reached = asyncio.Event()
        NetOperations.observe(self.ran, self._hears)

    def _hears(self, event: Any, _path: Any, _net: Net) -> None:
        if isinstance(event, Landed) and self.done() == BEFORE:
            self.reached.set()

    def done(self) -> int:
        return len(self.ran.place("Done").tokens)

    async def held(self, run: "asyncio.Future[Any]", moves: int = 1) -> list[Firing]:
        """``Move`` launched, its function begun, or reserved, between two rounds of ``run``,
        once it has done ``BEFORE`` jobs."""
        await self.reached.wait()
        assert self.done() == BEFORE and not run.done()
        moving = [await fired(self.net, "Move") for _each in range(moves)]
        for _each in moving if self.on_a_thread else ():
            await asyncio.to_thread(self.begun.acquire)
        await looks()
        return moving


async def fired(net: Net, transition: str) -> Firing:
    firing = await NetOperations.fire(net, transition)
    assert firing is not None
    return firing


async def looks() -> None:
    """Turns enough of the loop for a run that would go on to do every job left."""
    for _turn in range(10 * JOBS):
        await asyncio.sleep(0)


def running(net: Net, mode: ExecutionMode, until: Optional[datetime.datetime] = None) -> "asyncio.Future[RunSummary]":
    return asyncio.ensure_future(Runner.run(RunContext(net=net, mode=mode), until=until))


@MODES
@pytest.mark.parametrize("deep", [False, True], ids=["the net held", "a net inside it"])
@pytest.mark.parametrize("lands", ["the run", "a wait on the net around"])
@pytest.mark.parametrize("holds", HOLDS)
def test_it_launches_nothing_until_the_firing_has_landed_and_then_goes_on(
    holds: str, lands: str, deep: bool, mode: ExecutionMode,
):
    async def go() -> None:
        city = City(holds, deep=deep)
        run = running(city.ran, mode)
        try:
            [move] = await city.held(run)
            assert city.done() == BEFORE and not run.done(), "it fires nothing in the held net"
            waiting = None if lands == "the run" else asyncio.ensure_future(NetOperations.wait(city.net, [move]))
            await looks()
        finally:
            city.gate.set()
        summary = await asyncio.wait_for(run, 5)
        assert move.outcome is not None and move.outcome.landed
        assert summary.quiesced and summary.counts.landed == city.done() == JOBS
        if waiting is not None:
            await waiting

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("ends", ["cancelled", "launched, inline"])
@pytest.mark.parametrize("holds", HOLDS)
def test_it_goes_on_once_another_call_ends_a_firing_reserved(holds: str, ends: str, mode: ExecutionMode):
    async def go() -> None:
        city = City(holds, reserved=True, inline=True)
        run = running(city.ran, mode)
        [move] = await city.held(run)
        assert move.reserved and city.done() == BEFORE and not run.done()
        await (NetOperations.cancel if ends == "cancelled" else NetOperations.launch)(city.net, "Move")
        assert (await asyncio.wait_for(run, 5)).quiesced and city.done() == JOBS

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("holds", BY_ITS_TOKEN)
def test_it_goes_on_in_a_net_whose_token_the_firing_used_up_or_let_go(holds: str, mode: ExecutionMode):
    """Used up, the token leaves its net in a tree of its own."""
    async def go() -> None:
        city = City(holds, reserved=True, inline=True, uses_up=True)
        run = running(city.ran, mode)
        await city.held(run)
        assert city.done() == BEFORE and not run.done()
        await NetOperations.launch(city.net, "Move")
        assert len(city.net.place("Depots").tokens) == (holds == "reads its token")
        assert (await asyncio.wait_for(run, 5)).quiesced and city.done() == JOBS

    asyncio.run(go())


@MODES
def test_it_waits_for_each_firing_that_holds_the_net(mode: ExecutionMode):
    async def go() -> None:
        city = City("reads its token", reserved=True, inline=True, moves=2, auto_concurrency=2)
        run = running(city.ran, mode)
        await city.held(run, 2)
        for left in (1, 0):
            assert city.done() == BEFORE and not run.done()
            await NetOperations.cancel(city.net, "Move")
            assert len(NetOperations.net_held_by(city.ran)) == left
            if left:
                await looks()
        assert (await asyncio.wait_for(run, 5)).quiesced and city.done() == JOBS

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("switches_off", [True, False], ids=["switched off when failed", "not"])
@pytest.mark.parametrize("holds", BY_ITS_TOKEN)
def test_a_function_abandoned_that_keeps_the_token_is_waited_for_where_a_run_waits_for_one(
    holds: str, switches_off: bool, mode: ExecutionMode,
):
    """``Move`` runs out of its real-time limit, which the run's round finds. A run that
    waits for no such function ends naming it, whatever net it holds (rules/firing.md 19)."""
    async def go() -> None:
        city = City(holds, real_time_limit=1, switched_off_when_failed=switches_off)
        run = running(city.ran, mode)
        try:
            [move] = await city.held(run)
            city.source.move_on(datetime.timedelta(seconds=1))
            await looks()
            assert move.outcome is not None and move.outcome.kind == "timed_out" and city.done() == BEFORE
            assert [each.firing for each in AbandonedFunctions.of(city.net)] == [move.id]
            if not switches_off:
                with pytest.raises(FunctionStillRunningError):
                    await asyncio.wait_for(run, 5)
                return
            assert not run.done()
        finally:
            city.gate.set()
        assert (await asyncio.wait_for(run, 5)).quiesced and city.done() == JOBS

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("ends", ["cancelled", "stopped"])
@pytest.mark.parametrize("holds", HOLDS)
def test_a_run_cancelled_or_stopped_ends_at_once_while_its_net_is_held(holds: str, ends: str, mode: ExecutionMode):
    async def go() -> None:
        city, stop = City(holds), asyncio.Event()
        run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=city.ran, mode=mode, stop=stop)))
        try:
            [move] = await city.held(run)
            assert city.done() == BEFORE and not run.done()
            if ends == "cancelled":
                run.cancel()
            else:
                stop.set()
            await asyncio.wait({run}, timeout=5)
            assert run.done() and run.cancelled() == (ends == "cancelled")
            assert move.outcome is None and city.done() == BEFORE
        finally:
            city.gate.set()
        await NetOperations.wait(city.net, [move])

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("holds", HOLDS)
def test_a_run_that_goes_on_until_stopped_wakes_as_the_net_is_let_go(holds: str, mode: ExecutionMode):
    async def go() -> None:
        city, stop, all_done = City(holds), asyncio.Event(), asyncio.Event()
        NetOperations.observe(city.ran, lambda _event, _path, _net: all_done.set() if city.done() == JOBS else None)
        run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=city.ran, mode=mode, stop=stop)))
        try:
            await city.held(run)
            assert city.done() == BEFORE
        finally:
            city.gate.set()
        await asyncio.wait_for(all_done.wait(), 5)
        stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("holds", HOLDS)
def test_a_run_with_nothing_to_launch_there_waits_for_no_firing_that_holds_its_net(holds: str, mode: ExecutionMode):
    async def go() -> None:
        city = City(holds, *jobs(BEFORE))
        run = running(city.ran, mode)
        try:
            await city.held(run)
            assert run.done() and run.result().quiesced and run.result().waiting is None
        finally:
            city.gate.set()
        await NetOperations.catch_up(city.net)

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("what", ["a timed transition", "a try"])
@pytest.mark.parametrize("holds", HOLDS)
def test_its_instant_passed_while_its_net_is_held_it_names_what_was_due_and_who_holds_it(
    holds: str, what: str, mode: ExecutionMode,
):
    def declined(x: int) -> None:
        raise ValueError("declined")

    async def go() -> None:
        timed = what == "a timed transition"
        rings = Transition("Ring", declined, inputs=[Arcs.take("x", "Bells")], inline=True, priority=2, **(
            {"timing": Timings.after(MINUTE)} if timed else {"tries": 2, "wait_between_tries": Timings.after(MINUTE)}
        ))
        city = City(holds, *jobs(BEFORE), Place("Bells", int, [1]), rings, rate=1)
        run = running(city.ran, mode, NINE + 2 * MINUTE)
        try:
            [move] = await city.held(run)
            city.source.move_on(MINUTE)
            await looks()
            assert not run.done(), "due, and held"
            city.source.move_on(MINUTE)
            summary = await asyncio.wait_for(run, 5)
        finally:
            city.gate.set()
        assert not summary.quiesced
        if timed:  # Ring is enabled: the firing that holds the net goes before what is due
            assert isinstance(summary.waiting, HeldWaiting) and summary.waiting.token is None
        else:
            assert isinstance(summary.waiting, ClockWaiting)
            assert (summary.waiting.what, summary.waiting.transition) == ("try", "Ring")
            assert summary.waiting.at == NINE + MINUTE
        assert summary.waiting.holder == WaitingHolder(
            firing=move.id, transition="Move", path=None, state="reads" if holds == "reads its token" else "in_flight",
        )
        await NetOperations.wait(city.net, [move])

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("holds", HOLDS)
def test_a_try_that_comes_due_while_the_net_is_held_launches_once_it_is_let_go(holds: str, mode: ExecutionMode):
    async def go() -> None:
        tried: list[int] = []

        def declined_once(x: int) -> None:
            tried.append(x)
            if len(tried) == 1:
                raise ValueError("declined")

        city = City(holds, *jobs(BEFORE), Place("Bells", int, [1]), Transition(
            "Ring", declined_once, inputs=[Arcs.take("x", "Bells")], inline=True, priority=2, tries=2,
            wait_between_tries=Timings.after(MINUTE),
        ), rate=1)
        run = running(city.ran, mode)
        try:
            await city.held(run)
            city.source.move_on(MINUTE)
            await looks()
            assert len(tried) == 1 and not run.done()
        finally:
            city.gate.set()
        assert (await asyncio.wait_for(run, 5)).quiesced and len(tried) == 2

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("command", ["a put", "a fire"])
@pytest.mark.parametrize("holds", HOLDS)
def test_input_a_held_net_refuses_does_not_end_the_run(
    holds: str, command: str, mode: ExecutionMode, caplog: pytest.LogCaptureFixture,
):
    """It is refused as while no run goes, and logged; what is given once the net is let go
    is taken."""
    async def go() -> None:
        city, inbox = City(holds), asyncio.Queue()
        given = Extend("Jobs", [7]) if command == "a put" else Fire("Work")
        run = asyncio.ensure_future(Runner.run(RunContext(net=city.ran, mode=mode, inbox=inbox)))
        try:
            await city.held(run)
            inbox.put_nowait(given)
            await looks()
            assert inbox.empty() and not run.done() and city.done() == BEFORE
            assert "dropping refused command" in caplog.text
        finally:
            city.gate.set()
        assert (await asyncio.wait_for(run, 5)).quiesced and city.done() == JOBS

    asyncio.run(go())


def test_a_wait_begun_for_a_net_let_go_of_since_the_round_looked_ends_at_once():
    """Another call may end the firing in a turn the round's last landing gives it."""
    async def go() -> None:
        city = City("reads its token")
        await asyncio.wait_for(_wait_for_a_change(RunContext(net=city.ran), [], stoppable=False, net_held=True), 5)

    asyncio.run(go())
