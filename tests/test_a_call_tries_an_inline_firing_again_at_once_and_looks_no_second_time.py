"""Where an inline firing's next try is due at the instant its try failed, no wait between
its tries, the call that ran the failed try runs the next straight away, whether the call
launched the firing itself or found its try due; and a call takes no second look for
anything that came due while it worked, which waits for the next call that lands
(rules/firing.md 27). The same on a clock that stands still and on one that moves, which
here reads a source each call of ``Mine``'s function moves on. No test waits by time."""

import asyncio
import datetime
from typing import Any

import pytest

from petritype import (
    Arcs, Clock, ExecutionMode, Failed, Fire, Firing, Landed, Launched, ManualTime, Nested, Net, NetOperations, Place,
    RunContext, Runner, SubnetPlace, Timings, Transition, TransitionFailedError, TryFailed, TryLaunched, petri_net,
)
from tests.firing_helpers import as_the_program
from tests.test_runner_owner import Harness, methods

NINE = datetime.datetime(2026, 12, 22, 9, tzinfo=datetime.timezone.utc)
SECOND = datetime.timedelta(seconds=1)
CLOCKS = pytest.mark.parametrize("moving", [False, True], ids=["stands still", "moves"])
WORDS = {Launched: "launched", TryLaunched: "try", TryFailed: "failed try", Landed: "landed", Failed: "failed"}
AGAIN = [("Mine", "try"), ("Mine", "failed try"), ("Mine", "try"), ("Mine", "landed")]
OTHER = [("Other", "try"), ("Other", "landed")]
# A command given as input acts on the run's own net alone.
CHOSEN = pytest.mark.parametrize("inside, chosen", [(False, "the run"), (True, "the run"), (False, "input")])


class Desk:
    """``Mine``, inline, of four tries, the first two failing: its second try due ``first``
    seconds after its first failed, every later one at once. ``Other``, inline, which
    fails its first try, its second due 5 seconds on. On a clock that moves, each call of
    ``Mine``'s function takes 10 seconds of it. With ``booked`` a firing of ``Mine``
    waits for its launch; with ``inside`` ``Mine`` is in a subnet; with ``booking`` there
    is a firing of ``Book`` to reserve; and ``free`` tokens enable ``Free``, inline.
    ``told`` has what happened since ``begin``: each transition and what became of it."""

    def __init__(self, moving: bool, *, first: int = 0, booked: bool = False, inside: bool = False,
                 booking: bool = False, free: int = 0) -> None:
        self.moving, self.source = moving, ManualTime(NINE)
        self.told: list[tuple[str, str]] = []
        self.as_it_works: Any = None  # what the program does as ``Mine``'s function runs
        mine: list[int] = []
        others: list[int] = []

        def works(job: int) -> int:
            mine.append(job)
            if moving:
                self.source.move_on(10 * SECOND)
            if self.as_it_works is not None:
                as_the_program(self.as_it_works)
            if len(mine) <= 2:
                raise ValueError("not yet")
            return job

        def works_again(job: int) -> None:
            others.append(job)
            if len(others) == 1:
                raise ValueError("not yet")

        def pause(start: datetime.datetime, number: int) -> datetime.datetime:
            return start + (first if number == 1 else 0) * SECOND

        nodes = [
            Place("Jobs", int, [1]), Place("Done", int),
            Transition("Mine", works, inputs=[Arcs.take("job", "Jobs")], outputs=[Arcs.output("done", "Done")],
                       inline=True, tries=4, wait_between_tries=Timings.wait_function(pause),
                       waits_for_launch=booked, real_time_limit=600),
        ]
        inner = NetOperations.build(nodes, exposed=True) if inside else None
        self.net = NetOperations.build([
            *(nodes if inner is None else [SubnetPlace("Shop", inner)]),
            Place("Others", int, [1]),
            Transition("Other", works_again, inputs=[Arcs.take("job", "Others")], inline=True, tries=2,
                       wait_between_tries=Timings.after(5 * SECOND)),
            Place("Free Jobs", int, [1] * free),
            Transition("Free", lambda job: None, inputs=[Arcs.take("job", "Free Jobs")], inline=True),
            Place("Bookings", int, [1] if booking else []),
            Transition("Book", lambda booking: None, inputs=[Arcs.take("booking", "Bookings")], waits_for_launch=True,
                       inline=True),
        ], clock=Clock.simulated(NINE, rate=1 if moving else 0, source=self.source), exposed=True)
        self.mine_net: Net = self.net if inner is None else inner

    async def between(self, name: str) -> Firing:
        """``name`` fired once, and between its tries."""
        firing = await NetOperations.fire(self.mine_net if name == "Mine" else self.net, name)
        assert firing is not None and firing.between_tries
        return firing

    def begin(self, observer: Any = None) -> None:
        def heard(event: Any, _path: Any, net: Net) -> None:
            inner = event.event if isinstance(event, Nested) else event
            if type(inner) in WORDS:
                self.told.append((inner.transition, WORDS[type(inner)]))
            if observer is not None:
                observer(inner, net)

        NetOperations.observe(self.net, heard)

    def on(self, seconds: int) -> None:
        """The clock ``seconds`` on."""
        if self.moving:
            self.source.move_on(seconds * SECOND)
        else:
            NetOperations.advance(self.net, by=seconds * SECOND)


# --- a firing the call launches --------------------------------------------------------------------------


@CLOCKS
@pytest.mark.parametrize("call, inside", [
    ("a fire by name", False), ("a fire by name", True), ("a fire", False), ("a fire", True), ("a step", False),
    ("a launch", False),
])
def test_a_call_runs_every_try_due_at_once_of_the_inline_firing_it_launched(call: str, inside: bool, moving: bool):
    """The call answers with the firing landed at its third try. ``Other``'s try, which on
    the clock that moves came due as ``Mine`` ran, is left to the next call."""
    async def go() -> None:
        desk = Desk(moving, inside=inside, booked=call == "a launch")
        await desk.between("Other")
        if call == "a launch":
            await NetOperations.fire(desk.net, "Mine")
        desk.begin()
        if call == "a fire by name":
            firing = await NetOperations.fire(desk.mine_net, "Mine")
        elif call == "a fire":
            firing = await NetOperations.fire(desk.net)
        elif call == "a step":
            [firing] = await NetOperations.step(desk.net)
        else:
            firing = await NetOperations.launch(desk.net, "Mine")
        assert firing is not None and firing.outcome is not None and firing.outcome.landed
        assert desk.told == [("Mine", "launched"), ("Mine", "failed try"), *AGAIN]
        if not moving:
            desk.on(5)
        await NetOperations.catch_up(desk.net)
        assert desk.told[6:] == OTHER

    asyncio.run(go())


@CLOCKS
def test_a_step_lands_all_its_inline_firings_and_then_tries_the_failed_one_again(moving: bool):
    """``Free``, launched in the step after ``Mine``, has run by the time ``Mine``'s failure
    is found."""
    async def go() -> None:
        desk = Desk(moving, free=1)
        await desk.between("Other")
        desk.begin()
        await NetOperations.step(desk.net)
        assert sorted(desk.told[:2]) == [("Free", "launched"), ("Mine", "launched")]
        assert sorted(desk.told[2:4]) == [("Free", "landed"), ("Mine", "failed try")] and desk.told[4:] == AGAIN

    asyncio.run(go())


@CLOCKS
def test_a_call_leaves_an_inline_firing_whose_next_try_is_not_due_at_once_between_its_tries(moving: bool):
    """Its next try is due a second after its first failed."""
    async def go() -> None:
        desk = Desk(moving, first=1)
        desk.begin()
        firing = await NetOperations.fire(desk.net, "Mine")
        assert firing is not None and firing.between_tries
        assert desk.told == [("Mine", "launched"), ("Mine", "failed try")]

    asyncio.run(go())


def test_a_try_due_at_once_waits_while_its_transition_is_switched_off():
    """The program switches ``Mine`` off as each try runs, which fails."""
    async def go() -> None:
        desk = Desk(False)
        desk.begin()
        desk.as_it_works = lambda: NetOperations.switch_off(desk.net, "Mine")
        firing = await NetOperations.fire(desk.net, "Mine")
        assert firing is not None and firing.between_tries and desk.told == [("Mine", "launched"), ("Mine", "failed try")]
        NetOperations.switch_on(desk.net, "Mine")
        await NetOperations.catch_up(desk.net)
        assert desk.told[2:] == AGAIN[:2]

    asyncio.run(go())


# --- a try the call finds due ----------------------------------------------------------------------------


FINDS = ["a catch-up", "a fire by name", "a fire", "a step", "a launch", "a cancel", "a wait"]


async def called(desk: Desk, call: str, mine: Firing) -> None:
    if call == "a catch-up":
        await NetOperations.catch_up(desk.net)
    elif call == "a fire by name":
        await NetOperations.fire(desk.net, "Free")
    elif call == "a fire":
        await NetOperations.fire(desk.net)
    elif call == "a step":
        await NetOperations.step(desk.net)
    elif call == "a launch":
        await NetOperations.launch(desk.net, "Book")
    elif call == "a cancel":
        await NetOperations.cancel(desk.net, "Book")
    else:
        await NetOperations.wait(desk.mine_net, [mine])


async def found_due(call: str, moving: bool, inside: bool, *, first: int, on: int) -> Desk:
    """A desk whose ``Mine``, then ``Other``, failed a first try, the clock ``on`` seconds
    on since, and ``call`` made."""
    desk = Desk(moving, first=first, inside=inside, free=1 if call in ("a fire by name", "a fire", "a step") else 0,
                booking=call in ("a launch", "a cancel"))
    if call in ("a launch", "a cancel"):
        assert await NetOperations.fire(desk.net, "Book") is not None
    mine = await desk.between("Mine")
    await desk.between("Other")
    desk.on(on)
    desk.begin()
    await called(desk, call, mine)
    return desk


NEW = {
    "a fire by name": [("Free", "launched"), ("Free", "landed")], "a fire": [("Free", "launched"), ("Free", "landed")],
    "a step": [("Free", "launched"), ("Free", "landed")], "a launch": [("Book", "launched"), ("Book", "landed")],
    "a cancel": [("Book", "failed")],
}


@CLOCKS
@pytest.mark.parametrize("inside", [False, True], ids=["its own net", "a subnet"])
@pytest.mark.parametrize("call", FINDS)
def test_a_call_that_finds_a_try_due_runs_every_one_due_at_once_after_it_and_looks_no_second_time(
    call: str, inside: bool, moving: bool,
):
    """The call finds ``Mine``'s second try due. On the clock that moves its function takes
    10 seconds, in which ``Other``'s comes due: that is left to the next call."""
    async def go() -> None:
        desk = await found_due(call, moving, inside, first=1, on=1)
        assert desk.told == [*AGAIN, *NEW.get(call, [])]
        if not moving:
            desk.on(4)
        await NetOperations.catch_up(desk.net)
        assert desk.told[len(AGAIN) + len(NEW.get(call, [])):] == OTHER

    asyncio.run(go())


@CLOCKS
@pytest.mark.parametrize("call", FINDS)
def test_a_try_due_at_once_goes_before_another_the_call_found_due_after_it(call: str, moving: bool):
    """Both second tries were due as the call looked, ``Mine``'s first: its later ones run
    straight away, and ``Other``'s then."""
    async def go() -> None:
        desk = await found_due(call, moving, False, first=5, on=6 if moving else 5)
        assert desk.told == [*AGAIN, *OTHER, *NEW.get(call, [])]

    asyncio.run(go())


def test_a_call_fails_no_firing_for_a_deadline_passed_while_it_worked_but_one_whose_try_it_found_due():
    """``Mine``, its try due, takes the clock past the deadlines of ``Near``, whose try was
    due as the call looked, and of ``Far``, whose was not. ``Near`` fails, launching no try;
    ``Far`` fails at the next call."""
    async def go() -> None:
        source, told, runs = ManualTime(NINE), [], []

        def mine(x: int) -> None:
            runs.append(x)
            if len(runs) == 1:
                raise ValueError("not yet")
            source.move_on(20 * SECOND)

        def never(x: int) -> None:
            raise ValueError("no")

        def tried(name: str, function: Any, wait: int, **more: Any) -> list[Any]:
            return [Place(f"{name} in", int, [1]), Transition(
                name, function, inputs=[Arcs.take("x", f"{name} in")], inline=True, tries=2, real_time_limit=600,
                wait_between_tries=Timings.after(wait * SECOND), **more,
            )]

        limit = Timings.after(10 * SECOND)
        net = NetOperations.build([
            *tried("Mine", mine, 1), *tried("Near", never, 2, net_time_deadline=limit),
            *tried("Far", never, 30, net_time_deadline=limit),
        ], clock=Clock.simulated(NINE, rate=1, source=source), exposed=True)
        for name in ("Mine", "Near", "Far"):
            assert (await NetOperations.fire(net, name)).between_tries
        NetOperations.observe(net, lambda event, _path, _net: told.append((event.transition, WORDS[type(event)]))
                              if type(event) in WORDS else None)
        source.move_on(3 * SECOND)
        assert [each.outcome.kind for each in await NetOperations.catch_up(net) if not each.outcome.landed] == ["deadline_passed"]
        assert told == [("Mine", "try"), ("Mine", "landed"), ("Near", "failed")]
        await NetOperations.catch_up(net)
        assert told[3:] == [("Far", "failed")]

    asyncio.run(go())


# --- a run, and the protocol runner ----------------------------------------------------------------------


@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_a_run_launches_in_a_later_look_what_came_due_while_it_worked(mode: ExecutionMode):
    async def go() -> None:
        desk = Desk(True, first=1)
        await desk.between("Mine")
        await desk.between("Other")
        desk.on(1)
        desk.begin()
        assert (await Runner.run(RunContext(desk.net, mode=mode))).quiesced
        assert desk.told == [*AGAIN, *OTHER]

    asyncio.run(go())


@CHOSEN
@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_a_run_tries_its_own_inline_firing_again_before_another_that_came_due_as_it_ran(
    mode: ExecutionMode, inside: bool, chosen: str,
):
    """``Other``'s try comes due while the round's own ``Mine`` runs, launched by the
    run's choice or by a ``Fire`` given as input."""
    async def go() -> None:
        desk = Desk(True, inside=inside)
        await desk.between("Other")
        desk.begin()
        inbox: asyncio.Queue = asyncio.Queue()
        if chosen == "input":
            inbox.put_nowait(Fire("Mine"))
        assert (await Runner.run(RunContext(desk.net, mode=mode, inbox=inbox))).quiesced
        assert desk.told == [("Mine", "launched"), ("Mine", "failed try"), *AGAIN, *OTHER]

    asyncio.run(go())


@CHOSEN
@pytest.mark.parametrize("until, tried", [(9, 0), (10, 1), (19, 1), (20, 2)])
@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_a_run_given_an_instant_tries_its_inline_firing_again_at_once_until_that_has_passed(
    mode: ExecutionMode, inside: bool, until: int, tried: int, chosen: str,
):
    """``Mine``'s tries end at 10, 20 and 30 seconds past nine, each next one due then: one
    due exactly at the instant launches, one due after it does not. ``Other``'s try,
    due at 5, is named."""
    async def go() -> None:
        desk = Desk(True, inside=inside)
        await desk.between("Other")
        desk.begin()
        inbox: asyncio.Queue = asyncio.Queue()
        if chosen == "input":
            inbox.put_nowait(Fire("Mine"))
        summary = await Runner.run(RunContext(desk.net, mode=mode, inbox=inbox), until=NINE + until * SECOND)
        assert desk.told == [("Mine", "launched"), ("Mine", "failed try"), *AGAIN][:2 + 2 * tried]
        waiting = summary.waiting
        assert (waiting.kind, waiting.what, waiting.transition) == ("clock", "try", "Other")

    asyncio.run(go())


@CHOSEN
@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_a_run_leaves_an_inline_firing_whose_next_try_is_not_due_at_once_between_its_tries(
    mode: ExecutionMode, inside: bool, chosen: str,
):
    """On a clock that stands still, its next try due a second after its first failed."""
    async def go() -> None:
        desk = Desk(False, first=1, inside=inside)
        desk.begin()
        inbox: asyncio.Queue = asyncio.Queue()
        if chosen == "input":
            inbox.put_nowait(Fire("Mine"))
        summary = await Runner.run(RunContext(desk.net, mode=mode, inbox=inbox))
        assert [word for name, word in desk.told if name == "Mine"] == ["launched", "failed try"]
        assert (summary.waiting.kind, summary.waiting.transition) == ("clock", "Mine")

    asyncio.run(go())


def test_a_concurrent_round_lands_what_it_launched_and_then_tries_each_inline_firing_again():
    """Two inline firings of one step fail, the clock going on in each: both land, then
    the first is tried until it lands, then the second."""
    async def go() -> None:
        source, told, runs = ManualTime(NINE), [], {"One": 0, "Two": 0}

        def failing(name: str) -> Any:
            def work(x: int) -> None:
                runs[name] += 1
                source.move_on(SECOND)
                if runs[name] <= 2:
                    raise ValueError("not yet")
            return work

        net = NetOperations.build([node for name in runs for node in (
            Place(f"{name} in", int, [1]),
            Transition(name, failing(name), inputs=[Arcs.take("x", f"{name} in")], tries=3, inline=True,
                       real_time_limit=600, wait_between_tries=Timings.after(0 * SECOND)),
        )], clock=Clock.simulated(NINE, rate=1, source=source), exposed=True)
        NetOperations.observe(net, lambda event, _path, _net: told.append((event.transition, WORDS[type(event)]))
                              if type(event) in WORDS else None)
        assert (await Runner.run(RunContext(net, mode=ExecutionMode.CONCURRENT))).quiesced
        words = ["try", "failed try", "try", "landed"]
        assert told == [("One", "launched"), ("Two", "launched"), ("One", "failed try"), ("Two", "failed try"),
                        *((name, word) for name in runs for word in words)]

    asyncio.run(go())


def test_a_run_s_firing_on_a_thread_is_tried_again_in_its_turn():
    """``Mill``, on a thread, takes 10 seconds and fails, its next try due then: ``Other``'s,
    due at 5, goes first."""
    async def go() -> None:
        desk, runs = Desk(True), []

        def mill(x: int) -> None:
            runs.append(x)
            if len(runs) == 1:
                desk.source.move_on(10 * SECOND)
                raise ValueError("not yet")

        net = NetOperations.build([
            SubnetPlace("Desk", desk.net, stepping="passive"), Place("Mill in", int, [1]),
            Transition("Mill", mill, inputs=[Arcs.take("x", "Mill in")], tries=2, real_time_limit=600,
                       wait_between_tries=Timings.after(0 * SECOND)),
        ], clock=Clock.simulated(NINE, rate=1, source=desk.source), exposed=True)
        await desk.between("Other")
        tried: list[str] = []
        NetOperations.observe(net, lambda event, _path, _net: tried.append(event.transition)
                              if isinstance(event := getattr(event, "event", event), TryLaunched) else None)
        await Runner.run(RunContext(net))
        assert tried == ["Other", "Mill"]

    asyncio.run(go())


@pytest.mark.parametrize("mode", list(ExecutionMode))
def test_a_run_whose_input_fails_for_good_launches_nothing_more(mode: ExecutionMode):
    """``Fire`` of an inline transition of one try that fails: the round lands it before it
    launches ``Free``."""
    async def go() -> None:
        def fails(x: int) -> None:
            raise ValueError("no")

        net = NetOperations.build([
            Place("Bad in", int, [1]), Place("Free in", int, [1]),
            Transition("Bad", fails, inputs=[Arcs.take("x", "Bad in")], inline=True),
            Transition("Free", lambda x: None, inputs=[Arcs.take("x", "Free in")], inline=True),
        ], exposed=True)
        inbox: asyncio.Queue = asyncio.Queue()
        inbox.put_nowait(Fire("Bad"))
        with pytest.raises(TransitionFailedError):
            await Runner.run(RunContext(net, mode=mode, inbox=inbox))
        assert len(net.place_named("Free in").tokens) == 1

    asyncio.run(go())


@pytest.mark.asyncio
@pytest.mark.parametrize("running", [False, True], ids=["fired", "started"])
@pytest.mark.parametrize("inside", [False, True], ids=["its own net", "a subnet"])
async def test_the_runner_runs_every_try_due_at_once_of_an_inline_firing_in_the_call_that_launches_it(
    inside: bool, running: bool,
):
    desk = Desk(False, inside=inside)

    @petri_net(name="desk")
    def shop() -> Net:
        return desk.net

    h = Harness(shop)
    await h.send("load", {"net": "desk", "params": {}, "threads": 4})
    await h.send("switch_off", {"transition": "Other"})
    desk.begin()
    await h.send("start" if running else "fire", {}, land=False)
    for launch in h.pending:
        launch.coroutine.close()  # the run's next turn
    assert desk.told == [("Mine", "launched"), ("Mine", "failed try"), *AGAIN]


@pytest.mark.asyncio
@pytest.mark.parametrize("found_by", ["a request that fires it", "a wake"])
async def test_the_runner_wakes_for_a_try_that_came_due_while_its_call_worked(found_by: str):
    """``Other``'s try came due while ``Mine`` ran in the runner's call: the runner hands out
    a wake at once, which launches it."""
    desk = Desk(True, first=0 if found_by.startswith("a request") else 1)

    @petri_net(name="desk")
    def shop() -> Net:
        return desk.net

    h = Harness(shop, real_time=desk.source)
    clock = {"kind": "simulated", "start": "2026-12-22T09:00:00.000Z", "rate": 1}
    assert "result" in (await h.send("load", {"net": "desk", "params": {}, "threads": 4, "clock": clock}))[-1]
    lines: list[dict] = []
    if found_by == "a wake":
        await h.send("fire", {"transition": "Mine"}, land=False)
        await h.send("fire", {"transition": "Other"}, land=False)
        desk.on(1)
        while not lines:
            lines = await asyncio.wait_for(h.land(again=False), 5)
    else:
        await h.send("fire", {"transition": "Other"}, land=False)
        lines = await h.send("fire", {"transition": "Mine"}, land=False)
    assert methods(lines).count("try_launched") == 2 and "landed" in methods(lines)
    assert h.pending, "a wake is out"
    lines = []
    while not lines:
        lines = await asyncio.wait_for(h.land(again=False), 5)
    assert [(line["method"], line["params"]["transition"]) for line in lines if line["method"] != "enabled"] == [
        ("try_launched", "Other"), ("landed", "Other"),
    ]
    assert not h.pending


@pytest.mark.asyncio
@pytest.mark.parametrize("due", ["try", "deadline"])
@pytest.mark.parametrize("ends", ["launch", "cancel"])
async def test_the_runner_wakes_for_what_was_due_that_a_request_s_own_firing_held_back(ends: str, due: str):
    """Two firings of ``Peek``, reserved, read the token that carries ``Other``'s net, whose
    try has come due, or its firing's deadline. The request that launches one, or cancels
    it, looks for what is due before that lets go of the net: once the second has let go, a
    wake at once launches the try, or fails the firing, whose transition is switched off
    then, and none is handed out after the first, nor after that wake."""
    calls: list[int] = []
    inners: list[Net] = []

    def works_again(job: int) -> None:
        calls.append(job)
        if len(calls) == 1:
            raise ValueError("not yet")

    @petri_net(name="lot")
    def lot() -> Net:
        inner = NetOperations.build([
            Place("Others", int, [1]),
            Transition("Other", works_again, inputs=[Arcs.take("job", "Others")], inline=True, tries=2,
                       wait_between_tries=Timings.after(5 * SECOND),
                       **({} if due == "try" else {"net_time_deadline": Timings.after(5 * SECOND)})),
        ], exposed=True)
        inners.append(inner)
        return NetOperations.build([
            Place("Lot", Net, [inner], nested=True, stepping="outer_first"), Place("Peeks", int, [1, 2]),
            Transition("Peek", lambda x, net: None, inputs=[Arcs.take("x", "Peeks"), Arcs.read("net", "Lot")],
                       inline=True, waits_for_launch=True, auto_concurrency=2),
        ], exposed=True)

    source = ManualTime(NINE)
    h = Harness(lot, real_time=source)
    clock = {"kind": "simulated", "start": "2026-12-22T09:00:00.000Z", "rate": 1}
    await h.send("load", {"net": "lot", "params": {}, "threads": 4, "clock": clock})
    await h.send("switch_off", {"transition": "Peek"}, land=False)
    await h.send("fire", {}, land=False)
    await h.send("switch_on", {"transition": "Peek"}, land=False)
    if due == "deadline":
        NetOperations.switch_off(inners[-1], "Other")  # so that no try is due
    for _each in range(2):
        await h.send("fire", {"transition": "Peek"}, land=False)
    source.move_on(6 * SECOND)
    while h.pending:
        await asyncio.wait_for(h.land(again=False), 5)
    assert calls == [1], "Peek holds the net"
    await h.send(ends, {"transition": "Peek"}, land=False)
    assert calls == [1] and not h.pending, "the other holds it still"
    await h.send(ends, {"transition": "Peek"}, land=False)
    assert calls == [1] and len(h.pending) == 1, "a wake is out"
    lines = await asyncio.wait_for(h.land(again=False), 5)
    if due == "try":
        assert calls == [1, 1] and not h.pending
        return
    [failed] = [line["params"]["event"]["params"] for line in lines if line.get("method") == "nested"]
    assert failed["kind"] == "deadline_passed" and calls == [1] and not h.pending
