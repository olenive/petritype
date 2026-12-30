"""A refusal that names several abandoned functions names them in the order in which the tree
of nets is walked: a net, then the places in declared order, their tokens oldest first, each
net with everything inside it before the next (rules/firing.md 19, 36). And a firing in flight
in a net that an abandoned function keeps leaves a clock that stands still where it is
(rules/firing.md 4, rules/time.md 26).

No test waits by time: the functions wait at gates, and the source of real time is moved by
hand."""

import asyncio
import datetime
import threading
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, FunctionStillRunningError, ManualTime, Net, NetOperations, PassOn, Place, RunContext, Runner,
    SubnetPlace, Timings, Transition,
)

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
MINUTE, SECOND = datetime.timedelta(minutes=1), datetime.timedelta(seconds=1)
MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])


class Gated:
    """A transition function that waits at a gate, and says that it has begun."""

    def __init__(self) -> None:
        self.gate, self.begun = threading.Event(), threading.Semaphore(0)

    def __call__(self, job: Any) -> Any:
        self.begun.release()
        assert self.gate.wait(5), "the test never opened the gate"
        return job


def test_a_refusal_names_the_functions_of_sibling_nets_first_to_last():
    """``Work`` of the yard, of each car, and of the radio inside the first car."""
    work = Gated()

    def nodes(name: str) -> list[Any]:
        return [
            Place("Jobs", int, [1]), Place("Done", int),
            Transition(name, lambda job: work(job), inputs=[Arcs.take("job", "Jobs")],
                       outputs=[Arcs.output("done", "Done")], real_time_limit=5),
        ]

    async def go() -> None:
        source = ManualTime(NINE)
        radio = NetOperations.build(nodes("Tune"), exposed=True)
        first = NetOperations.build([SubnetPlace("Radio", radio), *nodes("Wash 1")], exposed=True)
        second, third = (NetOperations.build(nodes(name), exposed=True) for name in ("Wash 2", "Wash 3"))
        yard = NetOperations.build([
            Place("Cars", Net, [first, second], nested=True), SubnetPlace("Shed", third), *nodes("Sweep"),
        ], exposed=True, clock=Clock.simulated(NINE, source=source))
        try:
            for net, name in ((third, "Wash 3"), (yard, "Sweep"), (second, "Wash 2"), (radio, "Tune"), (first, "Wash 1")):
                await NetOperations.fire(net, name)
                await asyncio.to_thread(work.begun.acquire)
            source.move_on(6 * SECOND)
            await NetOperations.catch_up(yard)
            with pytest.raises(FunctionStillRunningError) as refused:
                await NetOperations.step(yard)
        finally:
            work.gate.set()
        assert [name for name, _firing in refused.value.firings] == ["Sweep", "Wash 1", "Tune", "Wash 2", "Wash 3"]
        assert [None if path is None else [step.place for step in path] for path in refused.value.paths] == [
            [], ["Cars"], ["Cars", "Radio"], ["Cars"], ["Shed"],
        ]

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("until", [None, 10], ids=["no instant", "until 09:10"])
def test_a_firing_in_flight_in_a_kept_net_leaves_a_clock_that_stands_still_where_it_is(until: Any, mode: ExecutionMode):
    """``Move``, out of time, keeps the car in which ``Wash`` is in flight. ``Ring`` is due at
    09:04: the run waits for ``Move``'s function, and moves the clock once it has returned and
    ``Wash`` has landed."""
    async def go() -> None:
        source, wash, move = ManualTime(NINE), Gated(), Gated()
        rang: list[int] = []
        car = NetOperations.build([
            Place("Jobs", int, [1]), Place("Done", int),
            Transition("Wash", lambda job: wash(job), inputs=[Arcs.take("job", "Jobs")],
                       outputs=[Arcs.output("done", "Done")], real_time_limit=600),
        ], exposed=True)

        def moves(car: Net) -> Any:
            move(car)
            return PassOn(car)

        yard = NetOperations.build([
            Place("Cars", Net, [car], nested=True), Place("Away", Net, nested=True), Place("Bells", int, [1]),
            Transition("Move", moves, inputs=[Arcs.take("car", "Cars")],
                       outputs=[Arcs.output("away", "Away", passes_on="car")], real_time_limit=5,
                       switched_off_when_failed=True),
            Transition("Ring", lambda bell: rang.append(bell), inline=True,
                       inputs=[Arcs.take("bell", "Bells")], timing=Timings.after(4 * MINUTE)),
        ], exposed=True, clock=Clock.simulated(NINE, source=source))
        try:
            washing = await NetOperations.fire(car, "Wash")
            await asyncio.to_thread(wash.begun.acquire)
            moving = await NetOperations.fire(yard, "Move")
            await asyncio.to_thread(move.begun.acquire)
            source.move_on(6 * SECOND)
            await NetOperations.catch_up(yard)
            assert moving is not None and moving.outcome is not None and moving.outcome.kind == "timed_out"
            run = asyncio.ensure_future(
                Runner.run(RunContext(net=yard, mode=mode), until=None if until is None else NINE + until * MINUTE),
            )
            for _turn in range(100):
                await asyncio.sleep(0)
            assert not run.done() and NetOperations.now(yard) == NINE and rang == []
        finally:
            wash.gate.set()
            move.gate.set()
        await asyncio.wait_for(run, 5)
        assert washing is not None and washing.outcome is not None and washing.outcome.landed
        assert NetOperations.now(yard) == (NINE if until is None else NINE + until * MINUTE)
        assert len(rang) == (until is not None)

    asyncio.run(go())
