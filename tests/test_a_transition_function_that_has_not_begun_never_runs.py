"""A transition function that has not begun when its firing ends never runs. A
launched firing's transition function begins on its thread, or as its task, a moment
after the launch. A function on a thread has begun once its launch hands it to its
thread: a firing that ends before the thread calls it (cancelled, past its real-time
limit, past its deadline on the net's clock, or with its net's firings) is abandoned
as one whose function was called, with the same events, failure and refusals, while
the function is never called: its thread lets go of it when it reaches it, and the
net finds it returned at its next call after that. An async transition function whose
firing ends before its task begins never runs, and nothing is abandoned
(``rules/firing.md`` 17, 18).

Transition functions on threads are held back from beginning by a gate on their
threads (``HeldStarts``), and an async transition function by a gate on its task, so
no assertion depends on timing; a return is waited for with the library's own wait.
An inline transition function runs within its launch, so there is no gap for it."""

import asyncio
import datetime
import threading
from typing import Any, Optional

import pytest

from petritype import (
    AbandonedFunctions, Arcs, Clock, DeadlinePassedError, ExecutionMode, Failed, Firing, FiringInfo,
    FunctionReturned, FunctionStillRunningError, ManualTime, Net, NetOperations, Place, RunContext, Runner,
    ThreadLimits, TimedOutError, Timings, Transition, TransitionStatuses, TryFailed,
)
from firing_helpers import HeldStarts, land_in_flight

UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
SECOND = datetime.timedelta(seconds=1)
MODES = [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT]
KINDS = ["cancelled", "timed_out", "deadline_passed"]


class Function:
    """A transition function that notes each firing it is called for and says it
    has begun, then returns, or, with ``hold``, waits until the test lets it
    go."""

    def __init__(self, hold: bool = False) -> None:
        self.called: list[int] = []
        self.begun = threading.Semaphore(0)
        self.hold = hold
        self.go = threading.Event()

    def work(self, x: int, tool: str, firing: FiringInfo) -> int:
        self.called.append(firing.id)
        self.begun.release()
        if self.hold:
            assert self.go.wait(5), "the test never let the transition function go"
        return x

    async def has_begun(self) -> None:
        assert await asyncio.to_thread(self.begun.acquire, True, 5), "the transition function never began"


def workshop(function, clock: Optional[Clock] = None, signs: bool = False, **work) -> Net:
    """``Work`` takes the job in ``Jobs`` and reads the tool in ``Tools``;
    ``Store`` takes the tool. With ``signs``, ``Sign``, inline, waits for its launch
    and takes the form in ``Forms``."""
    return NetOperations.build([
        Place("Jobs", int, [1]), Place("Tools", str, ["hammer"]), Place("Done", int), Place("Stored", str),
        Transition("Work", function, inputs=[Arcs.take("x", "Jobs"), Arcs.read("tool", "Tools")],
                   outputs=[Arcs.output("y", "Done")], **work),
        Transition("Store", lambda tool: tool, inputs=[Arcs.take("tool", "Tools")], outputs=[Arcs.output("t", "Stored")],
                   inline=True),
        *((
            Place("Forms", str, ["lease"]), Place("Signed", str),
            Transition("Sign", lambda form: form, inputs=[Arcs.take("form", "Forms")],
                       outputs=[Arcs.output("signed", "Signed")], inline=True, waits_for_launch=True),
        ) if signs else ()),
    ], clock=clock or Clock.real(), record_events=True)


def hold_the_first_task(gate: asyncio.Event, held: list[asyncio.Task], *, lets_a_cancel_through: bool = False):
    """A task factory for the running loop: the first task made, a transition
    function's, waits at ``gate`` before it begins and is kept in ``held``; any other
    is made as usual. A gate that ``lets_a_cancel_through`` goes on to the transition
    function when the task is cancelled there, rather than stop."""

    def factory(loop, coro, **kwargs):
        if held:
            return asyncio.Task(coro, loop=loop, **kwargs)

        async def after_the_gate():
            try:
                await gate.wait()
            except asyncio.CancelledError:
                if not lets_a_cancel_through:
                    coro.close()
                    raise
            return await coro

        task = asyncio.Task(after_the_gate(), loop=loop, **kwargs)
        held.append(task)
        return task

    return factory


async def in_flight(net: Net) -> None:
    """Turns of the loop until a firing of ``net`` is in flight."""
    for _ in range(1000):
        if NetOperations.firings_in_flight(net):
            return
        await asyncio.sleep(0)
    raise AssertionError("no firing launched")


async def returned(net: Net) -> None:
    """The library's own wait, until a function abandoned in ``net``'s tree has
    returned; within five seconds, so that a wait no return ends fails."""
    await asyncio.wait_for(NetOperations.until_returned(net), 5)


def ended_and_abandoned(net: Net, firing: Firing, kind: str, function: Function) -> None:
    """``firing`` of ``Work`` failed as ``kind``, its function never called and
    abandoned: its job back in its place, and the job and the tool it read kept in use
    until the function is found returned."""
    outcome = firing.outcome
    assert outcome is not None and not outcome.landed and outcome.kind == kind
    [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
    assert (failed.firing, failed.kind, failed.abandoned) == (firing.id, kind, True)
    assert function.called == [], "the function was never called"
    assert [(record.transition, record.firing) for record in AbandonedFunctions.of(net)] == [("Work", firing.id)]
    assert net.place("Jobs").tokens == [1], "the job is back"
    statuses = TransitionStatuses.of_net(net)
    assert statuses["Work"].enabling.enabling_degree == 0 and statuses["Work"].enabling.waiting_for_free_token, (
        "the job is in use"
    )
    assert statuses["Store"].enabling.enabling_degree == 0 and statuses["Store"].enabling.waiting_for_free_token, (
        "the tool is in use"
    )


async def refused_until_its_thread_lets_go(net: Net, held: HeldStarts, function: Function, first: Firing) -> None:
    """A launch is refused while the thread holds the function; once the gate opens the
    thread lets go of it uncalled, the library's wait ends, and the next call tells its
    return and launches. The new firing's transition function runs and lands."""
    with pytest.raises(FunctionStillRunningError) as refused:
        await NetOperations.fire(net, "Work")
    assert f"the function of firing {first.id} of transition 'Work'" in str(refused.value)
    held.open.set()
    await returned(net)
    again = await NetOperations.fire(net, "Work")
    assert again is not None and again.id != first.id
    [told] = [event for event in net.drain_events() if isinstance(event, FunctionReturned)]
    assert (told.firing, told.transition) == (first.id, "Work")
    [landed] = await land_in_flight(net)
    assert landed is again and again.outcome is not None and again.outcome.landed
    assert function.called == [again.id], "the first firing's function never ran"
    assert net.place("Done").tokens == [1]


def test_a_net_wide_cancel_before_the_function_was_called_abandons_it(monkeypatch: pytest.MonkeyPatch):
    held, function = HeldStarts(monkeypatch), Function()
    net = workshop(function.work)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        await held.at_the_gate()
        assert await NetOperations.cancel_in_flight(net) == [firing]
        ended_and_abandoned(net, firing, "cancelled", function)
        await refused_until_its_thread_lets_go(net, held, function, firing)

    asyncio.run(go())


def test_the_real_time_limit_passed_before_the_function_was_called(monkeypatch: pytest.MonkeyPatch):
    held, function = HeldStarts(monkeypatch), Function()
    source = ManualTime(NINE)
    net = workshop(function.work, Clock.real(source), real_time_limit=30)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        await held.at_the_gate()
        source.move_on(31 * SECOND)
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.error is not None
        cause = firing.outcome.error.__cause__
        assert isinstance(cause, TimedOutError) and cause.abandoned and cause.begun
        assert str(cause) == (
            f"firing {firing.id} of transition 'Work' ran out of its real_time_limit of 30 s: its function, "
            "abandoned, has not returned, and no net launches beside it until it returns"
        )
        ended_and_abandoned(net, firing, "timed_out", function)
        await refused_until_its_thread_lets_go(net, held, function, firing)

    asyncio.run(go())


def test_the_deadline_on_the_net_clock_passed_before_the_function_was_called(monkeypatch: pytest.MonkeyPatch):
    held, function = HeldStarts(monkeypatch), Function()
    net = workshop(function.work, Clock.simulated(NINE), net_time_deadline=Timings.after(5 * SECOND))

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        await held.at_the_gate()
        NetOperations.advance(net, by=5 * SECOND)
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.error is not None
        cause = firing.outcome.error.__cause__
        assert isinstance(cause, DeadlinePassedError) and cause.abandoned and cause.begun
        assert str(cause) == (
            f"firing {firing.id} of transition 'Work' had not landed by its net-time deadline, 2026-12-12T09:00:05.000Z: "
            "its function, abandoned, has not returned, and no net launches beside it until it returns"
        )
        ended_and_abandoned(net, firing, "deadline_passed", function)
        await refused_until_its_thread_lets_go(net, held, function, firing)

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_cancelled_before_the_function_was_called_abandons_it(monkeypatch: pytest.MonkeyPatch, mode: ExecutionMode):
    held, function = HeldStarts(monkeypatch), Function()
    net = workshop(function.work)

    async def go() -> None:
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        await held.at_the_gate()
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert not NetOperations.firings_in_flight(net)
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("cancelled", True)
        assert function.called == [] and [record.firing for record in AbandonedFunctions.of(net)] == [failed.firing]
        assert net.place("Jobs").tokens == [1]
        statuses = TransitionStatuses.of_net(net)
        assert statuses["Work"].enabling.waiting_for_free_token and statuses["Store"].enabling.waiting_for_free_token, (
            "job, tool in use"
        )
        with pytest.raises(FunctionStillRunningError):
            await NetOperations.fire(net, "Work")
        held.open.set()
        await returned(net)
        again = await NetOperations.fire(net, "Work")
        assert again is not None
        await land_in_flight(net)
        assert function.called == [again.id], "the first firing's function never ran"
        [told] = [event for event in net.drain_events() if isinstance(event, FunctionReturned)]
        assert told.firing == failed.firing

    asyncio.run(go())


@pytest.mark.parametrize("kind", ["timed_out", "deadline_passed"])
def test_a_function_whose_thread_reaches_it_once_its_firing_is_out_of_time_is_never_called_and_abandoned(
    monkeypatch: pytest.MonkeyPatch, kind: str,
):
    """Its thread reaches the function after the limit has passed but before the net
    has looked: the function could only be late, so the thread lets go of it uncalled.
    The net, finding the firing out of time, abandons it all the same, already
    returned: its wait ends at once, and the next call tells its return."""
    held, function = HeldStarts(monkeypatch), Function()
    source = ManualTime(NINE)
    if kind == "timed_out":
        net = workshop(function.work, Clock.real(source), real_time_limit=30)
    else:
        net = workshop(function.work, Clock.simulated(NINE), net_time_deadline=Timings.after(5 * SECOND))

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        if kind == "timed_out":
            source.move_on(31 * SECOND)
        else:
            NetOperations.advance(net, by=5 * SECOND)
        await held.let_through(1)
        assert function.called == [], "the function was never called"
        assert await NetOperations.catch_up(net) == [firing]
        assert firing.outcome is not None and firing.outcome.error is not None
        cause = firing.outcome.error.__cause__
        assert isinstance(cause, (TimedOutError, DeadlinePassedError)) and cause.abandoned and cause.begun
        ended_and_abandoned(net, firing, kind, function)
        [record] = AbandonedFunctions.of(net)
        await asyncio.wait_for(AbandonedFunctions.returned(record), 5)
        again = await NetOperations.fire(net, "Work")
        assert again is not None
        [told] = [event for event in net.drain_events() if isinstance(event, FunctionReturned)]
        assert told.firing == firing.id
        await land_in_flight(net)
        assert function.called == [again.id]

    asyncio.run(go())


async def refusal(call) -> str:
    """What ``call`` is refused with, by type and words."""
    try:
        await call()
    except Exception as error:
        return f"{type(error).__name__}: {error}"
    raise AssertionError("not refused")


def the_firings_clock(kind: str, source: ManualTime) -> tuple[Clock, dict[str, Any]]:
    """A clock for a firing that ``kind`` ends, real time read from ``source``, and what
    ``Work`` declares: a deadline five seconds after its launch, or a real-time limit of
    30 seconds."""
    if kind == "deadline_passed":
        return Clock.simulated(NINE, source=source), {"net_time_deadline": Timings.after(5 * SECOND)}
    return Clock.real(source), {"real_time_limit": 30}


async def ended_called_or_not(monkeypatch: pytest.MonkeyPatch, kind: str, called: bool) -> tuple[dict, Function, int]:
    """``Sign`` reserved, then a firing of ``Work`` launched and its function, as
    ``called`` says, called and held, or held back at its thread's gate; the firing
    ended by ``kind``, a cancel being that of the run that launched it. What the net
    tells and refuses until the function returns, or its thread lets go of it, and
    after the library's wait has seen that, until ``Sign`` and ``Work`` have landed
    again; the transition function, and the first firing's id."""
    held, function = HeldStarts(monkeypatch), Function(hold=called)
    source = ManualTime(NINE)
    clock, work = the_firings_clock(kind, source)
    net = workshop(function.work, clock, signs=True, **work)
    signing = await NetOperations.fire(net, "Sign")
    assert signing is not None and signing.reserved
    # A run's cancel ends its firings in flight and leaves the reservation.
    waiting = asyncio.ensure_future(
        Runner.run(RunContext(net)) if kind == "cancelled" else NetOperations.fire(net, "Work"),
    )
    await held.at_the_gate()
    if called:
        held.open.set()
        await function.has_begun()
    if kind == "cancelled":
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
    else:
        first = await waiting
        assert first is not None
        if kind == "timed_out":
            source.move_on(31 * SECOND)
        else:
            NetOperations.advance(net, by=5 * SECOND)
        assert await NetOperations.catch_up(net) == [first]
    until = net.drain_events()
    [firing] = [event.firing for event in until if isinstance(event, Failed)]
    tool = net.place("Tools").token_ids[0]
    thread_limit = ThreadLimits.of_net(net)
    told: dict[str, Any] = {
        "until the return": until,
        "abandoned": [(record.transition, record.firing, record.kind) for record in AbandonedFunctions.of(net)],
        "summary": NetOperations.in_flight_summary(net),
        "threads in use": (thread_limit.limit, thread_limit.in_flight, thread_limit.refused),
        "tool held by": NetOperations.token_held_by(net, "Tools", tool),
        "degrees": {name: (each.enabling.enabling_degree, each.enabling.waiting_for_free_token)
                    for name, each in TransitionStatuses.of_net(net).items()},
        "refused": [
            await refusal(lambda: NetOperations.fire(net, "Work")),
            await refusal(lambda: NetOperations.fire(net, "Store")),
            await refusal(lambda: NetOperations.step(net)),
            await refusal(lambda: NetOperations.launch(net, "Sign")),
        ],
    }
    if called:
        function.go.set()
    else:
        held.open.set()
    await returned(net)
    assert await NetOperations.catch_up(net) == []
    sign = await NetOperations.launch(net, "Sign")
    again = await NetOperations.fire(net, "Work")
    assert sign is not None and again is not None
    await NetOperations.wait(net, [again])
    assert again.outcome is not None and again.outcome.landed
    told["after"] = net.drain_events()
    told["marking"] = {place.name: list(place.tokens) for place in net.places}
    return told, function, firing


@pytest.mark.parametrize("kind", KINDS)
def test_a_firing_ended_before_its_thread_called_the_function_is_told_as_one_ended_after(
    monkeypatch: pytest.MonkeyPatch, kind: str,
):
    """The same events, failure and refusals, the same function listed abandoned, the
    same tokens in use and threads counted, whether or not the thread had called the
    function as the firing ended; and the same once the library's wait has seen it
    return, or its thread let go of it. Where it had not, it never ran."""

    async def go() -> None:
        not_called, never, first = await ended_called_or_not(monkeypatch, kind, called=False)
        assert never.called == [first + 1], "the first firing's function never ran"
        was_called, ran, first_again = await ended_called_or_not(monkeypatch, kind, called=True)
        assert ran.called == [first_again, first_again + 1]
        assert first == first_again
        assert not_called == was_called
        [failed] = [event for event in not_called["until the return"] if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == (kind, True)
        assert not_called["abandoned"] == [("Work", first, kind)]
        assert not_called["summary"].abandoned == 1
        assert not_called["threads in use"][1:] == ({1: 1}, False), "its share is held until its return is told"
        assert [holder.firing for holder in not_called["tool held by"]] == [first], "the tool is kept"
        assert all(each.startswith("FunctionStillRunningError: ") for each in not_called["refused"])
        assert [type(event).__name__ for event in not_called["after"]][:2] == ["FunctionReturned", "Launched"]

    asyncio.run(go())


def tried(function, source: ManualTime) -> Net:
    """``workshop`` whose ``Work`` has two tries, the next at once, and a real-time limit
    of 30 seconds counted on ``source``."""
    return workshop(function, Clock.real(source), real_time_limit=30, tries=2,
                    wait_between_tries=Timings.after(datetime.timedelta(0)))


async def a_try_out_of_time(monkeypatch: pytest.MonkeyPatch, called: bool) -> tuple[list, list, Function, int]:
    """A firing of ``tried``'s ``Work`` whose first try runs out of time, its function
    called and held, or held back at its thread's gate, as ``called`` says. What the net
    tells and refuses until the function returns, or its thread lets go of it; what it
    tells after, until the firing has landed; the transition function; the firing's
    id."""
    held, function = HeldStarts(monkeypatch), Function(hold=called)
    source = ManualTime(NINE)
    net = tried(function.work, source)
    firing = await NetOperations.fire(net, "Work")
    assert firing is not None
    await held.at_the_gate()
    if called:
        held.open.set()
        await function.has_begun()
    source.move_on(31 * SECOND)
    assert await NetOperations.catch_up(net) == []
    [between] = NetOperations.firings_between_tries(net)
    assert between.firing == firing.id and between.next_try_at == NINE + 31 * SECOND, "due, and held"
    until = [
        *net.drain_events(),
        await refusal(lambda: NetOperations.fire(net, "Store")),
        await refusal(lambda: NetOperations.wait(net, [firing])),
    ]
    if called:
        function.go.set()
    else:
        held.open.set()
    await returned(net)
    await NetOperations.wait(net, [firing])
    assert firing.outcome is not None and firing.outcome.landed
    return until, net.drain_events(), function, firing.id


def test_a_try_out_of_time_before_its_thread_called_the_function_waits_for_its_thread_to_let_go(
    monkeypatch: pytest.MonkeyPatch,
):
    """The try fails and its function is abandoned, so the next try, due at once, waits,
    and a wait for the firing is refused, until the thread lets go of it: as for a
    function its thread had called. The next try is the first whose function runs."""

    async def go() -> None:
        until, after, function, firing = await a_try_out_of_time(monkeypatch, called=False)
        assert function.called == [firing], "only the second try's function ran"
        until_called, after_called, ran, _ = await a_try_out_of_time(monkeypatch, called=True)
        assert ran.called == [firing, firing]
        assert (until, after) == (until_called, after_called)
        [failed] = [event for event in until if isinstance(event, TryFailed)]
        assert (failed.kind, failed.abandoned) == ("timed_out", True)
        assert all(each.startswith("FunctionStillRunningError: ") for each in until[-2:])
        assert [type(event).__name__ for event in after] == ["FunctionReturned", "TryLaunched", "Landed"]

    asyncio.run(go())


@pytest.mark.parametrize("mode", MODES)
def test_a_run_waits_for_the_thread_to_let_go_of_a_function_switched_off_when_it_failed(
    monkeypatch: pytest.MonkeyPatch, mode: ExecutionMode,
):
    """The firing runs out of time before its thread calls the function, and its
    transition is switched off when it fails: the run waits for the function's return,
    as for any abandoned function, and ends once the thread has let go of it."""
    held, function = HeldStarts(monkeypatch), Function()
    source = ManualTime(NINE)
    net = workshop(function.work, Clock.real(source), real_time_limit=30, switched_off_when_failed=True)

    async def go() -> None:
        failed = asyncio.Event()
        NetOperations.observe(net, lambda event, _path, _net: failed.set() if isinstance(event, Failed) else None)
        run = asyncio.ensure_future(Runner.run(RunContext(net, mode=mode)))
        await held.at_the_gate()
        source.move_on(31 * SECOND)
        await asyncio.wait_for(failed.wait(), 5)
        for _ in range(100):
            await asyncio.sleep(0)
        assert not run.done(), "the run waits for the function's return"
        assert [record.transition for record in AbandonedFunctions.of(net)] == ["Work"]
        held.open.set()
        summary = await asyncio.wait_for(run, 5)
        assert summary.counts.failed == 1 and function.called == []
        told = [type(event).__name__ for event in net.drain_events()]
        assert told.index("Failed") < told.index("Switched") < told.index("FunctionReturned")
        assert "Work" in net.switched_off and AbandonedFunctions.in_tree(net) == []

    asyncio.run(go())


def test_an_async_transition_function_whose_task_goes_on_once_its_firing_is_out_of_time_never_runs():
    called: list[int] = []

    async def work(x: int, tool: str, firing: FiringInfo) -> int:
        called.append(firing.id)
        return x

    source = ManualTime(NINE)
    net = workshop(work, Clock.real(source), real_time_limit=30)

    async def go() -> None:
        loop = asyncio.get_running_loop()
        gate, gated = asyncio.Event(), []
        loop.set_task_factory(hold_the_first_task(gate, gated))
        try:
            firing = await NetOperations.fire(net, "Work")
        finally:
            loop.set_task_factory(None)
        assert firing is not None and len(gated) == 1
        source.move_on(31 * SECOND)
        gate.set()
        await asyncio.wait(gated, timeout=5)
        assert called == [], "the transition function was never called"
        assert await NetOperations.catch_up(net) == [firing]
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "timed_out" and outcome.error is not None
        cause = outcome.error.__cause__
        assert isinstance(cause, TimedOutError) and not cause.abandoned and not cause.begun
        assert str(cause).endswith(": its transition function had not begun, and never runs")
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("timed_out", False)
        assert AbandonedFunctions.of(net) == () and net.place("Jobs").tokens == [1]
        again = await NetOperations.fire(net, "Work", wait=True)
        assert again is not None and again.outcome is not None and again.outcome.landed
        assert called == [again.id]

    asyncio.run(go())


def test_an_async_transition_function_whose_task_is_cancelled_at_its_limit_before_it_began_says_it_had_not_begun():
    """The net finds the firing out of time while its task waits at a gate, and
    cancels the task there: the transition function was never called, so the error
    says so rather than that it was cancelled."""
    called: list[int] = []

    async def work(x: int, tool: str, firing: FiringInfo) -> int:
        called.append(firing.id)
        return x

    source = ManualTime(NINE)
    net = workshop(work, Clock.real(source), real_time_limit=30)

    async def go() -> None:
        loop = asyncio.get_running_loop()
        gated: list[asyncio.Task] = []
        loop.set_task_factory(hold_the_first_task(asyncio.Event(), gated))
        try:
            firing = await NetOperations.fire(net, "Work")
        finally:
            loop.set_task_factory(None)
        assert firing is not None and len(gated) == 1
        await asyncio.sleep(0)  # a turn, so the task waits at the gate
        source.move_on(31 * SECOND)
        assert await NetOperations.catch_up(net) == [firing]
        assert gated[0].cancelled() and called == [], "the transition function was never called"
        outcome = firing.outcome
        assert outcome is not None and outcome.kind == "timed_out" and outcome.error is not None
        cause = outcome.error.__cause__
        assert isinstance(cause, TimedOutError) and not cause.abandoned and not cause.begun
        assert str(cause).endswith(": its transition function had not begun, and never runs")
        assert AbandonedFunctions.of(net) == () and net.place("Jobs").tokens == [1]

    asyncio.run(go())


def test_a_transition_function_that_had_begun_is_abandoned_as_before(monkeypatch: pytest.MonkeyPatch):
    held, function = HeldStarts(monkeypatch), Function(hold=True)
    net = workshop(function.work)

    async def go() -> None:
        firing = await NetOperations.fire(net, "Work")
        assert firing is not None
        held.open.set()
        await function.has_begun()
        assert await NetOperations.cancel_in_flight(net) == [firing]
        [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("cancelled", True)
        assert [(each.transition, each.firing) for each in AbandonedFunctions.of(net)] == [("Work", firing.id)]
        assert net.place("Jobs").tokens == [1], "the job is back"
        store = TransitionStatuses.of(net, "Store").enabling
        assert store.waiting_for_free_token and store.enabling_degree == 0, "the tool in use"
        with pytest.raises(FunctionStillRunningError):
            await NetOperations.fire(net, "Work")
        function.go.set()
        await held.let_through(1)
        assert await NetOperations.catch_up(net) == []
        [told] = [event for event in net.drain_events() if isinstance(event, FunctionReturned)]
        assert told.firing == firing.id
        assert AbandonedFunctions.of(net) == () and TransitionStatuses.of(net, "Store").enabling.enabling_degree == 1
        assert function.called == [firing.id], "it ran, abandoned"

    asyncio.run(go())


def test_an_async_transition_function_whose_firing_ended_before_its_task_began_never_runs():
    """A step of the outer net waits for the firing it launched in the net inside; the
    step is cancelled while the transition function's task is held at a gate, which
    lets the cancel through to the transition function rather than stop there. The
    firing ended first, so the transition function still never runs."""
    called: list[int] = []

    async def work(x: int, tool: str, firing: FiringInfo) -> int:
        called.append(firing.id)
        return x

    inner = workshop(work)
    outer = NetOperations.build([Place("Dock", Net, [inner], nested=True)])

    async def go() -> None:
        loop = asyncio.get_running_loop()
        gated: list[asyncio.Task] = []
        stepping = asyncio.ensure_future(NetOperations.fire(outer))
        loop.set_task_factory(hold_the_first_task(asyncio.Event(), gated, lets_a_cancel_through=True))
        try:
            await in_flight(inner)
        finally:
            loop.set_task_factory(None)
        assert len(gated) == 1 and not gated[0].done()
        stepping.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stepping
        await asyncio.wait(gated, timeout=5)
        [failed] = [event for event in inner.drain_events() if isinstance(event, Failed)]
        assert (failed.kind, failed.abandoned) == ("cancelled", False)
        assert called == [], "the transition function was never called"
        assert AbandonedFunctions.in_tree(outer) == [] and inner.place("Jobs").tokens == [1]
        again = await NetOperations.fire(outer)
        assert again is not None and again.outcome is not None and again.outcome.landed
        assert len(called) == 1 and failed.firing not in called, "the first firing's transition function never ran"
        assert not [event for event in inner.drain_events() if isinstance(event, FunctionReturned)]

    asyncio.run(go())


def test_a_cancel_abandons_a_function_on_a_thread_whether_or_not_its_thread_had_called_it():
    """No gate: a cancel races each function's start. Each firing is abandoned the
    same way, whether its function was called or not, and once the library's wait has
    seen it return, or its thread let go of it, the net launches again."""
    called: list[int] = []
    go_on = threading.Event()

    def work(x: int, tool: str, firing: FiringInfo) -> int:
        called.append(firing.id)
        assert go_on.wait(5), "the test never let the transition function go"
        return x

    net = workshop(work)

    async def go() -> None:
        fired: list[int] = []
        for turn in range(200):
            firing = await NetOperations.fire(net, "Work")
            assert firing is not None
            fired.append(firing.id)
            if turn % 3:
                await asyncio.sleep(0.0002 * (turn % 3))
            assert await NetOperations.cancel_in_flight(net) == [firing]
            [failed] = [event for event in net.drain_events() if isinstance(event, Failed)]
            assert (failed.kind, failed.abandoned) == ("cancelled", True)
            assert [record.firing for record in AbandonedFunctions.of(net)] == [firing.id]
            go_on.set()
            await returned(net)
            assert AbandonedFunctions.in_tree(net) == []
            go_on.clear()
            assert net.place("Jobs").tokens == [1]
        assert set(called) <= set(fired)

    asyncio.run(go())
