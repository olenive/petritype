"""A run goes by rounds. A round takes the input that has arrived,
launches step after step, and lands every firing whose transition function has
returned, in the order the firings were launched. Nothing lands while it launches:
an inline transition function runs as it launches and lands with the others, so a net
that can always fire makes one move a round. A round that changed anything is followed
by the next at once; otherwise the run waits, blocked, until a transition function
returns, input arrives, a real-time limit passes or it is stopped, with no sleep of a
fixed length and no polling. ``pace`` is the least time from the start of one round to
the start of the next: it slows the rounds and never changes their order. In
sequential mode a round is one firing, launched and landed.

The observers of a net are called at every change, not once a round, so where a test
needs to see the rounds it gives the run an inbox that marks each round's look in it
(``RoundMarks``): a round looks once more after taking
its commands and finds it empty, so each mark stands between one round's input and its
launches.

Where a test waits for the run, it counts turns of the event loop (``turns``), which
no timer is needed for, so that it does not depend on the machine's speed; the few
that wait on real time say so, and their bounds are generous."""

import asyncio
import datetime
import threading

import pytest

from petritype import (
    Arcs,
    Clock,
    Counts,
    ExecutionMode,
    Extend,
    FiringCounts,
    Guards,
    Landed,
    Launched,
    ManualTime,
    Nested,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    TimedOutError,
    Transition,
    TransitionFailedError,
)

MODES = [ExecutionMode.CONCURRENT, ExecutionMode.SEQUENTIAL]
MODE_IDS = ["concurrent", "sequential"]


async def turns(n: int = 50) -> None:
    """``n`` turns of the event loop. What a run does in them needs no timer: a run
    that waits on a timer does not get there."""
    for _ in range(n):
        await asyncio.sleep(0)


class RoundMarks(asyncio.Queue):
    """An inbox that calls ``each_round`` when a round looks in it and finds it empty,
    which a round does once, after taking its commands: so ``each_round`` is called
    between a round's input and its launches. ``asyncio.Queue.get``, which a run that
    waits for input uses, never finds it empty."""

    def __init__(self, each_round) -> None:
        super().__init__()
        self.each_round = each_round

    def get_nowait(self):
        try:
            return super().get_nowait()
        except asyncio.QueueEmpty:
            self.each_round()
            raise


def told(seen: list, *places: str):
    """An observer that appends the event's kind and the marking of ``places`` as the
    event left it, and the in-flight set of the net it happened in."""
    def observe(event, _path, net: Net) -> None:
        seen.append((type(event).__name__, tokens(net, *places), set(net.in_flight)))
    return observe


class LookedAtQueue(asyncio.Queue):
    """An inbox that counts how often a run looks in it."""

    def __init__(self) -> None:
        super().__init__()
        self.looks = 0

    def get_nowait(self):
        self.looks += 1
        return super().get_nowait()


def keep(x: int) -> int:
    return x


def more(n: int) -> int:
    return n + 1


def under(n: int, limit: int) -> bool:
    return n < limit


def counter(limit=None) -> Net:
    """``Count`` holds one number; ``Tick``, inline, takes it and puts back one more,
    so the net can always fire, or, with ``limit``, until it reaches it."""
    guard = None if limit is None else Guards.function(under)
    return NetOperations.build([
        Place("Count", int, [0]),
        Transition("Tick", more, inline=True, guard=guard,
                   inputs=[Arcs.take("n", "Count")], outputs=[Arcs.output("m", "Count")]),
    ], params=None if limit is None else {"limit": limit}, record_events=True)


def chain() -> Net:
    """``In -(A)-> Mid -(B)-> Out``, both inline, one token."""
    return NetOperations.build([
        Place("In", int, [1]), Place("Mid", int), Place("Out", int),
        Transition("A", keep, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Mid")]),
        Transition("B", keep, inline=True, inputs=[Arcs.take("x", "Mid")], outputs=[Arcs.output("y", "Out")]),
    ], record_events=True)


def idle_net() -> Net:
    """``In -(Work)-> Out``, inline, and nothing in ``In``; exposed, so that the
    program may put tokens there."""
    return NetOperations.build([
        Place("In", int), Place("Out", int),
        Transition("Work", keep, inline=True, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True)


def tokens(net: Net, *places: str) -> list[list]:
    return [list(net.place(place).tokens) for place in places]


# --- one move a round ------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_an_always_firable_net_of_inline_transition_functions_makes_one_move_a_round(mode):
    """Each round launches ``Tick`` and lands it, its number seen once, at its landing.
    Rewritten from the observers' call once a round, which saw each number once."""
    net = counter()
    seen: list = []
    ctx = RunContext(net=net, mode=mode, stop=asyncio.Event(), inbox=RoundMarks(lambda: seen.append("round")))
    NetOperations.observe(net, told(seen, "Count"))

    def stop_at_five(event, _path, _net) -> None:
        if isinstance(event, Landed) and event.firing == 5:
            assert ctx.stop is not None
            ctx.stop.set()

    NetOperations.observe(net, stop_at_five)
    await asyncio.wait_for(Runner.run_indefinitely(ctx), 5)  # a bound against a hang only
    a_round = lambda n: ["round", ("Launched", [[]], {"Tick"}), ("Landed", [[n]], set())]  # noqa: E731
    assert seen == [step for n in range(1, 6) for step in a_round(n)]
    assert FiringCounts.of_net(net) == Counts(reserved=5, launched=5, landed=5)
    said = [(type(event).__name__, event.firing) for event in net.drain_events()]
    assert said == [(kind, firing) for firing in range(1, 6) for kind in ("Launched", "Landed")]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_what_an_inline_transition_function_puts_out_is_seen_by_the_next_round_not_its_own(mode):
    """``B`` takes what ``A`` puts out, in the round after ``A``'s, and a run that ends
    makes one more round, which finds nothing to do. Rewritten from the observers' call
    once a round."""
    net = chain()
    seen: list = []
    NetOperations.observe(net, told(seen, "In", "Mid", "Out"))
    summary = await Runner.run(RunContext(net=net, mode=mode, inbox=RoundMarks(lambda: seen.append("round"))))
    assert summary.quiesced
    assert seen == [
        "round", ("Launched", [[], [], []], {"A"}), ("Landed", [[], [1], []], set()),
        "round", ("Launched", [[], [], []], {"B"}), ("Landed", [[], [], [1]], set()),
        "round",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_a_run_that_ends_makes_one_move_a_round_until_none_is_left(mode):
    net = counter(limit=3)
    seen: list = []
    NetOperations.observe(net, lambda event, _path, observed: seen.append(
        (type(event).__name__, list(observed.place("Count").tokens))))
    await Runner.run(RunContext(net=net, mode=mode, inbox=RoundMarks(lambda: seen.append("round"))))
    assert seen == [
        "round", ("Launched", []), ("Landed", [1]),
        "round", ("Launched", []), ("Landed", [2]),
        "round", ("Launched", []), ("Landed", [3]),
        "round",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_a_round_that_changed_the_net_only_before_its_choice_and_launched_nothing_is_the_last(mode):
    """The run's round takes an ``Extend`` into ``Out``, from which nothing takes, and
    launches nothing: nothing has changed since its choice, so the run ends with that
    round, the net at rest, where it went round once more to find the same."""
    net = idle_net()
    rounds: list[int] = []
    inbox = RoundMarks(lambda: rounds.append(1))
    inbox.put_nowait(Extend("Out", [5]))
    summary = await Runner.run(RunContext(net=net, mode=mode, inbox=inbox))
    assert len(rounds) == 1 and (summary.quiesced, summary.waiting) == (True, None)
    assert tokens(net, "In", "Out") == [[], [5]]


async def echo(x: int) -> int:
    return x


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_a_round_that_lands_the_last_firing_before_its_choice_is_the_last(mode):
    """``Work`` is async. A concurrent round launches it, and the next lands it before
    its choice, which finds nothing more to launch: that round is the run's last, where
    it went round once more. One firing at a time, the round that launches it lands it,
    and the round after finds nothing."""
    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Work", echo, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])
    rounds: list[int] = []
    summary = await Runner.run(RunContext(net=net, mode=mode, inbox=RoundMarks(lambda: rounds.append(1))))
    assert len(rounds) == 2 and (summary.quiesced, summary.waiting) == (True, None)
    assert tokens(net, "In", "Out") == [[], [1]]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_a_net_that_never_rests_runs_flat_out_and_lets_the_programs_tasks_run(mode):
    """With no pace the next round starts after one turn of the event loop, so a task
    of the program's own gets its turn and can stop the run."""
    net = counter()
    ctx = RunContext(net=net, mode=mode, stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    await turns(20)
    assert ctx.stop is not None
    ctx.stop.set()
    await asyncio.wait_for(run, 5)  # a bound against a hang only
    moves = FiringCounts.of_net(net).landed
    assert 5 <= moves <= 25, "a move a round, a round a turn of the loop"
    assert net.place("Count").tokens == [moves]


# --- waiting, and what wakes a run that waits ----------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_with_no_pace_a_quiet_run_wakes_for_nothing(mode):
    """With nothing to fire, the run makes one round and waits: no round, no look in
    the inbox and no observer call follow while nothing happens (real time: 0.3 s of
    it, in which a run that polled would look). Rewritten from the observers' call
    once a round: with nothing changed, the observer is not called at all."""
    net = idle_net()
    inbox = LookedAtQueue()
    calls: list = []
    NetOperations.observe(net, lambda event, _path, observed: calls.append(event))
    ctx = RunContext(net=net, mode=mode, inbox=inbox, stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    await turns()
    looks = inbox.looks
    assert looks == 1 and calls == [], "one round, which changed nothing"
    await asyncio.sleep(0.3)
    assert calls == [] and inbox.looks == looks, "nothing woke the run"
    assert ctx.stop is not None
    ctx.stop.set()
    await asyncio.wait_for(run, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_input_wakes_a_run_that_waits(mode):
    """The round input wakes takes it and fires; the next finds nothing and waits. The
    command the wait took is applied before the round looks in the inbox."""
    net = idle_net()
    seen: list = []
    NetOperations.observe(net, told(seen, "In", "Out"))
    ctx = RunContext(net=net, mode=mode, inbox=RoundMarks(lambda: seen.append("round")), stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    await turns()
    assert ctx.inbox is not None
    ctx.inbox.put_nowait(Extend("In", [7]))
    await turns()
    assert seen == [
        "round",
        ("Added", [[7], []], set()), "round", ("Launched", [[], []], {"Work"}), ("Landed", [[], [7]], set()),
        "round",
    ]
    assert ctx.stop is not None
    ctx.stop.set()
    await asyncio.wait_for(run, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_the_command_that_woke_a_run_is_taken_first(mode):
    """The wait takes the first command from the inbox to learn that input arrived;
    the round it wakes applies that one first, then the rest, in the order they came."""
    net = idle_net()
    ctx = RunContext(net=net, mode=mode, inbox=asyncio.Queue(), stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    await turns()
    assert ctx.inbox is not None
    for n in (1, 2, 3):
        ctx.inbox.put_nowait(Extend("In", [n]))
    await turns()
    assert net.place("Out").tokens == [1, 2, 3]
    assert ctx.stop is not None
    ctx.stop.set()
    await asyncio.wait_for(run, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_a_run_cancelled_as_input_arrives_leaves_the_command_in_the_inbox(mode):
    net = idle_net()
    ctx = RunContext(net=net, mode=mode, inbox=asyncio.Queue(), stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    await turns()
    assert ctx.inbox is not None
    ctx.inbox.put_nowait(Extend("In", [1]))
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    await turns()
    assert ctx.inbox.qsize() == 1 and net.place("In").tokens == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_a_run_stopped_as_input_arrives_leaves_the_command_in_the_inbox(mode):
    """The wait takes the command as the stop wakes it too; the run ends before a round
    applies it, so it goes back to the inbox."""
    net = idle_net()
    ctx = RunContext(net=net, mode=mode, inbox=asyncio.Queue(), stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    await turns()
    assert ctx.inbox is not None and ctx.stop is not None
    ctx.inbox.put_nowait(Extend("In", [1]))
    ctx.stop.set()
    await asyncio.wait_for(run, 5)
    assert ctx.inbox.qsize() == 1 and net.place("In").tokens == []


@pytest.mark.asyncio
async def test_input_wakes_a_run_that_ends_while_a_transition_function_is_in_flight():
    """A run that ends waits for its transition functions, and input wakes it too: the
    input is taken, and what it enables fires, while the transition function is still in
    flight."""
    gate = asyncio.Event()

    async def held(x: int) -> int:
        await gate.wait()
        return x

    net = NetOperations.build([
        Place("Jobs", int, [1]), Place("Extra", int), Place("Done", int),
        Transition("Slow", held, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
        Transition("Quick", keep, inline=True, inputs=[Arcs.take("x", "Extra")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True)
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=asyncio.Queue())
    run = asyncio.ensure_future(Runner.run(ctx))
    await turns()
    assert net.in_flight == {"Slow"}
    assert ctx.inbox is not None
    ctx.inbox.put_nowait(Extend("Extra", [2]))
    await turns()
    assert net.place("Done").tokens == [2] and net.in_flight == {"Slow"}
    gate.set()
    summary = await asyncio.wait_for(run, 5)
    assert summary.quiesced and net.place("Done").tokens == [2, 1]


@pytest.mark.asyncio
async def test_a_transition_function_that_returns_wakes_a_run_that_waits():
    gate = asyncio.Event()

    async def held(x: int) -> int:
        await gate.wait()
        return x

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Wait", held, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ])
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    await turns()
    assert net.in_flight == {"Wait"} and net.place("Out").tokens == []
    gate.set()
    await turns()
    assert net.place("Out").tokens == [1] and net.in_flight == set()
    assert ctx.stop is not None
    ctx.stop.set()
    await asyncio.wait_for(run, 5)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_a_stop_wakes_a_run_that_waits(mode):
    ctx = RunContext(net=idle_net(), mode=mode, inbox=asyncio.Queue(), stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    await turns()
    assert not run.done()
    assert ctx.stop is not None
    ctx.stop.set()
    await turns()
    assert run.done()
    await run


@pytest.mark.asyncio
async def test_a_real_time_limit_that_passes_wakes_a_run_that_waits():
    """A transition function on a thread that will not return: the run waits, looking
    nowhere, until the firing's limit passes, and the round that wakes it fails the
    firing first, before it looks at its input. Real time is moved by hand, to the
    limit once the run waits."""
    release, source = threading.Event(), ManualTime(datetime.datetime(2026, 12, 24, 9, tzinfo=datetime.timezone.utc))

    def stuck(x: int) -> int:
        release.wait(5)
        return x

    net = NetOperations.build([
        Place("In", int, [1]), Place("Out", int),
        Transition("Stuck", stuck, real_time_limit=5, inputs=[Arcs.take("x", "In")],
                   outputs=[Arcs.output("y", "Out")]),
    ], clock=Clock.real(source))
    inbox = LookedAtQueue()
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, inbox=inbox, stop=asyncio.Event(), threads=2)
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    try:
        await turns()
        assert inbox.looks == 2 and not run.done(), "it waits for the limit"
        source.move_on(datetime.timedelta(seconds=5))
        with pytest.raises(TransitionFailedError) as failed:
            await asyncio.wait_for(run, 5)
    finally:
        release.set()
    assert isinstance(failed.value.__cause__, TimedOutError)
    assert inbox.looks == 2, "the round that launched and the one that found nothing; the one the limit woke ends first"
    assert net.place("In").tokens == [1] and net.place("Out").tokens == []


# --- pace -----------------------------------------------------------------------------------------


def ring() -> Net:
    """Three places in a ring and two tokens going round it, every transition function
    inline, so the net never rests and every round moves both."""
    return NetOperations.build([
        Place("P0", int, [1, 2]), Place("P1", int), Place("P2", int),
        Transition("T0", more, inline=True, inputs=[Arcs.take("n", "P0")], outputs=[Arcs.output("m", "P1")]),
        Transition("T1", more, inline=True, inputs=[Arcs.take("n", "P1")], outputs=[Arcs.output("m", "P2")]),
        Transition("T2", more, inline=True, inputs=[Arcs.take("n", "P2")], outputs=[Arcs.output("m", "P0")],
                   auto_concurrency=2),
    ], record_events=True)


async def _rounds(mode: ExecutionMode, pace) -> tuple[list, list, list]:
    """Eight rounds of a run of ``ring``: the marking each began with, the log, and
    when each began, as the round looked in its inbox."""
    net = ring()
    seen: list = []
    when: list = []
    loop = asyncio.get_running_loop()
    ctx = RunContext(net=net, mode=mode, stop=asyncio.Event())

    def each_round() -> None:
        when.append(loop.time())
        seen.append(tokens(net, "P0", "P1", "P2"))
        if len(seen) == 8:
            assert ctx.stop is not None
            ctx.stop.set()

    ctx.inbox = RoundMarks(each_round)
    await asyncio.wait_for(Runner.run_indefinitely(ctx, pace=pace), 10)
    log = [(type(event).__name__, event.firing, event.transition) for event in net.drain_events()]
    return seen, log, when


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", MODES, ids=MODE_IDS)
async def test_a_pace_spaces_the_rounds_and_keeps_their_order(mode):
    """The same rounds in the same order, paced or not. Paced, the rounds come at least
    about the pace apart (real time: a pace of 0.02 s, and half of it asked for, so
    that a slow round before a quick one cannot fail it; flat out they come well
    under a millisecond apart)."""
    flat_seen, flat_log, _ = await _rounds(mode, None)
    paced_seen, paced_log, when = await _rounds(mode, 0.02)
    assert paced_seen == flat_seen and paced_log == flat_log
    assert len(flat_log) > 8
    gaps = [later - earlier for earlier, later in zip(when, when[1:])]
    assert all(gap >= 0.01 for gap in gaps), gaps


@pytest.mark.asyncio
async def test_a_stop_is_noticed_while_a_pace_is_waited_out():
    """A pace of a minute: the run makes its first round, then waits out the pace,
    and a stop ends it there."""
    net = counter()
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx, pace=60))
    await turns()
    assert net.place("Count").tokens == [1] and not run.done()
    assert ctx.stop is not None
    ctx.stop.set()
    await turns()
    assert run.done()
    await run
    assert FiringCounts.of_net(net) == Counts(reserved=1, launched=1, landed=1)


@pytest.mark.asyncio
@pytest.mark.parametrize("pace", [0, -1, float("inf"), float("nan")])
async def test_a_pace_is_a_number_above_0(pace):
    ctx = RunContext(net=counter(), mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
    with pytest.raises(ValueError, match="a number above 0, or None for none"):
        await Runner.run_indefinitely(ctx, pace=pace)
    assert ctx.net.place("Count").tokens == [0], "refused before any round"


@pytest.mark.asyncio
@pytest.mark.parametrize("pace", [True, "0.1", [0.1]])
async def test_a_pace_that_is_not_a_number_is_refused(pace):
    ctx = RunContext(net=counter(), mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
    with pytest.raises(TypeError, match="a number above 0, or None for none"):
        await Runner.run_indefinitely(ctx, pace=pace)


@pytest.mark.asyncio
async def test_a_whole_number_of_seconds_is_a_pace():
    ctx = RunContext(net=counter(), mode=ExecutionMode.CONCURRENT, stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx, pace=1))
    await turns()
    assert ctx.stop is not None
    ctx.stop.set()
    await asyncio.wait_for(run, 5)
    assert ctx.net.place("Count").tokens == [1]


# --- the land phase -------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_land_phase_lands_in_the_order_launched():
    """``A``, ``B`` and ``C`` launch in one step; once all three wait, their transition
    functions are woken in the order ``C``, ``B``, ``A``, in one turn of the loop, and
    return in that order; the land phase that follows lands them ``A``, ``B``, ``C``.
    Rewritten from an observer awaited once a round, which held the run while it
    released them."""
    gates = {name: asyncio.Event() for name in "ABC"}
    waiting: list = []
    returned: list = []

    def gated(name: str):
        async def function(x: int) -> int:
            waiting.append(name)
            await gates[name].wait()
            returned.append(name)
            return x
        return function

    async def release() -> None:
        while len(waiting) < 3:
            await asyncio.sleep(0)
        for name in "CBA":
            gates[name].set()

    net = NetOperations.build([
        *[Place(f"In{name}", int, [ord(name)]) for name in "ABC"],
        Place("Out", int),
        *[Transition(name, gated(name), inputs=[Arcs.take("x", f"In{name}")], outputs=[Arcs.output("y", "Out")])
          for name in "ABC"],
    ], record_events=True)
    releasing = asyncio.ensure_future(release())
    await asyncio.wait_for(Runner.run(RunContext(net=net, mode=ExecutionMode.CONCURRENT)), 5)
    await releasing
    assert returned == ["C", "B", "A"]
    events = net.drain_events()
    assert [event.transition for event in events if isinstance(event, Launched)] == ["A", "B", "C"]
    assert [event.transition for event in events if isinstance(event, Landed)] == ["A", "B", "C"]
    assert net.place("Out").tokens == [ord("A"), ord("B"), ord("C")]


@pytest.mark.asyncio
async def test_an_inner_firing_lands_in_the_land_phase_after_the_firings_launched_before_it():
    """The outer ``Slow`` is in flight when the net inside, which takes turns with the
    outer net, takes its turn: its transition function lets ``Slow``'s return, and the
    land phase lands ``Slow``, launched first, before the inner firing."""
    gate = asyncio.Event()
    slow_returned: list = []

    async def slow(x: int) -> int:
        await gate.wait()
        slow_returned.append(x)
        return x

    async def inner_function(x: int) -> int:
        gate.set()
        while not slow_returned:
            await asyncio.sleep(0)
        await turns()  # Slow's firing ends after its transition function
        return x

    inner = NetOperations.build([
        Place("In", int, [5]), Place("Out", int),
        Transition("Inner", inner_function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")]),
    ], exposed=True)
    outer = NetOperations.build([
        Place("Jobs", int, [1]), Place("Done", int),
        Place("Desks", Net, [inner], nested=True, stepping="take_turns"),
        Transition("Slow", slow, inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True, record_events=True)
    summary = await asyncio.wait_for(Runner.run(RunContext(net=outer, mode=ExecutionMode.CONCURRENT)), 5)
    assert summary.quiesced
    landed = [
        ("inner" if isinstance(event, Nested) else "outer", (event.event if isinstance(event, Nested) else event))
        for event in outer.drain_events()
    ]
    order = [(where, event.transition) for where, event in landed if isinstance(event, Landed)]
    assert order == [("outer", "Slow"), ("inner", "Inner")]
    assert inner.place("Out").tokens == [5] and outer.place("Done").tokens == [1]
