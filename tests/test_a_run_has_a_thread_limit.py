"""A concurrent run has a thread limit: ``threads``,
16 on every machine unless the program states another, one number for the net and
every net inside it. Each call on a thread uses ``1 / per_thread`` of a thread, counted
exactly, from the launch of its try until its firing lands or fails or its try fails;
an inline transition function and an async one use none. A run
launches a firing only when its transition function can start now: one that would not
fit waits for a thread, firable, with its tokens in their places, holding lower
transitions back and not offered to the selector. A thread the system refuses while a
call counts is a wait too, until a firing lands or fails; with none counting the run
stops
(``test_a_launch_with_no_thread_is_refused.py``). A firing the program asks for itself
counts against the limit too.
"""

import asyncio
import dataclasses
import os
import threading
import time
from fractions import Fraction

import pytest

from petritype import (
    Arcs,
    Counts,
    ExecutionMode,
    Fire,
    Firable,
    FiringCounts,
    Landed,
    Net,
    NetOperations,
    Place,
    RunContext,
    Runner,
    Selectors,
    ThreadLimit,
    ThreadLimits,
    Transition,
    TransitionStatuses,
    WaitingForThreadError,
)
import petritype
from petritype.core.firings import Launching
from petritype.plotting.rustworkx_to_graphviz import NodeLabel
from petritype.runner.translate import Topologies
from tests.test_a_run_goes_by_rounds import RoundMarks

construct = NetOperations.build


class Held:
    """Synchronous transition functions that wait until ``release`` is set, counting
    how many run at once and the most that ever did."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = 0
        self.most = 0
        self.release = threading.Event()

    def function(self):
        def work(x: int) -> int:
            with self.lock:
                self.running += 1
                self.most = max(self.most, self.running)
            try:
                if not self.release.wait(5):
                    raise TimeoutError("never released")
            finally:
                with self.lock:
                    self.running -= 1
            return x
        return work


async def until(condition, within: float = 5.0) -> None:
    deadline = time.monotonic() + within
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("the condition never held")
        await asyncio.sleep(0.002)


async def settled() -> None:
    """Long enough for a run that would launch more to have done so: the launches of
    a step are made before any transition function starts."""
    await asyncio.sleep(0.05)


def keep(x: int) -> int:
    return x


async def keep_async(x: int) -> int:
    return x


def work_net(function, tokens: int, *, per_thread: int = 1, **settings) -> Net:
    """``In -(Work)-> Out``, ``Work`` with as much auto-concurrency as there are tokens."""
    return construct([
        Place("In", int, list(range(tokens))), Place("Out", int),
        Transition("Work", function, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   auto_concurrency=tokens, per_thread=per_thread),
    ], exposed=True, **settings)


# --- the limit ------------------------------------------------------------------------------------


def a_machine_of(monkeypatch: pytest.MonkeyPatch, processors: int) -> None:
    """Python counts ``processors`` processors for the process, by every count it has."""
    monkeypatch.setattr(os, "cpu_count", lambda: processors)
    monkeypatch.setattr(os, "process_cpu_count", lambda: processors, raising=False)
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(processors)), raising=False)


# A machine of fewer processors than the default limit and one of more.
MACHINES = pytest.mark.parametrize("processors", [1, 64], ids=["1 processor", "64 processors"])


class TestTheLimit:

    def test_its_names_say_thread_limit_and_threads_in_use(self):
        """Capacity is a place's alone: the limit on the calls on threads is the thread
        limit, and what counts against it the threads in use, in every public name."""
        assert (petritype.ThreadLimit, petritype.ThreadLimits) == (ThreadLimit, ThreadLimits)
        assert not {"ThreadCapacity", "ThreadCapacities"} & set(petritype.__all__)
        assert not hasattr(petritype, "ThreadCapacity") and not hasattr(petritype, "ThreadCapacities")
        assert [each.name for each in dataclasses.fields(ThreadLimit) if each.init] == ["limit", "in_flight", "refused"]
        assert ThreadLimits.checked_limit(3) == 3 and not hasattr(ThreadLimits, "checked_cap")
        net = work_net(keep, 1)
        assert ThreadLimits.of_net(net, limit=2).limit == 2 and ThreadLimits.of_net(net).limit == 16
        assert Launching.thread_limit(net, 5).limit == 5 and ThreadLimits.of_net(net).limit == 5, "stated, in force"
        assert not hasattr(Launching, "capacity")
        full = ThreadLimit(limit=1, in_flight={1: 1})
        assert ThreadLimits.waiting(net, thread_limit=full) == ["Work"]
        assert Firable.offer(net, thread_limit=full).waiting_for_thread[0].name == "Work"
        refused = WaitingForThreadError("Work", "a fire", limit=1, in_use=Fraction(1))
        assert refused.limit == 1 and not hasattr(refused, "cap")
        assert "since 1 of the thread limit of 1 is in use" in str(refused)
        ctx = RunContext(net=net)
        assert ctx.thread_limit is None and not hasattr(ctx, "capacity")

    @MACHINES
    def test_it_is_16_whatever_the_machine_unless_the_program_states_another(self, monkeypatch, processors):
        a_machine_of(monkeypatch, processors)
        net = work_net(keep, 1)
        assert ThreadLimits.available() == 16
        assert RunContext(net=net).threads is None, "left out, a run judges by the limit in force"
        assert RunContext(net=net, threads=None).threads is None
        assert ThreadLimits.of_net(net).limit == 16, "before any call has stated one in the tree"
        assert RunContext(net=net, threads=3).threads == 3
        assert RunContext(net=net, threads=processors).threads == processors

    @MACHINES
    @pytest.mark.asyncio
    async def test_a_step_or_a_fire_has_16_whatever_the_machine_unless_a_call_states_another(
        self, monkeypatch, processors,
    ):
        a_machine_of(monkeypatch, processors)
        held = Held()
        net = work_net(held.function(), 20)
        firings = await NetOperations.step(net)
        try:
            assert len(firings) == 16
            thread_limit = ThreadLimits.of_net(net)
            assert thread_limit.limit == 16 and ThreadLimits.in_use(thread_limit) == 16
            assert ThreadLimits.waiting(net, thread_limit) == ["Work"] and len(net.place("In").tokens) == 4
        finally:
            held.release.set()
        await NetOperations.wait(net, firings)
        stated = await NetOperations.step(net, threads=2, wait=True)
        assert len(stated) == 2 and ThreadLimits.of_net(net).limit == 2, "the limit it states wins"
        assert await NetOperations.fire(net, "Work", wait=True) is not None
        assert ThreadLimits.of_net(net).limit == 2, "left out, the one in force stays"

    @MACHINES
    @pytest.mark.asyncio
    async def test_a_run_has_16_calls_on_threads_at_once_whatever_the_machine(self, monkeypatch, processors):
        a_machine_of(monkeypatch, processors)
        held = Held()
        net = work_net(held.function(), 20)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT)
        run = asyncio.ensure_future(Runner.run(ctx))
        try:
            await until(lambda: held.running == 16)
            await settled()
            assert held.running == 16 and len(net.place("In").tokens) == 4
            assert ctx.thread_limit is not None and ctx.thread_limit.limit == 16
        finally:
            held.release.set()
        summary = await asyncio.wait_for(run, 5)
        assert summary.quiesced and held.most == 16
        assert sorted(net.place("Out").tokens) == list(range(20))

    @pytest.mark.parametrize("threads", [0, -1, 2.5, 2.0, True, "2"])
    def test_a_limit_that_is_no_whole_number_of_1_or_more_is_refused(self, threads):
        said = rf"a run's threads is {threads!r}; it is a whole number, at least 1"
        with pytest.raises(ValueError, match=said) as refused:
            RunContext(net=work_net(keep, 1), threads=threads)  # type: ignore[arg-type]
        assert str(refused.value).endswith(
            "Left out, it is the one in force in the tree of nets, 16 where none was ever stated",
        )

    def test_a_limit_assigned_later_is_refused_when_the_run_starts(self):
        net = work_net(keep, 1)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=1)
        ctx.threads = 0
        with pytest.raises(ValueError, match="a run's threads is 0"):
            asyncio.run(Runner.run(ctx))
        assert net.place("In").tokens == [0] and FiringCounts.of_net(net) == Counts()


# --- per thread -----------------------------------------------------------------------------------


class TestPerThread:

    def test_it_is_1_unless_declared_and_given_by_keyword_alone(self):
        assert Transition("T", keep).per_thread == 1
        assert Transition("T", keep, per_thread=10).per_thread == 10
        with pytest.raises(TypeError, match="at most 6 positional"):
            Transition("T", keep, None, None, 0.0, None, 10)  # type: ignore[misc]

    @pytest.mark.parametrize("value", [0, -1, 1.5, 2.0, True, "2", None])
    def test_it_is_checked_as_auto_concurrency_is(self, value):
        with pytest.raises(ValueError, match=rf"the per_thread of transition 'T' is {value!r}; it is a whole number"):
            Transition("T", keep, per_thread=value)  # type: ignore[arg-type]
        with pytest.raises(ValueError) as refused:
            Transition("T", keep, per_thread=value)  # type: ignore[arg-type]
        assert (
            "at least 1: how many calls of its transition function count as one thread against the thread limit, "
            "each running on a thread of its own"
        ) in str(refused.value)
        with pytest.raises(ValueError, match=rf"the auto_concurrency of transition 'T' is {value!r}"):
            Transition("T", keep, auto_concurrency=value)  # type: ignore[arg-type]

    def test_a_transition_function_on_no_thread_declares_none_but_1(self):
        with pytest.raises(ValueError, match=(
            "transition 'T' declares per_thread=2, but its transition function runs inline, on the engine's own thread, "
            "using no thread and none of the thread limit; per_thread says how many calls of its transition "
            "function count as one thread against the thread limit, so leave it out"
        )):
            Transition("T", keep, inline=True, per_thread=2)
        with pytest.raises(ValueError, match="declares per_thread=2, but its transition function runs async, on the event loop"):
            Transition("T", keep_async, per_thread=2)
        assert Transition("T", keep, inline=True, per_thread=1).per_thread == 1

    def test_it_is_sent_on_every_transition_of_the_topology(self):
        net = construct([
            Place("In", int), Transition("Wait", keep, inputs=[Arcs.take("x", "In")], per_thread=10),
            Transition("Quick", keep, inputs=[Arcs.take("x", "In")], inline=True),
        ])
        sent = Topologies.of(net).model_dump(mode="json", exclude_none=True)["transitions"]
        assert [(each["name"], each["per_thread"]) for each in sent] == [("Wait", 10), ("Quick", 1)]

    def test_it_is_drawn_after_the_auto_concurrency_and_before_the_priority_when_not_1(self):
        transition = Transition("Fetch", keep, priority=5, auto_concurrency=20, per_thread=10)
        assert [row for row, _what in NodeLabel.transition_rows(transition)] == [
            "Fetch", "×20", "10 per thread", "priority 5", "(keep)",
        ]
        assert (
            "10 per thread: 10 calls of its transition function count as one thread against the thread limit, each "
            "running on a thread of its own"
        ) in NodeLabel.transition_tooltip(transition).split("\\n")
        assert [row for row, _what in NodeLabel.transition_rows(Transition("T", keep))] == ["T", "(keep)"]


# --- the arithmetic -------------------------------------------------------------------------------


class TestTheArithmetic:
    """The threads in use are a sum of fractions, compared with the limit exactly: nine
    calls at nine to a thread fill one thread, where adding ninths as floating point
    numbers would refuse the ninth."""

    def test_calls_of_one_share_fill_the_limit_exactly(self):
        ninth = Transition("T", keep, per_thread=9)
        assert ThreadLimits.fits(ThreadLimit(limit=1, in_flight={9: 8}), ninth)
        assert not ThreadLimits.fits(ThreadLimit(limit=1, in_flight={9: 9}), ninth)
        assert ThreadLimits.in_use(ThreadLimit(limit=1, in_flight={9: 9})) == 1

    def test_calls_of_several_shares_add_up_exactly(self):
        sixth = Transition("T", keep, per_thread=6)
        thread_limit = ThreadLimit(limit=1, in_flight={3: 2, 6: 1})
        assert ThreadLimits.in_use(thread_limit) == Fraction(5, 6)
        assert ThreadLimits.fits(thread_limit, sixth)
        ThreadLimits.took(thread_limit, sixth)
        assert thread_limit.in_flight == {3: 2, 6: 2} and ThreadLimits.in_use(thread_limit) == 1
        assert not ThreadLimits.fits(thread_limit, sixth)

    def test_a_transition_function_on_no_thread_always_fits_and_counts_nothing(self):
        full = ThreadLimit(limit=1, in_flight={1: 1}, refused=True)
        for quick in (Transition("T", keep, inline=True), Transition("T", keep_async)):
            assert ThreadLimits.fits(full, quick) and ThreadLimits.share(quick) == 0
            ThreadLimits.took(full, quick)
            assert full.in_flight == {1: 1}
        assert not ThreadLimits.fits(full, Transition("T", keep, per_thread=100)), "a refused thread holds all back"
        assert ThreadLimits.fits(None, Transition("T", keep)), "outside a run there is no limit"


# --- what a run launches --------------------------------------------------------------------------


class TestARunLaunchesOnlyWhatCanStartNow:

    @pytest.mark.asyncio
    @pytest.mark.parametrize("threads, per_thread", [(1, 1), (2, 1), (1, 3), (2, 3), (1, 9)])
    async def test_as_many_calls_as_the_limit_allows_and_the_rest_wait_with_their_tokens(
        self, threads, per_thread,
    ):
        held = Held()
        fits = threads * per_thread
        net = work_net(held.function(), fits + 2, per_thread=per_thread)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=threads)
        run = asyncio.ensure_future(Runner.run(ctx))
        try:
            await until(lambda: held.running == fits)
            await settled()
            assert held.running == fits and FiringCounts.of_net(net) == Counts(reserved=fits, launched=fits)
            assert net.place("In").tokens == [fits, fits + 1], "the tokens of the firings not launched stay"
            thread_limit = ctx.thread_limit
            assert thread_limit is not None and (thread_limit.limit, thread_limit.in_flight) == (threads, {per_thread: fits})
            assert ThreadLimits.in_use(thread_limit) == threads
            assert ThreadLimits.waiting(net, thread_limit) == ["Work"] and TransitionStatuses.of_net(net)["Work"].firable
        finally:
            held.release.set()
        summary = await asyncio.wait_for(run, 5)
        assert summary.quiesced and held.most == fits
        assert sorted(net.place("Out").tokens) == list(range(fits + 2))
        assert ctx.thread_limit is None, "the thread limit is the run's, while it goes"

    @pytest.mark.asyncio
    async def test_an_inline_or_async_transition_function_launches_whatever_is_in_use(self):
        held = Held()
        net = construct([
            Place("Slow", int, [1]), Place("Quick", int, [1, 2]), Place("Out", int),
            Transition("Wait", held.function(), inputs=[Arcs.take("x", "Slow")], outputs=[Arcs.output("y", "Out")]),
            Transition("Inline", keep, inputs=[Arcs.take("x", "Quick")], outputs=[Arcs.output("y", "Out")],
                       inline=True),
            Transition("Async", keep_async, inputs=[Arcs.take("x", "Quick")], outputs=[Arcs.output("y", "Out")]),
        ], exposed=True)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=1)
        run = asyncio.ensure_future(Runner.run(ctx))
        try:
            await until(lambda: held.running == 1)
            # Both land, a round or two apart, while the one thread is taken.
            await until(lambda: (
                FiringCounts.of_transition(net, "Inline").landed + FiringCounts.of_transition(net, "Async").landed == 2
            ))
            assert net.place("Quick").tokens == [] and held.running == 1
        finally:
            held.release.set()
        await asyncio.wait_for(run, 5)

    @pytest.mark.asyncio
    async def test_one_waiting_for_a_thread_holds_lower_ones_back_and_is_not_offered(self):
        """``High`` takes the one thread, and its second firing waits for it: firable,
        holding ``Low`` back, and not offered, so the selector is handed ``Same``
        alone. Nothing more launches until the first firing of ``High`` lands."""
        held = Held()
        handed: list[list[str]] = []

        def prefer_high(names: list[str]) -> str:
            handed.append(list(names))
            return "High" if "High" in names else names[0]

        net = construct([
            Place("H", int, [1, 2]), Place("S", int, [3]), Place("L", int, [4]), Place("Out", int),
            Transition("High", held.function(), priority=1, auto_concurrency=2,
                       inputs=[Arcs.take("x", "H")], outputs=[Arcs.output("y", "Out")]),
            Transition("Same", keep, priority=1, inline=True, inputs=[Arcs.take("x", "S")],
                       outputs=[Arcs.output("y", "Out")]),
            Transition("Low", keep, inline=True, inputs=[Arcs.take("x", "L")], outputs=[Arcs.output("y", "Out")]),
        ], exposed=True, transition_selector=Selectors.function(prefer_high))
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=1)
        run = asyncio.ensure_future(Runner.run(ctx))
        try:
            await until(lambda: held.running == 1 and net.place("S").tokens == [])
            await settled()
            assert handed == [["High", "Same"], ["Same"]]
            assert net.place("H").tokens == [2] and net.place("L").tokens == [4], "Low is held back"
            statuses = TransitionStatuses.of_net(net)
            assert statuses["High"].firable and not statuses["Low"].firable
            assert ctx.thread_limit is not None and ThreadLimits.waiting(net, ctx.thread_limit) == ["High"]
        finally:
            held.release.set()
        await asyncio.wait_for(run, 5)
        assert net.place("L").tokens == [] and handed[2:] == [["High"], ["Low"]]

    @pytest.mark.asyncio
    async def test_a_firing_that_lands_frees_its_share_for_the_next_round(self):
        """One thread, three firings in turn, never two calls at once: a call's share
        is free once its firing lands, so a round lands the call that returned and a
        later round launches the next. A transition function on a thread hands its
        result to the net, so which round lands it depends on when it returns; the
        order of the launches, and of the landings, does not."""
        running = [0]
        most: list = []

        def work(x: int) -> int:
            running[0] += 1
            most.append(running[0])
            running[0] -= 1
            return x

        net = work_net(work, 3, record_events=True)
        ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=1)
        await asyncio.wait_for(Runner.run(ctx), 5)
        assert most == [1, 1, 1], "never beside another call"
        said = [(type(event).__name__, event.firing) for event in net.drain_events()]
        assert [firing for kind, firing in said if kind == "Launched"] == [1, 2, 3]
        assert [firing for kind, firing in said if kind == "Landed"] == [1, 2, 3]


# --- a thread the system refuses ------------------------------------------------------------------


def refusing_the_second_start(monkeypatch, log: list) -> None:
    """The second thread started for a transition function from here on cannot
    start; every other can. Each start is logged, as ``("start", n)``."""
    start = threading.Thread.start
    starts: list = []

    def counted(self):
        if self.name.startswith("petritype call of"):
            starts.append(self)
            log.append(("start", len(starts)))
            if len(starts) == 2:
                raise RuntimeError("can't start new thread")
        start(self)

    monkeypatch.setattr(threading.Thread, "start", counted)


@pytest.mark.asyncio
@pytest.mark.parametrize("indefinitely, pace", [(False, None), (True, None), (True, 0.01)])
async def test_a_thread_refused_while_a_transition_function_is_in_flight_is_a_wait(indefinitely, pace, monkeypatch):
    """The first call has its thread; the system refuses the second's, while the first
    is in flight, so the second waits for a thread with its token in place, and is
    tried again once the first has landed. The run does not stop. The wait is
    looked at as the next round takes its input, the first call held until then
    (rewritten from the observers' call once a round)."""
    log: list = []
    refusing_the_second_start(monkeypatch, log)
    seen: list = []
    release = threading.Event()

    def work(x: int) -> int:
        if x == 0:
            release.wait(5)
        log.append(("returned", x))
        return x + 10

    net = work_net(work, 2, record_events=True)
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=4, stop=asyncio.Event())

    def each_round() -> None:
        thread_limit = ctx.thread_limit
        if thread_limit is not None and thread_limit.refused:
            seen.append((ThreadLimits.waiting(net, thread_limit), list(net.place("In").tokens)))
            release.set()

    def stop_once_both_landed(event, _path, observed: Net) -> None:
        if indefinitely and isinstance(event, Landed) and len(observed.place("Out").tokens) == 2:
            assert ctx.stop is not None
            ctx.stop.set()

    ctx.inbox = RoundMarks(each_round)
    NetOperations.observe(net, stop_once_both_landed)
    try:
        if not indefinitely:
            summary = await asyncio.wait_for(Runner.run(ctx), 5)
            assert summary.quiesced
        else:
            await asyncio.wait_for(Runner.run_indefinitely(ctx, pace=pace), 5)
    finally:
        release.set()
    assert log == [("start", 1), ("start", 2), ("returned", 0), ("start", 3), ("returned", 1)]
    assert seen and seen[0] == (["Work"], [1]), "it waited for a thread, its token in place"
    assert sorted(net.place("Out").tokens) == [10, 11]
    assert FiringCounts.of_net(net) == Counts(reserved=2, launched=2, landed=2)


# --- nets inside ----------------------------------------------------------------------------------


def nested(held: Held, inner_inline: bool) -> tuple[Net, Net]:
    """An outer net whose ``Slow`` waits on ``held`` and whose async ``Quick`` lands at
    once, so that the run takes the turn of the net inside, which takes turns with it,
    while ``Slow`` is in flight; that net's ``Inner`` moves a token."""
    inner = construct([
        Place("In", int, [5]), Place("Out", int),
        Transition("Inner", keep, inputs=[Arcs.take("x", "In")], outputs=[Arcs.output("y", "Out")],
                   inline=inner_inline),
    ], exposed=True)
    outer = construct([
        Place("Jobs", int, [1]), Place("Quicks", int, [2]), Place("Done", int),
        Place("Desks", Net, [inner], nested=True, stepping="take_turns"),
        Transition("Slow", held.function(), inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
        Transition("Quick", keep_async, inputs=[Arcs.take("x", "Quicks")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True)
    return outer, inner


@pytest.mark.asyncio
@pytest.mark.parametrize("threads, inner_inline, inner_waits", [(1, False, True), (2, False, False), (1, True, False)])
async def test_the_limit_counts_the_calls_in_the_nets_inside(threads, inner_inline, inner_waits):
    """With one thread, taken by the outer ``Slow``, the inner ``Inner`` waits for a
    thread, its token where it is, until ``Slow`` lands; with two, or inline, it fires
    beside it."""
    held = Held()
    outer, inner = nested(held, inner_inline)
    ctx = RunContext(net=outer, mode=ExecutionMode.CONCURRENT, threads=threads)
    run = asyncio.ensure_future(Runner.run(ctx))
    try:
        await until(lambda: held.running == 1 and outer.place("Done").tokens == [2])
        if not inner_waits:
            await until(lambda: inner.place("Out").tokens == [5])
        await settled()
        assert ctx.thread_limit is not None
        if inner_waits:
            assert inner.place("In").tokens == [5] and inner.place("Out").tokens == []
            assert ThreadLimits.waiting(inner, ctx.thread_limit) == ["Inner"]
        else:
            assert inner.place("Out").tokens == [5]
    finally:
        held.release.set()
    await asyncio.wait_for(run, 5)
    assert inner.place("Out").tokens == [5] and outer.place("Done").tokens == [2, 1]


# --- every way of launching ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_firing_the_program_asks_for_counts_against_the_limit():
    """While ``Slow`` takes the run's one thread, the program's firing by name of
    ``Other`` is refused, waiting for a thread, whether by ``fire`` or by a ``Fire``
    command: the limit holds for every way of launching, and what is in use is the net's,
    whoever launched it. Once ``Slow`` has landed, the run launches ``Other``."""
    held = Held()
    net = construct([
        Place("Jobs", int, [1]), Place("Others", int, [2]), Place("Done", int),
        Transition("Slow", held.function(), inputs=[Arcs.take("x", "Jobs")], outputs=[Arcs.output("y", "Done")]),
        Transition("Other", keep, inputs=[Arcs.take("x", "Others")], outputs=[Arcs.output("y", "Done")]),
    ], exposed=True, transition_selector=Selectors.function(lambda names: "Slow" if "Slow" in names else names[0],
                                                             name="slow_first"))
    ctx = RunContext(net=net, mode=ExecutionMode.CONCURRENT, threads=1, inbox=asyncio.Queue(),
                     stop=asyncio.Event())
    run = asyncio.ensure_future(Runner.run_indefinitely(ctx))
    try:
        await until(lambda: held.running == 1)
        await settled()
        assert net.place("Others").tokens == [2], "the run itself waits for a thread"
        with pytest.raises(WaitingForThreadError) as refused:
            await NetOperations.fire(net, "Other", threads=1)
        assert (refused.value.transition, refused.value.limit, refused.value.in_use) == ("Other", 1, 1)
        assert "1 of the thread limit of 1 is in use" in str(refused.value)
        pressed = RunContext(net=net, inbox=asyncio.Queue(), strict=True, threads=1)
        pressed.inbox.put_nowait(Fire("Other"))
        with pytest.raises(WaitingForThreadError):
            Runner.drain_inbox(pressed)
        assert net.place("Others").tokens == [2] and held.running == 1, "nothing launched beside it"
    finally:
        held.release.set()
    await until(lambda: sorted(net.place("Done").tokens) == [1, 2])
    assert ctx.stop is not None
    ctx.stop.set()
    await asyncio.wait_for(run, 5)
