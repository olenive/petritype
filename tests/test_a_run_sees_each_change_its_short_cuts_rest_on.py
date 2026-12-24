"""The engine passes over work for what a net does not use: the walk of the tree of
nets below a net none of whose places holds nets, and the sweep of abandoned
functions in a net alone in its tree, inside no net and holding none, with none of
its own abandoned. Each short cut rests on what the net keeps, and a change to it is
seen at the next look, as a run goes:

- a function abandoned as the run goes holds the run until its return is told, and
  is told returned before anything else launches;
- a net alone that comes to rest inside a net with an abandoned function is refused
  a launch from then on;
- a net that comes to rest inside a net as a run goes has its firing in flight landed
  by the run;
- a firing the program launches in a net alone as a run goes is landed by the run.

The check of what a net keeps (``--check-kept-answers``) does the full work beside
each short cut and raises where the two differ."""

import asyncio
import datetime
import threading

import pytest

from petritype import (
    Arcs,
    Clock,
    Counts,
    Failed,
    FunctionReturned,
    FunctionStillRunningError,
    Launched,
    ManualTime,
    Net,
    NestedNets,
    NetOperations,
    Place,
    RunContext,
    Runner,
    Transition,
)
from firing_helpers import fire_and_land

LIMIT = 0.03
NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
PAST_THE_LIMIT = datetime.timedelta(seconds=1)


class Gate:
    """A transition function on a thread that says it has begun, then waits for
    ``open`` before it returns, far past its limit; ``source``, real time moved by
    hand, is what a net built for it counts its limit on."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.open = threading.Event()
        self.source = ManualTime(NINE)

    def function(self, x: int) -> int:
        self.entered.set()
        self.open.wait(5)
        return x

    async def has_begun(self) -> None:
        assert await asyncio.to_thread(self.entered.wait, 5), "the transition function never began"


def quick(x: int) -> int:
    return x


def a_net_alone(tokens: list[int]) -> Net:
    return NetOperations.build([
        Place("In", int, tokens), Place("Out", int),
        Transition("Quick", quick, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])


def test_a_function_abandoned_as_a_run_goes_holds_it_until_its_return_is_told():
    gate = Gate()
    net = NetOperations.build([
        Place("In", int, [1]), Place("Spare", int, [2]), Place("Out", int),
        Transition("Work", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   real_time_limit=LIMIT, switched_off_when_failed=True),
        Transition("Free", quick, inputs=[Arcs.take("x", "Spare")], outputs=[Arcs.output("y", "Out")]),
    ], record_events=True, clock=Clock.real(gate.source))

    async def go():
        failed = asyncio.Event()
        NetOperations.observe(net, lambda event, path, where: failed.set() if isinstance(event, Failed) else None)
        run = asyncio.create_task(Runner.run(RunContext(net=net)))
        await gate.has_begun()
        gate.source.move_on(PAST_THE_LIMIT)  # Work times out: its function is abandoned and runs on
        await asyncio.wait_for(failed.wait(), 5)
        gate.open.set()
        return await asyncio.wait_for(run, 5)

    summary = asyncio.run(go())
    assert summary.quiesced
    told = [
        (type(event).__name__, event.transition) for event in net.drain_events()
        if isinstance(event, (Failed, FunctionReturned, Launched))
    ]
    assert told == [
        ("Launched", "Work"), ("Failed", "Work"), ("FunctionReturned", "Work"), ("Launched", "Free"),
    ]
    assert list(net.place("Out").tokens) == [2]


def test_a_net_alone_that_comes_to_rest_inside_a_net_with_an_abandoned_function_is_refused_a_launch():
    gate = Gate()
    lone = a_net_alone([3, 4])
    outer = NetOperations.build([
        Place("Shelf", Net, nested=True, stepping="passive"),
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", gate.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   real_time_limit=LIMIT),
    ], exposed=True, clock=Clock.real(gate.source))

    async def go():
        firing = await NetOperations.fire(outer, "Work")
        assert firing is not None
        await gate.has_begun()
        gate.source.move_on(PAST_THE_LIMIT)
        [outcome] = await NetOperations.wait(outer, [firing])
        assert outcome is not None and outcome.kind == "timed_out"
        await fire_and_land(lone)  # alone in its tree, where nothing is abandoned
        NestedNets.put(outer, "Shelf", [lone])
        with pytest.raises(FunctionStillRunningError) as refused:
            await fire_and_land(lone)
        assert refused.value.firings == (("Work", 1),)
        gate.open.set()

    asyncio.run(go())
    assert list(lone.place("Out").tokens) == [3]


class Opens:
    """An async transition function that says it has started, then waits until the
    test opens it before it hands back what it took."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.open = asyncio.Event()

    async def function(self, x: int) -> int:
        self.started.set()
        await self.open.wait()
        return x


def test_a_net_that_comes_to_rest_inside_as_a_run_goes_has_its_firing_landed_by_the_run():
    """``Make`` puts a ship it builds into ``Fleet``, passive, and the run goes on with
    ``Paint``; meanwhile the program fires ``Inspect`` in the ship. The run lands it,
    since the ship is now in its tree."""
    inspect, paint = Opens(), Opens()

    def make(seed: int) -> Net:
        return NetOperations.build([
            Place("Checks", int, [seed]), Place("Logged", int),
            Transition("Inspect", inspect.function, inputs=[Arcs.take("x", "Checks")],
                       outputs=[Arcs.output("y", "Logged")]),
        ])

    outer = NetOperations.build([
        Place("Seeds", int, [7]), Place("Fleet", Net, nested=True, stepping="passive"),
        Place("Hulls", int, [1]), Place("Painted", int),
        Transition("Make", make, inline=True, inputs=[Arcs.take("seed", "Seeds")],
                   outputs=[Arcs.output("ship", "Fleet")]),
        Transition("Paint", paint.function, inputs=[Arcs.take("x", "Hulls")], outputs=[Arcs.output("y", "Painted")]),
    ])

    async def go():
        run = asyncio.create_task(Runner.run(RunContext(net=outer)))
        await asyncio.wait_for(paint.started.wait(), 5)
        [ship] = list(outer.place("Fleet").tokens)
        firing = await NetOperations.fire(ship, "Inspect")
        assert firing is not None
        await asyncio.wait_for(inspect.started.wait(), 5)
        inspect.open.set()
        paint.open.set()
        return ship, firing, await asyncio.wait_for(run, 5)

    ship, firing, summary = asyncio.run(go())
    assert summary.quiesced
    assert firing.outcome is not None and firing.outcome.landed, "landed by the run"
    assert list(ship.place("Logged").tokens) == [7]
    assert NetOperations.firings_in_flight(ship) == ()
    assert summary.counts == Counts(reserved=3, launched=3, landed=3, failed=0)


def test_a_firing_the_program_launches_in_a_net_alone_as_a_run_goes_is_landed_by_the_run():
    """The run goes on with ``Paint``; meanwhile the program fires ``Inspect`` in the
    run's own net, which had nothing else in flight. The run lands it."""
    inspect, paint = Opens(), Opens()
    net = NetOperations.build([
        Place("Hulls", int, [1]), Place("Painted", int), Place("Checks", int, [7]), Place("Logged", int),
        Transition("Paint", paint.function, inputs=[Arcs.take("x", "Hulls")], outputs=[Arcs.output("y", "Painted")]),
        Transition("Inspect", inspect.function, inputs=[Arcs.take("x", "Checks")],
                   outputs=[Arcs.output("y", "Logged")]),
    ])

    async def go():
        run = asyncio.create_task(Runner.run(RunContext(net=net)))
        await asyncio.wait_for(paint.started.wait(), 5)
        firing = await NetOperations.fire(net, "Inspect")
        assert firing is not None
        await asyncio.wait_for(inspect.started.wait(), 5)
        inspect.open.set()
        paint.open.set()
        return firing, await asyncio.wait_for(run, 5)

    firing, summary = asyncio.run(go())
    assert summary.quiesced
    assert firing.outcome is not None and firing.outcome.landed, "landed by the run"
    assert list(net.place("Logged").tokens) == [7] and list(net.place("Painted").tokens) == [1]
    assert summary.counts == Counts(reserved=2, launched=2, landed=2, failed=0)
