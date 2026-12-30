"""A run until an instant that is asked of a net inside another moves a clock that stands
still itself: the clock of the outermost net, to each due instant on its way, within the
horizon that the outermost net sets, never while a transition function runs anywhere in the
tree, and never past something due that the run cannot do (rules/time.md 4, 25, 26). The
letter in a test's name is that of its case, which both libraries are tested by.

The outermost net is a yard and each car is a token that carries a net; the run is asked of
``car 2``. No test waits by time: a function waits at a gate, and a clock that moves reads a
source moved by hand. A bound of 5 seconds is reached only by a run that never goes on."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    Arcs, Clock, ClockWaiting, ExecutionMode, FiringInfo, HeldWaiting, HorizonForRunsInside, LaunchWaiting, ManualTime,
    NestedNets, Net, NetOperations, Place, RunContext, Runner, RunSummary, SubnetPlace, Timings, Transition, TryFailed, TryLaunched,
)
from petritype import runtime
from tests import test_a_run_launches_nothing_while_a_firing_holds_its_net as held_nets
from tests.test_a_run_launches_nothing_while_a_firing_holds_its_net import BEFORE, HOLDS, JOBS, City, fired, jobs, looks

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
MINUTE = datetime.timedelta(minutes=1)
MODES = pytest.mark.parametrize("mode", list(ExecutionMode), ids=[mode.value for mode in ExecutionMode])
ANY, NOT_AT_ALL = HorizonForRunsInside.to_any_instant(), HorizonForRunsInside.not_at_all()


def at(minutes: float) -> datetime.datetime:
    return NINE + minutes * MINUTE


def up_to(minutes: float) -> HorizonForRunsInside:
    return HorizonForRunsInside.up_to(at(minutes))


class Yard:
    """``cars``, each a list of nodes, in a yard with ``more``. ``story`` tells each firing of a
    timer, and the minute past nine it launched at."""

    def __init__(self) -> None:
        self.story: list[tuple[str, float]] = []
        self.source = ManualTime(NINE)
        self.gate, self.begun = threading.Event(), threading.Semaphore(0)

    def timer(self, name: str, minutes: float, times: int = 1, *, waits: bool = False, **declared: Any) -> list[Any]:
        """``name``, due every ``minutes`` minutes, as many ``times``; its function on a thread
        that ``waits`` at the gate, or inline."""
        def tick(tick: int, firing: FiringInfo) -> int:
            self.story.append((name, (firing.launched_at - NINE) / MINUTE))
            if waits:
                self.begun.release()
                assert self.gate.wait(5), "the test never opened the gate"
            return tick

        return [
            Place(f"{name} left", int, [1] * times), Place(f"{name} done", int),
            Transition(name, tick, **{
                "inline": not waits, "timing": Timings.after(minutes * MINUTE),
                "inputs": [Arcs.take("tick", f"{name} left")], "outputs": [Arcs.output("done", f"{name} done")],
                **declared,
            }),
        ]

    def park(
        self, *cars: list[Any], more: tuple[Any, ...] = (), rate: float = 0, horizon: Optional[HorizonForRunsInside] = None,
        **cars_place: Any,
    ) -> "Yard":
        self.cars = [NetOperations.build([Place("Seats", int), *nodes], exposed=True) for nodes in cars]
        self.net = NetOperations.build(
            [Place("Cars", Net, list(self.cars), nested=True, **cars_place), *more], exposed=True,
            clock=Clock.simulated(NINE, rate=rate, source=self.source), horizon_for_runs_inside=horizon,
        )
        self.car = self.cars[-1]
        return self

    @property
    def minute(self) -> float:
        return (NetOperations.now(self.net) - NINE) / MINUTE

    def running(self, net: Net, until: Optional[float], mode: ExecutionMode, **of: Any) -> "asyncio.Future[RunSummary]":
        return asyncio.ensure_future(
            Runner.run(RunContext(net=net, mode=mode, **of), until=None if until is None else at(until)),
        )

    def run(self, until: Optional[float], mode: ExecutionMode, net: Optional[Net] = None) -> RunSummary:
        """A run of car 2, or of ``net``."""
        async def go() -> RunSummary:
            return await asyncio.wait_for(self.running(net or self.car, until, mode), 5)

        return asyncio.run(go())


def said(summary: RunSummary) -> tuple[bool, Optional[str]]:
    return summary.quiesced, None if summary.waiting is None else summary.waiting.words


def due(what: str, minute: int, past: bool = False) -> str:
    return f"waits for the clock: {what} {'has been due to fire since' if past else 'is due to fire at'} " \
           f"2026-12-12T09:{minute:02d}:00.000Z"


# --- A: the clock is moved ---


@MODES
def test_a1_b1_it_moves_the_clock_to_each_due_instant_and_then_to_its_own(mode: ExecutionMode):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4, 2))
    summary = yard.run(10, mode)
    assert yard.story == [("Strip", 4), ("Strip", 8)] and yard.minute == 10
    assert said(summary) == (True, None) and summary.counts.landed == 2


@MODES
def test_a1_a_car_with_nothing_due_goes_to_the_instant(mode: ExecutionMode):
    yard = Yard().park([], [])
    assert said(yard.run(10, mode)) == (True, None) and yard.minute == 10


@MODES
def test_a2_it_ends_at_what_is_due_in_the_net_around_and_names_it(mode: ExecutionMode):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4, 2), more=(*yard.timer("Ring", 6),))
    summary = yard.run(10, mode)
    assert yard.story == [("Strip", 4)] and yard.minute == 6
    assert said(summary) == (False, due(f"transition 'Ring' of net '#{yard.net.net_id}'", 6, past=True))
    waiting = summary.waiting
    assert isinstance(waiting, ClockWaiting)
    assert (waiting.at, waiting.what, waiting.transition, waiting.path) == (at(6), "fire", "Ring", ())


@MODES
def test_a2_what_is_due_in_both_at_one_instant_is_done_in_the_car_first(mode: ExecutionMode):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4, 2), more=(*yard.timer("Ring", 4),))
    assert yard.run(10, mode).waiting is not None and yard.story == [("Strip", 4)] and yard.minute == 4


@MODES
def test_a3_due_in_the_net_around_at_the_present_reading_it_moves_nothing(mode: ExecutionMode):
    yard = Yard()
    yard.park([], [*yard.timer("Wash", 0), *yard.timer("Strip", 4)], more=(*yard.timer("Ring", 0),))
    summary = yard.run(10, mode)
    assert yard.story == [("Wash", 0)] and yard.minute == 0
    assert said(summary) == (False, due(f"transition 'Ring' of net '#{yard.net.net_id}'", 0, past=True))


@MODES
def test_a4_it_ends_at_what_is_due_in_a_net_beside_it(mode: ExecutionMode):
    yard = Yard()
    yard.park(yard.timer("Strip 1", 5), yard.timer("Strip", 4, 2))
    summary = yard.run(10, mode)
    assert yard.story == [("Strip", 4)] and yard.minute == 5
    assert said(summary) == (False, due(f"transition 'Strip 1' of net '#{yard.cars[0].net_id}'", 5, past=True))


@MODES
@pytest.mark.parametrize("where", ["a subnet", "carried by a token"])
def test_a5_it_fires_in_the_nets_inside_its_net(where: str, mode: ExecutionMode):
    yard = Yard()
    radio = NetOperations.build(yard.timer("Tune", 3))
    yard.park([], [SubnetPlace("Radio", radio) if where == "a subnet" else Place("Radios", Net, [radio], nested=True)])
    assert said(yard.run(10, mode)) == (True, None) and yard.story == [("Tune", 3)] and yard.minute == 10


@MODES
@pytest.mark.parametrize("asked_of", ["the car", "the yard"])
def test_a6_it_ends_at_what_is_due_in_the_net_of_a_passive_place(asked_of: str, mode: ExecutionMode):
    yard = Yard()
    radio = NetOperations.build(yard.timer("Tune", 3))
    yard.park([], [Place("Radios", Net, [radio], nested=True, stepping="passive")])
    summary = yard.run(10, mode, yard.car if asked_of == "the car" else yard.net)
    assert yard.story == [] and yard.minute == 3
    where = " (in the net of token 1 of place 'Radios'" + \
        (")" if asked_of == "the car" else ") (in the net of token 2 of place 'Cars')")
    assert said(summary) == (False, due("transition 'Tune'", 3, past=True) + where)


@MODES
@pytest.mark.parametrize("asked_of", ["the car", "the yard"])
@pytest.mark.parametrize("why", ["waits for a token in use", "is outranked"])
def test_a7_it_ends_at_what_is_due_in_its_net_and_does_not_launch(why: str, asked_of: str, mode: ExecutionMode):
    """``Check``, reserved, reads the wrench that ``Loosen`` would take. ``Strip`` goes first;
    ``Loosen`` then waits for the wrench, and outranks ``Paint``."""
    yard = Yard()
    yard.park([], [
        Place("Wrenches", int, [1]),
        Transition("Check", lambda wrench: None, inputs=[Arcs.read("wrench", "Wrenches")], waits_for_launch=True,
                   auto_concurrency=1),
        *(yard.timer("Paint", 4) if why == "is outranked" else ()),
        *yard.timer("Loosen", 4, inputs=[Arcs.take("tick", "Wrenches")], priority=1),
        *yard.timer("Strip", 4, priority=2),
    ])

    async def go() -> RunSummary:
        await fired(yard.car, "Check")
        return await asyncio.wait_for(yard.running(yard.car if asked_of == "the car" else yard.net, 10, mode), 5)

    summary = asyncio.run(go())
    assert yard.story == [("Strip", 4)] and yard.minute == 4 and not summary.quiesced
    waiting = summary.waiting
    assert isinstance(waiting, LaunchWaiting) and waiting.clock is not None, "the reservation, the clock beside it"
    assert waiting.clock.transition == ("Paint" if why == "is outranked" else "Loosen") and waiting.clock.at == at(4)


@MODES
def test_a8_given_no_instant_it_moves_nothing(mode: ExecutionMode):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4))
    assert said(yard.run(None, mode)) == (False, due("transition 'Strip'", 4))
    assert yard.story == [] and yard.minute == 0


@pytest.mark.parametrize("act, asked", [
    ("advancing the clock", lambda car: NetOperations.advance(car, by=MINUTE)),
    ("setting the clock's rate", lambda car: NetOperations.set_clock_rate(car, 1)),
    ("setting the clock", lambda car: NetOperations.set_clock(car, Clock.real())),
])
def test_a9_the_programs_own_advance_rate_and_clock_stay_refused_at_a_net_inside(act: str, asked: Any):
    yard = Yard().park([], [])
    with pytest.raises(ValueError) as refused:
        asked(yard.car)
    assert str(refused.value) == (
        f"{act} of net '#{yard.car.net_id}' is refused: the net is inside another and goes by the clock of the outermost "
        f"net, which is moved through that net"
    )
    assert yard.minute == 0 and NetOperations.clock_rate(yard.net) == 0


@MODES
def test_a10_b8_a_run_of_the_outermost_net_and_an_advance_pass_the_horizon(mode: ExecutionMode):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4, 2), more=(*yard.timer("Ring", 6),), horizon=up_to(5))
    assert said(yard.run(10, mode, yard.net)) == (True, None)
    assert yard.story == [("Strip", 4), ("Ring", 6), ("Strip", 8)] and yard.minute == 10
    NetOperations.advance(yard.net, by=MINUTE)
    assert yard.minute == 11


@MODES
def test_it_goes_by_the_whole_tree_from_a_net_two_levels_inside(mode: ExecutionMode):
    yard = Yard()
    radio = NetOperations.build(yard.timer("Tune", 3), exposed=True)
    yard.park([], [Place("Radios", Net, [radio], nested=True), *yard.timer("Strip", 5)], horizon=up_to(9))
    assert said(yard.run(4, mode, radio)) == (True, None) and yard.minute == 4
    assert said(yard.run(10, mode, radio)) == (
        False, due(f"transition 'Strip' of net '#{yard.car.net_id}'", 5, past=True),
    )
    assert yard.story == [("Tune", 3)] and yard.minute == 5


@MODES
def test_a_net_taken_out_of_the_tree_moves_its_own_clock_alone(mode: ExecutionMode):
    yard = Yard()
    yard.park(yard.timer("Strip", 4), more=(*yard.timer("Ring", 2),), horizon=NOT_AT_ALL)
    NestedNets.take(yard.net, "Cars")
    assert said(yard.run(10, mode)) == (True, None) and yard.story == [("Strip", 4)]
    assert NetOperations.now(yard.car) == at(10) and yard.minute == 0


# --- B: the horizon ---


@MODES
@pytest.mark.parametrize("horizon, minute, story, waits", [
    pytest.param(up_to(5), 5, [("Strip", 4)], 8, id="b2, up to 09:05"),
    pytest.param(up_to(30), 10, [("Strip", 4), ("Strip", 8)], None, id="b3, past the run's instant"),
    pytest.param(up_to(4), 4, [("Strip", 4)], 8, id="b2, at a due instant"),
    pytest.param(HorizonForRunsInside.up_to(at(5) + datetime.timedelta(microseconds=1700)), 5 + 1 / 60000,
                 [("Strip", 4)], 8, id="b2, between two milliseconds"),
    pytest.param(NOT_AT_ALL, 0, [], 4, id="b4, not at all"),
    pytest.param(up_to(-10), 0, [], 4, id="b5, before the reading"),
])
def test_b_it_moves_the_clock_no_further_than_the_horizon(
    horizon: HorizonForRunsInside, minute: float, story: list, waits: Optional[int], mode: ExecutionMode,
):
    """What is due at the reading, ``Wash``, is done whatever the horizon is."""
    yard = Yard()
    yard.park([], [*yard.timer("Wash", 0), *yard.timer("Strip", 4, 2)], horizon=horizon)
    summary = yard.run(10, mode)
    assert yard.story == [("Wash", 0), *story] and NetOperations.now(yard.net) == at(0) + minute * MINUTE
    assert said(summary) == ((True, None) if waits is None else (False, due("transition 'Strip'", waits)))


@MODES
def test_b4_what_is_due_around_before_the_horizon_is_named_and_after_it_is_not(mode: ExecutionMode):
    for horizon, named in ((up_to(7), True), (up_to(5), False)):
        yard = Yard()
        yard.park([], [], more=(*yard.timer("Ring", 6),), horizon=horizon)
        summary = yard.run(10, mode)
        assert (summary.waiting is not None) == named and yard.minute == (6 if named else 5)


@MODES
@pytest.mark.parametrize("horizon", [NOT_AT_ALL, up_to(-10)], ids=["b4, not at all", "b5, before the reading"])
def test_b_what_is_due_around_at_the_reading_is_named_though_the_run_moves_nothing(
    horizon: HorizonForRunsInside, mode: ExecutionMode,
):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4), more=(*yard.timer("Ring", 0),), horizon=horizon)
    assert said(yard.run(10, mode)) == (False, due(f"transition 'Ring' of net '#{yard.net.net_id}'", 0, past=True))


@MODES
def test_b_what_comes_due_as_the_program_moves_the_clock_during_a_round_is_done(
    mode: ExecutionMode, monkeypatch: pytest.MonkeyPatch,
):
    """The program advances the clock to ``Strip``'s instant while the run's first round goes."""
    yard = Yard()
    yard.park([], yard.timer("Strip", 4))
    lands = runtime._land_returned

    async def moved(ctx: RunContext, *given: Any, **named: Any) -> int:
        if not named.get("first") and yard.minute == 0:
            NetOperations.advance(yard.net, to=at(4))
        return await lands(ctx, *given, **named)

    monkeypatch.setattr(runtime, "_land_returned", moved)
    assert said(yard.run(10, mode)) == (True, None) and yard.story == [("Strip", 4)] and yard.minute == 10


@MODES
@pytest.mark.parametrize("before, after, minute", [
    pytest.param(up_to(5), up_to(20), 10, id="b6, to a later instant"),
    pytest.param(ANY, up_to(5), 5, id="b7, to an earlier one"),
])
def test_b_a_change_of_the_horizon_counts_from_then_on(
    before: HorizonForRunsInside, after: HorizonForRunsInside, minute: float, mode: ExecutionMode,
):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4, 2, waits=True), horizon=before)

    async def go() -> None:
        run = yard.running(yard.car, 10, mode)
        try:
            assert await asyncio.to_thread(yard.begun.acquire, True, 5), "Strip never launched"
            assert yard.minute == 4 and not run.done()
            NetOperations.set_horizon_for_runs_inside(yard.net, after)
        finally:
            yard.gate.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())
    assert yard.minute == minute and yard.story == [("Strip", 4), ("Strip", 8)][:1 if minute == 5 else 2]


# --- C: firings around the run's net ---


@MODES
@pytest.mark.parametrize("asynchronous", [False, True], ids=["on a thread", "async"])
def test_c1_the_clock_is_not_moved_while_a_function_runs_around(asynchronous: bool, mode: ExecutionMode):
    """``Weigh``, in the yard, has a deadline at 09:05, which the run would pass."""
    yard = Yard()
    opened: list[asyncio.Event] = []

    def weigh(truck: int) -> int:
        yard.begun.release()
        assert yard.gate.wait(5), "the test never opened the gate"
        return truck

    async def weighs(truck: int) -> int:
        await opened[0].wait()
        return truck

    yard.park([], yard.timer("Strip", 8), more=(
        Place("Trucks", int, [1]), Place("Weighed", int),
        Transition("Weigh", weighs if asynchronous else weigh, net_time_deadline=Timings.after(5 * MINUTE),
                   inputs=[Arcs.take("truck", "Trucks")], outputs=[Arcs.output("weighed", "Weighed")]),
    ))

    async def go() -> None:
        opened.append(asyncio.Event())
        weigh = await fired(yard.net, "Weigh")
        run = yard.running(yard.car, 10, mode)
        try:
            await looks()
            assert yard.minute == 0 and not run.done() and weigh.outcome is None
        finally:
            yard.gate.set()
            opened[0].set()
        summary = await asyncio.wait_for(run, 5)
        assert weigh.outcome is not None and weigh.outcome.landed, "the run landed it"
        assert said(summary) == (True, None) and yard.story == [("Strip", 8)] and yard.minute == 10
        assert summary.counts.landed == 1, "that of the yard is none of the run's"

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("why", ["not at all", "no instant", "the instant is the reading"])
def test_c1_a_run_that_would_not_move_the_clock_waits_for_no_function_around(why: str, mode: ExecutionMode):
    yard = Yard()
    yard.park([], yard.timer("Strip", 8), more=(*yard.timer("Weigh", 0, waits=True),),
              horizon=NOT_AT_ALL if why == "not at all" else None)

    async def go() -> None:
        weigh = await fired(yard.net, "Weigh")
        try:
            until = {"not at all": 10, "no instant": None, "the instant is the reading": 0}[why]
            summary = await asyncio.wait_for(yard.running(yard.car, until, mode), 5)
            assert said(summary) == (False, due("transition 'Strip'", 8)) and weigh.outcome is None and yard.minute == 0
        finally:
            yard.gate.set()
        await NetOperations.wait(yard.net, [weigh])

    asyncio.run(go())


@MODES
def test_c1_the_program_may_move_the_clock_while_the_run_waits(mode: ExecutionMode):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4), more=(*yard.timer("Weigh", 0, waits=True),))

    async def go() -> None:
        weigh = await fired(yard.net, "Weigh")
        run = yard.running(yard.car, 10, mode)
        try:
            await looks()
            NetOperations.advance(yard.net, to=at(4))
            await looks()
            # ``Weigh``'s thread may have yet to begin, and so to tell its story.
            assert [each for each in yard.story if each[0] == "Strip"] == [("Strip", 4)]
            assert not run.done() and yard.minute == 4
        finally:
            yard.gate.set()
        await asyncio.wait_for(run, 5)
        assert weigh.outcome is not None and weigh.outcome.landed and yard.minute == 10

    asyncio.run(go())


def city(holds: str, **declared: Any) -> City:
    """``Move`` holds the net the run goes in, is declined, and is tried again five minutes on."""
    return City(holds, declines=True, tries=2, wait_between_tries=Timings.after(5 * MINUTE), **declared)


@MODES
@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
@pytest.mark.parametrize("deep", [False, True], ids=["the net held", "a net inside it"])
@pytest.mark.parametrize("holds", HOLDS)
def test_c2_it_moves_the_clock_to_the_next_try_of_a_firing_that_holds_its_net(
    holds: str, deep: bool, inline: bool, mode: ExecutionMode,
):
    async def go() -> None:
        yard = city(holds, deep=deep, inline=inline)
        tried: list[datetime.datetime] = []
        NetOperations.observe(
            yard.net, lambda event, *_where: tried.append(event.launched_at) if isinstance(event, TryLaunched) else None,
        )
        run = held_nets.running(yard.ran, mode, held_nets.NINE + 10 * MINUTE)
        [move] = await yard.held(run)
        summary = await asyncio.wait_for(run, 5)
        assert move.outcome is not None and move.outcome.kind == "transition_function"
        assert tried == [held_nets.NINE + 5 * MINUTE] and NetOperations.now(yard.net) == held_nets.NINE + 10 * MINUTE
        assert summary.quiesced and yard.done() == JOBS

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("until, horizon, minute", [
    pytest.param(3, None, 3, id="c3, its instant comes first"),
    pytest.param(10, up_to(0), 3, id="c3, the horizon comes first"),
    pytest.param(None, None, 0, id="c4, no instant"),
])
@pytest.mark.parametrize("holds", HOLDS)
def test_c_it_ends_held_where_it_may_not_move_the_clock_to_that_try(
    holds: str, until: Optional[float], horizon: Optional[HorizonForRunsInside], minute: float, mode: ExecutionMode,
):
    nine = held_nets.NINE

    async def go() -> None:
        yard = city(holds, inline=True)
        if horizon is not None:
            NetOperations.set_horizon_for_runs_inside(yard.net, HorizonForRunsInside.up_to(nine + 3 * MINUTE))
        run = held_nets.running(yard.ran, mode, None if until is None else nine + until * MINUTE)
        [move] = await yard.held(run)
        summary = await asyncio.wait_for(run, 5)
        assert move.between_tries and yard.done() == BEFORE and NetOperations.now(yard.net) == nine + minute * MINUTE
        waiting = summary.waiting
        assert not summary.quiesced and isinstance(waiting, HeldWaiting)
        assert (waiting.holder.firing, waiting.holder.transition, waiting.holder.state) == (move.id, "Move", "reads" if holds == "reads its token" else "between_tries")

    asyncio.run(go())


@MODES
def test_c_a_reservation_that_holds_its_net_too_is_waited_for_as_ever(mode: ExecutionMode):
    """What ends a reservation is a call, and not the clock."""
    async def go() -> None:
        yard = City("reads its token", reserved=True, inline=True)
        run = held_nets.running(yard.ran, mode, held_nets.NINE + 10 * MINUTE)
        await yard.held(run)
        assert not run.done() and NetOperations.now(yard.net) == held_nets.NINE
        await NetOperations.cancel(yard.net, "Move")
        assert (await asyncio.wait_for(run, 5)).quiesced and yard.done() == JOBS
        assert NetOperations.now(yard.net) == held_nets.NINE + 10 * MINUTE

    asyncio.run(go())


@MODES
def test_c_a_try_that_holds_its_net_is_due_and_waits_for_a_thread_is_waited_for(mode: ExecutionMode):
    """``Tow`` holds the car and is declined, its next try due at once; ``Weigh`` has the one
    thread by then. The run was given no instant."""
    yard, tries, refuse = Yard(), [], threading.Event()

    def tow(car: Net) -> None:
        tries.append(car)
        if len(tries) == 1:
            assert refuse.wait(5), "the test never let it go"
            raise ValueError("declined")

    yard.park(jobs(), more=(
        Transition("Tow", tow, inputs=[Arcs.read("car", "Cars")], tries=2, wait_between_tries=Timings.after(0 * MINUTE)),
        *yard.timer("Weigh", 0, waits=True),
    ))

    async def go() -> None:
        started, declined = asyncio.Event(), asyncio.Event()
        NetOperations.observe(yard.car, lambda *_told: started.set())
        NetOperations.observe(yard.net, lambda event, *_where: declined.set() if isinstance(event, TryFailed) else None)
        run = yard.running(yard.car, None, mode, threads=1)
        try:
            await started.wait()
            towing = await NetOperations.fire(yard.net, "Tow", threads=2)
            weighing = await NetOperations.fire(yard.net, "Weigh", threads=2)
            assert towing is not None and weighing is not None
            await looks()
            assert not run.done()
            refuse.set()
            await asyncio.wait_for(declined.wait(), 5)
            await looks()
            assert towing.between_tries and not run.done() and len(tries) == 1 and weighing.outcome is None
        finally:
            refuse.set()
            yard.gate.set()
        summary = await asyncio.wait_for(run, 5)
        assert towing.outcome is not None and towing.outcome.landed and len(tries) == 2
        assert summary.quiesced and len(yard.car.place("Done").tokens) == JOBS

    asyncio.run(go())


class Orders:
    """In the yard, ``Charge`` is declined once and tried again five minutes on. It holds no car."""

    def __init__(self, yard: Yard, **declared: Any) -> None:
        self.at: list[int] = []

        def charge(order: int) -> int:
            self.at.append(order)
            if len(self.at) == 1:
                raise ValueError("declined")
            return order

        self.nodes = [
            Place("Orders", int, [1]), Place("Paid", int),
            Transition("Charge", charge, tries=2, wait_between_tries=Timings.after(5 * MINUTE), **{
                "inline": True, "inputs": [Arcs.take("order", "Orders")], "outputs": [Arcs.output("paid", "Paid")],
                **declared,
            }),
        ]


@MODES
@pytest.mark.parametrize("inline", [True, False], ids=["inline", "on a thread"])
def test_c5_it_launches_a_try_around_at_its_instant_and_goes_on(inline: bool, mode: ExecutionMode):
    yard = Yard()
    orders = Orders(yard, inline=inline)
    yard.park([], yard.timer("Strip", 4, 2), more=(*orders.nodes,))

    async def go() -> None:
        charge = await fired(yard.net, "Charge")
        await NetOperations.wait(yard.net, [charge])
        assert charge.between_tries
        summary = await asyncio.wait_for(yard.running(yard.car, 10, mode), 5)
        assert charge.outcome is not None and charge.outcome.landed and orders.at == [1, 1]
        assert said(summary) == (True, None) and yard.story == [("Strip", 4), ("Strip", 8)] and yard.minute == 10

    asyncio.run(go())


@MODES
def test_c5_a_firing_around_that_passes_its_deadline_between_tries_fails_and_the_run_goes_on(mode: ExecutionMode):
    yard = Yard()
    orders = Orders(yard, net_time_deadline=Timings.after(2 * MINUTE))
    yard.park([], yard.timer("Strip", 4), more=(*orders.nodes,))

    async def go() -> None:
        charge = await fired(yard.net, "Charge")
        summary = await asyncio.wait_for(yard.running(yard.car, 10, mode), 5)
        assert charge.outcome is not None and charge.outcome.kind == "deadline_passed" and orders.at == [1]
        assert said(summary) == (True, None) and yard.story == [("Strip", 4)] and yard.minute == 10

    asyncio.run(go())


@MODES
def test_c5_a_try_around_that_is_due_and_waits_for_a_thread_is_waited_for(mode: ExecutionMode):
    """``Weigh``, beside it in the yard, has the one thread as its instant comes."""
    yard = Yard()
    orders = Orders(yard, inline=False)
    yard.park([], [], more=(*orders.nodes, *yard.timer("Weigh", 0, waits=True)))

    async def go() -> None:
        charge = await fired(yard.net, "Charge")
        await NetOperations.wait(yard.net, [charge])
        await fired(yard.net, "Weigh")
        NetOperations.advance(yard.net, to=at(5))
        run = yard.running(yard.car, 10, mode, threads=1)
        try:
            await looks()
            assert not run.done() and charge.between_tries and yard.minute == 5
        finally:
            yard.gate.set()
        assert said(await asyncio.wait_for(run, 5)) == (True, None) and yard.minute == 10
        assert charge.outcome is not None and charge.outcome.landed

    asyncio.run(go())


@MODES
def test_c_a_try_around_whose_net_is_held_is_something_the_run_cannot_do(mode: ExecutionMode):
    """``Tow``, reserved, reads the yard's token, so ``Charge`` in the yard is not tried. The car
    itself is held by it too, and has nothing to launch."""
    yard = Yard()
    orders = Orders(yard)
    yard.park([], jobs(), more=(*orders.nodes,))
    town = NetOperations.build([
        Place("Yards", Net, [yard.net], nested=True, stepping="passive"),
        Transition("Tow", lambda yard: None, inputs=[Arcs.read("yard", "Yards")], waits_for_launch=True),
    ], exposed=True, clock=Clock.simulated(NINE))

    async def go() -> None:
        await fired(yard.net, "Charge")
        all_done = asyncio.Event()
        NetOperations.observe(
            yard.car, lambda *_told: all_done.set() if len(yard.car.place("Done").tokens) == JOBS else None,
        )
        run = yard.running(yard.car, 10, mode)
        await all_done.wait()
        assert not run.done() and yard.minute == 0
        tow = await fired(town, "Tow")
        summary = await asyncio.wait_for(run, 5)
        assert tow.reserved and orders.at == [1] and NetOperations.now(town) == at(5)
        assert isinstance(summary.waiting, ClockWaiting) and not summary.quiesced
        assert (summary.waiting.what, summary.waiting.at) == ("try", at(5))
        assert f"the next try of firing 1 of transition 'Charge' of net '#{yard.net.net_id}'" in summary.waiting.words

    asyncio.run(go())


# --- D: a clock that moves ---


@MODES
def test_d1_on_a_clock_that_moves_neither_the_horizon_nor_what_is_due_around_ends_it(mode: ExecutionMode):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4, 2), more=(*yard.timer("Ring", 2),), rate=1, horizon=NOT_AT_ALL)

    async def go() -> None:
        run = yard.running(yard.car, 10, mode)
        for minutes in (4, 4, 2):
            await looks()
            assert not run.done()
            yard.source.move_on(minutes * MINUTE)
        assert said(await asyncio.wait_for(run, 5)) == (True, None)
        assert yard.story == [("Strip", 4), ("Strip", 8)] and yard.minute == 10

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("asked_of", ["the car", "the yard"])
@pytest.mark.parametrize("around", [False, True], ids=["nothing due around", "something due around"])
def test_d2_brought_to_a_stand_the_clock_is_moved_by_the_run_from_then_on(
    around: bool, asked_of: str, mode: ExecutionMode,
):
    """The run sleeps to 09:04 as the rate is set to 0, a minute in."""
    yard = Yard()
    yard.park([], yard.timer("Strip", 4, 2), more=(*(yard.timer("Ring", 6) if around else ()),), rate=1, horizon=up_to(9))

    async def go() -> None:
        run = yard.running(yard.car if asked_of == "the car" else yard.net, 10, mode)
        await looks()
        yard.source.move_on(MINUTE)
        await looks()
        assert yard.story == [] and not run.done()
        NetOperations.set_clock_rate(yard.net, 0)
        await asyncio.wait_for(run, 5)

    asyncio.run(go())
    if asked_of == "the yard":
        assert yard.minute == 10 and len(yard.story) == 2 + around
    elif around:
        assert yard.minute == 6 and yard.story == [("Strip", 4)]
    else:
        assert yard.minute == 9 and yard.story == [("Strip", 4), ("Strip", 8)]


@MODES
def test_d2_brought_to_a_stand_a_run_that_goes_on_until_stopped_makes_no_round_for_it(
    mode: ExecutionMode, monkeypatch: pytest.MonkeyPatch,
):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4), rate=1)
    rounds: list[RunContext] = []
    looks_at = runtime._launch_due
    monkeypatch.setattr(runtime, "_launch_due", lambda ctx, *given, **named: rounds.append(ctx) or looks_at(ctx, *given, **named))

    async def go() -> None:
        stop = asyncio.Event()
        run = asyncio.ensure_future(Runner.run_indefinitely(RunContext(net=yard.net, mode=mode, stop=stop)))
        await looks()
        made = len(rounds)
        NetOperations.set_clock_rate(yard.net, 0)
        await looks()
        assert len(rounds) == made and not run.done()
        stop.set()
        await asyncio.wait_for(run, 5)

    asyncio.run(go())


@MODES
@pytest.mark.parametrize("asked_of", ["the car", "the yard"])
def test_d2_brought_to_a_stand_a_run_with_no_instant_is_at_rest(asked_of: str, mode: ExecutionMode):
    yard = Yard()
    yard.park([], yard.timer("Strip", 4), rate=1)

    async def go() -> None:
        run = yard.running(yard.car if asked_of == "the car" else yard.net, None, mode)
        await looks()
        assert not run.done()
        NetOperations.set_clock_rate(yard.net, 0)
        summary = await asyncio.wait_for(run, 5)
        assert isinstance(summary.waiting, ClockWaiting) and yard.story == [] and yard.minute == 0

    asyncio.run(go())
