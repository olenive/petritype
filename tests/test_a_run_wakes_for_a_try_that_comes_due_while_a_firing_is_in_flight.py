"""A run that waits for a firing in flight wakes as a try comes due, or as a firing between
tries reaches its deadline, one firing at a time and concurrently alike, at its limit on
launches too (rules/time.md 21). So a firing whose function waits for that try lands, where
it would run until its real-time limit.

No test waits by time: the clocks read a source moved by hand, and each function that waits
is async or waits at a gate. A bound of 5 seconds is reached only by a run that never wakes."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Extend, Failed, ManualTime, Net, NetOperations, Place, Port, RunContext, Runner, RunSummary,
    SubnetPlace, Timings, Transition, TransitionFailedError,
)
from petritype.core.firings import Flights

NINE = datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])
LIMITS = pytest.mark.parametrize("limit", [None, 0], ids=["to its end", "at its limit"])
WHERE = ["the net run", "a net inside", "a passive net inside"]


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> "asyncio.Queue[None]":
    """Has an entry each time a run waits for a function to return."""
    entries: asyncio.Queue[None] = asyncio.Queue()
    waited = Flights.until_any_returns_or_starts

    async def noted(*args: Any, **named: Any) -> None:
        entries.put_nowait(None)
        await waited(*args, **named)

    monkeypatch.setattr(Flights, "until_any_returns_or_starts", staticmethod(noted))
    return entries


class Kitchen:
    """``Work``, inline unless ``declared`` otherwise, is declined on its first try, the next due a minute after; ``Mix``,
    async, returns once ``tried`` is set, as ``Work`` begins its second. Each is in
    ``the net run``, or in a net inside it."""

    def __init__(self, work: str = WHERE[0], mix: str = WHERE[0], more: Any = (), **declared: Any) -> None:
        self.source, self.tried, self.tries = ManualTime(NINE), asyncio.Event(), 0
        loop = asyncio.get_running_loop()

        def works(job: int) -> int:
            self.tries += 1
            if self.tries == 1:
                raise ValueError("declined")
            loop.call_soon_threadsafe(self.tried.set)
            return job

        async def mixes(bowl: int) -> int:
            await self.tried.wait()
            return bowl

        nodes: dict[str, list[Any]] = {where: [] for where in WHERE}
        nodes[work] += [
            Place("Jobs", int, [1]), Place("Done", int),
            Transition("Work", works, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                       tries=2, **{"inline": True, "wait_between_tries": Timings.after(MINUTE), **declared}),
        ]
        nodes[mix] += [
            Place("Bowls", int, [1]), Place("Mixed", int),
            Transition("Mix", mixes, inputs=[Arcs.take("bowl", "Bowls")], outputs=[Arcs.output("out", "Mixed")]),
        ]
        nets: dict[str, Net] = {
            where: NetOperations.build(nodes[where], exposed=True) for where in WHERE[1:] if nodes[where]
        }
        self.net = nets[WHERE[0]] = NetOperations.build(
            [*nodes[WHERE[0]], *more, Place("Post", str),
             *(SubnetPlace(where, net, stepping="passive" if "passive" in where else "inner_first")
               for where, net in nets.items())],
            exposed=True, clock=Clock.simulated(NINE, rate=1, source=self.source),
        )
        self.working, self.mixing = nets[work], nets[mix]

    async def begun(self) -> None:
        """``Work`` between tries, and ``Mix`` in flight."""
        work = await NetOperations.fire(self.working, "Work")
        await NetOperations.fire(self.mixing, "Mix")
        assert work is not None and work.between_tries

    def run(self, mode: ExecutionMode, limit: Optional[int], **of: Any) -> "asyncio.Future[RunSummary]":
        until, context = of.pop("until", None), RunContext(net=self.net, mode=mode, **of)
        return asyncio.ensure_future(Runner.run(context, stop_after_n_firings=limit, until=until))


@MODES
@LIMITS
@pytest.mark.parametrize("mix", WHERE)
@pytest.mark.parametrize("work", WHERE)
def test_a_try_launches_as_it_comes_due(work: str, mix: str, limit: Optional[int], mode: ExecutionMode, waits):
    async def go() -> None:
        kitchen = Kitchen(work, mix)
        await kitchen.begun()
        run = kitchen.run(mode, limit)
        await waits.get()
        kitchen.source.move_on(MINUTE)
        summary = await asyncio.wait_for(run, 5)
        assert kitchen.tries == 2 and summary.counts.landed == 2
        assert kitchen.working.place("Done").tokens == [1] and kitchen.mixing.place("Mixed").tokens == [1]

    asyncio.run(go())


@MODES
@LIMITS
def test_a_firing_between_tries_fails_as_it_reaches_its_deadline(limit: Optional[int], mode: ExecutionMode, waits):
    """``Mix`` lands only once ``Work`` has failed, which ends the run."""
    async def go() -> None:
        kitchen = Kitchen(wait_between_tries=Timings.after(2 * MINUTE), net_time_deadline=Timings.after(MINUTE))
        NetOperations.observe(
            kitchen.net, lambda event, *_where: kitchen.tried.set() if isinstance(event, Failed) else None,
        )
        await kitchen.begun()
        run = kitchen.run(mode, limit)
        await waits.get()
        kitchen.source.move_on(MINUTE)
        with pytest.raises(TransitionFailedError):
            await asyncio.wait_for(run, 5)
        assert kitchen.tries == 1 and kitchen.net.place("Mixed").tokens == [1]

    asyncio.run(go())


@MODES
@LIMITS
def test_the_try_of_a_firing_around_that_holds_the_runs_net_launches_too(
    limit: Optional[int], mode: ExecutionMode, waits,
):
    """The run goes in the subnet, where ``Mix`` and ``Stir`` are in flight; ``Work``, around
    it, reads the subnet's port, and the run finds it held as it lands ``Stir``."""
    async def go() -> None:
        source, tried, stirred, tries = ManualTime(NINE), asyncio.Event(), asyncio.Event(), []

        async def mixes(bowl: int) -> None:
            await tried.wait()

        async def stirs(pot: int) -> None:
            await stirred.wait()

        def works(job: int, door: int) -> None:
            tries.append(job)
            if len(tries) == 1:
                raise ValueError("declined")
            tried.set()

        shop = NetOperations.build([
            Place("Bowls", int, [1]), Place("Door", int, [1], port=True),
            Transition("Mix", mixes, inputs=[Arcs.take("bowl", "Bowls")]),
            Place("Pots", int, [1]), Transition("Stir", stirs, inputs=[Arcs.take("pot", "Pots")]),
        ], exposed=True)
        street = NetOperations.build([
            SubnetPlace("Shop", shop), Place("Jobs", int, [1]),
            Transition("Work", works, inputs=[Arcs.take("job", "Jobs"), Arcs.read("door", Port("Shop", "Door"))],
                       inline=True, tries=2, wait_between_tries=Timings.after(MINUTE)),
        ], exposed=True, clock=Clock.simulated(NINE, rate=1, source=source))
        mix, _stir = await NetOperations.fire(shop, "Mix"), await NetOperations.fire(shop, "Stir")
        run = asyncio.ensure_future(Runner.run(RunContext(net=shop, mode=mode), stop_after_n_firings=limit))
        await waits.get()
        work = await NetOperations.fire(street, "Work")
        assert mix is not None and work is not None and work.between_tries
        stirred.set()
        await asyncio.wait_for(waits.get(), 5)  # it has looked again, its net held
        source.move_on(MINUTE)
        await asyncio.wait_for(run, 5)
        assert work.outcome is not None and work.outcome.landed and mix.outcome is not None and mix.outcome.landed

    asyncio.run(go())


@MODES
@LIMITS
def test_one_due_after_the_runs_instant_wakes_the_run_and_does_not_launch(
    limit: Optional[int], mode: ExecutionMode, waits,
):
    async def go() -> None:
        kitchen = Kitchen()
        await kitchen.begun()
        run = kitchen.run(mode, limit, until=NINE + MINUTE / 2)
        await waits.get()
        kitchen.source.move_on(MINUTE)
        while waits.qsize():
            waits.get_nowait()
        await asyncio.wait_for(waits.get(), 5)  # it has looked again, and waits for ``Mix``
        assert kitchen.tries == 1 and not run.done()
        kitchen.tried.set()
        await asyncio.wait_for(run, 5)
        assert kitchen.tries == 1 and kitchen.net.place("Mixed").tokens == [1]

    asyncio.run(go())


@MODES
@LIMITS
def test_one_due_by_the_instant_that_a_firing_holds_the_run_past(limit: Optional[int], mode: ExecutionMode, waits):
    """The clock passes both at once, ``Mix`` in flight: a sequential run, held by ``Mix``, takes
    no last round, and names the try; a concurrent run launches it in its last round."""
    async def go() -> None:
        kitchen, held = Kitchen(), mode is ExecutionMode.SEQUENTIAL
        await kitchen.begun()
        run = kitchen.run(mode, limit, until=NINE + MINUTE)
        await waits.get()
        kitchen.source.move_on(2 * MINUTE)
        if held:
            await asyncio.wait_for(waits.get(), 5)
            kitchen.tried.set()
        summary = await asyncio.wait_for(run, 5)
        assert kitchen.tries == (1 if held else 2) and kitchen.net.place("Mixed").tokens == [1]
        assert (summary.waiting is not None and summary.waiting.kind == "clock") == held

    asyncio.run(go())


@MODES
@LIMITS
def test_one_that_comes_due_and_waits_for_a_thread_launches_as_one_is_given_back(
    limit: Optional[int], mode: ExecutionMode, waits,
):
    """The one thread is ``Stir``'s as the try comes due: the run looks, waits again, and
    launches it once ``Stir`` lands, though ``Mix`` is in flight still."""
    async def go() -> None:
        gate = threading.Event()
        stirring = [
            Place("Pots", int, [1]),
            Transition("Stir", lambda pot: gate.wait(5) and None, inputs=[Arcs.take("pot", "Pots")]),
        ]
        kitchen = Kitchen(more=stirring, inline=False)
        work = await NetOperations.fire(kitchen.net, "Work", threads=1)
        await NetOperations.until_returned(kitchen.net)
        await NetOperations.catch_up(kitchen.net)
        assert work is not None and work.between_tries
        await NetOperations.fire(kitchen.net, "Mix")
        await NetOperations.fire(kitchen.net, "Stir")
        while waits.qsize():
            waits.get_nowait()
        run = kitchen.run(mode, limit)
        await waits.get()
        kitchen.source.move_on(MINUTE)
        await asyncio.wait_for(waits.get(), 5)
        assert kitchen.tries == 1 and not run.done()
        gate.set()
        await asyncio.wait_for(run, 5)
        assert work.outcome is not None and work.outcome.landed and kitchen.net.place("Mixed").tokens == [1]

    asyncio.run(go())


@MODES
@LIMITS
def test_nothing_else_wakes_it(limit: Optional[int], mode: ExecutionMode, waits):
    """A run that chooses nothing meanwhile, its limit spent or one firing at a time, takes no
    command, and does not wake as the timed ``Ring`` comes due, which it would not fire."""
    if limit is None and mode is ExecutionMode.CONCURRENT:
        pytest.skip("it fires Ring, and takes the command")

    async def go() -> None:
        ringing = [
            Place("Bells", int, [1]),
            Transition("Ring", lambda bell: None, inputs=[Arcs.take("bell", "Bells")], timing=Timings.after(MINUTE / 2)),
        ]
        kitchen, inbox = Kitchen(more=ringing), asyncio.Queue()
        await kitchen.begun()
        run = kitchen.run(mode, limit, inbox=inbox)
        await waits.get()
        kitchen.source.move_on(MINUTE / 2)
        inbox.put_nowait(Extend("Post", ["letter"]))
        for _turn in range(20):
            await asyncio.sleep(0)
        assert waits.empty(), "it waits still"
        assert kitchen.net.place("Post").tokens == [] and kitchen.net.place("Bells").tokens == [1]
        kitchen.source.move_on(MINUTE / 2)
        await asyncio.wait_for(run, 5)
        assert kitchen.net.place("Mixed").tokens == [1] and inbox.qsize() == (0 if limit is None else 1)
        assert kitchen.net.place("Bells").tokens == ([] if limit is None else [1])

    asyncio.run(go())


@MODES
def test_what_came_due_meanwhile_fires_though_another_call_landed_the_firing(mode: ExecutionMode, waits):
    async def go() -> None:
        ringing = [
            Place("Bells", int, [1]),
            Transition("Ring", lambda bell: None, inputs=[Arcs.take("bell", "Bells")], timing=Timings.after(MINUTE)),
        ]
        kitchen = Kitchen(more=ringing)
        mix = await NetOperations.fire(kitchen.net, "Mix")
        assert mix is not None
        NetOperations.switch_off(kitchen.net, "Work")
        lands = asyncio.ensure_future(NetOperations.wait(kitchen.net, [mix]))
        await waits.get()
        run = kitchen.run(mode, None)
        await waits.get()
        kitchen.source.move_on(MINUTE)
        kitchen.tried.set()
        await asyncio.wait_for(run, 5)
        await lands
        assert mix.outcome is not None and kitchen.net.place("Bells").tokens == []

    asyncio.run(go())
