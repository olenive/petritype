"""Where no thread can be had for a transition function that runs on one, the launch is refused.
The thread is had before the firing takes any token, so a thread the library cannot start is an
error before launch: ``ThreadUnavailableError``, the error met its cause. No token is taken,
no firing is counted or recorded, no firing id is spent, and the transition function is never run
inline in the thread's place. So in every way of launching: a firing, a run of the
library, a step, a run of either mode, the runtime's ``Fire``, and the protocol
runner's ``fire``, ``step``, ``press`` and ``start``, which answer ``thread_unavailable`` or stop
the net. A transition declared inline needs no thread and fires as before. No way of
launching takes a pool of the program's own, since a pool does not
say how many of its threads are free: a concurrent run waits instead while a transition function of
its own is in flight (``test_a_run_has_a_thread_limit.py``)."""

from unittest.mock import ANY
import asyncio
import datetime
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from petritype import (
    Arcs,
    Clock,
    ControlSpec,
    Counts,
    ExecutionMode,
    Fire,
    FiringCounts,
    Launched,
    LaunchedToken,
    Net,
    NetOperations,
    PathStep,
    Place,
    RunContext,
    Runner,
    SubnetPlace,
    ThreadUnavailableError,
    Timings,
    Transition,
    petri_net,
)

NINE = datetime.datetime(2026, 12, 12, 9, tzinfo=datetime.timezone.utc)
from petritype.runner.owner import Owner
from petritype.runner.registry import Registry
from firing_helpers import fire_and_land, run_one


def one_step(function, *, inline: bool = False, tokens=(1,)) -> Net:
    """``In -(Work)-> Out`` with ``tokens`` in ``In``, recording its events."""
    return NetOperations.build([
        Place("In", int, list(tokens)),
        Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], inline=inline),
    ], exposed=True, record_events=True)


def counting(called: list):
    def function(x: int) -> int:
        called.append(x)
        return x + 10
    return function


def fire_by_name(net: Net) -> None:
    """The runtime's ``Fire``, applied from synchronous code, which launches; then
    what has returned is landed (``catch_up``)."""
    ctx = RunContext(net=net, inbox=asyncio.Queue(), strict=True)
    ctx.inbox.put_nowait(Fire("Work"))
    Runner.drain_inbox(ctx)
    asyncio.run(NetOperations.catch_up(net))


# Each way of launching a firing of the net, each transition function on a thread of its
# own.
WAYS = {
    "a fire of the net's choice": lambda net: asyncio.run(NetOperations.fire(net, wait=True)),
    "a fire by name": lambda net: asyncio.run(NetOperations.fire(net, "Work", wait=True)),
    "a step": lambda net: asyncio.run(NetOperations.step(net, wait=True)),
    "a run limited to one launch": lambda net: asyncio.run(run_one(RunContext(net=net))),
    "a sequential run": lambda net: asyncio.run(Runner.run(RunContext(net=net))),
    "a concurrent run": lambda net: asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))),
    "the runtime's Fire": fire_by_name,
}


def cannot_start(self):
    raise RuntimeError("can't start new thread")


def only_the_first_thread_starts(monkeypatch) -> None:
    """The first thread started from here on starts; every later one cannot."""
    start = threading.Thread.start
    starts: list = []

    def once(self):
        starts.append(self)
        if len(starts) > 1:
            raise RuntimeError("can't start new thread")
        start(self)

    monkeypatch.setattr(threading.Thread, "start", once)


def shut_down() -> ThreadPoolExecutor:
    pool = ThreadPoolExecutor(max_workers=1)
    pool.shutdown()
    return pool


def assert_untouched(net: Net, called: list) -> None:
    """Nothing moved, nothing counted or recorded, the transition function never called."""
    assert called == [], "the transition function was run inline in the thread's place"
    assert net.place("In").tokens == [1] and net.place("In").token_ids == (1,)
    assert net.place("Out").tokens == []
    assert FiringCounts.of_net(net) == Counts()
    assert net.drain_events() == []
    assert net.in_flight == set() and net.last_landed is None


def assert_next_firing_is_the_first(net: Net) -> None:
    """With a thread to be had, the net fires, and its firing is its first: the
    refusal spent no id."""
    asyncio.run(fire_and_land(net))
    assert net.place("Out").tokens == [11]
    assert net.drain_events()[0] == Launched(1, "Work", ANY, (LaunchedToken("x", "In", 1, "take"),))


@pytest.mark.parametrize("way", WAYS)
def test_a_thread_that_cannot_be_started_refuses_the_launch(way, monkeypatch):
    called: list = []
    net = one_step(counting(called))
    monkeypatch.setattr(threading.Thread, "start", cannot_start)
    with pytest.raises(ThreadUnavailableError) as raised:
        WAYS[way](net)
    monkeypatch.undo()
    assert raised.value.transition == "Work" and raised.value.path == ()
    assert isinstance(raised.value.__cause__, RuntimeError)
    assert "can't start new thread" in str(raised.value)
    assert "'Work' did not launch" in str(raised.value) and "nothing was taken" in str(raised.value)
    assert_untouched(net, called)
    assert_next_firing_is_the_first(net)


# Each way of launching that reaches a net inside the net it is asked of.
INSIDE = {
    "a fire of the net's choice": lambda net: asyncio.run(NetOperations.fire(net, wait=True)),
    "a sequential run": lambda net: asyncio.run(Runner.run(RunContext(net=net))),
    "a concurrent run": lambda net: asyncio.run(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT))),
}

def no_thread(so: str = "nothing was taken and no firing was recorded") -> str:
    """The refusal after the name of the transition, ``so`` what became of its firing."""
    return (
        f" did not launch: no thread could be had for its transition function (RuntimeError: can't start new thread), "
        f"so {so}; a transition function runs on a thread of its own unless its transition is declared inline"
    )


TRY_STAYS = no_thread("its firing 1 stays between tries, its next try due")


@pytest.mark.parametrize("way", INSIDE)
def test_a_launch_refused_in_a_net_inside_says_where_its_transition_is(way, monkeypatch):
    """The way down from the net asked to the subnet ``Work`` is in, as what a net
    waits for names it."""
    called: list = []
    inner = one_step(counting(called))
    outer = NetOperations.build([SubnetPlace("Room", inner)], exposed=True)
    monkeypatch.setattr(threading.Thread, "start", cannot_start)
    with pytest.raises(ThreadUnavailableError) as raised:
        INSIDE[way](outer)
    monkeypatch.undo()
    assert (raised.value.transition, raised.value.path) == ("Work", (PathStep("Room"),))
    assert str(raised.value) == f"transition 'Work' (in the net of the subnet place 'Room'){no_thread()}"
    assert_untouched(inner, called)


def a_try_due(tries_in: str) -> tuple[Net, Net]:
    """``Work``, on a thread, in the net ``tries_in`` names, ``outer`` or the subnet
    ``Room``'s ``inner``, failed its first try; its next is due at nine and a second,
    where the clock, standing still, now reads."""
    def fails_first(x: int) -> int:
        if x == 1:
            raise ValueError("not yet")
        return x

    work = Transition("Work", fails_first, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                      tries=2, wait_between_tries=Timings.after(datetime.timedelta(seconds=1)))
    own = [Place("In", int, [1]), Place("Out", int), work]
    inner = NetOperations.build(own if tries_in == "inner" else [Place("Idle", int)], exposed=True)
    outer = NetOperations.build(
        [SubnetPlace("Room", inner), *(own if tries_in == "outer" else [])], exposed=True,
        clock=Clock.simulated(NINE),
    )
    where = inner if tries_in == "inner" else outer
    asyncio.run(NetOperations.fire(where, "Work", wait=True))
    assert NetOperations.in_flight_summary(where).between_tries == 1
    NetOperations.advance(outer, by=datetime.timedelta(seconds=1))
    return outer, inner


@pytest.mark.parametrize("tries_in, asked, path, words", [
    ("inner", "outer", (PathStep("Room"),), " (in the net of the subnet place 'Room')"),
    ("inner", "inner", (), ""),
    ("outer", "inner", None, " (outside this net and the nets inside it)"),
])
def test_a_try_refused_a_thread_says_where_its_transition_is_from_the_net_asked(
    tries_in, asked, path, words, monkeypatch,
):
    """A step launches the tries due anywhere in its tree first: one in a net around
    the net asked has no way down from it, and the words say it is outside it."""
    outer, inner = a_try_due(tries_in)
    monkeypatch.setattr(threading.Thread, "start", cannot_start)
    with pytest.raises(ThreadUnavailableError) as raised:
        asyncio.run(NetOperations.step(outer if asked == "outer" else inner))
    monkeypatch.undo()
    assert (raised.value.transition, raised.value.path) == ("Work", path)
    assert str(raised.value) == f"transition 'Work'{words}{TRY_STAYS}"
    [firing] = [each for net in (outer, inner) for each in net._live.values()]
    assert (firing.handle.id, firing.handle.between_tries, firing.handle.try_number) == (1, True, 1)


# Each call that lands and each run, asked of a net whose ``Work`` has a try due.
CALLS_THAT_LAND = {
    "a fire": lambda net: NetOperations.fire(net),
    "a step": lambda net: NetOperations.step(net),
    "a catch-up": lambda net: NetOperations.catch_up(net),
    "a sequential run": lambda net: Runner.run(RunContext(net=net)),
    "a concurrent run": lambda net: Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)),
}


@pytest.mark.parametrize("call", CALLS_THAT_LAND)
def test_a_try_due_refused_a_thread_stays_due_and_launches_once_one_can_be_had(call, monkeypatch):
    """Each raises the error, which says its firing stays between tries, as it does;
    the next call that lands, with a thread to be had, launches the try."""
    outer, _inner = a_try_due("outer")
    monkeypatch.setattr(threading.Thread, "start", cannot_start)
    with pytest.raises(ThreadUnavailableError) as raised:
        asyncio.run(CALLS_THAT_LAND[call](outer))
    monkeypatch.undo()
    assert str(raised.value) == f"transition 'Work'{TRY_STAYS}"
    assert NetOperations.in_flight_summary(outer).between_tries == 1 and outer.place("In").tokens == []
    assert NetOperations.next_due(outer) == NetOperations.now(outer), "its try is due still"

    [flight] = outer._live.values()
    asyncio.run(NetOperations.catch_up(outer))
    assert flight.handle.try_number == 2 and FiringCounts.of_net(outer).launched == 1


def test_a_launch_of_a_firing_reserved_refused_a_thread_says_it_stays_reserved(monkeypatch):
    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", work, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   waits_for_launch=True),
    ], exposed=True)
    asyncio.run(NetOperations.fire(net))
    monkeypatch.setattr(threading.Thread, "start", cannot_start)
    with pytest.raises(ThreadUnavailableError) as raised:
        asyncio.run(NetOperations.launch(net, "Work"))
    monkeypatch.undo()
    assert str(raised.value) == f"transition 'Work'{no_thread('its firing 1 stays reserved')}"
    assert [each.firing for each in NetOperations.firings_reserved(net)] == [1]


# The ways of launching a firing, each given a pool of the program's own, an executor,
# which none of them takes.
TOOK_AN_EXECUTOR = {
    "a fire": lambda net, pool: asyncio.run(
        NetOperations.fire(net, executor=pool),  # type: ignore[call-arg]
    ),
    "a step": lambda net, pool: asyncio.run(
        NetOperations.step(net, executor=pool),  # type: ignore[call-arg]
    ),
}


@pytest.mark.parametrize("way", TOOK_AN_EXECUTOR)
def test_a_firing_of_the_programs_own_takes_no_executor(way):
    called: list = []
    net = one_step(counting(called))
    with pytest.raises(TypeError, match="executor"):
        TOOK_AN_EXECUTOR[way](net, shut_down())
    assert_untouched(net, called)
    assert_next_firing_is_the_first(net)


@pytest.mark.parametrize("way", WAYS)
def test_an_inline_transition_fires_where_no_thread_can_be_had(way, monkeypatch):
    called: list = []
    net = one_step(counting(called), inline=True)
    monkeypatch.setattr(threading.Thread, "start", cannot_start)
    WAYS[way](net)
    monkeypatch.undo()
    assert called == [1] and net.place("Out").tokens == [11]
    assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, landed=1)


def test_a_run_takes_no_executor():
    with pytest.raises(TypeError, match="thread_pool"):
        RunContext(net=one_step(counting([])), thread_pool=shut_down())  # type: ignore[call-arg]


@pytest.mark.parametrize("mode", [ExecutionMode.SEQUENTIAL, ExecutionMode.CONCURRENT])
def test_a_running_net_stops_when_no_thread_can_be_had(mode, monkeypatch):
    """The first firing has its thread; the second has none, and the run raises with
    the first landed and the second's token where it was. A concurrent run waits for a
    thread while the first transition function is in flight, and once it has landed no
    landing can free one."""
    called: list = []
    net = one_step(counting(called), tokens=(1, 2))
    only_the_first_thread_starts(monkeypatch)
    with pytest.raises(ThreadUnavailableError):
        asyncio.run(Runner.run(RunContext(net=net, mode=mode)))
    monkeypatch.undo()
    assert called == [1]
    assert net.place("In").tokens == [2] and net.place("Out").tokens == [11]
    assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, landed=1)
    assert [type(event).__name__ for event in net.drain_events()] == ["Launched", "Landed"]


# --- the protocol runner ------------------------------------------------------------------


def work(x: int) -> int:
    return x + 10


@petri_net(name="threaded", controls={"go": ControlSpec.fire("Work", "Go")})
def threaded():
    return NetOperations.build([
        Place("In", int, [1, 2]),
        Place("Out", int),
        Transition("Work", work, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])


@petri_net(name="retried")
def retried():
    """``Work``, on a thread, fails its first try, its next due at once."""
    def fails(x: int) -> int:
        raise ValueError("not yet")

    return NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", fails, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")], tries=2,
                   wait_between_tries=Timings.after(datetime.timedelta(seconds=1))),
    ])


class Harness:
    """Assigns ids "1", "2", ... and lands every launch inline."""

    def __init__(self):
        self.owner = Owner(Registry.from_factories([threaded, retried]))
        self.next_id = 0

    async def send(self, method, params=None):
        self.next_id += 1
        request = {"id": str(self.next_id), "method": method}
        if params is not None:
            request["params"] = params
        out = await self.owner.handle(request)
        lines = list(out.lines)
        queue = list(out.launches)
        while queue:
            out = await self.owner.completed(await queue.pop(0).coroutine)
            lines.extend(out.lines)
            queue.extend(out.launches)
        return lines

    async def marking(self):
        [line] = await self.send("get_state")
        places = line["result"]["marking"]["places"]
        return {name: [token["label"] for token in places[name]["tokens"]] for name in ("In", "Out")}


def methods(lines):
    return [line.get("method") or ("result" if "result" in line else "error") for line in lines]


@pytest.mark.asyncio
@pytest.mark.parametrize("act", ["fire", "step", "press"])
async def test_the_runner_answers_thread_unavailable_to_a_fire_a_step_and_a_press(act, monkeypatch):
    harness = Harness()
    await harness.send("load", {"net": "threaded", "threads": 4})
    before = await harness.marking()
    monkeypatch.setattr(threading.Thread, "start", cannot_start)
    lines = await harness.send(act, {"control": "go"} if act == "press" else None)
    monkeypatch.undo()
    assert methods(lines) == ["error"], "no launched, no failed: nothing launched"
    assert lines[0]["error"]["code"] == "thread_unavailable"
    assert "'Work' did not launch" in lines[0]["error"]["message"]
    assert await harness.marking() == before
    [log] = await harness.send("get_log")
    assert log["result"]["entries"] == []
    lines = await harness.send("fire")
    assert lines[0]["method"] == "launched" and lines[0]["params"]["firing"] == 1, "no firing id was spent"


@pytest.mark.asyncio
async def test_a_started_net_stops_when_no_thread_can_be_had(monkeypatch):
    harness = Harness()
    await harness.send("load", {"net": "threaded", "threads": 4})
    only_the_first_thread_starts(monkeypatch)
    lines = await harness.send("start")
    monkeypatch.undo()
    assert methods(lines) == ["result", "launched", "enabled", "landed", "enabled", "execution_stopped"]
    stopped = lines[-1]["params"]
    assert stopped["error_type"] == "ThreadUnavailableError" and stopped["running"] is False
    assert await harness.marking() == {"In": ["2"], "Out": ["11"]}
    [line] = await harness.send("get_state")
    assert line["result"]["running"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("act", ["fire", "step", "start"])
async def test_the_runner_says_a_try_due_refused_a_thread_leaves_its_firing_between_tries(act, monkeypatch):
    """Answered ``thread_unavailable``, or the net stopped ``transition_failed``, in the
    library's words; the state lists the firing between tries still."""
    harness = Harness()
    clock = {"kind": "simulated", "start": "2026-12-12T09:00:00.000Z"}
    await harness.send("load", {"net": "retried", "threads": 4, "clock": clock})
    await harness.send("fire")
    await harness.send("advance")
    monkeypatch.setattr(threading.Thread, "start", cannot_start)
    lines = await harness.send(act)
    monkeypatch.undo()
    if act == "start":
        stopped = lines[-1]["params"]
        assert (stopped["reason"], stopped["error_type"]) == ("transition_failed", "ThreadUnavailableError")
        said = stopped["message"]
    else:
        assert lines[-1]["error"]["code"] == "thread_unavailable"
        said = lines[-1]["error"]["message"]
    assert said == f"transition 'Work'{TRY_STAYS}"
    [state] = await harness.send("get_state")
    assert len(state["result"]["transitions"]["Work"]["between_tries"]) == 1
