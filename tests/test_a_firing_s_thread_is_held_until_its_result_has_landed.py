"""A call of a transition function on a thread counts against the thread limit
from the launch of its try until the net records how that try ended: its firing landed
or failed, or its try failed (``rules/firing.md`` 15). So a function that has returned
holds its thread, and its transition's share of one (rule 16), until a call lands its
result, and the count changes only at a launch, a landing, a failure and a try's
failure, never at the instant a function happens to return. There is one count, and
every reading says the same: ``ThreadLimits``, a refusal for want of a thread, a
transition's waiting for one, a run's own count and the runner's ``in_use`` and
``waiting_for_thread``.

A call that can launch lands what has returned anywhere in its tree before it judges
the thread limit (``rules/firing.md`` 2), so a function that has returned holds the
thread while only readings are made, until the next such call, on any net of the
tree, or a run, lands it.

Transition functions wait at gates the test opens. That a function has returned and is
not landed is made certain by ``NetOperations.until_returned``, which lands nothing,
and by a runner's wake, which the test holds; no test waits by time."""

import asyncio
import datetime
import threading
from typing import Optional

import pytest

from petritype import (
    AbandonedFunctions,
    Arcs,
    Clock,
    ExecutionMode,
    Failed,
    FunctionStillRunningError,
    Landed,
    Launched,
    ManualTime,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    SubnetPlace,
    ThreadLimits,
    Timings,
    Transition,
    TransitionStatuses,
    TryFailed,
    TryLaunched,
    petri_net,
)
from tests.test_a_run_goes_by_rounds import RoundMarks
from tests.test_runner_owner import Harness, result

construct = NetOperations.build
UTC = datetime.timezone.utc
NINE = datetime.datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


class Gates:
    """Transition functions on threads, each call waiting at the gate of the token it
    is handed, opened by the test, ``begun`` set as it comes to it; ``fails`` names the
    tokens whose first call raises once let through."""

    def __init__(self, *tokens: int, fails: tuple[int, ...] = ()) -> None:
        self.open = {token: threading.Event() for token in tokens}
        self.begun = {token: threading.Event() for token in tokens}
        self.fails = set(fails)

    def function(self, x: int) -> int:
        self.begun[x].set()
        if not self.open[x].wait(5):
            raise TimeoutError(f"the gate of {x} never opened")
        if x in self.fails:
            self.fails.discard(x)
            raise ValueError(f"cannot take {x} yet")
        return x * 10


def double(x: int) -> int:
    return x * 2


def kinds(net: Net) -> list[tuple[str, int]]:
    """The moments of the firings drained from ``net``, by kind and firing."""
    return [
        (type(event).__name__, event.firing) for event in net.drain_events()
        if isinstance(event, (Launched, Landed, TryFailed, TryLaunched))
    ]


def inner_net(gates: Gates, tokens: tuple[int, ...] = (1,), **work) -> Net:
    """``In -(Work)-> Out``, ``Work`` on a thread, waiting at ``gates``."""
    return construct([
        Place("In", int, list(tokens)), Place("Out", int),
        Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **work),
    ], exposed=True)


def outer_net(holds: Place, *, own: Optional[dict] = None) -> Net:
    """The net around: ``holds``, the place the net inside stands in; ``Own``, on a
    thread, from ``Jobs`` to ``Done``; and ``Booked``, which waits for its launch, from
    ``Bookings``. On a clock that stands still."""
    return construct([
        holds, Place("Jobs", int, [5, 6]), Place("Done", int), Place("Bookings", int, [7]),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")], **(own or {})),
        Transition("Booked", double, inputs=[Arcs.take("x", "Bookings")], outputs=[Arcs.output("y", "Done")],
                   waits_for_launch=True),
    ], exposed=True, clock=Clock.simulated(NINE))


def tree(where: str, inner: Net) -> tuple[Net, list[Net]]:
    """The net around ``inner``, with ``inner`` in a subnet place, in a token, or in a
    subnet place of a net in a token; and the nets from the outermost down to the one
    around ``inner``."""
    if where == "subnet":
        outer = outer_net(SubnetPlace("Room", inner))
        return outer, [outer]
    if where == "token":
        outer = outer_net(Place("Desks", Net, [inner], nested=True))
        return outer, [outer]
    middle = construct([
        SubnetPlace("Room", inner), Place("Jobs", int, [8]), Place("Done", int),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True)
    outer = outer_net(Place("Desks", Net, [middle], nested=True))
    return outer, [outer, middle]


WHERE = pytest.mark.parametrize("where", ["subnet", "token", "two levels down"])


def counted(net: Net) -> dict[int, int]:
    return ThreadLimits.of_net(net, 1).in_flight


# --- a function that has returned -----------------------------------------------------------------


@WHERE
@pytest.mark.asyncio
async def test_a_function_that_has_returned_holds_its_thread_until_a_call_lands_its_result(where):
    """With one thread, a call in a net inside that has returned holds it, as every
    reading of every net around says: the count, the threads in use, and ``Own``
    waiting for a thread, firable, its tokens in place. A reading lands nothing. A
    fire of ``Own`` on the net around lands the result first and launches on the
    thread it gave back."""
    gates = Gates(1)
    inner = inner_net(gates)
    outer, around = tree(where, inner)
    inside = await NetOperations.fire(inner, "Work", threads=1)
    assert inside is not None and counted(outer) == {1: 1}
    gates.open[1].set()
    await NetOperations.until_returned(outer)
    assert inside.outcome is None, "returned, and not landed"
    for net in around:
        thread_limit = ThreadLimits.of_net(net, 1)
        assert thread_limit.in_flight == {1: 1} and ThreadLimits.in_use(thread_limit) == 1
        assert ThreadLimits.waiting(net, thread_limit) == ["Own"]
        assert TransitionStatuses.of_net(net)["Own"].firable and net.place("Done").tokens == []
    assert outer.place("Jobs").tokens == [5, 6], "nothing launched, tokens in place"
    assert inside.outcome is None, "no reading landed it"
    own = await NetOperations.fire(around[-1], "Own", threads=1)
    assert inside.outcome is not None and inside.outcome.landed, "the fire landed it first"
    assert own is not None and counted(outer) == {1: 1}, "Own holds the thread it gave back"
    [outcome] = await NetOperations.wait(around[-1], [own])
    assert outcome is not None and outcome.landed and counted(outer) == {}


@pytest.mark.asyncio
async def test_a_call_in_its_own_net_is_landed_first_by_a_fire_a_step_and_a_launch_there():
    """A function of the net's own that has returned holds the thread as every reading
    says, until a call on the net lands it: a fire, a step and a launch land it before
    they judge the thread limit, its landing told before the next launch."""
    for act in ("fire", "step", "launch"):
        gates = Gates(5, 6)
        net = construct([
            Place("Jobs", int, [5, 6]), Place("Done", int), Place("Bookings", int, [7]),
            Transition("Own", gates.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")],
                       auto_concurrency=2),
            Transition("Booked", double, inputs=[Arcs.take("x", "Bookings")], outputs=[Arcs.output("y", "Done")],
                       waits_for_launch=True),
        ], exposed=True, record_events=True)
        if act == "launch":
            await NetOperations.fire(net, "Booked", threads=1)
        first = await NetOperations.fire(net, "Own", threads=1)
        assert first is not None
        gates.open[5].set()
        await NetOperations.until_returned(net)
        assert first.outcome is None and counted(net) == {1: 1}
        thread_limit = ThreadLimits.of_net(net, 1)
        assert ThreadLimits.waiting(net, thread_limit) == ["Own"], act
        gates.open[6].set()
        net.drain_events()
        if act == "fire":
            second = await NetOperations.fire(net, "Own", threads=1)
        elif act == "step":
            [second] = [each for each in await NetOperations.step(net, threads=1) if each.transition == "Own"]
        else:
            second = await NetOperations.launch(net, "Booked", threads=1)
        assert first.outcome is not None and first.outcome.landed, act
        assert kinds(net)[:2] == [("Landed", first.id), ("Launched", second.id)], act
        assert counted(net) == {1: 1}, act
        await NetOperations.wait(net, [second])
        assert counted(net) == {}, act


# --- a try that failed ----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_try_that_failed_holds_its_thread_until_its_failure_is_recorded():
    """A try whose function raised, with a try to follow, holds the thread until a call
    records its failure (``TryFailed``), as the readings say; a fire around records it
    first and launches on the thread it gave back, since between tries the firing holds
    none. Its next try takes the thread again at its launch, holding it until a call
    lands its firing."""
    gates = Gates(1, fails=(1,))
    inner = inner_net(gates, tries=2)
    outer, _around = tree("subnet", inner)
    inside = await NetOperations.fire(inner, "Work", threads=1)
    assert inside is not None
    gates.open[1].set()
    await NetOperations.until_returned(outer)
    assert inside.outcome is None and not inside.between_tries, "its try failed, and the failure is not recorded"
    assert counted(outer) == {1: 1} and ThreadLimits.waiting(outer, ThreadLimits.of_net(outer, 1)) == ["Own"]
    own = await NetOperations.fire(outer, "Own", threads=1)
    assert inside.between_tries, "the fire recorded the try's failure first"
    assert own is not None and counted(outer) == {1: 1}, "between tries Work holds no thread; Own holds it"
    [outcome] = await NetOperations.wait(outer, [own])
    assert outcome is not None and outcome.landed and counted(outer) == {}
    NetOperations.advance(outer, by=datetime.timedelta(seconds=1))
    await NetOperations.catch_up(inner)
    assert inside.try_number == 2 and not inside.between_tries and counted(outer) == {1: 1}
    await NetOperations.until_returned(outer)
    assert inside.outcome is None and counted(outer) == {1: 1}, "the next try holds it until its firing lands"
    assert ThreadLimits.waiting(outer, ThreadLimits.of_net(outer, 1)) == ["Own"]
    own = await NetOperations.fire(outer, "Own", threads=1)
    assert inside.outcome is not None and inside.outcome.landed, "the fire landed it first"
    assert own is not None and counted(outer) == {1: 1}
    await NetOperations.wait(outer, [own])
    assert counted(outer) == {}


# --- a share of a thread --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_share_of_a_thread_is_held_from_its_launch_until_its_landing():
    """Two calls at two to a thread fill the one thread. One returns, and its share is
    still held: ``Own``, at two to a thread, reads waiting for a thread until a call
    lands the one that returned. A fire of ``Own`` lands it first, and ``Own`` fits
    beside the call still running."""
    gates = Gates(1, 2)
    inner = inner_net(gates, tokens=(1, 2), per_thread=2, auto_concurrency=2)
    outer = outer_net(SubnetPlace("Room", inner), own={"per_thread": 2})
    launched = await NetOperations.step(inner, threads=1)
    assert len(launched) == 2 and counted(outer) == {2: 2}
    gates.open[1].set()
    await NetOperations.until_returned(outer)
    thread_limit = ThreadLimits.of_net(outer, 1)
    assert thread_limit.in_flight == {2: 2} and ThreadLimits.in_use(thread_limit) == 1
    assert ThreadLimits.waiting(outer, thread_limit) == ["Own"]
    own = await NetOperations.fire(outer, "Own", threads=1)
    [landed] = [each for each in launched if each.outcome is not None]
    assert landed.outcome is not None and landed.outcome.landed, "the fire landed it first"
    assert own is not None and counted(outer) == {2: 2}, "Own beside the call still running"
    await NetOperations.wait(outer, [own])
    gates.open[2].set()
    await NetOperations.wait(inner, launched)
    assert counted(outer) == {}


# --- a run ----------------------------------------------------------------------------------------


class WaitMarks(asyncio.Queue):
    """An inbox that says when a run waits on it for a change (``waits``)."""

    def __init__(self) -> None:
        super().__init__()
        self.waits = asyncio.Event()

    async def get(self):
        self.waits.set()
        return await super().get()


@pytest.mark.asyncio
async def test_a_run_launches_the_next_call_only_once_the_one_before_has_landed():
    """With one thread, a concurrent run whose call has returned, waking it, lands that
    call in the round's land phase before the next round launches the next: its count
    at the round's start holds the call, though the function returned before it."""
    gates = Gates(1, 2)
    gates.open[2].set()
    net = construct([
        Place("In", int, [1, 2]), Place("Out", int),
        Transition("Work", gates.function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   auto_concurrency=2),
    ], exposed=True, record_events=True)
    inbox = WaitMarks()
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=1, inbox=inbox)
    run = asyncio.ensure_future(Runner.run(ctx))
    waited = asyncio.ensure_future(inbox.waits.wait())
    await asyncio.wait({run, waited}, return_when=asyncio.FIRST_COMPLETED)
    waited.cancel()
    assert not run.done(), "the run waits for the call of token 1"
    gates.open[1].set()
    summary = await asyncio.wait_for(run, 5)
    assert summary.quiesced and sorted(net.place("Out").tokens) == [10, 20]
    assert kinds(net) == [("Launched", 1), ("Landed", 1), ("Launched", 2), ("Landed", 2)]


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
@pytest.mark.asyncio
async def test_a_run_launches_a_due_try_in_the_round_that_landed_what_held_its_thread(mode):
    """With one thread, held by ``Own``, whose function returned before the run began,
    the next try of ``Again`` is due and waits as the first round begins. The round lands
    ``Own`` first, before it takes its input, and launches the try then, not a round
    later."""
    gates = Gates(1, 2, fails=(2,))
    net = construct([
        Place("Jobs", int, [1]), Place("Retry", int, [2]), Place("Done", int),
        Transition("Own", gates.function, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
        Transition("Again", gates.function, inputs=[Arcs.take("x", "Retry")], outputs=[Arcs.output("y", "Done")],
                   tries=2),
    ], exposed=True, record_events=True, clock=Clock.simulated(NINE))
    gates.open[2].set()
    again = await NetOperations.fire(net, "Again", threads=1)
    await NetOperations.until_returned(net)
    await NetOperations.catch_up(net)
    assert again is not None and again.between_tries
    own = await NetOperations.fire(net, "Own", threads=1)
    gates.open[1].set()
    await NetOperations.until_returned(net)
    NetOperations.advance(net, by=datetime.timedelta(seconds=1))
    assert own is not None and own.outcome is None and counted(net) == {1: 1}
    marks: list[tuple[bool, bool]] = []
    ctx = RunContext(
        net=net, mode=mode, threads=1,
        inbox=RoundMarks(lambda: marks.append((again.between_tries, own.outcome is not None))),
    )
    summary = await asyncio.wait_for(Runner.run(ctx), 5)
    assert summary.quiesced and again.outcome is not None and again.outcome.landed
    assert marks[:2] == [(True, True), (False, True)], "Own landed as the first round began, the try launched in it"


# --- an abandoned function -----------------------------------------------------------------------


def abandoning(kind: str, source: ManualTime) -> tuple[Clock, dict]:
    """The clock of the net around, read from ``source``, and what ``Work`` declares, so
    that its firing ends as ``kind`` says: past a real-time limit of 5 s, past a
    deadline 5 s after its launch, or cancelled."""
    if kind == "deadline_passed":
        return Clock.simulated(NINE, source=source), {"net_time_deadline": Timings.after(datetime.timedelta(seconds=5))}
    return Clock.real(source), {"real_time_limit": 5}


async def ended(kind: str, outer: Net, inner: Net, source: ManualTime) -> None:
    """End the firing in flight in ``inner``, in ``outer``'s tree, as ``kind`` says,
    its function still running."""
    if kind == "timed_out":
        source.move_on(datetime.timedelta(seconds=6))
        await NetOperations.catch_up(inner)
    elif kind == "deadline_passed":
        NetOperations.advance(outer, by=datetime.timedelta(seconds=5))
        await NetOperations.catch_up(inner)
    else:
        await NetOperations.cancel_in_flight(outer)


@pytest.mark.parametrize("where", ["own", "token"])
@pytest.mark.parametrize("kind", ["timed_out", "deadline_passed", "cancelled"])
@pytest.mark.asyncio
async def test_an_abandoned_function_holds_its_thread_until_its_return_is_told(kind, where):
    """With one thread, ``Work``'s firing ends with its function still running,
    abandoned, in the net around or in a net in a token. The function holds the thread
    after its firing failed: ``Own`` reads waiting for a thread, and a fire or a step of
    the net is refused while the function runs; once it has returned, and until a call
    tells its return, it holds the thread still. Then ``Own`` launches."""
    source = ManualTime(NINE)
    began, gate = threading.Event(), threading.Event()

    def slow(x: int) -> int:
        began.set()
        if not gate.wait(5):
            raise TimeoutError("the gate never opened")
        return x

    clock, settings = abandoning(kind, source)
    work = [
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], **settings),
    ]
    own = [
        Place("Jobs", int, [5]), Place("Done", int),
        Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ]
    if where == "own":
        outer = inner = construct([*work, *own], exposed=True, clock=clock, record_events=True)
    else:
        inner = construct(work, exposed=True, record_events=True)
        outer = construct([Place("Desks", Net, [inner], nested=True), *own], exposed=True, clock=clock)
    firing = await NetOperations.fire(inner, "Work", threads=1)
    assert firing is not None and await asyncio.to_thread(began.wait, 5)
    await ended(kind, outer, inner, source)
    assert firing.outcome is not None and firing.outcome.kind == kind
    [failed] = [event for event in inner.drain_events() if isinstance(event, Failed)]
    assert failed.abandoned, "its function runs on, abandoned"
    for returned in (False, True):
        thread_limit = ThreadLimits.of_net(outer, 1)
        assert thread_limit.in_flight == {1: 1}, "it holds the thread"
        assert ThreadLimits.waiting(outer, thread_limit) == ["Own"] and TransitionStatuses.of_net(outer)["Own"].firable
        assert AbandonedFunctions.in_tree(outer, sweep=False), "its return not told"
        if not returned:
            with pytest.raises(FunctionStillRunningError):
                await NetOperations.fire(outer, "Own", threads=1)
            with pytest.raises(FunctionStillRunningError):
                await NetOperations.step(outer, threads=1)
            gate.set()
            await NetOperations.until_returned(outer)
    assert outer.place("Jobs").tokens == [5], "nothing launched"
    await NetOperations.catch_up(outer)
    assert not AbandonedFunctions.in_tree(outer, sweep=False) and counted(outer) == {}, "told, the thread is free"
    launched = await NetOperations.fire(outer, "Own", threads=1, wait=True)
    assert launched is not None and launched.outcome is not None and launched.outcome.landed


@pytest.mark.asyncio
async def test_the_runner_tells_an_abandoned_function_s_thread_held_until_its_function_returned():
    """With one thread, ``Slow`` runs out of time, its function abandoned: ``failed``
    tells no thread given back, the state still has the thread in use and ``Other``
    waiting for it. A fire of ``Other`` is refused, the function still running. Its
    ``function_returned`` is followed by the thread given back, and ``Other`` waits no
    more."""
    source = ManualTime(NINE)
    began, gate = threading.Event(), threading.Event()

    def slow(x: int) -> int:
        began.set()
        if not gate.wait(5):
            raise TimeoutError("the gate never opened")
        return x

    @petri_net(name="slow-and-other")
    def slow_and_other():
        return construct([
            Place("Jobs", int, [1]), Place("Others", int, [2]), Place("Done", int),
            Transition("Slow", slow, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")],
                       real_time_limit=5),
            Transition("Other", double, inputs=[Arcs.take("x", "Others")], outputs=[Arcs.output("y", "Done")]),
        ])

    h = Harness(slow_and_other, real_time=source)
    told = await h.loaded("slow-and-other", threads=1)
    lines = await h.send("fire", {"transition": "Slow"}, land=False)
    assert waiting(lines, "Other") == [True]
    told += lines
    wake = h.pending.pop(0)
    assert await asyncio.to_thread(began.wait, 5), "Slow's function never began"
    source.move_on(datetime.timedelta(seconds=6))
    lines = await h._follow(await h.owner.completed(await wake.coroutine), False)
    [failed] = [line["params"] for line in lines if line.get("method") == "failed"]
    assert (failed["kind"], failed["abandoned"]) == ("timed_out", True)
    assert thread_limits(lines) == [], "no thread given back"
    told += lines
    state = result(await h.send("get_state", {}, land=False))
    assert state["threads"] == {"limit": 1, "in_use": [[1, 1]]}
    assert state["transitions"]["Other"]["waiting_for_thread"] is True
    assert [entry["transition"] for entry in state["abandoned"]] == ["Slow"]
    refused = await h.send("fire", {"transition": "Other"}, land=False)
    assert refused[-1]["error"]["code"] == "function_still_running"
    gate.set()
    lines = await h.returned()
    assert [line.get("method") for line in lines][:2] == ["function_returned", "enabled"]
    assert lines[1]["params"]["threads"] == {"limit": 1, "in_use": []}
    assert lines[1]["params"]["transitions"]["Other"]["waiting_for_thread"] is False
    told += lines
    lines = await h.send("fire", {"transition": "Other", "wait": True})
    assert [entry["status"] for entry in result(lines)["firings"]] == ["landed"]
    told += lines
    assert all(
        sum(count / per_thread for per_thread, count in each["in_use"]) <= each["limit"] for each in thread_limits(told)
    )


# --- the runner -----------------------------------------------------------------------------------


def the_runner_s_net(gate: threading.Event):
    """``Slow``, on a thread, in the subnet of ``Room``, waits at ``gate``; ``Own``, on a
    thread, takes what is injected at ``Jobs``."""

    def slow(x: int) -> int:
        if not gate.wait(5):
            raise TimeoutError("the gate never opened")
        return x

    @petri_net(name="room-and-jobs")
    def room_and_jobs():
        room = construct([
            Place("In", int, [1]), Place("Out", int),
            Transition("Slow", slow, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
        ])
        return construct([
            SubnetPlace("Room", room), Place("Jobs", int, port=True), Place("Done", int),
            Transition("Own", double, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
        ])

    return room_and_jobs


def thread_limits(lines: list) -> list[dict]:
    """Every ``threads`` the lines tell, an ``enabled``'s and a state's."""
    found = []
    for line in lines:
        params = line.get("params") or {}
        for each in (params, (params.get("notification") or {}).get("params") or {}):
            if "threads" in each and each["threads"] is not None:
                found.append(each["threads"])
        if "result" in line and isinstance(line["result"], dict) and "threads" in line["result"]:
            found.append(line["result"]["threads"])
    return found


def waiting(lines: list, transition: str) -> list[bool]:
    """Each ``waiting_for_thread`` the loaded net's ``enabled`` lines tell of ``transition``."""
    return [
        line["params"]["transitions"][transition]["waiting_for_thread"] for line in lines
        if line.get("method") == "enabled" and transition in line["params"]["transitions"]
    ]


@pytest.mark.asyncio
async def test_the_runner_tells_the_library_s_count_and_a_fire_lands_what_holds_the_thread_first():
    """With one thread, ``Slow`` in the subnet launches and runs on. ``Own``, injected for, is
    told waiting for a thread, and ``in_use`` is at the limit, as the state says too. Once
    ``Slow`` has returned, its wake not handled yet, a fire of ``Own`` is served once ``Slow`` has
    landed: its ``landed`` and the answer that waited for it are told before ``Own``'s
    ``launched``, and ``Own`` launches on the thread it gave back."""
    gate = threading.Event()
    h = Harness(the_runner_s_net(gate))
    told = await h.loaded("room-and-jobs", threads=1)
    lines = await h.send("fire", {"wait": True}, land=False)  # answered once Slow, in a net inside, has ended
    assert [line["params"]["event"]["params"]["transition"] for line in lines
            if line.get("method") == "nested" and line["params"]["event"]["method"] == "launched"] == ["Slow"]
    told += lines
    wake = h.pending.pop(0)
    lines = await h.send("inject", {"place": "Jobs", "token": 5}, land=False)
    assert waiting(lines, "Own") == [True]
    told += lines
    state = await h.send("get_state", {}, land=False)
    assert result(state)["threads"] == {"limit": 1, "in_use": [[1, 1]]}
    assert result(state)["transitions"]["Own"]["waiting_for_thread"] is True
    told += state
    gate.set()
    landing = await wake.coroutine  # Slow has returned, and nothing has landed it
    lines = await h.send("fire", {"transition": "Own", "wait": True}, land=False)
    assert [
        (line["params"]["event"]["method"], line["params"]["event"]["params"]["transition"])
        if line.get("method") == "nested" else (line.get("method"), line.get("params", {}).get("transition"))
        for line in lines if line.get("method") in ("nested", "launched")
    ][:2] == [("landed", "Slow"), ("launched", "Own")], lines
    [slow] = [at for at, line in enumerate(lines) if line.get("id") == "2"]
    assert lines[slow]["result"]["firings"][0]["status"] == "landed"
    assert slow < [line.get("method") for line in lines].index("launched")
    told += lines
    assert (await h.owner.completed(landing)).lines == [], "a request landed what it was for"
    lines = await h.land()
    assert [entry["status"] for entry in result(lines)["firings"]] == ["landed"]
    told += lines
    told_limits = thread_limits(told)
    assert told_limits and all(
        sum(count / per_thread for per_thread, count in each["in_use"]) <= each["limit"] for each in told_limits
    ), told_limits
    assert {"limit": 1, "in_use": [[1, 1]]} in told_limits and told_limits[-1]["in_use"] == []


@pytest.mark.asyncio
async def test_the_runner_tells_a_landing_before_a_launch_its_thread_waited_for():
    """``Own``'s call has returned and its landing waits on the runner's wake: a fire of
    it again lands the first, its ``landed`` told before the second's ``launched``, and
    the threads in use told never go above the limit."""
    gate = threading.Event()

    def held(x: int) -> int:
        if x == 5 and not gate.wait(5):
            raise TimeoutError("the gate never opened")
        return x

    @petri_net(name="jobs")
    def jobs():
        return construct([
            Place("Jobs", int, [5, 6], port=True), Place("Done", int),
            Transition("Own", held, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")],
                       auto_concurrency=2),
        ])

    h = Harness(jobs)
    told = await h.loaded("jobs", threads=1)
    lines = await h.send("fire", {"transition": "Own"}, land=False)
    assert waiting(lines, "Own") == [True], "the second token's firing waits for the thread"
    told += lines
    wake = h.pending.pop(0)
    gate.set()
    await wake.coroutine
    lines = await h.send("fire", {"transition": "Own", "wait": True})
    methods = [line.get("method") for line in lines if line.get("method") in ("landed", "launched")]
    assert methods[:2] == ["landed", "launched"], lines
    told += lines
    assert all(
        sum(count / per_thread for per_thread, count in each["in_use"]) <= each["limit"] for each in thread_limits(told)
    )
