"""A run asleep in a net inside another looks again as a firing around it takes hold of that
net, by the token that carries it, taken or read, or at a port, of that net or of one it is
inside (rules/time.md 21). So it wakes for that firing's next try, or for its deadline between
tries, though nothing else wakes it.

No test waits by time: the clocks read a source moved by hand, and a run asleep is known by
the wait it begins. A bound of 5 seconds is reached only by a run that never looks again."""

import asyncio
import datetime
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, ManualTime, NestedNets, Net, NetOperations, PassOn, Place, Port, RunContext, Runner,
    SubnetPlace, Timings, Transition,
)
from petritype.core.firings import Flights

NINE = datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])
DEEP = pytest.mark.parametrize("deep", [False, True], ids=["the net held", "a net inside it"])


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> "asyncio.Queue[None]":
    """Has an entry each time a run falls asleep."""
    entries: asyncio.Queue[None] = asyncio.Queue()
    waited = Flights.until_any_returns_or_starts

    async def noted(*args: Any, **named: Any) -> None:
        entries.put_nowait(None)
        await waited(*args, **named)

    monkeypatch.setattr(Flights, "until_any_returns_or_starts", staticmethod(noted))
    return entries


async def asleep(waits: "asyncio.Queue[None]", ran: "asyncio.Future[Any]") -> None:
    """Until the run falls asleep, or falls asleep again."""
    await asyncio.wait_for(waits.get(), 5)
    assert not ran.done()


HOLDS = ["takes its token", "reads its token", "reads at its port", "takes at its port", "puts at its port"]


class Mill:
    """``level`` rests in a token of ``Levels``, or is the subnet ``Level``, and ``Tend``
    holds it as ``holds`` says: declined on its first try, the next due a minute after, on its
    second it sets ``tried``, which ``Grind`` in the net run waits for. With ``deep`` the run
    goes in a subnet of the net held. ``alone`` leaves the level out of ``Levels``."""

    def __init__(self, holds: str, *more: Any, deep: bool = False, alone: bool = False, is_async: bool = False,
                 **declared: Any) -> None:
        self.source, self.tried, self.tries = ManualTime(NINE), asyncio.Event(), 0
        self.stop = asyncio.Event()

        async def grinds(sack: int) -> int:
            await self.tried.wait()
            return sack

        def tends(day: int, level: Any = None) -> Any:
            self.tries += 1
            if self.tries == 1:
                raise ValueError("declined")
            self.tried.set()
            return PassOn(level) if holds == "takes its token" else 1 if holds == "puts at its port" else None

        async def tends_async(day: int, level: Any = None) -> Any:
            return tends(day, level)

        self.ran = NetOperations.build([
            Place("Sacks", int), Place("Flour", int), Place("Door", int, [1], port=True),
            Transition("Grind", grinds, inputs=[Arcs.take("sack", "Sacks")], outputs=[Arcs.output("out", "Flour")]),
        ], exposed=True)
        level = NetOperations.build(
            [SubnetPlace("Cellar", self.ran), Place("Door", int, [1], port=True)], exposed=True,
        ) if deep else self.ran
        at_a_port = "port" in holds
        day = Arcs.take("day", "Days")
        door = Port("Level", "Door")
        inputs = {
            "takes its token": [Arcs.take("level", "Levels"), day], "reads its token": [Arcs.read("level", "Levels"), day],
            "reads at its port": [Arcs.read("level", door), day], "takes at its port": [Arcs.take("level", door), day],
            "puts at its port": [day],
        }[holds]
        outputs = {
            "takes its token": [Arcs.output("out", "Levels", passes_on="level")], "puts at its port": [Arcs.output("out", door)],
        }.get(holds, [])
        self.net = NetOperations.build([
            SubnetPlace("Level", level, stepping="passive") if at_a_port
            else Place("Levels", Net, [] if alone else [level], nested=True, stepping="passive"),
            Place("Days", int, [1, 2]), *more,
            Transition("Tend", tends_async if is_async else tends, inputs=inputs, outputs=outputs,
                       **{"inline": not is_async, "tries": 2, "wait_between_tries": Timings.after(MINUTE), **declared}),
        ], exposed=True, clock=Clock.simulated(NINE, rate=1, source=self.source))

        self.level = level

    def running(self, mode: ExecutionMode) -> "asyncio.Future[None]":
        """A run of the net inside that ends once told to."""
        return asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=self.ran, mode=mode, stop=self.stop)))

    async def goes_on(self, waits: "asyncio.Queue[None]", run: "asyncio.Future[Any]", tend: Any) -> None:
        """The clock comes to ``Tend``'s second try, which the run launches and lands."""
        assert tend.between_tries and self.tries == 1
        self.source.move_on(MINUTE)
        await asleep(waits, run)
        assert self.tries == 2 and tend.outcome is not None and tend.outcome.landed
        self.stop.set()
        await asyncio.wait_for(run, 5)


async def tended(mill: Mill, transition: str = "Tend") -> Any:
    firing = await NetOperations.fire(mill.net, transition)
    assert firing is not None
    return firing


@MODES
@DEEP
@pytest.mark.parametrize("holds", HOLDS)
def test_it_wakes_for_the_next_try_of_a_firing_that_took_hold_as_it_slept(holds: str, deep: bool, mode: ExecutionMode, waits):
    async def go() -> None:
        mill = Mill(holds, deep=deep)
        run = mill.running(mode)
        await asleep(waits, run)
        tend = await tended(mill)
        await asleep(waits, run)
        await mill.goes_on(waits, run, tend)

    asyncio.run(go())


@MODES
@DEEP
@pytest.mark.parametrize("holds", HOLDS)
def test_it_lands_the_function_of_one_that_took_hold_and_wakes_for_its_next_try(
    holds: str, deep: bool, mode: ExecutionMode, waits,
):
    """``Tend`` is async: the run waits for its return, and lands it, whoever launched it."""
    async def go() -> None:
        mill = Mill(holds, deep=deep, is_async=True)
        run = mill.running(mode)
        await asleep(waits, run)
        tend = await tended(mill)
        while not tend.between_tries:
            await asleep(waits, run)
        mill.source.move_on(MINUTE)
        while tend.outcome is None:
            await asleep(waits, run)
        assert mill.tries == 2 and tend.outcome.landed
        mill.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


@MODES
@DEEP
@pytest.mark.parametrize("holds", HOLDS)
def test_it_looks_again_as_a_firing_is_reserved_and_wakes_for_its_next_try_once_launched(
    holds: str, deep: bool, mode: ExecutionMode, waits,
):
    """A reservation holds the net as a firing in flight does: launched and declined, its next
    try wakes the run too."""
    async def go() -> None:
        mill = Mill(holds, deep=deep, waits_for_launch=True)
        run = mill.running(mode)
        await asleep(waits, run)
        tend = await tended(mill)
        assert tend.reserved
        await asleep(waits, run)
        await NetOperations.launch(mill.net, "Tend")
        await asleep(waits, run)
        await mill.goes_on(waits, run, tend)

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("holds", HOLDS)
def test_it_wakes_as_such_a_firing_passes_its_deadline_between_tries(holds: str, mode: ExecutionMode, waits):
    async def go() -> None:
        mill = Mill(holds, wait_between_tries=Timings.after(3 * MINUTE), net_time_deadline=Timings.after(MINUTE))
        run = mill.running(mode)
        await asleep(waits, run)
        tend = await tended(mill)
        await asleep(waits, run)
        mill.source.move_on(MINUTE)
        await asleep(waits, run)
        assert tend.outcome is not None and tend.outcome.kind == "deadline_passed" and mill.tries == 1
        mill.stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("limit", [None, 0], ids=["to its end", "at its limit"])
@pytest.mark.parametrize("holds", HOLDS[2:])
def test_a_run_that_waits_for_its_own_function_wakes_for_it_too(
    holds: str, limit: Optional[int], mode: ExecutionMode, waits,
):
    """``Grind`` returns only as ``Tend`` is tried again, so the run ends only if it wakes."""
    async def go() -> None:
        mill = Mill(holds)
        NestedNets.put(mill.ran, "Sacks", [1])
        assert await NetOperations.fire(mill.ran, "Grind") is not None
        run = asyncio.ensure_future(Runner.run(RunContext(net=mill.ran, mode=mode), stop_after_n_firings=limit))
        await asleep(waits, run)
        tend = await tended(mill)
        await asleep(waits, run)
        mill.source.move_on(MINUTE)
        summary = await asyncio.wait_for(run, 5)
        assert mill.tries == 2 and tend.outcome is not None and tend.outcome.landed
        assert summary.counts.landed == 1 and mill.ran.place("Flour").tokens == [1]

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("first, holds", [
    ("reads its token", "reads its token"), ("reads at its port", "reads at its port"), ("reads at its port", "puts at its port"),
])
def test_a_second_firing_that_comes_to_hold_a_net_held_already_counts_too(
    first: str, holds: str, mode: ExecutionMode, waits,
):
    """``Watch``, declared before ``Tend`` and waiting for its launch, holds the net first."""
    async def go() -> None:
        where = "Levels" if first == "reads its token" else Port("Level", "Door")
        mill = Mill(holds, Transition(
            "Watch", lambda level, day: None, inputs=[Arcs.read("level", where), Arcs.take("day", "Days")], waits_for_launch=True,
        ))
        run = mill.running(mode)
        await asleep(waits, run)
        assert (await tended(mill, "Watch")).reserved
        await asleep(waits, run)
        tend = await tended(mill)
        await asleep(waits, run)
        await mill.goes_on(waits, run, tend)

    asyncio.run(go())


@MODES
@DEEP
def test_a_run_of_a_net_put_into_another_as_it_sleeps_learns_who_comes_to_hold_it(deep: bool, mode: ExecutionMode, waits):
    async def go() -> None:
        mill = Mill("reads its token", deep=deep, alone=True)
        run = mill.running(mode)
        await asleep(waits, run)
        NestedNets.put(mill.net, "Levels", [mill.level])
        await asleep(waits, run)
        tend = await tended(mill)
        await asleep(waits, run)
        await mill.goes_on(waits, run, tend)

    asyncio.run(go())


@MODES
def test_a_firing_around_that_holds_another_net_costs_it_one_round(mode: ExecutionMode, waits):
    """As any change in its tree does; it finds nothing and sleeps on."""
    async def go() -> None:
        other = NetOperations.build([Place("Door", int, [1], port=True)], exposed=True)
        mill = Mill("reads at its port", SubnetPlace("Barn", other), Transition(
            "Feed", lambda door, day: None, inputs=[Arcs.read("door", Port("Barn", "Door")), Arcs.take("day", "Days")], inline=True,
        ))
        run = mill.running(mode)
        await asleep(waits, run)
        assert (await tended(mill, "Feed")).outcome.landed
        await asleep(waits, run)
        for _turn in range(50):
            await asyncio.sleep(0)
        assert waits.empty() and not run.done()
        mill.stop.set()
        await asyncio.wait_for(run, 5)
        assert mill.net._clock.asleep == [] and mill.ran._wakes == [], "nothing is kept of a wait that has ended"

    asyncio.run(go())
