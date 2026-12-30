"""An arc that only passes its tokens on takes a token while a function runs in a net the
token carries, at any depth, where its transition has one try and does not wait for its
launch; every other arc waits (rules/enabling.md 8). While the moving firing has the token,
or its abandoned function keeps it, nothing lands or fails in those nets, and the function
inside runs on; then the work lands in the net where the token is (rules/nets-inside-nets.md
20). A player carries a net whose ``Load`` runs at a gate; ``Assign`` moves the player. No
test sleeps: functions wait at gates, and time is moved by hand."""

import asyncio
import datetime
import threading
from typing import Any, Callable, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, ClockWaiting, Counts, ExecutionMode, Failed, Firing, FiringCounts, FreeTokenWaiting,
    HeldByFiringError, Landed, Launched, ManualTime, Nested, NestedNets, Net, NetOperations, PassOn, Place, Port, Results, RunContext, Runner,
    SubnetPlace, ThreadLimits, Timings, Transition, TransitionStatuses, TryFailed, TryLaunched,
)
from petritype.core.firings import Flights
from petritype.core.net_components import (
    CarrierBusyError, DeadlinePassedError, Firable, NetHeldError, TimedOutError, TransitionFailedError,
    WaitingForThreadError,
)
from tests.test_a_concurrent_run_launches_in_every_net_it_fires_in import Rounds

NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
MODES = pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
TAKE_TURNS = "take_turns"


class Work:
    """A function on a thread that says as it begins and goes on once let through; the
    first ``fails`` of its calls raise."""

    def __init__(self, gives: Callable[[Any], Any] = lambda handed: handed, fails: int = 0) -> None:
        self.begun, self.go = threading.Semaphore(0), threading.Semaphore(0)
        self.gives, self.fails, self.calls = gives, fails, 0

    def __call__(self, x: Any) -> Any:
        self.calls += 1
        self.begun.release()
        assert self.go.acquire(timeout=10), "the test never let the function through"
        if self.calls <= self.fails:
            raise ValueError("the load failed")
        return self.gives(x)

    def __deepcopy__(self, _memo: dict) -> "Work":
        return self

    async def has_begun(self) -> None:
        assert await asyncio.to_thread(self.begun.acquire, True, 10), "the function never began"


async def returned(firing: Firing) -> None:
    """Until the transition function of ``firing`` has come to something, landing nothing."""
    flight = firing._flight
    assert flight is not None and flight.firing_ids.running is not None
    loop = asyncio.get_running_loop()
    ended: asyncio.Future = loop.create_future()
    if flight.firing_ids.running.wake_on(loop, ended):
        await asyncio.wait_for(ended, 10)
    assert flight.done is not None


def player(load: Any, asks: tuple = (1,), **declared: Any) -> Net:
    """A net whose ``Load`` runs ``load``."""
    return NetOperations.build([
        Place("Ask", int, list(asks), port=True), Place("Data", int, port=True),
        Transition("Load", load, inputs=[Arcs.take("x", "Ask")], outputs=[Arcs.output("y", "Data")], **declared),
    ], template="Player")


def deeper(net: Net, depth: int) -> Net:
    for _ in range(depth):
        net = NetOperations.build([Place("Seats", Net, [net], nested=True, port=True, stepping=TAKE_TURNS)], template="Team")
    return net


def pass_on(x: Any) -> PassOn:
    return PassOn(x)


def passing_on(x: Any) -> PassOn:
    """``pass_on``, for a transition that runs it on a thread."""
    return PassOn(x)


def assign(function: Any = pass_on, **declared: Any) -> Transition:
    if function is pass_on:
        declared = {"inline": True, **declared}
    return Transition("Assign", function, inputs=[Arcs.take("x", "Waiting")],
                      outputs=[Arcs.output("q", "Lobby", passes_on="x")], **declared)


def hall(carried: Net, *more: Any, stepping: str = "passive", lobby: str = "passive", **build: Any) -> Net:
    """A net where the player waits, and the lobby ``Assign`` moves it to; both passive
    unless said, so that only the program fires the player's net."""
    return NetOperations.build([
        Place("Waiting", Net, [carried], nested=True, stepping=stepping), Place("Lobby", Net, nested=True, stepping=lobby),
        Place("Out", int), *(more or (assign(),)),
    ], exposed=True, **build)


def heard(net: Net) -> list[tuple[str, Any, tuple[str, ...]]]:
    """Each event of a firing told from now on, by its class: its transition and the places
    on the way to its net."""
    told: list[tuple[str, Any, tuple[str, ...]]] = []

    def observer(event: Any, path: Any, _net: Net) -> None:
        inner = event.event if isinstance(event, Nested) else event
        if isinstance(inner, (Launched, Landed, Failed, TryFailed, TryLaunched)):
            told.append((type(inner).__name__, inner.transition, tuple(step.place for step in path)))

    NetOperations.observe(net, observer)
    return told


def tokens(net: Net, place: str) -> list[Any]:
    return list(net.place(place).tokens)


async def moving(net: Net, move: Optional[Work] = None) -> Firing:
    """``Assign`` launched, its function begun where it is a ``Work``."""
    firing = await NetOperations.fire(net, "Assign")
    assert firing is not None
    if move is not None:
        await move.has_begun()
    return firing


# --- the move -------------------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("depth", [0, 1, 2])
async def test_an_output_arc_that_passes_the_token_on_moves_it_and_the_work_lands_where_it_then_is(depth):
    load = Work()
    work = player(load)
    carried = deeper(work, depth)
    net = hall(carried)
    told = heard(net)
    loading = await NetOperations.fire(work, "Load")
    assert TransitionStatuses.of(net, "Assign").enabling.enabling_degree == 1
    assert (await NetOperations.fire(net, "Assign", wait=True)).outcome.landed
    assert tokens(net, "Waiting") == [] and tokens(net, "Lobby") == [carried] and loading.outcome is None
    load.go.release()
    await NetOperations.wait(work, [loading])
    assert loading.outcome.landed and tokens(work, "Data") == [1]
    seats = ("Seats",) * depth
    assert told == [
        ("Launched", "Load", ("Waiting", *seats)), ("Launched", "Assign", ()), ("Landed", "Assign", ()),
        ("Landed", "Load", ("Lobby", *seats)),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("way", ["into a port", "out of a port"])
async def test_a_token_moves_through_a_port_with_the_work_inside(way):
    load = Work()
    work = player(load)
    into = way == "into a port"
    room = NetOperations.build([Place("Door", Net, [] if into else [work], nested=True, port=True, stepping="passive")])
    here, there = ("Hall", Port("Room", "Door")) if into else (Port("Room", "Door"), "Hall")
    net = NetOperations.build([
        Place("Hall", Net, [work] if into else [], nested=True, stepping="passive"), SubnetPlace("Room", room),
        Transition("Assign", pass_on, inline=True, inputs=[Arcs.take("x", here)],
                   outputs=[Arcs.output("q", there, passes_on="x")]),
    ], exposed=True)
    told = heard(net)
    loading = await NetOperations.fire(work, "Load")
    await NetOperations.fire(net, "Assign")
    assert tokens(room, "Door") == ([work] if into else []) and tokens(net, "Hall") == ([] if into else [work])
    load.go.release()
    await returned(loading)
    assert await NetOperations.catch_up(work) == [loading] and tokens(work, "Data") == [1]
    old, new = (("Hall",), ("Room", "Door")) if into else (("Room", "Door"), ("Hall",))
    assert [told[0], told[-1]] == [("Launched", "Load", old), ("Landed", "Load", new)]


def board(p: Net, b: Net) -> PassOn:
    NestedNets.put(b, "Seats", [PassOn(p)])
    return PassOn(b)


def boarding() -> Transition:
    return Transition("Assign", board, inline=True, inputs=[
        Arcs.take("p", "Waiting"), Arcs.take("b", "Buses", reaches=[Arcs.reach("Seats", passes_on="p")]),
    ], outputs=[Arcs.output("b", "Buses", passes_on="b")])


def same(x: int) -> int:
    return x


def bus(load: Any = same) -> Net:
    return NetOperations.build([
        Place("Seats", Net, nested=True, port=True, stepping="passive"), Place("Fares", int, [1], port=True),
        Place("Paid", int), Transition("Pay", load, inputs=[Arcs.take("x", "Fares")], outputs=[Arcs.output("y", "Paid")]),
    ], template="Bus")


@pytest.mark.asyncio
async def test_a_reach_entry_moves_the_token_into_the_net_of_another_with_the_work_inside():
    load = Work()
    work, the_bus = player(load), bus()
    net = hall(work, Place("Buses", Net, [the_bus], nested=True, stepping="passive"), boarding())
    told = heard(net)
    loading = await NetOperations.fire(work, "Load")
    boarded = await NetOperations.fire(net, "Assign")
    assert boarded.outcome.landed, boarded.outcome
    assert tokens(the_bus, "Seats") == [work]
    load.go.release()
    await returned(loading)
    assert await NetOperations.catch_up(work) == [loading] and tokens(work, "Data") == [1]
    assert told[-1] == ("Landed", "Load", ("Buses", "Seats"))


@pytest.mark.asyncio
async def test_a_reach_entry_waits_while_a_firing_is_in_flight_in_the_net_it_reaches():
    pay = Work()
    the_bus = bus(pay)
    net = hall(player(Work()), Place("Buses", Net, [the_bus], nested=True, stepping="passive"), boarding())
    paying = await NetOperations.fire(the_bus, "Pay")
    with pytest.raises(CarrierBusyError) as refused:
        await NetOperations.fire(net, "Assign")
    assert refused.value.holder == "Pay"
    pay.go.release()
    await NetOperations.wait(the_bus, [paying])
    assert (await NetOperations.fire(net, "Assign")).outcome.landed


@pytest.mark.asyncio
@MODES
async def test_a_run_moves_the_token_while_the_function_inside_runs(mode):
    """The function inside goes on only once the player is in the lobby."""
    load = Work()
    work = player(load)
    net = hall(work, assign(), stepping=TAKE_TURNS, lobby=TAKE_TURNS)

    def observer(event: Any, path: Any, _net: Net) -> None:
        if isinstance(event, Landed) and event.transition == "Assign":
            load.go.release()

    told = heard(net)
    NetOperations.observe(net, observer)
    await NetOperations.fire(work, "Load")
    summary = await asyncio.wait_for(Runner.run(RunContext(net, mode=mode)), 10)
    assert [each[:2] for each in told[1:]] == [("Launched", "Assign"), ("Landed", "Assign"), ("Landed", "Load")]
    assert summary.quiesced and summary.counts.landed == 2


# --- what still waits -----------------------------------------------------------------------------------


def out(name: str = "n") -> Any:
    return Arcs.output(name, "Out")


def how_many(x: list[Net]) -> int:
    return len(x)


PASSED = Arcs.output("q", "Lobby", passes_on="x")
WAITS = {
    "consumes it": lambda: Transition("Assign", lambda x: 1, inputs=[Arcs.take("x", "Waiting")], outputs=[out()]),
    "consumes all": lambda: Transition("Assign", how_many, inputs=[Arcs.take("x", "Waiting", list_of="all")], outputs=[out()]),
    "passes on fewer": lambda: Transition(
        "Assign", lambda x: PassOn(x), inputs=[Arcs.take("x", "Waiting")],
        outputs=[Arcs.output("q", "Lobby", passes_on="x", at_least=0)]),
    "declares a reach": lambda: Transition(
        "Assign", passing_on, inputs=[Arcs.take("x", "Waiting", reaches=["Ask"])], outputs=[PASSED]),
    "cancels what is reserved": lambda: Transition(
        "Assign", passing_on, inputs=[Arcs.take("x", "Waiting", cancels_reserved=True)], outputs=[PASSED]),
    "reads it": lambda: Transition("Assign", lambda x: 1, inputs=[Arcs.read("x", "Waiting")], outputs=[out()]),
    "surveys, one at least": lambda: Transition(
        "Assign", how_many, inputs=[Arcs.read("x", "Waiting", list_of="all", at_least=1)], outputs=[out()]),
    "waits for its launch": lambda: assign(waits_for_launch=True),
    "has two tries": lambda: assign(tries=2),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("way", WAITS)
async def test_every_other_arc_and_transition_waits_and_names_the_firing_in_flight(way):
    load = Work()
    work = player(load)
    net = hall(work, WAITS[way]())
    loading = await NetOperations.fire(work, "Load")
    status = TransitionStatuses.of(net, "Assign").enabling
    assert status.enabling_degree == 0 and status.waiting_for_free_token
    with pytest.raises(CarrierBusyError) as refused:
        await NetOperations.fire(net, "Assign")
    assert refused.value.holder == "Load"
    assert (
        "a token whose net, at any depth, has a firing in flight is taken only by an arc that only passes its tokens "
        "on, of a transition that has one try and does not wait for its launch"
    ) in str(refused.value)
    waiting = NetOperations.waiting(net)
    assert isinstance(waiting, FreeTokenWaiting)
    assert (waiting.holder.firing, waiting.holder.transition, waiting.holder.state) == (loading.id, "Load", "in_flight")
    load.go.release()
    await NetOperations.wait(work, [loading])
    assert TransitionStatuses.of(net, "Assign").enabling.enabling_degree == 1


@pytest.mark.asyncio
async def test_an_arc_that_cancels_what_is_reserved_waits_beside_one_that_moves_its_token():
    load = Work()
    work, idle = player(load), player(load)
    net = hall(idle, Place("Bench", Net, [work], nested=True, stepping="passive"), Transition(
        "Assign", lambda x, y: Results(q=PassOn(x), r=PassOn(y)), inline=True,
        inputs=[Arcs.take("x", "Waiting"), Arcs.take("y", "Bench", cancels_reserved=True)],
        outputs=[PASSED, Arcs.output("r", "Bench", passes_on="y")]))
    loading = await NetOperations.fire(work, "Load")
    with pytest.raises(CarrierBusyError):
        await NetOperations.fire(net, "Assign")
    load.go.release()
    await NetOperations.wait(work, [loading])
    assert (await NetOperations.fire(net, "Assign")).outcome.landed


@pytest.mark.asyncio
async def test_the_net_s_tries_count_where_the_transition_declares_none():
    load = Work()
    work = player(load)
    net = hall(work, assign(), Transition("Move", pass_on, inline=True, tries=1, inputs=[Arcs.take("x", "Waiting")],
                                          outputs=[Arcs.output("q", "Lobby", passes_on="x")]), tries=2)
    await NetOperations.fire(work, "Load")
    with pytest.raises(CarrierBusyError):
        await NetOperations.fire(net, "Assign")
    assert (await NetOperations.fire(net, "Move")).outcome.landed
    load.go.release()


@pytest.mark.asyncio
async def test_priority_decides_between_a_transition_that_consumes_and_one_that_moves():
    """``Retire`` waits for the work inside. Above ``Assign`` it holds it back; below, the
    player is moved first and ``Retire`` loses it."""
    for priority, moved in ((1, False), (-1, True)):
        load = Work()
        work = player(load)
        retire = Transition("Retire", lambda x: 1, priority=priority, inputs=[Arcs.take("x", "Waiting")], outputs=[out()])
        net = hall(work, retire, assign())
        loading = await NetOperations.fire(work, "Load")
        await NetOperations.step(net)
        assert tokens(net, "Lobby") == ([work] if moved else [])
        load.go.release()
        await returned(loading)
        await NetOperations.step(net, wait=True)
        assert tokens(net, "Out") == ([] if moved else [1])


@pytest.mark.asyncio
async def test_a_net_held_for_a_transition_that_waits_is_moved_and_let_go_at_the_next_step():
    """``Retire``, which consumes, holds the player's net still at a step. ``Assign``, fired by
    name, moves it; a step of the hall, which finds ``Retire`` with no token, ends the hold."""
    load = Work()
    work = player(load, asks=(1, 2), auto_concurrency=2)
    net = hall(work, Transition("Retire", lambda x: 1, inputs=[Arcs.take("x", "Waiting")], outputs=[out()]), assign())
    loading = await NetOperations.fire(work, "Load")
    NetOperations.switch_off(net, "Assign")
    assert await NetOperations.step(net) == []
    NetOperations.switch_on(net, "Assign")
    assert (await NetOperations.fire(net, "Assign")).outcome.landed
    assert Firable.holder(work) is not None
    with pytest.raises(NetHeldError):
        await NetOperations.fire(work, "Load")
    assert await NetOperations.step(net) == [] and Firable.holder(work) is None
    second = await NetOperations.fire(work, "Load")
    load.go.release(2)
    await NetOperations.wait(work, [loading, second])


@pytest.mark.asyncio
async def test_a_transition_that_moves_one_token_and_waits_for_another_holds_no_net_still():
    """``Assign`` waits for a badge being read, not for the player's net, which goes on."""
    load, look = Work(), Work(lambda _badge: 1)
    work = player(load, asks=(1, 2), auto_concurrency=2)
    net = hall(
        work, Place("Badges", int, [7]), Transition("Look", look, inputs=[Arcs.read("x", "Badges")], outputs=[out()]),
        Transition("Assign", lambda x, badge: PassOn(x), inline=True, inputs=[
            Arcs.take("x", "Waiting"), Arcs.take("badge", "Badges")], outputs=[PASSED]),
    )
    loads = [await NetOperations.fire(work, "Load")]
    looking = await NetOperations.fire(net, "Look")
    assert await NetOperations.step(net) == []
    waiting = NetOperations.waiting(net)
    assert isinstance(waiting, FreeTokenWaiting) and waiting.holder.transition == "Look"
    assert Firable.holder(work) is None
    loads.append(await NetOperations.fire(work, "Load"))
    look.go.release()
    load.go.release(2)
    await NetOperations.wait(net, [looking])
    await NetOperations.wait(work, loads)


# --- while the moving firing has the token --------------------------------------------------------------


@pytest.mark.asyncio
@MODES
async def test_a_run_of_the_token_s_own_net_waits_for_the_move_before_it_lands_the_work(mode):
    """The work returns in the middle of the move. The run on the player's net neither lands
    it nor ends, and goes round no more than the changes ask."""
    load, move = Work(), Work(pass_on)
    work = player(load)
    net = hall(work, assign(move))
    told = heard(net)
    story: list[str] = []
    running = asyncio.ensure_future(Runner.run(RunContext(work, mode=mode, inbox=Rounds(story))))
    await load.has_begun()
    assigning = await moving(net, move)
    [loading] = [flight.handle for flight in work._live.values()]
    load.go.release()
    await returned(loading)
    before = len(story)
    for _ in range(50):
        await asyncio.sleep(0)
    assert loading.outcome is None and tokens(work, "Data") == [] and not running.done()
    assert len(story) - before <= 5, "it sleeps"
    move.go.release()
    summary = await asyncio.wait_for(running, 10)
    assert assigning.outcome.landed and loading.outcome.landed and summary.quiesced
    assert told[-2:] == [("Landed", "Assign", ()), ("Landed", "Load", ("Lobby",))]


@pytest.mark.asyncio
@MODES
@pytest.mark.parametrize("ends", ["its limit on launches", "its instant", "a stop"])
async def test_a_run_of_the_token_s_own_net_that_ends_lands_the_work_once_the_move_has_ended(ends, mode):
    load, move, source = Work(), Work(pass_on), ManualTime(NINE)
    work = player(load, asks=(1, 2), real_time_limit=1000)
    net = hall(work, assign(move, real_time_limit=1000), clock=Clock.simulated(NINE, rate=1, source=source))
    ctx = RunContext(work, mode=mode, stop=asyncio.Event())
    running = asyncio.ensure_future(
        Runner.run_indefinitely(ctx) if ends == "a stop"
        else Runner.run(ctx, stop_after_n_firings=1) if ends == "its limit on launches"
        else Runner.run(ctx, until=NINE + 5 * SECOND)
    )
    await load.has_begun()
    [loading] = [flight.handle for flight in work._live.values()]
    await moving(net, move)
    source.move_on(6 * SECOND)
    assert ctx.stop is not None
    ctx.stop.set()
    load.go.release()
    await returned(loading)
    for _ in range(20):
        await asyncio.sleep(0)
    assert loading.outcome is None and not running.done()
    move.go.release()
    await asyncio.wait_for(running, 10)
    assert loading.outcome.landed and tokens(work, "Ask") == [2] and tokens(net, "Lobby") == [work]


@pytest.mark.asyncio
async def test_an_inline_firing_of_a_round_whose_net_is_moved_in_that_round_lands_after_the_move():
    """The player's net has its turn first, then the hall, in one round of a concurrent run."""
    move = Work(pass_on)
    work = player(lambda x: x, inline=True)
    net = hall(work, assign(move), stepping=TAKE_TURNS)
    told = heard(net)
    NestedNets.took_own_turn(net)
    running = asyncio.ensure_future(Runner.run(RunContext(net, mode=ExecutionMode.CONCURRENT)))
    await move.has_begun()
    for _ in range(20):
        await asyncio.sleep(0)
    assert [each[:2] for each in told] == [("Launched", "Load"), ("Launched", "Assign")]
    move.go.release()
    await asyncio.wait_for(running, 10)
    assert told[2:] == [("Landed", "Assign", ()), ("Landed", "Load", ("Lobby",))]


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", ["a wait", "a wait asked of the net around", "a fire in the net around that names no transition"])
async def test_a_call_that_waits_for_the_work_waits_for_the_move_too(asked):
    load, move = Work(), Work(pass_on)
    work = player(load)
    net = hall(work, assign(move), stepping="inner_first")
    if asked.startswith("a wait"):
        on = work if asked == "a wait" else net
        calling = asyncio.ensure_future(NetOperations.wait(on, [await NetOperations.fire(work, "Load")]))
    else:
        calling = asyncio.ensure_future(NetOperations.fire(net, wait=True))
    await load.has_begun()
    while asked.startswith("a wait") and not (work._wakes or net._wakes):
        await asyncio.sleep(0)  # it waits, before the move begins
    [loading] = [flight.handle for flight in work._live.values()]
    await moving(net, move)
    load.go.release()
    await returned(loading)
    for _ in range(20):
        await asyncio.sleep(0)
    assert not calling.done() and loading.outcome is None
    move.go.release()
    await asyncio.wait_for(calling, 10)
    assert loading.outcome.landed and tokens(net, "Lobby") == [work]


@pytest.mark.asyncio
async def test_the_call_that_lands_the_move_lands_the_work_that_has_returned():
    load, move = Work(), Work(pass_on)
    work = player(load)
    net = hall(work, assign(move))
    loading = await NetOperations.fire(work, "Load")
    assigning = await moving(net, move)
    load.go.release()
    await returned(loading)
    assert await NetOperations.catch_up(net) == [] and loading.outcome is None
    move.go.release()
    await returned(assigning)
    await NetOperations.catch_up(net)
    assert assigning.outcome.landed and loading.outcome.landed


@pytest.mark.asyncio
async def test_a_wait_for_a_return_passes_over_work_that_cannot_land():
    load, move = Work(), Work(pass_on)
    work = player(load)
    net = hall(work, assign(move))
    loading = await NetOperations.fire(work, "Load")
    await moving(net, move)
    load.go.release()
    await returned(loading)
    for asked in (net, work):
        returning = asyncio.ensure_future(NetOperations.until_returned(asked))
        for _ in range(10):
            await asyncio.sleep(0)
        assert not returning.done()
        returning.cancel()
    returning = asyncio.ensure_future(NetOperations.until_returned(work))
    await asyncio.sleep(0)
    move.go.release()
    await asyncio.wait_for(returning, 10)
    await NetOperations.catch_up(net)
    assert loading.outcome.landed


def out_of_time(source: ManualTime, move: Any, work: Net, **declared: Any) -> Net:
    return hall(work, assign(move, real_time_limit=10, **declared), clock=Clock.simulated(NINE, source=source))


@pytest.mark.asyncio
async def test_work_waits_for_an_abandoned_moving_function_that_keeps_the_token():
    load, move, source = Work(), Work(pass_on), ManualTime(NINE)
    work = player(load, real_time_limit=1000)
    net = out_of_time(source, move, work)
    loading = await NetOperations.fire(work, "Load")
    await load.has_begun()
    assigning = await moving(net, move)
    source.move_on(10 * SECOND)
    await NetOperations.catch_up(net)
    assert assigning.outcome.kind == "timed_out" and tokens(net, "Waiting") == [work]
    load.go.release()
    await returned(loading)
    await NetOperations.catch_up(net)
    assert loading.outcome is None and tokens(work, "Data") == []
    assert not Flights.any_returned(net), "nothing a call could land"
    [record] = AbandonedFunctions.of(net)
    move.go.release()
    await AbandonedFunctions.returned(record)
    await NetOperations.catch_up(net)
    assert loading.outcome.landed and tokens(work, "Data") == [1]


@pytest.mark.asyncio
@MODES
@pytest.mark.parametrize("limit", [None, 0], ids=["free to launch", "at its limit on launches"])
async def test_a_run_waits_for_an_abandoned_moving_function_with_work_in_flight_inside(limit, mode):
    """``Assign``'s failure switches it off, so the run goes on: it waits for its function to
    return, and lands the work."""
    load, move, source = Work(), Work(pass_on), ManualTime(NINE)
    work = player(load, real_time_limit=1000)
    net = out_of_time(source, move, work, switched_off_when_failed=True)
    loading = await NetOperations.fire(work, "Load")
    await load.has_begun()
    assigning = await moving(net, move)
    story: list[str] = []
    running = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode, inbox=Rounds(story)), stop_after_n_firings=limit))
    source.move_on(10 * SECOND)
    while assigning.outcome is None:
        await asyncio.sleep(0)
    load.go.release()
    await returned(loading)
    before = len(story)
    for _ in range(50):
        await asyncio.sleep(0)
    assert loading.outcome is None and not running.done() and len(story) - before <= 5
    move.go.release()
    await asyncio.wait_for(running, 10)
    assert loading.outcome.landed


@pytest.mark.asyncio
@MODES
async def test_a_run_that_ends_leaves_work_in_a_net_an_abandoned_function_keeps_in_flight(mode):
    load, move, source = Work(), Work(pass_on), ManualTime(NINE)
    work = player(load, real_time_limit=1000)
    net = out_of_time(source, move, work)
    loading = await NetOperations.fire(work, "Load")
    await load.has_begun()
    await moving(net, move)
    running = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
    source.move_on(10 * SECOND)
    with pytest.raises(TransitionFailedError) as failed:
        await asyncio.wait_for(running, 10)
    assert isinstance(failed.value.__cause__, TimedOutError)
    assert loading.outcome is None
    [record] = AbandonedFunctions.of(net)
    load.go.release()
    move.go.release()
    await returned(loading)
    await AbandonedFunctions.returned(record)
    await NetOperations.catch_up(net)
    assert loading.outcome.landed


@pytest.mark.asyncio
async def test_the_thread_of_the_function_inside_stays_counted_while_the_token_is_taken():
    load, move = Work(), Work(pass_on)
    work = player(load)
    net = hall(work, assign(move), Place("Jobs", int, [1]),
               Transition("Job", lambda x: x, inputs=[Arcs.take("x", "Jobs")], outputs=[out()]))
    loading = await NetOperations.fire(work, "Load", threads=2)
    await moving(net, move)
    assert ThreadLimits.in_flight_of(net) == {1: 2}
    load.go.release()
    await returned(loading)
    with pytest.raises(WaitingForThreadError):
        await NetOperations.fire(net, "Job")
    move.go.release()
    [assigning] = [flight.handle for flight in net._live.values()]
    await NetOperations.wait(net, [assigning])
    await NetOperations.catch_up(net)
    assert ThreadLimits.in_flight_of(net) == {}
    assert (await NetOperations.fire(net, "Job", wait=True)).outcome.landed


@pytest.mark.asyncio
async def test_with_a_thread_limit_of_1_an_inline_move_goes_ahead_and_one_on_a_thread_waits():
    load = Work()
    work = player(load)
    net = hall(work, assign(passing_on), Transition(
        "Slip", pass_on, inline=True, inputs=[Arcs.take("x", "Waiting")], outputs=[Arcs.output("q", "Lobby", passes_on="x")]))
    loading = await NetOperations.fire(work, "Load", threads=1)
    with pytest.raises(WaitingForThreadError):
        await NetOperations.fire(net, "Assign")
    assert (await NetOperations.fire(net, "Slip")).outcome.landed
    assert ThreadLimits.in_flight_of(net) == {1: 1}
    load.go.release()
    await NetOperations.wait(work, [loading])


@pytest.mark.asyncio
async def test_what_the_function_inside_returned_in_time_stays_in_time():
    load, move, source = Work(), Work(pass_on), ManualTime(NINE)
    work = player(load, real_time_limit=5, net_time_deadline=Timings.after(5 * SECOND))
    net = hall(work, assign(move, real_time_limit=1000), clock=Clock.simulated(NINE, rate=1, source=source))
    loading = await NetOperations.fire(work, "Load")
    await load.has_begun()
    assigning = await moving(net, move)
    source.move_on(4 * SECOND)
    load.go.release()
    await returned(loading)
    source.move_on(4 * SECOND)
    await NetOperations.catch_up(net)
    assert loading.outcome is None
    assert not isinstance(NetOperations.waiting(net), ClockWaiting), "nothing there is late"
    move.go.release()
    await returned(assigning)
    await NetOperations.catch_up(net)
    assert loading.outcome.landed


@pytest.mark.asyncio
@pytest.mark.parametrize("function", ["runs on", "returned late", "raised late"])
@pytest.mark.parametrize("holds", ["the firing", "its abandoned function"])
async def test_a_limit_passed_meanwhile_fails_the_work_at_the_first_landing_after_and_names_who_held_it(holds, function):
    load, move, source = Work(fails=1 if function == "raised late" else 0), Work(pass_on), ManualTime(NINE)
    work = player(load, real_time_limit=5)
    net = hall(work, assign(move, real_time_limit=8 if holds != "the firing" else 1000),
               clock=Clock.simulated(NINE, source=source))
    loading = await NetOperations.fire(work, "Load")
    await load.has_begun()
    assigning = await moving(net, move)
    source.move_on(9 * SECOND)
    if function != "runs on":
        load.go.release()
        await returned(loading)
    await NetOperations.catch_up(net)
    assert loading.outcome is None and AbandonedFunctions.of(work) == ()
    move.go.release()
    if holds == "the firing":
        await returned(assigning)
        who = f"firing 1 of transition 'Assign' of net '#{net.net_id}'"
    else:
        [record] = AbandonedFunctions.of(net)
        await AbandonedFunctions.returned(record)
        who = f"the function of firing 1 of transition 'Assign' of net '#{net.net_id}', abandoned when its firing ran out of time,"
    await NetOperations.catch_up(net)
    assert loading.outcome is not None and loading.outcome.kind == "timed_out"
    error = loading.outcome.error.__cause__
    assert isinstance(error, TimedOutError)
    late = "its limit passed 5 s after its launch, and it failed late, since"
    assert str(error) == "firing 1 of transition 'Load' ran out of its real_time_limit of 5 s: " + {
        "runs on": "its function, abandoned, has not returned, and no net launches beside it until it returns; " + late,
        "returned late": f"it ended late, and its result is refused; {late}",
        "raised late": "it failed late, since",
    }[function] + f" {who} held its net"
    load.go.release()


@pytest.mark.asyncio
async def test_a_deadline_of_an_async_function_inside_waits_for_the_move_and_is_told_so():
    """On a clock that stands still the clock comes to the deadline while the token is taken."""
    begun, go, move = asyncio.Event(), asyncio.Event(), Work(pass_on)

    async def load(x: int) -> int:
        begun.set()
        await go.wait()
        return x

    work = player(load, net_time_deadline=Timings.after(5 * SECOND))
    net = hall(work, assign(move), clock=Clock.simulated(NINE))
    loading = await NetOperations.fire(work, "Load")
    await begun.wait()
    assigning = await moving(net, move)
    assert NetOperations.advance(net) == NINE + 5 * SECOND
    await NetOperations.catch_up(net)
    assert loading.outcome is None
    waiting = NetOperations.waiting(net)
    assert isinstance(waiting, ClockWaiting)
    assert (waiting.what, waiting.transition, waiting.firing, waiting.at) == ("deadline", "Load", 1, NINE + 5 * SECOND)
    assert waiting.holder is not None and (waiting.holder.transition, waiting.holder.state) == ("Assign", "in_flight")
    move.go.release()
    await returned(assigning)
    await NetOperations.catch_up(net)
    assert loading.outcome.kind == "deadline_passed"
    error = loading.outcome.error.__cause__
    assert isinstance(error, DeadlinePassedError)
    assert str(error).endswith(
        f"; it failed late, since firing 1 of transition 'Assign' of net '#{net.net_id}' held its net"
    ) and "2026-12-12T09:00:05.000Z" in str(error)
    assert tokens(net, "Lobby") == [work] and tokens(work, "Ask") == [1]


@pytest.mark.asyncio
async def test_nothing_from_outside_changes_the_net_while_it_is_moved_and_its_function_still_may():
    """``Load`` took a token that carries a net, and writes into it while the player is
    moved: what it wrote lands with it. The program is refused the player's net."""
    bag = NetOperations.build([Place("Items", int, port=True)])

    def pack(bag: Net) -> PassOn:
        NestedNets.put(bag, "Items", [5])
        return PassOn(bag)

    load, move = Work(pack), Work(pass_on)
    work = NetOperations.build([
        Place("Bags", Net, [bag], nested=True, port=True), Place("Packed", Net, nested=True), Place("Ask", int, port=True),
        Transition("Load", load, inputs=[Arcs.take("x", "Bags", reaches=["Items"])],
                   outputs=[Arcs.output("b", "Packed", passes_on="x")]),
    ])
    net = hall(work, assign(move))
    loading = await NetOperations.fire(work, "Load")
    await load.has_begun()
    assigning = await moving(net, move)
    load.go.release()
    await returned(loading)
    with pytest.raises(HeldByFiringError):
        NestedNets.put(work, "Ask", [1])
    with pytest.raises(HeldByFiringError):
        await NetOperations.cancel_in_flight(work)
    move.go.release()
    await returned(assigning)
    await NetOperations.catch_up(net)
    assert loading.outcome.landed, loading.outcome
    assert tokens(work, "Packed") == [bag] and tokens(bag, "Items") == [5]


# --- after the move -------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_move_that_fails_puts_the_token_back_and_the_work_lands_there():
    def refuses(_p: Any) -> None:
        raise ValueError("no room in the lobby")

    load, move = Work(), Work(refuses)
    work = player(load)
    net = hall(work, assign(move))
    told = heard(net)
    loading = await NetOperations.fire(work, "Load")
    assigning = await moving(net, move)
    load.go.release()
    await returned(loading)
    move.go.release()
    await returned(assigning)
    await NetOperations.catch_up(net)
    assert not assigning.outcome.landed and loading.outcome.landed
    assert tokens(net, "Waiting") == [work] and tokens(work, "Data") == [1]
    assert told[-1] == ("Landed", "Load", ("Waiting",))


@pytest.mark.asyncio
async def test_a_try_that_failed_during_the_move_is_followed_by_the_next_at_the_new_place():
    load, move = Work(fails=1), Work(pass_on)
    work = player(load, tries=2, wait_between_tries=Timings.after(datetime.timedelta()))
    net = hall(work, assign(move))
    told = heard(net)
    loading = await NetOperations.fire(work, "Load")
    assigning = await moving(net, move)
    load.go.release()
    await returned(loading)
    move.go.release()
    await returned(assigning)
    await NetOperations.catch_up(net)
    assert loading.try_number == 2 and not loading.between_tries
    load.go.release()
    await NetOperations.wait(work, [loading])
    assert loading.outcome.landed
    assert [(kind, path) for kind, name, path in told if name == "Load"] == [
        ("Launched", ("Waiting",)), ("TryFailed", ("Lobby",)), ("TryLaunched", ("Lobby",)), ("Landed", ("Lobby",)),
    ]


@pytest.mark.asyncio
@MODES
@pytest.mark.parametrize("lobby", ["passive", TAKE_TURNS])
async def test_the_stepping_rule_of_the_new_place_orders_the_net_from_then_on(lobby, mode):
    load = Work()
    load.go.release(2)
    work = player(load, asks=(1, 2))
    net = hall(work, assign(), lobby=lobby)
    first = await NetOperations.fire(work, "Load")
    await NetOperations.fire(net, "Assign")
    await asyncio.wait_for(Runner.run(RunContext(net, mode=mode)), 10)
    assert first.outcome.landed
    assert tokens(work, "Data") == ([1] if lobby == "passive" else [1, 2])


# --- a cancel, a save, a copy ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_cancel_of_everything_ends_the_move_and_leaves_the_work_to_end_once_its_function_returns():
    """``Assign``'s function runs on, abandoned, and keeps the player: the work's cancel is
    asked, and ends it at the first call that lands once that function has returned."""
    load, move = Work(), Work(pass_on)
    work = player(load)
    net = hall(work, assign(move))
    loading = await NetOperations.fire(work, "Load")
    assigning = await moving(net, move)
    ended = await NetOperations.cancel_in_flight(net)
    assert ended == [assigning, loading] and assigning.outcome.kind == "cancelled"
    assert loading.outcome is None and loading.cancel_asked and tokens(net, "Waiting") == [work]
    [record] = AbandonedFunctions.of(net)
    load.go.release()
    await returned(loading)
    await NetOperations.catch_up(net)
    assert loading.outcome is None
    move.go.release()
    await AbandonedFunctions.returned(record)
    await NetOperations.catch_up(net)
    assert loading.outcome.kind == "cancelled" and tokens(work, "Ask") == [1] and tokens(work, "Data") == []


@pytest.mark.asyncio
async def test_a_cancel_of_everything_ends_both_where_nothing_of_the_move_runs_on():
    started = asyncio.Event()

    async def move(x: Any) -> PassOn:
        started.set()
        await asyncio.Event().wait()
        return PassOn(x)

    load = Work()
    work = player(load)
    net = hall(work, Transition("Assign", move, inputs=[Arcs.take("x", "Waiting")], outputs=[PASSED]))
    loading = await NetOperations.fire(work, "Load")
    assigning = await NetOperations.fire(net, "Assign")
    await started.wait()
    assert await NetOperations.cancel_in_flight(net) == [assigning, loading]
    assert [each.outcome.kind for each in (assigning, loading)] == ["cancelled", "cancelled"]
    assert tokens(net, "Waiting") == [work] and tokens(work, "Ask") == [1]
    load.go.release()


ENDED = {
    "returned": ("landed", {}), "failed": ("transition_function", {"fails": 1}),
    "out of its real-time limit": ("timed_out", {}), "past its deadline": ("deadline_passed", {}),
    "returned late": ("timed_out", {}), "failed late": ("timed_out", {"fails": 1}),
}


async def ended_inside(how: str, load: Work, loading: Firing, source: ManualTime) -> None:
    """``Load``, whose function ran on in the player's net, comes to its end ``how``, which
    no call has noticed."""
    await load.has_begun()
    if how not in ("returned", "failed"):
        source.move_on(6 * SECOND)
    if how.startswith(("returned", "failed")):
        load.go.release()
        await returned(loading)


def limited(how: str) -> dict[str, Any]:
    return {
        **dict.fromkeys(("out of its real-time limit", "returned late", "failed late"), {"real_time_limit": 5}),
        "past its deadline": {"real_time_limit": 1000, "net_time_deadline": Timings.after(5 * SECOND)},
    }.get(how, {"real_time_limit": 1000})


def came_to(loading: Firing, work: Net, kind: str) -> None:
    """``Load`` ended as ``kind`` says, and not by the cancel."""
    assert loading.outcome is not None and not loading.cancel_asked
    assert ("landed" if loading.outcome.landed else loading.outcome.kind) == kind
    assert (tokens(work, "Ask"), tokens(work, "Data")) == (([], [1]) if kind == "landed" else ([1], []))


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ENDED)
async def test_a_cancel_of_everything_lands_the_work_that_had_ended_once_it_has_ended_the_move(how):
    """``rules/firing.md`` 23: in a net a firing holds, once the cancel has ended that firing."""
    started = asyncio.Event()

    async def move(x: Any) -> PassOn:
        started.set()
        await asyncio.Event().wait()
        return PassOn(x)

    kind, declared = ENDED[how]
    source, load = ManualTime(NINE), Work(**declared)
    work = player(load, **limited(how))
    net = hall(work, Transition("Assign", move, inputs=[Arcs.take("x", "Waiting")], outputs=[PASSED], real_time_limit=1000),
               clock=Clock.simulated(NINE, rate=1, source=source))
    told = heard(net)
    loading = await NetOperations.fire(work, "Load")
    assigning = await NetOperations.fire(net, "Assign")
    await started.wait()
    await ended_inside(how, load, loading, source)
    assert await NetOperations.cancel_in_flight(net) == [assigning, loading]
    assert assigning.outcome.kind == "cancelled" and tokens(net, "Waiting") == [work]
    came_to(loading, work, kind)
    assert told[-2:] == [
        ("Failed", "Assign", ()), ("Landed" if kind == "landed" else "Failed", "Load", ("Waiting",)),
    ]
    load.go.release()


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ENDED)
async def test_a_cancel_leaves_the_work_that_had_ended_to_land_once_the_moving_function_has_returned(how):
    """``Assign``'s function runs on, abandoned, and keeps the player: nothing there ends."""
    kind, declared = ENDED[how]
    source, load, move = ManualTime(NINE), Work(**declared), Work(pass_on)
    work = player(load, **limited(how))
    net = hall(work, assign(move, real_time_limit=1000), clock=Clock.simulated(NINE, rate=1, source=source))
    loading = await NetOperations.fire(work, "Load")
    assigning = await moving(net, move)
    await ended_inside(how, load, loading, source)
    assert await NetOperations.cancel_in_flight(net) == [assigning]
    assert loading.outcome is None and not loading.cancel_asked
    [record] = AbandonedFunctions.of(net)
    move.go.release()
    await AbandonedFunctions.returned(record)
    await NetOperations.catch_up(net)
    came_to(loading, work, kind)
    load.go.release()


@pytest.mark.asyncio
@pytest.mark.parametrize("ends", ["a cancel", "a net replaced"])
@pytest.mark.parametrize("had", ["ended", "passed its limit"])
async def test_so_does_an_async_function_that_had_ended_as_the_cancel_looks(had, ends):
    """Its task has ended, or its limit passed, and no call of the task's has said so."""
    source, gate, stopped, move = ManualTime(NINE), asyncio.Event(), [], Work(pass_on)
    began = asyncio.Event()

    async def load(x: int) -> int:
        began.set()
        try:
            await gate.wait()
        except asyncio.CancelledError:
            stopped.append(x)
            raise
        return x

    work = player(load, real_time_limit=5)
    net = hall(work, assign(move, real_time_limit=1000), clock=Clock.simulated(NINE, rate=1, source=source))
    loading = await NetOperations.fire(work, "Load")
    await began.wait()
    assigning = await moving(net, move)
    if had == "ended":
        gate.set()
        await asyncio.sleep(0)
        assert loading._flight.task.done() and loading._flight.done is None
    else:
        source.move_on(6 * SECOND)
    assert await NetOperations.cancel_in_flight(net) == [assigning]
    assert loading.outcome is None and not loading.cancel_asked
    [record] = AbandonedFunctions.of(net)
    if ends == "a net replaced":
        Flights.end_left(net)
        assert loading.outcome.kind == ("cancelled" if had == "ended" else "timed_out")
        await asyncio.sleep(0)
    move.go.release()
    await AbandonedFunctions.returned(record)
    if ends == "a cancel":
        await NetOperations.catch_up(net)
        came_to(loading, work, "landed" if had == "ended" else "timed_out")
    assert stopped == ([] if had == "ended" else [1])


@pytest.mark.asyncio
async def test_a_try_that_had_failed_meanwhile_is_followed_by_no_other_and_the_firing_ends_as_cancelled():
    started = asyncio.Event()

    async def move(x: Any) -> PassOn:
        started.set()
        await asyncio.Event().wait()
        return PassOn(x)

    load = Work(fails=1)
    work = player(load, tries=2)
    net = hall(work, Transition("Assign", move, inputs=[Arcs.take("x", "Waiting")], outputs=[PASSED]))
    told = heard(net)
    loading = await NetOperations.fire(work, "Load")
    assigning = await NetOperations.fire(net, "Assign")
    await started.wait()
    load.go.release()
    await returned(loading)
    assert await NetOperations.cancel_in_flight(net) == [assigning, loading]
    assert loading.outcome.kind == "cancelled" and load.calls == 1
    assert told[-2:] == [("TryFailed", "Load", ("Waiting",)), ("Failed", "Load", ("Waiting",))]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["runs on", *ENDED])
async def test_a_net_replaced_during_a_move_ends_the_work_inside_where_it_is(how):
    """As the protocol runner's ``reset`` ends it: as cancelled, or by a limit that had passed."""
    kind, declared = ENDED.get(how, ("cancelled", {}))
    source, load, move = ManualTime(NINE), Work(**declared), Work(pass_on)
    work = player(load, **limited(how))
    net = hall(work, assign(move, real_time_limit=1000), clock=Clock.simulated(NINE, rate=1, source=source))
    told = heard(net)
    loading = await NetOperations.fire(work, "Load")
    await moving(net, move)
    if how != "runs on":
        await ended_inside(how, load, loading, source)
    await NetOperations.cancel_in_flight(net)
    assert loading.outcome is None
    Flights.end_left(net)
    assert loading.outcome.kind == (kind if kind in ("timed_out", "deadline_passed") else "cancelled")
    assert told[-1] == ("Failed", "Load", ("Waiting",))
    load.go.release()
    move.go.release()


@pytest.mark.asyncio
@MODES
@pytest.mark.parametrize("of", ["the net around", "the player's net"])
async def test_a_run_cancelled_during_a_move_leaves_the_work_to_end_as_cancelled(of, mode):
    load, move = Work(), Work(pass_on)
    work = player(load)
    net = hall(work, assign(move), stepping=TAKE_TURNS)
    loading = await NetOperations.fire(work, "Load")
    running = asyncio.ensure_future(Runner.run(RunContext(net if of == "the net around" else work, mode=mode)))
    if of == "the net around":
        await move.has_begun()
    else:
        await asyncio.sleep(0)
        await moving(net, move)
    [assigning] = [flight.handle for flight in net._live.values()]
    running.cancel()
    with pytest.raises(asyncio.CancelledError):
        await running
    load.go.release()
    await returned(loading)
    assert loading.outcome is None
    if of == "the net around":
        assert assigning.outcome.kind == "cancelled" and loading.cancel_asked
        [record] = AbandonedFunctions.of(net)
        move.go.release()
        await AbandonedFunctions.returned(record)
    else:
        assert assigning.outcome is None and loading.cancel_asked
        move.go.release()
        await returned(assigning)
    await NetOperations.catch_up(net)
    assert loading.outcome.kind == "cancelled"


@pytest.mark.asyncio
async def test_a_save_and_a_copy_made_during_a_move_have_the_token_in_its_old_place_and_the_work_never_made():
    load, move = Work(), Work(pass_on)
    work = player(load)
    net = hall(work, assign(move))
    loading = await NetOperations.fire(work, "Load")
    assigning = await moving(net, move)
    copy = NestedNets.duplicate(net)
    [there] = tokens(copy, "Waiting")
    assert tokens(copy, "Lobby") == [] and tokens(there, "Ask") == [1] and tokens(there, "Data") == []
    assert there._live == {} and FiringCounts.of_net(there) == Counts()
    load.go.release()
    move.go.release()
    await returned(assigning)
    await NetOperations.catch_up(net)
    await NetOperations.wait(work, [loading])
    assert tokens(there, "Data") == []
