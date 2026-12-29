"""A run that is cancelled fails a firing past its real-time limit by that limit, giving its
async function a turn to stop (rules/firing.md 17, 23). Where another run lands the firing in
that turn, it has failed once, and its token is back once."""

import asyncio
import datetime

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, FiringCounts, ManualTime, NetOperations, Place, RunContext, Runner, Transition,
)

NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone.utc)


@pytest.mark.asyncio
@pytest.mark.parametrize("turns", range(6))
async def test_a_cancelled_run_leaves_a_firing_another_run_failed_meanwhile_as_it_is(turns):
    go = asyncio.Event()

    async def goes_on(x: int) -> int:
        while not go.is_set():
            try:
                await go.wait()
            except asyncio.CancelledError:
                continue
        return x

    source = ManualTime(NINE)
    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", goes_on, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], real_time_limit=5),
    ], clock=Clock.simulated(NINE, source=source))
    told: list[Failed] = []
    NetOperations.observe(net, lambda event, _path, _net: told.append(event) if isinstance(event, Failed) else None)
    runs = [asyncio.ensure_future(Runner.run(RunContext(net, mode=ExecutionMode.CONCURRENT))) for _ in range(2)]
    while not net.in_flight:
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    source.move_on(datetime.timedelta(seconds=6))
    for _ in range(turns):
        await asyncio.sleep(0)
    runs[1].cancel()
    await asyncio.gather(*runs, return_exceptions=True)
    go.set()
    assert len(told) == 1 and FiringCounts.of_net(net).failed == 1 and list(net.place("In").tokens) == [1]
