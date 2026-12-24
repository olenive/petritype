"""A later try is its firing carrying on, not a new launch, so it does not count against a
run's limit on launches: a run at that limit launches each try that is due in the nets it
fires in, until none is due, one firing at a time and concurrently alike
(rules/firing.md 27). A try due later is left, and so is one that cannot launch now.

No test waits by time: the clocks stand still or read a source moved by hand."""

import asyncio
import datetime
import threading
from typing import Any, Optional, Sequence

import pytest

from petritype import (
    Arcs, Clock, ClockWaiting, ExecutionMode, ManualTime, NetOperations, Place, RunContext, Runner, RunSummary,
    SubnetPlace, Timings, Transition, TransitionFailedError,
)

NINE = datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])
WHERE = pytest.mark.parametrize("inside", [False, True], ids=["in the net run", "in a net inside"])


class Bench:
    """A net whose ``Work``, on a thread, lands each job on its ``lands_on``
    th try, the next due ``wait`` after one failed: the net run, or a subnet ``inside`` it."""

    def __init__(
        self, lands_on: int, *, inside: bool = False, jobs: int = 1, tries: int = 3, rate: float = 0,
        wait: datetime.timedelta = datetime.timedelta(0), more: Sequence[Any] = (), **declared: Any,
    ) -> None:
        self.tried: dict[int, int] = {}
        self.source, self.lock = ManualTime(NINE), threading.Lock()
        self.on_try: dict[int, Any] = {}

        def work(job: int) -> int:
            with self.lock:
                number = self.tried[job] = self.tried.get(job, 0) + 1
            self.on_try.get(number, lambda: None)()
            if number < lands_on:
                raise ValueError(f"try {number} declined")
            return job

        nodes = [
            Place("Jobs", int, list(range(jobs))), Place("Done", int),
            Transition("Work", work, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                       tries=tries, wait_between_tries=Timings.after(wait), **declared),
            *more,
        ]
        clock = Clock.simulated(NINE, rate=rate, source=self.source)
        self.at = NetOperations.build(nodes, exposed=True, **({} if inside else {"clock": clock}))
        self.net = NetOperations.build([SubnetPlace("Shop", self.at)], exposed=True, clock=clock) if inside else self.at

    def ended(self) -> tuple[int, int, int]:
        """The jobs landed, those left between tries, and those not begun."""
        assert not NetOperations.firings_in_flight(self.at)
        return (
            len(self.at.place("Done").tokens), len(NetOperations.firings_between_tries(self.at)),
            len(self.at.place("Jobs").tokens),
        )

    async def run(self, mode: ExecutionMode, limit: int, until: Optional[datetime.datetime] = None) -> RunSummary:
        return await asyncio.wait_for(
            Runner.run(RunContext(net=self.net, mode=mode), stop_after_n_firings=limit, until=until), 5,
        )


@MODES
@WHERE
@pytest.mark.parametrize("lands_on", [2, 3])
@pytest.mark.parametrize("jobs", [1, 2])
def test_each_try_due_at_once_launches_though_the_limit_is_spent(jobs: int, lands_on: int, inside: bool, mode: ExecutionMode):
    """A job more than the limit is not begun."""
    async def go() -> None:
        bench = Bench(lands_on, inside=inside, jobs=jobs + 1, auto_concurrency=jobs)
        summary = await bench.run(mode, limit=jobs)
        assert bench.ended() == (jobs, 0, 1)
        assert (summary.counts.launched, summary.counts.landed, summary.quiesced, summary.waiting) == (jobs, jobs, False, None)

    asyncio.run(go())


@MODES
@WHERE
@pytest.mark.parametrize("lands_on", [2, 3])
def test_one_the_program_launched_is_carried_on_by_a_run_that_may_launch_nothing(
    lands_on: int, inside: bool, mode: ExecutionMode,
):
    async def go() -> None:
        bench = Bench(lands_on, inside=inside, jobs=2)
        await NetOperations.fire(bench.at, "Work")
        summary = await bench.run(mode, limit=0)
        assert bench.ended() == (1, 0, 1)
        assert (summary.counts.launched, summary.counts.landed) == (0, 1)

    asyncio.run(go())


@MODES
@WHERE
def test_a_try_due_later_is_left_and_one_whose_transition_is_switched_off(inside: bool, mode: ExecutionMode):
    async def go() -> None:
        for rate in (0, 1):
            bench = Bench(2, inside=inside, wait=MINUTE, rate=rate)
            assert (await bench.run(mode, limit=1)).counts.launched == 1
            assert bench.ended() == (0, 1, 0)
        bench = Bench(2, inside=inside, wait=MINUTE)
        await bench.run(mode, limit=1)
        NetOperations.switch_off(bench.at, "Work")
        NetOperations.advance(bench.net, by=MINUTE)
        await bench.run(mode, limit=0)
        assert bench.ended() == (0, 1, 0)
        NetOperations.switch_on(bench.at, "Work")
        await bench.run(mode, limit=0)
        assert bench.ended() == (1, 0, 0), "due since, and launched by a run that launches nothing new"

    asyncio.run(go())


@MODES
@WHERE
def test_one_that_fails_its_last_try_there_ends_the_run(inside: bool, mode: ExecutionMode):
    async def go() -> None:
        bench = Bench(4, inside=inside)
        with pytest.raises(TransitionFailedError) as raised:
            await bench.run(mode, limit=1)
        assert str(raised.value.__cause__) == "try 3 declined"
        assert bench.tried == {0: 3} and bench.ended() == (0, 0, 1)

    asyncio.run(go())


@MODES
@WHERE
@pytest.mark.parametrize("inline", [False, True], ids=["on a thread", "inline"])
def test_none_launches_once_the_runs_instant_has_passed(inline: bool, inside: bool, mode: ExecutionMode):
    """Two are due as the run begins; the clock passes its instant as the first try runs. A
    call that finds two due on threads launches both."""
    async def go() -> None:
        bench = Bench(3 - inline, inside=inside, rate=1, inline=inline, wait=MINUTE, jobs=2, auto_concurrency=2)
        for _job in range(2):
            await NetOperations.fire(bench.at, "Work", threads=2)
            if not inline:
                await NetOperations.until_returned(bench.net)
                await NetOperations.catch_up(bench.net)
        bench.source.move_on(MINUTE)
        bench.on_try[2] = lambda: bench.source.move_on(3 * MINUTE)
        summary = await bench.run(mode, limit=0, until=NINE + 2 * MINUTE)
        assert bench.ended() == ((1, 1, 0) if inline else (0, 2, 0)) and summary.quiesced is False
        assert max(bench.tried.values()) == 2, "no third try"

    asyncio.run(go())


@MODES
@WHERE
def test_the_last_round_launches_what_was_due_by_the_runs_instant(inside: bool, mode: ExecutionMode):
    """The run begins at its instant, its limit spent and a try due a minute before."""
    async def go() -> None:
        bench = Bench(2, inside=inside, rate=1, wait=MINUTE)
        await bench.run(mode, limit=1)
        assert bench.ended() == (0, 1, 0)
        bench.source.move_on(2 * MINUTE)
        summary = await bench.run(mode, limit=0, until=NINE + 2 * MINUTE)
        assert bench.ended() == (1, 0, 0) and (summary.quiesced, summary.waiting) == (False, None)

    asyncio.run(go())


@MODES
@WHERE
def test_the_last_round_launches_it_however_late_the_round_looks(inside: bool, mode: ExecutionMode):
    """The clock moves on past the instant as the round lands ``Mix``, returned before it."""
    async def go() -> None:
        mixing = [Place("Bowls", int, [1]), Transition("Mix", lambda x: None, inputs=[Arcs.take("x", "Bowls")])]
        bench = Bench(2, inside=inside, rate=1, wait=MINUTE, more=mixing)
        await NetOperations.fire(bench.at, "Work")
        await NetOperations.until_returned(bench.net)
        await NetOperations.catch_up(bench.net)
        await NetOperations.fire(bench.at, "Mix")
        await NetOperations.until_returned(bench.net)
        bench.source.move_on(MINUTE)
        NetOperations.observe(
            bench.net, lambda event, _path, _net: bench.source.move_on(MINUTE) if "Mix" in repr(event) else None,
        )
        await bench.run(mode, limit=0, until=NINE + MINUTE)
        assert NetOperations.now(bench.net) == NINE + 2 * MINUTE and bench.ended() == (1, 0, 0)

    asyncio.run(go())


@MODES
@WHERE
def test_one_that_comes_due_while_another_try_runs_launches_too(inside: bool, mode: ExecutionMode):
    """``Work`` has two firings between tries, the one due a minute after the other, which its
    second try moves the clock by."""
    async def go() -> None:
        bench = Bench(2, inside=inside, jobs=2, rate=1, wait=2 * MINUTE, inline=True, auto_concurrency=2)
        for _job in range(2):
            await NetOperations.fire(bench.at, "Work")
            bench.source.move_on(MINUTE)
        bench.on_try[2] = lambda: bench.source.move_on(MINUTE)
        await bench.run(mode, limit=0)
        assert bench.ended() == (2, 0, 0)

    asyncio.run(go())


@MODES
@WHERE
def test_one_that_ends_at_its_instant_names_what_was_due_by_then(inside: bool, mode: ExecutionMode):
    """The third try moves the clock to the instant, by which ``Ring`` was due."""
    async def go() -> None:
        ringing = [
            Place("Bells", int, [1]),
            Transition("Ring", lambda x: None, inputs=[Arcs.take("x", "Bells")], timing=Timings.after(MINUTE)),
        ]
        bench = Bench(3, inside=inside, rate=1, more=ringing)
        bench.on_try[3] = lambda: bench.source.move_on(MINUTE)
        summary = await bench.run(mode, limit=1, until=NINE + MINUTE)
        assert bench.ended() == (1, 0, 0) and isinstance(summary.waiting, ClockWaiting)
        assert (summary.waiting.transition, summary.waiting.at) == ("Ring", NINE + MINUTE)

    asyncio.run(go())


@MODES
@WHERE
def test_a_firing_that_holds_the_run_past_its_instant_leaves_no_last_round(inside: bool, mode: ExecutionMode):
    """``Mix`` runs as the clock passes the minute at which ``Work``'s next try is due, and the
    instant: the try is named, and does not launch (rules/time.md 21)."""
    async def go() -> None:
        gate, begun, threads = threading.Event(), threading.Event(), []

        def mix(x: int) -> None:
            threads.append(threading.current_thread())
            begun.set()
            gate.wait()

        mixing = [Place("Bowls", int, [1]), Transition("Mix", mix, inputs=[Arcs.take("x", "Bowls")])]
        bench = Bench(2, inside=inside, rate=1, wait=MINUTE, inline=True, more=mixing)
        await NetOperations.fire(bench.at, "Work")
        await NetOperations.fire(bench.at, "Mix")
        await asyncio.to_thread(begun.wait)
        run = asyncio.ensure_future(bench.run(mode, limit=0, until=NINE + 1.5 * MINUTE))
        for _turn in range(20):
            await asyncio.sleep(0)
        bench.source.move_on(2 * MINUTE)
        gate.set()
        threads[0].join(5)  # ``Mix`` has returned, past the instant, before the run looks
        summary = await run
        assert bench.ended() == (0, 1, 0) and isinstance(summary.waiting, ClockWaiting)
        assert (summary.waiting.what, summary.waiting.at) == ("try", NINE + MINUTE)

    asyncio.run(go())
